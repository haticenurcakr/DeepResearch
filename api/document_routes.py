# -*- coding: utf-8 -*-
"""
api/document_routes.py
──────────────────────
Belge yükleme, silme ve indeks yeniden oluşturma endpointleri.
"""

import os
import re
import traceback

from flask import flash, jsonify, redirect, request, session, url_for

from config import ALLOWED_EXT, MAX_FILE_MB, UPLOAD_DIR, INDEX_BIN, META_JSONL
from services.search_service import append_file, build_index_from_one, delete_source
from services.folder_service import attach_source, detach_source, list_folders, save_folder

_MAX_FILE_BYTES = MAX_FILE_MB * 1024 * 1024


def _safe_print_traceback():
    text = traceback.format_exc().encode("ascii", errors="backslashreplace").decode("ascii")
    print(text)


def is_allowed(fn: str) -> bool:
    return os.path.splitext(fn.lower())[1] in ALLOWED_EXT


def _safe_upload_name(filename: str) -> str:
    name = os.path.basename((filename or "").replace("\\", "/")).strip()
    stem, ext = os.path.splitext(name)
    if ext.lower() not in ALLOWED_EXT:
        return ""
    stem = re.sub(r"[^\w\s.-]", "_", stem, flags=re.UNICODE)
    stem = re.sub(r"\s+", "_", stem).strip("._- ")
    if not stem:
        return ""
    return f"{stem[:120]}{ext.lower()}"


def _unique_upload_path(filename: str) -> tuple[str, str]:
    stem, ext = os.path.splitext(filename)
    candidate = filename
    counter = 1
    while os.path.exists(os.path.join(UPLOAD_DIR, candidate)):
        candidate = f"{stem}_{counter}{ext}"
        counter += 1
    return candidate, os.path.join(UPLOAD_DIR, candidate)


def _incoming_file_size(file_storage) -> int | None:
    if request.content_length and request.content_length > _MAX_FILE_BYTES:
        return request.content_length
    stream = getattr(file_storage, "stream", None)
    if not stream:
        return None
    try:
        pos = stream.tell()
        stream.seek(0, os.SEEK_END)
        size = stream.tell()
        stream.seek(pos)
        return size
    except Exception:
        return None


def _home_redirect():
    chat_id = session.get("active_chat_id")
    if chat_id:
        return redirect(url_for("home", chat_id=chat_id))
    return redirect(url_for("home"))


def register_document_routes(app):

    @app.route("/upload", methods=["POST"])
    def upload():
        f = request.files.get("file")
        if not f or not f.filename:
            flash("Dosya seçmelisiniz.", "warning")
            return _home_redirect()
        if not is_allowed(f.filename):
            flash(f"Yalnızca {', '.join(sorted(ALLOWED_EXT))} yükleyin.", "warning")
            return _home_redirect()

        safe_name = _safe_upload_name(f.filename)
        if not safe_name:
            flash("Geçersiz dosya adı.", "warning")
            return _home_redirect()

        incoming_size = _incoming_file_size(f)
        if incoming_size is not None and incoming_size > _MAX_FILE_BYTES:
            flash(f"Dosya çok büyük (max {MAX_FILE_MB} MB).", "warning")
            return _home_redirect()

        safe_name, save_path = _unique_upload_path(safe_name)
        f.save(save_path)
        attach_source_name = safe_name

        try:
            index_exists = os.path.exists(INDEX_BIN) and os.path.exists(META_JSONL)
            if not index_exists:
                indexed_source = build_index_from_one(save_path)
                flash("İndeks kuruldu ve dosya eklendi.", "success")
            else:
                indexed_source = append_file(save_path)
                if indexed_source and indexed_source != safe_name:
                    if os.path.exists(save_path):
                        os.remove(save_path)
                    attach_source_name = indexed_source
                    flash("Ayni icerik zaten indeksli; mevcut kaynak deftere baglandi.", "info")
                else:
                    flash("Dosya mevcut indekse eklendi.", "success")
        except RuntimeError as e:
            if os.path.exists(save_path): os.remove(save_path)
            flash(f"İndeksleme hatası: {e}", "danger")
        except Exception as e:
            if os.path.exists(save_path): os.remove(save_path)
            _safe_print_traceback()
            flash(f"Beklenmedik hata: {e}", "danger")

        chat_id = session.get("active_chat_id")
        folder_id = session.get("active_folder_id")
        if folder_id and (os.path.exists(save_path) or attach_source_name != safe_name):
            attach_source(folder_id, attach_source_name)
        if chat_id:
            return redirect(url_for("home", chat_id=chat_id))
        return _home_redirect()

    @app.route("/delete_source", methods=["POST"])
    def do_delete_source():
        source_name = request.form.get("source", "").strip()
        if not source_name:
            return jsonify({"error": "Kaynak adi belirtilmedi."}), 400
        try:
            folder_id = session.get("active_folder_id")
            detached = detach_source(folder_id, source_name) if folder_id else False
            deleted = delete_source(source_name)
            for folder in list_folders():
                sources = folder.get("sources", [])
                if source_name in sources:
                    folder["sources"] = [s for s in sources if s != source_name]
                    save_folder(folder)
            if detached or deleted:
                return jsonify({"ok": True})
            return jsonify({"error": "Bu dosyada bulunamadi."}), 404
        except Exception as e:
            _safe_print_traceback()
            return jsonify({"error": str(e)}), 500

    @app.route("/rebuild_index", methods=["POST"])
    def rebuild_index():
        try:
            from services.search_service import build_index_full
            from config import INDEX_BIN as _IB, META_JSONL as _MJ, BM25_PKL
            for fp in [_IB, _MJ, BM25_PKL]:
                if os.path.exists(fp): os.remove(fp)
            build_index_full(UPLOAD_DIR)
            return jsonify({"ok": True, "message": "İndeks yeniden oluşturuldu."})
        except Exception as e:
            _safe_print_traceback()
            return jsonify({"ok": False, "error": str(e)}), 500
