# -*- coding: utf-8 -*-
"""
app.py — Uygulama bootstrap (ince katman)
─────────────────────────────────────────
Tüm iş mantığı ilgili modüllere taşındı:

  core/task_manager.py   → LLM kilidi, görev yönetimi
  core/model_manager.py  → Model durumu ve ön-yükleme
  services/chat_service.py   → Sohbet CRUD, başlık üretimi
  services/mindmap_service.py → Zihin haritası üretimi
  services/export_service.py  → Podcast / slayt arka-plan işleri
  api/chat_routes.py     → /, /rag_stream, /regenerate, ...
  api/document_routes.py → /upload, /delete_source, /rebuild_index
  api/mindmap_routes.py  → /generate_mindmap, /start_mindmap_task
  api/diagram_routes.py  → /generate_image, /generate_diagram, /render_table
  api/report_routes.py   → /podcast, /generate_slides
  api/system_routes.py   → /task_status, /task_list, /model_status, /system_health
"""

import logging as _logging
import os

from flask import Flask, jsonify, request

from config import AUDIO_DIR, CHATS_DIR, FOLDERS_DIR, REPORTS_DIR, UPLOAD_DIR, _DATA_DIR
from core.model_manager import _model_status, _model_status_lock

# ── API kayıt fonksiyonları ──────────────────────────────────────────────────
from api.chat_routes     import register_chat_routes
from api.diagram_routes  import register_diagram_routes
from api.document_routes import register_document_routes
from api.mindmap_routes  import register_mindmap_routes
from api.report_routes   import register_report_routes
from api.system_routes   import register_system_routes


# ── Werkzeug log filtresi ────────────────────────────────────────────────────
# /model_status her 5 sn'de bir çağrılır; terminali kirletmesin.
class _SilentPaths(_logging.Filter):
    _skip = ("/model_status", "/task_status/", "/task_list")
    def filter(self, record: _logging.LogRecord) -> bool:
        msg = record.getMessage()
        return not any(p in msg for p in self._skip)

_logging.getLogger("werkzeug").addFilter(_SilentPaths())


# ── Uygulama fabrikası ───────────────────────────────────────────────────────
def create_app() -> Flask:
    app = Flask(__name__)
    app.secret_key = os.environ.get("FLASK_SECRET_KEY", "dev-secret-gizli-anahtar-123")

    # Gerekli klasörleri oluştur
    for d in [UPLOAD_DIR, CHATS_DIR, FOLDERS_DIR, AUDIO_DIR, REPORTS_DIR, _DATA_DIR]:
        os.makedirs(d, exist_ok=True)

    # İndeks uyumluluk kontrolü
    try:
        from services.search_service import check_index_version
        check_index_version()
    except Exception:
        pass

    # Route gruplarını kaydet
    register_chat_routes(app)
    register_document_routes(app)
    register_mindmap_routes(app)
    register_diagram_routes(app)
    register_report_routes(app)
    register_system_routes(app)

    # ── Global hata yakalayıcı ───────────────────────────────────────────────
    @app.errorhandler(Exception)
    def _global_error_handler(e):
        json_paths = (
            "/generate_", "/task_", "/render_", "/model_status",
            "/system_health", "/token_info", "/prompt_templates",
            "/get_chat_title", "/task_list", "/delete_source",
            "/rebuild_index", "/new_chat", "/delete_chat",
            "/rename_chat", "/podcast", "/start_mindmap_task",
            "/rag_task_start", "/rename_folder",
        )
        try:
            from werkzeug.exceptions import HTTPException
            if isinstance(e, HTTPException):
                if request.path.startswith(json_paths):
                    return jsonify({"success": False, "ok": False, "error": e.description}), e.code
                return e
        except Exception:
            pass
        import traceback
        traceback.print_exc()
        if request.path.startswith(json_paths):
            return jsonify({"success": False, "error": str(e)}), 500
        return f"Sunucu hatası: {e}", 500

    return app


# ── Giriş noktası ────────────────────────────────────────────────────────────
if __name__ == "__main__":
    with _model_status_lock:
        _model_status.update(state="idle", model="qwen")
    print("-" * 60)
    print(" Sunucu baslatiliyor: http://127.0.0.1:5000")
    print(" Model ilk soruda yuklenecek (lazy).")
    print("-" * 60)
    create_app().run(debug=True, port=5000, use_reloader=False)
