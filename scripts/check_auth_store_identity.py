#!/usr/bin/env python3
"""
CI gate: ban reading identity keys from the client-editable `auth-store`.

`auth-store` is a Dash dcc.Store that lives in browser localStorage and can be
edited via devtools. Identity (role, society_id, apartment_id, linked_id,
user_id, user_type, vendor_id, security_id) must come from the server session
(`get_current_*()` / `get_server_auth()`), never from auth-store. A forged
auth-store can otherwise switch a caller's tenant, role, or unit.

This script walks every Dash callback in app/dash_apps/callbacks/ and flags any
read of an identity key from a parameter (or a direct alias of it) that is
bound to `State("auth-store", "data")`, unless that value has first been passed
through `get_server_auth(...)` (which overwrites identity keys with
server-resolved values).

A small reviewed allowlist covers functions that are legitimately pre-session
login/display mechanics (already in check_callback_guards.PUBLIC_CALLBACKS) and
read identity only for branding/routing, not for authorization or tenant
scoping.

Run:  python3 scripts/check_auth_store_identity.py
Exits 1 (and prints every offending file:function:line) on a violation.
"""
from __future__ import annotations

import ast
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
CALLBACKS_DIR = ROOT / "app" / "dash_apps" / "callbacks"

IDENTITY_KEYS = frozenset({
    "role", "society_id", "apartment_id", "linked_id", "user_id",
    "user_type", "vendor_id", "security_id",
})

# Reviewed, read-only display / pre-session login mechanics. These read
# identity from auth-store only for branding or routing and never gate a
# write or a cross-tenant read. Add here only with a matching review.
ALLOWLIST: dict[str, frozenset[str]] = {
    "shell_callbacks.py": frozenset({"inject_stage2"}),
}


def _dec_name(dec: ast.expr) -> str | None:
    node = dec.func if isinstance(dec, ast.Call) else dec
    if isinstance(node, ast.Name):
        return node.id
    if isinstance(node, ast.Attribute):
        return node.attr
    return None


def _auth_store_param_index(decorator_list: list[ast.expr]) -> int | None:
    """Positional index (among Inputs+States, Outputs excluded) of the
    State("auth-store", "data") argument within the @app.callback(...) call,
    or None."""
def _dash_call_kind(arg: ast.expr) -> str | None:
    """'Output' / 'Input' / 'State' for a dash Output/Input/State call, else None."""
    func = arg.func if isinstance(arg, ast.Call) else None
    if isinstance(func, ast.Name):
        return func.id if func.id in ("Output", "Input", "State") else None
    if isinstance(func, ast.Attribute):
        return func.attr if func.attr in ("Output", "Input", "State") else None
    return None


def _auth_store_param_index(decorator_list: list[ast.expr]) -> int | None:
    """Positional index (among Inputs+States, Outputs excluded) of the
    State("auth-store", "data") argument within the @app.callback(...) call,
    or None."""
    callback_call = None
    for dec in decorator_list:
        if isinstance(dec, ast.Call) and _dash_call_kind(dec) is None \
                and isinstance(dec.func, ast.Attribute) and dec.func.attr == "callback":
            callback_call = dec
            break
    if callback_call is None:
        return None
    position = 0
    for arg in callback_call.args:
        kind = _dash_call_kind(arg)
        if kind is None:
            continue
        if kind == "Output":
            continue            # outputs are not passed as function args
        if not arg.args or not isinstance(arg.args[0], ast.Constant):
            position += 1
            continue
        if _is_data_state(arg):
            return position
        position += 1
    return None


def _is_data_state(arg: ast.Call) -> bool:
    """True when `arg` is a State("auth-store", "data") call (positional or
    keyword form)."""
    if _dash_call_kind(arg) != "State":
        return False
    if not arg.args or not isinstance(arg.args[0], ast.Constant) \
            or arg.args[0].value != "auth-store":
        return False
    # second positional arg "data", or keyword data="data"
    if len(arg.args) >= 2 and isinstance(arg.args[1], ast.Constant) \
            and arg.args[1].value == "data":
        return True
    return any(isinstance(k, ast.keyword) and k.arg == "data"
               and isinstance(k.value, ast.Constant) and k.value.value == "data"
               for k in arg.keywords)


def _check_function(fn: ast.FunctionDef, auth_param_index: int | None,
                    violations: list[str]) -> None:
    """Scan one callback body for raw auth-store identity reads."""
    if auth_param_index is None:
        return
    args = fn.args.args
    if auth_param_index >= len(args):
        return
    raw_name = args[auth_param_index].arg
    if not raw_name:
        return

    raw: set[str] = {raw_name}

    for node in ast.walk(fn):
        # Alias: x = auth  (x becomes raw)
        if isinstance(node, ast.Assign):
            if (len(node.targets) == 1
                    and isinstance(node.targets[0], ast.Name)
                    and isinstance(node.value, ast.Name)
                    and node.value.id in raw):
                raw.add(node.targets[0].id)
            # Sanitize: auth = get_server_auth(auth)  (auth becomes clean)
            val = node.value
            if (isinstance(val, ast.Call) and isinstance(val.func, ast.Name)
                    and val.func.id == "get_server_auth"):
                for t in node.targets:
                    if isinstance(t, ast.Name):
                        raw.discard(t.id)
        # Read: var.get("role") / var["role"] / var.get("society_id", ...)
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) \
                and node.func.attr == "get" and node.args:
                var = node.func.value
                key = node.args[0]
                if (isinstance(var, ast.Name) and var.id in raw
                        and isinstance(key, ast.Constant)
                        and isinstance(key.value, str)
                        and key.value in IDENTITY_KEYS):
                    violations.append(f"{fn.lineno}: {var.id}.get({key.value!r}) "
                                      f"reads identity from raw auth-store")
        if isinstance(node, ast.Subscript) and isinstance(node.value, ast.Name):
            key = node.slice
            if isinstance(key, ast.Constant) and isinstance(key.value, str) \
                    and key.value in IDENTITY_KEYS and node.value.id in raw:
                violations.append(f"{fn.lineno}: {node.value.id}[{key.value!r}] "
                                  f"reads identity from raw auth-store")


def check_file(path: Path) -> list[str]:
    violations: list[str] = []
    allowlisted = ALLOWLIST.get(path.name, frozenset())
    try:
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
    except SyntaxError as exc:
        return [f"{path.name}: parse error: {exc}"]
    for node in ast.walk(tree):
        if not isinstance(node, ast.FunctionDef):
            continue
        if node.name in allowlisted:
            continue
        is_callback = any(
            isinstance(d, ast.Call) and isinstance(d.func, ast.Attribute)
            and d.func.attr == "callback" for d in node.decorator_list)
        if not is_callback:
            continue
        idx = _auth_store_param_index(node.decorator_list)
        _check_function(node, idx, violations)
    return [f"{path.name}:{v}" for v in violations]


def main() -> int:
    all_violations: list[str] = []
    total_files = 0
    for path in sorted(CALLBACKS_DIR.glob("*.py")):
        if path.name == "__init__.py":
            continue
        total_files += 1
        all_violations.extend(check_file(path))

    if all_violations:
        print(f"❌ {len(all_violations)} auth-store identity read(s) found "
              f"(across {total_files} callback files checked):")
        for v in all_violations:
            print(f"   {v}")
        print(
            "\nIdentity keys (role, society_id, apartment_id, linked_id, user_id, "
            "user_type, vendor_id, security_id) must never be read from raw "
            "auth-store. Resolve them server-side with get_current_*() or pass "
            "the value through get_server_auth() first. Reviewed display/login "
            "mechanics may be added to ALLOWLIST in this script.")
        return 1
    print(f"✓ No auth-store identity reads outside the reviewed allowlist "
          f"({total_files} callback files checked).")
    return 0


if __name__ == "__main__":
    sys.exit(main())
