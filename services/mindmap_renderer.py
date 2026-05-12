# -*- coding: utf-8 -*-
"""
mindmap_svg.py — NotebookLM tarzı interaktif zihin haritası
------------------------------------------------------------
* 2 seviye + her düğümün `summary` ve `quote` alanı (yan panelde gösterilir)
* Belge başlık tespiti, cümle havuzu ve TF benzeri puanlama ile
  ANLAMLI alt-düğüm çıkarımı (frekans-tek-kelime fallback yerine)
* Hiçbir dış kütüphane gerektirmez

Spec yapısı:
    {
      "root": "Ana Konu",
      "branches": [
        {"label":"Dal", "summary":"...", "quote":"...",
         "children":[
           {"label":"Alt madde", "summary":"...", "quote":"..."}
         ]}
      ]
    }
"""
from __future__ import annotations
import html
import json
import re


# ── Renk Paleti ───────────────────────────────────────────────────────────────
_PALETTE = [
    ("#6366f1", "#eef0ff"),  # indigo
    ("#10b981", "#e8f7f1"),  # emerald
    ("#f59e0b", "#fff3dd"),  # amber
    ("#ef4444", "#fde7e7"),  # red
    ("#8b5cf6", "#f1ebff"),  # violet
    ("#06b6d4", "#e0f7fa"),  # cyan
    ("#ec4899", "#fde4f0"),  # pink
    ("#84cc16", "#f0f9de"),  # lime
]
_ROOT_FG = "#ffffff"
_ROOT_BG = "#1f2937"


def _esc(s) -> str:
    return html.escape(str(s or ""))


def _esc_attr(s) -> str:
    """data-* attribute için HTML-safe + JS string-safe."""
    return html.escape(str(s or ""), quote=True)


# ── Metin Yardımcıları ────────────────────────────────────────────────────────
def _wrap_text(text: str, max_chars: int = 28) -> list[str]:
    text = re.sub(r"\s+", " ", (text or "").strip())
    if not text: return [""]
    words = text.split(" ")
    lines, cur = [], ""
    for w in words:
        if not cur: cur = w
        elif len(cur) + 1 + len(w) <= max_chars: cur += " " + w
        else:
            lines.append(cur); cur = w
    if cur: lines.append(cur)
    return lines[:3]


def _text_width(text: str, font_size: int) -> int:
    return int(len(text) * font_size * 0.55) + 20


# ── Ölçüler ──────────────────────────────────────────────────────────────────
_ROOT_W       = 240
_ROOT_H       = 70
_BRANCH_H     = 54
_BRANCH_MIN_W = 170
_BRANCH_MAX_W = 300
_CHILD_H      = 42
_CHILD_MIN_W  = 140
_CHILD_MAX_W  = 260
_GRAND_H      = 34
_GRAND_MIN_W  = 130
_GRAND_MAX_W  = 250
_H_GAP_LVL1   = 100
_H_GAP_LVL2   = 80
_H_GAP_LVL3   = 64
_V_GAP_CHILD  = 14
_V_GAP_GRAND  = 10
_V_GAP_BRANCH = 28
_PAD          = 40


def _branch_box_w(label: str) -> int:
    return max(_BRANCH_MIN_W, min(_BRANCH_MAX_W, _text_width(label, 14)))

def _child_box_w(label: str) -> int:
    return max(_CHILD_MIN_W, min(_CHILD_MAX_W, _text_width(label, 12)))

def _grand_box_w(label: str) -> int:
    return max(_GRAND_MIN_W, min(_GRAND_MAX_W, _text_width(label, 11)))


def _clean_label(text: str, maxlen: int = 38) -> str:
    """Label temizleme — mermaid node'u için evrensel kullanım.

    • Bullet/madde karakterlerini siler
    • Baştaki numara+nokta kalıplarını siler  (1. 2) I. vb.)
    • ALL CAPS metni Title Case'e çevirir
    • Kelime sınırında keser (mid-word truncation yok)
    • Çift tırnak ve özel karakterleri temizler
    """
    if not text:
        return "?"
    # Tırnak, satır sonu
    text = text.replace('"', "'").replace('\n', ' ').replace('\r', '')
    # Bullet / liste sembolleri
    text = re.sub(r"^[\s•▪▸›✓\-\*]+", "", text)
    text = re.sub(r"[\s•▪▸›✓]+", " ", text)
    # Baştaki numara kalıpları: "1. ", "2) ", "I. ", "II. "
    text = re.sub(r"^\s*(?:[IVX]{1,4}\.|\d+[.):])\s*", "", text)
    # Fazla boşluk
    text = re.sub(r"\s+", " ", text).strip()
    text = _normalize_terms(text)
    text = _strip_cover_noise(text)
    text = re.sub(r"^\d+\s+(Çözümler|Cozumler|Sonuçlar|Sonuclar)\s+", "", text, flags=re.I)
    # ALL CAPS → Title Case (Türkçe harfleri koruyarak)
    letters = [c for c in text if c.isalpha()]
    if letters and sum(1 for c in letters if c.isupper()) / len(letters) > 0.70:
        text = text.title()
    # Kelime sınırında maxlen'de kes
    if len(text) > maxlen:
        cut = text[:maxlen]
        last_space = cut.rfind(" ")
        if last_space > maxlen // 2:
            text = cut[:last_space].rstrip(".,;:")
        else:
            text = cut.rstrip(".,;:")
    return text.rstrip(".,;:") or "?"


def _strip_cover_noise(text: str) -> str:
    text = re.sub(r"\b(Hazırlayan|Hazirlayan|Öğrenci\s*No|Ogrenci\s*No|Ders\s*Sorumlusu)\b.*", "", text, flags=re.I)
    text = re.sub(r"\b(Pakize\s+Erdoğan|Pakize\s+Erdogmus|Pakize\s+Erdoğmuş)\b", "", text, flags=re.I)
    text = re.sub(r"\b(Zeynep|Hatice|Hamza|Muhammet|Emirhan|Çakır|Cakir|Özavcı|Ozavci|Demir)\b", "", text, flags=re.I)
    text = re.sub(r"\s+", " ", text).strip(" -:;,.")
    return text


def _normalize_terms(text: str) -> str:
    text = text.replace("\\alpha", "").replace("\\beta", "").replace("\\epsilon", "")
    text = re.sub(r"(?:ep){1,}epsilon", "epsilon", text, flags=re.I)
    text = re.sub(r"α\s*α+", "α", text)
    text = re.sub(r"β\s*β+", "β", text)
    text = re.sub(r"ε\s*ε+", "ε", text)
    return re.sub(r"\s+", " ", text).strip()


def _is_garbled_label(text: str, for_child: bool = False) -> bool:
    """Label olarak kullanılamayacak bozuk/gürültülü metni tespit eder.

    for_child=True → child label için ek kısıtlamalar (tek kelime yok).
    """
    if not text or len(text.strip()) < 2:
        return True
    t = text.strip()
    # Bullet karakteri içeriyor
    if any(c in t for c in "•▪▸›"):
        return True
    # ALL CAPS oranı çok yüksek (başlık gürültüsü — _clean_label'dan SONRA hâlâ yüksekse)
    letters = [c for c in t if c.isalpha()]
    if letters and sum(1 for c in letters if c.isupper()) / len(letters) > 0.60:
        return True
    # Noktalama yoğunluğu (kod/URL karmaşası)
    punct = sum(1 for c in t if c in "/:_\\@#=")
    if punct / max(len(t), 1) > 0.08:
        return True
    # Child-spesifik: tek kelimeli child anlamsız ("Tanım", "Yöntem" vb.)
    if for_child and len(t.split()) < 2:
        return True
    if for_child and re.match(r"^\d+\s+", t):
        return True
    if re.match(r"^(branin function|perm function|power sum function)\s+\d", t, re.I):
        return True
    return False


def _normalize_branches(spec: dict) -> tuple[str, list[dict]]:
    """LLM/fallback çıktısını standart yapıya getir + kalite filtresi uygula.

    • Children string ya da dict olabilir; dict ise summary/quote da taşır.
    • Gürültülü / tekrar eden child'lar ayıklanır.
    • Label'lar _clean_label ile normalize edilir.
    """
    root = str(spec.get("root", "Ana Konu") or "Ana Konu").strip() or "Ana Konu"
    root = _clean_label(root, maxlen=45)
    raw = spec.get("branches", []) or []

    # 1. Geçiş — ham parse
    branches_raw = []
    for b in raw:
        if isinstance(b, str):
            lbl = _clean_label(b)
            if not _is_garbled_label(lbl):
                branches_raw.append({"label": lbl, "summary": "", "quote": "", "children": []})
            continue
        if not isinstance(b, dict):
            continue
        label = _clean_label(str(b.get("label", "") or "").strip())
        if not label or _is_garbled_label(label):
            continue
        kids_raw = b.get("children", []) or []
        kids = []
        for k in kids_raw:
            if isinstance(k, str):
                kl = _clean_label(k.strip())
                if kl and not _is_garbled_label(kl, for_child=True):
                    kids.append({"label": kl, "summary": "", "quote": ""})
            elif isinstance(k, dict):
                kl = _clean_label(str(k.get("label", "") or "").strip())
                if not kl or _is_garbled_label(kl, for_child=True):
                    continue
                kids.append({
                    "label":   kl,
                    "summary": str(k.get("summary", "") or "").strip()[:200],
                    "quote":   str(k.get("quote", "") or "").strip()[:200],
                    "children": k.get("children", []) if isinstance(k.get("children", []), list) else [],
                })
        branches_raw.append({
            "label":    label,
            "summary":  str(b.get("summary", "") or "").strip()[:200],
            "quote":    str(b.get("quote", "") or "").strip()[:200],
            "children": kids,
        })

    # 2. Geçiş — branch label kümesi & child dedup
    branch_lc_set = {b["label"].lower() for b in branches_raw}

    def _child_overlaps_any_branch(kl: str) -> bool:
        """Child label, herhangi bir branch label'ıyla %65+ kelime örtüşmesi varsa True."""
        kw = set(re.findall(r"[a-zçğıöşü]{3,}", kl.lower()))
        if not kw:
            return False
        for bl in branch_lc_set:
            bw = set(re.findall(r"[a-zçğıöşü]{3,}", bl))
            if not bw:
                continue
            if len(kw & bw) / max(len(kw), 1) >= 0.65:
                return True
        return False

    branches: list[dict] = []
    branch_by_key: dict[str, dict] = {}
    for b in branches_raw:
        seen_child_lc: set[str] = set()
        clean_kids = []
        for k in b["children"]:
            kl = k["label"]
            kl_lc = kl.lower()
            # Branch label'larıyla örtüşme
            if _child_overlaps_any_branch(kl):
                continue
            # Kendi branch içinde tekrar
            first3 = " ".join(kl_lc.split()[:3])
            if first3 in seen_child_lc:
                continue
            seen_child_lc.add(first3)
            clean_kids.append(k)
        b["children"] = clean_kids[:5]   # max 5 child per branch
        bkey = _norm_label_key(b["label"])
        if bkey in branch_by_key:
            prev = branch_by_key[bkey]
            if not prev.get("summary") and b.get("summary"):
                prev["summary"] = b["summary"]
            seen = {_norm_label_key(k["label"]) for k in prev.get("children", [])}
            for kid in b["children"]:
                kkey = _norm_label_key(kid["label"])
                if kkey and kkey not in seen:
                    prev["children"].append(kid)
                    seen.add(kkey)
            prev["children"] = prev["children"][:5]
            continue
        branch_by_key[bkey] = b
        branches.append(b)

    return root, branches[:8]


def _norm_label_key(text: str) -> str:
    words = re.findall(r"[a-zçğıöşü0-9]{3,}", (text or "").lower())
    return " ".join(words[:4])


# ── Layout Hesaplama ──────────────────────────────────────────────────────────
def _layout(root: str, branches: list[dict]) -> dict:
    branch_blocks = []
    for i, b in enumerate(branches):
        kid_blocks = []
        for k in b["children"]:
            grands = []
            for g in (k.get("children", []) or [])[:3]:
                if isinstance(g, dict):
                    gl = _clean_label(str(g.get("label", "") or ""), maxlen=44)
                    gs = str(g.get("summary", "") or "").strip()[:220]
                    gq = str(g.get("quote", "") or gs).strip()[:220]
                else:
                    gl = _clean_label(str(g), maxlen=44)
                    gs = ""
                    gq = ""
                if gl and not _is_garbled_label(gl, for_child=True):
                    grands.append({"label": gl, "summary": gs, "quote": gq})
            gh = len(grands) * _GRAND_H + max(0, len(grands) - 1) * _V_GAP_GRAND
            kid_blocks.append({"node": k, "grands": grands, "block_h": max(_CHILD_H, gh or _CHILD_H)})
        n_kids = len(kid_blocks)
        kids_h = sum(kb["block_h"] for kb in kid_blocks) + max(0, n_kids - 1) * _V_GAP_CHILD
        block_h = max(_BRANCH_H, kids_h) if n_kids else _BRANCH_H
        branch_blocks.append({
            "label":    b["label"],
            "summary":  b.get("summary", ""),
            "quote":    b.get("quote", ""),
            "kids":     kid_blocks,
            "block_h":  block_h,
            "color":    _PALETTE[i % len(_PALETTE)],
        })

    total_h = sum(bb["block_h"] for bb in branch_blocks) + _V_GAP_BRANCH * max(0, len(branch_blocks) - 1)
    content_h = max(total_h, _ROOT_H + 60)

    root_x = _PAD
    root_y = _PAD + (content_h - _ROOT_H) // 2
    branch_x0 = root_x + _ROOT_W + _H_GAP_LVL1
    max_branch_w = max((_branch_box_w(bb["label"]) for bb in branch_blocks), default=_BRANCH_MIN_W)
    child_x0 = branch_x0 + max_branch_w + _H_GAP_LVL2
    max_child_w = 0
    max_grand_w = 0
    for bb in branch_blocks:
        for k in bb["kids"]:
            max_child_w = max(max_child_w, _child_box_w(k["node"]["label"]))
            for g in k["grands"]:
                max_grand_w = max(max_grand_w, _grand_box_w(g["label"]))
    grand_x0 = child_x0 + max_child_w + _H_GAP_LVL3
    total_w = grand_x0 + max_grand_w + _PAD if max_grand_w else child_x0 + max_child_w + _PAD

    cur_y = _PAD
    laid = []
    for bb in branch_blocks:
        block_h = bb["block_h"]
        branch_w = _branch_box_w(bb["label"])
        bx = branch_x0
        by = cur_y + (block_h - _BRANCH_H) // 2

        kids = bb["kids"]
        n = len(kids)
        child_boxes = []
        if n:
            kids_total_h = sum(k["block_h"] for k in kids) + (n - 1) * _V_GAP_CHILD
            cy_cursor = cur_y + (block_h - kids_total_h) // 2
            for j, kb in enumerate(kids):
                k = kb["node"]
                cw = _child_box_w(k["label"])
                cx = child_x0
                cy = cy_cursor + (kb["block_h"] - _CHILD_H) // 2
                grand_boxes = []
                if kb["grands"]:
                    gy = cy_cursor + (kb["block_h"] - (len(kb["grands"]) * _GRAND_H + (len(kb["grands"]) - 1) * _V_GAP_GRAND)) // 2
                    for g in kb["grands"]:
                        gw = _grand_box_w(g["label"])
                        grand_boxes.append({
                            "x": grand_x0, "y": gy, "w": gw, "h": _GRAND_H,
                            "label": g["label"], "summary": g.get("summary", ""), "quote": g.get("quote", ""),
                        })
                        gy += _GRAND_H + _V_GAP_GRAND
                child_boxes.append({
                    "x": cx, "y": cy, "w": cw, "h": _CHILD_H,
                    "label":   k["label"],
                    "summary": k.get("summary", ""),
                    "quote":   k.get("quote", ""),
                    "children": grand_boxes,
                })
                cy_cursor += kb["block_h"] + _V_GAP_CHILD

        laid.append({
            "box":      (bx, by, branch_w, _BRANCH_H),
            "color":    bb["color"],
            "label":    bb["label"],
            "summary":  bb["summary"],
            "quote":    bb["quote"],
            "children": child_boxes,
        })
        cur_y += block_h + _V_GAP_BRANCH

    return {
        "width":      total_w,
        "height":     content_h + 2 * _PAD,
        "root":       (root_x, root_y, _ROOT_W, _ROOT_H),
        "branches":   laid,
        "root_label": root,
    }


# ── SVG Primitifler ───────────────────────────────────────────────────────────
def _rounded_rect(x, y, w, h, fill, stroke="none", rx=10, opacity=1.0) -> str:
    return (
        f'<rect x="{x}" y="{y}" width="{w}" height="{h}" rx="{rx}" ry="{rx}" '
        f'fill="{fill}" stroke="{stroke}" stroke-width="1.5" opacity="{opacity}"/>'
    )


def _text_block(x, y, w, h, text, fill, size, weight="600", anchor="middle") -> str:
    lines = _wrap_text(text, max_chars=int(w / (size * 0.55)))
    line_h = int(size * 1.25)
    total_h = line_h * len(lines)
    start_y = y + (h - total_h) // 2 + size - 2
    cx = x + w // 2
    out = []
    for i, line in enumerate(lines):
        out.append(
            f'<text x="{cx}" y="{start_y + i * line_h}" '
            f'text-anchor="{anchor}" '
            f'font-size="{size}" fill="{fill}" font-weight="{weight}" '
            f'font-family="Inter, \'Segoe UI\', system-ui, sans-serif" '
            f'pointer-events="none">{_esc(line)}</text>'
        )
    return "\n".join(out)


def _curved_path(x1, y1, x2, y2, color, width=2.5) -> str:
    mx = (x1 + x2) / 2
    d = f"M {x1},{y1} C {mx},{y1} {mx},{y2} {x2},{y2}"
    return f'<path d="{d}" fill="none" stroke="{color}" stroke-width="{width}" stroke-linecap="round" opacity="0.85"/>'


# ── SVG Üreticisi ─────────────────────────────────────────────────────────────
def build_mindmap(spec: dict, interactive: bool = True,
                  initial_expanded: bool = True) -> str:
    """NotebookLM tarzı, tıklanabilir SVG zihin haritası.

    Her düğüm `data-mm-label`, `data-mm-summary`, `data-mm-quote` attribute'ları
    taşır; UI bu verileri yan panelde gösterir.
    """
    root, branches = _normalize_branches(spec)
    if not branches:
        branches = [{"label": "Konu 1", "summary": "", "quote": "", "children": []}]

    layout = _layout(root, branches)
    W, H = layout["width"], layout["height"]
    rx, ry, rw, rh = layout["root"]
    # SVG <g> görünürlüğü için CSS display yerine SVG `display` attribute kullan
    # (tarayıcılar arası tutarlı çalışır)
    visibility_attr = '' if initial_expanded else ' display="none"'

    parts = [
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {W} {H}" '
        f'width="100%" class="mm-svg" '
        f'style="max-width:100%;height:auto;background:#ffffff;border-radius:12px">',
        '<defs>'
        '<filter id="mm_shadow" x="-20%" y="-20%" width="140%" height="140%">'
        '<feDropShadow dx="0" dy="2" stdDeviation="3" flood-opacity="0.12"/>'
        '</filter>'
        '</defs>',
        '<style>'
        '.mm-node{cursor:pointer;transition:transform .15s ease,filter .15s ease}'
        '.mm-node:hover{transform:translateY(-1px);filter:brightness(0.96)}'
        '.mm-node.is-selected .mm-node-box{stroke-width:3px}'
        '.mm-toggle-sign{pointer-events:none}'
        '.mm-kids{transition:opacity .2s ease}'
        '</style>',
    ]

    # ── Root düğümü (tıklanabilir) ──
    parts.append(
        f'<g class="mm-node mm-root" '
        f'data-mm-label="{_esc_attr(root)}" '
        f'data-mm-summary="{_esc_attr(spec.get("summary",""))}" '
        f'data-mm-quote="{_esc_attr(spec.get("quote",""))}" '
        f'filter="url(#mm_shadow)">'
    )
    parts.append(
        f'<rect class="mm-node-box" x="{rx}" y="{ry}" width="{rw}" height="{rh}" '
        f'rx="14" ry="14" fill="{_ROOT_BG}" stroke="{_ROOT_BG}" stroke-width="1.5"/>'
    )
    parts.append(_text_block(rx, ry, rw, rh, root, _ROOT_FG, 16, weight="700"))
    parts.append('</g>')

    root_right_x  = rx + rw
    root_center_y = ry + rh // 2

    # ── Branch'ler ──
    for idx, br in enumerate(layout["branches"]):
        bx, by, bw, bh = br["box"]
        fg, bg = br["color"]
        b_center_y = by + bh // 2
        has_kids = bool(br["children"])

        parts.append(_curved_path(root_right_x, root_center_y, bx, b_center_y, fg, width=3))

        # Branch grubu — hem aç/kapa hem yan panel için tıklanabilir
        toggle_attrs = (
            f' data-mm-toggle="mm-b{idx}"' if interactive and has_kids else ""
        )
        parts.append(
            f'<g class="mm-node mm-branch"'
            f' data-mm-label="{_esc_attr(br["label"])}"'
            f' data-mm-summary="{_esc_attr(br["summary"])}"'
            f' data-mm-quote="{_esc_attr(br["quote"])}"'
            f'{toggle_attrs}'
            f' filter="url(#mm_shadow)">'
        )
        parts.append(
            f'<rect class="mm-node-box" x="{bx}" y="{by}" width="{bw}" height="{bh}" '
            f'rx="10" ry="10" fill="{bg}" stroke="{fg}" stroke-width="1.5"/>'
        )
        if interactive and has_kids:
            tgl_cx = bx + bw - 18
            tgl_cy = by + bh // 2
            sign   = "−" if initial_expanded else "+"
            parts.append(
                f'<circle cx="{tgl_cx}" cy="{tgl_cy}" r="11" fill="{fg}" opacity="0.92"/>'
                f'<text class="mm-toggle-sign" x="{tgl_cx}" y="{tgl_cy+5}" '
                f'text-anchor="middle" font-size="16" font-weight="700" fill="#ffffff" '
                f'font-family="Inter, system-ui, sans-serif">{sign}</text>'
            )
            lbl_w = bw - 30
            parts.append(_text_block(bx, by, lbl_w, bh, br["label"], fg, 14, weight="700"))
        else:
            parts.append(_text_block(bx, by, bw, bh, br["label"], fg, 14, weight="700"))
        parts.append('</g>')

        b_right_x = bx + bw

        # Child grubu — toggle hedefi
        if br["children"]:
            kids_attrs = (
                f' class="mm-kids" data-kids-for="mm-b{idx}"{visibility_attr}'
                if interactive else ""
            )
            parts.append(f'<g{kids_attrs}>')
            for cidx, ch in enumerate(br["children"]):
                cx, cy, cw, ch_h = ch["x"], ch["y"], ch["w"], ch["h"]
                c_center_y = cy + ch_h // 2
                has_grands = bool(ch.get("children"))
                child_toggle = f' data-mm-toggle="mm-b{idx}-c{cidx}"' if interactive and has_grands else ""
                parts.append(_curved_path(b_right_x, b_center_y, cx, c_center_y, fg, width=2))
                parts.append(
                    f'<g class="mm-node mm-child"'
                    f' data-mm-label="{_esc_attr(ch["label"])}"'
                    f' data-mm-summary="{_esc_attr(ch["summary"])}"'
                    f' data-mm-quote="{_esc_attr(ch["quote"])}"'
                    f'{child_toggle}>'
                )
                parts.append(
                    f'<rect class="mm-node-box" x="{cx}" y="{cy}" width="{cw}" height="{ch_h}" '
                    f'rx="8" ry="8" fill="#ffffff" stroke="{fg}" stroke-width="1.5"/>'
                )
                if interactive and has_grands:
                    tgl_cx = cx + cw - 15
                    tgl_cy = cy + ch_h // 2
                    parts.append(
                        f'<circle cx="{tgl_cx}" cy="{tgl_cy}" r="9" fill="{fg}" opacity="0.85"/>'
                        f'<text class="mm-toggle-sign" x="{tgl_cx}" y="{tgl_cy+4}" '
                        f'text-anchor="middle" font-size="13" font-weight="700" fill="#ffffff" '
                        f'font-family="Inter, system-ui, sans-serif">+</text>'
                    )
                    parts.append(_text_block(cx, cy, cw - 26, ch_h, ch["label"], "#1f2937", 12, weight="500"))
                else:
                    parts.append(_text_block(cx, cy, cw, ch_h, ch["label"], "#1f2937", 12, weight="500"))
                parts.append('</g>')
                if has_grands:
                    parts.append(f'<g class="mm-kids" data-kids-for="mm-b{idx}-c{cidx}" display="none">')
                    for gh in ch["children"]:
                        gx, gy, gw, gh_h = gh["x"], gh["y"], gh["w"], gh["h"]
                        parts.append(_curved_path(cx + cw, c_center_y, gx, gy + gh_h // 2, fg, width=1.7))
                        parts.append(
                            f'<g class="mm-node mm-grandchild"'
                            f' data-mm-label="{_esc_attr(gh["label"])}"'
                            f' data-mm-summary="{_esc_attr(gh["summary"])}"'
                            f' data-mm-quote="{_esc_attr(gh["quote"])}">'
                        )
                        parts.append(
                            f'<rect class="mm-node-box" x="{gx}" y="{gy}" width="{gw}" height="{gh_h}" '
                            f'rx="8" ry="8" fill="{bg}" stroke="{fg}" stroke-width="1.2" opacity="0.98"/>'
                        )
                        parts.append(_text_block(gx, gy, gw, gh_h, gh["label"], "#1f2937", 11, weight="500"))
                        parts.append('</g>')
                    parts.append('</g>')
            parts.append('</g>')

    parts.append('</svg>')
    return "".join(parts)


# ════════════════════════════════════════════════════════════════════════════
# BELGEDEN AKILLI ÇIKARIM (NotebookLM-tarzı)
# ════════════════════════════════════════════════════════════════════════════

_STOPWORDS = {
    "ve","veya","ile","için","bir","bu","şu","o","de","da","ki","mi",
    "ne","nasıl","neden","çok","daha","en","olan","olarak","gibi",
    "ama","fakat","ancak","eğer","her","bazı","tüm","ise","ya","ki",
    "the","a","an","of","in","on","to","and","or","is","are",
    "for","with","as","by","this","that","it","be","not",
    "belge","belgenin","bölüm","ayrıca","özellikle","yani","tarafından",
    "üzerinde","üzerine","içinde","içinden","aralarında","arasında",
    "olduğu","olduğunu","olduğundan","ancak","fakat","dolayısıyla",
}


def _normalize_text(text: str) -> str:
    """Chunk'ları yapıştır, fazla boşluğu sadeleştir."""
    if not text: return ""
    t = re.sub(r"\s*\n\s*", " ", text)
    return _normalize_terms(re.sub(r"\s+", " ", t).strip())


def _split_sentences(text: str) -> list[str]:
    """Türkçe-uyumlu cümle bölücü. Sadece tam cümleler."""
    sents = re.split(r"(?<=[.!?])\s+(?=[A-ZÇĞİÖŞÜ0-9])", text)
    out = []
    for s in sents:
        s = s.strip()
        if not s: continue
        if s and s[0].islower(): continue           # mid-word başlangıç
        if 25 <= len(s) <= 350:
            out.append(s)
    return out


def _detect_sections(doc_text: str) -> list[dict]:
    """Belgedeki bölüm/başlık-paragraf yapısını çıkar.

    Heuristics:
    - Numaralı başlık: "1. Giriş", "2.1 Yöntem"
    - Roma rakamı: "I. GİRİŞ", "II. İLGİLİ ÇALIŞMALAR"  (akademik standart)
    - ALL CAPS satır (kısa): "GİRİŞ", "SONUÇ"
    - Markdown başlık: "# Başlık", "## Alt Başlık"
    - 4-80 karakter, noktayla bitmeyen, alfa oranı yüksek satır

    Önce inline-heading-split: PDF'ten gelen tek satırda iç içe başlıklar
    (örn. "...metin metin. II. İLGİLİ ÇALIŞMALAR Literatürde...") satır
    başına çekilir.
    """
    # Inline başlıkları satır başına taşı (önce ALL CAPS, sonra numaralı)
    # Sadece ALL CAPS başlıklar — "Transfer Learning" gibi mixed case'i bozmasın
    all_caps_pat = re.compile(
        r"(?:^|\s)("
        r"GİRİŞ|GIRIS|ÖZET|ABSTRACT|YÖNTEM|YONTEM|METOD|METHOD|"
        r"BULGULAR|RESULTS|TARTIŞMA|TARTISMA|DISCUSSION|"
        r"SONUÇ(?:\s+VE\s+ÖNERİLER)?|SONUC|CONCLUSION|"
        r"KAYNAK(?:LAR|ÇA)?|REFERENCES|REFERANSLAR|"
        r"İLGİLİ\s+ÇALIŞMALAR|İLGILI\s+ÇALIŞMALAR|RELATED\s+WORK|"
        r"VERİ\s+SETİ|MATERYAL(?:\s+VE\s+METOT)?|"
        r"DENEYSEL\s+SONUÇLAR|EXPERIMENTAL\s+RESULTS|"
        r"ÖNERİLER|ÖZGEÇMİŞ"
        r")(?=\s|$)"
    )
    doc_text = all_caps_pat.sub(r"\n\1\n", doc_text)
    # Roma rakamı / numara + ALL CAPS başlık (akademik standart)
    roman_pat = re.compile(
        r"\s+([IVXLCDM]{1,5})\.\s+([A-ZÇĞİÖŞÜ][A-ZÇĞİÖŞÜ ]{3,50})(?=\s+[A-ZÇĞİÖŞÜa-zçğıöşü])"
    )
    doc_text = roman_pat.sub(r"\n\1. \2\n", doc_text)

    sections: list[dict] = []
    lines = doc_text.split("\n")
    cur_title = None
    cur_body  = []

    def _flush():
        nonlocal cur_title, cur_body
        if cur_title and cur_body:
            body = " ".join(cur_body).strip()
            if len(body) > 40:
                sections.append({"title": cur_title, "body": body})
        cur_title, cur_body = None, []

    heading_patterns = [
        re.compile(r"^\s*#{1,3}\s+(.+)$"),                       # markdown
        re.compile(r"^\s*(\d+(?:\.\d+){0,2})[.)]\s+(.{3,80})$"),  # 1. / 1.2)
        re.compile(r"^\s*([IVX]+)[.)]\s+(.{3,80})$"),            # roma rakamı
    ]

    for ln in lines:
        s = ln.strip()
        if not s: continue

        # Markdown / numaralı başlık
        is_heading = False
        for pat in heading_patterns:
            m = pat.match(s)
            if m:
                _flush()
                cur_title = (m.group(2) if m.lastindex and m.lastindex >= 2 else m.group(1)).strip()
                is_heading = True
                break
        if is_heading: continue

        # ALL CAPS kısa satır
        letters = [c for c in s if c.isalpha()]
        if (5 <= len(s) <= 70 and not s.endswith((".", ",", ":", ";"))
            and letters and sum(1 for c in letters if c.isupper()) / len(letters) > 0.85):
            _flush()
            cur_title = s.strip()
            continue

        # Normal "başlık adayı" satır: kısa, noktayla bitmiyor, ilk harfi büyük
        if (4 < len(s) < 80 and not s.endswith((".", ",", ";", ":"))
            and s[0].isupper()
            and not s.startswith(("•","-","*","#","(","[",">","\""))
            and len(s.split()) <= 8
            and (sum(1 for c in s if c.isalpha()) / max(1, len(s))) > 0.55):
            # Heading olabilir ama agresif olma — yalnız önceki gövde varsa flush et
            if cur_body:
                _flush()
                cur_title = s
                continue
            elif cur_title is None:
                cur_title = s
                continue

        # Gövdeye ekle
        if cur_title is None:
            # Henüz başlık yok — ilk paragrafı "Giriş" altına topla
            cur_title = "Giriş"
        cur_body.append(s)

    _flush()
    return sections


def _keywords_score(text: str) -> dict[str, int]:
    """Basit term frekansı — TF benzeri puanlama için."""
    words = re.findall(r"[A-Za-zÇĞİÖŞÜçğıöşü]{4,}", text.lower())
    freq: dict[str, int] = {}
    for w in words:
        if w in _STOPWORDS: continue
        freq[w] = freq.get(w, 0) + 1
    return freq


def _representative_phrases(body: str, n: int = 4,
                             exclude_labels: set | None = None) -> list[dict]:
    """Bir bölümün gövdesinden anlamlı alt madde çıkar.

    Strateji: cümleleri puanla (uzunluk + anahtar terim sıklığı),
    en yüksek N'i seç, her birinin **ilk anlamlı cümle parçasını** alt-etiket
    yap, **tam cümleyi** summary'e koy.

    exclude_labels: branch başlıkları — bunlarla örtüşen child'lar atlanır.
    """
    sents = _split_sentences(body)
    if not sents:
        return []
    freq = _keywords_score(body)
    _excl_words = set()
    for ex in (exclude_labels or set()):
        _excl_words |= set(re.findall(r"[a-zçğıöşü]{3,}", ex.lower()))

    def _sent_is_clean(s: str) -> bool:
        """Gürültülü cümleleri filtrele."""
        if _is_cover_noise_sentence(s):
            return False
        # Bullet karakterleri içeriyorsa atla
        if any(c in s for c in "•▪▸›"):
            return False
        # ALL CAPS oranı yüksekse belge başlığı sızmış — atla
        letters = [c for c in s if c.isalpha()]
        if letters and sum(1 for c in letters if c.isupper()) / len(letters) > 0.40:
            return False
        # Çok kısa (3 kelimeden az)
        if len(s.split()) < 4:
            return False
        return True

    def _score(s: str) -> float:
        ws = re.findall(r"[A-Za-zÇĞİÖŞÜçğıöşü]{4,}", s.lower())
        kw = sum(freq.get(w, 0) for w in ws if w not in _STOPWORDS)
        ln = len(s)
        length_bonus = 1.0 if 60 <= ln <= 200 else 0.6
        return kw * length_bonus

    def _similar_to_excluded(label: str) -> bool:
        """Label, dışlanan etiketlerle %60+ kelime örtüşmesine sahipse True."""
        if not _excl_words:
            return False
        lw = set(re.findall(r"[a-zçğıöşü]{3,}", label.lower()))
        if not lw:
            return False
        overlap = len(lw & _excl_words) / max(len(lw), 1)
        return overlap >= 0.60

    # Temiz cümleleri filtrele ve puanla
    clean_sents = [s for s in sents if _sent_is_clean(s)]
    if not clean_sents:
        clean_sents = sents  # fallback: hiç temiz yoksa orijinali kullan

    ranked = sorted(clean_sents, key=_score, reverse=True)[:n * 4]
    seen_starts: set[str] = set()
    out = []
    for s in ranked:
        # Label: ilk virgülden önceki kısım ya da ilk 7 kelime
        m = re.match(r"^([^,;.]+)", s)
        label_src = m.group(1).strip() if m else s
        # Bullet/numara temizle
        label_src = re.sub(r"^[\s•▪▸›✓\-\*]+", "", label_src)
        label_src = re.sub(r"^\s*(?:[IVX]{1,4}\.|\d+[.):])\s*", "", label_src)
        label = _clean_label(label_src, maxlen=40)

        if not label or label == "?" or _is_garbled_label(label):
            continue
        # Excluded etiketlere benziyorsa atla
        if _similar_to_excluded(label):
            continue
        # Branch içi tekrar (ilk 3 kelime bazlı)
        first3 = " ".join(label.lower().split()[:3])
        if first3 in seen_starts:
            continue
        seen_starts.add(first3)
        out.append({"label": label, "summary": s, "quote": s})
        if len(out) >= n:
            break
    return out


def _is_cover_noise_sentence(s: str) -> bool:
    low = (s or "").lower()
    if any(name in low for name in (
        "hatice nur", "hamza akif", "muhammet emirhan", "pakize", "zeynep",
    )):
        return False
    bad = [
        "hazırlayan", "hazirlayan", "öğrenci no", "ogrenci no",
        "ders sorumlusu", "akademik yılı", "pakize erdoğan", "pakize erdoğmuş",
        "zeynep çakır", "hatice nur", "hamza akif", "muhammet emirhan",
    ]
    return any(x in low for x in bad)


def _ngram_phrases(text: str, n_min: int = 2, n_max: int = 4,
                    top: int = 30) -> list[tuple[str, int]]:
    """Belgeden 2-4 kelimelik anlamlı kavram öbeklerini frekansa göre çıkar.

    Tek kelime branch problemi: 'Öğrenme', 'Derin', 'Beyin' — bunlar
    aslında 'Derin Öğrenme', 'Beyin Kanaması Tespiti' gibi tamlamalardı.
    Bu fonksiyon n-gram frekansı + stopword filtresiyle anlamlı çoklu
    kelimeli kavramları yakalar.
    """
    # Cümleleri al, kelime tokenize et
    sentences = re.split(r"[.!?\n]+", text)
    phrase_freq: dict[str, int] = {}

    for sent in sentences:
        words = re.findall(r"[A-Za-zÇĞİÖŞÜçğıöşü0-9-]{2,}", sent)
        # Kelime sırasını koru, stopwordleri içeride bırakırız ama başında/sonunda olmasın
        for n in range(n_min, n_max + 1):
            for i in range(len(words) - n + 1):
                gram = words[i:i + n]
                # İlk ve son kelime stopword olmasın
                if gram[0].lower() in _STOPWORDS or gram[-1].lower() in _STOPWORDS:
                    continue
                # Çok kısa kelimeler (2 char) çoğunlukta olmasın
                short_count = sum(1 for w in gram if len(w) < 4)
                if short_count >= n - 1:
                    continue
                # Salt rakam grubu kabul etme
                if all(re.match(r"^\d+$", w) for w in gram):
                    continue
                phrase = " ".join(gram)
                key = phrase.lower()
                phrase_freq[key] = phrase_freq.get(key, 0) + 1

    # Frekans + uzunluk önceliği
    ranked = sorted(phrase_freq.items(),
                     key=lambda x: (-x[1], -len(x[0].split())))
    out = []
    seen_first_word = set()
    for k, v in ranked:
        if v < 2: continue
        first = k.split()[0]
        # Aynı baş kelimeyle çok fazla varyant getirme
        if first in seen_first_word and len([1 for s, _ in out
                                             if s.lower().startswith(first)]) >= 2:
            continue
        seen_first_word.add(first)
        # Capitalize her kelimeyi
        cap = " ".join(w.capitalize() if not w[0].isdigit() else w for w in k.split())
        out.append((cap, v))
        if len(out) >= top: break
    return out


def detect_doc_title(doc_text: str, fallback: str = "Belge") -> str:
    """Belge metninden anlamlı bir KÖK başlık çıkar (dosya adı YERİNE).

    Heuristik: belgenin ilk 800 karakterindeki en uzun büyük-harf-baskın
    cümle adayı (tipik rapor/makale başlığı).
    """
    if not doc_text: return fallback
    head = doc_text[:1500]
    # İlk anlamlı satırlar (5+ kelime, %30+ büyük harf, noktayla bitmiyor)
    candidates = []
    for line in re.split(r"[\n\r]+", head):
        line = line.strip()
        if not line: continue
        words = line.split()
        if not (4 <= len(words) <= 18): continue
        if line.endswith((",", ":", ";")): continue
        # Sadece rakam/sembol satırlarını at
        alpha = sum(1 for c in line if c.isalpha())
        if alpha / max(1, len(line)) < 0.6: continue
        # Author satırlarını at (e-mail, @, virgülle ayrılmış 3+ isim)
        if "@" in line or re.search(r"\b\w+\s+\w+,\s+\w+\s+\w+,\s+\w+", line):
            continue
        # Büyük harf oranı
        upper = sum(1 for c in line if c.isupper())
        if upper / max(1, alpha) < 0.10: continue
        candidates.append(line)

    if candidates:
        # En uzun aday — tipik makale başlığı
        title = max(candidates, key=len)
        # 80 char'a kırp
        if len(title) > 80:
            ws = title.split()
            title = " ".join(ws[:10]) + ("…" if len(ws) > 10 else "")
        return title

    # Hâlâ yoksa: ilk anlamlı cümleyi al
    sents = _split_sentences(_normalize_text(head))
    if sents:
        s = sents[0]
        return (s[:80].rstrip() + "…") if len(s) > 80 else s
    return fallback


def extract_branches_from_doc(doc_text: str, max_branches: int = 6,
                               max_children: int = 4) -> list[dict]:
    """Belgeden anlamlı, tam cümle özet'li dal yapısını çıkarır.

    Strateji:
    1. Bölüm tespiti (başlıklar) → her bölüm bir branch, alt cümleleri child
    2. Bölüm yoksa: n-gram kavram öbekleri → her kavram bir branch,
       ilgili cümleler child (ASLA tek kelime branch üretmez).
    """
    norm = _normalize_text(doc_text)
    if not norm:
        return []

    sections = _detect_sections(doc_text)
    # Yazar/özgeçmiş/teşekkür gibi içerik dışı bölümleri ele
    skip_titles = re.compile(
        r"^(özgeçmiş|ozgecmis|biography|teşekkür|tesekkur|"
        r"kaynaklar?|kaynakça|references|referanslar|"
        r"yazarlar|authors|ek(?:ler)?|appendix)\b",
        re.I,
    )
    sections = [s for s in sections
                if len(s["body"]) > 80
                and not skip_titles.match(s["title"].strip())][:max_branches]

    # Bölüm bulunduysa kullan (≥3 bölüm = güvenilir yapı)
    if len(sections) >= 3:
        # Tüm bölüm başlıkları — child'ların bunları tekrar etmemesi için
        all_titles = {s["title"].strip() for s in sections}
        out = []
        for sec in sections:
            # Daha fazla aday iste (n*2), garbled olanları filtre geçer
            kids = _representative_phrases(
                sec["body"], n=max_children + 1,
                exclude_labels=all_titles,
            )[:max_children]
            sec_sents = [s for s in _split_sentences(sec["body"])
                         if not any(c in s for c in "•▪▸")
                         and sum(1 for c in s if c.isupper()) / max(len(s), 1) < 0.40]
            sec_summary = sec_sents[0] if sec_sents else sec["body"][:200]
            # Branch label temizle
            branch_label = _clean_label(sec["title"], maxlen=45)
            if not branch_label or _is_garbled_label(branch_label):
                continue
            out.append({
                "label":    branch_label,
                "summary":  sec_summary,
                "quote":    sec_sents[0] if sec_sents else "",
                "children": kids,
            })
        if out:
            return out

    # ── N-gram kavram öbeği çıkarımı (TEK KELİME ASLA) ──
    # Önce temiz cümleleri filtrele
    sents = [s for s in _split_sentences(norm)
             if not any(c in s for c in "•▪▸")
             and sum(1 for c in s if c.isupper()) / max(len(s), 1) < 0.40]
    if not sents:
        sents = _split_sentences(norm)   # fallback
    if not sents:
        return []

    phrases = _ngram_phrases(norm, n_min=2, n_max=4, top=max_branches * 3)
    branches = []
    used_sents: set[str] = set()

    for phrase, _freq in phrases:
        phrase_lc = phrase.lower()
        # Bu öbeğin geçtiği temiz cümleleri topla
        related = [s for s in sents if phrase_lc in s.lower() and s not in used_sents]
        if len(related) < 1:
            continue

        # Çocuklar: o öbeğin geçtiği cümlelerden temsili olanlar
        kids = []
        for s in related[:max_children + 1]:
            used_sents.add(s)
            # Virgülden önceki kısım → label
            label_src = s.split(",")[0].strip()
            label = _clean_label(label_src, maxlen=38)
            if not label or _is_garbled_label(label):
                continue
            kids.append({"label": label, "summary": s, "quote": s})
            if len(kids) >= max_children:
                break

        if kids:
            branch_label = _clean_label(phrase, maxlen=45)
            if branch_label and not _is_garbled_label(branch_label):
                branches.append({
                    "label":    branch_label,
                    "summary":  related[0],
                    "quote":    related[0],
                    "children": kids,
                })
        if len(branches) >= max_branches:
            break

    # Hâlâ az sayıda branch varsa: anlamlı cümleleri branch yap
    if len(branches) < 3:
        seen_starts: set[str] = set()
        for s in sents[:30]:
            if len(branches) >= max_branches:
                break
            words = s.split()
            if len(words) < 5:
                continue
            label = _clean_label(" ".join(words[:6]), maxlen=42)
            if not label or _is_garbled_label(label):
                continue
            first3 = " ".join(label.lower().split()[:3])
            if first3 in seen_starts:
                continue
            seen_starts.add(first3)
            # Sonraki cümleleri child yap (temiz olanlar)
            try:
                idx = sents.index(s)
                kid_sents = sents[idx + 1: idx + 1 + max_children]
            except ValueError:
                kid_sents = []
            kids = []
            for ks in kid_sents:
                kl = _clean_label(ks.split(",")[0].strip(), maxlen=38)
                if kl and not _is_garbled_label(kl, for_child=True):
                    kids.append({"label": kl, "summary": ks, "quote": ks})
                if len(kids) >= max_children:
                    break
            branches.append({
                "label":    label,
                "summary":  s,
                "quote":    s,
                "children": kids,
            })

    return branches


# ── Mermaid Mindmap Dönüştürücü ──────────────────────────────────────────────
def spec_to_mermaid_mindmap(spec: dict) -> str:
    """JSON spec'i Mermaid flowchart LR olarak üretir (zihin haritası görünümü).

    `mindmap` diyagram türü yerine `flowchart LR` kullanılır; bu tip tüm
    mermaid versiyonlarında desteklenir ve Türkçe karakterlerle sorunsuz çalışır.
    """
    root, branches = _normalize_branches(spec)

    # Dal renkleri (fg, bg)
    _BRANCH_COLORS = [
        ("#6366f1", "#eef0ff"),
        ("#10b981", "#e8f7f1"),
        ("#f59e0b", "#fff3dd"),
        ("#ef4444", "#fde7e7"),
        ("#8b5cf6", "#f1ebff"),
        ("#06b6d4", "#e0f7fa"),
        ("#ec4899", "#fde4f0"),
        ("#84cc16", "#f0f9de"),
    ]

    def _safe(text: str, maxlen: int = 38) -> str:
        """Mermaid node label — _clean_label + mermaid-safe çıktı."""
        cleaned = _clean_label(str(text or ""), maxlen=maxlen)
        # Mermaid çift tırnak içinde sorun çıkaracak kalan karakterleri temizle
        cleaned = cleaned.replace('"', "'").replace('\\', ' ')
        return cleaned or "?"

    lines = ['flowchart LR']
    lines.append('')
    # Root
    root_lbl = _safe(root, 42)
    lines.append(f'    ROOT(["{root_lbl}"])')

    # Child'ı olan ve olmayan branch'ler ayrı renge sahip olsun
    for i, b in enumerate(branches):
        fg, bg = _BRANCH_COLORS[i % len(_BRANCH_COLORS)]
        bid  = f'B{i}'
        bl   = _safe(b["label"], 38)
        children = b.get("children", [])
        if children:
            lines.append(f'    ROOT --> {bid}["{bl}"]')
        else:
            # Child'sız branch → yuvarlak köşeli stil (farklı görünüm)
            lines.append(f'    ROOT --> {bid}(["{bl}"])')
        for j, c in enumerate(children):
            cid    = f'C{i}x{j}'
            cl_raw = c["label"] if isinstance(c, dict) else str(c)
            cl     = _safe(cl_raw, 36)
            lines.append(f'    {bid} --> {cid}("{cl}")')

    lines.append('')
    # Stil tanımları
    lines.append('    style ROOT fill:#1f2937,color:#ffffff,stroke:#374151,stroke-width:2px')
    for i, b in enumerate(branches):
        fg, bg = _BRANCH_COLORS[i % len(_BRANCH_COLORS)]
        lines.append(f'    style B{i} fill:{fg},color:#ffffff,stroke:{fg},stroke-width:1.5px')
        for j in range(len(b.get("children", []))):
            lines.append(
                f'    style C{i}x{j} fill:{bg},color:#1f2937,'
                f'stroke:{fg},stroke-width:1.5px'
            )

    return "\n".join(lines)


# ── Ana giriş noktaları ──────────────────────────────────────────────────────
def build_mindmap_from_doc(doc_text: str, title: str = "Zihin Haritası",
                            llm_spec: dict | None = None) -> str:
    """LLM spec varsa onu, yoksa belgeden akıllı çıkarım yapar."""
    if llm_spec and isinstance(llm_spec, dict) and llm_spec.get("branches"):
        # LLM çıktısını da normalize et — mindmap_svg.build_mindmap tüm alanları handle eder
        spec = dict(llm_spec)
        if not spec.get("root"):
            spec["root"] = title[:40]
        return build_mindmap(spec, interactive=True, initial_expanded=True)

    branches = extract_branches_from_doc(doc_text, max_branches=6, max_children=4)
    if not branches:
        # Tamamen boş — minimum gösterim
        branches = [{
            "label": "İçerik yetersiz",
            "summary": "Belgeden anlamlı bölüm/cümle çıkarılamadı.",
            "quote": "",
            "children": [],
        }]
    return build_mindmap(
        {"root": title[:40], "branches": branches},
        interactive=True,
        initial_expanded=True,
    )
