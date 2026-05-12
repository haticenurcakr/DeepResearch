# -*- coding: utf-8 -*-
"""
core/model_manager.py
─────────────────────
Model ön-yükleme durumu ve yardımcı fonksiyonlar.

_model_status  — UI polling endpointi (/model_status) için paylaşılan durum dict'i.
_preload_model_async — sunucu başlarken arka planda model yükler; UI donmaz.
"""

import threading

from core.logger import get_logger

log = get_logger(__name__)

# ── Paylaşılan model durum sözlüğü ───────────────────────────────────────────
_model_status: dict = {"state": "idle", "model": None, "error": None}
_model_status_lock   = threading.Lock()


def _preload_model_async(model_key: str = "qwen"):
    """Sunucu başlarken modeli arka planda yükle — ilk soruda UI donmasın."""
    def _worker():
        from core.llm_runner import get_model
        try:
            with _model_status_lock:
                _model_status.update(state="loading", model=model_key, error=None)
            log.info("[preload] %s yükleniyor...", model_key)
            get_model(model_key)
            with _model_status_lock:
                _model_status.update(state="ready", model=model_key, error=None)
            log.info("[preload] %s hazır.", model_key)
        except Exception as e:
            log.error("[preload] HATA: %s", e, exc_info=True)
            with _model_status_lock:
                _model_status.update(state="error", model=model_key, error=str(e))

    t = threading.Thread(target=_worker, daemon=True)
    t.start()
