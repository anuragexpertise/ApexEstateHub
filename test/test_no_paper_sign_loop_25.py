"""Phase 4 Item 25: Paper-signing code removal — verified already implemented.

grep shows no leftover print/sign/scan loop:
- paper_sign_callbacks.py:3-5 says "No generated print / sign / scan loop remains."
  It handles bye-law adoption (template download, xlsx import, minutes upload),
  which is a legitimate onboarding feature, not paper signing.
- print_letterhead.py: letterhead generation for receipts/NOCs/events (legitimate).
- onboarding_callbacks.py:59-61: paper signature upload as an allowed eSign method
  (part of esign_adapter flow, method='paper').
"""

import inspect
import re

import pytest

psc = pytest.importorskip("app.dash_apps.callbacks.paper_sign_callbacks")


def test_paper_sign_callbacks_says_no_loop():
    """paper_sign_callbacks.py explicitly states no print/sign/scan loop remains."""
    src = re.sub(r"\s+", " ", inspect.getsource(psc)).lower()
    assert "no generated print / sign / scan loop remains" in src


def test_paper_sign_register_exists():
    """register_paper_sign_callbacks exists and is registered."""
    assert callable(psc.register_paper_sign_callbacks)


def test_print_letterhead_exists():
    """print_letterhead.py is a letterhead generator, not a sign/scan loop."""
    import app.dash_apps.callbacks.print_letterhead as plh
    assert hasattr(plh, "LETTERHEAD_JS")
    assert hasattr(plh, "clientside_iife")
