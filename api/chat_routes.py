# -*- coding: utf-8 -*-
"""
api/chat_routes.py
──────────────────
Sohbet yönetimi, RAG sorgusu, yeniden üretme ve şablon endpointleri.
"""

import traceback
from datetime import datetime

from flask import jsonify, redirect, render_template, request, session, url_for

from config import CHATS_DIR, MAX_HISTORY
from core.task_manager import _cleanup_old_tasks, _new_task, _update_task, llm_lock
from core.model_manager import _model_status, _model_status_lock
from core.llm_runner import ask_llm_with_chunks as rag_qa_runner, get_context_token_info
from core.memory_manager import get_memory, clear_cache
from services.search_service import list_sources_for_ui, search_most_similar
from services.chat_service import (
    AVAILABLE_MODELS, PROMPT_TEMPLATES,
    append_chat_message, chat_path, generate_title, list_chats, load_chat, new_chat, save_chat, update_chat,
)
from services.folder_service import FOLDER_COLOR_COUNT, delete_folder as delete_folder_record, list_folders, load_folder, new_folder, save_folder

import os, threading
from config import INDEX_BIN


def register_chat_routes(app):

    folder_palette = [
        ("#ffdf70", "#ffc533", "#efa70b", "#f6c942", "#e4a713"),
        ("#b9e6ff", "#57b7f2", "#1687cc", "#7fcdf8", "#2999da"),
        ("#c8f4d5", "#69d88d", "#23a95a", "#8be9a7", "#36bd6c"),
        ("#f8c8d8", "#ee7fa2", "#cf4774", "#f3a4bd", "#dc5d86"),
        ("#d9cffb", "#a78bfa", "#7656d6", "#b8a5ff", "#8668e9"),
        ("#ffd0a1", "#fb923c", "#d76a16", "#ffb56d", "#e27a22"),
    ]

    def _folder_style(color_index: int = 0) -> str:
        body_a, body_b, body_c, tab_a, tab_b = folder_palette[color_index % FOLDER_COLOR_COUNT]
        return (
            f"--folder-body-a:{body_a};--folder-body-b:{body_b};"
            f"--folder-body-c:{body_c};--folder-tab-a:{tab_a};"
            f"--folder-tab-b:{tab_b};"
        )

    def _ensure_folder_colors(folders: list[dict]) -> list[dict]:
        max_index = max([int(f.get("color_index")) for f in folders if isinstance(f.get("color_index"), int)] or [-1])
        missing = [f for f in folders if not isinstance(f.get("color_index"), int)]
        missing.sort(key=lambda f: (f.get("created_at", ""), f.get("id", "")))
        for folder in missing:
            max_index += 1
            folder["color_index"] = max_index
            save_folder(folder)
        return folders

    def _date_label(created_at: str) -> str:
        if not created_at:
            return "Tarihsiz"
        try:
            return datetime.fromisoformat(created_at).strftime("%d.%m.%Y")
        except Exception:
            return created_at[:10]

    # ── Ana sayfa ─────────────────────────────────────────────────────────────
    @app.route("/", methods=["GET"])
    def home():
        chat_id = request.args.get("chat_id")
        if not chat_id:
            raw_chats = list_chats()
            cards = []
            for folder in _ensure_folder_colors(list_folders(raw_chats))[:12]:
                cards.append({
                    "id": folder["id"],
                    "title": folder.get("title", "Yeni Klasor"),
                    "date_label": _date_label(folder.get("created_at", "")),
                    "folder_style": _folder_style(folder.get("color_index", 0)),
                    "source_count": folder.get("source_count", 0),
                    "notebook_count": folder.get("notebook_count", 0),
                    "href": url_for("folder_page", folder_id=folder["id"]),
                    "delete_url": url_for("delete_folder", folder_id=folder["id"]),
                    "delete_title": "Klasoru sil",
                })
            return render_template(
                "dashboard.html",
                notebooks=cards,
                page_title="Klasorler",
                create_label="Yeni klasor olustur",
                create_url=url_for("new_folder_page"),
                empty_text="Henuz kayitli klasor yok. Yeni bir klasor olusturup icinde defterler acabilirsin.",
                delete_confirm="Bu klasor ve icindeki defterler silinsin mi?",
                parent_url="",
                parent_label="",
                source_count=sum(c.get("source_count", 0) for c in cards),
                chat_count=len(raw_chats),
            )

        if not chat_id or not os.path.exists(chat_path(chat_id)):
            return redirect(url_for("home"))
        session["active_chat_id"] = chat_id
        chat = load_chat(chat_id)
        folder_id = chat.get("folder_id")
        folder = load_folder(folder_id) if folder_id else None
        if not folder:
            return redirect(url_for("home"))
        session["active_folder_id"] = folder["id"]
        notebook_sources = folder.get("sources", [])
        same_folder_chats = [
            c for c in list_chats()
            if c.get("folder_id") == folder["id"]
        ]
        return render_template(
            "index.html",
            sources=notebook_sources,
            selected_source="",
            models=AVAILABLE_MODELS,
            selected_model="qwen",
            chat=chat,
            folder=folder,
            all_chats=same_folder_chats,
        )

    @app.route("/folder/<folder_id>")
    def folder_page(folder_id):
        folder = load_folder(folder_id)
        if not folder:
            return redirect(url_for("home"))
        session["active_folder_id"] = folder_id
        folder_chats = [
            c for c in list_chats()
            if c.get("folder_id") == folder_id
        ]
        if folder_chats:
            chat_id = folder_chats[0]["id"]
        else:
            chat = new_chat(folder_id)
            chat_id = chat["id"]
        session["active_chat_id"] = chat_id
        return redirect(url_for("home", chat_id=chat_id))

    # ── Yeni / değiştir / sil / yeniden adlandır ─────────────────────────────
    @app.route("/new_chat", methods=["POST"])
    def create_new_chat():
        folder_id = request.form.get("folder_id") or session.get("active_folder_id")
        if not load_folder(folder_id):
            return jsonify({"error": "Klasor bulunamadi."}), 404
        chat = new_chat(folder_id)
        session["active_chat_id"] = chat["id"]
        session["active_folder_id"] = folder_id
        return jsonify({"chat_id": chat["id"], "title": chat["title"]})

    @app.route("/switch_chat/<chat_id>", methods=["GET"])
    def switch_chat(chat_id):
        if os.path.exists(chat_path(chat_id)):
            session["active_chat_id"] = chat_id
        return redirect(url_for("home", chat_id=chat_id))

    @app.route("/new_chat_page")
    def new_chat_page():
        folder_id = request.args.get("folder_id") or session.get("active_folder_id")
        if not load_folder(folder_id):
            return redirect(url_for("home"))
        chat = new_chat(folder_id)
        session["active_chat_id"] = chat["id"]
        session["active_folder_id"] = folder_id
        return redirect(url_for("home", chat_id=chat["id"]))

    @app.route("/new_folder_page")
    def new_folder_page():
        session.pop("active_chat_id", None)
        session.pop("active_folder_id", None)
        folder = new_folder()
        session["active_folder_id"] = folder["id"]
        return redirect(url_for("folder_page", folder_id=folder["id"]))

    @app.route("/delete_folder/<folder_id>", methods=["POST"])
    def delete_folder(folder_id):
        raw_chats = list_chats()
        for c in raw_chats:
            if c.get("folder_id") == folder_id:
                p = chat_path(c["id"])
                if os.path.exists(p):
                    os.remove(p)
                clear_cache(c["id"])
        ok = delete_folder_record(folder_id)
        if session.get("active_folder_id") == folder_id:
            session.pop("active_folder_id", None)
            session.pop("active_chat_id", None)
        return jsonify({"ok": ok})

    @app.route("/delete_chat/<chat_id>", methods=["POST"])
    def delete_chat(chat_id):
        chat = load_chat(chat_id)
        folder_id = chat.get("folder_id") if chat else session.get("active_folder_id")
        p = chat_path(chat_id)
        if os.path.exists(p):
            os.remove(p)
        clear_cache(chat_id)
        if session.get("active_chat_id") == chat_id:
            session.pop("active_chat_id", None)
        next_chat_id = None
        if folder_id:
            remaining = [
                c for c in list_chats()
                if c.get("folder_id") == folder_id and c.get("id") != chat_id
            ]
            if remaining:
                next_chat_id = remaining[0]["id"]
            elif load_folder(folder_id):
                next_chat = new_chat(folder_id)
                next_chat_id = next_chat["id"]
            if next_chat_id:
                session["active_folder_id"] = folder_id
                session["active_chat_id"] = next_chat_id
        return jsonify({"ok": True, "next_chat_id": next_chat_id, "folder_id": folder_id})

    @app.route("/rename_folder/<folder_id>", methods=["POST"])
    def rename_folder(folder_id):
        new_title = request.form.get("title", "").strip()
        folder = load_folder(folder_id)
        if folder and new_title:
            folder["title"] = new_title[:80]
            save_folder(folder)
            return jsonify({"ok": True, "title": folder["title"]})
        return jsonify({"error": "Klasor adi kaydedilemedi."}), 400

    @app.route("/rename_chat/<chat_id>", methods=["POST"])
    def rename_chat(chat_id):
        new_title = request.form.get("title", "").strip()
        chat = load_chat(chat_id)
        if chat and new_title:
            chat["title"] = new_title
            save_chat(chat)
            return jsonify({"ok": True, "title": new_title})
        return jsonify({"error": "Hata"}), 400

    @app.route("/get_chat_title/<chat_id>")
    def get_chat_title(chat_id):
        chat = load_chat(chat_id)
        if chat:
            return jsonify({"title": chat.get("title", "Yeni Defter")})
        return jsonify({"title": "Yeni Defter"})

    @app.route("/clear_history", methods=["POST"])
    def clear_history():
        chat_id = session.get("active_chat_id")
        if chat_id:
            def _clear(chat: dict):
                chat["messages"] = []
                chat["summary"] = ""
                return chat
            update_chat(chat_id, _clear)
            clear_cache(chat_id)
        return "", 204

    # ── Podcast özeti sohbete kaydet ─────────────────────────────────────────
    @app.route("/save_podcast_to_chat", methods=["POST"])
    def save_podcast_to_chat():
        create_new = request.form.get("new_chat") == "1"
        chat_id = None
        if create_new:
            folder_id = session.get("active_folder_id")
            if not load_folder(folder_id):
                return jsonify({"error": "Klasor bulunamadi"}), 404
            chat = new_chat(folder_id)
            chat_id = chat["id"]
        else:
            chat_id = request.form.get("chat_id") or session.get("active_chat_id")
        summary = request.form.get("summary", "").strip()
        if not chat_id or not summary:
            return jsonify({"error": "Eksik parametre"}), 400
        chat = load_chat(chat_id)
        if not chat:
            return jsonify({"error": "Sohbet bulunamadi"}), 404
        messages = chat.get("messages", [])
        messages.append({"role": "user",  "content": "Podcast metni oluşturuldu.",
                         "time": datetime.now().strftime("%H:%M")})
        messages.append({"role": "assistant",
                         "content": f"**Podcast Metni**\n\n{summary}",
                         "time": datetime.now().strftime("%H:%M"), "model": "podcast"})
        if len(messages) <= 2:
            chat["title"] = request.form.get("title", "").strip() or "Podcast Metni"
        chat["messages"] = messages[-MAX_HISTORY:]
        save_chat(chat)
        return jsonify({"ok": True, "chat_id": chat_id, "title": chat.get("title", "Podcast Metni")})

    # ── Şablonlar ─────────────────────────────────────────────────────────────
    @app.route("/prompt_templates", methods=["GET"])
    def prompt_templates():
        return jsonify(PROMPT_TEMPLATES)

    @app.route("/rag_task_start", methods=["POST"])
    def rag_task_start():
        query = request.form.get("query", "").strip()
        topk = request.form.get("topk_rag", "").strip()
        source = request.form.get("source", "")
        model_key = request.form.get("model", "qwen")
        chat_id = request.form.get("chat_id") or session.get("active_chat_id")

        if not query:
            return jsonify({"error": "Lutfen bir soru girin."}), 400
        if model_key not in ("qwen", "llama", "phi3"):
            model_key = "qwen"
        if not topk or topk.lower() in ("auto", "otomatik"):
            topk_int = None
        else:
            try:
                topk_int = max(1, min(20, int(topk)))
            except Exception:
                topk_int = None

        chat = load_chat(chat_id) if chat_id else None
        if not chat:
            return jsonify({"error": "Defter bulunamadi."}), 404
        folder = load_folder(chat.get("folder_id"))
        if not folder:
            return jsonify({"error": "Klasor bulunamadi."}), 404

        chat_id = chat["id"]
        session["active_chat_id"] = chat_id
        session["active_folder_id"] = folder["id"]

        mem = get_memory(chat_id, CHATS_DIR)
        is_first = mem.is_empty()
        messages = chat.get("messages", [])
        history_for_llm = [
            m for m in messages[-10:]
            if m.get("role") in ("user", "assistant")
        ]
        source_filter = source or ",".join(folder.get("sources", [])) or "__no_sources__"
        if source_filter == "__no_sources__":
            return jsonify({"error": "Bu defterde soru-cevap icin kaynak belge yok."}), 400
        user_message = {
            "role": "user",
            "content": query,
            "time": datetime.now().strftime("%H:%M"),
        }
        messages.append(user_message)
        append_chat_message(chat_id, user_message)

        _cleanup_old_tasks()
        tid = _new_task("qa", title=query[:60] or "Soru-cevap", chat_id=chat_id, folder_id=folder["id"])
        _update_task(tid, status="queued", progress="Soru arka plana alindi...")

        def _run_qa_task():
            collected = []
            try:
                _update_task(tid, status="waiting", progress="LLM sirasi bekleniyor...")
                with llm_lock:
                    _update_task(tid, status="running", progress="Cevap uretiliyor...")
                    for chunk in rag_qa_runner(
                        query,
                        top_k=topk_int,
                        source_filter=source_filter,
                        model_key=model_key,
                        history=history_for_llm,
                        memory_context=mem.get_context_block(),
                    ):
                        collected.append(chunk)
                    with _model_status_lock:
                        _model_status.update(state="ready", model=model_key, error=None)

                full = "".join(collected)
                title = None
                if is_first:
                    try:
                        title = generate_title(query, model_key)
                        mem.title = title
                    except Exception as te:
                        print(f"[rag_task_start] baslik uretilemedi: {te}")
                saved_chat = append_chat_message(chat_id, {
                    "role": "assistant",
                    "content": full,
                    "time": datetime.now().strftime("%H:%M"),
                    "model": model_key,
                }, title=title)
                if not saved_chat:
                    _update_task(tid, status="error", error="Defter silinmis.")
                    return
                try:
                    mem.add("user", query, model=model_key)
                    mem.add("assistant", full, model=model_key)
                except Exception as me:
                    print(f"[rag_task_start] hafiza kaydi hatasi: {me}")
                _update_task(
                    tid,
                    status="done",
                    progress="Hazir",
                    result={"text": full, "chat_id": chat_id},
                )
            except Exception as e:
                print(f"[rag_task_start] hatasi: {e}")
                traceback.print_exc()
                _update_task(tid, status="error", error=str(e))

        threading.Thread(target=_run_qa_task, daemon=True).start()
        return jsonify({"ok": True, "task_id": tid, "chat_id": chat_id})

    # ── RAG akış sorgusu ─────────────────────────────────────────────────────
    @app.route("/rag_stream", methods=["POST"])
    def do_rag_qa_stream():
        from flask import Response, stream_with_context
        query     = request.form.get("query", "").strip()
        topk      = request.form.get("topk_rag", "").strip()
        source    = request.form.get("source", "")
        model_key = request.form.get("model", "qwen")
        chat_id   = request.form.get("chat_id") or session.get("active_chat_id")

        if not query:
            return "Lütfen bir soru girin."
        if model_key not in ("qwen", "llama", "phi3"):
            model_key = "qwen"
        if not topk or topk.lower() in ("auto", "otomatik"):
            topk_int = None
        else:
            try:
                topk_int = max(1, min(20, int(topk)))
            except Exception:
                topk_int = None

        chat = load_chat(chat_id) if chat_id else None
        if not chat:
            return "Defter bulunamadi.", 404
        chat_id = chat["id"]
        folder = load_folder(chat.get("folder_id"))
        if not folder:
            return "Klasor bulunamadi.", 404
        session["active_folder_id"] = folder["id"]
        notebook_source_filter = source or ",".join(folder.get("sources", []))
        if not notebook_source_filter:
            return "Bu defterde soru-cevap icin kaynak belge yok.", 400

        mem      = get_memory(chat_id, CHATS_DIR)
        is_first = mem.is_empty()

        messages = chat.get("messages", [])
        user_message = {"role": "user", "content": query,
                        "time": datetime.now().strftime("%H:%M")}
        messages.append(user_message)
        append_chat_message(chat_id, user_message)
        history_for_llm = [m for m in messages[-11:-1] if m["role"] in ("user", "assistant")]
        collected = []

        def generate():
            lock_wait_notified = False
            stream_ok = True
            try:
                if not llm_lock.acquire(blocking=False):
                    yield "⏳ *Arka planda bir üretim sürüyor, sıra bekleniyor...*\n\n"
                    lock_wait_notified = True
                    llm_lock.acquire()
                try:
                    if lock_wait_notified:
                        yield "\x00__CLEAR__\x00"
                    for chunk in rag_qa_runner(
                        query, top_k=topk_int, source_filter=notebook_source_filter or "__no_sources__",
                        model_key=model_key, history=history_for_llm,
                        memory_context=mem.get_context_block(),
                    ):
                        collected.append(chunk)
                        yield chunk
                    with _model_status_lock:
                        _model_status.update(state="ready", model=model_key, error=None)
                finally:
                    try: llm_lock.release()
                    except RuntimeError: pass
            except Exception as e:
                stream_ok = False
                print(f"[rag_stream] hatası: {e}")
                traceback.print_exc()
                yield f"\n\n⚠️ Sunucu hatası: {e}"

            if stream_ok:
                def _post_save():
                    full = "".join(collected)
                    try:
                        title = None
                        if is_first:
                            try:
                                title = generate_title(query, model_key)
                                mem.title = title
                            except Exception as te:
                                print(f"[rag_stream] başlık üretilemedi: {te}")
                        append_chat_message(chat_id, {
                            "role": "assistant", "content": full,
                            "time": datetime.now().strftime("%H:%M"),
                            "model": model_key,
                        }, title=title)
                        mem.add("user",      query, model=model_key)
                        mem.add("assistant", full,  model=model_key)
                    except Exception as se:
                        print(f"[rag_stream] kayıt hatası: {se}")
                threading.Thread(target=_post_save, daemon=True).start()

        resp = Response(stream_with_context(generate()), mimetype="text/plain; charset=utf-8")
        resp.headers["Cache-Control"]     = "no-cache, no-store, must-revalidate"
        resp.headers["X-Accel-Buffering"] = "no"
        resp.headers["Connection"]        = "keep-alive"
        return resp

    # ── Token bilgisi ─────────────────────────────────────────────────────────
    @app.route("/token_info", methods=["POST"])
    def token_info():
        chat_id   = request.form.get("chat_id") or session.get("active_chat_id")
        question  = request.form.get("question", "")
        model_key = request.form.get("model", "qwen")
        chat      = load_chat(chat_id) if chat_id else None
        messages  = chat.get("messages", []) if chat else []
        try:
            folder = load_folder(chat.get("folder_id")) if chat else None
            src_filter = ",".join(folder.get("sources", [])) if folder else ""
            hits = search_most_similar(question, top_k=3, source_filter=src_filter) if question and src_filter and os.path.exists(INDEX_BIN) else []
            context_text = "\n".join([h["text"][:400] for h in hits])
        except Exception:
            context_text = ""
        info = get_context_token_info(model_key, context_text, question, messages[-10:])
        return jsonify(info)

    # ── Yeniden üret ─────────────────────────────────────────────────────────
    @app.route("/regenerate", methods=["POST"])
    def regenerate():
        from flask import Response, stream_with_context
        chat_id   = request.form.get("chat_id") or session.get("active_chat_id")
        model_key = request.form.get("model", "qwen")
        _topk_str = request.form.get("topk_rag", "").strip()
        try:
            topk = max(1, min(20, int(_topk_str))) if _topk_str else 10
        except (ValueError, TypeError):
            topk = 10
        source = request.form.get("source", "")

        chat = load_chat(chat_id) if chat_id else None
        if not chat:
            return "Sohbet bulunamadı.", 400
        messages = chat.get("messages", [])
        if messages and messages[-1]["role"] == "assistant":
            messages.pop()
        if not messages or messages[-1]["role"] != "user":
            return "Yeniden oluşturulacak soru bulunamadı.", 400
        question  = messages[-1]["content"]
        collected = []
        folder = load_folder(chat.get("folder_id"))
        if not folder:
            return "Klasor bulunamadi.", 404
        notebook_source_filter = source or ",".join(folder.get("sources", []))
        if not notebook_source_filter:
            return "Bu defterde yeniden uretim icin kaynak belge yok.", 400

        def generate():
            regen_ok = True
            try:
                mem_regen = get_memory(chat_id, CHATS_DIR)
                with llm_lock:
                    for chunk in rag_qa_runner(
                        question, top_k=topk, source_filter=notebook_source_filter or "__no_sources__",
                        model_key=model_key,
                        history=[m for m in messages[:-1][-10:] if m["role"] in ("user", "assistant")],
                        memory_context=mem_regen.get_context_block(),
                    ):
                        collected.append(chunk)
                        yield chunk
            except Exception as e:
                regen_ok = False
                print(f"[regenerate] hata: {e}")
                traceback.print_exc()
                yield f"\n\n⚠️ Sunucu hatası: {e}"

            if regen_ok:
                def _save():
                    try:
                        full = "".join(collected)
                        append_chat_message(chat_id, {
                            "role": "assistant", "content": full,
                            "time": datetime.now().strftime("%H:%M"),
                            "model": model_key,
                        }, pop_last_assistant=True)
                    except Exception as se:
                        print(f"[regenerate] kayıt hatası: {se}")
                threading.Thread(target=_save, daemon=True).start()

        resp = Response(stream_with_context(generate()), mimetype="text/plain; charset=utf-8")
        resp.headers["Cache-Control"]     = "no-cache, no-store, must-revalidate"
        resp.headers["X-Accel-Buffering"] = "no"
        resp.headers["Connection"]        = "keep-alive"
        return resp
