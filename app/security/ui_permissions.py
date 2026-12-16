# app/security/ui_permissions.py
"""
One place where the portal screens learn what the capability policy says.

Three layers decide what a person sees and can do:

  1. authorization.DEFAULT_CAPABILITIES   named capabilities per role. The server enforces these (service_guard).
  2. renderers._PORTAL_PERMS              which new/view/edit/delete buttons a list or profile shows, per session
                                          role and ENTITY (receipts, concerns, ...). It is a whitelist of screens.
  3. shell_callbacks._make_nav_items      which sidebar tabs show.

Layers 2 and 3 used to re-state layer 1 by hand, in two copies of the same apartment user-type rules. This module is
the bridge, with two parts.

A. GOVERNED: for the (entity, verb) pairs where the SERVER already decides by a capability, the button follows the
   capability decision for the signed-in person, in the same enforce/shadow mode the server uses. A button the server
   would always refuse is not shown, and nothing the server allows is hidden. Pairs where the server decides by role
   (admin roster writes, for one) are deliberately NOT listed: the table in _PORTAL_PERMS stays their authority.

B. USER_TYPE_HIDES: what an owner's household member (tenant, family, visitor) does not see in the Owner portal,
   as data used by BOTH the list/profile permissions and the sidebar. test_ui_permissions.py ties each entry to the
   capability that justifies it and lists the places where the policy is stricter than the screens.

Nothing here grants anything. It only removes buttons and tabs, and every failure path keeps the table's answer,
because the server check is the real gate.
"""
from __future__ import annotations

import logging

from app.security import authorization as az
from app.security.authorization import Cap

log = logging.getLogger(__name__)

# ── A. verbs the server gates by capability ──────────────────────────────────
# (entity, verb) -> (capability, session roles for which the server runs that capability check)
#
# Why only these (read at the call sites in drilldown_callbacks.py):
#   receipts/new   _save_receipt   blocks(check(FINANCE_RECEIPT_PREPARE)) when the session role is "admin"
#   expenses/new   _save_expense   blocks(check(FINANCE_PAYMENT_PREPARE)) when the session role is "admin"
#   cashbook/new   the "+ New" shortcut into the receipt form above
#   roster new/edit _save_roster   check(STAFF_ROSTER_MANAGE) for every session role except admin and master
# Not listed on purpose: roster for admin (server trusts _PORTAL_PERMS there), finance.reverse for cancel (the cancel
# path, loaders.delete_entity, does not check that capability at all yet; see ui_policy_gaps), and entities with no
# capability (apartments, vendors, accounts, ...).
GOVERNED: dict[tuple[str, str], tuple[str, frozenset[str]]] = {
    ("receipts", "new"):         (Cap.FINANCE_RECEIPT_PREPARE, frozenset({"admin"})),
    ("cashbook", "new"):         (Cap.FINANCE_RECEIPT_PREPARE, frozenset({"admin"})),
    ("expenses", "new"):         (Cap.FINANCE_PAYMENT_PREPARE, frozenset({"admin"})),
    ("security_roster", "new"):  (Cap.STAFF_ROSTER_MANAGE, frozenset({"supervisor"})),
    ("security_roster", "edit"): (Cap.STAFF_ROSTER_MANAGE, frozenset({"supervisor"})),
}
assert all(cap in az.CAPABILITIES for cap, _ in GOVERNED.values()), "GOVERNED names an unknown capability"
assert all(v in az.CRUD_VERBS and v in az.CAP_VERBS[cap] for (_, v), (cap, _) in GOVERNED.items()), \
    "GOVERNED verb is not one the capability is classed under in CAP_VERBS"

# Which capability roles a SESSION role stands for when no person is available (reports and tests). At runtime the real
# principal is used instead, so committee seats count.
SESSION_ROLE_TO_CAP_ROLES: dict[str, frozenset[str]] = {
    "admin": frozenset({az.SOCIETY_ADMIN}),
    "master": frozenset({az.PLATFORM_OPERATOR}),
    "apartment": frozenset(),            # decided by user_type, see resident_role()
    "vendor": frozenset({az.VENDOR}),
    "security": frozenset({az.SECURITY_STAFF}),
    "accountant": frozenset({"accountant"}),
    "supervisor": frozenset({az.SUPERVISOR}),
    "staff": frozenset({az.STAFF}),
    "auditor": frozenset({az.AUDITOR}),
}


def resident_role(user_type: str | None) -> str | None:
    """users.user_type -> resident capability role (None for an unknown type, which holds nothing)."""
    return az._USER_TYPE_ROLE.get((user_type or "").lower())


def caps_of_roles(roles) -> frozenset[str]:
    """Capabilities held by a set of capability roles (platform operator gets no baseline, as at runtime)."""
    caps: set[str] = set()
    for r in roles:
        caps |= set(az.DEFAULT_CAPABILITIES.get(r, ()))
        if r != az.PLATFORM_OPERATOR:
            caps |= set(az._BASELINE)
    return frozenset(caps)


def _request_caps() -> frozenset[str] | None:
    """Capabilities of the signed-in person for this request, or None when they cannot be resolved (no session, no
    database, lookup failure). None means 'do not restrict': the server check still runs on every save."""
    try:
        from app.security.service_guard import current_principal
        principal = current_principal()
        return az.capabilities_of(principal) if principal is not None else None
    except Exception:      # noqa: BLE001 - PolicyUnavailable included: the table answer stands, the server decides
        log.debug("ui_permissions: principal unavailable", exc_info=True)
        return None


def policy_restricts(session_role: str, entity: str, verb: str, caps: frozenset[str] | None = None) -> bool:
    """True when the server would refuse this verb for this person, so the screen should not offer it.

    `caps` is passed by tests and reports; at runtime it is resolved from the request. Honors the enforce/shadow
    mode exactly as service_guard.blocks() does: a capability still in shadow restricts nothing."""
    bound = GOVERNED.get((entity, verb))
    if bound is None:
        return False
    cap, roles = bound
    if session_role not in roles:
        return False
    from app.security.service_guard import ENFORCE, authz_mode
    if authz_mode(cap) != ENFORCE:
        return False
    if caps is None:
        caps = _request_caps()
        if caps is None:
            return False
    return cap not in caps


def apply_policy(session_role: str, entity: str, perms: set[str], caps: frozenset[str] | None = None) -> set[str]:
    """`perms` (the table's answer) minus the verbs the capability policy refuses this person."""
    return {v for v in perms if not policy_restricts(session_role, entity, v, caps)}


# ── B. what household members do not see in the Owner portal ─────────────────
_FINANCE_ENTITIES = frozenset({"receivables", "payables", "cashbook", "financials", "receipts"})
_FINANCE_TABS = ("owner-financials", "owner-receipts", "owner-cashbook", "owner-charges")

# user_type -> (entities whose permissions are emptied, sidebar tab fragments that are hidden, capability that
# justifies each group). The sidebar hides tabs by substring of the href, as it always has.
USER_TYPE_HIDES: dict[str, dict[str, object]] = {
    "tenant": {
        "entities": _FINANCE_ENTITIES,
        "tabs": _FINANCE_TABS,
        "why": {"finance": Cap.FINANCE_SELF_VIEW},
    },
    "visitor": {
        "entities": _FINANCE_ENTITIES | {"concerns", "apartment_users"},
        "tabs": _FINANCE_TABS + ("owner-concerns",),
        "why": {"finance": Cap.FINANCE_SELF_VIEW, "concerns": Cap.CONCERN_CREATE},
    },
}
# Polls are the owner's alone: every other user type, and an unknown one, loses the tab.
OWNER_ONLY_TABS = ("owner-polls",)
OWNER_ONLY_WHY = Cap.POLL_VOTE


def entity_hidden_for(user_type: str | None, entity: str) -> bool:
    spec = USER_TYPE_HIDES.get((user_type or "").lower())
    return bool(spec) and entity in spec["entities"]


def tab_hidden_for(user_type: str | None, href: str) -> bool:
    ut = (user_type or "").lower()
    spec = USER_TYPE_HIDES.get(ut)
    if spec and any(t in href for t in spec["tabs"]):
        return True
    return ut != "owner" and any(t in href for t in OWNER_ONLY_TABS)


# ── what the policy says that the screens still do not ───────────────────────
def ui_policy_gaps() -> list[str]:
    """Plain-language list of places where the capability policy and the screens disagree. Mode-independent: this is
    the input for deciding when to move a shadow capability to enforce, not a statement about today's behaviour."""
    from app.dash_apps.drilldown.renderers import _PORTAL_PERMS
    out: list[str] = []
    for (entity, verb), (cap, roles) in sorted(GOVERNED.items()):
        for sr in sorted(roles):
            if verb in _PORTAL_PERMS.get((sr, entity), _PORTAL_PERMS.get((sr, "*"), set())) \
                    and cap not in caps_of_roles(SESSION_ROLE_TO_CAP_ROLES[sr]):
                out.append(f"{sr} sees '{verb}' on {entity}, but a plain {sr} login does not hold {cap}")
    for role in (az.RESIDENT_FAMILY,):
        if Cap.FINANCE_SELF_VIEW not in caps_of_roles({role}) and not any(
                tab_hidden_for("family", t) for t in _FINANCE_TABS):
            out.append(f"family sees the finance tabs, but the {role} role does not hold {Cap.FINANCE_SELF_VIEW}")
    for (sr, entity), perms in sorted(_PORTAL_PERMS.items()):
        if entity in ("receipts", "expenses") and "delete" in perms and sr == "admin":
            out.append(f"{sr} sees 'delete' (cancel) on {entity}, but nothing checks {Cap.FINANCE_REVERSE} on that "
                       f"path, and only the treasurer holds it")
    return out
