# -*- coding: utf-8 -*-
r"""
utils/folder_watcher.py — Paylaşımlı Klasör İzleyici (Kapalı Ağ)
-----------------------------------------------------------------
WATCH_DIRS içindeki klasörleri periyodik olarak tarar.
Yeni veya değişmiş belgeler otomatik olarak indekse eklenir.

Kullanım (app.py'den):
    from utils.folder_watcher import start_watcher
    start_watcher()   # arka planda başlatır

Config (config.py):
    WATCH_DIRS = [r"\\sunucu\belgeler", r"C:\paylaşılan"]
    WATCH_POLL_INTERVAL = 30  # saniye
"""
import os
import time
import shutil
import threading

from config import WATCH_DIRS, WATCH_POLL_INTERVAL, UPLOAD_DIR, ALLOWED_EXT


def _should_process(fname: str) -> bool:
    return any(fname.lower().endswith(ext) for ext in ALLOWED_EXT)


def _scan_once():
    """Tüm WATCH_DIRS klasörlerini bir kez tarar ve yeni/değişmiş dosyaları işler."""
    if not WATCH_DIRS:
        return

    try:
        from services.search_service import _load_meta, _file_hash, append_file
    except Exception as e:
        print(f"⚠️  Watcher: search_service yüklenemedi: {e}")
        return

    indexed_hashes = {m.get("source", ""): m.get("content_hash", "") for m in _load_meta()}

    for watch_dir in WATCH_DIRS:
        if not os.path.isdir(watch_dir):
            print(f"⚠️  Watcher: klasör bulunamadı: {watch_dir}")
            continue

        for fname in os.listdir(watch_dir):
            if not _should_process(fname):
                continue

            src_path = os.path.join(watch_dir, fname)
            try:
                fhash = _file_hash(src_path)
            except Exception as e:
                print(f"⚠️  Watcher: hash hesaplanamadı ({fname}): {e}")
                continue

            if indexed_hashes.get(fname) == fhash:
                continue

            dest = os.path.join(UPLOAD_DIR, fname)
            try:
                shutil.copy2(src_path, dest)
                append_file(dest, original_path=src_path)
                print(f"📂 Watcher: '{fname}' işlendi ({watch_dir}).")
            except Exception as e:
                print(f"⚠️  Watcher: '{fname}' işlenemedi: {e}")


def _watcher_loop():
    print(f"👁  Klasör izleyici başladı. Klasörler: {WATCH_DIRS}, Aralık: {WATCH_POLL_INTERVAL}s")
    while True:
        try:
            _scan_once()
        except Exception as e:
            print(f"⚠️  Watcher döngü hatası: {e}")
        time.sleep(WATCH_POLL_INTERVAL)


_watcher_thread: threading.Thread | None = None

def start_watcher():
    """
    Arka plan tarama thread'ini başlatır.
    WATCH_DIRS boşsa hiçbir şey yapmaz.
    Birden fazla çağrıda sadece bir thread başlar.
    """
    global _watcher_thread
    if not WATCH_DIRS:
        return
    if _watcher_thread and _watcher_thread.is_alive():
        return
    _watcher_thread = threading.Thread(target=_watcher_loop, daemon=True, name="FolderWatcher")
    _watcher_thread.start()
