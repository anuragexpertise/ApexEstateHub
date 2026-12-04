"""Phase 3 Item 13 follow-up: audit actor context coverage gaps.

Confirmed:
- Flask HTTP requests (incl. Dash callbacks): `before_request` in app/__init__.py:229
  calls set_actor() from flask_login.current_user. Dash callbacks are HTTP POSTs
  handled by Flask, so they go through before_request. ACTOR IS SET. ✓
- Background threads (scheduler): run as daemon threads with no Flask request
  context. set_actor() is never called. get_actor() returns (None, None).
  PostgreSQL session variables are RESET to NULL on connection checkout.
  ACTOR IS NOT SET. ✗

Gaps listed below; no code change claimed without a separate decision.
"""

import threading

import pytest

ac = pytest.importorskip("app.security.audit_context")


def test_actor_none_outside_request_context():
    """get_actor() returns (None, None) when no Flask request context —
    which is the state of background scheduler threads."""
    ac.clear_actor()
    assert ac.get_actor() == (None, None)


def test_actor_none_in_background_thread():
    """A background thread that never calls set_actor() sees (None, None)."""
    result = {}

    def worker():
        result["actor"] = ac.get_actor()

    t = threading.Thread(target=worker)
    t.start()
    t.join()
    assert result["actor"] == (None, None)


def test_set_actor_is_thread_local():
    """set_actor() is per-thread (threading.local), so one thread's actor
    never leaks into another — confirmed design, not a bug."""
    ac.set_actor(42, "admin")
    assert ac.get_actor() == (42, "admin")

    result = {}

    def worker():
        result["actor"] = ac.get_actor()

    t = threading.Thread(target=worker)
    t.start()
    t.join()
    assert result["actor"] == (None, None)  # background thread has no actor
