# -*- coding: utf-8 -*-
"""
api/diagram_routes.py
─────────────────────
Diyagram, görsel ve tablo render endpointleri:
  /generate_image    — yerel görsel üretimi
  /generate_diagram  — Mermaid diyagram üretimi
  /render_table      — LLM tablo çıktısını SVG'ye çevirir
"""

import json
import os
import traceback

from flask import jsonify, request, session

from config import BASE_DIR, INDEX_BIN, META_JSONL
from core.task_manager import llm_lock
from services.image_service import LocalImageGenerator, enrich_prompt_with_llm
from services.diagram_service import create_mermaid
from services.folder_service import load_folder

# Singleton — modül import edildiğinde bir kez başlatılır
_image_gen = None


def _get_image_gen() -> LocalImageGenerator:
    global _image_gen
    if _image_gen is None:
        _image_gen = LocalImageGenerator()
    return _image_gen


def _static_image_dir() -> str:
    return os.path.join(BASE_DIR, "static", "images")


def _static_url_for_path(path: str) -> str:
    rel = os.path.relpath(path, BASE_DIR) if os.path.isabs(path) else path
    return "/" + rel.replace("\\", "/")


def _safe_print_traceback():
    text = traceback.format_exc().encode("ascii", errors="backslashreplace").decode("ascii")
    print(text)


def register_diagram_routes(app):

    @app.route("/generate_image", methods=["POST"])
    def generate_image():
        user_prompt = request.form.get("prompt", "").strip()
        model_key   = request.form.get("model", "qwen")
        width       = int(request.form.get("width", 512))
        height      = int(request.form.get("height", 512))

        if not user_prompt:
            return jsonify({"error": "Prompt bos olamaz"}), 400
        if model_key not in ("qwen", "llama", "phi3"):
            model_key = "qwen"

        try:
            from services.search_service import search_most_similar
            source = request.form.get("source", "").strip()
            if not source:
                folder = load_folder(session.get("active_folder_id"))
                source = ",".join((folder or {}).get("sources", []))
            hits = search_most_similar(user_prompt, top_k=2, source_filter=source or None) if os.path.exists(INDEX_BIN) else []
            doc_context = "\n".join([h["text"][:300] for h in hits]) if hits else ""
            enriched = enrich_prompt_with_llm(user_prompt, doc_context, model_key)
            filepath = _get_image_gen().generate(
                enriched, width=width, height=height, steps=4,
                output_dir=_static_image_dir(),
            )
            return jsonify({"ok": True, "image_url": _static_url_for_path(filepath), "prompt_used": enriched})
        except Exception as e:
            _safe_print_traceback()
            return jsonify({"error": str(e)}), 500

    @app.route("/generate_diagram", methods=["POST"])
    def generate_diagram():
        try:
            prompt       = request.form.get("prompt", "").strip()
            model_key    = request.form.get("model", "qwen")
            source       = request.form.get("source", "").strip()
            forced_type  = request.form.get("diagram_type", "").strip() or None

            if not prompt:
                return jsonify({"success": False, "error": "Prompt bos olamaz"}), 400

            doc_context = ""
            if source and os.path.exists(META_JSONL):
                try:
                    texts = []
                    with open(META_JSONL, "r", encoding="utf-8") as f:
                        for line in f:
                            item = json.loads(line.strip())
                            if item.get("source", "") == source:
                                texts.append(item.get("text", ""))
                            if len(texts) >= 10:
                                break
                    doc_context = "\n".join(texts)[:2500]
                except Exception:
                    doc_context = ""

            full_prompt = prompt
            if doc_context:
                full_prompt = (
                    f"{prompt}\n\n"
                    "[BELGE BAĞLAMI - tek izinli bilgi kaynağıdır; sadece burada açıkça bulunan "
                    "terim, örnek, ilişki ve sırayı kullan; çıktı Türkçe olsun]\n"
                    f"{doc_context}"
                )

            with llm_lock:
                diagram = create_mermaid(full_prompt, model_key=model_key, forced_type=forced_type)
            return jsonify({"success": True, "diagram": diagram})
        except Exception as e:
            _safe_print_traceback()
            return jsonify({"success": False, "error": str(e)}), 500

    @app.route("/render_table", methods=["POST"])
    def render_table():
        """LLM cevabındaki [TABLO:tip]{json} bloğunu SVG'ye çevirir."""
        try:
            payload    = request.get_json(force=True)
            table_type = payload.get("table_type", "plain")
            data       = payload.get("data", {})
            svg_path   = _get_image_gen().generate_table(
                table_type=table_type, data=data, width=700,
                output_dir=_static_image_dir(),
            )
            return jsonify({"ok": True, "url": _static_url_for_path(svg_path)})
        except Exception as e:
            _safe_print_traceback()
            return jsonify({"ok": False, "error": str(e)}), 500
