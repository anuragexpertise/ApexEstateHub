#!/usr/bin/env python3
"""
CI check: a Dash callback that runs raw INSERT / UPDATE / DELETE SQL itself must also decide WHO may do it.

scripts/check_callback_guards.py proves every callback carries @require_session ("someone is signed in"). That is
not authorization: any signed-in role of a society (resident, vendor, guard, auditor ...) can post straight to
/dashboard/_dash-update-component and reach a callback body that the UI never shows them. This check closes the most
direct version of that gap: a callback body that writes with a literal SQL statement and contains no sign of a role or
capability decision.

A callback passes when its decorators or its body mention any of GUARD_TOKENS (a role read from the server session, a
capability check, the drill-down permission matrix, ...). Callbacks that write only rows owned by the signed-in user
are listed in USER_SCOPED with the reason, and every entry must say why it is safe on its own.

This is a static, structural check, like check_callback_guards.py. It does not prove the guard is the RIGHT one; that
stays a per-callback review. It stops a new raw-SQL writer from shipping with no guard at all.

Run:  python3 scripts/check_writer_guards.py
Exits 1 and prints file:line function for every unguarded writer outside the allowlist.
"""
from __future__ import annotations

import ast
import re
import sys
from pathlib import Path

CALLBACKS_DIR = Path(__file__).resolve().parent.parent / "app" / "dash_apps" / "callbacks"

WRITE_SQL = re.compile(r"^\s*(INSERT|UPDATE|DELETE)\b", re.IGNORECASE)

# Any one of these in a callback's decorators or body counts as "the callback decides who may do this".
GUARD_TOKENS = (
    "get_current_user_role",     # role from the signed server session (never auth-store)
    "require_action",            # capability decorator (service_guard)
    "service_guard",
    "authorize(",                # pure capability decision
    "ensure(",
    "check(",
    "blocks(",
    "_perms_for",                # drill-down new/view/edit/delete matrix
    "policy.can",
    "can_do(",
    "_require_admin",
    "_admin_scope",
    "_admin_only",
)

# (file, function) -> why it needs no role check. Keep this short; every entry is reviewed.
USER_SCOPED: dict[tuple[str, str], str] = {
    ("shell_callbacks.py", "_mark_notification_read"):
        "UPDATE ... WHERE id = :nid AND user_id = :uid: only the signed-in user's own notification row",
    ("shell_callbacks.py", "_mark_all_read"):
        "UPDATE ... WHERE user_id = :uid: only the signed-in user's own notification rows",
}


def _first_arg_sql(call: ast.Call) -> str | None:
    """The literal text of a call's first argument when it is a string or f-string, else None."""
    if not call.args:
        return None
    arg = call.args[0]
    if isinstance(arg, ast.Constant) and isinstance(arg.value, str):
        return arg.value
    if isinstance(arg, ast.JoinedStr):
        return "".join(p.value for p in arg.values if isinstance(p, ast.Constant) and isinstance(p.value, str))
    return None


def _writes_sql(fn: ast.AST) -> bool:
    for node in ast.walk(fn):
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr == "_execute":
            sql = _first_arg_sql(node)
            if sql and WRITE_SQL.match(sql):
                return True
    return False


def find_unguarded(callbacks_dir: Path = CALLBACKS_DIR) -> list[tuple[str, int, str]]:
    bad: list[tuple[str, int, str]] = []
    for path in sorted(callbacks_dir.glob("*.py")):
        src = path.read_text(encoding="utf-8")
        tree = ast.parse(src)
        for fn in ast.walk(tree):
            if not isinstance(fn, (ast.FunctionDef, ast.AsyncFunctionDef)):
                continue
            decorators = [ast.get_source_segment(src, d) or "" for d in fn.decorator_list]
            if not any("callback" in d for d in decorators):
                continue
            if not _writes_sql(fn):
                continue
            text = "\n".join(decorators) + "\n" + (ast.get_source_segment(src, fn) or "")
            if any(tok in text for tok in GUARD_TOKENS):
                continue
            if (path.name, fn.name) in USER_SCOPED:
                continue
            bad.append((path.name, fn.lineno, fn.name))
    return bad


def main() -> int:
    bad = find_unguarded()
    if not bad:
        print(f"OK: every callback that writes raw SQL decides who may ({len(USER_SCOPED)} user-scoped exemptions).")
        return 0
    print("Callbacks that write raw SQL with no role or capability check:", file=sys.stderr)
    for name, line, fn in bad:
        print(f"  {name}:{line}  {fn}", file=sys.stderr)
    print("\nAdd a server-side check (get_current_user_role(), require_action, authorize ...) or, if the callback only "
          "touches rows owned by the signed-in user, list it in USER_SCOPED with the reason.", file=sys.stderr)
    return 1


if __name__ == "__main__":
    sys.exit(main())
