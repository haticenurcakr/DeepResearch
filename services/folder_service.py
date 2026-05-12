# -*- coding: utf-8 -*-
from __future__ import annotations

import json
import os
import uuid
from datetime import datetime

from config import FOLDERS_DIR

DEFAULT_FOLDER_ID = ""
FOLDER_COLOR_COUNT = 6


def _ensure_dir():
    os.makedirs(FOLDERS_DIR, exist_ok=True)


def folder_path(folder_id: str) -> str:
    _ensure_dir()
    return os.path.join(FOLDERS_DIR, f"{folder_id}.json")


def ensure_default_folder() -> dict:
    folder = new_folder("Yeni Klasor")
    return folder


def load_folder(folder_id: str) -> dict | None:
    if not folder_id or folder_id == "default":
        return None
    p = folder_path(folder_id)
    if not os.path.exists(p):
        return None
    with open(p, "r", encoding="utf-8-sig") as f:
        folder = json.load(f)
    folder.setdefault("sources", [])
    return folder


def save_folder(folder: dict):
    _ensure_dir()
    folder.setdefault("sources", [])
    with open(folder_path(folder["id"]), "w", encoding="utf-8") as f:
        json.dump(folder, f, ensure_ascii=False, indent=2)


def _next_color_index() -> int:
    indexes = []
    _ensure_dir()
    for fn in os.listdir(FOLDERS_DIR):
        if not fn.endswith(".json") or fn == "default.json":
            continue
        try:
            with open(os.path.join(FOLDERS_DIR, fn), "r", encoding="utf-8-sig") as f:
                value = json.load(f).get("color_index")
            if isinstance(value, int):
                indexes.append(value)
        except Exception:
            continue
    return (max(indexes) + 1) if indexes else 0


def new_folder(title: str = "Yeni Klasor") -> dict:
    folder = {
        "id": uuid.uuid4().hex[:10],
        "title": title,
        "created_at": datetime.now().isoformat(),
        "sources": [],
        "color_index": _next_color_index(),
    }
    save_folder(folder)
    return folder


def list_folders(chats: list[dict] | None = None) -> list[dict]:
    _ensure_dir()
    folders = []
    for fn in os.listdir(FOLDERS_DIR):
        if not fn.endswith(".json"):
            continue
        if fn == "default.json":
            continue
        try:
            folder = load_folder(fn[:-5])
            if folder:
                folders.append(folder)
        except Exception:
            pass
    if chats is not None:
        for folder in folders:
            folder_id = folder["id"]
            folder_chats = [
                c for c in chats
                if c.get("folder_id") == folder_id
            ]
            folder["notebook_count"] = len(folder_chats)
            folder["source_count"] = len(folder.get("sources", []))
    return sorted(folders, key=lambda x: x.get("created_at", ""), reverse=True)


def delete_folder(folder_id: str) -> bool:
    if not folder_id:
        return False
    p = folder_path(folder_id)
    if os.path.exists(p):
        os.remove(p)
        return True
    return False


def attach_source(folder_id: str, source_name: str) -> bool:
    folder = load_folder(folder_id) if folder_id else None
    if not folder:
        return False
    sources = folder.setdefault("sources", [])
    if source_name not in sources:
        sources.append(source_name)
        save_folder(folder)
    return True


def detach_source(folder_id: str, source_name: str) -> bool:
    folder = load_folder(folder_id)
    if not folder:
        return False
    sources = folder.setdefault("sources", [])
    if source_name not in sources:
        return False
    folder["sources"] = [s for s in sources if s != source_name]
    save_folder(folder)
    return True
