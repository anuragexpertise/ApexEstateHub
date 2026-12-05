"""Build the EstateHub Society Onboarding Checklist PDF, styled like the marketing brochure.

Usage:
    pip install reportlab
    python build_onboarding_checklist.py

Writes EstateHub_Onboarding_Checklist.pdf next to this script.

It reuses the brochure's building blocks (palette, Font Awesome icons, Card / Tile / Banner / StepFlow,
section headers, table style) by executing the top part of build_brochure.py, so the two documents stay
visually identical. Nothing is built or written by that step except the helper definitions.
All checklist text lives in this file and is edited by hand.
"""
from datetime import date
from pathlib import Path

_SRC = (Path(__file__).resolve().parent / "build_brochure.py").read_text(encoding="utf-8")
_HELPERS = _SRC.split("doc = SimpleDocTemplate(")[0]          # everything before the brochure's own story
exec(compile(_HELPERS, "build_brochure.py (helpers)", "exec"))  # noqa: S102 - our own sibling file

out = ROOT / "EstateHub_Onboarding_Checklist.pdf"
VERSION = "1.0"          # bump when the checklist content changes
YEAR = date.today().year
COVER_IMAGE = ROOT / "estate_management.jpg"   # same photo as the brochure cover

# A few extra icons (codepoints from Font Awesome Free 6.5.2).
ICONS.update({"folder-tree": 0xf802, "square-check": 0xf14a, "hourglass-half": 0xf252,
              "file-circle-check": 0xe5a0, "briefcase": 0xf0b1})

STAGE = {1: BLUE, 2: TEAL, 3: GREEN, 4: GOLD, 5: CORAL, 6: PURPLE, 7: INDIGO}
STAGE_NAME = {1: "Registration", 2: "Founding Committee", 3: "Setup Wizard", 4: "Agreement",
              5: "Enrollment", 6: "Adoption", 7: "Adviser Access"}
STAGE_ICON = {1: "landmark", 2: "users", 3: "sliders", 4: "stamp", 5: "user-check", 6: "gavel", 7: "scale-balanced"}


def code(text):
    """Small monospace run for table / column names."""
    return f'<font name="Courier" size="6.6" color="#475569">{text}</font>'


class Journey(Flowable):
    """Cover graphic: headline band and the seven stages on one path, split before / after activation."""
    def __init__(self):
        Flowable.__init__(self)
        self.width, self.height = USABLE, 92 * mm

    def draw(self):
        c, w, h = self.canv, self.width, self.height
        # headline band
        bh = 22 * mm
        c.setFillColor(NAVY)
        c.roundRect(0, h - bh, w, bh, 4 * mm, fill=1, stroke=0)
        c.setFillColor(WHITE)
        c.setFont("Helvetica-Bold", 10.5)
        c.drawCentredString(w / 2, h - 9 * mm, "7 STAGES  •  ONE SEQUENTIAL PATH  •  SHA-256 SEALED")
        c.setFillColor(HexColor("#9FB6CF"))
        c.setFont("Helvetica", 7.4)
        c.drawCentredString(w / 2, h - 15.5 * mm, "You cannot start stage n+1 until stage n is complete")
        # panel
        ph = h - bh - 4 * mm
        c.setFillColor(PALE)
        c.roundRect(0, 0, w, ph, 4 * mm, fill=1, stroke=0)
        n = 7
        slot = w / n
        cy = ph - 20 * mm
        c.setStrokeColor(CARDL)
        c.setLineWidth(2.4)
        c.line(slot / 2, cy, w - slot / 2, cy)
        for i in range(1, n + 1):
            cx = slot * (i - 0.5)
            col = STAGE[i]
            c.setFillColor(WHITE)
            c.circle(cx, cy, 8.6 * mm, fill=1, stroke=0)
            draw_badge(c, cx, cy, 14 * mm, STAGE_ICON[i], col)
            c.setFillColor(col if col != GOLD else GOLD_TXT)
            c.setFont("Helvetica-Bold", 6.8)
            c.drawCentredString(cx, cy + 11.5 * mm, f"STAGE {i}")
            p = Paragraph(STAGE_NAME[i], mkst("jn%d" % i, "Helvetica-Bold", 7.4, 9, NAVY, TA_CENTER))
            _, ph2 = p.wrap(slot - 2 * mm, 100)
            p.drawOn(c, cx - (slot - 2 * mm) / 2, cy - 11 * mm - ph2)
        # bracket: before / after activation
        by = 7 * mm
        split = slot * 4
        for x0, x1, col, label in ((1.5 * mm, split - 1.5 * mm, NAVY, "BEFORE ACTIVATION"),
                                   (split + 1.5 * mm, w - 1.5 * mm, GREEN, "AFTER ACTIVATION")):
            c.setFillColor(col)
            c.roundRect(x0, by - 3.2 * mm, x1 - x0, 6.4 * mm, 3.2 * mm, fill=1, stroke=0)
            c.setFillColor(WHITE)
            c.setFont("Helvetica-Bold", 7)
            c.drawCentredString((x0 + x1) / 2, by - 0.9 * mm, label)


class CheckRow(Box):
    """One line of the summary checklist: tick box, number, text, stage chip."""
    PAD = 3 * mm
    BOX = 4.6 * mm
    CHIP = 24 * mm

    def __init__(self, n, text, stage, w=USABLE):
        Box.__init__(self, w)
        self.n, self.stage, self.text = n, stage, fx(text)

    def natural(self, w):
        self.tx = self.PAD + self.BOX + 9 * mm
        self.tp = Paragraph(self.text, ST["TB"])
        _, self.th = self.tp.wrap(w - self.tx - self.CHIP - 2 * self.PAD, 10 ** 4)
        self.rh = max(self.th + 4 * mm, 8.4 * mm)
        return self.rh + 1.6 * mm

    def draw(self):
        c, w = self.canv, self.width
        col = STAGE[self.stage]
        y0 = 1.6 * mm
        c.setFillColor(LIGHT)
        c.setStrokeColor(CARDL)
        c.setLineWidth(0.5)
        c.roundRect(0, y0, w, self.rh, 2.2 * mm, fill=1, stroke=1)
        c.setFillColor(col)
        c.rect(0, y0 + 1.6 * mm, 1.2 * mm, self.rh - 3.2 * mm, fill=1, stroke=0)
        cy = y0 + self.rh / 2
        c.setFillColor(WHITE)
        c.setStrokeColor(col)
        c.setLineWidth(1.1)
        c.roundRect(self.PAD, cy - self.BOX / 2, self.BOX, self.BOX, 1.1 * mm, fill=1, stroke=1)
        c.setFillColor(NAVY)
        c.setFont("Helvetica-Bold", 8)
        c.drawString(self.PAD + self.BOX + 2.6 * mm, cy - 2.7, f"{self.n:02d}")
        self.tp.drawOn(c, self.tx, cy - self.th / 2)
        cw = self.CHIP
        cx0 = w - cw - self.PAD
        c.setFillColor(tint(col, 0.82))
        c.roundRect(cx0, cy - 2.9 * mm, cw, 5.8 * mm, 2.9 * mm, fill=1, stroke=0)
        c.setFillColor(GOLD_TXT if col == GOLD else col)
        c.setFont("Helvetica-Bold", 6.6)
        c.drawCentredString(cx0 + cw / 2, cy - 2.2, f"STAGE {self.stage}")


def _spaced(c, x, y, text, font, size, spacing):
    """Draw letter-spaced text centred on x."""
    w = stringWidth(text, font, size) + spacing * (len(text) - 1)
    t = c.beginText(x - w / 2, y)
    t.setFont(font, size)
    t.setCharSpace(spacing)
    t.textOut(text)
    c.drawText(t)


def cover_page(c, doc):
    """Full-bleed photographic cover (page 1), identical in layout to the brochure cover."""
    from PIL import Image
    from reportlab.lib.utils import ImageReader
    c.saveState()
    if COVER_IMAGE.is_file():
        img = ImageReader(str(COVER_IMAGE))
        iw, ih = img.getSize()
        scale = max(W / iw, H / ih)                      # cover-fit: fill the page, crop the overflow
        dw, dh = iw * scale, ih * scale
        c.drawImage(img, (W - dw) / 2, 0, width=dw, height=dh, mask="auto")   # bottom-anchored
    else:
        c.setFillColor(NAVY)
        c.rect(0, 0, W, H, fill=1, stroke=0)
        print(f"WARNING: {COVER_IMAGE.name} not found; cover drawn without photo.", file=sys.stderr)
    # smooth navy gradient from the top (one alpha PNG, so no banding seams)
    gh = 600
    ov = Image.new("RGBA", (4, gh))
    for y in range(gh):
        alpha = int(255 * 0.90 * max(0.0, 1 - y / (gh - 1)) ** 1.3)
        for x in range(4):
            ov.putpixel((x, y), (15, 43, 70, alpha))
    c.drawImage(ImageReader(ov), 0, H * 0.34, width=W, height=H * 0.66, mask="auto")

    cx = W / 2
    c.setFillColor(WHITE)
    c.setFont("Helvetica-Bold", 52)
    c.drawCentredString(cx, H - 48 * mm, "Estate Hub")
    c.setFillColor(HexColor("#CFE0FF"))
    c.setFont("Helvetica", 13)
    c.drawCentredString(cx, H - 59 * mm, f"Version {VERSION}  .  {YEAR}")
    c.setStrokeColor(BLUE)
    c.setLineWidth(1.6)
    c.line(cx - 14 * mm, H - 67 * mm, cx + 14 * mm, H - 67 * mm)
    c.setFillColor(WHITE)
    c.setFont("Helvetica", 17)
    c.drawCentredString(cx, H - 79 * mm, "Society Onboarding Checklist")
    c.setFillColor(HexColor("#E4ECFA"))
    _spaced(c, cx, H - 89 * mm, "WISDOM  .  IMPLEMENTED  .  CONSISTENTLY", "Helvetica-Bold", 8.5, 2.4)
    c.restoreState()


def stage_header(n, sub):
    return sect(f"Stage {n}", STAGE_NAME[n], sub, STAGE_ICON[n], STAGE[n])


def footer(c, doc):  # noqa: F811 - replaces the brochure footer
    c.saveState()
    c.setFillColor(BLUE)
    c.rect(0, H - 2.6 * mm, W, 2.6 * mm, fill=1, stroke=0)
    c.setFillColor(MUTED)
    c.setFont("Helvetica", 6.4)
    c.drawString(16 * mm, 7.5 * mm, f"EstateHub  •  The Complete Society Management Platform  •  Society Onboarding Checklist v{VERSION}")
    c.setFillColor(NAVY)
    c.setFont("Helvetica-Bold", 6.6)
    c.drawRightString(W - 16 * mm, 7.5 * mm, str(doc.page))
    c.restoreState()


def doc_table(rows, accent, widths=(52, 58, 68)):
    """Document / purpose / storage table with a coloured header."""
    data = [[P("DOCUMENT", "TH"), P("PURPOSE", "TH"), P("WHERE IT IS STORED", "TH")]]
    for d, p_, s in rows:
        data.append([P(f"<b>{d}</b>", "TB"), P(p_, "TB"), P(s, "TB")])
    t = Table(data, colWidths=[x * mm for x in widths], style=table_style())
    t.setStyle(TableStyle([("BACKGROUND", (0, 0), (-1, 0), accent),
                           ("LINEBEFORE", (0, 1), (0, -1), 2.2, accent)]))
    return t


doc = SimpleDocTemplate(str(out), pagesize=A4, leftMargin=16 * mm, rightMargin=16 * mm,
                        topMargin=14 * mm, bottomMargin=16 * mm,
                        title=f"Estate Hub — Society Onboarding Checklist v{VERSION} ({YEAR})", author="EstateHub")
S = [Spacer(1, 1), PageBreak()]   # page 1 is drawn by cover_page()

# ============================ AT A GLANCE (page 2) ============================
S += [Spacer(1, 4 * mm),
      P("Onboarding at a Glance", "CoverT"),
      P("Every document you need to bring a new society onto EstateHub", "CoverSub"),
      Spacer(1, 1 * mm),
      Journey(),
      Spacer(1, 5 * mm)]
S += grid([("7", "Onboarding stages", BLUE, "layer-group"),
           ("20", "Checklist items", GREEN, "list-check"),
           ("A – H", "Sealed annexes", GOLD, "stamp"),
           ("4", "Agreement signatures", CORAL, "file-signature")], 4, cls=Tile, gap=4 * mm, row_gap=3 * mm)
S += [P("How to use this checklist", "H2x"),
      StepFlow([("folder-tree", "GATHER", "Collect the documents for stages 1 and 2", None),
                ("sliders", "DECLARE", "Seat the committee and fill the Setup Wizard", None),
                ("stamp", "SEAL", "Seal the annexes and collect four signatures", None),
                ("rocket", "GO LIVE", "Enrol residents and staff, adopt bye-laws, appoint advisers", None)],
               BLUE, per_row=4),
      Spacer(1, 6 * mm),
      quote("“Seven stages. One sequential path. Nothing is posted until the Agreement is sealed.”"),
      Spacer(1, 8 * mm),
      Table([[[P("<b>Society:</b> ______________________________   <b>State:</b> ______________", "TB"),
               Spacer(1, 4 * mm),
               P("Administrator: ____________________   Date started: ______________", "S"),
               Spacer(1, 2 * mm),
               P("Platform contact: ____________________   Target go-live: ______________", "S")]]],
            colWidths=[USABLE], style=[("LEFTPADDING", (0, 0), (-1, -1), 0)]),
      PageBreak()]

# ============================ STAGE 1 ============================
S += stage_header(1, "Prove the society exists and name the legal entities.")
S += [doc_table([
    ("Society Registration Certificate", "Legal proof of society existence",
     code("societies.registration_certificate_file") + "<br/>+ SHA-256 in " + code("registration_certificate_hash")),
    ("PAN Card", "Tax identification", code("societies.PAN_number")),
    ("TAN Number <i>(if applicable)</i>", "TDS deduction authority", code("societies.TAN_number")),
    ("GSTIN <i>(if applicable)</i>", "GST registration", code("societies.gstin")),
    ("Operator Confirmation", "Legal entity named in the Agreement",
     code("operator_name") + ", " + code("operator_address") + ", " + code("operator_confirmed_at")),
], BLUE), Spacer(1, 8 * mm)]

# ============================ STAGE 2 ============================
S += stage_header(2, "President, Secretary and Treasurer — three different people, each from a different flat.")
S += [P("<b>Each office-bearer provides five things.</b>", "B"), Spacer(1, 1 * mm)]
S += grid([
    ("Election Minutes (signed)", "Proof of election.<br/>Evidence file; hash in " + code("committee_offices.evidence_hash"), TEAL, "file-signature"),
    ("Resolution Reference", "Election resolution number.<br/>" + code("committee_offices.resolution_ref"), BLUE, "gavel"),
    ("Signature Image", "Used for Agreement signing. Compressed WebP.<br/>" + code("committee_offices.signature_image"), GOLD, "fingerprint"),
    ("Flat / Unit Details", "Links the office to an apartment.<br/>" + code("apartments.flat_number, owner_name, apartment_size"), GREEN, "house"),
    ("Contact Info", "Login and communication.<br/>" + code("users.email, password_hash, phone"), CORAL, "envelope"),
    ("Grievance Officer", "DPDP compliance: name, email, phone. Stored on the " + code("societies") + " table.", PURPLE, "user-shield"),
], 3)
S += [Spacer(1, 3 * mm),
      Banner("Seat all three in one action",
             "Upload the filled Election Results.xlsx, one signed-minutes file and three signature images, and set a "
             "temporary password for each new login. Offices already seated are skipped.", TEAL, "users"),
      PageBreak()]

# ============================ STAGE 3 ============================
S += stage_header(3, "Draft declarations — not yet posted. Everything is captured in " + "onboarding_declarations.declaration_json.")
S += grid([
    ("Society Details", "Address, email, phone, <b>state</b> and <b>constitution</b> (AOA / REG_SOCIETY / COOP / GENERIC).", GREEN, "building"),
    ("Legal Regime", "State-specific rules resolved automatically from the choices above.", BLUE, "scale-balanced"),
    ("Fund Structure", "Sinking, repair and corpus fund rates.", TEAL, "coins"),
    ("TDS Configuration", "TAN and section-wise rates. <i>If applicable.</i>", GOLD, "file-invoice"),
    ("GST Configuration", "GSTIN and CGST / SGST rates. <i>If applicable.</i>", CORAL, "receipt"),
    ("Apartment Charges", "Billing basis, rate, due day and interest.", PURPLE, "indian-rupee-sign"),
    ("Vendor Payment Terms", "1-day, 7-day and 1-month terms.", INDIGO, "handshake"),
    ("Accounts &amp; Opening Balances", "Chart of accounts and brought-forward balances.", GREEN, "book"),
    ("Accounting Start Date", "The date the books begin " + code("calc_start_date") + ".", BLUE, "calendar-check"),
], 3)
S += [Spacer(1, 2 * mm), quote("Editable until the annexes are sealed — then the Setup Wizard is locked.", accent=GREEN),
      Spacer(1, 7 * mm)]

# ============================ STAGE 4 ============================
S += stage_header(4, "The Agreement PDF embeds five sealed annexes, each with its own SHA-256.")
annex = [
    ("Annex A · Regime", "Legal regime, fund rules, TDS / GST applicability, cash limits.", BLUE, "scale-balanced"),
    ("Annex B · Review", "CA review letter, audited statements, cash-count certificate, CA rates letter.", TEAL, "clipboard-check"),
    ("Annex C · Opening Position", "All Setup Wizard declarations: rates, charges, accounts, brought-forward.", GREEN, "wallet"),
    ("Annex D · Data Protection", "Privacy notices, grievance officer, DPDP compliance.", CORAL, "lock"),
    ("Annex E · Source-Documents Index", "Hash-index of every uploaded evidence file: minutes, signatures, certificates.", PURPLE, "list-check"),
]
S += grid(annex, 3)
S += [Spacer(1, 1 * mm),
      Banner("Four signatures required", "Default policy — customisable per society via signer_policy.", GOLD, "file-signature"),
      Spacer(1, 3 * mm),
      StepFlow([("user-tie", "1  ·  PRESIDENT", "Signs the Agreement", None),
                ("user-tie", "2  ·  SECRETARY", "Signs the Agreement", None),
                ("user-tie", "3  ·  TREASURER", "Signs the Agreement", None),
                ("crown", "4  ·  PLATFORM", "Master admin counter-signs", None)], GOLD, per_row=4),
      Spacer(1, 3 * mm),
      P("Each signature records the office, timestamp, item SHA-256 and method: <b>password</b>, "
        "<b>Aadhaar eSign</b>, <b>DSC</b> or <b>paper</b>.", "B"),
      PageBreak()]

# ============================ STAGES 5-7 ============================
S += stage_header(5, "After activation — every person and vendor the society works with.")
S += grid([
    ("Owner Enrollment", "Each flat: privacy-notice acceptance, KYC (ID proof, photo), mobile, alternate contact.", CORAL, "house"),
    ("Vendor Enrollment", "PAN, GSTIN, MSME / Udyam, RCM category, service type, payment terms.", GOLD, "briefcase"),
    ("Security Staff", "ID proof, photo, joining date, shift, salary.", TEAL, "shield-halved"),
    ("Employees (EPF / ESIC)", "PAN, UAN, ESIC, designation, department, basic salary.", BLUE, "id-card"),
], 2)
S += [quote("Every enrolment creates a login with “must change password” switched on.", accent=CORAL), Spacer(1, 7 * mm)]

S += stage_header(6, "Formal adoption and the society's governance record. Annexes F, G and H are sealed after activation.")
S += grid([
    ("Bye-Laws Adoption", "Formal adoption recorded (Annex G).", PURPLE, "book"),
    ("Historical Resolutions", "Pre-onboarding resolutions captured.", BLUE, "gavel"),
    ("General Body Meetings", "Minutes, resolutions and voting tallies.", TEAL, "users"),
    ("Polls", "Titles, choices, quorum / majority rules, declared results.", GREEN, "check-to-slot"),
], 2)
S += [Spacer(1, 3 * mm)]

S += stage_header(7, "Read-only access for the society's professional advisers.")
S += grid([
    ("Auditor Appointment", "Name, firm, membership number, scope, term, authorising resolution.", INDIGO, "magnifying-glass"),
    ("CA Appointment", "Same structure as the auditor appointment.", BLUE, "calculator"),
    ("Advocate Appointment", "Same structure as the auditor appointment.", PURPLE, "scale-balanced"),
], 3)
S += [quote("Appointments create read-only adviser logins (Annex H).", accent=INDIGO), PageBreak()]

# ============================ AFTER ONBOARDING ============================
S += sect("Live", "Ongoing Operational Documents", "What the society keeps producing once it is live.", "folder-tree", TEAL)
S += grid([
    ("Financial", "Receipts, expenses, fund withdrawals, journal entries, FY close.", BLUE, "wallet"),
    ("Compliance", "TDS challans, GST returns (GSTR-1 / 3B), MSME 45-day tracking.", GREEN, "clipboard-check"),
    ("Governance", "Meeting minutes, resolutions, polls, AGM / EGM records.", PURPLE, "gavel"),
    ("NOCs", "No Objection Certificates for flats: resale, mortgage, renovation.", GOLD, "file-signature"),
    ("Agreements", "Vendor contracts, AMC and service agreements.", CORAL, "handshake"),
], 3)

S += [Spacer(1, 3 * mm), P("Where each record lives", "H2x")]
tbl = [("societies", "Core registration, PAN / TAN / GSTIN, onboarding state, operator details"),
       ("onboarding_declarations", "Stage 3 draft (editable until sealing)"),
       ("onboarding_annexes", "Stage 4 sealed annexes A–E (immutable once sealed)"),
       ("onboarding_supplementary_annexes", "Stages 5–7 annexes F–H (chained to the Agreement hash)"),
       ("committee_offices", "Office-bearers, evidence hashes, signatures"),
       ("issued_documents", "Archive of every issued PDF (Agreements, NOCs) with SHA-256 verification"),
       ("signed_records", "Cryptographic seal of every signed record: NOC, Agreement, resolutions"),
       ("signer_policy", "Per-society customisation of who must sign what")]
data = [[P("TABLE", "TH"), P("PURPOSE", "TH")]] + [[P(code(a), "TB"), P(b, "TB")] for a, b in tbl]
S += [Table(data, colWidths=[62 * mm, 116 * mm], style=table_style()), Spacer(1, 5 * mm),
      P("File storage", "H2x")]
nb = "&nbsp;"
tree = ("app/assets/<br/>"
        f"{nb * 2}`-- &lt;society_id&gt;/<br/>"
        f"{nb * 7}|-- <b>evidence/</b>{nb * 4}election minutes, certificates (SHA-256 named)<br/>"
        f"{nb * 7}|-- <b>signatures/</b>{nb * 2}office-bearer signatures (WebP, under 50 KB)<br/>"
        f"{nb * 7}|-- <b>agreements/</b>{nb}Agreement PDFs (agreement_no_hash.pdf)<br/>"
        f"{nb * 7}`-- <b>NOCs/</b>{nb * 8}NOC PDFs (certificate_no_hash.pdf)")
S += [Table([[Paragraph(tree, mkst("tree", "Courier", 7.4, 11, NAVY))]], colWidths=[USABLE],
            style=[("BACKGROUND", (0, 0), (-1, -1), LIGHT), ("BOX", (0, 0), (-1, -1), 0.5, CARDL),
                   ("LEFTPADDING", (0, 0), (-1, -1), 10), ("TOPPADDING", (0, 0), (-1, -1), 8),
                   ("BOTTOMPADDING", (0, 0), (-1, -1), 8)]),
      Spacer(1, 4 * mm),
      Banner("Verified on write  •  Verified on read",
             "Temp file → rename → re-hash on write; re-hash before serving on read. A mismatch is marked "
             "“missing” or “altered” and is never served.", GREEN, "shield-halved"),
      PageBreak()]

# ============================ SUMMARY CHECKLIST ============================
S += sect("Final", "Summary Checklist for a New Society", "Tick each item as the document is in hand. The coloured chip shows the stage it belongs to.",
          "square-check", GREEN)
items = [
    (1, "Registration certificate (PDF) + PAN / TAN / GSTIN"),
    (1, "Operator legal entity confirmed by the admin"),
    (2, "Election minutes (PDF / PNG / JPG) for President, Secretary and Treasurer"),
    (2, "Resolution references for each election"),
    (2, "Signature images (PNG / JPG / WebP) for each office-bearer"),
    (2, "Flat numbers, owner names and areas for each office-bearer"),
    (2, "Email + temporary password for each office-bearer login"),
    (2, "Grievance officer details (name, email, phone)"),
    (3, "Society address, state and constitution (AOA / REG_SOCIETY / COOP / GENERIC)"),
    (3, "Fund rates (sinking, repair, corpus)"),
    (3, "TDS config (TAN, section rates) — if applicable"),
    (3, "GST config (GSTIN, CGST / SGST) — if applicable"),
    (3, "Apartment charge rules (basis, rate, due day, interest)"),
    (3, "Vendor payment terms"),
    (3, "Chart of accounts + opening balances (brought-forward)"),
    (4, "CA review letter, audited statements, cash-count, CA rates letter (Annex B)"),
    (4, "Four signatures on the Agreement (President, Secretary, Treasurer, Platform)"),
    (5, "Post-activation: enrol all owners, vendors, guards and staff with privacy notices"),
    (6, "Adopt bye-laws and record historical resolutions (Annex G)"),
    (7, "Appoint auditor, CA and advocate (Annex H)"),
]
S += [CheckRow(i, t, st) for i, (st, t) in enumerate(items, start=1)]
S += [Spacer(1, 5 * mm),
      quote("The system enforces sequential gating: you cannot proceed to stage n+1 until stage n is complete.", accent=GOLD)]

doc.build(S, onFirstPage=cover_page, onLaterPages=footer)
print(f"Icons: {'Font Awesome ' + FA_VERSION if HAVE_FA else 'OFF (font not available)'}")
print(f"Created: {out}")
print(f"File size: {out.stat().st_size/1024:.1f} KB")
