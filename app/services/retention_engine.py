import logging
from datetime import timedelta

logger = logging.getLogger(__name__)

# Map each retention_rules.record_class to (table_name, date_column).
# Only tables owned by a society (society_id column) are eligible.
_RECORD_CLASS_MAP: dict[str, tuple[str, str]] = {
    "consent_records":      ("consent_records", "consented_at"),
    "export_log":           ("export_log", "created_at"),
    "breach_register":      ("breach_register", "discovered_at"),
    "rights_requests":      ("rights_requests", "created_at"),
    "privacy_notices":      ("privacy_notices", "created_at"),
    "audit_events":         ("audit_events", "created_at"),
}


class _SweepResult:
    __slots__ = ("too_old", "total_eligible")

    def __init__(self):
        self.too_old: list[dict] = []
        self.total_eligible: int = 0


def _table_exists(db, table: str) -> bool:
    try:
        row = db._execute(
            "SELECT to_regclass(%s) AS tg", (table,), fetch_one=True
        )
        return bool(row and row.get("tg"))
    except Exception:  # noqa: BLE001
        return False


def _counts_and_rows(db, sid: int, table: str, date_col: str, cutoff) -> tuple[list[dict], int]:
    """Return (list of too-old row dicts, total eligible count) for one table."""
    if not _table_exists(db, table):
        return [], 0
    try:
        rows = db._execute(
            f"SELECT id, {date_col} FROM {table} WHERE society_id=%s AND {date_col} < %s ORDER BY {date_col} LIMIT 500",
            (sid, cutoff), fetch_all=True,
        ) or []
    except Exception:  # noqa: BLE001
        logger.exception("retention sweep query failed for %s", table)
        return [], 0
    try:
        cnt = db._execute(
            f"SELECT COUNT(*) AS c FROM {table} WHERE society_id=%s AND {date_col} < %s",
            (sid, cutoff), fetch_one=True,
        )
        total = int(cnt["c"]) if cnt else 0
    except Exception:  # noqa: BLE001
        total = len(rows)
    return rows, total


def _hold_checks(db, sid: int, hold_for_disputes: bool, hold_for_audits: bool) -> bool:
    """Return True if any hold blocks purging for this society."""
    if hold_for_disputes:
        try:
            row = db._execute(
                "SELECT COUNT(*) AS c FROM receivable_disputes WHERE society_id=%s AND status='open'",
                (sid,), fetch_one=True,
            )
            if row and row["c"] > 0:
                return True
        except Exception:  # noqa: BLE001
            pass
    if hold_for_audits:
        # audit_check_runs only has pass/finding/info/error/skipped (never "open"), so it cannot signal a pending
        # audit. Fail safe instead: hold while an auditor is appointed for the current or a later financial year.
        try:
            from app.utils import today_ist
            t = today_ist()
            fy = t.year if t.month >= 4 else t.year - 1
            row = db._execute(
                "SELECT COUNT(*) AS c FROM auditor_appointments WHERE society_id=%s AND financial_year_to >= %s",
                (sid, fy), fetch_one=True,
            )
            if row and row["c"] > 0:
                return True
        except Exception:  # noqa: BLE001
            return True  # cannot prove there is no audit: do not report records as purgeable
    return False


def sweep_all_societies():
    """Run the retention sweep across all societies.

    Returns a dict keyed by (society_id, record_class) with a result object
    exposing .too_old (list of row dicts) and .total_eligible (int).
    Purge/deletion is intentionally NOT performed here — the scheduler only
    reports. A separate step (or the society's adviser) decides what to purge.
    """
    from database.db_manager import db
    results: dict = {}
    try:
        societies = db._execute("SELECT id FROM societies", fetch_all=True) or []
    except Exception:  # noqa: BLE001
        return results
    from app.utils import today_ist
    today = today_ist()
    for s in societies:
        sid = s["id"]
        try:
            rules = db._execute("SELECT * FROM retention_rules WHERE society_id=%s", (sid,), fetch_all=True) or []
        except Exception:  # noqa: BLE001
            rules = []
        for r in rules:
            key = (sid, r.get("record_class"))
            mapping = _RECORD_CLASS_MAP.get(r.get("record_class"))
            result = _SweepResult()
            if mapping:
                table, date_col = mapping
                retention_years = int(r.get("default_retention_years") or 5)
                cutoff = today - timedelta(days=365 * retention_years)
                hold = _hold_checks(
                    db, sid,
                    bool(r.get("hold_for_disputes", True)),
                    bool(r.get("hold_for_audits", True)),
                )
                if not hold:
                    rows, total = _counts_and_rows(db, sid, table, date_col, cutoff)
                    result.too_old = rows
                    result.total_eligible = total
            results[key] = result
    return results
