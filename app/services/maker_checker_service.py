# app/services/maker_checker_service.py
"""
Maker / checker, wired. app/security/maker_checker.py is the SPECIFICATION (pure, unit-tested); the database enforces it
(fn_mc_* in database/estatehub.sql: fn_verify_expense and fn_receipt_verifier_error ask it, and a trigger refuses to cancel
a receipt or expense except through an approved reversal request). This module is the Python door to both:

  * who_may_check()      - for the screens: "Accountant or Core" for this maker and activity (from the pure table);
  * check()              - ask the DATABASE whether a checker may verify what a maker made (authoritative);
  * reversal_gate()      - the one way to reverse a receipt or expense: records the request, takes a checker's signature,
                           and says when the cancelling UPDATE may run;
  * reject_reversal()    - a checker refuses a request, with a reason;
  * declare_absence()    - a Core officer declares an absence so the deputy may stand in (VP for President, JS for Secretary);
  * open_reversals()     - pending requests, oldest first, with the stale ones marked.

Nothing here applies until a Core office is seated (fn_mc_enforced): the onboarding admin works under the older rules.
The society and the acting user always come from the caller's server-side session, never from a browser value.
"""
from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal

from app.security import maker_checker as mc
from app.security.maker_checker import Actor

_ENTITIES = {"receipts": mc.RECEIPT, "expenses": mc.EXPENSE}
_FUNCTION_OF_ROLE = {"apartment": mc.OWNER, "security": mc.SECURITY, "accountant": mc.ACCOUNTANT,
                     "supervisor": mc.SUPERVISOR, "staff": mc.STAFF, "vendor": mc.VENDOR}
LABEL = {mc.ACCOUNTANT: "Accountant", mc.SUPERVISOR: "Supervisor", mc.TREASURER: "Treasurer", mc.SECRETARY: "Secretary",
         mc.CORE: "Core (President, Secretary or Treasurer)", mc.PRESIDENT: "President", mc.VICE_PRESIDENT: "Vice President",
         mc.JOINT_SECRETARY: "Joint Secretary"}


def _db(db=None):
    if db is not None:
        return db
    from database.db_manager import db as _d
    return _d


def _rows(sql, params=None, db=None) -> list[dict]:
    return _db(db)._execute(sql, params, fetch_all=True) or []


def _row(sql, params=None, db=None) -> dict | None:
    return _db(db)._execute(sql, params, fetch_one=True)


def enforced(society_id: int, db=None) -> bool:
    """True once a Core office (President / Secretary / Treasurer) is seated."""
    return bool((_row("SELECT fn_mc_enforced(%s) AS e", (society_id,), db) or {}).get("e"))


def policy_for(society_id: int, db=None) -> mc.Policy:
    r = _row("SELECT threshold, min_signers FROM expense_approval_policy WHERE society_id=%s", (society_id,), db)
    return mc.Policy(Decimal(str(r["threshold"])), int(r["min_signers"])) if r else mc.Policy()


def actor_for(society_id: int, user_id: int | None, *, acting_as: str | None = None, db=None) -> Actor:
    """The pure-policy Actor for a login. `acting_as` 'owner' = the Owner portal (a committee member paying their own
    dues is an owner, not the office); anything else = the login's own role. No user = the System.
    Mirrors fn_mc_maker_class / fn_mc_effective_offices, and test_maker_checker_sql_live.py keeps them equal."""
    if user_id is None:
        return Actor(None, mc.SYSTEM, frozenset())
    u = _row("SELECT role, linked_id, is_master_admin FROM users WHERE id=%s AND society_id=%s", (user_id, society_id), db)
    if not u:
        return Actor(user_id, "other", frozenset())
    offices = frozenset(r["office_code"] for r in _rows(
        "SELECT office_code FROM committee_offices WHERE society_id=%s AND user_id=%s AND status='active' "
        "AND term_start <= CURRENT_DATE AND (term_end IS NULL OR term_end >= CURRENT_DATE)", (society_id, user_id), db))
    apt = (_row("SELECT fn_mc_user_apartment(%s,%s) AS a", (society_id, user_id), db) or {}).get("a")
    admin_login = u["role"] == "admin" and u["linked_id"] is None and not u["is_master_admin"] and not offices
    function = _FUNCTION_OF_ROLE.get(u["role"])
    if acting_as == "owner" and u["role"] in ("apartment", "admin"):
        function = mc.OWNER
    elif function is None and u["role"] == "admin":
        president = bool((_row("SELECT 1 AS x FROM committee_offices WHERE society_id=%s AND office_code='president' "
                               "AND status='active' AND term_start <= CURRENT_DATE "
                               "AND (term_end IS NULL OR term_end >= CURRENT_DATE)", (society_id,), db)))
        core_seat = bool(offices & mc.CORE_OFFICES) or (admin_login and president)
        function = None if core_seat else mc.OWNER            # a committee member without a Core seat acts as an owner
    elif function is None:
        function = "other"                                    # auditor / adviser / unknown: the table has no row
    return Actor(user_id, function, offices, society_admin=admin_login, apartment_id=apt)


def who_may_check(domain: str, activity: str, action: str, maker: Actor, *, amount=None, society_id=None, db=None) -> str:
    """'Accountant or Core (President, Secretary or Treasurer)' - for a pending-approval screen."""
    pol = policy_for(society_id, db) if society_id is not None and amount is not None else None
    rule = mc.effective_rule(domain, activity, action, maker, amount, pol)
    if rule is None:
        return "nobody (the maker/checker table has no row for this maker)"
    if rule.signees == 0:
        return "nobody (no checker is needed)"
    names = " or ".join(LABEL.get(c, c) for c in sorted(rule.checkers))
    return names + (f", {rule.signees} different Core seats" if rule.signees > 1 else "")


def check(society_id: int, maker_id: int | None, checker_id: int, domain: str, activity: str, action: str, *,
          amount=None, subject_apartment_id: int | None = None, db=None) -> tuple[bool, str]:
    """May `checker_id` verify what `maker_id` made? Answered by the DATABASE (fn_mc_check_error)."""
    r = _row("SELECT fn_mc_check_error(%s,%s,%s,%s,%s,%s,%s,%s) AS e",
             (society_id, maker_id, checker_id, domain, activity, action, amount, subject_apartment_id), db)
    err = (r or {}).get("e")
    return (err is None), (err or "")


def reversal_gate(entity_plural: str, pk: int, society_id: int, actor_id: int | None, reason: str | None, *,
                  acting_as: str | None = None, db=None) -> tuple[bool, str]:
    """(proceed, message). proceed is True when the cancelling UPDATE may run now:
      * no Core office seated yet (older rules);
      * the table says this maker's reversal needs no checker; or
      * the actor is a checker whose signature completes the table's requirement.
    Otherwise a reversal request is recorded (or the checker's signature added) and the message says what is still needed."""
    if entity_plural not in _ENTITIES:
        return True, ""
    if actor_id is None:
        return False, "No logged-in user for this reversal"
    r = _row("SELECT proceed, msg, request_id FROM fn_mc_reversal_gate(%s,%s,%s,%s,%s,%s)",
             (society_id, entity_plural, int(pk), int(actor_id), reason,
              "owner" if acting_as == "owner" else None), db)
    if not r:
        return False, "The reversal could not be checked"
    return bool(r["proceed"]), (r["msg"] or "")


def reject_reversal(society_id: int, request_id: int, actor_id: int, note: str, db=None) -> tuple[bool, str]:
    err = (_row("SELECT fn_mc_reversal_reject(%s,%s,%s,%s) AS e", (society_id, request_id, actor_id, note), db) or {}).get("e")
    return (err is None), (err or "Reversal request refused")


def declare_absence(society_id: int, actor_id: int, office_code: str, start: date, end: date | None, reason: str,
                    resolution_ref: str | None = None, db=None) -> tuple[bool, str]:
    """A Core officer (or the admin login, which is the President) declares an office-bearer absent so the deputy
    may stand in. The absent person cannot sign for themselves meanwhile - they are 'absent'."""
    if office_code not in mc.ALL_OFFICES:
        return False, "Unknown office"
    if len((reason or "").strip()) < 5:
        return False, "Give a reason for the absence"
    if end is not None and end < start:
        return False, "The end date is before the start date"
    me = actor_for(society_id, actor_id, db=db)
    if not (me.society_admin or me.offices & mc.CORE_OFFICES):
        return False, "Only the President, Secretary, Treasurer or the admin login can declare an absence"
    _db(db)._execute(
        "INSERT INTO committee_absences (society_id, office_code, start_date, end_date, reason, resolution_ref, declared_by) "
        "VALUES (%s,%s,%s,%s,%s,%s,%s)", (society_id, office_code, start, end, reason.strip(), resolution_ref, actor_id))
    return True, "Absence recorded"


def open_reversals(society_id: int, now: datetime | None = None, db=None) -> list[dict]:
    """Pending reversal requests, oldest first; each carries `stale` (waiting longer than mc.STALE_DAYS)."""
    now = now or datetime.now()
    out = []
    for r in _rows("SELECT id, resource_type, resource_id, kind, reason, amount, maker_class, requested_by, requested_at "
                   "FROM mc_reversal_requests WHERE society_id=%s AND status='pending' ORDER BY requested_at", (society_id,), db):
        r = dict(r)
        r["stale"] = mc.is_stale(r["requested_at"], now)
        out.append(r)
    return out
