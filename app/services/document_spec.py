# app/services/document_spec.py
"""
One server-built, signed description of a printable document.

Why this exists
---------------
Print, Save as PDF and Email used to be three separate pieces of browser JavaScript per document type (receipt, expense,
NOC, agreement, event ticket, vendor pass, poll, 6 Statements), each with its own copy of the body markup, and the "PDF" was
a browser html2pdf pass that could not be e-mailed. Now each card builds ONE spec here, in Python, and:

  * Print     renders the spec in the browser (shared JS in print_letterhead.py / document_actions.py);
  * Save PDF  renders the same spec with reportlab on the server (document_pdf.py);
  * Email     renders the same PDF on the server and sends it as an attachment (mailer.py).

The spec travels to the browser inside a dcc.Store, and comes back with every click, so it is SIGNED: an HMAC-SHA256 over
(signed-in user id, society id, canonical JSON of the spec). The server refuses a spec that was edited in the browser, that
belongs to another user, or that belongs to another society. Without this, anyone could ask the server to e-mail a forged
receipt on the society's letterhead.

A spec holds only str / int / bool / None / list / dict values, so it survives the JSON round trip through the browser
byte-for-byte (sign_spec normalises it first).

Block kinds (spec["blocks"]):
  {"k": "heading", "text"}                         centred title
  {"k": "rows",    "rows": [[label, value], ..]}   two-column "label  value" list
  {"k": "text",    "text", "editable", "title"}    free text, one paragraph per line; "editable" text may be replaced by an
                                                   administrator's edit (NOC / Agreement text boxes)
  {"k": "note",    "text", "tone"}                 one emphasised line ("danger" red, "muted" grey)
  {"k": "table",   "header": [cell..], "rows": [[cell..]..]}   cell = {"t", "a", "c", "b", "bg", "s"}
"""
from __future__ import annotations

import hashlib
import hmac
import json
import re
from html.parser import HTMLParser

from app.config import Config

DEFAULT_QR_CAPTION = "Scan to verify this document"
SPEC_VERSION = 1
MAX_EDIT_CHARS = 30000


class SpecError(Exception):
    """The document spec is missing, tampered with, or belongs to somebody else."""


# ── block constructors ────────────────────────────────────────────────────────
def _s(v) -> str:
    return "" if v is None else str(v)


def heading(text) -> dict:
    return {"k": "heading", "text": _s(text)}


def rows(pairs) -> dict:
    return {"k": "rows", "rows": [[_s(a), _s(b)] for a, b in pairs if a is not None]}


def text(body, *, editable: bool = False, title: str | None = None, title_starts: bool = False, title_size: int = 18,
         size: float = 10.5) -> dict:
    """Free text. `title` names a first line that is drawn big and centred (exact match, or starts-with)."""
    blk = {"k": "text", "text": _s(body), "editable": bool(editable), "size": size}
    if title:
        blk["title"] = {"match": title.upper(), "starts": bool(title_starts), "size": int(title_size)}
    return blk


def note(body, tone: str = "danger") -> dict:
    return {"k": "note", "text": _s(body), "tone": tone if tone in ("danger", "muted") else "danger"}


def cell(t, a: str = "left", c: str = "", b: bool = False, bg: str = "", s: int = 1) -> dict:
    return {"t": _s(t), "a": a if a in ("left", "right", "center") else "left", "c": _s(c), "b": bool(b), "bg": _s(bg), "s": int(s)}


def table(header, body_rows) -> dict:
    """header: list of str or cell dicts; body_rows: list of lists of str or cell dicts."""
    def _c(x):
        return x if isinstance(x, dict) else cell(x)
    return {"k": "table", "header": [_c(h) for h in (header or [])], "rows": [[_c(x) for x in r] for r in body_rows]}


# ── the spec ──────────────────────────────────────────────────────────────────
def new_spec(*, kind: str, title: str, filename: str, society_id, letterhead: dict, blocks: list,
             qr_url: str = "", qr_caption: str = DEFAULT_QR_CAPTION, footer: bool = True, orientation: str = "portrait",
             width: str = "600px", email_to: str = "", subject: str = "", email_body: str = "", stamp: dict | None = None,
             archive: dict | None = None, blocked: str = "") -> dict:
    """
    letterhead: the dict from print_letterhead.get_letterhead_assets() (society name/address, logo, background, signature,
    secretary name). `footer=False` drops the single-signatory + QR footer (the Agreement carries a two-party block in its text).
    `stamp` = {"table": "receipts", "id": 12} names the row whose last_printed_at / last_emailed_at is set. `blocked` is a
    reason the document may not be printed / saved / e-mailed (the NOC card of an apartment with dues). `archive` =
    {"kind": "noc" | "agreement", "id": 7}: an administrator's Print / Save PDF / Email also files the sealed, hashed PDF copy
    (document_archive.py), and that same PDF is what Save PDF and Email deliver.
    """
    try:
        sid = int(society_id) if society_id is not None else None
    except (TypeError, ValueError):
        sid = None
    lh = letterhead or {}
    spec = {
        "v": SPEC_VERSION, "kind": kind, "title": _s(title), "filename": re.sub(r"[^A-Za-z0-9_.-]+", "_", _s(filename)) or "document",
        "society_id": sid,
        "society_name": _s(lh.get("society_name")), "society_address": _s(lh.get("society_address")),
        "logo_url": _s(lh.get("logo_url")), "background_url": _s(lh.get("background_url")),
        "signature_url": _s(lh.get("signature_url")), "secretary_name": _s(lh.get("secretary_name")),
        "qr_url": _s(qr_url), "qr_caption": _s(qr_caption), "footer": bool(footer),
        "orientation": "landscape" if orientation == "landscape" else "portrait", "width": _s(width),
        "email_to": _s(email_to), "subject": _s(subject) or _s(title),
        "email_body": _s(email_body), "blocked": _s(blocked),
        "stamp": ({"table": _s(stamp.get("table")), "id": int(stamp["id"])} if stamp and stamp.get("id") not in (None, "", "—") else None),
        "archive": ({"kind": _s(archive.get("kind")), "id": int(archive["id"])} if archive and archive.get("id") not in (None, "", "—") else None),
        "blocks": blocks,
    }
    return _normalise(spec)


def _normalise(spec: dict) -> dict:
    """Round-trip through JSON so what is signed is exactly what the browser will send back."""
    return json.loads(json.dumps(spec, default=str, ensure_ascii=False))


def _key() -> bytes:
    k = str(getattr(Config, "SECRET_KEY", "") or "")
    if not k:
        raise SpecError("No signing key is configured on this server.")
    return k.encode("utf-8")


def _mac(spec: dict, user_id, society_id) -> str:
    canon = json.dumps(spec, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    msg = f"{user_id}|{society_id}|{canon}".encode("utf-8")
    return hmac.new(_key(), msg, hashlib.sha256).hexdigest()


def sign_spec(spec: dict, user_id) -> dict:
    """The token that goes into the card's dcc.Store: {"spec": ..., "sig": ...}, bound to this user and society."""
    spec = _normalise(spec)
    return {"spec": spec, "sig": _mac(spec, user_id, spec.get("society_id"))}


def verify_spec(token, *, user_id, society_id, any_society: bool = False) -> dict:
    """The verified spec, or SpecError. `society_id` is the SERVER session's society, never a browser value."""
    if user_id is None or not isinstance(token, dict) or not isinstance(token.get("spec"), dict) or not isinstance(token.get("sig"), str):
        raise SpecError("This document is no longer available. Please reopen it and try again.")
    spec = token["spec"]
    if not hmac.compare_digest(_mac(spec, user_id, spec.get("society_id")), token["sig"]):
        raise SpecError("This document could not be verified. Please reopen it and try again.")
    if not any_society and (society_id is None or spec.get("society_id") != int(society_id)):
        raise SpecError("This document belongs to another society.")
    return spec


def apply_text_edit(spec: dict, edited, *, role) -> dict:
    """
    The NOC / Agreement text boxes are editable before printing. Print is only the browser, but PDF and Email come from the
    server, so the edit is accepted there only from an administrator (an owner who changed the box in their browser must not be
    able to e-mail a doctored NOC on the society's letterhead). Anyone else gets the text that was signed.
    """
    if edited is None or role not in ("admin", "master") or not isinstance(edited, str):
        return spec
    edited = edited[:MAX_EDIT_CHARS]
    out = dict(spec)
    out["blocks"] = [dict(b, text=edited) if b.get("k") == "text" and b.get("editable") else b for b in spec.get("blocks", [])]
    return out


# ── HTML -> blocks (the 6 Statements body is built as HTML by renderers.py) ───────────────────────────────────────────
_STYLE_RE = re.compile(r"\s*([a-zA-Z-]+)\s*:\s*([^;]+)")
_HEX = re.compile(r"^#[0-9a-fA-F]{3,8}$")


def _style(attrs) -> dict:
    raw = dict(attrs).get("style") or ""
    return {m.group(1).lower(): m.group(2).strip() for m in _STYLE_RE.finditer(raw)}


def _is_bold(st: dict) -> bool:
    w = st.get("font-weight", "").lower()
    return w == "bold" or (w.isdigit() and int(w) >= 600)


def _hex(st: dict, key: str) -> str:
    v = st.get(key, "")
    return v if _HEX.match(v) else ""


class _BodyParser(HTMLParser):
    """Just enough HTML for the statements: tables (with colour / bold / alignment / colspan per cell), headings and paragraphs."""

    BLOCK = {"div", "p", "h1", "h2", "h3", "h4", "h5", "h6"}

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.blocks: list[dict] = []
        self.buf: list[str] = []
        self.flow_bold = False
        self.flow_color = ""
        self.flow_small = False
        self.stack: list[tuple[str, dict]] = []
        self.table: dict | None = None
        self.row: list[dict] | None = None
        self.cell: dict | None = None

    # flow text outside tables
    def _flush(self):
        t = re.sub(r"[ \t ]+", " ", "".join(self.buf)).strip()
        t = re.sub(r"\s*\n\s*", "\n", t)
        if t:
            self.blocks.append({"k": "text", "text": t, "bold": self.flow_bold, "color": self.flow_color, "small": self.flow_small,
                                "editable": False, "size": 9.5 if self.flow_small else 10.5})
        self.buf, self.flow_bold, self.flow_color, self.flow_small = [], False, "", False

    def handle_starttag(self, tag, attrs):
        st = _style(attrs)
        self.stack.append((tag, st))
        if tag == "table":
            self._flush()
            self.table = {"header": [], "rows": []}
        elif tag == "tr" and self.table is not None:
            self.row = []
        elif tag in ("td", "th") and self.row is not None:
            try:
                span = max(1, int(dict(attrs).get("colspan") or 1))
            except ValueError:
                span = 1
            self.cell = {"t": [], "th": tag == "th", "a": st.get("text-align", "left"), "c": _hex(st, "color"),
                         "b": _is_bold(st) or tag == "th", "bg": _hex(st, "background") or _hex(st, "background-color"), "s": span}
        elif tag == "br":
            (self.cell["t"] if self.cell else self.buf).append("\n")
        elif tag in self.BLOCK:
            if self.cell is not None:
                if self.cell["t"] and not "".join(self.cell["t"]).endswith("\n"):
                    self.cell["t"].append("\n")
            elif self.table is None:
                self._flush()
        if self.cell is not None:
            if st.get("color") and not self.cell["c"] and tag not in ("td", "th"):
                self.cell["c"] = _hex(st, "color")
            if _is_bold(st) and tag not in ("td", "th"):
                self.cell["b"] = True
        elif self.table is None and tag not in ("br",):
            if _is_bold(st):
                self.flow_bold = True
            if st.get("color") and not self.flow_color:
                self.flow_color = _hex(st, "color")
            fs = st.get("font-size", "")
            if fs.endswith("px") and fs[:-2].replace(".", "", 1).isdigit() and float(fs[:-2]) <= 10:
                self.flow_small = True

    def handle_endtag(self, tag):
        if self.stack:
            self.stack.pop()
        if tag in ("td", "th") and self.cell is not None and self.row is not None:
            c = self.cell
            txt = re.sub(r"[ \t ]+", " ", "".join(c["t"]))
            txt = re.sub(r"\s*\n\s*", "\n", txt).strip()
            self.row.append({"t": txt, "a": c["a"] if c["a"] in ("left", "right", "center") else "left", "c": c["c"],
                             "b": bool(c["b"]), "bg": c["bg"], "s": c["s"], "_th": c["th"]})
            self.cell = None
        elif tag == "tr" and self.row is not None and self.table is not None:
            if self.row:
                self.table["rows"].append(self.row)
            self.row = None
        elif tag == "table" and self.table is not None:
            rws = self.table["rows"]
            header, body = [], rws
            if rws and all(c.get("_th") for c in rws[0]):
                header, body = rws[0], rws[1:]
            clean = lambda c: {k: v for k, v in c.items() if k != "_th"}    # noqa: E731
            # a lone full-width <th> row (the balance sheet's "Liabilities & Equity" banner) stays a bold row of the table
            body = [[clean(c) if not c.get("_th") else dict(clean(c), b=True, bg=c.get("bg") or "#15304f", c=c.get("c") or "#ffffff")
                     for c in r] for r in body]
            self.blocks.append({"k": "table", "header": [clean(c) for c in header], "rows": body})
            self.table = None
        elif tag in ("span", "strong", "b", "em", "i") and self.cell is None and self.table is None:
            self.buf.append(" ")
        elif tag in self.BLOCK and self.cell is None and self.table is None:
            self._flush()

    def handle_data(self, data):
        if self.cell is not None:
            self.cell["t"].append(data)
        elif self.table is None:
            self.buf.append(data)

    def close(self):
        super().close()
        self._flush()


def html_to_blocks(html: str) -> list[dict]:
    p = _BodyParser()
    p.feed(html or "")
    p.close()
    return p.blocks
