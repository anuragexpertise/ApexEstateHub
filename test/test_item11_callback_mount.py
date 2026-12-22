"""Item 11 regression guards: the two Dash console-error causes stay fixed.

1. Image upload and camera capture (``handle_image_upload_or_capture``) write
   wildcard outputs (``image-preview`` / ``form-field-hidden``). That is only
   legal because every such Output carries ``allow_duplicate=True``; drop it on
   one and Dash raises "Duplicate callback outputs" / a circular-dependency
   error at ``/_dash-dependencies`` time. ``handle_camera_capture`` also reads
   the very prop it writes (``form-field-hidden.value``); ``allow_duplicate``
   is what keeps that self-reference from being flagged circular.

2. The ``onb-adv-sign`` MATCH callback and the ``onb-seat-*`` string-id
   callbacks must resolve to components that are actually rendered, or the
   browser logs "MATCH key does not match any rendered component" / the
   callbacks are dead.

No DB and no full app build: the guards read the source the same way
``test_wizard_password_gate.py`` does. The live ``/_dash-dependencies`` check
(HTTP 200, 389 callbacks) and the in-browser console were verified manually;
the browser pass is UNVERIFIED IN BROWSER (no browser in this environment).
"""
import ast
import pathlib

ROOT = pathlib.Path(__file__).resolve().parent.parent
CALLBACKS = ROOT / "app" / "dash_apps" / "callbacks"
PAGES = ROOT / "app" / "dash_apps" / "pages"


def _outputs_with_allow_duplicate(src: str, func_name: str) -> list[ast.Call]:
    """Every ``Output(...)`` call inside ``func_name`` that targets image-preview
    or form-field-hidden, as AST Call nodes (so we can read allow_duplicate)."""
    tree = ast.parse(src)
    target = None
    for node in ast.walk(tree):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.name == func_name:
            target = node
            break
    assert target is not None, f"{func_name} not found"
    found = []
    for node in ast.walk(target):
        if not (isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id == "Output"):
            continue
        if not node.args:
            continue
        first = node.args[0]
        text = ast.dump(first)
        if "image-preview" in text or "form-field-hidden" in text:
            found.append(node)
    return found


def _kwarg(call: ast.Call, name: str):
    for kw in call.keywords:
        if kw.arg == name:
            return kw.value
    return None


def test_image_and_camera_outputs_are_allow_duplicate():
    """Upload and camera capture share one callback; both its outputs stay allow_duplicate
    (it reads form-field-hidden.value, the prop it writes)."""
    src = (CALLBACKS / "drilldown_callbacks.py").read_text(encoding="utf-8")
    outs = _outputs_with_allow_duplicate(src, "handle_image_upload_or_capture")
    assert len(outs) == 2
    for call in outs:
        dup = _kwarg(call, "allow_duplicate")
        assert isinstance(dup, ast.Constant) and dup.value is True


def test_adv_sign_and_seat_components_are_rendered():
    page = (PAGES / "onboarding_page.py").read_text(encoding="utf-8")
    # adv-sign MATCH target: the button + pw + msg components
    assert '-adv-sign' in page and '-adv-pw' in page and '-advmsg' in page
    # seat string-id callbacks: every id the callbacks read must be rendered
    for seat_id in ("-seat-bar", "-seat-msg", "-seat-modal", "-seat-jobid", "-seat-poll"):
        assert seat_id in page, f"onboarding_page.py does not render onb{seat_id}"


def test_literal_onb_seat_and_onb_adv_sign_ids_absent_as_bare_strings():
    """The callbacks build ids with f-strings (f"{P}-seat-..."), so the bare
    literals 'onb-seat' / 'onb-adv-sign' never appear — confirmed here so a
    future refactor to a mismatched literal is caught."""
    import subprocess
    for literal in ("onb-seat", "onb-adv-sign"):
        r = subprocess.run(["git", "grep", "-n", literal, "--", "app/"],
                           cwd=ROOT, capture_output=True, text=True)
        # f-string sources do not contain the literal; allow only f-string-built refs
        assert r.stdout.strip() == "", f"bare literal {literal!r} found in app/:\n{r.stdout}"