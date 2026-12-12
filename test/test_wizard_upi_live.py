"""The society's UPI handle in the setup wizard: validation, save, and what the Accounts step shows."""
import json
import os

import pytest

from test.live_db_gate import LIVE_DB_REASON, live_db_enabled

psycopg2 = pytest.importorskip("psycopg2")
pytestmark = pytest.mark.skipif(not live_db_enabled(), reason=LIVE_DB_REASON)

SOC = 1


@pytest.fixture()
def cur():
    c = psycopg2.connect(host=os.getenv("PGHOST"), port=os.getenv("PGPORT", "5432"), dbname=os.getenv("PGDATABASE"),
                         user=os.getenv("PGUSER"), password=os.getenv("PGPASSWORD"), sslmode=os.getenv("PGSSLMODE", "prefer"))
    k = c.cursor()
    k.execute("SELECT 1 FROM information_schema.columns WHERE table_name='societies' AND column_name='upi_vpa'")
    if not k.fetchone():
        c.close()
        pytest.skip("societies.upi_vpa is not installed (alter_002_receipt_payment_hardening.sql)")
    yield k
    c.rollback()
    c.close()


def test_the_wizard_refuses_a_malformed_handle_and_accepts_a_good_one_or_none():
    from app.services import onboarding_service as ob
    base = {"calc_start": "2026-04-01"}
    for bad in ("societyname", "a@b", "two@@bank", "with space@bank", "name@"):
        errors = ob.validate_step("accounts", {"accounts": dict(base, upi_vpa=bad)}, SOC)
        assert any("UPI handle" in e for e in errors), bad
    for good in ("society@okbank", "apex.estate-1@ybl", "", None, "  "):
        assert not any("UPI handle" in e for e in ob.validate_step("accounts", {"accounts": dict(base, upi_vpa=good)}, SOC)), good


def test_saving_sets_trims_and_clears_the_handle(cur):
    from app.services import onboarding_service as ob
    ob._apply_upi(cur, SOC, "  society@okbank ", "  Apex RWA ")
    cur.execute("SELECT upi_vpa, upi_payee_name FROM societies WHERE id=%s", (SOC,))
    assert cur.fetchone() == ("society@okbank", "Apex RWA")
    ob._apply_upi(cur, SOC, "", "")
    cur.execute("SELECT upi_vpa, upi_payee_name FROM societies WHERE id=%s", (SOC,))
    assert cur.fetchone() == (None, None)


def test_the_database_itself_refuses_a_malformed_handle(cur):
    cur.execute("SAVEPOINT s")
    with pytest.raises(psycopg2.errors.CheckViolation):
        cur.execute("UPDATE societies SET upi_vpa='not a handle' WHERE id=%s", (SOC,))
    cur.execute("ROLLBACK TO SAVEPOINT s")


def _text(component):
    return json.dumps(component, default=lambda o: o.to_plotly_json() if hasattr(o, "to_plotly_json") else str(o))


def test_the_accounts_step_shows_the_fields_prefilled_from_what_is_saved(cur, monkeypatch):
    # the page reads through the app's own connection; make the saved value visible to it, then restore it
    from app.dash_apps.pages import setup_wizard as sw
    cur.execute("UPDATE societies SET upi_vpa='saved@okbank', upi_payee_name='Saved Payee' WHERE id=%s", (SOC,))
    cur.connection.commit()
    try:
        text = _text(sw.render_category_content("Accounts Heads", society_id=SOC, is_current=True))
        assert "sw-upi-vpa" in text and "sw-upi-payee" in text
        assert "saved@okbank" in text and "Saved Payee" in text
    finally:
        cur.execute("UPDATE societies SET upi_vpa=NULL, upi_payee_name=NULL WHERE id=%s", (SOC,))
        cur.connection.commit()


def test_a_draft_takes_precedence_over_what_is_saved(cur, monkeypatch):
    from app.dash_apps.pages import setup_wizard as sw
    from app.services import onboarding_service as ob
    monkeypatch.setattr(ob, "load_draft", lambda sid: {"accounts": {"upi_vpa": "draft@ybl", "upi_payee": "Draft Payee"}})
    text = _text(sw.render_category_content("Accounts Heads", society_id=SOC, is_current=False))
    assert "draft@ybl" in text and "Draft Payee" in text
