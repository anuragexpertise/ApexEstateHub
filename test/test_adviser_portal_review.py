# test/test_adviser_portal_review.py
"""
Adviser portal review: the export file is safe to open and never silently incomplete, and the portal tells an adviser the TRUE
reason their access is closed. Hermetic: no database (db._execute is stubbed).
"""
import csv
import io
from datetime import date, timedelta

import dash_bootstrap_components as dbc
import pytest

from app.dash_apps.pages import adviser_portal as portal
from app.security import adviser_access as aa
from app.services import adviser_export as ae

TODAY = date(2026, 12, 20)


# ── export: spreadsheet formulas ─────────────────────────────────────────────────────────────────────────────────
@pytest.mark.parametrize("raw", ["=HYPERLINK(\"http://x\",\"y\")", "+1+1", "-2+3", "@SUM(A1)", "\t=1", "\r=1"])
def test_safe_cell_neutralises_formula_starts(raw):
    assert ae._safe_cell(raw) == "'" + raw


@pytest.mark.parametrize("ok", ["Flat F-1", "Vendor #4", "journal", "", None, 50, date(2026, 1, 1)])
def test_safe_cell_leaves_everything_else_alone(ok):
    assert ae._safe_cell(ok) == ok


class _Db:
    """Answers the four statements ledger_csv makes."""

    def __init__(self, ledger):
        self.ledger, self.logged = ledger, None

    def _execute(self, sql, params=None, fetch_one=False, fetch_all=False):
        if "FROM users" in sql:
            return {"name": "CA Rao"}
        if "FROM societies" in sql:
            return {"name": "Apex Heights"}
        if "FROM transactions" in sql:
            return self.ledger[: params[1]]                    # honours the LIMIT the service asks for
        if "INSERT INTO export_log" in sql:
            self.logged = params
            return {"id": 1}
        raise AssertionError(sql)


def _line(i, particulars="Maintenance"):
    return {"id": i, "trx_date": date(2026, 4, 1), "entry_side": "Dr", "account": "Society Charges",
            "amount": 10, "mode": "cash", "particulars": particulars}


@pytest.fixture
def as_ca(monkeypatch):
    monkeypatch.setattr(aa, "in_force", lambda uid: {"appointment_id": 1, "kind": "ca", "society_id": 1})


def test_export_neutralises_formula_in_free_text(monkeypatch, as_ca):
    stub = _Db([_line(1, '=cmd|" /c calc"!A1'), _line(2, "Flat F-1")])
    monkeypatch.setattr(ae, "db", stub)
    _name, data, rows = ae.ledger_csv(7)
    text = data.decode("utf-8-sig")
    assert rows == 2
    assert "'=cmd" in text and ",=cmd" not in text and '"=cmd' not in text
    assert "Flat F-1" in text


def test_export_that_fits_has_no_incomplete_note(monkeypatch, as_ca):
    stub = _Db([_line(i) for i in range(3)])
    monkeypatch.setattr(ae, "db", stub)
    _n, data, rows = ae.ledger_csv(7)
    assert rows == 3 and "INCOMPLETE" not in data.decode("utf-8-sig")
    assert stub.logged[4] == 3 and "truncated_at" not in stub.logged[3]       # params: ..., kind, scope_json, row_count, ...


def test_export_longer_than_the_cap_says_so_in_the_file_and_the_log(monkeypatch, as_ca):
    monkeypatch.setattr(ae, "MAX_ROWS", 5)
    stub = _Db([_line(i) for i in range(9)])
    monkeypatch.setattr(ae, "db", stub)
    _n, data, rows = ae.ledger_csv(7)
    table = list(csv.reader(io.StringIO(data.decode("utf-8-sig"))))
    assert rows == 5
    assert table[0][0].startswith("Prepared for CA Rao") and table[1][0].startswith("INCOMPLETE") and table[2][0] == "id"
    assert len(table) == 3 + 5
    assert stub.logged[4] == 5 and '"truncated_at": 5' in stub.logged[3]


def test_export_exactly_at_the_cap_is_not_flagged_incomplete(monkeypatch, as_ca):
    monkeypatch.setattr(ae, "MAX_ROWS", 5)
    monkeypatch.setattr(ae, "db", _Db([_line(i) for i in range(5)]))
    _n, data, rows = ae.ledger_csv(7)
    assert rows == 5 and "INCOMPLETE" not in data.decode("utf-8-sig")


# ── portal: the reason access is closed ──────────────────────────────────────────────────────────────────────────
def _appt(**kw):
    base = {"active": True, "revoked_at": None, "revoked_reason": None,
            "term_start": TODAY - timedelta(days=10), "term_end": TODAY + timedelta(days=10)}
    base.update(kw)
    return base


def test_no_appointment_is_not_blamed_on_signatures():
    msg = portal._closed_message(None, TODAY)
    assert "No appointment" in msg and "signed" not in msg


def test_future_term_says_when_it_starts_not_that_it_is_unsigned():
    msg = portal._closed_message(_appt(term_start=TODAY + timedelta(days=3), term_end=TODAY + timedelta(days=90)), TODAY)
    assert "starts on 23 Dec 2026" in msg and "signed" not in msg


def test_ended_term_says_ended_even_if_the_job_has_not_run_yet():
    msg = portal._closed_message(_appt(term_end=TODAY - timedelta(days=1)), TODAY)
    assert "ended on 19 Dec 2026" in msg and "renew" in msg


def test_term_ended_by_the_job_says_ended():
    msg = portal._closed_message(_appt(active=False, revoked_at=TODAY, revoked_reason="Term ended",
                                       term_end=TODAY - timedelta(days=1)), TODAY)
    assert "ended on" in msg and "revoked" not in msg


def test_revoked_inside_the_term_says_revoked():
    msg = portal._closed_message(_appt(active=False, revoked_at=TODAY, revoked_reason="Conflict of interest"), TODAY)
    assert "revoked" in msg and "ended" not in msg


def test_in_term_but_unsealed_says_not_signed():
    assert "not been signed" in portal._closed_message(_appt(), TODAY)


# ── portal: resolutions list ─────────────────────────────────────────────────────────────────────────────────────
def test_clip_marks_a_cut_and_leaves_short_text_alone():
    assert portal._clip("short") == "short" and portal._clip(None) == ""
    cut = portal._clip("x" * 300)
    assert cut.endswith("\u2026") and len(cut) == portal._DECISION_CHARS + 1


def test_portal_page_for_a_closed_login_uses_the_precise_message(monkeypatch):
    monkeypatch.setattr(portal.aa, "in_force", lambda uid: None)
    monkeypatch.setattr(portal.aa, "appointment",
                        lambda uid: _appt(term_start=portal.today_ist() + timedelta(days=5), term_end=portal.today_ist() + timedelta(days=60)))
    page = portal.adviser_portal_page(7, 1)
    alerts = [c for c in page.children if isinstance(c, dbc.Alert)]
    assert alerts and "starts on" in alerts[0].children


# ── callback: button is disabled while the export runs; a capped file warns ──────────────────────────────────────
class _FakeApp:
    def __init__(self):
        self.fns, self.kw = {}, {}

    def callback(self, *_a, **kw):
        def deco(f):
            self.fns[f.__name__], self.kw[f.__name__] = f, kw
            return f
        return deco


def _register(monkeypatch):
    from app.dash_apps.callbacks import adviser_portal_callbacks as apc
    monkeypatch.setattr(apc, "get_current_user_id", lambda: 7)
    monkeypatch.setattr(apc, "get_current_user_role", lambda: "adviser")
    app = _FakeApp()
    apc.register_adviser_portal_callbacks(app)
    raw = getattr(app.fns["adviser_export"], "__wrapped__", app.fns["adviser_export"])
    return apc, app, raw


def test_export_button_is_disabled_while_running(monkeypatch):
    _apc, app, _raw = _register(monkeypatch)
    running = app.kw["adviser_export"]["running"]
    assert len(running) == 1 and running[0][1:] == (True, False)
    assert running[0][0].component_id == "adv-export-btn" and running[0][0].component_property == "disabled"


def test_capped_export_shows_a_warning_not_a_success(monkeypatch):
    apc, _app, raw = _register(monkeypatch)
    monkeypatch.setattr(apc.ae, "ledger_csv", lambda uid: ("l.csv", b"x", apc.ae.MAX_ROWS))
    _dl, msg = raw(1)
    assert msg.color == "warning" and "incomplete" in msg.children


def test_normal_export_still_shows_success(monkeypatch):
    apc, _app, raw = _register(monkeypatch)
    monkeypatch.setattr(apc.ae, "ledger_csv", lambda uid: ("l.csv", b"x", 12))
    _dl, msg = raw(1)
    assert msg.color == "success" and "12 lines exported and logged" in msg.children
