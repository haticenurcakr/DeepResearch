# -*- coding: utf-8 -*-
"""
Yerel TTS durumunu kontrol eder.

Not: Eski download_silero.py, artik calismayan Silero Turkce URL'sine
baglaniyordu. Guncel resmi Silero CE TTS listesinde Turkce model
bulunmadigi icin uygulama Piper Turkce modelini birincil yerel motor
olarak kullanir. Eger ileride uyumlu bir silero_tr.pt dosyasi edinilirse
models/silero_tr.pt yoluna koymak yeterlidir.
"""

from __future__ import annotations

import os

from config import MODELS_DIR


SILERO_PATH = os.path.join(MODELS_DIR, "silero_tr.pt")
PIPER_MODEL = os.path.join(MODELS_DIR, "piper", "tr_TR-dfki-medium.onnx")
PIPER_CONFIG = os.path.join(MODELS_DIR, "piper", "tr_TR-dfki-medium.onnx.json")


def _size(path: str) -> str:
    if not os.path.exists(path):
        return "yok"
    return f"{os.path.getsize(path) / 1_048_576:.1f} MB"


def main():
    print("Yerel TTS durumu")
    print("-" * 40)
    print(f"Silero TR : {SILERO_PATH} ({_size(SILERO_PATH)})")
    print(f"Piper ONNX: {PIPER_MODEL} ({_size(PIPER_MODEL)})")
    print(f"Piper JSON: {PIPER_CONFIG} ({_size(PIPER_CONFIG)})")
    print()

    if os.path.exists(SILERO_PATH):
        print("[OK] Silero dosyasi var. Podcast once Silero'yu deneyecek.")
    elif os.path.exists(PIPER_MODEL) and os.path.exists(PIPER_CONFIG):
        print("[OK] Piper Turkce hazir. Podcast tamamen offline calisir.")
        print("     Silero TR resmi kaynaktan bulunamadigi icin Piper birincil motor.")
    else:
        print("[UYARI] Yerel TTS modeli eksik. Piper dosyalarini models/piper icine ekleyin.")


if __name__ == "__main__":
    main()
