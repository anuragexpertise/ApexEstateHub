# app/dash_apps/callbacks/bulk_enroll_callbacks.py
"""
Bulk Enroll — Excel Upload for Apartments / Vendors / Security / Users / Assets
==============================================================
Adds a "Bulk Enroll" button next to "New" on the Admin/Enroll list
cards (list_apartments, list_vendors, list_security, etc.).

WHY APARTMENTS NEED email + password
--------------------------------------
The gate-pass / QR system identifies every entity through its domain-table id:
  • generate_static_qr_code() encodes apartments.id / vendors.id / security_staff.id
  • validate_qr_code() looks up users.linked_id to find the owner login row
  • The apartment owner portal login also uses the users row.

Without a users row there is:
  - No QR / gate pass (validate_qr_code returns "User not found")
  - No owner-portal login
  - No push notifications / receivables link to the owner

So all three are enrolled in the same order: domain row first (apartments
/ vendors / security_staff), then users row with linked_id set inline.
Domain-row-first means a failed users insert (duplicate email, etc.) rolls
back the domain row too, rather than leaving an orphan with no login.
`id` returned by fn_apartments_list / fn_vendors_list / fn_security_list
is always the domain table's own id — never users.id (see
estatehub.sql for the vendor/security part of this).

Upload column contract (header row required, case-insensitive, extra columns ignored):

  apartments : flat_number*, email*, password*, owner_name, mobile, apartment_size
  vendors    : email*, password*, name*, business_name, service_type, mobile
  security   : email*, password*, name*, mobile, shift, salary_per_shift
  (* = required)

Each row is auto-committed independently. A bad row (missing required
field, duplicate email/flat, DB constraint violation) is skipped and
reported without rolling back rows already committed earlier in the file.
"""
from __future__ import annotations

import base64
import io
import re
import zipfile

import dash_bootstrap_components as dbc
import pandas as pd
from dash import ALL, Input, Output, State, ctx, dcc, html, no_update
from dash.exceptions import PreventUpdate
from werkzeug.security import generate_password_hash

from app.security.audit_context import (
    get_current_society_id,
    get_current_user_id,
    get_current_user_role,
)
from app.security.guards import require_session
from app.security.password_policy import validate_password
from app.services import onboarding_service as ob
from app.utils.ux_toasts import error_toast
from database.db_manager import db
from database.money import (  # noqa: F401  (Plan v4 C.9: rupee amounts are Decimal)
    D,
    money,
    rupee,
)

# Defense-in-depth cap: a huge Excel file (accidental or malicious) would otherwise
# trigger unbounded serial INSERTs with no upper bound.
MAX_BULK_ROWS = 500
# The row cap above only helps if the file is also bounded BEFORE it is parsed: an .xlsx is a zip, so a small upload can
# expand to something huge in memory. Dash's payload limit (16 MB) bounds the upload; these bound what it expands to.
MAX_UPLOAD_BYTES = 5 * 1024 * 1024
MAX_UNZIPPED_BYTES = 40 * 1024 * 1024

_EMAIL_RE = re.compile(r"[^@\s]+@[^@\s]+\.[^@\s]{2,}")
_PAN_RE = re.compile(r"[A-Z]{5}[0-9]{4}[A-Z]")
_GSTIN_RE = re.compile(r"[A-Z0-9]{15}")
_MOBILE_RE = re.compile(r"\+?\d{10,14}")


def _valid_email(v) -> str | None:
    """Normalised email, or None when it is not plausible (same rule as committee_service.clean_email)."""
    v = (v or "").strip().lower()
    return v if _EMAIL_RE.fullmatch(v) and len(v) <= 100 else None


def _clean_mobile(v) -> str | None:
    """Mobile with spaces, hyphens and brackets removed; None when blank. Raises ValueError for anything that is not
    10 to 14 digits (optionally led by +), so a mistyped number is reported instead of stored."""
    v = re.sub(r"[\s\-()]", "", (v or "").strip())
    if not v:
        return None
    if not _MOBILE_RE.fullmatch(v):
        raise ValueError("The mobile number is not valid (10 to 14 digits, optionally starting with +)")
    return v


def _clean_pan(v) -> str | None:
    v = (v or "").strip().upper()
    if v and not _PAN_RE.fullmatch(v):
        raise ValueError("Invalid PAN format (expected: ABCDE1234F)")
    return v or None


def _clean_gstin(v) -> str | None:
    v = (v or "").strip().upper()
    if v and not _GSTIN_RE.fullmatch(v):
        raise ValueError("Invalid GSTIN format (expected: 15 alphanumeric characters)")
    return v or None

# ══════════════════════════════════════════════════════════════════════════════
# EXCEL CONTRACT PER ENTITY
# ══════════════════════════════════════════════════════════════════════════════
_BULK_TEMPLATES: dict[str, dict] = {
    "apartments": {
        "label": "Apartments (Owners)",
        # email + password are required so a users row can be created for
        # the owner — enabling QR gate pass, portal login and notifications.
        "columns": [
            "flat_number", "email", "password",
            "owner_name", "mobile", "apartment_size",
        ],
        "required": ["flat_number", "email", "password"],
        "notes": (
            "email and password are required to create the owner's login "
            "account, which is needed for the gate-pass QR code and the "
            "owner portal. Owners are enrolled only into flats the builder's "
            "Declaration (Stage 5) created, so flat_number must match one of them: "
            "the template comes pre-filled with the flats that still have no owner, "
            "and the Declaration's area and share are kept. A flat that is not in "
            "the Declaration is refused; correct the Declaration first."
        ),
    },
    "vendors": {
        "label": "Vendors",
        "columns": [
            "email", "password", "name", "business_name",
            "service_type", "mobile",
        ],
        "required": ["email", "password", "name"],
        "notes": (
            "business_name defaults to name when omitted. "
            "email and password create the vendor login account."
        ),
    },
    "security": {
        "label": "Security Staff",
        "columns": [
            "email", "password", "name",
            "mobile", "shift", "salary_per_shift",
        ],
        "required": ["email", "password", "name"],
        "notes": (
            "email and password create the guard's login account, "
            "which is required for the on-duty toggle and gate QR."
        ),
    },
    "apartment_users": {
        "label": "Apartment Users",
        "columns": [
            "flat_number", "email", "password",
            "name", "user_type", "adult_confirmed",
        ],
        "required": ["flat_number", "email", "password", "name"],
        "notes": (
            "user_type can be owner, family, tenant, or visitor. "
            "This creates additional logins tied to an existing apartment. "
            "Logins are for adults only: for family, tenant or visitor write adult_confirmed = yes to confirm the person is 18 or over. "
            "No date of birth, ID proof or photo is asked for here (DPDP: collect only what the purpose needs)."
        ),
    },
    "assets": {
        "label": "Assets",
        "columns": [
            "asset_name", "company_name", "asset_sno",
            "purchase_date", "purchase_value",
        ],
        "required": ["asset_name", "purchase_date", "purchase_value"],
        "notes": (
            "Depreciation rate defaults to 100%. "
            "purchase_date must be in YYYY-MM-DD format."
        ),
    },
    "supervisor": {
        "label": "Supervisor",
        "columns": ["email", "password", "name", "mobile"],
        "required": ["email", "password", "name"],
        "notes": "Creates a Supervisor team login (role supervisor). No date of birth/ID proof/photo collected here.",
    },
    "staff": {
        "label": "Staff",
        "columns": ["email", "password", "name", "mobile"],
        "required": ["email", "password", "name"],
        "notes": "Creates a Staff team login (role staff). No date of birth/ID proof/photo collected here.",
    },
}


# ══════════════════════════════════════════════════════════════════════════════
# UI HELPERS
# ══════════════════════════════════════════════════════════════════════════════

def _instructions_for(entity: str) -> html.Div:
    meta = _BULK_TEMPLATES[entity]
    req  = ", ".join(meta["required"])
    return html.Div([
        html.P(
            f"Upload an Excel (.xlsx) file to enroll multiple {meta['label'].lower()} at once.",
            className="mb-1",
            style={"fontWeight": "600", "fontSize": "13px"},
        ),
        html.P(
            f"Required columns: {req}.",
            className="mb-1",
            style={"fontSize": "12px", "color": "#de5c52"},
        ),
        html.P(
            meta["notes"],
            className="mb-2",
            style={"fontSize": "12px", "color": "#7d8ea3"},
        ),
        html.P(
            "Download the template below to see all supported columns. "
            "Extra columns in your file are silently ignored.",
            style={"fontSize": "11px", "color": "#aaa"},
        ),
    ])


def _friendly_error(e: Exception) -> str:
    """Readable reason for a failed row; never leaks SQL/driver text (which can quote the cell's own value) to the screen."""
    import logging
    logging.getLogger(__name__).warning("bulk enroll row failed: %s", e)
    if isinstance(e, ValueError):            # our own validation messages (written for the admin)
        return str(e).strip() or "This row could not be saved."
    code = getattr(e, "pgcode", None) or ""
    msg = str(e)
    for marker in ("\nCONTEXT:", "\nDETAIL:", "\nHINT:", "\nLINE "):
        msg = msg.split(marker)[0]
    msg = msg.strip()
    if code == "P0001":                      # RAISE EXCEPTION in a trigger/function: written to be shown
        return msg or "This row could not be saved."
    if code == "23505":
        return "A record with the same unique value (email or flat number) already exists."
    if code == "22001":
        return "A value is too long for its field - please shorten it."
    if code in ("22007", "22008"):
        return "A date is not valid - write dates as YYYY-MM-DD."
    if code in ("22P02", "22003", "22023"):
        return "A value is not in the expected format (a number or a date was expected)."
    return "This row could not be saved - please check its values."


def _existing_email_status(email: str, sid: int, role: str) -> str | None:
    """'same' = already enrolled in this society with this role (leave untouched);
    'other' = email belongs to a different society/role; None = free."""
    row = db._execute(
        "SELECT society_id, role FROM users WHERE lower(email) = %s", (email,), fetch_one=True)
    if not row:
        return None
    return "same" if (row.get("society_id") == sid and row.get("role") == role) else "other"


def _render_results(results: dict, filename: str) -> html.Div:
    success = results["success"]
    failed  = results["failed"]
    skipped = results.get("skipped", [])
    children = []
    if success:
        children.append(html.Div([
            html.I(className="fas fa-check-circle me-2",
                   style={"color": "#17976e"}),
            f"{success} row(s) enrolled successfully from \u00ab{filename}\u00bb.",
        ], style={"color": "#17976e", "fontWeight": "600",
                  "marginBottom": "6px"}))
    if skipped:
        children.append(html.Div(
            f"{len(skipped)} row(s) already enrolled - left unchanged "
            "(nothing was overwritten).",
            style={"color": "#7d8ea3", "fontWeight": "600", "marginTop": "6px"},
        ))
    if failed:
        children.append(html.Div(
            f"{len(failed)} row(s) need correction. Fix them in your file and upload it again; "
            "rows that were already enrolled will not be changed.",
            style={"color": "#de5c52", "fontWeight": "600", "marginTop": "8px"},
        ))
        body = []
        for item in failed:
            row_i, reason = item[0], item[1]
            label = item[2] if len(item) > 2 else ""
            body.append(html.Tr([html.Td(str(row_i)), html.Td(label), html.Td(reason)]))
        children.append(html.Div(
            dbc.Table(
                [html.Thead(html.Tr([html.Th("Row"), html.Th("Flat / Email"), html.Th("What to fix")])),
                 html.Tbody(body)],
                bordered=True, size="sm", striped=True,
                style={"fontSize": "12px"},
            ),
            style={"maxHeight": "320px", "overflowY": "auto"},
        ))
    for w in results.get("warnings", [])[:20]:
        children.append(html.Div(w, style={"color": "#a66b00", "fontSize": "12px", "marginTop": "4px"}))
    if not children:
        children.append(html.Div("No rows processed.",
                                  style={"color": "#7d8ea3"}))
    return html.Div(children)


# ══════════════════════════════════════════════════════════════════════════════
# EXCEL PARSER
# ══════════════════════════════════════════════════════════════════════════════

def _parse_upload(contents: str, filename: str) -> list[dict]:
    """
    Decode a dcc.Upload `contents` string (data URI) into a list of lowercase-keyed row dicts.

    Every cell is read AS TEXT. Letting pandas guess types turned a flat number 101, a mobile 9876543210 or an
    all-digit password into the float 101.0 / 9876543210.0 whenever the column had a blank cell, so the flat was not
    found, the mobile stored with ".0" and the password changed. Reads at most MAX_BULK_ROWS + 1 data rows, so the
    caller's "too many rows" check still fires without the whole sheet being loaded.
    """
    name = (filename or "").lower()
    if not name.endswith(".xlsx"):
        # .xls needs the xlrd reader, which this app does not ship; Excel can re-save an .xls as .xlsx in one click.
        raise ValueError("Only Excel .xlsx files are supported. Open an .xls file in Excel and save it as .xlsx.")
    _content_type, content_string = contents.split(",", 1)
    decoded = base64.b64decode(content_string)
    if len(decoded) > MAX_UPLOAD_BYTES:
        raise ValueError(f"The file is too large (limit {MAX_UPLOAD_BYTES // (1024 * 1024)} MB).")
    if name.endswith(".xlsx"):
        try:
            with zipfile.ZipFile(io.BytesIO(decoded)) as z:
                if sum(i.file_size for i in z.infolist()) > MAX_UNZIPPED_BYTES:
                    raise ValueError("The file expands to more data than a roster needs. Re-save it as a plain .xlsx.")
        except zipfile.BadZipFile:
            raise ValueError("This is not a valid .xlsx file.") from None

    df = pd.read_excel(io.BytesIO(decoded), dtype=str, keep_default_na=False, nrows=MAX_BULK_ROWS + 1)
    df.columns = [(str(c) or "").strip().lower() for c in df.columns]

    rows = []
    for idx, (_, row) in enumerate(df.iterrows()):
        clean = {k: str(v).strip() for k, v in row.items()}
        if any(clean.values()):          # skip completely empty rows
            clean["_row"] = str(idx + 2)  # the row number the admin sees in Excel (row 1 is the header)
            rows.append(clean)
    return rows


def _numbered(rows):
    """(excel_row_number, row) pairs, so every entity reports the row the admin sees in Excel even when blank rows were skipped."""
    for pos, row in enumerate(rows, start=2):
        try:
            n = int(row.get("_row") or pos)
        except (TypeError, ValueError):
            n = pos
        yield n, row


# ══════════════════════════════════════════════════════════════════════════════
# TYPE COERCIONS
# ══════════════════════════════════════════════════════════════════════════════

def _safe_int(v, default: int = 0) -> int:
    try:
        return int(float(v)) if v not in (None, "") else default
    except (TypeError, ValueError):
        return default


def _safe_float(v):
    """A rupee amount from a spreadsheet cell, as a Decimal (the name is kept for its callers); None when blank or not a number."""
    try:
        return money(v) if v not in (None, "") else None
    except ValueError:
        return None


# ══════════════════════════════════════════════════════════════════════════════
# PER-ENTITY BULK INSERT
# ══════════════════════════════════════════════════════════════════════════════

def _check_required(row: dict, required_cols: list[str]) -> str | None:
    """Return an error string if any required column is blank, else None."""
    missing = [c for c in required_cols if not (row.get(c) or "").strip()]
    return f"Missing required column(s): {', '.join(missing)}" if missing else None


def _find_flat(sid: int, flat: str) -> dict | None:
    """The society's flat matching this number (ignoring case, spaces and hyphens), with whether it already has an
    owner login. Flats created from the builder's Declaration exist without a login until this upload fills them."""
    import re
    key = re.sub(r"[\s\-]", "", (flat or "").strip().lower())
    return db._execute(
        "SELECT a.id, a.flat_number, a.apartment_size, "
        "       EXISTS (SELECT 1 FROM users u WHERE u.society_id=a.society_id AND u.role='apartment' AND u.linked_id=a.id) AS has_login "
        "  FROM apartments a WHERE a.society_id=%s AND a.active "
        "   AND lower(regexp_replace(a.flat_number, '[[:space:]-]', '', 'g')) = %s",
        (sid, key), fetch_one=True)


def _bulk_insert_apartments(rows: list[dict], sid: int, user_id: int | None = None) -> dict:
    """
    Enroll owners INTO flats that already exist. For each Excel row:
      1. Find the flat the builder's Declaration created (apartments.id); a flat that is not there is refused.
      2. Fill in the owner's details on that flat.
      3. Insert into users (role='apartment') with linked_id = apartments.id

    This never creates an apartment: the Declaration workbook (Stage 5) is the only thing that does, so every flat
    has its area and undivided-interest share before anyone is enrolled into it, and the plan's apartment cap is
    checked once, there.

    The owner gets, through that linkage:
      • A gate-pass QR (encoded as apartments.id → fn_evaluate_gate_pass uses
        apartments.id directly)
      • An owner-portal login
      • Push-notification / receivables linkage

    Steps 2 and 3 run in one transaction, so a failed login leaves the flat as it was.
    """
    required = _BULK_TEMPLATES["apartments"]["required"]
    success  = 0
    failed: list[tuple] = []
    skipped: list[tuple] = []
    warnings: list[str] = []

    # The Declaration's area is authoritative once it has set the shares: a file's different figure never replaces it.
    _soc = db._execute("SELECT undivided_interest_basis AS basis FROM societies WHERE id=%s",
                       (sid,), fetch_one=True) or {}
    _from_declaration = _soc.get("basis") == "declaration"

    for i, row in _numbered(rows):   # row 1 = header
        err = _check_required(row, required)
        if err:
            failed.append((i, err, str(row.get("email") or "")))
            continue

        _em = _valid_email(row.get("email"))
        if not _em:
            failed.append((i, "The email address is not valid", str(row.get("email") or "")))
            continue
        try:
            _mobile = _clean_mobile(row.get("mobile"))
            _alt_mobile = _clean_mobile(row.get("alt_mobile"))
        except ValueError as ve:
            failed.append((i, str(ve), _em))
            continue
        _st = _existing_email_status(_em, sid, "apartment")
        if _st == "same":
            # Same login already here: fine if it belongs to THIS flat, otherwise the admin has put one email on two flats
            # (an email can only ever sign in to one account), so say so instead of calling it "already enrolled".
            _f0 = _find_flat(sid, row.get("flat_number") or "")
            _u0 = db._execute("SELECT linked_id FROM users WHERE lower(email) = %s", (_em,), fetch_one=True) or {}
            if _f0 and _u0.get("linked_id") not in (None, _f0["id"]):
                failed.append((i, "This email is already enrolled for a different flat. Each flat needs its own email", _em))
                continue
            skipped.append((i, "Already enrolled - left unchanged", _em))
            continue
        if _st == "other":
            failed.append((i, "This email is already used by another account", _em))
            continue

        flat     = row["flat_number"].strip()
        email    = _em
        password = row["password"].strip()

        _have = _find_flat(sid, flat)
        if _have and _have["has_login"]:
            failed.append((i, f"Flat {_have['flat_number']} is already enrolled with a different login", _em))
            continue
        if not _have:
            failed.append((i, (f"Flat {flat} is not in the builder's Declaration. Owners are enrolled only into flats "
                              "the Declaration created. Upload a corrected Declaration (Stage 5) first"), _em))
            continue

        _pw_err = validate_password(password)
        if _pw_err:
            failed.append((i, _pw_err, _em))
            continue

        try:
            with db._conn() as conn:
                cur = conn.cursor()
                # Fill in the owner's details on the Declaration's flat and give it a login. The Declaration's area
                # and share are authoritative; this file never overwrites them.
                _file_area = _safe_int(row.get("apartment_size"))
                if _from_declaration and _file_area and _have["apartment_size"] and _file_area != _have["apartment_size"]:
                    warnings.append(f"Flat {_have['flat_number']}: file says {_file_area} sq ft, the Declaration says "
                                    f"{_have['apartment_size']}; the Declaration was kept.")
                cur.execute(
                    "UPDATE apartments SET owner_name = COALESCE(%s, owner_name), mobile = COALESCE(%s, mobile), "
                    "alt_mobile = COALESCE(%s, alt_mobile), alt_address = COALESCE(%s, alt_address), "
                    "apartment_size = CASE WHEN %s AND apartment_size > 0 THEN apartment_size "
                    "                      WHEN %s > 0 THEN %s ELSE apartment_size END, "
                    "updated_at = NOW() WHERE id=%s AND society_id=%s",
                    # owner_photo / id_proof are NOT read from the file: they are filenames the Members screen creates after
                    # compressing an upload, and get_image_url() would render an http(s)/data: value from a spreadsheet as
                    # an <img src> (every viewer's browser would fetch it). DPDP: no ID proof is collected here either.
                    (row.get("owner_name") or None, _mobile, _alt_mobile,
                     row.get("alt_address") or None,
                     _from_declaration, _file_area, _file_area, _have["id"], sid))
                apt_id = _have["id"]
                cur.execute(
                    "INSERT INTO users"
                    "(society_id, email, password_hash, role, login_method, linked_id, created_by) "
                    "VALUES (%s,%s,%s,'apartment','password',%s,%s) RETURNING id",
                    (sid, email, generate_password_hash(password), apt_id, user_id),
                )
        except Exception as e:  # noqa: BLE001
            failed.append((i, _friendly_error(e), _em))
            continue

        success += 1
        # Item 10: link any pending opening receivable for this flat (idempotent).
        try:
            ob.link_opening_receivable(sid, apt_id, flat)
        except Exception:
            import logging
            logging.getLogger(__name__).exception("could not link opening receivable for flat %s in society %s", flat, sid)

    if success:
        try:   # Plan v3 2.8: keep flats' undivided-interest shares summing to 100% (unless typed from the Declaration)
            from app.services.up_aoa_actions import fill_after_enrolment
            fill_after_enrolment(sid)
        except Exception as exc:  # noqa: BLE001
            print(f"undivided-interest fill after enrolment skipped: {exc}")
    return {"success": success, "failed": failed, "skipped": skipped, "warnings": warnings}


def _bulk_insert_vendors(rows: list[dict], sid: int, user_id: int | None = None) -> dict:
    """
    For each Excel row:
      1. Insert into vendors
      2. Insert into users (role='vendor', linked_id=vendors.id set inline)
      If step 2 fails, roll back the vendors row so the row can be retried
      cleanly rather than leaving an orphan with no login — same reasoning
      as apartments above, and matches fn_vendors_list.id = vendors.id
      (vendors.id / security_staff.id) rather than users.id.
    """
    required = _BULK_TEMPLATES["vendors"]["required"]
    success  = 0
    failed: list[tuple] = []
    skipped: list[tuple] = []

    for i, row in _numbered(rows):
        err = _check_required(row, required)
        if err:
            failed.append((i, err, str(row.get("email") or "")))
            continue

        _em = _valid_email(row.get("email"))
        if not _em:
            failed.append((i, "The email address is not valid", str(row.get("email") or "")))
            continue
        try:
            _mobile = _clean_mobile(row.get("mobile"))
            _pan = _clean_pan(row.get("pan_number"))     # same checks as the single-add form: the PAN decides the TDS rate
            _gstin = _clean_gstin(row.get("gstin"))
        except ValueError as ve:
            failed.append((i, str(ve), _em))
            continue
        _st = _existing_email_status(_em, sid, "vendor")
        if _st == "same":
            skipped.append((i, "Already enrolled - left unchanged", _em))
            continue
        if _st == "other":
            failed.append((i, "This email is already used by another account", _em))
            continue

        email    = _em
        password = row["password"].strip()
        name     = row["name"].strip()
        biz_name = (row.get("business_name") or name or email).strip()

        _pw_err = validate_password(password)
        if _pw_err:
            failed.append((i, _pw_err, _em))
            continue

        try:
            with db._conn() as conn:
                cur = conn.cursor()
                cur.execute(
                    "INSERT INTO vendors"
                    "(society_id, business_name, name, service_type, mobile, service_description, "
                    "photo, logo, license, active, pan_number, gstin) "
                    "VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,TRUE,%s,%s) RETURNING id",
                    (
                        sid,
                        biz_name,
                        name,
                        row.get("service_type") or None,
                        _mobile,
                        row.get("service_description") or None,
                        None, None, None,          # photo / logo / license: never taken from a spreadsheet (see apartments)
                        _pan,
                        _gstin,
                    ),
                )
                ven_r = cur.fetchone()
                ven_id = ven_r["id"] if ven_r else None
                if not ven_id:
                    raise Exception("Vendor record insert failed")  # noqa: TRY002

                cur.execute(
                    "INSERT INTO users"
                    "(society_id, email, password_hash, role, login_method, linked_id, created_by) "
                    "VALUES (%s,%s,%s,'vendor','password',%s,%s)",
                    (sid, email, generate_password_hash(password), ven_id, user_id),
                )
        except Exception as e:  # noqa: BLE001
            failed.append((i, _friendly_error(e), _em))
            continue

        success += 1

    return {"success": success, "failed": failed, "skipped": skipped}


def _bulk_insert_security(rows: list[dict], sid: int, user_id: int | None = None) -> dict:
    """
    For each Excel row:
      1. Insert into security_staff
      2. Insert into users (role='security', linked_id=security_staff.id set inline)
      If step 2 fails, roll back the security_staff row — same reasoning as
      vendors/apartments above.
    """
    required = _BULK_TEMPLATES["security"]["required"]
    success  = 0
    failed: list[tuple] = []
    skipped: list[tuple] = []

    for i, row in _numbered(rows):
        err = _check_required(row, required)
        if err:
            failed.append((i, err, str(row.get("email") or "")))
            continue

        _em = _valid_email(row.get("email"))
        if not _em:
            failed.append((i, "The email address is not valid", str(row.get("email") or "")))
            continue
        try:
            _mobile = _clean_mobile(row.get("mobile"))
        except ValueError as ve:
            failed.append((i, str(ve), _em))
            continue
        # A salary that is typed but not a number used to be stored as blank, and a negative one went straight in.
        _sal_raw = (row.get("salary_per_shift") or "").strip()
        _salary = _safe_float(_sal_raw)
        if _sal_raw and (_salary is None or _salary < 0):
            failed.append((i, "salary_per_shift must be a number that is zero or more", _em))
            continue
        _st = _existing_email_status(_em, sid, "security")
        if _st == "same":
            skipped.append((i, "Already enrolled - left unchanged", _em))
            continue
        if _st == "other":
            failed.append((i, "This email is already used by another account", _em))
            continue

        email    = _em
        password = row["password"].strip()
        name     = row["name"].strip()

        _pw_err = validate_password(password)
        if _pw_err:
            failed.append((i, _pw_err, _em))
            continue

        try:
            with db._conn() as conn:
                cur = conn.cursor()
                cur.execute(
                    "INSERT INTO security_staff"
                    "(society_id, name, mobile, shift, salary_per_shift, joining_date, photo, id_proof, active) "
                    "VALUES (%s,%s,%s,%s,%s,CURRENT_DATE,%s,%s,TRUE) RETURNING id",
                    (
                        sid,
                        name,
                        _mobile,
                        row.get("shift")             or None,
                        _salary,
                        None, None,                # photo / id_proof: never taken from a spreadsheet (see apartments)
                    ),
                )
                sec_r = cur.fetchone()
                sec_id = sec_r["id"] if sec_r else None
                if not sec_id:
                    raise Exception("Security staff record insert failed")  # noqa: TRY002

                cur.execute(
                    "INSERT INTO users"
                    "(society_id, email, password_hash, role, login_method, linked_id, created_by) "
                    "VALUES (%s,%s,%s,'security','password',%s,%s)",
                    (sid, email, generate_password_hash(password), sec_id, user_id),
                )
        except Exception as e:  # noqa: BLE001
            failed.append((i, _friendly_error(e), _em))
            continue

        success += 1

    return {"success": success, "failed": failed, "skipped": skipped}


def _bulk_insert_apartment_users(rows: list[dict], sid: int, user_id: int | None = None) -> dict:
    required = _BULK_TEMPLATES["apartment_users"]["required"]
    success  = 0
    failed: list[tuple] = []
    skipped: list[tuple] = []

    # Order: Builder's Declaration must be complete before owner enrollment.
    from app.services import undivided_declaration as ud
    decl = ud.status(sid)
    if not decl["balanced"] or not decl["evidence"]:
        return {"success": 0, "failed": [],
                "skipped": [("all", "Owner enrollment requires the Builder's Declaration to be complete first (shares total 100% and the Declaration PDF on file).", "")]}

    for i, row in _numbered(rows):
        err = _check_required(row, required)
        if err:
            failed.append((i, err, str(row.get("email") or "")))
            continue

        _em = _valid_email(row.get("email"))
        if not _em:
            failed.append((i, "The email address is not valid", str(row.get("email") or "")))
            continue
        _st = _existing_email_status(_em, sid, "apartment")
        if _st == "same":
            skipped.append((i, "Already enrolled - left unchanged", _em))
            continue
        if _st == "other":
            failed.append((i, "This email is already used by another account", _em))
            continue

        flat     = row["flat_number"].strip()
        email    = _em
        password = row["password"].strip()
        name     = row["name"].strip()
        # A blank user_type means family; a typo is reported (it used to be silently turned into family).
        user_type = (row.get("user_type") or "family").strip().lower()
        if user_type not in ("owner", "family", "tenant", "visitor"):
            failed.append((i, "user_type must be owner, family, tenant or visitor", _em))
            continue
        # V5.12 minimisation: the platform holds records of adults only, and asks for no age beyond this one confirmation.
        if user_type != "owner" and str(row.get("adult_confirmed") or "").strip().lower() not in ("yes", "y", "true", "1"):
            failed.append((i, "Logins are for adults only. Confirm the person is 18 or over with adult_confirmed = yes.", _em))
            continue

        _pw_err = validate_password(password)
        if _pw_err:
            failed.append((i, _pw_err, _em))
            continue

        try:
            with db._conn() as conn:
                cur = conn.cursor()
                # Same flat matching as the owner upload (case, spaces and hyphens ignored; active flats only).
                _fl = _find_flat(sid, flat)
                if not _fl:
                    raise ValueError(f"Flat '{flat}' was not found among this society's active flats")
                apt_id = _fl["id"]

                cur.execute(
                    "INSERT INTO users (society_id, email, password_hash, role, login_method, linked_id, name, user_type, created_by) "
                    "VALUES (%s,%s,%s,'apartment','password',%s,%s,%s,%s)",
                    (sid, email, generate_password_hash(password), apt_id, name, user_type, user_id),
                )
            success += 1
        except ValueError as ve:
            failed.append((i, str(ve), _em))
        except Exception as e:  # noqa: BLE001
            failed.append((i, _friendly_error(e), _em))

    return {"success": success, "failed": failed, "skipped": skipped}

def _bulk_insert_assets(rows: list[dict], sid: int, user_id: int | None = None) -> dict:
    required = _BULK_TEMPLATES["assets"]["required"]
    success  = 0
    failed: list[tuple[int, str]] = []

    for i, row in _numbered(rows):
        err = _check_required(row, required)
        if err:
            failed.append((i, err))
            continue

        try:
            db._execute(
                "INSERT INTO assets"
                "(society_id, asset_name, company_name, asset_sno, purchase_date, purchase_value, depreciation_rate) "
                "VALUES (%s,%s,%s,%s,%s,%s,%s)",
                (
                    sid,
                    row["asset_name"].strip(),
                    row.get("company_name") or None,
                    row.get("asset_sno") or None,
                    row["purchase_date"].strip(),
                    _safe_float(row["purchase_value"]),
                    100.00,
                ),
            )
            success += 1
        except Exception as e:  # noqa: BLE001
            failed.append((i, _friendly_error(e)))

    return {"success": success, "failed": failed}



def _bulk_insert_team_role(rows: list[dict], sid: int, user_id: int | None = None, role_name: str = "staff") -> dict:
    from werkzeug.security import generate_password_hash
    required = _BULK_TEMPLATES[role_name]["required"]
    success, failed = 0, []
    for i, row in _numbered(rows):
        try:
            missing = [f for f in required if f not in row or row[f] is None or str(row[f]).strip() == ""]
            if missing:
                raise ValueError(f"Missing required fields: {', '.join(missing)}")
            from app.services.committee_service import clean_email
            email = clean_email(row.get("email"))
            if not email:
                raise ValueError("The email address is not valid")
            pw = str(row.get("password") or "").strip()
            err = validate_password(pw)
            if err:
                raise ValueError(err)
            name = str(row.get("name") or "").strip()[:100]
            if db._execute("SELECT 1 FROM users WHERE lower(email)=lower(%s)", (email,), fetch_one=True):
                raise ValueError("Email already registered")
            db._execute("""INSERT INTO users (society_id,email,password_hash,role,login_method,linked_id,name,created_by,active)
                           VALUES (%s,%s,%s,%s,'password',NULL,%s,%s,TRUE)""",
                        (sid,email,generate_password_hash(pw),role_name,name,user_id))
            success += 1
        except Exception as e:  # noqa: BLE001
            failed.append((i, _friendly_error(e), str(row.get("email") or "")))
    return {"success": success, "failed": failed}
# ══════════════════════════════════════════════════════════════════════════════
# CALLBACKS
# ══════════════════════════════════════════════════════════════════════════════

def register_bulk_enroll_callbacks(app):

    # ── 1. Open modal ────────────────────────────────────────────────────────────
    @app.callback(
        Output("bulk-enroll-modal",       "is_open"),
        Output("bulk-enroll-entity-store","data"),
        Output("bulk-enroll-modal-title", "children"),
        Output("bulk-enroll-instructions","children"),
        Output("bulk-enroll-result",      "children"),
        Output("bulk-enroll-upload",      "contents"),
        Input({"type": "btn-bulk-enroll", "entity": ALL}, "n_clicks"),
        prevent_initial_call=True,
    )
    @require_session
    def open_bulk_enroll_modal(n_clicks_list):
        if not ctx.triggered or not any(n_clicks_list):
            raise PreventUpdate
        trig_id = ctx.triggered_id
        entity  = trig_id.get("entity") if isinstance(trig_id, dict) else None
        if entity not in _BULK_TEMPLATES:
            raise PreventUpdate
        meta  = _BULK_TEMPLATES[entity]
        title = f"Bulk Enroll — {meta['label']}"
        return True, entity, title, _instructions_for(entity), "", None

    # ── 2. Close modal ────────────────────────────────────────────────────────────
    @app.callback(
        Output("bulk-enroll-modal", "is_open", allow_duplicate=True),
        Input("close-bulk-enroll-modal", "n_clicks"),
        prevent_initial_call=True,
    )
    @require_session
    def close_bulk_enroll_modal(n_clicks):
        if not n_clicks:
            raise PreventUpdate
        return False

    # ── 3. Download template ──────────────────────────────────────────────────
    @app.callback(
        Output("bulk-enroll-template-download", "data"),
        Input("bulk-enroll-template-btn",       "n_clicks"),
        State("bulk-enroll-entity-store",       "data"),
        prevent_initial_call=True,
    )
    @require_session
    def download_bulk_enroll_template(n_clicks, entity):
        if not n_clicks or entity not in _BULK_TEMPLATES:
            raise PreventUpdate
        cols = _BULK_TEMPLATES[entity]["columns"]
        df = pd.DataFrame(columns=cols)
        if entity == "apartments":
            # Flats created from the builder's Declaration but without an owner yet: pre-fill flat_number and
            # apartment_size so the admin only types email, password and the owner's details.
            sid = get_current_society_id()
            if sid and get_current_user_role() in ("admin", "master"):
                from app.services import undivided_declaration as ud
                todo = ud.declared_unenrolled(int(sid))
                if todo:
                    df = pd.DataFrame([{"flat_number": f["flat_number"], "apartment_size": f["apartment_size"] or ""}
                                       for f in todo], columns=cols)
        
        output = io.BytesIO()
        with pd.ExcelWriter(output, engine='openpyxl') as writer:
            df.to_excel(writer, index=False)
        
        return dcc.send_bytes(
            output.getvalue(), filename=f"{entity}_bulk_enroll_template.xlsx"
        )

    @app.callback(
        Output("bulk-enroll-file-feedback", "children"),
        Input("bulk-enroll-upload", "contents"),
        State("bulk-enroll-upload", "filename"),
        prevent_initial_call=True,
    )
    @require_session
    def validate_bulk_enroll_file(contents, filename):
        if not contents:
            return ""
        if not str(filename or "").lower().endswith(".xlsx"):
            return "Choose an Excel .xlsx file (an .xls file can be re-saved as .xlsx in Excel)."
        return ""

    # ── 4. Process Excel upload → bulk insert → refresh list ────────────────────────
    @app.callback(
        Output("bulk-enroll-result",        "children",   allow_duplicate=True),
        Output("drilldown-store",           "data",       allow_duplicate=True),
        Output("drill-content",             "children",   allow_duplicate=True),
        Output("drill-breadcrumb",          "children",   allow_duplicate=True),
        Output("profile-action-trigger",    "data",       allow_duplicate=True),
        Input("bulk-enroll-upload",         "contents"),
        State("bulk-enroll-upload",         "filename"),
        State("bulk-enroll-entity-store",   "data"),
        State("auth-store",                 "data"),
        State("drilldown-store",            "data"),
        State("op-token-store",             "data"),
        prevent_initial_call=True,
    )
    @require_session
    def process_bulk_enroll_upload(contents, filename, entity, auth, store, op_token=None):
        if not contents or entity not in _BULK_TEMPLATES:
            raise PreventUpdate

        # ── SECURITY: the "Bulk Enroll" button is only rendered when
        # `"new" in allowed` for apartments/vendors/security (see
        # renderers.py), which is admin-only per _PORTAL_PERMS — but
        # that's a UI-only check. role/society_id/actor_id below come
        # from the server-side Flask-Login session (see
        # app/security/audit_context.py), never from `auth` (auth-store,
        # a Dash dcc.Store living in browser localStorage, editable via
        # devtools). @require_session above already guarantees a valid
        # session exists on this request, so there's no auth-store
        # fallback left here — an editable client value has no path to
        # override role/tenant scoping for this write.
        _actor_role = get_current_user_role()
        if _actor_role not in ("admin", "master"):
            return (
                html.Div("You don't have permission to do that.", style={"color": "#de5c52"}),
                no_update, no_update, no_update, no_update,
            )

        sid = get_current_society_id()
        if not sid:
            return (
                html.Div("Not authenticated.", style={"color": "#de5c52"}),
                no_update, no_update, no_update, no_update,
            )

        actor_id = get_current_user_id()

        # Action-level authorization (RWA3 WP5 enrollment): the legacy portal
        # gate above stays; the capability + tenant check is added on top.
        # A platform operator (no society) can never reach this write.
        from app.security.authorization import Cap
        from app.security.service_guard import blocks, check
        if blocks(check(Cap.ENROLLMENT_COMMIT, "enrollment_batch", target_society_id=sid)):
            return (
                html.Div("You don't have permission to do that.", style={"color": "#de5c52"}),
                no_update, no_update, no_update, no_update,
            )

        try:
            rows = _parse_upload(contents, filename)
        except Exception as e:  # noqa: BLE001
            return (
                html.Div(error_toast(e, "Unable to read this file. Please try again.")["message"], style={"color": "#de5c52"}),
                no_update, no_update, no_update, no_update,
            )

        if not rows:
            return (
                html.Div("The upload has no data rows.", style={"color": "#e59620"}),
                no_update, no_update, no_update, no_update,
            )

        if len(rows) > MAX_BULK_ROWS:
            return (
                html.Div(
                    f"Too many rows ({len(rows)}) — split into batches of "
                    f"{MAX_BULK_ROWS} or fewer.",
                    style={"color": "#de5c52"},
                ),
                no_update, no_update, no_update, no_update,
            )

        # Progress: the insert helpers loop over `rows`, so a tracked list moves the bar one row at a time
        # (each row costs a password hash and several inserts, which is what makes a big file slow).
        from app.services import op_progress
        with op_progress.begin(op_token, "bulk_enroll", f"Enrolling {len(rows)} rows", steps_total=100, society_id=sid) as trk:
            rows = op_progress.tracked_rows(rows, trk, "Row")
            if entity == "apartments":
                results = _bulk_insert_apartments(rows, sid, actor_id)
            elif entity == "vendors":
                results = _bulk_insert_vendors(rows, sid, actor_id)
            elif entity == "apartment_users":
                results = _bulk_insert_apartment_users(rows, sid, actor_id)
            elif entity in ("supervisor","staff"):
                results = _bulk_insert_team_role(rows, sid, actor_id, role_name=entity)
            elif entity == "assets":
                results = _bulk_insert_assets(rows, sid, actor_id)
            elif entity == "security":
                results = _bulk_insert_security(rows, sid, actor_id)
            else:
                results = {"success":0,"failed":[(0,f"Unsupported bulk entity: {entity}")]}
            trk.step(99, "Refreshing the list")

        # Secret-free audit: counts and the entity kind only - never row
        # contents, which carry names, phones and (initial) credentials.
        from app.security.service_guard import audit_event
        audit_event("enrollment.commit", "enrollment_batch", None,
                    after={"entity": entity, "filename": filename or "upload.xlsx",
                           "rows": len(rows), "success": results["success"],
                           "failed": len(results["failed"])},
                    permission_used=Cap.ENROLLMENT_COMMIT)
        result_ui = _render_results(results, filename or "upload.xlsx")

        # Refresh the underlying list card so new rows appear immediately.
        from .drilldown_callbacks import _render_current
        store = dict(store or {})
        store["refresh"] = True
        content, breadcrumb, _db_err = _render_current(store, auth)

        n_ok   = results["success"]
        n_fail = len(results["failed"])
        n_same = len(results.get("skipped", []))
        toast_type = (
            "success" if n_ok and not n_fail else
            "warning" if n_ok else
            "error"
        )
        toast = {"_toast": {
            "type":    toast_type,
            "message": (f"Bulk enroll: {n_ok} added, {n_same} already enrolled (unchanged), "
                        f"{n_fail} need correction."),
        }}
        return result_ui, store, content, breadcrumb, toast

    # ── 5. Upload record (no print / sign / scan loop) ───────────────────────────────────────────────────
    @app.callback(
        Output("bulk-enroll-evidence-status", "children"),
        Input("bulk-enroll-upload", "contents"),
        State("bulk-enroll-upload", "filename"),
        State("bulk-enroll-entity-store", "data"),
        prevent_initial_call=True,
    )
    @require_session
    def bulk_upload_record(contents, filename, entity):
        """Show the SHA-256 of the file that was just uploaded. The server computes it; nobody types a hash. The roster
        hash that binds the enrolled people to the Agreement is taken after go-live (Annex F)."""
        if not contents or entity not in _BULK_TEMPLATES:
            raise PreventUpdate
        if get_current_user_role() not in ("admin", "master"):
            return html.Div("You don't have permission to do that.", className="text-danger")
        try:
            raw = base64.b64decode(contents.split(",", 1)[1])
        except Exception:                                   # noqa: BLE001
            raise PreventUpdate
        import hashlib
        return html.Div(f"Upload recorded: {filename or 'upload.xlsx'}, SHA-256 {hashlib.sha256(raw).hexdigest()}.",
                        className="text-muted")
