# test/test_cross_tenant_fuzz.py
"""ENIP P0-0.5 — cross-tenant fuzz. Pure unit tests; no DB.

Invariant (from app/security/authorization.py): tenant is DERIVED from the
principal and never selected. A society-A principal must therefore be denied
whenever the target society is anything other than A, for EVERY action and
every resource type legal for it — regardless of the principal's role or
capabilities — before any capability or scope check runs.

The audit trail itself lives in app/security/service_guard.check() (live DB);
this fuzz pins the authorization decision that gate builds on.
"""
from __future__ import annotations

import pytest

from app.security import authorization as az
from app.security.authorization import Assignment, Cap, Principal, authorize, effective_roles


def _asg(code, society, status="active"):
    return Assignment(code, society, status)


def _principal(role, society, assignments=(), user_type=None, **kw):
    return Principal(
        user_id=kw.pop("user_id", 1000),
        society_id=society,
        base_role=role,
        user_type=user_type,
        assignments=tuple(assignments),
        **kw,
    )


# A society-A user holding the widest set of assignable roles we can grant.
SOCIETY_A = _principal(
    "apartment", 1, user_type="owner", linked_unit_id=7,
    assignments=(_asg("treasurer", 1), _asg("accountant", 1),
                _asg("society_president", 1), _asg("committee_member", 1)),
)

# The real tenant of the principal above is 1; every other id is foreign.
FOREIGN_SOCIETIES = (2, 3, 999)


def _valid_resource_types(action):
    """Every resource type the authorization core declares legal for `action`."""
    return sorted(az._RES[action])


@pytest.mark.parametrize("action", sorted(az.CAPABILITIES))
def test_foreign_society_denied_for_every_action_and_resource(action):
    for rt in _valid_resource_types(action):
        for foreign in FOREIGN_SOCIETIES:
            d = authorize(SOCIETY_A, action, rt, target_society_id=foreign,
                          attributes={"maker_user_id": 999})
            assert not d, (
                f"{action}/{rt} must be DENIED for foreign society {foreign}, "
                f"but was allowed: {d.reason}"
            )
            assert "cross-society" in d.reason, (action, rt, d.reason)


@pytest.mark.parametrize("case", [
    # (base_role, user_type, society, extra assignments)
    ("admin", None, 1, ()),
    ("admin", None, 1, ("treasurer",)),
    ("admin", None, 1, ("accountant",)),
    ("admin", None, 1, ("society_president",)),
    ("apartment", "owner", 1, ()),
    ("apartment", "owner", 1, ("treasurer",)),
    ("vendor", None, 1, ()),
    ("security", None, 1, ()),
    ("auditor", None, 1, ()),
    ("apartment", "owner", 2, ()),
    ("vendor", None, 2, ()),
    ("admin", None, 2, ("treasurer",)),
])
def test_every_principal_cannot_reach_another_society(case):
    """A user bound to their society must be refused for society 999 no matter
    what role/assignment they hold — residents, vendors, guards, office-bearers."""
    role, user_type, society, extra_assignments = case
    p = _principal(
        role, society, user_type=user_type,
        assignments=tuple(_asg(code, society) for code in extra_assignments),
        linked_unit_id=7, linked_vendor_id=3, linked_security_id=4,
    )
    assert effective_roles(p), f"{role} society {society} must have an effective role for this fuzz"
    for action in sorted(az.CAPABILITIES):
        for rt in _valid_resource_types(action):
            d = authorize(p, action, rt, target_society_id=999,
                          attributes={"maker_user_id": p.user_id})
            assert not d, f"{case}: {action}/{rt} leaked into society 999: {d.reason}"
            assert "cross-society" in d.reason, (case, action, rt, d.reason)


@pytest.mark.parametrize("action,rt,attrs", [
    (Cap.FINANCE_RECONCILE, "bank_line", {}),          # treasurer holds it
    (Cap.POLL_MANAGE, "poll", {}),                     # president holds it
    (Cap.FINANCE_POST, "journal_entry", {}),           # accountant holds it
])
def test_positive_controls_own_society_allowed(action, rt, attrs):
    """The fuzz is not vacuous: the same principal CAN act on its own society
    for capabilities it holds, so the foreign-society denials above are about
    the tenant, not about a blanket deny."""
    d = authorize(SOCIETY_A, action, rt, target_society_id=1, attributes=attrs)
    assert d, f"control: {action}/{rt} should be allowed on society 1: {d.reason}"


def test_platform_action_denied_to_society_user():
    """Platform capabilities are not granted to a society user on any society."""
    for action in (Cap.PLATFORM_RULES_MANAGE, Cap.PLATFORM_SQL_INSPECT):
        for rt in _valid_resource_types(action):
            d = authorize(SOCIETY_A, action, rt, target_society_id=1)
            assert not d, f"society user must not hold {action}"