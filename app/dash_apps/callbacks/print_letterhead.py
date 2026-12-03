# app/dash_apps/callbacks/print_letterhead.py
"""
Shared letterhead for every printed document (receipts, NOCs, event tickets,
and any future print flow). Save as PDF / Email use the server-side twin in
app/services/document_pdf.py, drawn from the same document spec.

Why this exists
----------------
The header/watermark/footer layout lives here once; each document supplies only its
body blocks (app/services/document_spec.py) and its branding assets.

Two halves:
  - get_letterhead_assets(society, society_id) — Python side, resolves the
    society's logo / login_background / secretary_sign columns to actual
    URLs via renderers.get_image_url, so callers don't need to know the
    /assets/<society_id>/<file> URL convention themselves.
  - LETTERHEAD_JS — JS helpers (buildLetterheadDoc, renderBlocks, printWhenReady)
    that callbacks/document_actions.py concatenates onto its Print handler.

Design choices carried over from the clarifying-questions round:
  - Print background reuses societies.login_background (no new column) —
    rendered as a faint (20% opacity) full-page watermark, not a loud image,
    so it doesn't fight with the printed text. The PDF draws it the same way.
  - Signature reuses societies.secretary_sign (no separate admin_signature
    column).
"""

QR_CAPTION = "Scan to verify this document"


def get_letterhead_assets(society: dict, society_id) -> dict:
    """
    Resolve a society's branding columns to URLs the print window's <img>
    tags can load directly. Returns empty strings (not None) for missing
    assets so JS string-concatenation callers don't need null checks.
    """
    from app.dash_apps.drilldown.renderers import get_image_url

    society = society or {}
    # The serving Secretary's own record wins (name + signature image); the society columns are the fallback.
    sec = {}
    try:
        from database.db_manager import db
        sec = db._execute("SELECT holder_name, signature_image FROM committee_offices WHERE society_id=%s AND office_code='secretary' "
                          "AND status='active' ORDER BY term_start DESC LIMIT 1", (society_id,), fetch_one=True) or {}
    except Exception:  # noqa: BLE001
        sec = {}
    return {
        "society_name": society.get("name") or "",
        "society_address": society.get("address") or "",
        "secretary_name": sec.get("holder_name") or society.get("secretary_name") or "Authorised Signatory",
        "logo_url": get_image_url(society.get("logo"), None, "society", society_id) or "",
        "background_url": get_image_url(society.get("login_background"), None, "society", society_id) or "",
        "signature_url": get_image_url(sec.get("signature_image") or society.get("secretary_sign"), None, "society", society_id) or "",
    }


# ── JS shared by every Print button ─────────────────────────────────────────
#   esc(s)                       HTML-escape (names and text come from the database and from the person editing a NOC)
#   buildLetterheadDoc(opts)     the printable page: watermark, header, body, signatory + QR footer
#   renderBlocks(blocks, edit)   a document spec's body blocks (document_spec.py) as HTML
#   printWhenReady(w)            call w.print() only after every picture in the print window has loaded
#
# opts: { title, societyName, societyAddress, logoUrl, backgroundUrl, bodyHtml, signatureUrl, secretaryName,
#         qrUrl, qrCaption, printWidth, landscape, footer }
# All fields are optional except bodyHtml; header/footer parts quietly collapse when their asset URL is empty, so a society with
# no logo/signature/QR yet still gets a clean printout, not broken <img> tags.
#
# The watermark is an <img> (not a CSS background) so it prints without the browser's "background graphics" setting and so
# printWhenReady() can wait for it like every other picture.
LETTERHEAD_JS = r"""
function esc(s) {
    return String(s == null ? '' : s).replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;').replace(/"/g, '&quot;');
}

function safeUrl(u) {
    u = String(u || '');
    return /^(data:image\/|\/assets\/|https?:\/\/)/i.test(u) ? esc(u) : '';
}

function buildLetterheadDoc(o) {
    var bgUrl = safeUrl(o.backgroundUrl), logoUrl = safeUrl(o.logoUrl), sigUrl = safeUrl(o.signatureUrl), qrUrl = safeUrl(o.qrUrl);

    var bg = bgUrl
        ? '<img alt="" src="' + bgUrl + '" style="position:fixed;top:0;left:0;width:100%;height:100%;' +
          'object-fit:cover;opacity:0.2;z-index:-1" />'
        : '';

    var logo = logoUrl
        ? '<img alt="" src="' + logoUrl + '" style="height:56px;max-width:160px;object-fit:contain;margin-bottom:8px" />'
        : '';

    var header = (
        '<div style="text-align:center;margin-bottom:20px;padding-bottom:14px;border-bottom:2px solid #15304f22">' +
        logo +
        '<div style="font-weight:800;font-size:18px;color:#15304f">' + esc(o.societyName) + '</div>' +
        (o.societyAddress ? '<div style="font-size:11px;color:#777;margin-top:2px">' + esc(o.societyAddress) + '</div>' : '') +
        '</div>'
    );

    var sigBlock = sigUrl
        ? '<img alt="" src="' + sigUrl + '" style="height:46px;object-fit:contain;display:block;margin-bottom:4px" />'
        : '<div style="height:46px"></div>';

    var qrBlock = qrUrl
        ? ('<div style="text-align:center">' +
           '<img alt="" src="' + qrUrl + '" style="width:76px;height:76px;border:1px solid #ddd;border-radius:6px" />' +
           '<div style="font-size:9px;color:#999;margin-top:4px;max-width:90px">' + esc(o.qrCaption || 'Scan to verify') + '</div>' +
           '</div>')
        : '';

    var footer = (o.footer === false) ? '' : (
        '<div style="display:flex;justify-content:space-between;align-items:flex-end;' +
        'margin-top:40px;padding-top:14px;border-top:1px dashed #ccc">' +
        '<div style="text-align:center;min-width:170px">' +
        sigBlock +
        '<div style="font-size:11px;font-weight:600;border-top:1px solid #999;padding-top:4px;margin-top:2px">' +
        esc(o.secretaryName || 'Authorised Signatory') + '</div>' +
        '<div style="font-size:9px;color:#999">Authorised Signatory</div>' +
        '</div>' +
        qrBlock +
        '</div>'
    );

    return (
        '<!DOCTYPE html><html><head><meta charset="utf-8"><title>' + esc(o.title || 'Document') + '</title>' +
        '<style>' +
        '@page{size:A4' + (o.landscape ? ' landscape' : '') + ';margin:10mm}' +
        'html,body{margin:0}' +
        'body{font-family:Arial,sans-serif;padding:24px;max-width:' + esc(o.printWidth || '650px') +
        ';margin:auto;position:relative}' +
        '@media print{body{padding:8px 4px}img{max-width:100%}}' +
        '</style>' +
        '</head><body>' +
        bg + header + (o.bodyHtml || '') + footer +
        '</body></html>'
    );
}

function renderBlocks(blocks, edited) {
    return (blocks || []).map(function(b) {
        if (b.k === 'heading') {
            return '<h3 style="text-align:center;margin:10px 0 20px">' + esc(b.text) + '</h3>';
        }
        if (b.k === 'note') {
            return '<div style="text-align:center;font-weight:bold;margin-bottom:15px;color:' +
                   (b.tone === 'muted' ? '#777' : '#dc3545') + '">' + esc(b.text) + '</div>';
        }
        if (b.k === 'rows') {
            return '<table style="width:100%;font-size:13px;border-collapse:collapse">' + (b.rows || []).map(function(r) {
                return '<tr><td style="padding:6px 0;color:#777;width:35%;vertical-align:top">' + esc(r[0]) + '</td>' +
                       '<td style="padding:6px 0;font-weight:600">' + esc(r[1]).replace(/\n/g, '<br>') + '</td></tr>';
            }).join('') + '</table>';
        }
        if (b.k === 'text') {
            var txt = (b.editable && edited != null) ? String(edited) : String(b.text || '');
            var lines = txt.split('\n');
            var t = b.title || null;
            var first = (lines[0] || '').trim().toUpperCase();
            var isTitle = t && (t.starts ? first.indexOf(t.match) === 0 : first === t.match);
            var col = b.color ? 'color:' + esc(b.color) + ';' : '';
            var wt = b.bold ? 'font-weight:bold;' : '';
            var font = b.editable ? 'font-family:Georgia,serif;' : '';
            return '<div style="' + font + 'font-size:' + (Number(b.size) || 10.5) + 'pt;line-height:1.6">' + lines.map(function(l, i) {
                if (i === 0 && isTitle) {
                    return '<p style="margin:8px 0;text-align:center;font-size:' + (Number(t.size) || 18) + 'px;font-weight:bold">' + (esc(l) || '&nbsp;') + '</p>';
                }
                return '<p style="margin:4px 0;white-space:pre-wrap;' + col + wt + '">' + (esc(l) || '&nbsp;') + '</p>';
            }).join('') + '</div>';
        }
        if (b.k === 'table') {
            function td(c, head) {
                var st = 'padding:5px 8px;font-size:10px;border:1px solid #e3e8ef;text-align:' + esc(c.a || 'left') + ';' +
                         (c.c ? 'color:' + esc(c.c) + ';' : '') + ((c.b || head) ? 'font-weight:bold;' : '') +
                         (c.bg ? 'background:' + esc(c.bg) + ';' : '');
                if (head) { st += 'background:#15304f;color:#fff;border-color:#15304f;'; }
                return '<' + (head ? 'th' : 'td') + ' style="' + st + '"' + (c.s > 1 ? ' colspan="' + Number(c.s) + '"' : '') + '>' +
                       esc(c.t).replace(/\n/g, '<br>') + '</' + (head ? 'th' : 'td') + '>';
            }
            return '<table style="width:100%;border-collapse:collapse;margin:8px 0 14px">' +
                   ((b.header || []).length ? '<thead><tr>' + b.header.map(function(c) { return td(c, true); }).join('') + '</tr></thead>' : '') +
                   '<tbody>' + (b.rows || []).map(function(r) { return '<tr>' + r.map(function(c) { return td(c, false); }).join('') + '</tr>'; }).join('') +
                   '</tbody></table>';
        }
        return '';
    }).join('');
}

function printWhenReady(w) {
    var done = false;
    function go() {
        if (done) return;
        done = true;
        try { w.focus(); w.print(); } catch (e) { /* the window was closed */ }
    }
    var imgs = [].slice.call((w.document && w.document.images) || []);
    var pending = imgs.filter(function(i) { return !i.complete; }).length;
    if (!pending) { setTimeout(go, 50); return; }
    function one() { if (--pending <= 0) go(); }
    imgs.forEach(function(im) {
        if (!im.complete) { im.addEventListener('load', one); im.addEventListener('error', one); }
    });
    setTimeout(go, 6000);      // never hang on a picture that neither loads nor fails
}
"""


def clientside_iife(js: str, fn_name: str) -> str:
    """
    Wrap a clientside callback's JS source in an IIFE that returns the real
    handler function.

    Dash injects the inline JS by literally doing
        ns["<hash>"] = <clientside_function>;
    If <clientside_function> is several `function foo(){}` declarations (the
    common "helpers + main function" pattern used by the print/PDF callbacks
    here), only the FIRST declaration is assigned to ns["<hash>"] — so the
    main handler is silently never called and the button does nothing. Wrapping
    everything in `(function(){ ...; return <fn_name>; })()` makes the whole
    thing a single expression that evaluates to the intended handler, fixing
    every print/PDF flow at once.
    """
    return "(function(){\n" + js + "\nreturn " + fn_name + ";\n})();"
