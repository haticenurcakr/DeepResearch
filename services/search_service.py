# -*- coding: utf-8 -*-
"""
services/search_service.py — Hibrit Arama (FAISS + BM25 + Reranker)
Sürüm 3 değişiklikleri:
  - İçerik hash'i ile yinelenen dosya tespiti (content_hash)
  - İndeks sürüm kontrolü (INDEX_VERSION)
  - BM25 artımlı güncelleme (_append_bm25): sadece yeni belgeleri tokenize eder
  - PDF ve DOCX tablo çıkarımı + markdown chunk'lar
  - append_file: hash tabanlı yeniden indexleme desteği
"""
import os, re, json, pickle, hashlib, shutil, tempfile, threading
import numpy as np
import faiss
from sentence_transformers import SentenceTransformer, CrossEncoder
from rank_bm25 import BM25Okapi

from core.logger import get_logger

log = get_logger(__name__)
_index_write_lock = threading.RLock()


def _index_write_locked(fn):
    def wrapper(*args, **kwargs):
        with _index_write_lock:
            return fn(*args, **kwargs)
    return wrapper


# ── FAISS I/O (Unicode-güvenli) ───────────────────────────────────────────────
# FAISS'in C kütüphanesi Windows'ta Türkçe karakter içeren yolları
# (ör. "Masaüstü") açamaz.  Çözüm: ASCII'li sistem temp klasörüne yaz,
# sonra Python shutil ile asıl Unicode konuma kopyala/taşı.
def _faiss_write(index: faiss.Index, path: str):
    tmp_fd, tmp_path = tempfile.mkstemp(suffix=".faiss")
    os.close(tmp_fd)
    try:
        faiss.write_index(index, tmp_path)
        shutil.copy2(tmp_path, path)
    finally:
        if os.path.exists(tmp_path):
            os.remove(tmp_path)

def _faiss_read(path: str) -> faiss.Index:
    tmp_fd, tmp_path = tempfile.mkstemp(suffix=".faiss")
    os.close(tmp_fd)
    try:
        shutil.copy2(path, tmp_path)
        return faiss.read_index(tmp_path)
    finally:
        if os.path.exists(tmp_path):
            os.remove(tmp_path)

from config import (
    EMBED_MODEL_PATH, EMBED_MODEL_FALLBACK,
    RERANK_MODEL_PATH, RERANK_MODEL_FALLBACK,
    INDEX_BIN, META_JSONL, BM25_PKL,
    CHUNK_CHARS, CHUNK_OVERLAP,
    CANDIDATE_K, UPLOAD_DIR, INDEX_VERSION,
)

os.environ["HF_HUB_OFFLINE"] = "1"
os.environ["TRANSFORMERS_OFFLINE"] = "1"

try: import pdfplumber
except ImportError: pdfplumber = None
try: from docx import Document as DocxDocument
except ImportError: DocxDocument = None


# ── Türkçe BM25 Tokenizer ─────────────────────────────────────────────────────
_TR_NORM = str.maketrans("üşğıöç", "usgioc")

def _tokenize_tr(text: str) -> list[str]:
    text = text.lower().translate(_TR_NORM)
    text = re.sub(r"[^\w\s]", " ", text)
    return [t for t in text.split() if len(t) > 1]


# ── Model Yükleme (Tek Seferlik) ──────────────────────────────────────────────
_embed_model  = None
_rerank_model = None

def get_embed_model() -> SentenceTransformer:
    global _embed_model
    if _embed_model is None:
        log.info("Embed modeli yukleniyor...")
        if os.path.exists(EMBED_MODEL_PATH):
            _embed_model = SentenceTransformer(EMBED_MODEL_PATH)
            log.info("Yerel embed modeli: %s", EMBED_MODEL_PATH)
        else:
            log.warning("Yerel yol bulunamadı (%s), HF önbelleği deneniyor...", EMBED_MODEL_PATH)
            try:
                _embed_model = SentenceTransformer(EMBED_MODEL_FALLBACK)
                log.info("HF onbelleginden yuklendi: %s", EMBED_MODEL_FALLBACK)
            except Exception as e:
                raise RuntimeError(
                    f"Embed modeli yüklenemedi. Modeli şuraya kopyalayın: {EMBED_MODEL_PATH}\nHata: {e}"
                )
    return _embed_model

def get_rerank_model() -> CrossEncoder:
    global _rerank_model
    if _rerank_model is None:
        log.info("Rerank modeli yukleniyor...")
        if os.path.exists(RERANK_MODEL_PATH):
            _rerank_model = CrossEncoder(RERANK_MODEL_PATH)
            log.info("Yerel rerank modeli: %s", RERANK_MODEL_PATH)
        else:
            try:
                _rerank_model = CrossEncoder(RERANK_MODEL_FALLBACK)
                log.info("Rerank modeli yuklendi: %s", RERANK_MODEL_FALLBACK)
            except Exception as e:
                raise RuntimeError(
                    f"Rerank modeli yüklenemedi. Modeli şuraya kopyalayın: {RERANK_MODEL_PATH}\nHata: {e}"
                )
    return _rerank_model


# ── Dosya Hash (İçerik Parmakizi) ────────────────────────────────────────────
def _file_hash(path: str) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        while True:
            chunk = f.read(65536)
            if not chunk:
                break
            h.update(chunk)
    return h.hexdigest()[:16]


# ── Belge Okuma ───────────────────────────────────────────────────────────────
def read_pdf(path: str) -> str:
    if pdfplumber is None:
        raise RuntimeError("pdfplumber kurulu değil: pip install pdfplumber")
    texts = []
    with pdfplumber.open(path) as pdf:
        for page in pdf.pages:
            t = page.extract_text()
            if t:
                texts.append(t)
    return "\n".join(texts)

def read_docx(path: str) -> str:
    if DocxDocument is None:
        raise RuntimeError("python-docx kurulu değil: pip install python-docx")
    doc = DocxDocument(path)
    return "\n".join(p.text for p in doc.paragraphs if p.text.strip())

def read_txt(path: str) -> str:
    with open(path, "r", encoding="utf-8", errors="ignore") as f:
        return f.read()

def load_text_any(path: str) -> str:
    low = path.lower()
    if low.endswith(".pdf"):  return read_pdf(path)
    if low.endswith(".docx"): return read_docx(path)
    return read_txt(path)


# ── Tablo Çıkarımı ────────────────────────────────────────────────────────────
def _table_to_markdown(rows: list) -> str:
    if not rows:
        return ""
    rows = [[str(c or "").strip().replace("\n", " ") for c in row] for row in rows]
    rows = [r for r in rows if any(c for c in r)]
    if not rows:
        return ""
    ncols = max(len(r) for r in rows)
    rows  = [r + [""] * (ncols - len(r)) for r in rows]
    lines = ["| " + " | ".join(rows[0]) + " |",
             "|" + "---|" * ncols]
    for row in rows[1:]:
        lines.append("| " + " | ".join(row) + " |")
    return "\n".join(lines)

def extract_tables_pdf(path: str) -> list[str]:
    if pdfplumber is None:
        return []
    results = []
    try:
        with pdfplumber.open(path) as pdf:
            for page in pdf.pages:
                for tbl in (page.extract_tables() or []):
                    md = _table_to_markdown(tbl)
                    if md and len(md) > 40:
                        results.append(md)
    except Exception as e:
        log.warning("PDF tablo çıkarımı başarısız (%s): %s", path, e)
    return results

def extract_tables_docx(path: str) -> list[str]:
    if DocxDocument is None:
        return []
    results = []
    try:
        doc = DocxDocument(path)
        for tbl in doc.tables:
            rows = [[cell.text.strip() for cell in row.cells] for row in tbl.rows]
            md = _table_to_markdown(rows)
            if md and len(md) > 40:
                results.append(md)
    except Exception as e:
        log.warning("DOCX tablo çıkarımı başarısız (%s): %s", path, e)
    return results


def advanced_clean(text: str) -> str:
    text = re.sub(r"(\w+)-\n(\w+)", r"\1\2", text)
    text = re.sub(r"\s+", " ", text)
    return text.strip()

def remove_references_section(text: str) -> str:
    patterns = [
        r"\n\s*REFERENCES\s*\n", r"\n\s*References\s*\n",
        r"\n\s*KAYNAKÇA\s*\n",   r"\n\s*Kaynakça\s*\n",
        r"\n\s*BIBLIOGRAPHY\s*\n",r"\n\s*Bibliography\s*\n",
        r"\n\s*KAYNAKLAR\s*\n",  r"\n\s*Kaynaklar\s*\n",
        r"\n\s*\[1\]",
    ]
    earliest = len(text)
    for pat in patterns:
        m = re.search(pat, text)
        if m and m.start() > len(text) * 0.4 and m.start() < earliest:
            earliest = m.start()
    if earliest < len(text):
        log.debug("Kaynakça kırpıldı (%d karakter)", len(text) - earliest)
        return text[:earliest]
    return text


# ── Parçalama ─────────────────────────────────────────────────────────────────
def make_chunks(text: str) -> list[str]:
    raw_paragraphs = re.split(r"\n{2,}", text)
    chunks: list[str] = []
    current = ""

    for para in raw_paragraphs:
        para = para.strip()
        if not para or len(para) < 30:
            continue
        if len(para) > CHUNK_CHARS:
            if current:
                chunks.append(current.strip())
                current = ""
            start = 0
            while start < len(para):
                end = start + CHUNK_CHARS
                if end < len(para):
                    last_space = para.rfind(" ", start, end)
                    if last_space > start:
                        end = last_space
                piece = para[start:end].strip()
                if len(piece) > 30:
                    chunks.append(piece)
                start = end - CHUNK_OVERLAP
                if start >= end:
                    start = end
        else:
            if len(current) + len(para) < CHUNK_CHARS:
                current = (current + " " + para).strip()
            else:
                if current:
                    chunks.append(current.strip())
                current = para

    if current:
        chunks.append(current.strip())
    return [c for c in chunks if len(c) > 30]


# ── Meta Yardımcıları ─────────────────────────────────────────────────────────
def _load_meta() -> list[dict]:
    if not os.path.exists(META_JSONL):
        return []
    with open(META_JSONL, "r", encoding="utf-8") as f:
        return [json.loads(l) for l in f if l.strip()]

def _already_indexed(source_name: str) -> bool:
    return any(m.get("source") == source_name for m in _load_meta())

def _already_indexed_by_hash(fhash: str) -> str | None:
    for m in _load_meta():
        if m.get("content_hash") == fhash:
            return m.get("source")
    return None


# ── İndeks Sürüm Kontrolü ─────────────────────────────────────────────────────
def check_index_version() -> bool:
    if not os.path.exists(BM25_PKL):
        return True
    try:
        with open(BM25_PKL, "rb") as f:
            data = pickle.load(f)
        version = data.get("version", 1)
        if version != INDEX_VERSION:
            log.warning(
                "İNDEKS UYUMSUZ: mevcut sürüm %d, beklenen %d. "
                "Belgeler yeniden yüklendiğinde veya /rebuild_index çağrıldığında güncellenir.",
                version, INDEX_VERSION,
            )
            return False
        return True
    except Exception as e:
        log.warning("İndeks sürüm kontrolü başarısız: %s", e)
        return False


# ── BM25 Yeniden Oluşturma (Silme / Tam Rebuild) ──────────────────────────────
def _rebuild_bm25(all_meta: list[dict]):
    """Tüm meta'dan BM25'i sıfırdan oluşturur — delete/rebuild sonrası kullanılır."""
    tok_corpus = [_tokenize_tr(m["text"]) for m in all_meta]
    bm25 = BM25Okapi(tok_corpus)
    with open(BM25_PKL, "wb") as f:
        pickle.dump({"bm25": bm25, "version": INDEX_VERSION, "corpus": tok_corpus}, f)


# ── BM25 Artımlı Güncelleme (Append) ─────────────────────────────────────────
def _append_bm25(new_meta: list[dict]):
    """
    Mevcut BM25 corpus'una yeni belgeleri ekler.
    Yalnızca yeni belgeler tokenize edilir; eski corpus pkl'dan yüklenir.
    """
    existing_corpus: list[list[str]] = []
    if os.path.exists(BM25_PKL):
        try:
            with open(BM25_PKL, "rb") as f:
                data = pickle.load(f)
            existing_corpus = data.get("corpus", [])
        except Exception as e:
            log.warning("BM25 pkl okunamadı, sıfırdan başlanıyor: %s", e)

    new_tokens = [_tokenize_tr(m["text"]) for m in new_meta]
    full_corpus = existing_corpus + new_tokens
    bm25 = BM25Okapi(full_corpus)
    with open(BM25_PKL, "wb") as f:
        pickle.dump({"bm25": bm25, "version": INDEX_VERSION, "corpus": full_corpus}, f)


# ── İndeks Yazma ──────────────────────────────────────────────────────────────
def _write_index(all_chunks: list[str], meta_data: list[dict], model: SentenceTransformer):
    prefixed = [f"passage: {c}" for c in all_chunks]
    embeddings = model.encode(
        prefixed,
        batch_size=32,
        normalize_embeddings=True,
        show_progress_bar=len(all_chunks) > 20,
    )
    index = faiss.IndexFlatIP(embeddings.shape[1])
    index.add(np.array(embeddings, dtype="float32"))
    _faiss_write(index, INDEX_BIN)

    _rebuild_bm25(meta_data)

    with open(META_JSONL, "w", encoding="utf-8") as f:
        for m in meta_data:
            f.write(json.dumps(m, ensure_ascii=False) + "\n")


# ── Kaynak Sil ────────────────────────────────────────────────────────────────
@_index_write_locked
def delete_source(source_name: str) -> bool:
    existing_meta = _load_meta()
    if not existing_meta:
        return False

    keep_meta   = [m for m in existing_meta if m["source"] != source_name]
    removed_cnt = len(existing_meta) - len(keep_meta)

    if removed_cnt == 0:
        log.warning("'%s' indekste bulunamadı.", source_name)
        return False

    log.info("'%s' siliniyor (%d parca)...", source_name, removed_cnt)

    if not keep_meta:
        for fp in [INDEX_BIN, META_JSONL, BM25_PKL]:
            if os.path.exists(fp):
                os.remove(fp)
        log.info("Indeks tamamen temizlendi.")
    else:
        for i, m in enumerate(keep_meta):
            m["id"] = i
        _write_index([m["text"] for m in keep_meta], keep_meta, get_embed_model())
        log.info("Indeks guncellendi (%d parca kaldi).", len(keep_meta))

    upload_path = os.path.join(UPLOAD_DIR, source_name)
    if os.path.exists(upload_path):
        os.remove(upload_path)
        log.info("Fiziksel dosya silindi: %s", upload_path)

    return True


# ── Tam İndeks (İlk Kurulum / Yeniden Oluşturma) ─────────────────────────────
@_index_write_locked
def build_index_full(data_dir: str = None):
    if data_dir is None:
        data_dir = UPLOAD_DIR
    os.makedirs(data_dir, exist_ok=True)

    files = [
        os.path.join(data_dir, fn)
        for fn in os.listdir(data_dir)
        if fn.lower().endswith((".pdf", ".docx", ".txt"))
    ]
    if not files:
        return existing_source

    log.info("⏳ Tam indeksleme başladı...")
    model = get_embed_model()
    all_chunks: list[str] = []
    meta_data:  list[dict] = []

    for fp in files:
        try:
            fhash    = _file_hash(fp)
            raw      = load_text_any(fp)
            raw      = remove_references_section(raw)
            clean    = advanced_clean(raw)
            chunks   = make_chunks(clean)
            abs_path = os.path.abspath(fp)
            src_name = os.path.basename(fp)

            for ch in chunks:
                meta_data.append({
                    "id":           len(meta_data),
                    "source":       src_name,
                    "file_path":    abs_path,
                    "content_hash": fhash,
                    "type":         "text",
                    "text":         ch,
                })
                all_chunks.append(ch)

            tables = _extract_tables_for_path(fp)
            for tbl_md in tables:
                meta_data.append({
                    "id":           len(meta_data),
                    "source":       src_name,
                    "file_path":    abs_path,
                    "content_hash": fhash,
                    "type":         "table",
                    "text":         tbl_md,
                })
                all_chunks.append(tbl_md)

        except Exception as e:
            log.error("Dosya indexleme hatası (%s): %s", fp, e, exc_info=True)

    if not all_chunks:
        return

    _write_index(all_chunks, meta_data, model)
    log.info("Tam indeks tamamlandi! (%d parca)", len(all_chunks))


def _extract_tables_for_path(fp: str) -> list[str]:
    low = fp.lower()
    if low.endswith(".pdf"):
        return extract_tables_pdf(fp)
    if low.endswith(".docx"):
        return extract_tables_docx(fp)
    return []


# ── Yeni Dosya Ekle (Artımlı) ─────────────────────────────────────────────────
@_index_write_locked
def append_file(path: str, original_path: str = None):
    """
    Yeni dosyayı mevcut indekse ekler.
    - Hash tabanlı yineleme tespiti: aynı içerik farklı adla gelirse atlanır.
    - Aynı ada, farklı içeriğe sahip dosya gelirse eski silinip yenisi eklenir.
    - BM25 artımlı güncelleme: yalnızca yeni belgeler tokenize edilir.
    """
    source_name = os.path.basename(path)
    fhash       = _file_hash(path)

    existing_source = _already_indexed_by_hash(fhash)
    if existing_source:
        return existing_source
    if existing_source:
        log.info("⏭️  '%s' (hash eşleşti: '%s') zaten indexli, atlanıyor.", source_name, existing_source)
        return

    if _already_indexed(source_name):
        log.info("🔄 '%s' içeriği değişmiş, yeniden indexleniyor...", source_name)
        delete_source(source_name)

    log.info("➕ Yeni dosya ekleniyor: %s", source_name)
    model = get_embed_model()

    try:
        raw    = load_text_any(path)
        raw    = remove_references_section(raw)
        clean  = advanced_clean(raw)
        chunks = make_chunks(clean)
    except Exception as e:
        log.error("Okuma hatası (%s): %s", path, e, exc_info=True)
        raise RuntimeError(f"'{source_name}' okunamadı: {e}")

    if not chunks:
        raise RuntimeError(f"'{source_name}' içinde metin bulunamadı.")

    abs_path = os.path.abspath(path)
    existing_meta = _load_meta()
    start_id      = len(existing_meta)

    new_chunks: list[str]  = []
    new_meta:   list[dict] = []

    for ch in chunks:
        new_meta.append({
            "id":            start_id + len(new_chunks),
            "source":        source_name,
            "file_path":     abs_path,
            "original_path": original_path or abs_path,
            "content_hash":  fhash,
            "type":          "text",
            "text":          ch,
        })
        new_chunks.append(ch)

    for tbl_md in _extract_tables_for_path(path):
        new_meta.append({
            "id":            start_id + len(new_chunks),
            "source":        source_name,
            "file_path":     abs_path,
            "original_path": original_path or abs_path,
            "content_hash":  fhash,
            "type":          "table",
            "text":          tbl_md,
        })
        new_chunks.append(tbl_md)

    prefixed = [f"passage: {c}" for c in new_chunks]
    new_embeddings = model.encode(
        prefixed,
        batch_size=32,
        normalize_embeddings=True,
        show_progress_bar=len(new_chunks) > 20,
    )

    if os.path.exists(INDEX_BIN):
        index = _faiss_read(INDEX_BIN)
        index.add(np.array(new_embeddings, dtype="float32"))
    else:
        index = faiss.IndexFlatIP(new_embeddings.shape[1])
        index.add(np.array(new_embeddings, dtype="float32"))
    _faiss_write(index, INDEX_BIN)

    all_meta = existing_meta + new_meta
    with open(META_JSONL, "w", encoding="utf-8") as f:
        for m in all_meta:
            f.write(json.dumps(m, ensure_ascii=False) + "\n")

    # Artımlı BM25 güncelleme — yalnızca yeni belgeler tokenize edilir
    _append_bm25(new_meta)

    txt_count = sum(1 for m in new_meta if m["type"] == "text")
    tbl_count = sum(1 for m in new_meta if m["type"] == "table")
    log.info("'%s' eklendi (%d metin + %d tablo parcasi, toplam %d).",
             source_name, txt_count, tbl_count, len(all_meta))
    return source_name


def build_index_from_one(path: str):
    return append_file(path)


# ── Kaynak Listesi (UI) ───────────────────────────────────────────────────────
def list_sources_for_ui() -> list[str]:
    if not os.path.exists(META_JSONL):
        return []
    try:
        sources: set[str] = set()
        with open(META_JSONL, "r", encoding="utf-8") as f:
            for line in f:
                src = json.loads(line).get("source")
                if src:
                    sources.add(src)
        return sorted(sources)
    except Exception:
        return []


# ── Arama ─────────────────────────────────────────────────────────────────────
def reciprocal_rank_fusion(faiss_indices, bm25_indices, k: int = 60) -> dict:
    scores: dict[int, float] = {}
    for rank, idx in enumerate(faiss_indices):
        scores[idx] = scores.get(idx, 0.0) + 1.0 / (k + rank + 1)
    for rank, idx in enumerate(bm25_indices):
        scores[idx] = scores.get(idx, 0.0) + 1.0 / (k + rank + 1)
    return scores


def search_most_similar(query: str, top_k: int = 10, source_filter: str | list | None = None) -> list[dict]:
    if not os.path.exists(INDEX_BIN):
        return []
    if not os.path.exists(BM25_PKL):
        return []

    if isinstance(source_filter, list):
        source_set = {s.strip() for s in source_filter if s and s.strip()}
    elif isinstance(source_filter, str) and source_filter.strip():
        source_set = {s.strip() for s in source_filter.split(",") if s.strip()}
    else:
        source_set = set()

    if source_set:
        log.debug("🔒 FİLTRE (%d kaynak): %s", len(source_set), ", ".join(sorted(source_set)))
    else:
        log.debug("🌍 Tüm dosyalarda aranıyor.")

    model  = get_embed_model()
    with _index_write_lock:
        index  = _faiss_read(INDEX_BIN)
        with open(BM25_PKL, "rb") as f:
            bm25 = pickle.load(f)["bm25"]
        meta = _load_meta()

    if not meta:
        return []

    q_vec = model.encode([f"query: {query}"], normalize_embeddings=True)
    _, I  = index.search(np.array(q_vec, dtype="float32"), min(CANDIDATE_K, index.ntotal))
    faiss_idxs = I[0] if len(I) > 0 else []

    tok_query   = _tokenize_tr(query)
    bm25_scores = bm25.get_scores(tok_query)
    bm25_idxs   = np.argsort(bm25_scores)[::-1][:CANDIDATE_K]

    rrf_scores   = reciprocal_rank_fusion(faiss_idxs, bm25_idxs)
    sorted_cands = sorted(rrf_scores.keys(), key=lambda x: rrf_scores[x], reverse=True)

    candidates: list[dict] = []
    for idx in sorted_cands:
        if idx >= len(meta):
            continue
        m = meta[idx]
        if source_set and m.get("source", "").strip() not in source_set:
            continue
        candidates.append(m)
        if len(candidates) >= top_k * 3:
            break

    if not candidates:
        log.warning("Filtreleme sonucunda hiç aday kalmadı!")
        return []

    reranker = get_rerank_model()
    pairs    = [[query, doc["text"]] for doc in candidates]
    scores   = reranker.predict(pairs)

    for i, doc in enumerate(candidates):
        doc["score"] = float(scores[i])

    return sorted(candidates, key=lambda x: x["score"], reverse=True)[:top_k]
