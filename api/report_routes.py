# -*- coding: utf-8 -*-
"""
api/report_routes.py
────────────────────
Sesli özet (podcast) ve slayt sunusu (slides) endpointleri.
Her ikisi de arka-plan görevi olarak çalışır.
"""

import threading

from flask import jsonify, request, session

from core.task_manager import _cleanup_old_tasks, _new_task_once
from services.export_service import _run_podcast_task, _run_slides_task, _run_word_report_task
from services.folder_service import load_folder


def register_report_routes(app):

    def _folder_scoped_source(source: str, folder_id: str | None) -> str:
        source = (source or "").strip()
        if source:
            return source
        folder = load_folder(folder_id) if folder_id else None
        if not folder:
            return ""
        sources = [s for s in folder.get("sources", []) if s]
        return ",".join(sources)

    @app.route("/podcast", methods=["POST"])
    def create_podcast():
        """Sesli özet üretimini arka planda başlatır, task_id döner."""
        source    = request.form.get("source", "")
        model_key = request.form.get("model", "qwen")
        chat_id   = request.form.get("chat_id") or session.get("active_chat_id")
        folder_id = request.form.get("folder_id") or session.get("active_folder_id")
        source    = _folder_scoped_source(source, folder_id)
        if not source:
            return jsonify({"error": "Bu defterde sesli özet için kaynak belge yok."}), 400
        if model_key not in ("qwen", "llama", "phi3"):
            model_key = "qwen"
        _cleanup_old_tasks()
        title = f"Sesli özet: {source or 'tüm belge'}"
        dedupe_key = f"{chat_id or ''}::{source.strip()}::{model_key}"
        tid, created = _new_task_once("podcast", title=title, dedupe_key=dedupe_key, chat_id=chat_id, folder_id=folder_id)
        if created:
            threading.Thread(
                target=_run_podcast_task, args=(tid, source, model_key), daemon=True,
            ).start()
        return jsonify({
            "ok": True,
            "task_id": tid,
            "title": title,
            "type": "podcast",
            "already_running": not created,
        })

    @app.route("/generate_slides", methods=["POST"])
    def generate_slides():
        """Sunum üretimini arka planda başlatır, task_id döner."""
        source            = request.form.get("source", "").strip()
        model_key         = request.form.get("model", "qwen")
        template          = request.form.get("template", "notebook")
        user_instructions = request.form.get("user_instructions", "").strip()
        chat_id           = request.form.get("chat_id") or session.get("active_chat_id")
        folder_id         = request.form.get("folder_id") or session.get("active_folder_id")
        source            = _folder_scoped_source(source, folder_id)

        if not source:
            return jsonify({"error": "Bu defterde sunum için kaynak belge yok."}), 400
        if model_key not in ("qwen", "llama", "phi3"):
            model_key = "qwen"
        _cleanup_old_tasks()
        title = f"Sunum: {source or 'tüm belge'}"
        dedupe_key = f"slides::{chat_id or ''}::{source}::{template}::{model_key}"
        tid, created = _new_task_once("slides", title=title, dedupe_key=dedupe_key, chat_id=chat_id, folder_id=folder_id)
        if created:
            threading.Thread(
                target=_run_slides_task,
                args=(tid, source, model_key, template, user_instructions, chat_id),
                daemon=True,
            ).start()
        return jsonify({"ok": True, "task_id": tid, "title": title, "type": "slides",
                        "already_running": not created})

    @app.route("/generate_report", methods=["POST"])
    def generate_report():
        """Seçili kaynaklardan Word (.docx) raporu üretir."""
        source = request.form.get("source", "").strip()
        model_key = request.form.get("model", "qwen")
        chat_id = request.form.get("chat_id") or session.get("active_chat_id")
        folder_id = request.form.get("folder_id") or session.get("active_folder_id")
        source = _folder_scoped_source(source, folder_id)
        if not source:
            return jsonify({"error": "Bu defterde rapor için kaynak belge yok."}), 400
        if model_key not in ("qwen", "llama", "phi3"):
            model_key = "qwen"
        _cleanup_old_tasks()
        title = f"Word raporu: {source or 'tüm belge'}"
        dedupe_key = f"report::{chat_id or ''}::{source}::{model_key}"
        tid, created = _new_task_once("report", title=title, dedupe_key=dedupe_key, chat_id=chat_id, folder_id=folder_id)
        if created:
            threading.Thread(
                target=_run_word_report_task, args=(tid, source, model_key), daemon=True,
            ).start()
        return jsonify({
            "ok": True,
            "task_id": tid,
            "title": title,
            "type": "report",
            "already_running": not created,
        })
