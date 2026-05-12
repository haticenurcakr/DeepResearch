# -*- coding: utf-8 -*-
from __future__ import annotations
"""
services/export_service.py
──────────────────────────
Arka-plan export görevleri: sesli özet (podcast) ve slayt sunusu (slides).
"""

import json
import os
import re
import uuid
from datetime import datetime

from config import META_JSONL, AUDIO_DIR, REPORTS_DIR
from core.task_manager import llm_lock, _update_task
from core.logger import get_logger
from services.search_service import _index_write_lock

log = get_logger(__name__)


def _collect_source_text(source: str, max_chunks: int = 60) -> tuple[str, str]:
    allowed = {s.strip() for s in source.split(",") if s.strip()} if source else set()
    texts = []
    names = []
    seen_chunks: set[str] = set()
    if not os.path.exists(META_JSONL):
        return "", ""
    with _index_write_lock:
        with open(META_JSONL, "r", encoding="utf-8") as f:
            for line in f:
                item = json.loads(line.strip())
                src = item.get("source", "")
                if allowed and src not in allowed:
                    continue
                if src and src not in names:
                    names.append(src)
                chunk = item.get("text", "").strip()
                norm_chunk = re.sub(r"\s+", " ", chunk.lower())[:260]
                if not chunk or norm_chunk in seen_chunks:
                    continue
                seen_chunks.add(norm_chunk)
                texts.append(f"[Kaynak {len(texts)+1}] {chunk}")
                if len(texts) >= max_chunks:
                    break
    clean_names = [_clean_source_label(os.path.basename(n)) for n in names]
    return "\n\n".join(texts), ", ".join(clean_names) or "tüm belge"


def _clean_source_label(name: str) -> str:
    if name.lower().endswith(".txt") and name.count(".") >= 2:
        name = name[:-4]
    return name


# ── Podcast ──────────────────────────────────────────────────────────────────
def _run_podcast_task(tid: str, source: str, model_key: str):
    try:
        _update_task(tid, status="running", progress="Belge okunuyor...")
        doc_text, source_label = _collect_source_text(source, max_chunks=45)

        if not doc_text.strip():
            _update_task(tid, status="error", error="Dokümanda metin bulunamadı.")
            return

        # ── 1. LLM: iki sunuculu diyalog scripti üret ─────────────────────────
        _update_task(tid, status="waiting", progress="LLM sırası bekleniyor...")
        if not llm_lock.acquire(timeout=300):
            _update_task(tid, status="error", error="LLM 5 dakika içinde serbest kalmadı.")
            return
        try:
            _update_task(tid, status="running", progress="Podcast scripti yazılıyor...")
            from core.llm_runner import get_model
            from services.podcast_service import (
                _build_prompt,
                build_extractive_podcast_script,
                clean_podcast_script,
                podcast_quality_issues,
            )
            llm = get_model(model_key)
            prompt, stop = _build_prompt(doc_text, model_key)
            result = llm(
                prompt,
                max_tokens=1500,
                temperature=0.18,
                repeat_penalty=1.28,
                frequency_penalty=0.25,
                stop=stop,
                stream=False,
            )
            script = clean_podcast_script(result["choices"][0]["text"].strip())
            quality_issues = podcast_quality_issues(script)
            if quality_issues:
                log.warning("Podcast LLM metni reddedildi (%s); extractive fallback kullaniliyor.", ", ".join(quality_issues))
                script = build_extractive_podcast_script(doc_text)
            log.debug("Podcast script (%d char): %s...", len(script), script[:200])
        finally:
            llm_lock.release()

        # ── 2. TTS: iki profilli yerel WAV üret ──────────────────────────────
        _update_task(tid, progress="Sesler üretiliyor (yerel TTS)...")
        audio_filename = f"podcast_{uuid.uuid4().hex[:8]}.wav"
        audio_path = os.path.join(AUDIO_DIR, audio_filename)

        from services.podcast_service import (
            generate_podcast_audio,
            generate_podcast_audio_piper,
            generate_podcast_audio_fallback,
            has_silero_model,
            parse_dialogue,
        )

        try:
            if has_silero_model():
                seg_count = generate_podcast_audio(script, audio_path)
                tts_mode = "silero"
            else:
                seg_count = generate_podcast_audio_piper(script, audio_path)
                tts_mode = "piper"
        except Exception as tts_err:
            log.warning("Birincil yerel TTS başarısız (%s), fallback deneniyor...", tts_err)
            try:
                generate_podcast_audio_fallback(script, audio_path)
                seg_count = len(parse_dialogue(script))
                tts_mode = "pyttsx3"
            except Exception as fb_err:
                raise RuntimeError(f"TTS üretilemedi: {fb_err}") from fb_err

        chat = {"id": "", "messages": []}
        chat["title"] = f"Podcast Metni: {source_label or 'tum belge'}"
        chat["messages"] = [
            {
                "role": "user",
                "content": "Podcast metni oluşturuldu.",
                "time": datetime.now().strftime("%H:%M"),
            },
            {
                "role": "assistant",
                "content": f"**Podcast Metni**\n\n{script}",
                "time": datetime.now().strftime("%H:%M"),
                "model": "podcast",
            },
        ]
        # Podcast metni task sonucunda tutulur; kendiliginden yeni defter acilmaz.

        log.info("Podcast hazir - %d segment, mod: %s", seg_count, tts_mode)

        _update_task(tid, status="done", progress="Tamamlandı", result={
            "audio_url":  f"/static/audio/{audio_filename}",
            "chat_id":    "",
            "seg_count":  seg_count,
            "tts_mode":   tts_mode,
            "script":     script,
        })

    except Exception as e:
        log.error("Podcast task hatası: %s", e, exc_info=True)
        _update_task(tid, status="error", error=str(e))


def _run_word_report_task(tid: str, source: str, model_key: str):
    try:
        _update_task(tid, status="running", progress="Seçili belge okunuyor...")
        doc_text, source_label = _collect_source_text(source, max_chunks=70)
        if not doc_text.strip():
            _update_task(tid, status="error", error="Seçili dokümanda metin bulunamadı.")
            return

        _update_task(tid, status="waiting", progress="LLM sırası bekleniyor...")
        if not llm_lock.acquire(timeout=300):
            _update_task(tid, status="error", error="LLM 5 dakika içinde serbest kalmadı.")
            return
        try:
            _update_task(tid, status="running", progress="Belgeye sadık rapor metni yazılıyor...")
            from core.llm_runner import get_model
            from services.word_report_service import build_report_prompt
            llm = get_model(model_key)
            prompt, stop = build_report_prompt(doc_text, model_key)
            result = llm(
                prompt,
                max_tokens=900,
                temperature=0.05,
                repeat_penalty=1.3,
                frequency_penalty=0.2,
                top_p=0.85,
                stop=stop,
                stream=False,
            )
            report_text = result["choices"][0]["text"].strip()
        finally:
            llm_lock.release()

        _update_task(tid, status="running", progress="Word raporu hazırlanıyor...")
        from services.word_report_service import create_word_report
        safe_base = re.sub(r"[^A-Za-z0-9_-]+", "_", os.path.splitext(source_label.split(",")[0])[0])[:40] or "rapor"
        filename = f"rapor_{safe_base}_{uuid.uuid4().hex[:6]}.docx"
        output_path = os.path.join(REPORTS_DIR, filename)
        title = f"Belge Raporu: {source_label}"
        create_word_report(report_text, output_path, title=title, source_label=source_label)

        _update_task(tid, status="done", progress="Tamamlandı", result={
            "url": f"/static/reports/{filename}",
            "filename": filename,
            "title": title,
            "source": source_label,
        })
    except Exception as e:
        log.error("Word report task hatası: %s", e, exc_info=True)
        _update_task(tid, status="error", error=str(e))


# ── Slides ────────────────────────────────────────────────────────────────────
def _run_slides_task(tid: str, source: str, model_key: str,
                     template: str, user_instructions: str, chat_id: str | None):
    try:
        _update_task(tid, status="waiting", progress="LLM sırası bekleniyor...")
        if not llm_lock.acquire(timeout=300):
            _update_task(tid, status="error", error="LLM 5 dakika içinde serbest kalmadı.")
            return
        try:
            _update_task(tid, status="running", progress="LLM slayt planını hazırlıyor...")
            from services.slide_service import generate_slides_from_source, THEMES
            tpl = template if template in THEMES else "notebook"
            info = generate_slides_from_source(
                source_filter=source, model_key=model_key,
                template=tpl, user_instructions=user_instructions,
            )
        finally:
            llm_lock.release()

        if chat_id:
            from services.chat_service import load_chat, save_chat
            chat = load_chat(chat_id)
            if chat:
                chat.setdefault("messages", []).append({
                    "role": "user",
                    "content": f"Slayt üretildi ({info.get('source','')})",
                    "time": datetime.now().strftime("%H:%M"),
                })
                chat["messages"].append({
                    "role": "assistant",
                    "content": (
                        f"**Sunum hazır** — {info.get('title','')}\n\n"
                        f"{info.get('slide_count', 0)} slayt · "
                        f"{info.get('template', tpl)} şablonu · {info.get('source','')}\n\n"
                        f"[⬇️ .pptx İndir]({info['url']})"
                    ),
                    "time": datetime.now().strftime("%H:%M"),
                    "model": "slides",
                })
                save_chat(chat)

        _update_task(tid, status="done", progress="Tamamlandı", result=info,
                     title=info.get("title", ""))
    except Exception as e:
        log.error("Slides task hatası: %s", e, exc_info=True)
        _update_task(tid, status="error", progress="Hata", error=str(e))
