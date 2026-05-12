# -*- coding: utf-8 -*-
from __future__ import annotations
"""
core/task_manager.py
────────────────────
Merkezi arka-plan görev yöneticisi.

• llm_lock   — llama.cpp thread-safe değil; LLM çağrıları serialize edilir.
• _tasks     — aktif / tamamlanmış görevlerin anlık görüntüsü.
• _new_task / _update_task / _get_task / _cleanup_old_tasks — CRUD yardımcıları.
"""

import threading
import time
import uuid

# ── Paylaşılan kilit: tek seferde yalnızca bir LLM çağrısı ──────────────────
llm_lock = threading.RLock()

# ── Görev deposu ─────────────────────────────────────────────────────────────
_tasks: dict[str, dict] = {}
_tasks_lock = threading.Lock()


def _new_task(task_type: str, title: str = "", **extra_fields) -> str:
    """Yeni bir görev kaydı oluşturur ve ID'sini döner."""
    tid = uuid.uuid4().hex[:12]
    with _tasks_lock:
        _tasks[tid] = {
            "id":         tid,
            "type":       task_type,
            "title":      title,
            "status":     "queued",
            "progress":   "Sıraya alındı...",
            "result":     None,
            "error":      None,
            "created_at": time.time(),
            **extra_fields,
        }
    return tid


def _new_task_once(task_type: str, title: str = "", dedupe_key: str = "", **extra_fields) -> tuple[str, bool]:
    """Aynı dedupe_key ile aktif görev varsa onu döner; yoksa yeni görev oluşturur."""
    if not dedupe_key:
        return _new_task(task_type, title, **extra_fields), True

    with _tasks_lock:
        for tid, task in _tasks.items():
            if (
                task.get("type") == task_type
                and task.get("dedupe_key") == dedupe_key
                and task.get("status") not in ("done", "error")
            ):
                return tid, False

        tid = uuid.uuid4().hex[:12]
        _tasks[tid] = {
            "id":         tid,
            "type":       task_type,
            "title":      title,
            "status":     "queued",
            "progress":   "Sıraya alındı...",
            "result":     None,
            "error":      None,
            "created_at": time.time(),
            "dedupe_key": dedupe_key,
            **extra_fields,
        }
        return tid, True


def _update_task(tid: str, **fields):
    """Var olan görevin alanlarını günceller."""
    with _tasks_lock:
        if tid in _tasks:
            _tasks[tid].update(fields)


def _get_task(tid: str) -> dict | None:
    """Görev kaydının kopyasını döner; bulunamazsa None."""
    with _tasks_lock:
        t = _tasks.get(tid)
        return dict(t) if t else None


def _cleanup_old_tasks(max_age_sec: int = 3600):
    """Süresi geçmiş done/error görevleri hafızadan temizler."""
    now = time.time()
    with _tasks_lock:
        old = [
            k for k, v in _tasks.items()
            if v.get("status") in ("done", "error")
            and now - v.get("created_at", now) > max_age_sec
        ]
        for k in old:
            _tasks.pop(k, None)
