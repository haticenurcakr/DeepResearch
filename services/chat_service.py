# -*- coding: utf-8 -*-
from __future__ import annotations
"""
services/chat_service.py
────────────────────────
Sohbet CRUD işlemleri, başlık üretimi ve şablon sabitleri.
"""

import json
import os
import threading
import uuid
from datetime import datetime, timedelta

from config import CHATS_DIR, MAX_HISTORY

_chat_file_lock = threading.RLock()

# ── Mevcut modeller ───────────────────────────────────────────────────────────
AVAILABLE_MODELS = {
    "qwen":  "Qwen 2.5 1.5B",
    "llama": "Llama 3.2 3B",
    "phi3":  "Phi-3 Mini",
}

# ── Hızlı erişim şablonları ──────────────────────────────────────────────────
PROMPT_TEMPLATES = [
    {"id": "ozet",      "label": "Özet",             "icon": "📝",
     "prompt": "Yalnızca belgede açıkça bulunan bilgilere dayanarak bu belgeyi 5 madde halinde özetle. Belgede olmayan hiçbir bilgi ekleme."},
    {"id": "swot",      "label": "SWOT Analizi",     "icon": "🔍",
     "prompt": "Bu belge için yalnızca belgede açıkça desteklenen güçlü yönler, zayıf yönler, fırsatlar ve tehditleri listele. Destek yoksa ilgili hücreye '-' yaz."},
    {"id": "kavram",    "label": "Anahtar Kavramlar","icon": "💡",
     "prompt": "Bu belgede açıkça geçen en önemli kavramları ve belge içindeki tanımlarını listele. Dış bilgiyle tanım tamamlama."},
    {"id": "surec",     "label": "Süreç Şeması",     "icon": "⚙️",
     "prompt": "Belgede açıkça anlatılan ana süreci veya yöntemi adım adım açıkla. Eksik adım varsa uydurma; eksik olduğunu belirt."},
    {"id": "karsilast", "label": "Karşılaştır",      "icon": "⚖️",
     "prompt": "Belgede bahsedilen yöntemleri veya yaklaşımları yalnızca belgede verilen özelliklerle karşılaştır. Desteklenmeyen hücrelere '-' yaz."},
    {"id": "sonuc",     "label": "Sonuçlar",          "icon": "🎯",
     "prompt": "Bu belgenin yalnızca açıkça belirtilen ana sonuçlarını ve bulgularını açıkla. Yorum veya çıkarım ekleme."},
    {"id": "kod",       "label": "Kod Açıkla",        "icon": "💻",
     "prompt": "Belgedeki kod veya algoritmaları yalnızca belgede verilen satır, açıklama ve bağlama dayanarak Türkçe açıkla. Dış teknik bilgi ekleme."},
    {"id": "soru",      "label": "Soru Üret",         "icon": "❓",
     "prompt": "Bu belgedeki açık bilgilere cevaplanabilecek 5 anlama sorusu üret. Cevabı belgede olmayan soru üretme."},
    {"id": "literatur", "label": "Literatür Özeti",   "icon": "📚",
     "prompt": "Bu belgedeki literatur, yontem, bulgular ve belgede açıkça belirtilen boşlukları akademik dille özetle. Belgede belirtilmeyen araştırma boşluğu ekleme."},
    {"id": "tablo",     "label": "Tabloya Dök",       "icon": "▦",
     "prompt": "Belgedeki temel kavramları ve belge içindeki açıklamalarını markdown tablo olarak ver. Önem derecesi belgede yoksa '-' yaz."},
    {"id": "elestiri",  "label": "Eleştirel Bak",     "icon": "!",
     "prompt": "Bu belgeyi yalnızca belgenin kendi verdiği kanıt, sınırlılık ve eksiklere dayanarak değerlendir. Belge dışı eleştiri veya genel yorum ekleme."},
    {"id": "kanit",     "label": "Kaynak Kanıtı",     "icon": "📌",
     "prompt": "Bu belgedeki ana iddiaları, her biri için belge içinden destekleyen kanıt veya kısa alıntıyla listele. Kanıtı olmayan iddiayı yazma."},
]


# ── Dosya yolu ────────────────────────────────────────────────────────────────
def chat_path(chat_id: str) -> str:
    return os.path.join(CHATS_DIR, f"{chat_id}.json")


# ── CRUD ─────────────────────────────────────────────────────────────────────
def load_chat(chat_id: str) -> dict | None:
    p = chat_path(chat_id)
    if not os.path.exists(p):
        return None
    with _chat_file_lock:
        with open(p, "r", encoding="utf-8-sig") as f:
            chat = json.load(f)
    chat.setdefault("sources", [])
    chat.setdefault("folder_id", "")
    return chat


def save_chat(chat: dict):
    existing = {}
    path = chat_path(chat["id"])
    with _chat_file_lock:
        if os.path.exists(path):
            try:
                with open(path, "r", encoding="utf-8-sig") as f:
                    existing = json.load(f)
            except Exception:
                existing = {}
        data = {**existing, **chat}
        with open(path, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=2)


def update_chat(chat_id: str, updater):
    """Read-modify-write helper for chat JSON updates under one file lock."""
    path = chat_path(chat_id)
    with _chat_file_lock:
        if not os.path.exists(path):
            return None
        with open(path, "r", encoding="utf-8-sig") as f:
            chat = json.load(f)
        chat.setdefault("sources", [])
        chat.setdefault("folder_id", "")
        updated = updater(chat) or chat
        with open(path, "w", encoding="utf-8") as f:
            json.dump(updated, f, ensure_ascii=False, indent=2)
        return updated


def append_chat_message(
    chat_id: str,
    message: dict,
    *,
    title: str | None = None,
    pop_last_assistant: bool = False,
) -> dict | None:
    def _apply(chat: dict):
        messages = chat.setdefault("messages", [])
        if pop_last_assistant and messages and messages[-1].get("role") == "assistant":
            messages.pop()
        messages.append(message)
        chat["messages"] = messages[-MAX_HISTORY:]
        if title:
            chat["title"] = title
        return chat

    return update_chat(chat_id, _apply)


def list_chats() -> list[dict]:
    chats = []
    for fn in os.listdir(CHATS_DIR):
        if fn.endswith(".json"):
            try:
                with open(os.path.join(CHATS_DIR, fn), "r", encoding="utf-8-sig") as f:
                    c = json.load(f)
                    chats.append({
                        "id":        c["id"],
                        "title":     c.get("title", "Yeni Defter"),
                        "created_at":c.get("created_at", ""),
                        "msg_count": len(c.get("messages", [])),
                        "source_count": len(c.get("sources", [])),
                        "folder_id":  c.get("folder_id", ""),
                    })
            except Exception:
                pass
    return sorted(chats, key=lambda x: x["created_at"], reverse=True)


def new_chat(folder_id: str = "") -> dict:
    chat_id = uuid.uuid4().hex[:10]
    chat = {
        "id":         chat_id,
        "title":      "Yeni Defter",
        "created_at": datetime.now().isoformat(),
        "folder_id":   folder_id,
        "messages":   [],
        "sources":    [],
    }
    save_chat(chat)
    return chat


def attach_source(chat_id: str, source_name: str) -> bool:
    chat = load_chat(chat_id)
    if not chat or not source_name:
        return False
    sources = chat.setdefault("sources", [])
    if source_name not in sources:
        sources.append(source_name)
        save_chat(chat)
    return True


def detach_source(chat_id: str, source_name: str) -> bool:
    chat = load_chat(chat_id)
    if not chat or not source_name:
        return False
    sources = chat.setdefault("sources", [])
    if source_name not in sources:
        return False
    chat["sources"] = [s for s in sources if s != source_name]
    save_chat(chat)
    return True


# ── Eski Sohbet Temizleme ────────────────────────────────────────────────────
def cleanup_old_chats(max_days: int = 30, max_count: int = 100) -> int:
    """
    max_days'ten eski veya toplam max_count'u aşan en eski sohbetleri siler.
    Döner: silinen sohbet sayısı.
    """
    chats = list_chats()  # created_at'a göre azalan sıralı
    cutoff = datetime.now() - timedelta(days=max_days)
    deleted = 0

    # max_count'u aşan en eski sohbetleri sil
    if len(chats) > max_count:
        for c in chats[max_count:]:
            try:
                os.remove(chat_path(c["id"]))
                deleted += 1
            except Exception:
                pass
        chats = chats[:max_count]

    # max_days'ten eski kalanları sil
    for c in chats:
        try:
            created = datetime.fromisoformat(c["created_at"])
            if created < cutoff:
                os.remove(chat_path(c["id"]))
                deleted += 1
        except Exception:
            pass

    return deleted


# ── Başlık üretimi ────────────────────────────────────────────────────────────
def generate_title(first_message: str, model_key: str) -> str:
    """İlk kullanıcı mesajından 3-5 kelimelik Türkçe başlık üretir."""
    try:
        from core.llm_runner import get_model
        from core.task_manager import llm_lock

        if model_key == "qwen":
            prompt = (
                "<|im_start|>system\nSen bir baslik ureticisin. "
                "Kullanicinin mesajini 3-5 kelimelik Turkce bir basliga donustur. "
                "Sadece baslik yaz, baska hicbir sey yazma.<|im_end|>\n"
                f"<|im_start|>user\n{first_message}<|im_end|>\n"
                "<|im_start|>assistant\n"
            )
            stop = ["<|im_end|>"]
        elif model_key == "llama":
            prompt = (
                "<|begin_of_text|><|start_header_id|>system<|end_header_id|>\n\n"
                "Sen bir baslik ureticisin. Kullanicinin mesajini 3-5 kelimelik "
                "Turkce bir basliga donustur. Sadece baslik yaz.<|eot_id|>"
                "<|start_header_id|>user<|end_header_id|>\n\n"
                f"{first_message}<|eot_id|>"
                "<|start_header_id|>assistant<|end_header_id|>\n\n"
            )
            stop = ["<|eot_id|>", "<|end_of_text|>"]
        else:  # phi3
            prompt = (
                "<|system|>\nSen bir baslik ureticisin. 3-5 kelimelik Turkce baslik yaz.<|end|>\n"
                f"<|user|>\n{first_message}<|end|>\n<|assistant|>\n"
            )
            stop = ["<|end|>"]

        with llm_lock:
            llm = get_model(model_key)
            result = llm(prompt, max_tokens=20, temperature=0.1, stop=stop, stream=False)
        title = result["choices"][0]["text"].strip().split("\n")[0][:50]
        return title if title else "Yeni Defter"
    except Exception:
        return first_message[:40] + ("..." if len(first_message) > 40 else "")
