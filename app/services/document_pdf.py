# app/services/document_pdf.py
"""
A document spec (document_spec.py) drawn straight to PDF with reportlab: society letterhead (logo, name, address, faint
watermark), the body blocks, and the single-signatory + verification-QR footer. No browser and no HTML engine, so the same bytes can
be downloaded or attached to an e-mail. Text is set in the Noto Sans Devanagari family used by the other server PDFs
(pdf_text.py), so Hindi names and the rupee sign print correctly.

render_pdf() is pure apart from reading the society's own image files: it never fetches a URL.
"""
from __future__ import annotations

import base64
import io
import logging
from pathlib import Path

from app.services import pdf_text as T

log = logging.getLogger(__name__)

ASSETS_ROOT = Path(__file__).resolve().parents[1] / "assets"
NAVY, GREY, RED = "#15304f", "#777777", "#dc3545"
_MAX_IMAGE_BYTES = 8 * 1024 * 1024


# ── images ────────────────────────────────────────────────────────────────────
def image_bytes(url: str, society_id, assets_root: Path | None = None) -> bytes | None:
    """
    The bytes behind a letterhead / QR URL, or None. Accepts a data:image URI, or /assets/<society_id>/<file> and
    /assets/default/... (read from the assets folder; another society's folder is refused). Never opens http(s).
    """
    if not url:
        return None
    try:
        if url.startswith("data:image"):
            head, _, payload = url.partition(",")
            if ";base64" not in head:
                return None
            data = base64.b64decode(payload, validate=False)
            return data if len(data) <= _MAX_IMAGE_BYTES else None
        if not url.startswith("/assets/"):
            return None
        root = (assets_root or ASSETS_ROOT).resolve()
        rel = url[len("/assets/"):].split("?", 1)[0].replace("\\", "/").lstrip("/")
        first = rel.split("/", 1)[0]
        if first.isdigit() and str(society_id) != first:
            return None
        target = (root / rel).resolve()
        if root not in target.parents or not target.is_file() or target.stat().st_size > _MAX_IMAGE_BYTES:
            return None
        return target.read_bytes()
    except Exception:                                                      # noqa: BLE001 - a bad picture must not stop the PDF
        log.warning("letterhead image could not be read: %s", url[:80])
        return None


def _png(data: bytes, *, blend_white: float | None = None):
    """(PNG BytesIO, width, height) for any readable picture; `blend_white` fades it towards white (the watermark)."""
    from PIL import Image as PILImage
    im = PILImage.open(io.BytesIO(data))
    im.load()
    if blend_white is not None:
        im = im.convert("RGB")
        im = PILImage.blend(PILImage.new("RGB", im.size, (255, 255, 255)), im, blend_white)
    else:
        im = im.convert("RGBA") if im.mode in ("RGBA", "LA", "P") else im.convert("RGB")
    buf = io.BytesIO()
    im.save(buf, format="PNG")
    buf.seek(0)
    return buf, im.size[0], im.size[1]


def _image_flow(data: bytes | None, max_w: float, max_h: float):
    if not data:
        return None
    from reportlab.platypus import Image
    try:
        buf, w, h = _png(data)
        k = min(max_w / w, max_h / h)
        return Image(buf, w * k, h * k)
    except Exception:                                                      # noqa: BLE001
        return None


# ── text helpers ────────────────────────────────────────────────────────────
def _drop_missing(s: str) -> str:
    """Characters the PDF font lacks (for example the warning sign) would print as empty boxes; replace them."""
    if not T.fonts_ok():
        return s
    try:
        from reportlab.pdfbase import pdfmetrics
        cmap = pdfmetrics.getFont(T.FAMILY).face.charToGlyph
    except Exception:                                                      # noqa: BLE001
        return s
    out = []
    for ch in s:
        if ch in "\n\t " or ord(ch) in cmap:
            out.append(ch)
        elif ch == "⚠":
            out.append("!")
        else:
            out.append("?")
    return "".join(out)


def _m(s) -> str:
    return T.mark(_drop_missing("" if s is None else str(s)))


def _hexcolor(c: str, default: str):
    from reportlab.lib import colors
    c = (c or "").strip()
    if not c:
        return colors.HexColor(default)
    if c.startswith("#"):
        h = c[1:]
        if len(h) == 3:
            h = "".join(ch * 2 for ch in h)
        elif len(h) == 8:
            h = h[:6]
        c = "#" + h
    try:
        return colors.HexColor(c)
    except Exception:                                                      # noqa: BLE001
        return colors.HexColor(default)


# ── the document ──────────────────────────────────────────────────────────────
def render_pdf(spec: dict, *, assets_root: Path | None = None) -> bytes:
    from reportlab.lib import colors
    from reportlab.lib.enums import TA_CENTER, TA_LEFT, TA_RIGHT
    from reportlab.lib.pagesizes import A4, landscape
    from reportlab.lib.units import mm
    from reportlab.lib.utils import ImageReader
    from reportlab.platypus import (
        BaseDocTemplate,
        Frame,
        HRFlowable,
        KeepTogether,
        PageTemplate,
        Paragraph,
        Spacer,
        Table,
        TableStyle,
    )

    sid = spec.get("society_id")
    page = landscape(A4) if spec.get("orientation") == "landscape" else A4
    margin = 15 * mm
    avail_w = page[0] - 2 * margin
    align_of = {"left": TA_LEFT, "right": TA_RIGHT, "center": TA_CENTER}

    # watermark: the society's login background, faded to ~20% and drawn behind every page
    wm = None
    bg = image_bytes(spec.get("background_url", ""), sid, assets_root)
    if bg:
        try:
            buf, w, h = _png(bg, blend_white=0.2)
            wm = (ImageReader(buf), w, h)
        except Exception:                                                  # noqa: BLE001
            wm = None

    def on_page(canvas, doc):
        if wm:
            reader, w, h = wm
            k = max(page[0] / w, page[1] / h)                              # "cover"
            dw, dh = w * k, h * k
            canvas.saveState()
            canvas.drawImage(reader, (page[0] - dw) / 2, (page[1] - dh) / 2, dw, dh)
            canvas.restoreState()

    out = io.BytesIO()
    doc = BaseDocTemplate(out, pagesize=page, leftMargin=margin, rightMargin=margin, topMargin=margin, bottomMargin=margin,
                          title=_drop_missing(spec.get("title") or "Document"), author=_drop_missing(spec.get("society_name") or ""),
                          creator="EstateHub")
    doc.addPageTemplates([PageTemplate(id="p", frames=[Frame(margin, margin, avail_w, page[1] - 2 * margin, id="f", leftPadding=0,
                                                              rightPadding=0, topPadding=0, bottomPadding=0)], onPage=on_page)])

    story: list = []

    # ── letterhead
    logo = _image_flow(image_bytes(spec.get("logo_url", ""), sid, assets_root), 55 * mm, 16 * mm)
    if logo:
        logo.hAlign = "CENTER"
        story += [logo, Spacer(1, 3)]
    if spec.get("society_name"):
        story.append(Paragraph(_m(spec["society_name"]), T.style("lh_name", 16, bold=True, align=TA_CENTER, textColor=_hexcolor(NAVY, NAVY))))
    if spec.get("society_address"):
        story.append(Paragraph(_m(spec["society_address"]), T.style("lh_addr", 8.5, align=TA_CENTER, textColor=_hexcolor(GREY, GREY))))
    story += [Spacer(1, 6), HRFlowable(width="100%", thickness=1.5, color=_hexcolor("#c4cddb", "#c4cddb")), Spacer(1, 10)]

    # ── body
    for blk in spec.get("blocks") or []:
        k = blk.get("k")
        if k == "heading":
            story.append(Paragraph(_m(blk.get("text")), T.style("h", 13, bold=True, align=TA_CENTER, spaceBefore=4, spaceAfter=10)))
        elif k == "note":
            col = RED if blk.get("tone") != "muted" else GREY
            story.append(Paragraph(_m(blk.get("text")), T.style("note", 9.5, bold=True, align=TA_CENTER, spaceAfter=10, textColor=_hexcolor(col, col))))
        elif k == "rows":
            data = [[Paragraph(_m(a), T.style("rl", 9.5, textColor=_hexcolor(GREY, GREY))),
                     Paragraph(_m(b).replace("\n", "<br/>"), T.style("rv", 10, bold=True))] for a, b in blk.get("rows", [])]
            if data:
                t = Table(data, colWidths=[avail_w * 0.35, avail_w * 0.65] if page[0] < page[1] else [avail_w * 0.25, avail_w * 0.75])
                t.setStyle(TableStyle([("VALIGN", (0, 0), (-1, -1), "TOP"), ("TOPPADDING", (0, 0), (-1, -1), 4),
                                       ("BOTTOMPADDING", (0, 0), (-1, -1), 4), ("LEFTPADDING", (0, 0), (-1, -1), 0)]))
                story += [t, Spacer(1, 6)]
        elif k == "text":
            size = float(blk.get("size") or 10.5)
            raw = str(blk.get("text") or "")
            lines = _drop_missing(raw).split("\n")
            ttl = blk.get("title") or {}
            for i, ln in enumerate(lines):
                if i == 0 and ttl and ((ln.strip().upper().startswith(ttl["match"])) if ttl.get("starts") else (ln.strip().upper() == ttl["match"])):
                    story.append(Paragraph(T.mark(ln), T.style("tt", float(ttl.get("size") or 18) * 0.8, bold=True, align=TA_CENTER, spaceBefore=4, spaceAfter=8,
                                                               textColor=_hexcolor(blk.get("color"), "#000000"))))
                    continue
                if not ln.strip():
                    story.append(Spacer(1, size * 0.7))
                    continue
                story.append(Paragraph(T.lines(ln)[0], T.style("tx", size, bold=bool(blk.get("bold")), spaceAfter=2,
                                                               textColor=_hexcolor(blk.get("color"), "#000000"))))
            story.append(Spacer(1, 6))
        elif k == "table":
            story += _table_flow(blk, avail_w, landscape_page=page[0] > page[1], align_of=align_of, colors=colors, Paragraph=Paragraph,
                                 Table=Table, TableStyle=TableStyle, Spacer=Spacer)

    # ── footer: signatory + verification QR
    if spec.get("footer", True):
        sig = _image_flow(image_bytes(spec.get("signature_url", ""), sid, assets_root), 42 * mm, 14 * mm)
        qr = _image_flow(image_bytes(spec.get("qr_url", ""), sid, assets_root), 24 * mm, 24 * mm)
        left = [sig if sig else Spacer(1, 14 * mm),
                HRFlowable(width=55 * mm, thickness=0.7, color=_hexcolor("#999999", "#999999"), hAlign="LEFT"),
                Paragraph(_m(spec.get("secretary_name") or "Authorised Signatory"), T.style("sg", 9.5, bold=True)),
                Paragraph("Authorised Signatory", T.style("sg2", 8, textColor=_hexcolor("#999999", "#999999")))]
        right = ([qr, Paragraph(_m(spec.get("qr_caption") or ""), T.style("qc", 7.5, align=TA_CENTER, textColor=_hexcolor("#999999", "#999999")))]
                 if qr else [Spacer(1, 1)])
        ft = Table([[left, right]], colWidths=[avail_w * 0.65, avail_w * 0.35])
        ft.setStyle(TableStyle([("VALIGN", (0, 0), (-1, -1), "BOTTOM"), ("ALIGN", (1, 0), (1, 0), "RIGHT"), ("LEFTPADDING", (0, 0), (-1, -1), 0),
                                ("RIGHTPADDING", (0, 0), (-1, -1), 0), ("LINEABOVE", (0, 0), (-1, 0), 0.5, _hexcolor("#cccccc", "#cccccc")),
                                ("TOPPADDING", (0, 0), (-1, -1), 10)]))
        story += [Spacer(1, 22), KeepTogether([ft])]

    doc.build(story)
    return out.getvalue()


def _table_flow(blk, avail_w, *, landscape_page, align_of, colors, Paragraph, Table, TableStyle, Spacer):
    from reportlab.lib.enums import TA_LEFT
    header = blk.get("header") or []
    body = blk.get("rows") or []
    all_rows = ([header] if header else []) + body
    ncols = max((sum(max(1, int(c.get("s") or 1)) for c in r) for r in all_rows), default=0)
    if not ncols:
        return []
    size = 7.5 if (landscape_page or ncols > 5) else 9

    # column widths follow the longest word-wrapped line in each column, within sensible bounds
    weight = [4.0] * ncols
    for r in all_rows:
        ci = 0
        for c in r:
            span = max(1, int(c.get("s") or 1))
            if span == 1 and ci < ncols:
                longest = max((len(x) for x in str(c.get("t", "")).split("\n")), default=1)
                weight[ci] = max(weight[ci], min(longest, 34))
            ci += span
    tot = sum(weight) or 1
    widths = [avail_w * w / tot for w in weight]

    data, spans, styles = [], [], []

    def build_row(r, ridx, is_head):
        cells, ci = [], 0
        for c in r:
            span = max(1, int(c.get("s") or 1))
            col = c.get("c") or ("#ffffff" if is_head else "")
            st = T.style(f"tc{ridx}_{ci}", size, bold=bool(c.get("b")) or is_head, align=align_of.get(c.get("a"), TA_LEFT),
                         textColor=_hexcolor(col, "#222222"))
            cells.append(Paragraph(_m(c.get("t")).replace("\n", "<br/>"), st))
            if c.get("bg") or is_head:
                styles.append(("BACKGROUND", (ci, ridx), (ci + span - 1, ridx), _hexcolor(c.get("bg") or NAVY, NAVY)))
            if span > 1:
                spans.append(("SPAN", (ci, ridx), (ci + span - 1, ridx)))
                cells += [""] * (span - 1)
            ci += span
        cells += [""] * (ncols - len(cells))
        return cells

    for i, r in enumerate(all_rows):
        data.append(build_row(r, i, bool(header) and i == 0))
    t = Table(data, colWidths=widths, repeatRows=1 if header else 0)
    t.setStyle(TableStyle([("GRID", (0, 0), (-1, -1), 0.4, colors.HexColor("#c9d1dc")), ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
                           ("TOPPADDING", (0, 0), (-1, -1), 3), ("BOTTOMPADDING", (0, 0), (-1, -1), 3),
                           ("LEFTPADDING", (0, 0), (-1, -1), 4), ("RIGHTPADDING", (0, 0), (-1, -1), 4)] + styles + spans))
    return [t, Spacer(1, 10)]
