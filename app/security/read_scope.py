"""Which drill-down entities each employee role may READ (and export).

renderers._PORTAL_PERMS only decides which action buttons a role sees. Without this module nothing stopped a
staff, supervisor, accountant or auditor session from rendering, or exporting, any entity by naming its card.

Rules
  * Supervisor and staff are closed lists (allow-list, default deny): they have a narrow job.
  * Accountant and auditor read the books, so they get an open list with the operational and personal-data
    entities they have no duty for removed (deny-list).
  * Every other role (admin, master, apartment, vendor, security, adviser) is unchanged here: they are scoped by
    their own filters and permissions elsewhere.
  * Exports are redacted for every role in REDACTED_EXPORT_ROLES, so a new employee role is not forgotten.
"""
from __future__ import annotations

_STAFF_READ = frozenset({"concerns", "events", "event_ticket_items", "event_tickets", "channels"})

_SUPERVISOR_READ = frozenset({
    "security", "security_roster", "gate_logs", "visitors", "patrol_locations",
    "concerns", "events", "event_ticket_items", "event_tickets", "channels", "apartments", "vendors",
})

READ_ALLOW = {
    "staff": _STAFF_READ,
    "supervisor": _SUPERVISOR_READ,
}

_NON_BOOKS = frozenset({
    "gate_logs", "visitors", "patrol_locations", "security_roster", "event_ticket_items", "event_tickets", "polls", "channels",
})

READ_DENY = {
    "accountant": _NON_BOOKS,
    "auditor": _NON_BOOKS | {"security"},
}

# Roles whose exports (and the export_log watermark) carry contact fields redacted.
REDACTED_EXPORT_ROLES = frozenset({"auditor", "adviser", "accountant", "supervisor", "staff"})
REDACTED_COLUMNS = ("owner_name", "name", "holder_name", "contact_name", "email", "mobile", "phone")

_ENTITY_PREFIXES = ("list_", "profile_", "form_")


def may_read_entity(role: str | None, entity: str | None) -> bool:
    """True when `role` may read the list/profile of plural entity `entity`."""
    if role in READ_ALLOW:
        return bool(entity) and entity in READ_ALLOW[role]
    if role in READ_DENY:
        return entity not in READ_DENY[role]
    return True


def may_open_card(role: str | None, card_id: str | None, to_plural=lambda s: s + "s") -> bool:
    """Gate for a drill-down card id such as list_receipts, profile_receipt or form_expense.

    Closed-list roles are denied any entity card not on their list, including the non-entity form cards
    (financial statements, closing report, fund management). Other card ids (dashboards, KPIs) pass."""
    if role not in READ_ALLOW and role not in READ_DENY:
        return True
    cid = card_id or ""
    for prefix in _ENTITY_PREFIXES:
        if cid.startswith(prefix):
            tail = cid[len(prefix):]
            entity = tail if prefix == "list_" else to_plural(tail)
            return may_read_entity(role, entity)
    return True


def redact_export(df, role: str | None):
    """Blank contact fields in an export DataFrame for roles in REDACTED_EXPORT_ROLES. Returns df."""
    if role in REDACTED_EXPORT_ROLES:
        for col in REDACTED_COLUMNS:
            if col in df.columns:
                df[col] = "REDACTED"
    return df
