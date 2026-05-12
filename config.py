# -*- coding: utf-8 -*-
"""
config.py — Merkezi yapılandırma dosyası.
Tüm yollar, model ayarları ve sabitler buradan yönetilir.
"""
import os

# ── Temel Dizinler ─────────────────────────────────────────────────────────────
BASE_DIR   = os.path.dirname(os.path.abspath(__file__))
MODELS_DIR = os.path.join(BASE_DIR, "models")
UPLOAD_DIR = os.path.join(BASE_DIR, "uploads")
CHATS_DIR  = os.path.join(BASE_DIR, "chats")
FOLDERS_DIR = os.path.join(BASE_DIR, "folders")
AUDIO_DIR  = os.path.join(BASE_DIR, "static", "audio")
REPORTS_DIR = os.path.join(BASE_DIR, "static", "reports")

# ── İndeks Dosyaları (mutlak yollar) ──────────────────────────────────────────
_DATA_DIR  = os.path.join(BASE_DIR, "data")
INDEX_BIN  = os.path.join(_DATA_DIR, "faiss.index")
META_JSONL = os.path.join(_DATA_DIR, "chunks_meta.jsonl")
BM25_PKL   = os.path.join(_DATA_DIR, "bm25.pkl")

# ── Gömme Modeli ───────────────────────────────────────────────────────────────
# Önce yerel yola bakılır; yoksa HF önbelleği kontrol edilir.
# Kapalı ağda HF_HUB_OFFLINE=1 ayarlandığından indirme yapılmaz.
EMBED_MODEL_PATH     = os.path.join(MODELS_DIR, "e5-small")
EMBED_MODEL_FALLBACK = "intfloat/multilingual-e5-small"

# ── Yeniden Sıralama Modeli ────────────────────────────────────────────────────
# Yerel model varsa kullan; yoksa HF önbelleğinden yükle.
# Not: ms-marco modeli İngilizce ağırlıklı; çok dilli alternatif için
#      "cross-encoder/mmarco-mMiniLMv2-L12-H384-v1" tercih edilebilir.
RERANK_MODEL_PATH     = os.path.join(MODELS_DIR, "rerank-cross-encoder")
RERANK_MODEL_FALLBACK = "cross-encoder/ms-marco-MiniLM-L-6-v2"

# ── LLM Modelleri ──────────────────────────────────────────────────────────────
LLM_MODELS = {
    "qwen":  os.path.join(MODELS_DIR, "qwen2.5-1.5b-instruct-q4_k_m.gguf"),
    "llama": os.path.join(MODELS_DIR, "Llama-3.2-3B-Instruct-Q4_K_M.gguf"),
    "phi3":  os.path.join(MODELS_DIR, "Phi-3-mini-4k-instruct-q4.gguf"),
}
LLM_CTX        = 4096   # Modelin orijinal değeri — kararlılık için 3072'den geri yükseltildi
LLM_GPU_LAYERS = 0
LLM_THREADS    = max(2, (os.cpu_count() or 4) - 1)

# ── Parçalama (Chunking) ───────────────────────────────────────────────────────
CHUNK_CHARS   = 1000
CHUNK_OVERLAP = 150   # artırıldı: sınır bölgelerindeki bilgi kaybını azaltır

# ── Arama & Sıralama ──────────────────────────────────────────────────────────
CANDIDATE_K       = 50    # RRF için aday havuzu
SCORE_THRESHOLD   = -12.0 # reranker skor eşiği
MAX_CONTEXT_CHARS = 3000  # LLM bağlamına gönderilecek max karakter

# ── Uygulama ───────────────────────────────────────────────────────────────────
ALLOWED_EXT = {".pdf", ".docx", ".txt"}
MAX_FILE_MB  = 50
MAX_HISTORY  = 20

# ── İndeks Sürüm Kontrolü ─────────────────────────────────────────────────────
# Bu numarayı artır: tokenizer, chunk boyutu veya embedding modeli değiştiğinde
INDEX_VERSION = 3

# ── Çok Dilli Reranker (Türkçe için önerilen) ─────────────────────────────────
# Online ağda bir kez indir, models/ altına kaydet:
#   from sentence_transformers import CrossEncoder
#   CrossEncoder("cross-encoder/mmarco-mMiniLMv2-L12-H384-v1").save("models/rerank-mmarco")
RERANK_MULTILINGUAL_FALLBACK = "cross-encoder/mmarco-mMiniLMv2-L12-H384-v1"

# ── Paylaşımlı Klasör İzleme ──────────────────────────────────────────────────
# Kapalı ağda izlenecek klasörleri ekle, örn: [r"\\sunucu\belgeler"]
WATCH_DIRS: list = []
WATCH_POLL_INTERVAL = 30  # saniye
