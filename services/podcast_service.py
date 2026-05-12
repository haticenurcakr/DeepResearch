# -*- coding: utf-8 -*-
"""
services/podcast_service.py
────────────────────────────
NotebookLM tarzı iki sunuculu Türkçe podcast — tamamen yerel (offline).

Akış:
  1. LLM → iki sunuculu diyalog scripti ([A] / [B] satırları)
  2. Piper TTS Turkce → iki profilli yerel ses (Silero dosyasi varsa once o denenir)
  3. stdlib wave modülü → segmentleri tek WAV'da birleştirir

Gereksinimler:
  - models/silero_tr.pt   (opsiyonel; uyumlu dosya elle eklenirse kullanilir)
  - torch, numpy          (sentence-transformers ile zaten kurulu)
  - ffmpeg GEREKMİYOR
  - internet GEREKMİYOR (model indirildikten sonra)

Fallback:
  silero_tr.pt yoksa → pyttsx3 (tek ses, Windows SAPI)
"""
from __future__ import annotations

import os
import re
import shutil
import subprocess
import sys
import tempfile
import wave
import struct

import numpy as np

from config import MODELS_DIR
from core.logger import get_logger

log = get_logger(__name__)

# ── Ses profilleri ────────────────────────────────────────────────────────────
_SILERO_PATH  = os.path.join(MODELS_DIR, "silero_tr.pt")
_PIPER_MODEL  = os.path.join(MODELS_DIR, "piper", "tr_TR-dfki-medium.onnx")
_PIPER_CONFIG = os.path.join(MODELS_DIR, "piper", "tr_TR-dfki-medium.onnx.json")
_SAMPLE_RATE  = 48000
_HOST_A_SPK   = "erkut"   # erkek sunucu
_HOST_B_SPK   = "banu"    # kadın sunucu

_silero_model = None
_silero_lock = __import__("threading").Lock()


def has_silero_model() -> bool:
    return os.path.exists(_SILERO_PATH)


# ── Model yükle (lazy, tek seferlik) ─────────────────────────────────────────
def _get_silero():
    global _silero_model
    if _silero_model is not None:
        return _silero_model
    with _silero_lock:
        if _silero_model is not None:
            return _silero_model
        if not os.path.exists(_SILERO_PATH):
            raise RuntimeError(
                f"Silero TTS modeli bulunamadı: {_SILERO_PATH}\n"
                "Durumu kontrol etmek icin: python check_tts_models.py"
            )
        import torch
        log.info("Silero TTS yukleniyor: %s", _SILERO_PATH)
        _silero_model = torch.load(_SILERO_PATH, map_location="cpu", weights_only=False)
        _silero_model.eval()
        log.info("Silero TTS hazir (erkut + banu)")
        return _silero_model


# ── TTS: tek segment ─────────────────────────────────────────────────────────
def _synth(text: str, speaker: str) -> np.ndarray:
    """Metni ses verisine dönüştürür; uzun metinleri cümlelere bölerek işler."""
    import torch

    model = _get_silero()
    parts  = _split_text(text)
    chunks = []
    with torch.no_grad():
        for part in parts:
            audio = model.apply_tts(text=part, speaker=speaker, sample_rate=_SAMPLE_RATE)
            chunks.append(audio.numpy())
    return np.concatenate(chunks) if len(chunks) > 1 else chunks[0]


def _split_text(text: str, max_chars: int = 200) -> list[str]:
    """Uzun metni Silero'nun rahatlıkla işleyeceği parçalara böler."""
    sentences = re.split(r"(?<=[.!?…])\s+", text.strip())
    parts, current = [], ""
    for s in sentences:
        if len(current) + len(s) + 1 <= max_chars:
            current = (current + " " + s).strip()
        else:
            if current:
                parts.append(current)
            # Tek cümle bile max_chars'ı aşıyorsa kelime bazlı böl
            if len(s) > max_chars:
                words = s.split()
                chunk = ""
                for w in words:
                    if len(chunk) + len(w) + 1 <= max_chars:
                        chunk = (chunk + " " + w).strip()
                    else:
                        if chunk:
                            parts.append(chunk)
                        chunk = w
                current = chunk
            else:
                current = s
    if current:
        parts.append(current)
    return parts or [text[:max_chars]]


# ── WAV yazma (stdlib only, ffmpeg YOK) ──────────────────────────────────────
def _save_wav(audio: np.ndarray, path: str, sample_rate: int = _SAMPLE_RATE):
    """float32 numpy array → WAV (16-bit mono), saf stdlib."""
    audio_int16 = np.clip(audio * 32767, -32768, 32767).astype(np.int16)
    with wave.open(path, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sample_rate)
        wf.writeframes(audio_int16.tobytes())


# ── Script Parse ──────────────────────────────────────────────────────────────
def parse_dialogue(script: str) -> list[tuple[str, str]]:
    """[A]: ... ve [B]: ... satırlarını parse eder."""
    segments: list[tuple[str, str]] = []
    for line in script.splitlines():
        m = re.match(r"\[([AB])\]\s*:\s*(.+)", line.strip())
        if m:
            host, text = m.group(1), m.group(2).strip()
            if text:
                segments.append((host, text))
    return segments


# CJK (Çince/Japonca/Korece) ve Arap/Devanagari blokları
_CJK_RE = re.compile(
    r"[一-鿿"        # CJK Unified
    r"぀-ヿ"         # Hiragana / Katakana
    r"가-힯"         # Hangul
    r"؀-ۿ"         # Arapça
    r"ऀ-ॿ]+"       # Devanagari
)

# Kullanıcı/sistem promptundan sızan talimat kalıpları
_LEAK_RE = re.compile(
    r"a[cç]ık[cç]a bulunmayan"
    r"|sonucu ekleme"
    r"|türk[cç]e.{0,15}[cç]evir"
    r"|metinsiz.{0,10}belge"
    r"|sadece \[A\].{0,10}\[B\]"
    r"|podcast diyalogu"
    r"|belge i[cç]eri[gğ]ini özetle"
    r"|yalnızca türk[cç]e",
    re.IGNORECASE,
)


def _strip_cjk(text: str) -> str:
    """CJK/Arapça/Devanagari karakterlerini metinden ayıklar; ardından boşluk düzenler."""
    return re.sub(r"\s{2,}", " ", _CJK_RE.sub("", text)).strip()


def clean_podcast_script(script: str, max_segments: int = 14) -> str:
    """LLM tekrarlarini temizleyip TTS icin duzenli [A]/[B] diyalogu dondurur."""
    cleaned: list[tuple[str, str]] = []
    seen: set[str] = set()
    expected = "A"
    for _host, text in parse_dialogue(script):
        text = re.sub(r"\s+", " ", text).strip()
        text = re.sub(r"^(Ahmet|Ece)\s*:\s*", "", text, flags=re.I).strip()
        text = re.sub(r"^(Evet,\s*){2,}", "Evet, ", text, flags=re.I).strip()
        # CJK karakterlerini ayıkla (Qwen modeli Çince sızdırabilir)
        text = _strip_cjk(text)
        # Prompt talimatı sızması veya çok kısa segment → atla
        if not text or len(text) < 20:
            continue
        if _LEAK_RE.search(text):
            continue
        norm = re.sub(r"[^a-zA-Z0-9çğıöşüÇĞİÖŞÜ]+", " ", text.lower()).strip()
        if norm in seen:
            continue
        seen.add(norm)
        cleaned.append((expected, text))
        expected = "B" if expected == "A" else "A"
        if len(cleaned) >= max_segments:
            break
    return "\n".join(f"[{host}]: {text}" for host, text in cleaned)


def podcast_quality_issues(script: str) -> list[str]:
    """Return reasons that make a generated podcast script unsafe or low quality."""
    issues: list[str] = []
    segments = parse_dialogue(script)
    texts = [text.strip() for _, text in segments if text.strip()]
    joined = " ".join(texts)
    if len(segments) < 6:
        issues.append("too_few_segments")
    if _CJK_RE.search(joined):
        issues.append("foreign_script_leak")
    if _LEAK_RE.search(joined):
        issues.append("prompt_leak")
    if any(len(text.split()) < 5 for text in texts):
        issues.append("thin_segment")
    titleish = sum(1 for text in texts if "baslik" in text.lower() or "başlık" in text.lower())
    if titleish >= 2:
        issues.append("title_repetition")
    unique = {re.sub(r"\W+", " ", text.lower()).strip() for text in texts}
    if texts and len(unique) / max(len(texts), 1) < 0.72:
        issues.append("repetitive")
    return issues


_TR_STOPWORDS = {
    "bir", "bu", "ve", "ile", "icin", "için", "olan", "olarak", "daha",
    "the", "and", "that", "this", "with", "from", "into", "their", "about",
}


def _doc_sentences(doc_text: str) -> list[str]:
    text = _strip_cjk(re.sub(r"\s+", " ", doc_text or " ").strip())
    raw = re.split(r"(?<=[.!?])\s+", text)
    out = []
    seen = set()
    for sent in raw:
        sent = sent.strip(" -:;")
        if not 45 <= len(sent) <= 240:
            continue
        low = sent.lower()
        if _LEAK_RE.search(low) or "http" in low or "@" in low:
            continue
        key = re.sub(r"\W+", " ", low)[:120]
        if key in seen:
            continue
        seen.add(key)
        out.append(sent)
        if len(out) >= 16:
            break
    return out


def _label_from_sentence(sentence: str) -> str:
    words = [
        w.strip(".,;:()[]{}").lower()
        for w in sentence.split()
        if len(w.strip(".,;:()[]{}")) > 3
    ]
    words = [w for w in words if w not in _TR_STOPWORDS]
    return " ".join(words[:4]).title() or "Belgedeki Ana Nokta"


def build_extractive_podcast_script(doc_text: str, max_segments: int = 10) -> str:
    """Build a safe podcast script directly from document sentences."""
    sents = _doc_sentences(doc_text)
    if not sents:
        return (
            "[A]: Seçili belgede sesli özet oluşturmak için yeterli temiz metin bulunamadı.\n"
            "[B]: Bu nedenle belge dışı bilgi eklemeden burada duruyoruz."
        )

    selected = sents[: max(4, min(8, len(sents)))]
    lines: list[tuple[str, str]] = []
    lines.append(("A", f"Bu sesli özet, seçili belgede açıkça geçen bilgilere dayanır: {selected[0]}"))
    if len(selected) > 1:
        lines.append(("B", f"Belgedeki ilk önemli nokta şu şekilde öne çıkıyor: {selected[1]}"))
    for idx, sent in enumerate(selected[2:], start=2):
        host = "A" if len(lines) % 2 == 0 else "B"
        if host == "A":
            text = f"Belgedeki bir diğer destek cümlesi şunu söylüyor: {sent}"
        else:
            text = f"Bu noktayı belge içinden şöyle okuyabiliriz: {sent}"
        lines.append((host, text))
        if len(lines) >= max_segments - 2:
            break
    if len(selected) >= 2:
        lines.append(("A", f"Özetle, belge özellikle şu bilgiye dayanıyor: {selected[-2]}"))
        lines.append(("B", f"Kapanışta belge dışına çıkmadan son nokta şu: {selected[-1]}"))
    return "\n".join(f"[{host}]: {text}" for host, text in lines[:max_segments])


# ── Ana üretim fonksiyonu ─────────────────────────────────────────────────────
def generate_podcast_audio(script: str, output_path: str) -> int:
    """
    İki sesli Türkçe podcast WAV üretir.
    output_path: .wav uzantılı tam yol.
    Döner: segment sayısı.
    """
    segments = parse_dialogue(script)
    if not segments:
        raise RuntimeError("Diyalog scripti parse edilemedi — [A]/[B] satırı yok.")

    log.info("Silero TTS basliyor: %d segment", len(segments))

    silence = np.zeros(int(_SAMPLE_RATE * 0.38), dtype=np.float32)  # 380ms arı

    all_audio: list[np.ndarray] = []
    for i, (host, text) in enumerate(segments):
        speaker = _HOST_A_SPK if host == "A" else _HOST_B_SPK
        audio   = _synth(text, speaker)
        all_audio.append(audio)
        all_audio.append(silence)
        log.debug("Segment %d/%d [%s → %s]: %s...", i + 1, len(segments), host, speaker, text[:40])

    combined = np.concatenate(all_audio)
    _save_wav(combined, output_path)

    log.info("Podcast WAV hazir: %s (%.1fs)", output_path, len(combined) / _SAMPLE_RATE)
    return len(segments)


def generate_podcast_audio_piper(script: str, output_path: str) -> int:
    """Piper Türkçe ONNX modeliyle tamamen yerel iki profilli WAV üretir."""
    if not os.path.exists(_PIPER_MODEL) or not os.path.exists(_PIPER_CONFIG):
        raise RuntimeError(
            "Piper Türkçe modeli bulunamadı. Beklenen dosyalar: "
            f"{_PIPER_MODEL} ve {_PIPER_CONFIG}"
        )

    segments = parse_dialogue(script)
    if not segments and script.strip():
        segments = [("A", script.strip())]
    if not segments:
        raise RuntimeError("Piper için okunacak podcast metni bulunamadı.")

    silence = np.zeros(int(22050 * 0.35), dtype=np.int16)
    all_audio: list[np.ndarray] = []

    for host, text in segments:
        with tempfile.NamedTemporaryFile(prefix="podcast_piper_seg_", suffix=".wav", delete=False) as tmp:
            seg_path = tmp.name
        try:
            _run_piper_text(text, seg_path)
            sample_rate, audio = _read_wav_int16(seg_path)
            if host == "B":
                audio = _make_voice_b(audio)
            all_audio.append(audio)
            all_audio.append(np.zeros(int(sample_rate * 0.35), dtype=np.int16))
        finally:
            try:
                os.remove(seg_path)
            except OSError:
                pass

    combined = np.concatenate(all_audio) if all_audio else silence
    _save_wav_int16(combined, output_path, sample_rate=22050)

    log.info("Podcast WAV hazir: %s (Piper Turkce iki profil, %d segment)", output_path, len(segments))
    return len(segments)


def _run_piper_text(text: str, output_path: str):
    piper_exe = os.path.join(os.path.dirname(sys.executable), "piper.exe")
    cmd = [
        piper_exe if os.path.exists(piper_exe) else sys.executable,
    ]
    if cmd[0] == sys.executable:
        cmd += ["-m", "piper"]
    cmd += [
        "-m", _PIPER_MODEL,
        "-c", _PIPER_CONFIG,
        "-f", output_path,
        "--sentence-silence", "0.12",
    ]

    fd, input_path = tempfile.mkstemp(prefix="podcast_piper_", suffix=".txt", text=True)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(text)
        cmd += ["-i", input_path]
        env = os.environ.copy()
        try:
            import piper
            espeak_data = os.path.join(os.path.dirname(piper.__file__), "espeak-ng-data")
            if os.path.exists(os.path.join(espeak_data, "phontab")):
                safe_espeak_data = os.path.join(tempfile.gettempdir(), "piper_espeak_ng_data")
                if not os.path.exists(os.path.join(safe_espeak_data, "phontab")):
                    if os.path.exists(safe_espeak_data):
                        shutil.rmtree(safe_espeak_data)
                    shutil.copytree(espeak_data, safe_espeak_data)
                env["ESPEAK_DATA_PATH"] = safe_espeak_data
        except Exception:
            pass
        result = subprocess.run(cmd, capture_output=True, text=True, timeout=300, env=env)
        if result.returncode != 0:
            raise RuntimeError((result.stderr or result.stdout or "Piper bilinmeyen hata").strip())
    finally:
        try:
            os.remove(input_path)
        except OSError:
            pass

    if not os.path.exists(output_path) or os.path.getsize(output_path) == 0:
        raise RuntimeError("Piper WAV dosyası oluşturamadı.")


def _read_wav_int16(path: str) -> tuple[int, np.ndarray]:
    with wave.open(path, "rb") as wf:
        sample_rate = wf.getframerate()
        frames = wf.readframes(wf.getnframes())
        audio = np.frombuffer(frames, dtype=np.int16).copy()
        if wf.getnchannels() > 1:
            audio = audio.reshape(-1, wf.getnchannels()).mean(axis=1).astype(np.int16)
        return sample_rate, audio


def _save_wav_int16(audio: np.ndarray, path: str, sample_rate: int):
    with wave.open(path, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sample_rate)
        wf.writeframes(audio.astype(np.int16).tobytes())


def _make_voice_b(audio: np.ndarray) -> np.ndarray:
    """Tek speaker Piper modelinde B hostunu daha ince/ayrı duyurmak için hafif pitch profili."""
    if len(audio) < 8:
        return audio
    x = audio.astype(np.float32)
    pitch = 1.16
    short_len = max(2, int(len(x) / pitch))
    short_idx = np.linspace(0, len(x) - 1, short_len)
    pitched = np.interp(short_idx, np.arange(len(x)), x)
    restore_idx = np.linspace(0, short_len - 1, len(x))
    restored = np.interp(restore_idx, np.arange(short_len), pitched)
    restored *= 0.92
    return np.clip(restored, -32768, 32767).astype(np.int16)


# ── Fallback: pyttsx3 ─────────────────────────────────────────────────────────
def generate_podcast_audio_fallback(script: str, output_path: str):
    """silero_tr.pt yoksa pyttsx3 ile tek sesli fallback (WAV kaydeder)."""
    import sys

    co_initialized = False
    if sys.platform.startswith("win"):
        try:
            import comtypes
            comtypes.CoInitialize()
            co_initialized = True
        except Exception as e:
            log.warning("Windows COM başlatılamadı, pyttsx3 yine de denenecek: %s", e)

    import pyttsx3

    text = " ".join(t for _, t in parse_dialogue(script)) or script
    engine = None
    try:
        engine = pyttsx3.init("sapi5" if sys.platform.startswith("win") else None)
        engine.setProperty("rate", 155)
        engine.setProperty("volume", 1.0)
        for v in engine.getProperty("voices"):
            voice_name = getattr(v, "name", "").lower()
            voice_id = getattr(v, "id", "").lower()
            if "turkish" in voice_name or "turkish" in voice_id or "tr" in voice_id:
                engine.setProperty("voice", v.id)
                break
        engine.save_to_file(text, output_path)
        engine.runAndWait()
    finally:
        if engine is not None:
            try:
                engine.stop()
            except Exception:
                pass
        if co_initialized:
            try:
                import comtypes
                comtypes.CoUninitialize()
            except Exception:
                pass


# ── LLM Prompt ───────────────────────────────────────────────────────────────
_DIALOGUE_SYSTEM = (
    "Sen belgeye dayali, ciddi ama akici Turkce sesli ozet yazan bir podcast editorusun. "
    "Amacin eglenceli dolgu sohbeti degil, dinleyenin belgeyi gercekten anlamasini saglayan yogun bir anlatimdir.\n\n"
    "SUNUCULAR:\n"
    "  [A] Ahmet: konuyu net aciklar, belgedeki ana iddia/yontem/bulgulari toparlar.\n"
    "  [B] Ece: dinleyici adina iyi sorular sorar, belirsiz noktalari actirir.\n\n"
    "FORMAT:\n"
    "[A]: ...\n"
    "[B]: ...\n"
    "[A]: ...\n\n"
    "KALITE KURALLARI:\n"
    "1. Sadece [BELGE] icindeki acik bilgilere dayan; uydurma ornek, sonuc veya yorum ekleme.\n"
    "2. Her replikte somut bilgi olsun: konu, amac, yontem, veri, bulgu, sinirlilik veya sonuc.\n"
    "3. Bos gecisleri ve sahte heyecani kullanma: 'harika', 'cok ilginc', 'evet kesinlikle' gibi cumleleri minimumda tut.\n"
    "4. Turkce yaz; teknik terim ve ozel ad gerekiyorsa orijinal kalabilir.\n"
    "5. 8-12 replik yaz. Her replik 1-2 kisa cumle olsun.\n"
    "6. Ilk replik belgenin neyi anlattigini tek cumlede soylesin.\n"
    "7. Son iki replik belgeye dayali net bir kapanis ozeti versin.\n"
    "8. Cikti sadece [A]: ve [B]: satirlarindan olussun; baslik, not, madde isareti, baska hicbir sey yazma."
)


def _build_prompt(doc_text: str, model_key: str) -> tuple[str, list[str]]:
    # Kullanıcı mesajı kasıtlı olarak kısa tutuldu.
    # Kural tekrarı küçük modellerde (Qwen 1.5B vb.) talimatların
    # diyaloğa sızmasına yol açıyor; tüm kurallar sistem promptunda.
    user = (
        f"[BELGE]\n{doc_text[:5500]}\n[/BELGE]\n\n"
        "Podcast diyalogu:"
    )
    if model_key == "qwen":
        prompt = (
            f"<|im_start|>system\n{_DIALOGUE_SYSTEM}<|im_end|>\n"
            f"<|im_start|>user\n{user}<|im_end|>\n"
            "<|im_start|>assistant\n"
        )
        stop = ["<|im_end|>"]
    elif model_key == "llama":
        prompt = (
            f"<|begin_of_text|><|start_header_id|>system<|end_header_id|>\n\n"
            f"{_DIALOGUE_SYSTEM}<|eot_id|>"
            f"<|start_header_id|>user<|end_header_id|>\n\n{user}<|eot_id|>"
            "<|start_header_id|>assistant<|end_header_id|>\n\n"
        )
        stop = ["<|eot_id|>", "<|end_of_text|>"]
    else:  # phi3
        prompt = (
            f"<|system|>\n{_DIALOGUE_SYSTEM}<|end|>\n"
            f"<|user|>\n{user}<|end|>\n"
            "<|assistant|>\n"
        )
        stop = ["<|end|>"]
    return prompt, stop
