# test/test_ui_permissions.py
"""Single source for the portal screens: _PORTAL_PERMS / sidebar vs the capability policy. Pure unit tests; no DB.

Outside a request there is no signed-in person, so _perms_for keeps the table's answer. That is what the parity tests
pin; the policy ceiling is tested by passing capabilities in explicitly."""
from __future__ import annotations

import pytest

from app.dash_apps.app_shell import ROLE_CONFIG
from app.dash_apps.drilldown import renderers as R
from app.security import authorization as az
from app.security import ui_permissions as uip
from app.security.authorization import Cap

USER_TYPES = (None, "owner", "family", "tenant", "visitor", "bogus")


# ── frozen copies of the hand-written rules this module replaced ─────────────
def _legacy_apartment_perms(perms: set[str], entity: str, user_type: str | None) -> set[str]:
    if user_type == "visitor":
        if entity == "concerns":
            return set()
        if entity in ("receivables", "payables", "cashbook", "financials", "receipts", "apartment_users"):
            return set()
    elif user_type == "tenant":
        if entity in ("receivables", "payables", "cashbook", "financials", "receipts"):
            return set()
    return perms


def _legacy_tab_hidden(href: str, user_type: str | None) -> bool:
    if user_type in ("tenant", "visitor") and any(
            x in href for x in ("owner-financials", "owner-receipts", "owner-cashbook", "owner-charges")):
        return True
    if user_type == "visitor" and "owner-concerns" in href:
        return True
    return user_type != "owner" and "owner-polls" in href


def _table_answer(role: str, entity: str) -> set[str]:
    if (role, entity) in R._PORTAL_PERMS:
        return set(R._PORTAL_PERMS[(role, entity)])
    return set(R._PORTAL_PERMS.get((role, "*"), set()))


# ── parity: nothing on screen changes outside a signed-in request ────────────
def test_perms_for_matches_the_old_rules_for_every_role_entity_and_user_type():
    roles = {r for r, _ in R._PORTAL_PERMS} | {"nobody"}
    entities = {e for _, e in R._PORTAL_PERMS if e != "*"} | {"somethingnew", "receipts", "concerns", "apartment_users"}
    checked = 0
    for role in sorted(roles):
        for entity in sorted(entities):
            for ut in USER_TYPES:
                got = R._perms_for(role, entity, ut)
                base = _table_answer(role, entity)
                if entity in R._TDS_RATE_ENTITIES and role in ("accountant", "apartment"):
                    continue    # decided per request by tax_rate_service (tested there)
                want = _legacy_apartment_perms(base, entity, ut) if role == "apartment" else base
                assert got == want, (role, entity, ut, got, want)
                checked += 1
    assert checked > 2000, "the sweep shrank: roles, entities or user types are no longer being enumerated"


def test_sidebar_hides_exactly_the_tabs_it_used_to_for_every_user_type():
    hrefs = [t["href"] for cfg in ROLE_CONFIG.values() for t in cfg["tabs"]]
    assert any("owner-polls" in h for h in hrefs) and any("owner-financials" in h for h in hrefs)
    for ut in USER_TYPES:
        for href in hrefs + ["/x/owner-cashbook", "/x/owner-charges", "/x/owner-concerns"]:
            assert uip.tab_hidden_for(ut, href) == _legacy_tab_hidden(href, ut), (ut, href)


# ── each hiding rule is justified by the capability policy ───────────────────
@pytest.mark.parametrize("user_type", ["tenant", "visitor"])
def test_every_hidden_group_is_one_the_resident_role_lacks_the_capability_for(user_type):
    caps = uip.caps_of_roles({uip.resident_role(user_type)})
    for group, cap in uip.USER_TYPE_HIDES[user_type]["why"].items():
        assert cap not in caps, (user_type, group, cap)


def test_polls_are_owner_only_because_only_the_owner_may_vote():
    assert Cap.POLL_VOTE in uip.caps_of_roles({az.RESIDENT_OWNER})
    for ut in ("family", "tenant", "visitor"):
        assert Cap.POLL_VOTE not in uip.caps_of_roles({uip.resident_role(ut)})
    assert uip.OWNER_ONLY_WHY == Cap.POLL_VOTE


def test_known_places_where_policy_is_stricter_than_the_screens_are_pinned():
    """Closing one of these changes what real users see, so it must be a decision, not a side effect of an edit."""
    gaps = uip.ui_policy_gaps()
    assert gaps == [
        "admin sees 'new' on cashbook, but a plain admin login does not hold " + Cap.FINANCE_RECEIPT_PREPARE,
        "admin sees 'new' on expenses, but a plain admin login does not hold " + Cap.FINANCE_PAYMENT_PREPARE,
        "admin sees 'new' on receipts, but a plain admin login does not hold " + Cap.FINANCE_RECEIPT_PREPARE,
        "family sees the finance tabs, but the resident_family role does not hold " + Cap.FINANCE_SELF_VIEW,
        "admin sees 'delete' (cancel) on expenses, but nothing checks " + Cap.FINANCE_REVERSE
        + " on that path, and only the treasurer holds it",
        "admin sees 'delete' (cancel) on receipts, but nothing checks " + Cap.FINANCE_REVERSE
        + " on that path, and only the treasurer holds it",
    ]


# ── the policy ceiling ───────────────────────────────────────────────────────
@pytest.fixture
def enforce(monkeypatch):
    for k in ("ESTATEHUB_AUTHZ_MODE",):
        monkeypatch.delenv(k, raising=False)
    monkeypatch.setenv("ESTATEHUB_AUTHZ_MODE_FINANCE", "enforce")


def test_enforced_capability_removes_the_button_the_server_would_refuse(enforce):
    admin_caps = uip.caps_of_roles({az.SOCIETY_ADMIN})
    assert uip.apply_policy("admin", "expenses", {"view", "new", "delete"}, admin_caps) == {"view", "delete"}
    assert uip.apply_policy("admin", "receipts", {"view", "new", "delete"}, admin_caps) == {"view", "delete"}
    assert uip.apply_policy("admin", "cashbook", {"view", "new"}, admin_caps) == {"view"}


def test_a_seated_accountant_assignment_keeps_the_button(enforce):
    caps = uip.caps_of_roles({az.SOCIETY_ADMIN, "accountant"})
    assert uip.apply_policy("admin", "expenses", {"view", "new"}, caps) == {"view", "new"}


def test_shadow_mode_restricts_nothing(monkeypatch):
    monkeypatch.delenv("ESTATEHUB_AUTHZ_MODE_FINANCE", raising=False)
    monkeypatch.delenv("ESTATEHUB_AUTHZ_MODE_RECEIPT", raising=False)
    monkeypatch.setenv("ESTATEHUB_AUTHZ_MODE_FINANCE", "shadow")
    assert uip.apply_policy("admin", "receipts", {"view", "new"}, uip.caps_of_roles({az.SOCIETY_ADMIN})) \
        == {"view", "new"}


def test_receipt_prepare_is_shadow_by_default_so_admin_keeps_new_receipt(monkeypatch):
    for k in ("ESTATEHUB_AUTHZ_MODE", "ESTATEHUB_AUTHZ_MODE_FINANCE", "ESTATEHUB_AUTHZ_MODE_RECEIPT_PREPARE"):
        monkeypatch.delenv(k, raising=False)
    assert uip.apply_policy("admin", "receipts", {"view", "new"}, uip.caps_of_roles({az.SOCIETY_ADMIN})) \
        == {"view", "new"}


def test_only_the_session_roles_the_server_gates_are_restricted(enforce):
    nothing = frozenset()
    for role in ("master", "accountant", "auditor", "apartment"):
        assert uip.apply_policy(role, "expenses", {"view", "new"}, nothing) == {"view", "new"}
    # admin roster writes are authorised by the table, not by STAFF_ROSTER_MANAGE (server: "admin and master are
    # already gated by _perms_for"), so the ceiling must leave them alone
    assert uip.apply_policy("admin", "security_roster", {"view", "new", "edit"}, nothing) == {"view", "new", "edit"}
    assert uip.apply_policy("supervisor", "security_roster", {"view", "new", "edit"},
                            uip.caps_of_roles({az.SUPERVISOR})) == {"view", "new", "edit"}


def test_unresolvable_person_keeps_the_table_answer(enforce):
    # no request context, no database: _request_caps() is None and nothing is hidden
    assert uip.policy_restricts("admin", "expenses", "new") is False
    assert R._perms_for("admin", "expenses") == {"view", "new", "delete"}


def test_governed_table_is_consistent_with_the_crud_bridge():
    for (entity, verb), (cap, roles) in uip.GOVERNED.items():
        assert verb in az.CAP_VERBS[cap], (entity, verb, cap)
        assert roles <= set(uip.SESSION_ROLE_TO_CAP_ROLES), roles
