import pytest

from app.services import committee_service as cs


def test_only_president_or_admin_may_change(monkeypatch):
    monkeypatch.setattr(cs, "may_manage", lambda *a: False)
    with pytest.raises(PermissionError):
        cs.set_grievance_officer(9, "admin", 1, "G", "g@example.com", None)


def test_bad_email_is_rejected(monkeypatch):
    monkeypatch.setattr(cs, "may_manage", lambda *a: True)
    ok, _ = cs.set_grievance_officer(9, "admin", 1, "G", "bad", None)
    assert not ok
