# -*- coding: utf-8 -*-
"""
api/system_routes.py
────────────────────
Sistem durumu, görev takibi ve sağlık kontrol endpointleri:
  /task_status/<id>  — tek görevin anlık durumu
  /task_list         — tüm aktif/son biten görevler
  /model_status      — model yükleme durumu (UI polling)
  /system_health     — onboarding/sorun giderme için ayrıntılı bilgi
"""

import os

from flask import jsonify, request

from config import LLM_MODELS, INDEX_BIN, UPLOAD_DIR, MODELS_DIR
from core.task_manager import _cleanup_old_tasks, _get_task, _tasks, _tasks_lock
from core.model_manager import _model_status, _model_status_lock


def register_system_routes(app):

    @app.route("/task_status/<task_id>", methods=["GET"])
    def task_status(task_id):
        _cleanup_old_tasks()
        t = _get_task(task_id)
        if not t:
            return jsonify({"ok": False, "error": "Task not found"}), 404
        return jsonify({"ok": True, **t})

    @app.route("/task_list", methods=["GET"])
    def task_list():
        _cleanup_old_tasks()
        """Aktif + son biten task'ları döner (sayfa yenilemesi için)."""
        chat_id = request.args.get("chat_id", "").strip()
        folder_id = request.args.get("folder_id", "").strip()
        with _tasks_lock:
            tasks = sorted(_tasks.values(), key=lambda x: x.get("created_at", 0), reverse=True)
        if folder_id:
            tasks = [t for t in tasks if t.get("folder_id") == folder_id]
        if chat_id:
            tasks = [t for t in tasks if t.get("chat_id") == chat_id]
        return jsonify({"ok": True, "tasks": tasks[:10]})

    @app.route("/model_status")
    def model_status():
        """UI için model hazır mı polling endpointi."""
        with _model_status_lock:
            s = dict(_model_status)
        try:
            s["has_model_file"] = any(os.path.exists(p) for p in LLM_MODELS.values())
            s["has_index"]      = os.path.exists(INDEX_BIN)
            s["has_sources"]    = (
                os.path.isdir(UPLOAD_DIR) and bool(os.listdir(UPLOAD_DIR))
                if os.path.isdir(UPLOAD_DIR) else False
            )
            s["missing_models"] = [k for k, p in LLM_MODELS.items() if not os.path.exists(p)]
        except Exception as e:
            s["health_error"] = str(e)
        return jsonify(s)

    @app.route("/system_health")
    def system_health():
        """Onboarding/sorun giderme için ayrıntılı sistem sağlığı."""
        health = {
            "models_dir":        MODELS_DIR,
            "models_dir_exists": os.path.isdir(MODELS_DIR),
            "uploads_dir":       UPLOAD_DIR,
            "index_exists":      os.path.exists(INDEX_BIN),
            "models": {k: {"path": p, "exists": os.path.exists(p)} for k, p in LLM_MODELS.items()},
        }
        try:
            health["source_count"] = len(os.listdir(UPLOAD_DIR)) if os.path.isdir(UPLOAD_DIR) else 0
        except Exception:
            health["source_count"] = 0
        return jsonify(health)
