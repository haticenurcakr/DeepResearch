# -*- coding: utf-8 -*-
"""
api/mindmap_routes.py
─────────────────────
Zihin haritası endpointleri:
  /generate_mindmap    — senkron (geriye dönük uyumluluk)
  /start_mindmap_task  — arka-plan görevi başlatır
"""

import os
import threading
import traceback

from flask import jsonify, request, session

from core.task_manager import _cleanup_old_tasks, _new_task
from services.mindmap_service import _mindmap_core, _run_mindmap_task
from services.folder_service import load_folder


def register_mindmap_routes(app):

    def _folder_scoped_source(source: str, folder_id: str | None) -> str:
        source = (source or "").strip()
        if source:
            return source
        folder = load_folder(folder_id) if folder_id else None
        sources = [s for s in (folder or {}).get("sources", []) if s]
        return ",".join(sources) if sources else "__no_sources__"

    @app.route("/generate_mindmap", methods=["POST"])
    def generate_mindmap():
        """Belgeden Mermaid zihin haritası üretir (senkron — geriye dönük uyumluluk)."""
        try:
            source    = request.form.get("source", "").strip()
            model_key = request.form.get("model", "qwen")
            folder_id = request.form.get("folder_id") or session.get("active_folder_id")
            source = _folder_scoped_source(source, folder_id)
            if model_key not in ("qwen", "llama", "phi3"):
                model_key = "qwen"
            result = _mindmap_core(source, model_key)
            return jsonify({"success": True, **result})
        except Exception as e:
            print(traceback.format_exc())
            return jsonify({"success": False, "error": str(e)}), 500

    @app.route("/start_mindmap_task", methods=["POST"])
    def start_mindmap_task():
        """Zihin haritası üretimini arka planda başlatır, task_id döner."""
        source    = request.form.get("source", "").strip()
        model_key = request.form.get("model", "qwen")
        chat_id   = request.form.get("chat_id") or session.get("active_chat_id")
        folder_id = request.form.get("folder_id") or session.get("active_folder_id")
        source = _folder_scoped_source(source, folder_id)
        if model_key not in ("qwen", "llama", "phi3"):
            model_key = "qwen"
        _cleanup_old_tasks()
        src_label = os.path.splitext(source)[0].replace("_", " ")[:30] or "Belge"
        title = f"Zihin Haritası: {src_label}"
        tid = _new_task("mindmap", title=title, chat_id=chat_id, folder_id=folder_id)
        threading.Thread(
            target=_run_mindmap_task, args=(tid, source, model_key), daemon=True,
        ).start()
        return jsonify({"ok": True, "task_id": tid, "title": title, "type": "mindmap"})
