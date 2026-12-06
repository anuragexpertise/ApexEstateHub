"""app/services/asset_deposit_service.py and the _save_* handlers that delegate to it.

Part 1 needs no database: a recording fake proves bad input is refused BEFORE any SQL runs, and that the society id from
the session -- never anything in the form -- is what reaches the database.
Part 2 is live (real throwaway Postgres, rolled back; see test/live_db_gate.py).
"""
import os
from datetime import date, timedelta

import pytest

from app.services import asset_deposit_service as svc
from test.live_db_gate import LIVE_DB_REASON, live_db_enabled

TODAY = date.today()
BUY = (TODAY - timedelta(days=90)).isoformat()
SELL = (TODAY - timedelta(days=3)).isoformat()


class Rec:
    """Records every statement; `owned` says whether the ownership probe finds the row."""

    def __init__(self, owned=True, result=None):
        self.calls, self.owned, self.result = [], owned, result or {}

    def _execute(self, sql, params=None, fetch_one=False, fetch_all=False):
        self.calls.append((sql, params))
        if sql.lstrip().upper().startswith("SELECT 1 AS OK"):
            return {"ok": 1} if self.owned else None
        return self.result


def sql_run(db):
    return [c for c in db.calls if "fn_" in c[0]]


# ── part 1: no database ───────────────────────────────────────────────────────────────────────────────────────
def test_every_flow_needs_a_server_side_session():
    db = Rec()
    for fn, data in ((svc.buy_asset, {"asset_name": "x"}), (svc.dispose_asset, {"asset_id": 1}),
                     (svc.buy_deposit, {"deposit_name": "x"}), (svc.dispose_deposit, {"deposit_id": 1})):
        ok, msg, _ = fn(db, None, 5, data)
        assert not ok and "sign in" in msg
        ok, msg, _ = fn(db, 1, None, data)
        assert not ok and "sign in" in msg
    assert db.calls == []


def test_disposal_of_a_row_that_is_not_the_societys_is_refused_before_any_write():
    for fn, key in ((svc.dispose_asset, "asset_id"), (svc.dispose_deposit, "deposit_id")):
        db = Rec(owned=False)
        ok, msg, _ = fn(db, 7, 1, {key: 42, "sale_value": 1000, "sale_date": SELL, "mode": "bank"})
        assert (ok, msg.endswith("not found")) == (False, True)
        assert sql_run(db) == [], "the SQL disposal function must not even be called"
        assert db.calls[0][1] == (42, 7), "the probe is scoped by the session's society id"


def test_the_session_society_not_form_data_reaches_the_sql_function():
    db = Rec()
    svc.dispose_asset(db, 7, 1, {"asset_id": 42, "sale_value": 1000, "sale_date": SELL, "mode": "bank", "society_id": 999})
    sql, params = sql_run(db)[0]
    assert params[-1] == 7 and 999 not in params


@pytest.mark.parametrize("data,fragment", [
    ({"asset_id": "abc", "sale_value": 10}, "Invalid asset ID"),
    ({"asset_id": 1}, "Sale value is required"),
    ({"asset_id": 1, "sale_value": "ten"}, "Invalid Sale value"),
    ({"asset_id": 1, "sale_value": -5}, "must be greater than 0"),
    ({"asset_id": 1, "sale_value": 100, "tds_amount": "abc"}, "Invalid TDS amount"),     # used to become 0 silently
    ({"asset_id": 1, "sale_value": 100, "tds_amount": 100}, "TDS amount must be less"),
    ({"asset_id": 1, "sale_value": 100, "tds_amount": -1}, "0 or more"),
    ({"asset_id": 1, "sale_value": 100, "sale_date": "31/12/2026"}, "Invalid sale date"),
    ({"asset_id": 1, "sale_value": 100, "mode": "journal"}, "not allowed"),
    ({"asset_id": 1, "sale_value": 100, "mode": "crypto"}, "not allowed"),
])
def test_dispose_asset_rejects_bad_input_without_touching_the_database(data, fragment):
    db = Rec()
    ok, msg, _ = svc.dispose_asset(db, 1, 1, data)
    assert not ok and fragment in msg
    assert db.calls == []


@pytest.mark.parametrize("data,fragment", [
    ({"asset_name": " "}, "Asset name is required"),
    ({"asset_name": "p", "purchase_value": 0}, "greater than 0"),
    ({"asset_name": "p", "purchase_value": 100}, "account is required"),
    ({"asset_name": "p", "purchase_value": 100, "acc_id": "x"}, "Invalid account"),
    ({"asset_name": "p", "purchase_value": 100, "acc_id": 1, "itc_claimed": 500}, "ITC claimed cannot exceed"),
    ({"asset_name": "p", "purchase_value": 100, "acc_id": 1, "depreciation_rate": 150}, "between 0 and 100"),
    ({"asset_name": "p", "purchase_value": 100, "acc_id": 1, "mode": "journal"}, "not allowed"),
    ({"asset_name": "p", "purchase_value": 100, "acc_id": 1, "mode": "neft"}, "not allowed"),   # expenses.mode has no neft
])
def test_buy_asset_rejects_bad_input(data, fragment):
    db = Rec()
    ok, msg, _ = svc.buy_asset(db, 1, 1, data)
    assert not ok and fragment in msg and db.calls == []


@pytest.mark.parametrize("data,fragment", [
    ({"deposit_name": ""}, "Deposit name is required"),
    ({"deposit_name": "d", "purchase_value": 100}, "account is required"),
    ({"deposit_name": "d", "purchase_value": 100, "acc_id": 1, "mode": "cash"}, "not allowed"),
    ({"deposit_name": "d", "purchase_value": 100, "acc_id": 1, "mode": "neft"}, "not allowed"),
    ({"deposit_name": "d", "purchase_value": 100, "acc_id": 1, "purchase_date": BUY, "maturity_date": "2000-01-01"},
     "Maturity date cannot be before"),
    ({"deposit_name": "d", "purchase_value": 100, "acc_id": 1, "interest_rate": 101}, "between 0 and 100"),
])
def test_buy_deposit_rejects_bad_input(data, fragment):
    db = Rec()
    ok, msg, _ = svc.buy_deposit(db, 1, 1, data)
    assert not ok and fragment in msg and db.calls == []


def test_one_purchase_call_carries_itc_and_the_rate_and_there_is_no_follow_up_update():
    db = Rec(result={"asset_id": 9, "expense_id": 3})
    ok, msg, aid = svc.buy_asset(db, 1, 4, {"asset_name": "Pump", "purchase_value": "10,000", "acc_id": 1140,
                                           "purchase_date": BUY, "itc_claimed": "900", "depreciation_rate": "12.5",
                                           "gst_disposal_liability": "99999", "mode": "bank"})
    assert ok and aid == 9 and "[[expense:3]]" in msg
    assert len(db.calls) == 1 and "fn_buy_asset" in db.calls[0][0]
    params = db.calls[0][1]
    assert params[0] == 1 and 900 in params and 99999 not in params       # the form's liability is never stored


def test_cheque_and_transaction_references_are_kept_in_the_particulars():
    db = Rec(result={"receipt_id": 5})
    svc.dispose_deposit(db, 1, 1, {"deposit_id": 2, "sale_value": 100, "sale_date": SELL, "mode": "cheque",
                                   "cheque_no": "123456", "particulars": "FD matured"})
    assert "FD matured — Cheque #123456" in sql_run(db)[0][1]


def test_a_database_error_is_returned_without_driver_noise():
    class Boom(Rec):
        def _execute(self, sql, params=None, **kw):
            if "fn_" in sql:
                raise RuntimeError("Asset already disposed\nCONTEXT:  PL/pgSQL function fn_dispose_asset line 9")
            return super()._execute(sql, params, **kw)
    ok, msg, _ = svc.dispose_asset(Boom(), 1, 1, {"asset_id": 1, "sale_value": 5, "sale_date": SELL})
    assert (ok, msg) == (False, "Asset already disposed")


def test_reversal_needs_a_reason_and_ownership():
    assert svc.reverse_disposal(Rec(), 1, 1, "asset", 3, "  ")[1] == "A reason is required to reverse a disposal"
    assert svc.reverse_disposal(Rec(), 1, 1, "vendor", 3, "x")[1] == "Unknown disposal type"
    db = Rec(owned=False)
    assert svc.reverse_disposal(db, 1, 1, "deposit", 3, "typo") == (False, "Deposit not found", None)
    assert sql_run(db) == []


def test_the_handlers_delegate_to_the_service():
    from app.dash_apps.callbacks import drilldown_callbacks as dc
    db = Rec(owned=False)
    ok, msg, _ = dc._save_asset_dispose(db, {"asset_id": 1, "sale_value": 5, "user_id": 2, "society_id": 1}, 7)
    assert not ok and msg == "Asset not found" and sql_run(db) == []


def test_editing_an_asset_cannot_mark_it_disposed_or_touch_another_societys_row(monkeypatch):
    from app.dash_apps.callbacks import drilldown_callbacks as dc

    class Edit(Rec):
        def _execute(self, sql, params=None, fetch_one=False, fetch_all=False):
            self.calls.append((sql, params))
            return {"disposed": False} if sql.startswith("SELECT disposed") else None
    db = Edit()
    ok, _m, _ = dc._save_asset(db, {"asset_name": "Pump", "disposed": True, "sale_value": 1, "sale_acc_id": 5,
                                    "depreciation_rate": "10"}, 7, True, 3)
    assert ok
    update = [c for c in db.calls if c[0].startswith("UPDATE")][0]
    assert "disposed" not in update[0] and "sale_value" not in update[0] and update[1][-2:] == (3, 7)
    assert dc._save_asset(Edit(), {"asset_name": "Pump", "depreciation_rate": "200"}, 7, True, 3)[1].startswith(
        "Depreciation rate")


# ── part 2: live ──────────────────────────────────────────────────────────────────────────────────────────────
psycopg2 = pytest.importorskip("psycopg2")
_skip = pytest.mark.skipif(not live_db_enabled(), reason=LIVE_DB_REASON)


def live(fn):
    return pytest.mark.postgres_integration(_skip(fn))


class PgDb:
    """The `db._execute` contract over one transaction; each statement runs under a savepoint so a failed one does not
    poison the rest of the test."""

    def __init__(self, conn):
        self.conn = conn

    def _execute(self, sql, params=None, fetch_one=False, fetch_all=False):
        from psycopg2.extras import RealDictCursor
        cur = self.conn.cursor(cursor_factory=RealDictCursor)
        cur.execute("SAVEPOINT svc")
        try:
            cur.execute(sql, params)
            out = None
            if cur.description:                      # fetch BEFORE releasing: RELEASE replaces the cursor's result
                out = cur.fetchone() if fetch_one else cur.fetchall() if fetch_all else None
        except Exception:
            cur.execute("ROLLBACK TO SAVEPOINT svc")
            raise
        cur.execute("RELEASE SAVEPOINT svc")
        return out if (fetch_one or fetch_all) and out is not None else ([] if fetch_all else None)


@pytest.fixture()
def pg():
    c = psycopg2.connect(host=os.getenv("PGHOST"), port=os.getenv("PGPORT", "5432"), dbname=os.getenv("PGDATABASE"),
                         user=os.getenv("PGUSER"), password=os.getenv("PGPASSWORD"), sslmode=os.getenv("PGSSLMODE", "prefer"))
    cur = c.cursor()
    cur.execute("SELECT to_regprocedure('fn_reverse_asset_disposal(integer,integer,integer,text,date)') IS NOT NULL")
    if not cur.fetchone()[0]:
        c.close()
        pytest.skip("the hardened estatehub.sql is not installed in this database")
    cur.execute("SELECT id FROM users WHERE society_id=1 AND role='admin' ORDER BY id LIMIT 1")
    admin = cur.fetchone()[0]
    yield PgDb(c), admin
    c.rollback()
    c.close()


def scalar(db, sql, params=()):
    row = db._execute(sql, params, fetch_one=True)
    return list(row.values())[0] if row else None


@live
def test_cross_society_asset_disposal_is_blocked_end_to_end(pg):
    """The reported attack: an admin of society 99999 submits the id of society 1's asset."""
    db, admin = pg
    ok, _m, aid = svc.buy_asset(db, 1, admin, {"asset_name": "Victim Pump", "asset_sno": "V-1", "purchase_value": 10000,
                                                "acc_id": 1140, "purchase_date": BUY, "mode": "bank"})
    assert ok and aid
    ok, msg, _ = svc.dispose_asset(db, 99999, admin, {"asset_id": aid, "sale_value": 9000, "sale_date": SELL,
                                                       "mode": "bank"})
    assert (ok, msg) == (False, "Asset not found")
    assert scalar(db, "SELECT disposed FROM assets WHERE id=%s", (aid,)) is False
    assert scalar(db, "SELECT COUNT(*) FROM receipts WHERE role='assets' AND entity_id=%s", (aid,)) == 0
    # and the SQL function refuses it too, should the service ever be bypassed
    with pytest.raises(Exception, match="Asset not found"):
        db._execute("SELECT * FROM fn_dispose_asset(%s,9000,'bank',%s,%s,NULL,NULL,0,%s)", (aid, admin, SELL, 99999))


@live
def test_the_four_flows_through_the_service(pg):
    db, admin = pg
    ok, msg, aid = svc.buy_asset(db, 1, admin, {"asset_name": "Svc Pump", "asset_sno": "S-1", "purchase_value": 20000,
                                                 "acc_id": 1140, "purchase_date": BUY, "mode": "bank",
                                                 "itc_claimed": "0", "depreciation_rate": "12.5"})
    assert ok and "[[expense:" in msg
    assert float(scalar(db, "SELECT depreciation_rate FROM assets WHERE id=%s", (aid,))) == 12.5
    ok, msg, _ = svc.dispose_asset(db, 1, admin, {"asset_id": aid, "sale_value": 15000, "sale_date": SELL, "mode": "bank"})
    assert ok and "receipt #" in msg
    assert svc.dispose_asset(db, 1, admin, {"asset_id": aid, "sale_value": 15000, "sale_date": SELL})[1] == "Asset already disposed"

    ok, msg, did = svc.buy_deposit(db, 1, admin, {"deposit_name": "Svc FD", "isin": "SVC1", "purchase_value": 100000,
                                                   "acc_id": 1200, "purchase_date": BUY, "maturity_date": SELL,
                                                   "interest_rate": "7.1", "mode": "bank"})
    assert ok and did
    assert svc.buy_deposit(db, 1, admin, {"deposit_name": "Wrong", "purchase_value": 5, "acc_id": 1140})[1].endswith(
        "is not an investment account of this society (Non-Current Investments / Deposits)")
    ok, msg, _ = svc.dispose_deposit(db, 1, admin, {"deposit_id": did, "sale_value": 107000, "tds_amount": 700,
                                                     "sale_date": SELL, "mode": "neft"})
    assert ok
    assert scalar(db, "SELECT disposed FROM deposits WHERE id=%s", (did,)) is True
    # interest reached income: Cr 7,000 on the FD interest account
    assert float(scalar(db, """SELECT amount FROM transactions WHERE source_table='deposits' AND source_id=%s
                                AND entry_side='Cr' AND acc_id=(SELECT id FROM accounts WHERE society_id=1
                                AND tab_name='IntFD')""", (did,))) == 7000.0
    ok, msg, _ = svc.reverse_disposal(db, 1, admin, "deposit", did, "typo in the amount")
    assert ok and scalar(db, "SELECT disposed FROM deposits WHERE id=%s", (did,)) is False
    assert svc.reverse_disposal(db, 99999, admin, "deposit", did, "x") == (False, "Deposit not found", None)
    ok, _m, _ = svc.reverse_disposal(db, 1, admin, "asset", aid, "wrong buyer")
    assert ok and scalar(db, "SELECT disposed FROM assets WHERE id=%s", (aid,)) is False
