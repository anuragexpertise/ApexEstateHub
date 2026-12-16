#!/usr/bin/env python3
"""
Print where the capability policy and the portal screens disagree, and what each capability's enforce/shadow mode is.

Use it before moving a capability from shadow to enforce (see SHADOW_BY_DEFAULT in app/security/service_guard.py): each
line is a button or tab some role sees today that the policy would refuse. Read-only; touches no database.

Run:  python3 scripts/report_ui_policy_gaps.py
"""
from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.security import ui_permissions as uip  # noqa: E402
from app.security.service_guard import authz_mode  # noqa: E402


def main() -> int:
    print("Governed verbs (the screen follows the policy for the signed-in person):")
    for (entity, verb), (cap, roles) in sorted(uip.GOVERNED.items()):
        print(f"  {entity:<16} {verb:<5} <- {cap:<26} mode={authz_mode(cap):<8} session roles: {', '.join(sorted(roles))}")
    gaps = uip.ui_policy_gaps()
    print(f"\nPolicy stricter than the screens ({len(gaps)}):")
    for g in gaps:
        print("  -", g)
    return 0


if __name__ == "__main__":
    sys.exit(main())
