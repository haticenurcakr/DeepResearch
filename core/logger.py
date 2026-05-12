# -*- coding: utf-8 -*-
"""
core/logger.py — Merkezi loglama modülü.

Kullanım:
    from core.logger import get_logger
    log = get_logger(__name__)
    log.info("Model yükleniyor...")
    log.warning("Chunk atlandı")
    log.error("Dosya okunamadı", exc_info=True)
"""
import logging
import os
import sys


def get_logger(name: str) -> logging.Logger:
    """
    Verilen isim için yapılandırılmış logger döner.
    Aynı isimle tekrar çağrılırsa var olanı döner (handler çoğalması olmaz).
    """
    logger = logging.getLogger(name)
    if logger.handlers:
        return logger

    logger.setLevel(_resolve_level())

    handler = logging.StreamHandler(sys.stdout)
    handler.setFormatter(logging.Formatter(
        fmt="%(asctime)s [%(levelname)-8s] %(name)s: %(message)s",
        datefmt="%H:%M:%S",
    ))
    logger.addHandler(handler)
    logger.propagate = False
    return logger


def _resolve_level() -> int:
    """LOG_LEVEL env var'dan seviye okur; yoksa INFO."""
    level_name = os.environ.get("LOG_LEVEL", "INFO").upper()
    return getattr(logging, level_name, logging.INFO)
