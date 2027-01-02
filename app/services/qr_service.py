# app/services/qr_service.py

import base64
import hashlib
import hmac
import os
import time
from io import BytesIO

import qrcode

from app.security.roles import ALWAYS_PASS_CODES
from database.db_manager import db

# ── SECURITY (2026-08, revised 2026-09): signed QR codes for the "print
# once, stick to a vehicle/patrol point" static passes (apartment/vendor/
# security/admin/patrol_location). Previously the payload was just plain
# data (society_id-ROLE-entity_id) — small sequential integers with no
# proof of having been legitimately issued, so a code could be forged by
# guessing rather than needing to copy a real one. Signing keeps the
# "static, printed once" property intact (a signed code never expires or
# rotates on its own) while making forgery infeasible, and qr_version
# gives per-entity revocation: reissue one vendor's qr_version and every
# previously printed code for THAT vendor stops validating, without
# touching anyone else's.
#
# qr_version is a random 4-digit nonce (1000-9999), not a sequential
# counter. It changes ONLY through an explicit admin action —
# revoke_and_reissue below, logged to qr_reissue_log — never as a side
# effect of viewing/printing/saving/emailing a code (an earlier version of
# this comment/design had print/save auto-bump on a repeat touch; that was
# reverted — the entity that reports a pass lost/stolen/mutilated is the
# single source of truth for "this needs revoking," not a heuristic guess
# based on repeat button clicks).
#
# Deliberately NOT applied to attendance_entry (ATD) — that's already
# time-boxed/single-use via generate_time_qr, a different mechanism for a
# different problem (replay, not forgery).
#
# QR tags are signed with the society's own SIGNING_QR key (app/services/signing_service.py), a random
# per-society key wrapped under SECRET_VAULT_KEY. No human knows it. _get_signing_secret(society_id) resolves it
# per call. A society with no key yet (setup not finished) gets unsigned legacy codes, as before.
#
# revoke_and_reissue REQUIRES the key, because the replacement nonce is derived from it; there is no unsigned
# fallback for the revoke action. The admin confirms it with the step-up password (a one-way hash that signs nothing).
#
# 2026-09 cutover note: switching from one global secret to per-society
# secrets was done as a clean cutover (no signed QR codes existed in
# production yet), so there is no migration/transition-window logic here
# for previously-signed codes.


def _get_signing_secret(society_id):
    """
    The society's ACTIVE SIGNING_QR key (hex string), from the key vault (app/services/signing_service.py).

    Returns None if society_id is falsy or the society has no QR key yet (setup not finished): a normal state that
    yields a legacy unsigned code. A configured-but-unwrappable key (wrong SECRET_VAULT_KEY) raises QRSigningError
    rather than returning None, so a deployment fault never silently produces unsigned codes that look valid.
    Database failures propagate too.
    """
    if not society_id:
        return None
    from app.services import signing_service
    from app.services.secret_vault import SecretVaultError
    try:
        return signing_service.raw_key_for_qr(society_id)
    except SecretVaultError as e:
        raise QRSigningError(f"SIGNING_QR vault error for society_id={society_id}: {e}") from e

_QR_VERSIONED_ROLES = {
    "APT": "apartments",
    "VND": "vendors",
    "SEC": "security_staff",
    "PTL": "patrol_locations",
    # 2026-09: extended to the five document-verification roles that were
    # left unsigned in the original 2026-08 rollout — see the qr_version
    # migration note in estatehub.sql for why. No other code change was
    # needed to wire these in: generate_qr_code/_current_qr_version/
    # validate_qr_code/revoke_and_reissue are all already generic over
    # _QR_VERSIONED_ROLES, and every call site for these five roles
    # (renderers.py, drilldown_callbacks.py, receipt/expense prints)
    # already goes through generate_qr_code rather than building the
    # payload string itself.
    "CON": "concerns",
    "RPT": "receipts",
    "EXP": "expenses",
    "AST": "assets",
    "NOC": "nocs",
    "EVT": "event_ticket_items",
    "POL": "polls",
}

# ADM is signable too, but its qr_version isn't a single flat lookup — see
# _current_qr_version's ADM branch below.
#
# ACC / SPV / STF (accountant, supervisor, staff) have no table of their own: the person IS a users row, so the pass
# is keyed on users.id and versioned on users.qr_version, the same counter an admin with no flat falls back to. They
# are signed for the same reason SEC is: a printed employee pass must not be forgeable by counting up user ids.
_QR_USER_ROLES = {"ACC": "accountant", "SPV": "supervisor", "STF": "staff"}
_QR_TEAM_ROLE_NAMES = frozenset(_QR_USER_ROLES.values())

# ADT / ADV / MST (auditor, adviser, master) are deliberately NOT signable. They are platform/reviewer passes with
# no society and no entity — "0-ADT-None" — and the gate always passes them (see _platform_pass). They carry no
# qr_version because there is no row to version.
# VST is signed too: visitor ids are sequential and an owner's pass admits without a second approval, so a typed
# "<society>-VST-<id>" must not work. A visitor pass is revoked by cancelling it, so its version is fixed.
_QR_SIGNABLE_ROLES = set(_QR_VERSIONED_ROLES) | {"ADM", "VST"} | set(_QR_USER_ROLES)


def _qr_sign(secret: str, society_id: int, role_code: str, entity_id: int, qr_version: int) -> str:
    """HMAC-SHA256 tag over the payload, truncated for a compact QR /
    manual-entry string. `secret` is the calling society's own plaintext
    SIGNING_SECRET (from _get_signing_secret) — callers resolve it once
    and pass it in, rather than this function re-fetching/re-decrypting
    it on every call."""
    msg = f"{society_id}-{role_code}-{entity_id}-{qr_version}".encode()
    return hmac.new(secret.encode(), msg, hashlib.sha256).hexdigest()[:10]


class QRSigningError(RuntimeError):
    """A society's signing secret exists but could not be recovered.

    Distinct from "this society has not set a secret yet", which is a normal
    state that legitimately yields a legacy unsigned payload. Treating a vault
    misconfiguration as "no secret" would silently downgrade a society's QR
    codes to unsigned — an infrastructure fault turning into a security
    downgrade — so it is raised instead and surfaced as a generation failure.
    """


def build_qr_payload(society_id: int, role_code: str, entity_id: int,
                     secret: str | None = None,
                     qr_version: int | None = None) -> str:
    """Compose the QR payload string. Pure — performs no database access.

    Split out of generate_qr_code() so that the payload/signature contract is
    testable without a database, and so the signature is always a function of
    explicitly supplied inputs rather than of whatever the environment happens
    to resolve to.

    A signature is added only when both a secret and a version are supplied:
      no secret          -> "<society>-<ROLE>-<entity>"      (legacy, unsigned)
      secret + version   -> "..-<version>-<10-char HMAC>"
    """
    society = society_id or 0
    role = role_code.upper().strip()
    payload = f"{society}-{role}-{entity_id}"
    if secret and qr_version is not None:
        payload = f"{payload}-{qr_version}-{_qr_sign(secret, society, role, entity_id, qr_version)}"
    return payload


def _current_qr_version(role_code: str, entity_id: int):
    """Look up an entity's current qr_version. Returns None if the role
    isn't a versioned one or the row doesn't exist. Bump the relevant
    column server-side (lost card, offboarding, re-election) to invalidate
    every previously printed/signed code for that one entity.

    ADM entity_id is always users.id (never apartments.id — see the
    "hdr-avatar" generation call site), but which counter backs it depends
    on how that admin came to exist:
      - Promoted from an existing apartment owner (role flipped
        apartment -> admin, linked_id unchanged = apartments.id): version
        comes from apartments.qr_version — the same counter their owner
        identity already uses, so reissuing their apartment pass for any
        reason also invalidates their admin badge, with no separate
        action needed.
      - Seeded directly as the society's first admin (linked_id IS NULL,
        no apartment to attach to): falls back to users.qr_version.
    """
    if role_code == "ADM":
        row = db._execute(
            "SELECT u.qr_version AS user_qr_version, a.qr_version AS apt_qr_version "
            "FROM users u LEFT JOIN apartments a ON a.id = u.linked_id "
            "WHERE u.id = %s AND u.role = 'admin'",
            (entity_id,), fetch_one=True,
        )
        if not row:
            return None
        apt_version = row.get("apt_qr_version")
        return apt_version if apt_version is not None else row.get("user_qr_version")

    if role_code == "VST":
        row = db._execute("SELECT 1 AS qr_version FROM visitors WHERE id=%s", (entity_id,), fetch_one=True)
        return (row or {}).get("qr_version")

    if role_code in _QR_USER_ROLES:
        # The role is part of the lookup, so a users.id that belongs to a different kind of login has no version
        # here and its "ACC" code can never validate.
        row = db._execute(
            "SELECT qr_version FROM users WHERE id=%s AND role=%s",
            (entity_id, _QR_USER_ROLES[role_code]), fetch_one=True,
        )
        return (row or {}).get("qr_version")

    table = _QR_VERSIONED_ROLES.get(role_code)
    if not table:
        return None
    row = db._execute(f"SELECT qr_version FROM {table} WHERE id=%s", (entity_id,), fetch_one=True)
    return (row or {}).get("qr_version")


def _derive_nonce(secret, seed_extra: str) -> int:
    """4-digit (1000-9999) nonce derived from HMAC(secret, ...), per
    instruction that the society's own SIGNING_SECRET is what produces the
    replacement value on a revoke, not a plain random() call. seed_extra
    must include fresh per-call entropy (revoke_and_reissue passes a
    random hex token) so two reissues of the same entity don't derive the
    same value just because the entity/role/table are the same.

    `secret` must already be resolved (via _get_signing_secret) and
    truthy — this raises RuntimeError otherwise rather than silently
    falling back to something unsigned, since an unsigned "revocation"
    would be a no-op security theater (nothing would actually stop
    validating).
    """
    if not secret:
        raise RuntimeError(
            "This society's step-up password must be configured (complete "
            "the Setup Wizard) to revoke/reissue a QR code."
        )
    digest = hmac.new(secret.encode(), seed_extra.encode(), hashlib.sha256).hexdigest()
    return 1000 + (int(digest, 16) % 9000)


def revoke_and_reissue(
    society_id: int,
    role_code: str,
    entity_id: int,
    reason: str,
    actor_user_id: int,
    entity_label: str | None = None,
):
    """
    The ONLY function that changes qr_version after initial issuance.
    Admin-initiated, single source of truth for "this QR needs revoking" —
    deliberately NOT triggered by print/save/email/view, which stay pure
    reads (see qr_callbacks.py). Every call writes one qr_reissue_log row,
    so a mass reissue is an explicit loop over entities by the caller, not
    a hidden bulk mechanism here — each entity's reissue is its own
    logged, individually-reasoned action even when triggered in bulk.

    Requires this society's SIGNING_SECRET to be configured (via
    _derive_nonce) — if it isn't, this raises rather than silently
    no-op'ing; there's no unsigned revoke.

    reason must be one of the qr_reissue_log CHECK values: 'lost',
    'theft', 'mutilated', 'request', 'other'. Caller (the server callback)
    is responsible for checking the acting user is actually an admin
    before calling this — this function itself doesn't re-check role,
    same as the rest of qr_service.py's role-agnostic helpers.

    Returns (img_src, payload, old_nonce, new_nonce). Raises ValueError if
    role_code isn't versioned or the entity can't be resolved, ValueError
    if reason isn't a recognized value, RuntimeError if the society's
    SIGNING_SECRET is unset (from _derive_nonce).
    """
    valid_reasons = ("lost", "theft", "mutilated", "request", "other")
    if reason not in valid_reasons:
        raise ValueError(f"reason must be one of {valid_reasons}, got {reason!r}")

    if role_code == "ADM":
        # Same dual-counter resolution as _current_qr_version's ADM
        # branch: a promoted apartment owner's admin badge rides on their
        # apartments.qr_version; a seeded first-admin (no apartments row)
        # falls back to their own users.qr_version. entity_id passed in
        # and returned is always users.id either way — only which table
        # actually gets UPDATEd differs.
        admin_row = db._execute(
            "SELECT a.id AS apt_id FROM users u "
            "LEFT JOIN apartments a ON a.id = u.linked_id "
            "WHERE u.id = %s AND u.role = 'admin'",
            (entity_id,), fetch_one=True,
        )
        if not admin_row:
            raise ValueError(f"No admin user found for entity_id={entity_id}")
        table, pk = (
            ("apartments", admin_row["apt_id"])
            if admin_row.get("apt_id") is not None
            else ("users", entity_id)
        )
    elif role_code in _QR_USER_ROLES:
        # Accountant / supervisor / staff: the pass rides on the login's own users.qr_version. Scoped to this
        # society and to the right kind of login, so one society's admin cannot reissue another's employee pass.
        owned = db._execute(
            "SELECT id FROM users WHERE id=%s AND role=%s AND society_id=%s",
            (entity_id, _QR_USER_ROLES[role_code], society_id), fetch_one=True,
        )
        if not owned:
            raise ValueError(f"No {_QR_USER_ROLES[role_code]} login with id={entity_id} in this society")
        table, pk = "users", entity_id
    else:
        table = _QR_VERSIONED_ROLES.get(role_code)
        if not table:
            raise ValueError(f"{role_code!r} is not a versioned/reissuable role")
        pk = entity_id

    old_row = db._execute(f"SELECT qr_version FROM {table} WHERE id=%s", (pk,), fetch_one=True)
    if old_row is None:
        raise ValueError(f"No {table} row with id={pk}")
    old_nonce = old_row["qr_version"]

    secret = _get_signing_secret(society_id)
    new_nonce = _derive_nonce(secret, f"{table}:{pk}:{reason}:{os.urandom(8).hex()}")
    # ~1-in-9000 chance new_nonce == old_nonce is accepted rather than
    # retried — this is a rare, deliberate, human-invoked action (not a
    # hot path where a collision is a systemic risk), and a no-op reissue
    # is trivially retriable by the admin if they notice.
    db._execute(f"UPDATE {table} SET qr_version=%s WHERE id=%s", (new_nonce, pk))

    db._execute(
        """INSERT INTO qr_reissue_log
               (society_id, role_code, entity_id, entity_label,
                old_nonce, new_nonce, reason, actor_user_id)
           VALUES (%s,%s,%s,%s,%s,%s,%s,%s)""",
        (society_id, role_code, entity_id, entity_label,
         str(old_nonce) if old_nonce is not None else None, str(new_nonce),
         reason, actor_user_id),
    )

    # entity_id here stays the caller's role-facing id (ADM's users.id)
    # even when the counter lives on `table` — generate_qr_code ->
    # _current_qr_version re-resolves the same branch and reads what we
    # just wrote.
    img_src, payload = generate_qr_code(society_id, role_code, entity_id)
    return img_src, payload, old_nonce, new_nonce


ROLE_CODE_MAP = {
    "ADM": "admin",
    "APT": "apartment",  # Apartment / Owner
    "VND": "vendor",
    "SEC": "security",
    # Society employees (2026-11): gate pass = status Active AND duty OnDuty.
    "ACC": "accountant",
    "SPV": "supervisor",
    "STF": "staff",
    # Reviewers and the platform operator: "0-<CODE>-None", always PASS.
    "ADT": "auditor",
    "ADV": "adviser",
    "MST": "master",
    "VST": "visitor",
    "EVT": "event_ticket",
    "PTL": "patrol_location",
    "CON": "concern",
    "RPT": "receipt",
    "EXP": "expense",
    "AST": "asset",
    "ATD": "attendance_entry",
    "NOC": "noc",
    # Legacy short codes for mapping compatibility
    "A": "admin",
    "O": "apartment",
    "V": "vendor",
    "S": "security",
}

ROLE_CODE_MAP_REV = {
    "admin": "ADM",
    "apartment": "APT",
    "vendor": "VND",
    "security": "SEC",
    "accountant": "ACC",
    "supervisor": "SPV",
    "staff": "STF",
    "auditor": "ADT",
    "adviser": "ADV",
    "master": "MST",
    "visitor": "VST",
    "event_ticket": "EVT",
    "patrol_location": "PTL",
    "concern": "CON",
    "receipt": "RPT",
    "expense": "EXP",
    "asset": "AST",
    "attendance_entry": "ATD",
    "noc": "NOC",
}


def parse_qr_payload(qr_data: str) -> dict:
    """
    Parses QR string.
    Legacy (unsigned) format: <society_id>-<ROLE_CODE>-<entity_id>
    Signed format (2026-08+, versioned/signable roles only): adds
    -<qr_version>-<sig>.
    Platform format (auditor / adviser / master): exactly "0-ADT-None",
    "0-ADV-None" or "0-MST-None" — society 0, no entity, never signed. "None"
    is accepted nowhere else, and these three codes accept nothing but it.
    Signature verification itself happens in validate_qr_code, not here —
    this function only parses the string into its parts.
    """
    try:
        raw = qr_data.strip()
        parts = [p.strip() for p in raw.split("-") if p.strip()]

        if len(parts) not in (3, 5):
            return {"error": "Invalid format. Expected: society_id-ROLE_CODE-entity_id"}

        society_id = int(parts[0])
        role_code = parts[1].upper()

        role = ROLE_CODE_MAP.get(role_code, "unknown")
        if role == "unknown":
            return {"error": f"Unknown role code: {role_code}"}

        if role_code in ALWAYS_PASS_CODES:
            if len(parts) != 3 or society_id != 0 or parts[2].lower() != "none":
                return {"error": f"Invalid {role_code} code. Expected: 0-{role_code}-None"}
            return {
                "society_id": 0,
                "role_code": role_code,
                "role": role,
                "entity_id": None,
                "qr_version": None,
                "sig": None,
            }

        entity_id = int(parts[2])

        result = {
            "society_id": society_id,
            "role_code": role_code,
            "role": role,
            "entity_id": entity_id,
            "qr_version": None,
            "sig": None,
        }
        if len(parts) == 5:
            result["qr_version"] = int(parts[3])
            result["sig"] = parts[4]
        return result
    except Exception as e:  # noqa: BLE001
        return {"error": f"Parse failure: {e!s}"}


def generate_qr_code(society_id: int, role_code: str, entity_id: int):
    """
    Generate QR code image (Base64) and payload.
    Legacy payload: <society_id>-<ROLE_CODE>-<entity_id>
    Signed payload (versioned/signable roles, once this society's own
    SIGNING_SECRET has been set via the Setup Wizard): adds
    -<qr_version>-<sig>, so the same printed/displayed code stays valid
    indefinitely unless the entity's qr_version is bumped server-side.
    """
    try:
        role_code_clean = role_code.upper().strip()

        secret = _get_signing_secret(society_id)
        qr_version = _current_qr_version(role_code_clean, entity_id) if secret else None
        qr_payload = build_qr_payload(society_id, role_code_clean, entity_id,
                                      secret, qr_version)

        qr = qrcode.QRCode(
            version=1,
            error_correction=qrcode.constants.ERROR_CORRECT_H,
            box_size=10,
            border=4,
        )
        qr.add_data(qr_payload)
        qr.make(fit=True)

        img = qr.make_image(fill_color="black", back_color="white")
        buffered = BytesIO()
        img.save(buffered, format="PNG")
        img_str = base64.b64encode(buffered.getvalue()).decode()

        return f"data:image/png;base64,{img_str}", qr_payload
    except Exception as e:  # noqa: BLE001
        # Fails closed: an infrastructure fault (no DB pool, unreachable
        # database, unreadable secret) returns (None, error) so the caller
        # shows a generation failure. It must never fall through to the legacy
        # unsigned payload — a QR that looks valid but carries no signature is
        # exactly what an outage must not produce.
        print(f"QR generation error: {e}")
        return None, str(e)


def generate_static_qr_code(entity_id: int, role: str, society_id: int):
    """
    Wrapper for user/apartment static QR generation using updated format.
    """
    role_code = ROLE_CODE_MAP_REV.get(role)
    if role_code is None:
        # Used to fall back to "APT", which drew a code for the wrong kind of person.
        return None, f"No gate pass is issued for the {role or 'unknown'} role."
    if role_code in ALWAYS_PASS_CODES:
        # No entity to encode: the auditor / adviser / master code is only ever shown to its own holder.
        return None, f"The {role} pass is not minted for someone else; it is shown on the holder's own avatar."
    if not entity_id or not society_id:
        return None, "No gate pass is linked to this login."
    return generate_qr_code(society_id, role_code, entity_id)


def generate_own_qr_code(role: str, user_id, linked_id, society_id):
    """
    The logged-in user's OWN gate pass (header avatar). Returns (img_src, payload) or (None, reason).

    Which id goes in the code depends on the role, and getting it wrong draws a code that names nobody:
      auditor / adviser / master        "0-<CODE>-None"; no society, no person (the gate always passes it)
      admin, accountant/supervisor/staff  users.id    (a team login has no table of its own)
      apartment / vendor / security       users.linked_id  (apartments.id / vendors.id / security_staff.id)
    """
    role_code = ROLE_CODE_MAP_REV.get(role)
    if role_code is None:
        return None, f"No gate pass is issued for the {role or 'unknown'} role."
    if role_code in ALWAYS_PASS_CODES:
        return generate_qr_code(0, role_code, None)
    entity_id = user_id if (role == "admin" or role in _QR_TEAM_ROLE_NAMES) else linked_id
    if not entity_id or not society_id:
        return None, "No gate pass is linked to this login."
    return generate_qr_code(society_id, role_code, entity_id)


def validate_event_ticket_qr(ticket_item_id: int, society_id: int, security_user_id: int | None = None) -> dict:
    """Check event_ticket_items row, verify validity and mark as used on gate scan.

    Single-use: a scanned ticket is stamped 'used' immediately (events are
    admission-gated, no two-actor approval needed). The event's id/title/date
    are surfaced so the gate callback can pivot to the event profile.
    """
    try:
        item = db._execute("""
            SELECT eti.*, et.booking_reference, et.event_id,
                   e.title as event_title, e.event_date, e.event_time, e.venue,
                   r.status as receipt_status
              FROM event_ticket_items eti
              JOIN event_tickets et ON et.id = eti.event_ticket_id
              JOIN events e ON e.id = et.event_id
              LEFT JOIN receipts r ON r.id = et.receipt_id
             WHERE eti.id = %s AND eti.society_id = %s
        """, (ticket_item_id, society_id), fetch_one=True)

        if not item:
            return {"status": "FAIL", "reason": "Ticket not found for this society", "gate_action": "deny"}

        if item["status"] == "used":
            return {
                "status": "FAIL",
                "reason": f"Ticket already used on {item['scanned_at']}",
                "gate_action": "deny",
            }
        if item["status"] == "cancelled" or item.get("receipt_status") == "cancelled":
            return {"status": "FAIL", "reason": "Ticket has been cancelled", "gate_action": "deny"}
        
        if item["status"] == "pending" or item.get("receipt_status") == "pending":
            return {"status": "FAIL", "reason": "Ticket payment is pending confirmation", "gate_action": "deny"}

        # Event must not already be in the past (date + time).
        from datetime import date as _date, datetime as _dt

        from app.utils import now_ist
        _ev_date = item.get("event_date")
        _ev_time = item.get("event_time")
        if _ev_date is not None:
            try:
                ev_d = _ev_date if isinstance(_ev_date, _date) else _date.fromisoformat(str(_ev_date)[:10])
                now = now_ist()   # event date/time are IST; the host clock may be UTC
                if ev_d < now.date():
                    return {"status": "FAIL", "reason": "Event has already passed", "gate_action": "deny"}
                if ev_d == now.date() and _ev_time is not None:
                    ev_t = _ev_time if hasattr(_ev_time, "hour") else _dt.strptime(str(_ev_time)[:5], "%H:%M").time()
                    if ev_t < now.time():
                        return {"status": "FAIL", "reason": "Event has already passed", "gate_action": "deny"}
            except (ValueError, TypeError):
                pass

        # Mark ticket item as USED
        db._execute("""
            UPDATE event_ticket_items
               SET status = 'used', scanned_at = NOW(), scanned_by = %s
            WHERE id = %s
        """, (security_user_id, ticket_item_id))

        return {
            "status": "PASS",
            "event_id": item["event_id"],
            "ticket_item_id": item["id"],
            "user": {
                "id": item["id"],
                "name": f"Event Ticket ({item['ticket_type']}) - {item['event_title']}",
                "role": "event_ticket",
                "society_id": society_id,
                "ticket_type": item["ticket_type"],
                "event_title": item["event_title"],
                "event_date": str(item["event_date"]),
                "venue": item["venue"] or "",
                "booking_reference": item["booking_reference"] or "",
            },
            "message": f"Valid {item['ticket_type']} Pass admitted for {item['event_title']}",
            "gate_action": "allow",
        }
    except Exception as e:  # noqa: BLE001
        return {"status": "FAIL", "reason": f"Event ticket scan error: {e!s}", "gate_action": "deny"}



def _visitor_user(vis, society_id: int) -> dict:
    """Build the user-profile payload embedded in visitor QR-scan results."""
    return {
        "id": vis["id"],
        "name": f"Visitor: {vis['name']} (Flat {vis.get('flat_number', 'N/A')})",
        "role": "visitor",
        "society_id": society_id,
        "visitor_id": vis["id"],
        "visitor_name": vis["name"],
        "flat_number": vis.get("flat_number") or "",
        "purpose": vis.get("purpose") or "",
        "status": vis.get("status"),
        "owner_name": vis.get("owner_name") or "",
        "owner_phone": vis.get("owner_phone") or "",
    }


# Visitor-pass lookups per scanner per minute. Visitor ids are small sequential
# integers and the VST code is unsigned (see _QR_SIGNABLE_ROLES), so a scanner
# account must not be able to walk the id space. 60/min is far above real gate
# traffic. In-process limiter (per worker), same as app/routes/scan.py.
VISITOR_SCAN_LIMIT = 60
VISITOR_SCAN_WINDOW_SECONDS = 60.0


def _audit_visit(action: str, visitor_id: int, society_id: int) -> None:
    from app.security.service_guard import audit_event

    audit_event(action, "visitor_pass", visitor_id, society_id=society_id)


def validate_visitor_qr(visitor_id: int, society_id: int, security_user_id: int | None = None,
                        mode: str = "entry") -> dict:
    """Validate a scanned visitor QR.

    Two-actor enforcement: a visitor is NEVER auto-admitted by the gate scan
    alone. Only a *pre-approved* pass (status='approved', approved_by set by
    an owner up-front) is admitted directly on scan. A 'pending' presumptive
    visitor resolves to PENDING_CONFIRMATION — the caller
    (qr_callbacks.validate_qr_scanned) routes it through
    alert_service.trigger_visitor_alert(), identical to the KPI-press flow,
    so an owner must confirm before status flips to 'entered'.

    Admission (status='entered') is ultimately set by the owner's response
    via alert_service.respond_to_visitor_alert() — never by the gate scan
    itself — so security cannot bypass owner consent.

    ENIP P3.1 (app/services/visitor_flow.py):
      * lookups are rate-limited per scanner;
      * mode="exit" is a check-out: only an 'entered' visitor can leave, and the
        conditional UPDATE marks 'exited' (a pre-approved visitor is never
        admitted at the exit gate);
      * a pre-approved pass is only honoured inside its visit window (date and
        optional time_from/time_to, plus grace). Outside it the scan is denied
        and nothing is written. A pass with no visit_date has no window.
    """
    try:
        from app.services import visitor_flow as vf
        from app.utils import now_ist
        from app.utils.rate_limit import rate_ok

        if security_user_id and not rate_ok(
            f"visitor_qr:{society_id}:{security_user_id}",
            VISITOR_SCAN_LIMIT, VISITOR_SCAN_WINDOW_SECONDS,
        ):
            return {"status": "FAIL", "reason": "Too many visitor scans — slow down",
                    "gate_action": "deny"}

        vis = db._execute("""
            SELECT v.*, a.flat_number, a.owner_name, a.mobile AS owner_phone
              FROM visitors v
              LEFT JOIN apartments a ON a.id = v.apartment_id
              LEFT JOIN users u ON u.linked_id = a.id AND u.role = 'apartment'
             WHERE v.id = %s AND v.society_id = %s
        """, (visitor_id, society_id), fetch_one=True)

        if not vis:
            return {"status": "FAIL", "reason": "Visitor pass not found", "gate_action": "deny"}

        if vis["status"] == "denied":
            return {"status": "FAIL", "reason": "Visitor pass was denied", "gate_action": "deny"}

        # Society-local naive wall-clock, matching visits' DATE/TIME columns.
        now_local = now_ist().replace(tzinfo=None)

        if mode == "exit":
            # Check-out. Only an entered visitor can leave; never admit here.
            if vis["status"] == "exited":
                return {
                    "status": "PASS",
                    "reason": "Visitor already checked out",
                    "gate_action": "allow",
                    "user": _visitor_user(vis, society_id),
                }
            _state, err = vf.check_out(vf.VisitorState(vis["status"]), now_local)
            if err:
                return {"status": "FAIL", "reason": err, "gate_action": "deny"}
            # A day/period pass goes back to 'approved' so the same QR works on the way back in.
            reusable = vf.is_reusable(vis)
            last = vf.last_valid_date(vis)
            next_status = "approved" if reusable and last and now_local.date() <= last else "exited"
            out = db._execute("""
                UPDATE visitors
                   SET status = %s, exited_at = NOW()
                WHERE id = %s AND society_id = %s AND status = 'entered'
                RETURNING id
            """, (next_status, visitor_id, society_id), fetch_one=True)
            if out and reusable:
                _audit_visit("visitor.exit", visitor_id, society_id)
            return {
                "status": "PASS",
                "reason": "Visitor checked out" if out else "Visitor already checked out",
                "message": f"Visitor Exited: {vis['name']}",
                "gate_action": "allow",
                "user": _visitor_user(vis, society_id),
            }

        if vis["status"] == "exited":
            # A used pass cannot be replayed for a second entry.
            return {"status": "FAIL", "reason": "Visitor already checked out — pass is used",
                    "gate_action": "deny"}

        if vis["status"] == "entered":
            # A missed exit scan must not turn an expired pass into a permanent one.
            window = vf.active_window(vis, now_local) if vis.get("approved_by") else None
            if window is not None and now_local > vf.validity_window(window)[1]:
                return {"status": "FAIL", "gate_action": "deny",
                        "reason": "Pass has expired and the visitor is still marked inside. Scan at Exit first."}
            return {
                "status": "PASS",
                "reason": "Visitor already admitted",
                "gate_action": "allow",
                "user": _visitor_user(vis, society_id),
            }

        # Pre-approved pass outside its visit window: deny, write nothing.
        if vis["status"] == "approved" and vis.get("approved_by"):
            window = vf.active_window(vis, now_local)
            if window is not None:
                outcome = vf.scan_visitor(vf.STATUS_APPROVED, now_local, window)
                if outcome is vf.ScanOutcome.NOT_YET:
                    start, _exp = vf.validity_window(window)
                    return {"status": "FAIL",
                            "reason": f"Visitor pass is not valid yet (from {start:%d/%m/%Y %H:%M})",
                            "gate_action": "deny"}
                if outcome is vf.ScanOutcome.EXPIRED:
                    return {"status": "FAIL", "reason": "Visitor pass has expired",
                            "gate_action": "deny"}

        # Pre-approved by an owner → admit directly on scan.
        # Concurrency-safe: a conditional UPDATE (status='approved' only) with
        # a RETURNING row, so two simultaneous scans / a scan racing the
        # owner's in-app approval can't double-admit. db._execute returns the
        # matched row (or None) for RETURNING, which stands in for rowcount
        # since this driver layer exposes no cur.rowcount.
        if vis["status"] == "approved" and vis.get("approved_by"):
            won = db._execute("""
                UPDATE visitors
                   SET status = 'entered', entered_at = NOW(), exited_at = NULL, security_user_id = %s
                WHERE id = %s AND status = 'approved'
                RETURNING id
            """, (security_user_id, visitor_id), fetch_one=True)

            if not won:  # race: owner / another guard already moved it
                vis = db._execute(
                    "SELECT v.*, a.flat_number FROM visitors v "
                    "LEFT JOIN apartments a ON a.id = v.apartment_id "
                    "WHERE v.id = %s", (visitor_id,), fetch_one=True
                )
                return {
                    "status": "PASS" if vis and vis["status"] == "entered" else "PENDING_CONFIRMATION",
                    "reason": "Visitor already processed" if (vis and vis["status"] == "entered")
                            else "Visitor awaiting owner confirmation",
                    "gate_action": "allow" if vis and vis["status"] == "entered" else "review",
                    "needs_owner_approval": not (vis and vis["status"] == "entered"),
                    "user": _visitor_user(vis, society_id) if vis else None,
                }

            if vf.is_reusable(vis):  # the row keeps only the latest visit; the audit log keeps every one
                _audit_visit("visitor.entry", visitor_id, society_id)
            return {
                "status": "PASS",
                "message": f"Visitor Admitted: {vis['name']}",
                "gate_action": "allow",
                "user": _visitor_user(vis, society_id),
            }

        # Pending / not-yet-approved presumptive visitor → valid QR, but entry
        # requires owner confirmation. The gate scan itself must NOT admit.
        return {
            "status": "PENDING_CONFIRMATION",
            "gate_action": "review",
            "reason": "Visitor awaiting owner confirmation",
            "needs_owner_approval": True,
            "user": _visitor_user(vis, society_id),
        }
    except Exception as e:  # noqa: BLE001
        return {"status": "FAIL", "reason": f"Visitor validation error: {e!s}", "gate_action": "deny"}


import math

from app.utils import as_ist, now_ist


def _haversine(lat1, lon1, lat2, lon2):
    if lat1 is None or lon1 is None or lat2 is None or lon2 is None:
        return None
    R = 6371e3
    phi1 = lat1 * math.pi / 180
    phi2 = lat2 * math.pi / 180
    delta_phi = (lat2 - lat1) * math.pi / 180
    delta_lambda = (lon2 - lon1) * math.pi / 180
    a = math.sin(delta_phi/2)**2 + math.cos(phi1) * math.cos(phi2) * math.sin(delta_lambda/2)**2
    c = 2 * math.atan2(math.sqrt(a), math.sqrt(1 - a))
    return R * c

def validate_patrol_qr(location_id: int, society_id: int, security_user_id: int | None = None, lat: float | None = None, lon: float | None = None, mode: str = "entry") -> dict:
    """Log security patrol point scan with anti-spoofing checks."""
    try:
        loc = db._execute("""
            SELECT * FROM patrol_locations WHERE id = %s AND society_id = %s AND active = TRUE
        """, (location_id, society_id), fetch_one=True)

        if not loc:
            return {"status": "FAIL", "reason": "Patrol location not found or inactive", "gate_action": "deny"}

        if loc.get("nfc_enabled") and mode != "NFC":
            return {"status": "FAIL", "reason": "NFC scan required for this location", "gate_action": "deny"}

        # Method A: Geo-Fencing (if GPS is available and location has coords)
        loc_lat, loc_lon = loc.get("latitude"), loc.get("longitude")
        if loc_lat is not None and loc_lon is not None:
            if lat is None or lon is None:
                return {"status": "FAIL", "reason": "GPS coordinates required for this location", "gate_action": "deny"}
            
            distance = _haversine(loc_lat, loc_lon, lat, lon)
            if distance is not None and distance > 50:  # 50 meters tolerance
                return {"status": "FAIL", "reason": f"Spoofing detected: {int(distance)}m away from location", "gate_action": "deny"}

        # Method D: Time-Speed Check against last scan
        if security_user_id:
            # society_id added defense-in-depth: security_user_id is already
            # a globally-unique users.id scoped to one society, so this
            # wasn't cross-tenant exploitable, but every other query in this
            # module scopes by society_id and this one shouldn't be the
            # exception if that assumption ever changes.
            last_scan = db._execute("""
                SELECT loc.latitude, loc.longitude, p.scanned_at 
                FROM patrol_scans p 
                JOIN patrol_locations loc ON p.location_id = loc.id
                WHERE p.security_user_id = %s AND p.society_id = %s
                ORDER BY p.scanned_at DESC LIMIT 1
            """, (security_user_id, society_id), fetch_one=True)
            
            if last_scan and last_scan.get("latitude") and lat is not None:
                travel_dist = _haversine(lat, lon, last_scan["latitude"], last_scan["longitude"])
                time_diff = (now_ist() - as_ist(last_scan["scanned_at"])).total_seconds()
                
                if time_diff > 0 and travel_dist is not None:
                    speed = travel_dist / time_diff  # meters per second
                    if speed > 7:  # > 25 km/h, impossible for a walking guard
                        return {"status": "FAIL", "reason": "Spoofing detected: Impossible travel speed", "gate_action": "deny"}

        db._execute("""
            INSERT INTO patrol_scans (society_id, location_id, security_user_id, scanned_at)
            VALUES (%s, %s, %s, NOW())
        """, (society_id, location_id, security_user_id))
        
        if security_user_id:
            db._execute("""
                UPDATE patrol_tasks 
                SET status = 'COMPLETED' 
                WHERE id = (
                    SELECT id FROM patrol_tasks 
                    WHERE security_user_id = %s AND location_id = %s AND society_id = %s AND status = 'PENDING'
                          AND expires_at >= NOW()  -- a late scan is logged, but the task stays missed
                    ORDER BY assigned_at DESC LIMIT 1
                )
            """, (security_user_id, location_id, society_id))

        return {
            "status": "PASS",
            "user": {
                "id": loc["id"],
                "name": f"Patrol Point: {loc['location_name']}",
                "role": "patrol_location",
                "society_id": society_id,
            },
            "message": f"Patrol Scan Logged: {loc['location_name']}",
            "gate_action": "allow",
        }
    except Exception as e:  # noqa: BLE001
        return {"status": "FAIL", "reason": f"Patrol scan error: {e!s}", "gate_action": "deny"}


def validate_concern_qr(concern_id: int, society_id: int, security_user_id: int | None = None) -> dict:
    try:
        concern = db._execute(
            "SELECT id, concern_type, status FROM concerns WHERE id = %s AND society_id = %s",
            (concern_id, society_id), fetch_one=True,
        )
        if not concern:
            return {"status": "FAIL", "reason": "Concern not found", "gate_action": "deny"}
        return {
            "status": "PASS",
            "user": {
                "id": concern_id,
                "name": f"Concern: {concern.get('concern_type', 'Unknown')} ({concern.get('status', '')})",
                "role": "concern",
                "society_id": society_id,
            },
            "message": "Valid Concern",
            "gate_action": "allow",
        }
    except Exception as e:  # noqa: BLE001
        return {"status": "FAIL", "reason": f"Concern validation error: {e!s}", "gate_action": "deny"}


def validate_receipt_qr(receipt_id: int, society_id: int, security_user_id: int | None = None) -> dict:
    try:
        receipt = db._execute(
            "SELECT id, particulars, amount, status FROM receipts WHERE id = %s AND society_id = %s",
            (receipt_id, society_id), fetch_one=True,
        )
        if not receipt:
            return {"status": "FAIL", "reason": "Receipt not found", "gate_action": "deny"}
        return {
            "status": "PASS",
            "user": {
                "id": receipt_id,
                "name": f"Receipt: {receipt.get('particulars', 'Unknown')}",
                "role": "receipt",
                "society_id": society_id,
                "amount": receipt.get("amount"),
                "status": receipt.get("status"),
            },
            "message": f"Valid Receipt — {receipt.get('status', '')}",
            "gate_action": "allow",
        }
    except Exception as e:  # noqa: BLE001
        return {"status": "FAIL", "reason": f"Receipt validation error: {e!s}", "gate_action": "deny"}


def validate_expense_qr(expense_id: int, society_id: int, security_user_id: int | None = None) -> dict:
    try:
        expense = db._execute(
            "SELECT id, particulars, amount, status FROM expenses WHERE id = %s AND society_id = %s",
            (expense_id, society_id), fetch_one=True,
        )
        if not expense:
            return {"status": "FAIL", "reason": "Expense not found", "gate_action": "deny"}
        return {
            "status": "PASS",
            "user": {
                "id": expense_id,
                "name": f"Expense: {expense.get('particulars', 'Unknown')}",
                "role": "expense",
                "society_id": society_id,
                "amount": expense.get("amount"),
                "status": expense.get("status"),
            },
            "message": f"Valid Expense — {expense.get('status', '')}",
            "gate_action": "allow",
        }
    except Exception as e:  # noqa: BLE001
        return {"status": "FAIL", "reason": f"Expense validation error: {e!s}", "gate_action": "deny"}


def validate_asset_qr(asset_id: int, society_id: int, security_user_id: int | None = None) -> dict:
    try:
        asset = db._execute(
            "SELECT id, asset_name, purchase_value, disposed FROM assets WHERE id = %s AND society_id = %s",
            (asset_id, society_id), fetch_one=True,
        )
        if not asset:
            return {"status": "FAIL", "reason": "Asset not found", "gate_action": "deny"}
        return {
            "status": "PASS",
            "user": {
                "id": asset_id,
                "name": f"Asset: {asset.get('asset_name', 'Unknown')}",
                "role": "asset",
                "society_id": society_id,
                "purchase_value": asset.get("purchase_value"),
                "disposed": asset.get("disposed"),
            },
            "message": f"Valid Asset — {'Disposed' if asset.get('disposed') else 'Active'}",
            "gate_action": "allow",
        }
    except Exception as e:  # noqa: BLE001
        return {"status": "FAIL", "reason": f"Asset validation error: {e!s}", "gate_action": "deny"}


def validate_noc_qr(noc_id: int, society_id: int, security_user_id: int | None = None) -> dict:
    """
    Verifies a printed NOC by its persisted nocs.id. status is derived here
    rather than trusted from the stored column for the 'valid'/'expired'
    cases — valid_until is the source of truth, so a NOC flips to expired
    the moment it's scanned past its date even if nothing ever wrote
    status='expired' back to the row. 'revoked' is the one status that IS
    trusted as stored, since that's only ever set by an explicit revoke
    action, never derived from a date.
    """
    try:
        noc = db._execute(
            "SELECT n.id, n.status, n.issued_date, n.valid_until, n.certificate_no, "
            "a.flat_number, u.name AS owner_name "
            "FROM nocs n "
            "JOIN apartments a ON a.id = n.apartment_id "
            "LEFT JOIN users u ON u.linked_id = a.id AND u.role = 'apartment' "
            "WHERE n.id = %s AND n.society_id = %s",
            (noc_id, society_id), fetch_one=True,
        )
        if not noc:
            return {"status": "FAIL", "reason": "NOC not found", "gate_action": "deny"}

        from app.utils import today_ist
        stored_status = noc.get("status")
        if stored_status == "revoked":
            effective_status = "revoked"
        elif noc.get("valid_until") and noc["valid_until"] < today_ist():
            effective_status = "expired"
        else:
            effective_status = "valid"

        passed = effective_status == "valid"
        return {
            "status": "PASS" if passed else "FAIL",
            "reason": None if passed else f"NOC is {effective_status}",
            "user": {
                "id": noc_id,
                "name": f"NOC {noc.get('certificate_no') or noc_id} — "
                        f"{noc.get('owner_name', 'Unknown')} (Flat {noc.get('flat_number', '')})",
                "role": "noc",
                "society_id": society_id,
                "issued_date": str(noc.get("issued_date") or ""),
                "valid_until": str(noc.get("valid_until") or ""),
            },
            "message": f"NOC is {effective_status}",
            "gate_action": "allow" if passed else "deny",
        }
    except Exception as e:  # noqa: BLE001
        return {"status": "FAIL", "reason": f"NOC validation error: {e!s}", "gate_action": "deny"}


def verify_scanned_qr(qr_data: str, society_id: int) -> dict:
    """
    Strict verification for the Re-issue tool's "scan/paste existing QR"
    path — this is deliberately STRICTER than validate_qr_code's normal
    scan-time leniency. validate_qr_code still accepts a legacy unsigned
    code for a versioned role (to not brick every pass mid-reprint-
    rollout); this function does not — an admin using this tool to say
    "here is the exact QR I'm holding" must be handed a code that is
    genuinely signed, matches the entity's CURRENT qr_version, and belongs
    to this society. Anything else (unsigned, garbled, wrong society,
    stale/superseded nonce) is rejected outright rather than falling
    through to "well, it parses". This does not check for statefulness
    (e.g. an already-consumed event ticket) since it never dispatches to
    a role-specific validator at all — it only confirms "this is a real,
    currently-valid signed QR for role_code/entity_id in this society",
    then hands off to resolve_entity_for_reissue for the human-readable
    label the same as the manual lookup path does.

    Returns {"role_code": str, "entity_id": int} on success,
    {"error": str} otherwise.
    """
    parsed = parse_qr_payload(qr_data)
    if "error" in parsed:
        return {"error": parsed["error"]}

    if parsed["society_id"] != society_id:
        return {"error": "This QR was not issued by your society."}

    role_code = parsed["role_code"]
    if role_code not in _QR_SIGNABLE_ROLES:
        return {"error": f"{role_code!r} QR codes cannot be re-issued."}

    sig = parsed.get("sig")
    qr_version = parsed.get("qr_version")
    if sig is None:
        return {"error": "This QR has no signature — it can't be confirmed as a "
                          "genuinely issued code. Use the manual lookup instead."}

    secret = _get_signing_secret(society_id)
    if not secret:
        return {"error": "This society has no Signing Secret configured yet."}

    entity_id = parsed["entity_id"]
    current_version = _current_qr_version(role_code, entity_id)
    expected_sig = _qr_sign(secret, society_id, role_code, entity_id, qr_version)
    if (
        current_version is None
        or qr_version != current_version
        or not hmac.compare_digest(sig, expected_sig)
    ):
        return {"error": "This QR is invalid or was already superseded by a previous re-issue."}

    return {"role_code": role_code, "entity_id": entity_id}


def verify_signing_secret(society_id: int, typed_secret: str) -> bool:
    """
    Step-up confirmation before the admin-only Re-issue tool may call revoke_and_reissue: the admin types the
    society's step-up password (stored only as a one-way hash; it signs nothing). Name kept for callers.
    Returns False (never raises) if the society has none yet or nothing was typed.
    """
    from app.services.signing_service import verify_stepup_password
    return verify_stepup_password(society_id, typed_secret or "")


def resolve_entity_for_reissue(role_code: str, entity_id: int, society_id: int,
                                date_of_issue=None) -> dict:
    """
    Pure, side-effect-free lookup of a display label for a QR-signable
    entity, for the admin-only "Re-issue QR" tool (Settings tab — see
    render_qr_reissue_card / qr_reissue_callbacks.py). This is NOT part of
    the scan/validate path and deliberately does not call validate_qr_code:
    several of its role branches have real side effects when a code is
    actually scanned — validate_patrol_qr logs a patrol_scans row and can
    complete a patrol_tasks row, for instance — and an admin merely looking
    an entity up while choosing what to reissue must never trigger those.

    date_of_issue (a date, or an ISO "YYYY-MM-DD" string), when given, is
    required to match the entity's own created_at date (issued_date for
    NOC) as an extra WHERE-clause filter — not a separate post-lookup
    comparison, so a right-ID-wrong-date guess gets the exact same generic
    "not found" as a wrong ID, rather than confirming the ID exists. This
    is what makes the manual path require actually knowing the entity's
    record (something visible on the printed pass or in the admin's own
    files), not just a guessable sequential id — the scan/paste path
    (verify_scanned_qr) gets its equivalent proof of legitimacy from the
    cryptographic signature instead.

    Returns {"label": str} on success, {"error": str} if the role isn't
    reissuable or no matching entity exists in this society. label is
    meant to be passed straight through as revoke_and_reissue's
    entity_label.
    """
    role_code = (role_code or "").upper().strip()
    if role_code not in _QR_SIGNABLE_ROLES:
        return {"error": f"{role_code!r} is not a re-issuable QR role"}

    date_clause = " AND created_at::date = %s" if date_of_issue else ""
    date_params = (date_of_issue,) if date_of_issue else ()
    not_found_msg = (
        "No record found matching that role, ID, and date of issue."
        if date_of_issue else "Entity not found"
    )

    try:
        if role_code == "ADM":
            row = db._execute(
                f"SELECT name FROM users WHERE id=%s AND role='admin' AND society_id=%s{date_clause}",
                (entity_id, society_id) + date_params, fetch_one=True,
            )
            return {"label": row["name"]} if row else {"error": not_found_msg}

        if role_code == "PTL":
            row = db._execute(
                f"SELECT location_name FROM patrol_locations WHERE id=%s AND society_id=%s{date_clause}",
                (entity_id, society_id) + date_params, fetch_one=True,
            )
            return {"label": row["location_name"]} if row else {"error": not_found_msg}

        if role_code in _QR_USER_ROLES:
            row = db._execute(
                f"SELECT name FROM users WHERE id=%s AND role=%s AND society_id=%s{date_clause}",
                (entity_id, _QR_USER_ROLES[role_code], society_id) + date_params, fetch_one=True,
            )
            return {"label": row["name"]} if row else {"error": not_found_msg}

        if role_code in ("APT", "VND", "SEC"):
            role_name = ROLE_CODE_MAP.get(role_code)
            row = db._execute(
                f"""SELECT u.name FROM users u
                   WHERE u.linked_id=%s AND u.role=%s AND u.society_id=%s{date_clause}""",
                (entity_id, role_name, society_id) + date_params, fetch_one=True,
            )
            return {"label": row["name"]} if row else {"error": not_found_msg}

        # CON/RPT/EXP/AST/NOC: date filter needs its own small query first
        # (NOC uses issued_date, not created_at) — the validators below are
        # still used for the label/existence check itself, unchanged.
        if date_of_issue:
            date_col = "issued_date" if role_code == "NOC" else "created_at::date"
            date_table = _QR_VERSIONED_ROLES[role_code]
            row = db._execute(
                f"SELECT 1 FROM {date_table} WHERE id=%s AND society_id=%s AND {date_col}=%s",
                (entity_id, society_id, date_of_issue), fetch_one=True,
            )
            if not row:
                return {"error": not_found_msg}

        validator = {
            "CON": validate_concern_qr,
            "RPT": validate_receipt_qr,
            "EXP": validate_expense_qr,
            "AST": validate_asset_qr,
            "NOC": validate_noc_qr,
        }[role_code]
        result = validator(entity_id, society_id)
        user = result.get("user")
        if user:
            return {"label": user.get("name", f"{role_code} {entity_id}")}
        # NOC's PASS/FAIL reflects valid/expired/revoked, not found-or-not —
        # an expired/revoked NOC still returns a user dict above, so
        # reaching here means a genuine "not found".
        return {"error": result.get("reason", "Entity not found")}
    except Exception as e:  # noqa: BLE001
        return {"error": f"Lookup error: {e!s}"}


ATTENDANCE_QR_EXPIRY_SECONDS = 60


def generate_time_qr(society_id: int):
    """
    Generate a 1-minute time-boxed attendance QR for the Security/Admin
    Settings tab. Payload: <society_id>-ATD-<epoch_seconds>.
    Epoch (not ISO) is used deliberately — parse_qr_payload() splits on
    '-', and an ISO timestamp would break that split.
    Returns (img_src_b64, payload, issued_at_epoch, expires_at_epoch) so
    the UI can drive its own 60s auto-refresh countdown.
    """
    issued_at = int(time.time())
    img_src, payload = generate_qr_code(society_id, "ATD", issued_at)
    return img_src, payload, issued_at, issued_at + ATTENDANCE_QR_EXPIRY_SECONDS


def validate_attendance_qr(issued_at: int, society_id: int, security_user_id: int | None = None) -> dict:
    """
    Validate a time-boxed ATD QR and toggle the SCANNING employee's own duty
    status (clock in if not on duty, clock out if already on duty).
    `security_user_id` must be the scanner's own users.id, taken from their
    authenticated session — not an audit-only field here. (The name predates
    the other employee roles; it is the id of whoever is clocking themselves
    in: a guard, accountant, supervisor or staff member.)

    A deactivated employee cannot clock in: attendance is for people still
    employed. Clocking OUT is always allowed, so nobody is left "on duty"
    because their account was switched off mid-shift.
    """
    from app.services import employee_attendance as ea

    now = int(time.time())
    age = now - issued_at

    if age > ATTENDANCE_QR_EXPIRY_SECONDS:
        return {"status": "FAIL", "reason": "QR expired — ask for a fresh code", "gate_action": "deny"}
    if age < -5:  # small clock-skew allowance
        return {"status": "FAIL", "reason": "QR not yet valid", "gate_action": "deny"}
    if not security_user_id:
        return {"status": "FAIL", "reason": "Attendance QR must be scanned from a logged-in employee account", "gate_action": "deny"}

    emp = ea.resolve_employee(society_id, security_user_id)
    if not emp:
        return {"status": "FAIL", "reason": "Attendance QR can only be scanned by the society's own employees", "gate_action": "deny"}

    entity_id = emp["entity_id"]  # security_staff.id for a guard, users.id otherwise — matches gate_access.entity_id

    if not emp["active"]:
        on_duty = db._execute(
            "SELECT 1 AS x FROM gate_access WHERE society_id=%s AND entity_id=%s AND role=%s AND time_out IS NULL",
            (society_id, entity_id, emp["code"]), fetch_one=True,
        )
        if not on_duty:
            return {"status": "FAIL", "reason": "This account is inactive — contact the society admin", "gate_action": "deny"}

    action = ea.toggle_duty(society_id, emp["code"], entity_id, security_user_id, method="qr")
    msg = "Clocked in" if action == "clock_in" else "Clocked out"

    return {
        "status": "PASS", "action": action,
        "user": {"id": entity_id, "role": emp["role"], "society_id": society_id},
        "message": msg, "gate_action": "allow",
    }


_PLATFORM_LABEL = {"ADT": "Auditor", "ADV": "Adviser", "MST": "Master"}


def _platform_pass(role_code: str, role: str, gate_society_id) -> dict:
    """Gate result for an auditor / adviser / master pass: always PASS.

    These passes are "0-ADT-None", "0-ADV-None" and "0-MST-None": no society, no person, nothing to look up, so there
    is nothing that could fail — no status, no duty, no dues. parse_qr_payload has already insisted on the exact
    shape. There is deliberately no database access here.

    The pass is unsigned, so anyone who knows the three-part text can present it. That is the specified behaviour;
    a signature would need a platform-level key because there is no society key to use (society 0).
    """
    label = _PLATFORM_LABEL[role_code]
    return {
        "status": "PASS",
        "user": {
            "id": None,
            "name": label,
            "role": role,
            "society_id": gate_society_id or 0,
            "flat_number": "",
        },
        "message": f"{label} access granted",
        "gate_action": "allow",
    }


def validate_qr_code(qr_data: str, society_id: int | None = None, security_user_id: int | None = None, lat: float | None = None, lon: float | None = None, mode: str = "entry") -> dict:
    """
    Server-side validation with standard hyphenated format (<society_id>-<ROLE_CODE>-<entity_id>).
    Dispatches to role-specific validators.
    """
    try:
        parsed = parse_qr_payload(qr_data)
        if "error" in parsed:
            return {"status": "FAIL", "reason": parsed["error"], "gate_action": "deny"}

        qr_society_id = parsed["society_id"]
        role = parsed["role"]
        entity_id = parsed["entity_id"]

        # Auditor / adviser / master: society 0, no entity, always PASS. Checked BEFORE the society test below,
        # because these passes belong to no society and so must be accepted at every society's gate.
        if parsed["role_code"] in ALWAYS_PASS_CODES:
            return _platform_pass(parsed["role_code"], role, society_id)

        if society_id and qr_society_id != society_id:
            return {"status": "FAIL", "reason": "QR not valid for this society", "gate_action": "deny"}

        role_code = parsed["role_code"]
        secret = _get_signing_secret(qr_society_id) if role_code in _QR_SIGNABLE_ROLES else None
        if secret:
            qr_version = parsed.get("qr_version")
            sig = parsed.get("sig")
            if sig is not None:
                # Signed code presented — verify the tag AND that its
                # version matches the entity's CURRENT version. The version
                # check is what makes revocation actually work: bumping
                # qr_version invalidates every code signed against the old
                # version, even though the signature itself would still be
                # mathematically correct for that old version.
                current_version = _current_qr_version(role_code, entity_id)
                expected_sig = _qr_sign(secret, qr_society_id, role_code, entity_id, qr_version)
                if (
                    current_version is None
                    or qr_version != current_version
                    or not hmac.compare_digest(sig, expected_sig)
                ):
                    return {"status": "FAIL", "reason": "Invalid or revoked QR code", "gate_action": "deny"}
            elif role_code in _QR_USER_ROLES or role_code == "VST":
                # Accountant / supervisor / staff passes are new: no unsigned ones were ever printed, so there is
                # no transition window to honour. Without this a typed "<society>-ACC-<id>" would skip signing
                # altogether and only need a guessable users.id.
                return {"status": "FAIL", "reason": "This pass is not signed — ask the admin to reissue it",
                        "gate_action": "deny"}
            # else: legacy unsigned code for a versioned role — accepted
            # during the reprint transition window. Once every existing
            # apartment/vendor/security pass has been reprinted with a
            # signature, reject here too instead of falling through.

        # Dispatch specialized roles
        if role == "event_ticket":
            return validate_event_ticket_qr(entity_id, qr_society_id, security_user_id)
        elif role == "visitor":
            return validate_visitor_qr(entity_id, qr_society_id, security_user_id, mode=mode)
        elif role == "patrol_location":
            return validate_patrol_qr(entity_id, qr_society_id, security_user_id, lat=lat, lon=lon, mode=mode)
        elif role == "attendance_entry":
            # entity_id here is the epoch issued_at, not a row id
            return validate_attendance_qr(entity_id, qr_society_id, security_user_id)

        elif role == "concern":
            return validate_concern_qr(entity_id, qr_society_id, security_user_id)
        elif role == "receipt":
            return validate_receipt_qr(entity_id, qr_society_id, security_user_id)
        elif role == "expense":
            return validate_expense_qr(entity_id, qr_society_id, security_user_id)
        elif role == "asset":
            return validate_asset_qr(entity_id, qr_society_id, security_user_id)
        elif role == "noc":
            return validate_noc_qr(entity_id, qr_society_id, security_user_id)

        if role == "apartment":
            user_row = db._execute(
                """SELECT u.id, u.name, u.email, u.role, u.society_id, u.linked_id
                   FROM users u
                   WHERE u.linked_id = %s AND u.role = 'apartment' AND u.society_id = %s""",
                (entity_id, qr_society_id),
                fetch_one=True,
            )
        elif role == "vendor":
            user_row = db._execute(
                """SELECT u.id, u.name, u.email, u.role, u.society_id, u.linked_id
                   FROM users u
                   WHERE u.linked_id = %s AND u.role = 'vendor' AND u.society_id = %s""",
                (entity_id, qr_society_id),
                fetch_one=True,
            )
        elif role == "security":
            user_row = db._execute(
                """SELECT u.id, u.name, u.email, u.role, u.society_id, u.linked_id
                   FROM users u
                   WHERE u.linked_id = %s AND u.role = 'security' AND u.society_id = %s""",
                (entity_id, qr_society_id),
                fetch_one=True,
            )
        elif role == "admin":
            # NOTE (fixed 2026-08): previously WHERE u.id = %s AND
            # u.society_id = %s only — no re-check of CURRENT u.role. A
            # user demoted from admin (term ended, re-election) kept a
            # working "Admin access granted" gate pass indefinitely, since
            # nothing here noticed the role had changed back. Apartment/
            # vendor/security never had this gap — they already re-check
            # their own role every scan. Adding AND u.role = 'admin' makes
            # ADM self-correct on role change the same way, with no
            # explicit reissue/revocation step needed for this case.
            #
            # master intentionally has NO branch here — it's a platform-
            # level onboarding role with no society_id of its own (see
            # auth_service.py) and nothing gate-relevant to represent.
            user_row = db._execute(
                """SELECT u.id, u.name, u.email, u.role, u.society_id, u.linked_id
                   FROM users u
                   WHERE u.id = %s AND u.role = 'admin' AND u.society_id = %s""",
                (entity_id, qr_society_id),
                fetch_one=True,
            )
        elif role in _QR_TEAM_ROLE_NAMES:
            # Accountant / supervisor / staff. The role is part of the lookup, so an "ACC" code pointing at some
            # other kind of login finds nothing. users.active is NOT filtered here: an inactive employee must
            # reach fn_evaluate_gate_pass and be refused with the reason, not vanish as "User not found".
            user_row = db._execute(
                """SELECT u.id, u.name, u.email, u.role, u.society_id, u.linked_id
                   FROM users u
                   WHERE u.id = %s AND u.role = %s AND u.society_id = %s""",
                (entity_id, role, qr_society_id),
                fetch_one=True,
            )
        else:
            user_row = None

        if not user_row:
            return {"status": "FAIL", "reason": "User not found", "gate_action": "deny"}

        # A team login's gate id is its own users.id (gate_access.entity_id); every other person role resolves
        # through linked_id to its own table.
        is_team_login = role in _QR_TEAM_ROLE_NAMES

        base_user = {
            "id": user_row["id"] if is_team_login else (user_row["linked_id"] or user_row["id"]),
            "name": user_row.get("name", role.title()),
            "email": user_row.get("email"),
            "role": user_row["role"],
            "society_id": user_row["society_id"],
            "flat_number": "",
        }

        if role == "admin":
            return {
                "status": "PASS",
                "user": base_user,
                "message": "Admin access granted",
                "gate_action": "allow",
            }

        gate_entity_id = user_row["id"] if is_team_login else (user_row.get("linked_id") or user_row["id"])
        if role == "apartment":
            flat = db._execute(
                "SELECT flat_number FROM apartments WHERE id = %s",
                (gate_entity_id,), fetch_one=True,
            )
            base_user["flat_number"] = (flat or {}).get("flat_number", "")

        from app.dash_apps.drilldown.loaders import evaluate_gate_pass

        result = evaluate_gate_pass(role, gate_entity_id)
        if not result:
            return {"status": "FAIL", "reason": "Gate evaluation error",
                     "user": base_user, "gate_action": "deny"}

        if result.get("passed"):
            return {
                "status": "PASS",
                "user": base_user,
                "message": result.get("reason", "Access granted"),
                "gate_action": "allow",
            }
        else:
            # Check society gate_logic for override
            gate_logic_row = db._execute("SELECT gate_logic FROM societies WHERE id = %s", (qr_society_id,), fetch_one=True)
            gate_logic = (gate_logic_row or {}).get("gate_logic", "both")
            
            if (gate_logic == "entry" and mode == "exit") or (gate_logic == "exit" and mode == "entry"):
                return {
                    "status": "PASS",
                    "user": base_user,
                    "message": f"{result.get('reason', 'Access granted')} (Allowed by gate logic)",
                    "gate_action": "allow",
                }

            return {
                "status": "FAIL",
                "reason": result.get("reason", "Access denied"),
                "user": base_user,
                "gate_action": "deny",
            }

    except ValueError as e:
        return {"status": "FAIL", "reason": f"Parse error: {e!s}", "gate_action": "deny"}
    except Exception as e:  # noqa: BLE001
        print(f"QR validation error: {e}")
        import traceback
        traceback.print_exc()
        return {"status": "FAIL", "reason": f"System error: {str(e)[:50]}", "gate_action": "deny"}

