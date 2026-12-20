# app/security/authorization.py
"""
Action-level authorization core (RWA3.md §3, PR 3).

`@require_session` answers "is someone logged in?". This module answers
"may THIS server-verified principal perform THIS action on THIS resource?".

Design rules (RWA3 §3.3)
------------------------
1. Deny by default: unknown action / resource type / role, missing identity or
   tenant, expired or revoked assignment, assignment-lookup failure -> deny.
2. Tenant is derived, never selected: a society principal can only act inside
   its own society; platform operators have NO society-data access.
3. Scope is action-specific: self-scoped actions need an ownership attribute
   that matches the principal's server-resolved linked identity.
4. Preparation, approval, posting, reversal and reconciliation are distinct
   capabilities, and a maker may not approve/post/reverse their own item.
5. No wildcards: every capability is named and checked against CAPABILITIES.

The module is PURE (no DB, no Flask) apart from `load_assignments`, which is
the one DB touch and fails closed. Nothing here trusts browser stores: build
the Principal from the Flask-Login user + DB rows, never from `auth-store`.
This is the policy decision point only — wiring it into callbacks/services is
the per-portal work of PR 4+. It complements (does not replace) the
DB-grant engine in `app/security/policy.py`.
"""
from __future__ import annotations

import logging
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

from app.utils import as_ist, now_ist

log = logging.getLogger(__name__)

POLICY_VERSION = "2026-10-04.1"


# ── capability vocabulary (RWA3 §3.2) ────────────────────────────────────────
class Cap:
    ROLES_MANAGE            = "roles.manage"
    RESIDENT_SELF_VIEW      = "resident.self.view"
    RESIDENT_SELF_UPDATE    = "resident.self.update"
    FINANCE_SELF_VIEW       = "finance.self.view"
    CONCERN_CREATE          = "concern.create"
    CONCERN_TRIAGE          = "concern.triage"
    CONCERN_ASSIGN          = "concern.assign"
    CONCERN_BID_SUBMIT      = "concern.bid.submit"
    POLL_MANAGE             = "poll.manage"
    POLL_VOTE               = "poll.vote"
    CHANNEL_MANAGE          = "channel.manage"
    CHANNEL_SUBSCRIBE       = "channel.subscribe"
    ENROLLMENT_VALIDATE     = "enrollment.validate"
    ENROLLMENT_COMMIT       = "enrollment.commit"
    GATE_VISITOR_PROCESS    = "gate.visitor.process"
    VISITOR_REGISTER        = "visitor.register"
    EVENT_MANAGE            = "event.manage"
    EVENT_TICKET_PURCHASE   = "event.ticket.purchase"
    NOTIFICATION_SELF_READ  = "notification.self.read"
    VENDOR_SELF_VIEW        = "vendor.self.view"
    VENDOR_SELF_UPDATE      = "vendor.self.update"
    FINANCE_RECEIPT_PREPARE = "finance.receipt.prepare"
    FINANCE_PAYMENT_PREPARE = "finance.payment.prepare"
    FINANCE_PAYMENT_APPROVE = "finance.payment.approve"
    FINANCE_POST            = "finance.post"
    FINANCE_REVERSE         = "finance.reverse"
    FINANCE_RECONCILE       = "finance.reconcile"
    # Locking a financial year is irreversible, so it is its own power and is held by the Treasurer ALONE:
    # not the admin / secretary (no finance powers), not the accountant (the maker).
    FINANCE_PERIOD_CLOSE    = "finance.period.close"
    # Year-end close (statutory reserve appropriation, ENIP P1.4). Posts to the ledger and cannot be repeated, so it is
    # its own power, held by the Treasurer (the checker) ALONE. The society admin does NOT hold it: maker-checker keeps
    # finance approval away from the admin.
    FINANCE_YEAR_CLOSE      = "finance.year.close"
    REPORT_EXPORT           = "report.export"
    # Editing and confirming the society's TDS / GST rates. Held by the CA (accountant login) and the Treasurer.
    # The Secretary holds it ONLY while no Treasurer is seated (checked in app/services/tax_rate_service.py, because
    # that depends on committee_offices, not on a role). The Admin enters the first figures in the Setup Wizard.
    FINANCE_TAX_RATES_MANAGE = "finance.taxrates.manage"
    # Read-only verification of a society's books (hash chains, journal balance, cash vouchers, ...).
    # Held by the auditor ONLY: no preparing, posting or approving capability sits beside it.
    AUDIT_VIEW              = "audit.view"
    # Rostering and supervising the society's own staff / security. Does not include any finance power.
    STAFF_ROSTER_MANAGE     = "staff.roster.manage"
    PLATFORM_RULES_MANAGE   = "platform.rules.manage"
    # Master-portal inspectors that execute or expose raw SQL (RWA3 WP4 item 1:
    # "database/report inspection" is a platform action, separate from society
    # actions). Deliberately NOT folded into platform.rules.manage: editing a
    # legal rule and running arbitrary SQL are different powers.
    PLATFORM_SQL_INSPECT    = "platform.sql.inspect"


CAPABILITIES: frozenset[str] = frozenset(
    v for k, v in vars(Cap).items() if not k.startswith("_") and isinstance(v, str)
)

# Resource types each action may legally target. An action paired with a
# resource type not listed here is denied (unknown resource type -> deny).
_RES: dict[str, frozenset[str]] = {
    Cap.ROLES_MANAGE:            frozenset({"role_assignment"}),
    Cap.RESIDENT_SELF_VIEW:      frozenset({"resident_profile"}),
    Cap.RESIDENT_SELF_UPDATE:    frozenset({"resident_profile"}),
    Cap.FINANCE_SELF_VIEW:       frozenset({"unit_ledger", "receipt", "invoice"}),
    Cap.CONCERN_CREATE:          frozenset({"concern"}),
    Cap.CONCERN_TRIAGE:          frozenset({"concern"}),
    Cap.CONCERN_ASSIGN:          frozenset({"concern"}),
    Cap.CONCERN_BID_SUBMIT:      frozenset({"concern_bid"}),
    Cap.POLL_MANAGE:             frozenset({"poll"}),
    Cap.POLL_VOTE:               frozenset({"poll"}),
    Cap.CHANNEL_MANAGE:          frozenset({"alert_channel"}),
    Cap.CHANNEL_SUBSCRIBE:       frozenset({"alert_channel"}),
    Cap.ENROLLMENT_VALIDATE:     frozenset({"enrollment_batch"}),
    Cap.ENROLLMENT_COMMIT:       frozenset({"enrollment_batch"}),
    Cap.GATE_VISITOR_PROCESS:    frozenset({"visitor_pass", "event_ticket", "gate_log"}),
    Cap.VISITOR_REGISTER:        frozenset({"visitor_pass"}),
    Cap.EVENT_MANAGE:            frozenset({"event"}),
    Cap.EVENT_TICKET_PURCHASE:   frozenset({"event_ticket"}),
    Cap.NOTIFICATION_SELF_READ:  frozenset({"notification"}),
    Cap.VENDOR_SELF_VIEW:        frozenset({"vendor_profile"}),
    Cap.VENDOR_SELF_UPDATE:      frozenset({"vendor_profile"}),
    Cap.FINANCE_RECEIPT_PREPARE: frozenset({"receipt"}),
    Cap.FINANCE_PAYMENT_PREPARE: frozenset({"payment"}),
    Cap.FINANCE_PAYMENT_APPROVE: frozenset({"payment"}),
    Cap.FINANCE_POST:            frozenset({"journal_entry", "receipt", "payment"}),
    Cap.FINANCE_REVERSE:         frozenset({"journal_entry"}),
    Cap.FINANCE_RECONCILE:       frozenset({"bank_line"}),
    Cap.FINANCE_PERIOD_CLOSE:    frozenset({"fy_lock"}),
    Cap.FINANCE_YEAR_CLOSE:      frozenset({"fy_close"}),
    Cap.REPORT_EXPORT:           frozenset({"financial_report"}),
    Cap.FINANCE_TAX_RATES_MANAGE: frozenset({"tax_rate_config"}),
    Cap.AUDIT_VIEW:              frozenset({"audit_report"}),
    Cap.STAFF_ROSTER_MANAGE:     frozenset({"staff_roster"}),
    Cap.PLATFORM_RULES_MANAGE:   frozenset({"platform_rule"}),
    Cap.PLATFORM_SQL_INSPECT:    frozenset({"platform_console"}),
}
assert set(_RES) == set(CAPABILITIES), "every capability needs a resource-type entry"


# ── effective roles ──────────────────────────────────────────────────────────
PLATFORM_OPERATOR = "platform_operator"
SOCIETY_ADMIN = "society_admin"
RESIDENT_OWNER = "resident_owner"
RESIDENT_TENANT = "resident_tenant"
RESIDENT_FAMILY = "resident_family"
RESIDENT_VISITOR = "resident_visitor"
VENDOR = "vendor"
SECURITY_STAFF = "security_staff"
# Society employees who log in through their own portal (users.role). `accountant` is ALSO an assignable post, and
# both routes resolve to the same capability set below, so there is one definition of what an accountant may do.
SUPERVISOR = "supervisor"
STAFF = "staff"
AUDITOR = "auditor"

# Scoped, time-bounded assignments (user_role_assignments.role_definition.code).
# Office-bearer posts (President, Secretary, Treasurer, committee) are rows in role_definitions held through
# user_role_assignments - effective-dated, several per society, several per person - NOT a users column.
ASSIGNABLE_ROLES = ("society_president", "society_secretary", "committee_member", "treasurer", "accountant")

# users.user_type -> resident role. Unknown/None resolves to NOTHING: a legacy
# role='apartment' must never silently become owner (RWA3 §3.2).
_USER_TYPE_ROLE = {
    "owner": RESIDENT_OWNER,
    "tenant": RESIDENT_TENANT,
    "family": RESIDENT_FAMILY,
    "visitor": RESIDENT_VISITOR,
}

_BASELINE = frozenset({Cap.NOTIFICATION_SELF_READ})

_RESIDENT_COMMON = frozenset({
    Cap.RESIDENT_SELF_VIEW, Cap.RESIDENT_SELF_UPDATE, Cap.CONCERN_CREATE,
    Cap.CHANNEL_SUBSCRIBE, Cap.VISITOR_REGISTER, Cap.EVENT_TICKET_PURCHASE,
})

# Explicit capability sets. No wildcards, and no role holds both sides of a
# maker/checker pair unless the SoD guard below can separate them per item.
DEFAULT_CAPABILITIES: dict[str, frozenset[str]] = {
    PLATFORM_OPERATOR: frozenset({Cap.PLATFORM_RULES_MANAGE, Cap.PLATFORM_SQL_INSPECT}),
    SOCIETY_ADMIN: frozenset({
        Cap.ROLES_MANAGE, Cap.ENROLLMENT_VALIDATE, Cap.ENROLLMENT_COMMIT,
        Cap.CONCERN_TRIAGE, Cap.CONCERN_ASSIGN, Cap.POLL_MANAGE,
        Cap.CHANNEL_MANAGE, Cap.EVENT_MANAGE,
    }),
    "society_secretary": frozenset({
        Cap.ROLES_MANAGE, Cap.ENROLLMENT_VALIDATE, Cap.ENROLLMENT_COMMIT,
        Cap.CONCERN_TRIAGE, Cap.CONCERN_ASSIGN, Cap.POLL_MANAGE,
        Cap.CHANNEL_MANAGE, Cap.EVENT_MANAGE,
    }),
    # Chairs the Managing Committee: runs concerns, polls, events and channels and approves (never prepares) payments.
    "society_president": frozenset({
        Cap.CONCERN_TRIAGE, Cap.CONCERN_ASSIGN, Cap.POLL_MANAGE, Cap.CHANNEL_MANAGE,
        Cap.EVENT_MANAGE, Cap.FINANCE_PAYMENT_APPROVE, Cap.REPORT_EXPORT,
    }),
    "committee_member": frozenset({Cap.CONCERN_TRIAGE, Cap.CONCERN_ASSIGN}),
    "treasurer": frozenset({
        Cap.FINANCE_PAYMENT_APPROVE, Cap.FINANCE_REVERSE,
        Cap.FINANCE_RECONCILE, Cap.FINANCE_PERIOD_CLOSE, Cap.FINANCE_YEAR_CLOSE, Cap.REPORT_EXPORT,
        Cap.FINANCE_TAX_RATES_MANAGE,
    }),
    # The society's CA logs in as an accountant.
    "accountant": frozenset({
        Cap.FINANCE_RECEIPT_PREPARE, Cap.FINANCE_PAYMENT_PREPARE,
        Cap.FINANCE_POST, Cap.REPORT_EXPORT, Cap.FINANCE_TAX_RATES_MANAGE,
    }),
    # Supervises gate, security and housekeeping staff and the concerns they work. No finance powers. Visitor
    # handling is the guard's job (SECURITY_STAFF), not the supervisor's, so there is no gate.visitor.process here.
    # concern.assign is limited at the call site to Staff and Security assignees (assign_to_callbacks.py).
    SUPERVISOR: frozenset({Cap.CONCERN_TRIAGE, Cap.CONCERN_ASSIGN, Cap.STAFF_ROSTER_MANAGE}),
    # Day-to-day employee: read-only today (concerns, events, alert channels). Staff-specific write workflows get
    # their own capability here when they exist; nothing is granted speculatively.
    STAFF: frozenset(),
    # Independent reviewer: reads the books and reports, changes nothing.
    AUDITOR: frozenset({Cap.AUDIT_VIEW, Cap.REPORT_EXPORT}),
    RESIDENT_OWNER: _RESIDENT_COMMON | {Cap.FINANCE_SELF_VIEW, Cap.POLL_VOTE},
    RESIDENT_TENANT: _RESIDENT_COMMON,
    RESIDENT_FAMILY: _RESIDENT_COMMON,
    RESIDENT_VISITOR: frozenset({Cap.RESIDENT_SELF_VIEW}),
    VENDOR: frozenset({
        Cap.VENDOR_SELF_VIEW, Cap.VENDOR_SELF_UPDATE, Cap.CONCERN_BID_SUBMIT,
        Cap.FINANCE_SELF_VIEW, Cap.EVENT_TICKET_PURCHASE,
    }),
    SECURITY_STAFF: frozenset({Cap.GATE_VISITOR_PROCESS}),
}
for _role, _caps in DEFAULT_CAPABILITIES.items():
    _unknown = _caps - CAPABILITIES
    assert not _unknown, f"{_role} grants unknown capabilities {_unknown}"
    assert not any("*" in c for c in _caps), f"{_role} contains a wildcard"

# Platform operators never receive tenant data capabilities.
assert DEFAULT_CAPABILITIES[PLATFORM_OPERATOR] == frozenset(
    {Cap.PLATFORM_RULES_MANAGE, Cap.PLATFORM_SQL_INSPECT})


# ── principal & decision ─────────────────────────────────────────────────────
@dataclass(frozen=True)
class Assignment:
    """One row of user_role_assignments, already filtered/shaped by the loader."""
    role_code: str
    society_id: int | None
    status: str = "active"
    effective_to: datetime | None = None
    effective_from: datetime | None = None


@dataclass(frozen=True)
class Principal:
    """Immutable, SERVER-resolved identity. Never construct from browser data."""
    user_id: int | None
    society_id: int | None
    base_role: str | None            # any PERSISTED_ROLES value, or master
    user_type: str | None = None     # owner/family/tenant/visitor (apartment only)
    linked_unit_id: int | None = None
    linked_vendor_id: int | None = None
    linked_security_id: int | None = None
    assignments: tuple[Assignment, ...] = field(default_factory=tuple)
    is_active: bool = True


@dataclass(frozen=True)
class AuthorizationDecision:
    allowed: bool
    reason: str
    action: str
    resource_type: str
    role: str | None = None          # the role whose capability allowed it
    policy_version: str = POLICY_VERSION

    def __bool__(self) -> bool:         # `if authorize(...)` is safe
        return self.allowed


class PolicyUnavailable(RuntimeError):
    """Assignment lookup failed. Enforcement must treat this as deny."""


def effective_roles(principal: Principal, now: datetime | None = None) -> frozenset[str]:
    """Composite roles: base role + verified user_type + ACTIVE assignments
    held in the principal's own society. Expired/revoked/foreign-society/
    unknown assignments contribute nothing."""
    now = as_ist(now or now_ist())
    roles: set[str] = set()
    base = principal.base_role
    if base == "master" and principal.society_id is None:
        roles.add(PLATFORM_OPERATOR)
    elif base == "admin" and principal.society_id is not None:
        roles.add(SOCIETY_ADMIN)
    elif base == "apartment" and principal.society_id is not None:
        r = _USER_TYPE_ROLE.get((principal.user_type or "").lower())
        if r:
            roles.add(r)
    elif base == "vendor" and principal.society_id is not None:
        roles.add(VENDOR)
    elif base == "security" and principal.society_id is not None:
        roles.add(SECURITY_STAFF)
    elif base in ("accountant", SUPERVISOR, STAFF, AUDITOR) and principal.society_id is not None:
        roles.add(base)

    if principal.society_id is not None and base != "master":
        for a in principal.assignments:
            if a.role_code not in ASSIGNABLE_ROLES:
                continue
            if a.status != "active" or a.society_id != principal.society_id:
                continue
            if a.effective_from is not None and as_ist(a.effective_from) > now:
                continue
            if a.effective_to is not None and as_ist(a.effective_to) <= now:
                continue
            roles.add(a.role_code)
    return frozenset(roles)


def capabilities_of(principal: Principal, now: datetime | None = None) -> frozenset[str]:
    caps: set[str] = set()
    roles = effective_roles(principal, now)
    for r in roles:
        caps |= DEFAULT_CAPABILITIES.get(r, frozenset())
    if roles and PLATFORM_OPERATOR not in roles:
        caps |= _BASELINE
    return frozenset(caps)


# ── scope rules ──────────────────────────────────────────────────────────────
# action -> (attribute key, Principal field it must equal). The attribute is
# the OWNER of the resolved record (looked up server-side by the caller), never
# a client-claimed id. Missing attribute => deny (fail closed).
_SELF_SCOPE: dict[str, tuple[str, str]] = {
    Cap.RESIDENT_SELF_VIEW:     ("owner_user_id", "user_id"),
    Cap.RESIDENT_SELF_UPDATE:   ("owner_user_id", "user_id"),
    Cap.NOTIFICATION_SELF_READ: ("recipient_user_id", "user_id"),
    Cap.VENDOR_SELF_VIEW:       ("vendor_id", "linked_vendor_id"),
    Cap.VENDOR_SELF_UPDATE:     ("vendor_id", "linked_vendor_id"),
    Cap.CONCERN_BID_SUBMIT:     ("invited_vendor_id", "linked_vendor_id"),
    Cap.VISITOR_REGISTER:       ("unit_id", "linked_unit_id"),
    Cap.POLL_VOTE:              ("voter_unit_id", "linked_unit_id"),
}
# Own-unit finance for residents; own-vendor finance for vendors.
_FINANCE_SELF_ATTRS = (("unit_id", "linked_unit_id"), ("vendor_id", "linked_vendor_id"))

# Actions only a platform operator may perform, and which a platform operator
# may perform exclusively (no society-data wildcard).
PLATFORM_ACTIONS: frozenset[str] = frozenset({Cap.PLATFORM_RULES_MANAGE, Cap.PLATFORM_SQL_INSPECT})

# Maker/checker: the item's preparer may not perform these on their own item.
_MAKER_CHECKED = frozenset({Cap.FINANCE_PAYMENT_APPROVE, Cap.FINANCE_POST, Cap.FINANCE_REVERSE})


def _deny(reason, action, resource_type) -> AuthorizationDecision:
    return AuthorizationDecision(False, reason, action, resource_type)


def _self_scope_ok(principal: Principal, action: str, attrs: Mapping[str, Any]) -> str | None:
    """Return None when scope is satisfied, else a denial reason."""
    if action == Cap.FINANCE_SELF_VIEW:
        for key, pfield in _FINANCE_SELF_ATTRS:
            have = getattr(principal, pfield)
            if key in attrs and have is not None and attrs[key] == have:
                return None
        return "finance record is not owned by this principal"
    rule = _SELF_SCOPE.get(action)
    if rule is None:
        return None
    key, pfield = rule
    have = getattr(principal, pfield)
    if have is None:
        return f"principal has no linked identity for '{pfield}'"
    if key not in attrs or attrs[key] != have:
        return f"resource is outside the principal's own scope ('{key}')"
    return None


def authorize(principal: Principal | None, action: str, resource_type: str,
              resource_id: Any = None, target_society_id: int | None = None,
              attributes: Mapping[str, Any] | None = None,
              now: datetime | None = None) -> AuthorizationDecision:
    """The single decision point. Always returns a decision; never raises for
    a policy outcome. `attributes` carries facts the CALLER resolved from the
    DB (record owner, maker_user_id, invited_vendor_id, target_user_id, ...).
    """
    attrs: Mapping[str, Any] = attributes or {}
    action = action if isinstance(action, str) else ""
    resource_type = resource_type if isinstance(resource_type, str) else ""

    if principal is None or principal.user_id is None or not principal.is_active:
        return _deny("no authenticated active principal", action, resource_type)
    if action not in CAPABILITIES:
        return _deny(f"unknown action '{action}'", action, resource_type)
    if resource_type not in _RES[action]:
        return _deny(f"resource type '{resource_type}' is not valid for '{action}'",
                     action, resource_type)

    roles = effective_roles(principal, now)
    if not roles:
        return _deny("no effective role for this principal", action, resource_type)

    # Tenant: derived from the principal; any other society is a hard deny.
    if PLATFORM_OPERATOR in roles:
        if action not in PLATFORM_ACTIONS:
            return _deny("platform operators have no access to society data",
                         action, resource_type)
    else:
        if principal.society_id is None:
            return _deny("missing tenant", action, resource_type)
        if target_society_id is not None and target_society_id != principal.society_id:
            return _deny("cross-society access denied", action, resource_type)
        if action in PLATFORM_ACTIONS:
            return _deny("platform action requires a platform operator", action, resource_type)

    allowing = [r for r in sorted(roles) if action in DEFAULT_CAPABILITIES.get(r, frozenset())]
    if not allowing and action in _BASELINE and PLATFORM_OPERATOR not in roles:
        allowing = [min(roles)]
    if not allowing:
        return _deny("no role grants this action", action, resource_type)

    bad = _self_scope_ok(principal, action, attrs)
    if bad:
        return _deny(bad, action, resource_type)

    if action in _MAKER_CHECKED and attrs.get("maker_user_id") == principal.user_id:
        return _deny("separation of duties: maker cannot act on own item", action, resource_type)
    if action == Cap.ROLES_MANAGE and attrs.get("target_user_id") == principal.user_id:
        return _deny("self-elevation is not permitted", action, resource_type)

    return AuthorizationDecision(True, "", action, resource_type, role=allowing[0])


# ── principal construction (the one DB touch; fails closed) ──────────────────
def load_assignments(db, user_id, society_id) -> tuple[Assignment, ...]:
    """Active assignments for the user in their society. Raises
    PolicyUnavailable on ANY lookup failure so callers deny instead of falling
    back to a stale legacy role."""
    try:
        rows = db._execute(
            """SELECT rd.code AS role_code, ura.society_id, ura.status,
                      ura.effective_from, ura.effective_to
                 FROM user_role_assignments ura
                 JOIN role_definitions rd ON rd.id = ura.role_definition_id
                WHERE ura.user_id = :uid
                  AND ura.status = 'active'
                  AND ura.society_id = :sid""",
            {"uid": user_id, "sid": society_id}, fetch_all=True)
    except Exception as exc:
        log.error("assignment lookup failed for user %s: %s", user_id, exc)
        raise PolicyUnavailable("assignment lookup failed") from exc
    if rows is None:
        raise PolicyUnavailable("assignment lookup returned no result set")
    return tuple(Assignment(r["role_code"], r.get("society_id"), r.get("status", "active"),
                            r.get("effective_to"), r.get("effective_from")) for r in rows)


def build_principal(user_row: Mapping[str, Any], assignments: Iterable[Assignment] = (),
                    linked: Mapping[str, Any] | None = None) -> Principal:
    """Build a Principal from a DB-loaded users row (NOT from browser state).
    `linked` carries server-resolved unit/vendor/security ids."""
    from app.security.roles import resolve_role
    linked = linked or {}
    base = resolve_role(user_row.get("role"), user_row.get("society_id"),
                        user_row.get("is_master_admin"))
    return Principal(
        user_id=user_row.get("id"),
        society_id=user_row.get("society_id"),
        base_role=base,
        user_type=user_row.get("user_type"),
        linked_unit_id=linked.get("unit_id"),
        linked_vendor_id=linked.get("vendor_id"),
        linked_security_id=linked.get("security_id"),
        assignments=tuple(assignments),
        is_active=bool(user_row.get("is_active", True)),
    )


def capability_matrix() -> dict[str, list[str]]:
    """Stable, sorted role -> capabilities view for review/CI snapshotting."""
    return {r: sorted(c) for r, c in sorted(DEFAULT_CAPABILITIES.items())}


# ── CRUD view: new / view / edit / delete ────────────────────────────────────
# The portals speak CRUD (renderers._PORTAL_PERMS decides which buttons a session role sees); this module speaks named
# capabilities. CAP_VERBS is the bridge: every capability is classed under the CRUD verb(s) it covers, so the two
# vocabularies can be compared in review and in CI instead of drifting apart unnoticed.
#
#   new     creates a record                       view    reads or previews one without changing it
#   edit    changes a record                       delete  withdraws a record. In a ledger that is a REVERSAL, never a
#                                                          row delete, so finance.reverse is the only "delete" capability
#   act     a state transition that is not plain create/edit: approve, post, close, reconcile, vote, process a gate pass
CRUD_VERBS = ("new", "view", "edit", "delete", "act")

CAP_VERBS: dict[str, frozenset[str]] = {
    Cap.ROLES_MANAGE:             frozenset({"new", "edit"}),    # grant, change and end a role assignment
    Cap.RESIDENT_SELF_VIEW:       frozenset({"view"}),
    Cap.RESIDENT_SELF_UPDATE:     frozenset({"edit"}),
    Cap.FINANCE_SELF_VIEW:        frozenset({"view"}),
    Cap.CONCERN_CREATE:           frozenset({"new"}),
    Cap.CONCERN_TRIAGE:           frozenset({"edit"}),
    Cap.CONCERN_ASSIGN:           frozenset({"edit"}),
    Cap.CONCERN_BID_SUBMIT:       frozenset({"new"}),
    Cap.POLL_MANAGE:              frozenset({"new", "edit"}),
    Cap.POLL_VOTE:                frozenset({"act"}),
    Cap.CHANNEL_MANAGE:           frozenset({"new", "edit"}),
    Cap.CHANNEL_SUBSCRIBE:        frozenset({"new"}),
    Cap.ENROLLMENT_VALIDATE:      frozenset({"view"}),           # dry-run preview of an upload; writes nothing
    Cap.ENROLLMENT_COMMIT:        frozenset({"new"}),
    Cap.GATE_VISITOR_PROCESS:     frozenset({"act"}),
    Cap.VISITOR_REGISTER:         frozenset({"new"}),
    Cap.EVENT_MANAGE:             frozenset({"new", "edit"}),
    Cap.EVENT_TICKET_PURCHASE:    frozenset({"new"}),
    Cap.NOTIFICATION_SELF_READ:   frozenset({"view"}),
    Cap.VENDOR_SELF_VIEW:         frozenset({"view"}),
    Cap.VENDOR_SELF_UPDATE:       frozenset({"edit"}),
    Cap.FINANCE_RECEIPT_PREPARE:  frozenset({"new"}),
    Cap.FINANCE_PAYMENT_PREPARE:  frozenset({"new"}),
    Cap.FINANCE_PAYMENT_APPROVE:  frozenset({"act"}),
    Cap.FINANCE_POST:             frozenset({"act"}),
    Cap.FINANCE_REVERSE:          frozenset({"delete"}),
    Cap.FINANCE_RECONCILE:        frozenset({"act"}),
    Cap.FINANCE_PERIOD_CLOSE:     frozenset({"act"}),
    Cap.FINANCE_YEAR_CLOSE:       frozenset({"act"}),
    Cap.REPORT_EXPORT:            frozenset({"view"}),
    Cap.FINANCE_TAX_RATES_MANAGE: frozenset({"new", "edit"}),
    Cap.AUDIT_VIEW:               frozenset({"view"}),
    Cap.STAFF_ROSTER_MANAGE:      frozenset({"new", "edit"}),
    Cap.PLATFORM_RULES_MANAGE:    frozenset({"new", "edit"}),
    Cap.PLATFORM_SQL_INSPECT:     frozenset({"view"}),
}
assert set(CAP_VERBS) == set(CAPABILITIES), "every capability must be classed under a CRUD verb"
assert all(v and v <= set(CRUD_VERBS) for v in CAP_VERBS.values()), "CAP_VERBS holds an unknown or empty verb set"


def crud_matrix() -> dict[str, dict[str, list[str]]]:
    """role -> CRUD verb -> sorted capabilities, for review and CI snapshotting.

    Mirrors what capabilities_of() grants at runtime: every society role also holds the baseline capability, the
    platform operator does not. An empty list is an explicit "this role cannot do that", so a missing grant (for
    example, no role but the Treasurer can reverse a posted entry) is visible at a glance."""
    out: dict[str, dict[str, list[str]]] = {}
    for role, caps in sorted(DEFAULT_CAPABILITIES.items()):
        granted = set(caps) | (set() if role == PLATFORM_OPERATOR else _BASELINE)
        row: dict[str, list[str]] = {verb: [] for verb in CRUD_VERBS}
        for cap in sorted(granted):
            for verb in sorted(CAP_VERBS[cap]):
                row[verb].append(cap)
        out[role] = row
    return out


def roles_with_verb(verb: str) -> list[str]:
    """Roles that hold at least one capability under `verb` (unknown verb -> none)."""
    return sorted(r for r, row in crud_matrix().items() if row.get(verb))
