"""Correcting journals: the Treasurer prepares, another Core member approves (rules live in the database: fn_cj_*).

This module is the Python door: who may do what (for the screens), the lists, and the three actions. The database
decides and refuses; a refusal comes back as CorrectionRefused carrying the database's own plain sentence. The society
and the acting user always come from the caller's server-side session, never from a browser value. Approving and
rejecting re-ask for the person's own login password, the same step-up the other approvals use.
"""
from __future__ import annotations

from decimal import Decimal, InvalidOperation


class CorrectionRefused(Exception):
    """A rule said no; str(exc) is a sentence for the screen."""


def _db(db=None):
    if db is not None:
        return db
    from database.db_manager import db as _d
    return _d


def _say(exc: Exception) -> str:
    """The database's RAISE EXCEPTION sentence, without the driver's CONTEXT / LINE noise."""
    text = str(exc).strip().splitlines()[0] if str(exc).strip() else "The journal was refused."
    return text.replace("ERROR:", "").strip()


def offices(society_id: int, user_id: int | None, db=None) -> list[str]:
    if not user_id:
        return []
    r = _db(db)._execute("SELECT fn_cj_core_offices(%s,%s) AS o", (society_id, user_id), fetch_one=True) or {}
    return list(r.get("o") or [])


def may_prepare(society_id: int, user_id: int | None, db=None) -> bool:
    return "treasurer" in offices(society_id, user_id, db)


def may_decide(society_id: int, user_id: int | None, db=None) -> bool:
    return bool(offices(society_id, user_id, db))


def may_view(society_id: int, user_id: int | None, db=None) -> bool:
    return may_decide(society_id, user_id, db)


def pending(society_id: int, db=None) -> list[dict]:
    rows = _db(db)._execute(
        """SELECT q.id, q.kind, q.trx_date, q.reason, q.reference, q.prepared_at, q.prepared_by, u.name AS prepared_by_name,
                  (SELECT COALESCE(SUM(l.amount), 0) FROM correcting_journal_lines l WHERE l.cj_id = q.id AND l.entry_side = 'Dr') AS total
             FROM correcting_journals q LEFT JOIN users u ON u.id = q.prepared_by
            WHERE q.society_id = %s AND q.status = 'pending' ORDER BY q.prepared_at, q.id""", (society_id,), fetch_all=True) or []
    for r in rows:
        r["lines"] = lines(r["id"], society_id, db)
    return rows


def recent(society_id: int, limit: int = 10, db=None) -> list[dict]:
    return _db(db)._execute(
        """SELECT q.id, q.kind, q.status, q.trx_date, q.reason, q.decision_note, q.decided_at, q.journal_id,
                  (SELECT COALESCE(SUM(l.amount), 0) FROM correcting_journal_lines l WHERE l.cj_id = q.id AND l.entry_side = 'Dr') AS total,
                  m.name AS prepared_by_name, d.name AS decided_by_name
             FROM correcting_journals q LEFT JOIN users m ON m.id = q.prepared_by LEFT JOIN users d ON d.id = q.decided_by
            WHERE q.society_id = %s AND q.status <> 'pending' ORDER BY q.decided_at DESC NULLS LAST, q.id DESC LIMIT %s""",
        (society_id, int(limit)), fetch_all=True) or []


def lines(cj_id: int, society_id: int, db=None) -> list[dict]:
    return _db(db)._execute(
        """SELECT l.line_no, l.entry_side, l.amount, l.entity_id, a.name AS account_name, ap.flat_number
             FROM correcting_journal_lines l
             JOIN correcting_journals q ON q.id = l.cj_id AND q.society_id = %s
             LEFT JOIN accounts a ON a.id = l.acc_id AND a.society_id = q.society_id
             LEFT JOIN apartments ap ON ap.id = l.entity_id AND ap.society_id = q.society_id
            WHERE l.cj_id = %s ORDER BY l.line_no""", (society_id, cj_id), fetch_all=True) or []


def account_options(society_id: int, db=None) -> list[dict]:
    """Postable accounts for the picker: active leaf accounts, never Bank or Cash."""
    rows = _db(db)._execute(
        """SELECT a.id, a.name FROM accounts a
            WHERE a.society_id = %s AND a.is_active
              AND NOT EXISTS (SELECT 1 FROM accounts c WHERE c.parent_account_id = a.id AND c.society_id = a.society_id)
              AND NOT fn_is_cash_or_bank_account(a.society_id, a.id)
            ORDER BY a.name""", (society_id,), fetch_all=True) or []
    return [{"value": r["id"], "label": f"{r['name']} ({r['id']})"} for r in rows]


def flat_options(society_id: int, db=None) -> list[dict]:
    rows = _db(db)._execute("SELECT id, flat_number, owner_name FROM apartments WHERE society_id=%s ORDER BY flat_number",
                            (society_id,), fetch_all=True) or []
    return [{"value": r["id"], "label": f"{r['flat_number']} - {r.get('owner_name') or ''}".strip(" -")} for r in rows]


def advance_gap(society_id: int, db=None) -> list[dict]:
    return _db(db)._execute(
        """SELECT g.entity_id, ap.flat_number, g.amount FROM fn_cj_advance_credit_gap(%s) g
             LEFT JOIN apartments ap ON ap.id = g.entity_id AND ap.society_id = %s ORDER BY ap.flat_number""",
        (society_id, society_id), fetch_all=True) or []


def _amount(v) -> Decimal | None:
    if v in (None, ""):
        return None
    try:
        d = Decimal(str(v).replace(",", "").strip())
    except InvalidOperation as exc:
        raise CorrectionRefused(f"'{v}' is not an amount.") from exc
    return d.quantize(Decimal("0.01"))


def prepare(society_id: int, user_id: int, date, reason: str, reference: str | None, raw_lines: list[dict], db=None) -> int:
    """raw_lines: [{"side","acc_id","amount","entity_id"}]; rows without an amount are skipped (blank form rows)."""
    import json
    clean = []
    for ln in raw_lines:
        amt = _amount(ln.get("amount"))
        if amt is None:
            continue
        clean.append({"acc_id": ln.get("acc_id"), "side": ln.get("side"), "amount": str(amt), "entity_id": ln.get("entity_id")})
    try:
        r = _db(db)._execute("SELECT fn_cj_prepare(%s,%s,%s,%s,%s,%s::jsonb) AS id",
                             (society_id, user_id, date, reason or "", reference or "", json.dumps(clean)), fetch_one=True)
    except Exception as exc:  # noqa: BLE001
        raise CorrectionRefused(_say(exc)) from exc
    return r["id"]


def prepare_advance_credit_fix(society_id: int, user_id: int, db=None) -> int:
    try:
        return _db(db)._execute("SELECT fn_cj_prepare_advance_credit_fix(%s,%s) AS id", (society_id, user_id), fetch_one=True)["id"]
    except Exception as exc:  # noqa: BLE001
        raise CorrectionRefused(_say(exc)) from exc


def decide(society_id: int, cj_id: int, user_id: int, approve: bool, password: str, note: str | None = None, db=None) -> int | None:
    """Approve (posts, returns the ledger journal id) or reject. The person confirms with their own password first."""
    from app.services.auth_service import verify_password_with_lockout
    ok, msg = verify_password_with_lockout(user_id, password or "")
    if not ok:
        raise CorrectionRefused(msg or "The password did not match.")
    try:
        r = _db(db)._execute("SELECT fn_cj_decide(%s,%s,%s,%s,%s) AS j", (society_id, cj_id, user_id, bool(approve), note or ""),
                             fetch_one=True)
    except Exception as exc:  # noqa: BLE001
        raise CorrectionRefused(_say(exc)) from exc
    return (r or {}).get("j")
