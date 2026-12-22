"""Journal register for the auditor: lists journals in a period with maker / checker, balanced, read-only."""
import os
from datetime import timedelta
from decimal import Decimal as D
from io import BytesIO

import psycopg2
import pytest

from test.live_db_gate import LIVE_DB_REASON, live_db_enabled

pytestmark = pytest.mark.skipif(not live_db_enabled(), reason=LIVE_DB_REASON)
SOC = 1
REASON = "Maintenance for Dec was booked to the wrong income head; moving it to the right one."


@pytest.fixture()
def cur():
    from psycopg2.extras import RealDictCursor
    conn = psycopg2.connect(host=os.getenv("PGHOST"), port=os.getenv("PGPORT", "5432"), dbname=os.getenv("PGDATABASE"),
                            user=os.getenv("PGUSER"), password=os.getenv("PGPASSWORD"), sslmode=os.getenv("PGSSLMODE", "prefer"))
    c = conn.cursor(cursor_factory=RealDictCursor)
    c.execute("SELECT to_regclass('correcting_journals') IS NOT NULL AS ok")
    if not c.fetchone()["ok"]:
        conn.close()
        pytest.skip("correcting_journals is not installed in this database")
    yield c
    conn.rollback()
    conn.close()


@pytest.fixture()
def db(cur):
    class _Shim:
        def _execute(self, sql, params=None, fetch_one=False, fetch_all=False):
            cur.execute(sql, params)
            if fetch_one:
                r = cur.fetchone()
                return dict(r) if r else None
            if fetch_all:
                return [dict(r) for r in cur.fetchall()]
    return _Shim()


def _v(cur, sql, a=()):
    cur.execute(sql, a)
    return list(cur.fetchone().values())[0]


def _post_correction(cur):
    cur.execute("SELECT id FROM accounts WHERE society_id=%s AND is_active AND drcr_account='Cr' AND id BETWEEN 4000 AND 4999 "
                "AND NOT EXISTS (SELECT 1 FROM accounts c WHERE c.parent_account_id=accounts.id) ORDER BY id LIMIT 2", (SOC,))
    a, b = [r["id"] for r in cur.fetchall()]
    tre = _v(cur, "SELECT user_id FROM committee_offices WHERE society_id=%s AND office_code='treasurer' AND status='active' LIMIT 1", (SOC,))
    pres = _v(cur, "SELECT user_id FROM committee_offices WHERE society_id=%s AND office_code='president' AND status='active' LIMIT 1", (SOC,))
    lines = psycopg2.extras.Json([{"acc_id": a, "side": "Dr", "amount": 321}, {"acc_id": b, "side": "Cr", "amount": 321}])
    cid = _v(cur, "SELECT fn_cj_prepare(%s,%s,fn_today_ist(),%s,'Voucher 12',%s)", (SOC, tre, REASON, lines))
    return cid, _v(cur, "SELECT fn_cj_decide(%s,%s,%s,true,'ok')", (SOC, cid, pres))


def test_register_lists_a_posted_correction_with_maker_and_checker(cur, db):
    from app.services import journal_register as jr
    from app.utils import today_ist
    cid, jid = _post_correction(cur)
    rep = jr.fetch(SOC, today_ist() - timedelta(days=1), today_ist(), db)
    j = next(x for x in rep["journals"] if x["journal_id"] == jid)
    assert j["type"] == "Correction" and j["balanced"] and j["dr"] == D("321") == j["cr"]
    assert j["prepared_by"] and j["approved_by"] and j["prepared_by"] != j["approved_by"] and j["reference"] == "Voucher 12"
    assert [l["side"] for l in j["lines"]] == ["Dr", "Cr"]
    assert rep["dr"] == rep["cr"]                                         # every journal in the period balances
    assert "Correction" in jr.summary(rep)


def test_register_respects_the_period_and_the_society(cur, db):
    from app.services import journal_register as jr
    from app.utils import today_ist
    _, jid = _post_correction(cur)
    old = jr.fetch(SOC, today_ist() - timedelta(days=400), today_ist() - timedelta(days=380), db)
    assert jid not in [j["journal_id"] for j in old["journals"]]
    other = jr.fetch(SOC + 999, today_ist() - timedelta(days=1), today_ist(), db)
    assert other["journals"] == []


def test_register_excel_has_every_line_and_the_totals(cur, db):
    from openpyxl import load_workbook
    from app.services import journal_register as jr
    from app.utils import today_ist
    _post_correction(cur)
    start, end = today_ist() - timedelta(days=1), today_ist()
    rep = jr.fetch(SOC, start, end, db)
    ws = load_workbook(BytesIO(jr.to_xlsx(rep, "Test Society", start, end))).active
    body = [r for r in ws.iter_rows(min_row=5, values_only=True) if r[3]]
    assert len(body) == sum(len(j["lines"]) for j in rep["journals"])
    assert any(r[2] == "Total" and round(r[5], 2) == float(rep["dr"]) == round(r[6], 2) for r in ws.iter_rows(min_row=5, values_only=True))


def test_register_screen_renders_and_callbacks_register(cur, db):
    import dash
    from app.dash_apps.callbacks import correcting_journal_callbacks as cb
    from app.dash_apps.pages import correcting_journals_page as pg
    from app.services import journal_register as jr
    from app.utils import today_ist
    _post_correction(cur)
    view = pg.register_view(jr.fetch(SOC, today_ist() - timedelta(days=1), today_ist(), db))
    assert "Correction" in str(view) and "Balanced" in str(view)
    assert pg.fy_start(today_ist()).month == 4
    app = dash.Dash(__name__, suppress_callback_exceptions=True)
    app.layout = dash.html.Div()
    cb.register_correcting_journal_callbacks(app)
    assert any("cj-reg-out" in k for k in app.callback_map)
