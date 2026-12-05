# app/dash_apps/pages/wizard_registry.py
"""
Step registry for the Setup Wizard (Gold-Standard Plan v5, onboarding review).

The 12 wizard steps stay pre-rendered and hidden (as the old modal did) so the
restored multi-output callbacks never target missing ids. The Next callback
receives every registered State, but the server persists only the fields of the
step being left (None from not-rendered ids must never overwrite the draft).

Internal key (in CATEGORIES) -> draft key, plus the dependency graph: when a step's
saved values change, its dependents are marked needs_review.

The step -> form-component mapping (which input id feeds which draft field) lives in ONE
place only: onboarding_wizard_callbacks._raw_step_values. A second copy used to live here
(STEP_FIELDS); nothing read it and it had drifted from the real mapping, so it was removed.
"""
from __future__ import annotations

from app.dash_apps.pages.setup_wizard import CATEGORIES, step_label

# Display label -> internal key (as listed in CATEGORIES)
STEP_KEYS = {
    "Instructions": None,                    # read-only page: never saved, never gates navigation
    "Society Details": "society_details",
    "Administrator": "administrator",
    "Legal Regime Selection": "legal_regime",
    "Funds": "funds",
    "TAN & TDS Rates": "tds",
    "GSTIN & GST Rate": "gst",
    "Apartment Charges": "apartment",
    "Vendor Charges": "vendor",
    "Accounts Heads": "accounts",
    "Brought Forward": "brought_forward",
    "Review": "review",
}
assert set(STEP_KEYS) == set(CATEGORIES), "STEP_KEYS must cover every wizard step"


def draft_key(cat: str):
    """CATEGORIES entry -> key used in the draft / step_statuses (None for Instructions)."""
    return STEP_KEYS.get(cat)


def status_of(statuses: dict, cat: str) -> str:
    """Rail status for one wizard step, looked up by its draft key. Instructions counts as done."""
    k = draft_key(cat)
    if k is None:
        return "done"
    return ((statuses or {}).get(k) or {}).get("status", "todo")

# When upstream changes, mark these dependents needs_review (only if values changed).
DEPENDS = {
    "society_details": ["legal_regime", "funds", "tds", "gst", "apartment"],
    "legal_regime": ["tds", "gst", "funds"],
    "funds": ["apartment", "brought_forward"],
    "apartment": ["brought_forward"],
    "brought_forward": ["review"],
}

# Skipped when (draft_key -> condition key in legal_regime answers)
SKIPPED_WHEN = {
    "tds": "central_tds",
    "gst": "central_gst",
}

def draft_get(draft: dict, dotted: str, default=None):
    """Read a dotted path out of the draft (e.g. "society.address")."""
    cur = draft or {}
    for part in dotted.split("."):
        if not isinstance(cur, dict):
            return default
        cur = cur.get(part)
        if cur is None:
            return default
    return cur


def step_label_for(key: str) -> str:
    return step_label(key)
