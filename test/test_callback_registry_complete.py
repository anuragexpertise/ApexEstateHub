"""Every callbacks/*_callbacks.py module that defines a top-level register_*(app) must be listed in CALLBACK_MODULES,
otherwise its layout buttons silently do nothing (debug_callbacks.py was once left out this way). Source-level check:
no app, no database."""
import ast
import pathlib
import re

CB_DIR = pathlib.Path(__file__).resolve().parent.parent / "app" / "dash_apps" / "callbacks"


def _registered():
    src = (CB_DIR / "__init__.py").read_text(encoding="utf-8")
    block = src[src.index("CALLBACK_MODULES = ["):]
    block = block[:block.index("\n    ]")]
    lines = [ln for ln in block.splitlines() if not ln.strip().startswith("#")]
    return set(re.findall(r'"([a-z0-9_]+_callbacks)"', "\n".join(lines)))


def _modules_with_register_app():
    found = set()
    for f in CB_DIR.glob("*_callbacks.py"):
        tree = ast.parse(f.read_text(encoding="utf-8"))
        for node in tree.body:
            if isinstance(node, ast.FunctionDef) and node.name.startswith("register_"):
                # a factory that needs more than `app` (see document_actions.py) is driven by a wrapper module
                required = [a for a in node.args.args[1:] if True][: len(node.args.args) - 1 - len(node.args.defaults)]
                if not required:
                    found.add(f.stem)
    return found


def test_every_register_module_is_listed():
    missing = sorted(_modules_with_register_app() - _registered())
    assert not missing, f"callback modules with register_*(app) not in CALLBACK_MODULES: {missing}"


def test_every_listed_module_exists():
    present = {f.stem for f in CB_DIR.glob("*.py")}
    ghost = sorted(_registered() - present)
    assert not ghost, f"CALLBACK_MODULES lists modules that do not exist: {ghost}"
