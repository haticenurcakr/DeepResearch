# -*- coding: utf-8 -*-
"""
core/memory_manager.py - Kayan Özet Tabanlı Sohbet Belleği
----------------------------------------------------------
Context window'u şişirmeden uzun sohbet geçmişini yönetir.

Mantık:
    - Son 4 mesaj her zaman ham olarak tutulur
    - Daha eski mesajlar LLM ile özetlenir
    - Özet + son mesajlar birleşik olarak modele gönderilir
    - Her sohbet JSON dosyasına kaydedilir (uygulama kapansa bile kaybolmaz)
"""

import os
import json
import threading
from collections import OrderedDict
from datetime import datetime

from core.logger import get_logger

log = get_logger(__name__)


class ConversationMemory:
    """
    Kayan özet (rolling summary) tabanlı sohbet belleği.

    Kullanım:
        mem = ConversationMemory(chat_id="abc123")
        mem.add("user", "RAG nedir?")
        mem.add("assistant", "RAG, retrieval-augmented generation...")
        context = mem.get_context_block()  # modele gönderilecek bağlam
    """

    def __init__(
        self,
        chat_id: str,
        chats_dir: str = "chats",
        max_recent: int = 6,
        summary_every: int = 10,
    ):
        self.chat_id      = chat_id
        self.chats_dir    = chats_dir
        self.max_recent   = max_recent
        self.summary_every = summary_every

        self.messages: list[dict] = []
        self.summary:  str        = ""
        self.title:    str        = "Yeni Sohbet"
        self.created_at: str      = datetime.now().isoformat()
        self.extra_data: dict     = {}
        self._lock = threading.RLock()

        self._load()

    # ── Mesaj Ekleme ──────────────────────────────────────────────────────────

    def add(self, role: str, content: str, model: str = ""):
        """Yeni mesaj ekle. Gerekirse otomatik özetler."""
        with self._lock:
            self.messages.append({
                "role":    role,
                "content": content,
                "model":   model,
                "time":    datetime.now().strftime("%H:%M"),
            })

            if len(self.messages) >= self.summary_every:
                self._roll_summary()

            self._save()

    # ── Bağlam Bloğu ─────────────────────────────────────────────────────────

    def get_context_block(self) -> str:
        parts = []

        if self.summary:
            parts.append(f"[Önceki konuşma özeti]: {self.summary}")

        recent = self.messages[-min(self.max_recent * 2, 8):]
        if recent:
            lines = []
            for m in recent:
                role_label = "Kullanıcı" if m["role"] == "user" else "Asistan"
                text = m["content"].replace("\n", " ").strip()[:300]
                lines.append(f"{role_label}: {text}")
            parts.append("[Son konuşma]:\n" + "\n".join(lines))

        recent_topics = self.get_recent_topics()
        if recent_topics and not self.summary:
            parts.insert(0, recent_topics)

        return "\n\n".join(parts)

    def get_last_user_message(self) -> str:
        for m in reversed(self.messages):
            if m["role"] == "user":
                return m["content"]
        return ""

    def get_last_assistant_message(self) -> str:
        for m in reversed(self.messages):
            if m["role"] == "assistant":
                return m["content"]
        return ""

    def get_recent_topics(self) -> str:
        user_msgs = [m["content"][:60] for m in self.messages if m["role"] == "user"]
        if not user_msgs:
            return ""
        return "Konuşulan konular: " + " | ".join(user_msgs[-4:])

    def is_empty(self) -> bool:
        return len(self.messages) == 0 and not self.summary

    def clear(self):
        with self._lock:
            self.messages  = []
            self.summary   = ""
            self.title     = "Yeni Sohbet"
            self._save()

    # ── Kayan Özet ────────────────────────────────────────────────────────────

    def _roll_summary(self):
        to_summarize   = self.messages[:-self.max_recent]
        self.messages  = self.messages[-self.max_recent:]

        prev = f"Önceki özet: {self.summary}\n\n" if self.summary else ""
        convo_text = prev + "\n".join([
            f"{'Kullanıcı' if m['role'] == 'user' else 'Asistan'}: {m['content'][:200]}"
            for m in to_summarize
        ])

        new_summary = self._llm_summarize(convo_text)
        if new_summary:
            self.summary = new_summary
            log.info("🧠 Bellek özetlendi: %s...", self.summary[:80])

    def _llm_summarize(self, text: str) -> str:
        try:
            from core.llm_runner import get_model
            from core.task_manager import llm_lock

            prompt = (
                "<|im_start|>system\n"
                "Summarize the following conversation in 2-3 sentences in Turkish. "
                "Focus on the main topics discussed and important answers given. "
                "Be concise.<|im_end|>\n"
                f"<|im_start|>user\n{text[:1200]}<|im_end|>\n"
                "<|im_start|>assistant\n"
            )

            with llm_lock:
                llm = get_model("qwen")
                result = llm(
                    prompt,
                    max_tokens=100,
                    temperature=0.1,
                    stream=False,
                    stop=["<|im_end|>"],
                )
            summary = result["choices"][0]["text"].strip()
            return summary if summary else ""

        except Exception as e:
            log.warning("Özet üretilemedi: %s", e)
            lines = text.split("\n")[:6]
            return " | ".join([l.strip() for l in lines if l.strip()])[:200]

    # ── Başlık Üretimi ────────────────────────────────────────────────────────

    def generate_title(self, first_message: str, model_key: str = "qwen") -> str:
        try:
            from core.llm_runner import get_model
            from core.task_manager import llm_lock
            prompt = (
                "<|im_start|>system\n"
                "Create a 3-5 word Turkish title for this conversation. "
                "Output ONLY the title, nothing else.<|im_end|>\n"
                f"<|im_start|>user\n{first_message}<|im_end|>\n"
                "<|im_start|>assistant\n"
            )
            with llm_lock:
                llm = get_model(model_key)
                result = llm(prompt, max_tokens=15, temperature=0.1,
                            stop=["<|im_end|>"], stream=False)
            title = result["choices"][0]["text"].strip().split("\n")[0][:50]
            return title if title else first_message[:40]
        except Exception:
            return first_message[:40] + ("..." if len(first_message) > 40 else "")

    # ── Disk I/O ──────────────────────────────────────────────────────────────

    def _path(self) -> str:
        os.makedirs(self.chats_dir, exist_ok=True)
        return os.path.join(self.chats_dir, f"{self.chat_id}.json")

    def _save(self):
        existing = {}
        p = self._path()
        if os.path.exists(p):
            try:
                with open(p, "r", encoding="utf-8-sig") as f:
                    existing = json.load(f)
            except Exception:
                existing = {}
        data = {
            **self.extra_data,
            **existing,
            "id":         self.chat_id,
            "title":      self.title,
            "created_at": self.created_at,
            "summary":    self.summary,
            "messages":   self.messages,
        }
        with open(p, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=2)

    def _load(self):
        p = self._path()
        if not os.path.exists(p):
            return
        try:
            with open(p, "r", encoding="utf-8") as f:
                data = json.load(f)
            self.title      = data.get("title", "Yeni Sohbet")
            self.created_at = data.get("created_at", self.created_at)
            self.summary    = data.get("summary", "")
            self.messages   = data.get("messages", [])
            self.extra_data = {
                k: v for k, v in data.items()
                if k not in {"id", "title", "created_at", "summary", "messages"}
            }
        except Exception as e:
            log.warning("Sohbet yüklenemedi (%s): %s", self.chat_id, e)


# ── Yardımcı: Chat ID'ye göre bellek al ──────────────────────────────────────

_memory_cache: OrderedDict[str, ConversationMemory] = OrderedDict()
_memory_cache_lock = threading.RLock()
_MAX_MEMORY_CACHE = 64

def get_memory(chat_id: str, chats_dir: str = "chats") -> ConversationMemory:
    with _memory_cache_lock:
        if chat_id in _memory_cache:
            _memory_cache.move_to_end(chat_id)
            return _memory_cache[chat_id]
        _memory_cache[chat_id] = ConversationMemory(chat_id, chats_dir)
        while len(_memory_cache) > _MAX_MEMORY_CACHE:
            _memory_cache.popitem(last=False)
        return _memory_cache[chat_id]

def clear_cache(chat_id: str = None):
    with _memory_cache_lock:
        if chat_id:
            _memory_cache.pop(chat_id, None)
        else:
            _memory_cache.clear()
