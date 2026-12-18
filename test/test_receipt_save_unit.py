"""Unit scenarios for the admin receipt save path (_save_receipt_v3 and _validate_transaction_account).

No database or Dash needed: the two functions are loaded from source and run against a stub database.
Run:  python3 test/test_receipt_save_unit.py     or     pytest test/test_receipt_save_unit.py
The database-side rules (tenant scope, maker-checker, duplicates, account rules, hash chain) are covered
by test/test_receipt_payment_hardening_live.py against a live database.
"""
import re, logging, types, sys
from datetime import date as dt_date, datetime, timedelta
from decimal import Decimal
from pathlib import Path
ROOT = Path(__file__).resolve().parents[1]
src = (ROOT / "app/dash_apps/callbacks/drilldown_callbacks.py").read_text(encoding="utf-8")
a = src.index("_RECEIPT_MODES = (")
b = src.index("# ════════════════════════════════════════════════════════════════════════════\n# 3.  NEW: Expense save")
c = src.index("def _validate_transaction_account(")
d = src.index("# ════════════════════════════════════════════════════════════════════════════\n# 10. _apply_portal_filters")
code = src[a:b] + "\n" + src[c:d]

class FakeDB:
    def __init__(self): self.calls=[]; self.soc={"calc_start_date": dt_date(2020,1,1), "max_receipt_amount": None}; self.lock=None; self.acc={"id":7,"name":"Maintenance","drcr_account":"Cr","is_active":True,"primary_bank_account_id":99}; self.fail_soc=False
    def _execute(self, q, params=None, fetch_one=False):
        self.calls.append(q)
        if "FROM societies WHERE id" in q and "calc_start_date" in q:
            if self.fail_soc: raise RuntimeError("db down")
            return self.soc
        if "fn_check_fy_lock" in q: return {"m": self.lock}
        if "FROM accounts a JOIN societies" in q: return self.acc
        if "fn_save_receipt" in q: return {"receipt_id": 42, "status": "pending", "cash_warning": None}
        raise AssertionError(q)
state = {"audit": True, "role": "admin"}
audit_mod = types.ModuleType("app.security.service_guard")
audit_mod.audit_event = lambda *a, **k: state["audit"]
audit_mod.check = lambda *a, **k: types.SimpleNamespace(allowed=True)
audit_mod.blocks = lambda d: False
auth_mod = types.ModuleType("app.security.authorization")
auth_mod.Cap = types.SimpleNamespace(FINANCE_RECEIPT_PREPARE="finance.receipt.prepare")
_STUBBED = (("app", types.ModuleType("app")), ("app.security", types.ModuleType("app.security")), ("app.security.service_guard", audit_mod), ("app.security.authorization", auth_mod))
_SAVED_MODULES = {n: sys.modules.get(n) for n, _ in _STUBBED}
for n, m in _STUBBED:
    sys.modules[n] = m
import importlib.util
_mi_spec = importlib.util.spec_from_file_location("money_input_for_unit", ROOT / "app/services/money_input.py")
_mi = importlib.util.module_from_spec(_mi_spec); _mi_spec.loader.exec_module(_mi)
ns = dict(Decimal=Decimal, datetime=datetime, dt_date=dt_date, log=logging.getLogger("t"), validate_amount=_mi.validate_amount,
          D=lambda v: Decimal(str(v)),
          get_current_user_id=lambda: 5, get_current_user_role=lambda: state["role"],
          _clean_pg_error=lambda e: str(e), _notify_receipt_saved=lambda *a, **k: None,
          error_toast=lambda e, m: {"message": m})
exec(code, ns)
f = ns["_save_receipt_v3"]
today = dt_date.today().isoformat()
def run(label, expect_ok, expect_sub=None, mutate=None, **d):
    db = FakeDB(); state["audit"] = True; state["role"] = "admin"
    if mutate: mutate(db)
    base = dict(amount="1000", acc_id=7, particulars="Maint", entity_id=3, role="apartment", mode="cash", receipt_date=today)
    base.update(d)
    ok, msg, rid = f(db, base, 1)
    good = (ok == expect_ok) and (expect_sub is None or expect_sub.lower() in msg.lower())
    print(("PASS" if good else "FAIL"), label, "->", ok, msg[:90])
    return good
res = []
res += [run("cash ok", True)]
res += [run("neft needs UTR", False, "UTR", mode="neft")]
res += [run("neft with UTR ok (was impossible before)", True, mode="neft", transaction_id="UTR123")]
res += [run("rtgs with UTR ok", True, mode="rtgs", transaction_id="U")]
res += [run("upi needs ref", False, "reference", mode="upi")]
res += [run("cheque needs cheque_no", False, "Cheque", mode="cheque")]
res += [run("cheque with no ok", True, mode="cheque", cheque_no="123456")]
res += [run("bogus mode", False, "Invalid payment mode", mode="barter")]
res += [run("cash >=10k no payer", False, "need a payer", amount="10000", entity_id=None)]
res += [run("cash >=10k payer name ok", True, amount="10000", entity_id=None, source_reference="R. Sharma")]
res += [run("3 decimals refused", False, "2 decimal", amount="10.123")]
res += [run("NaN refused", False, "Invalid amount", amount="NaN")]
res += [run("future date", False, "future", receipt_date=(dt_date.today()+timedelta(days=1)).isoformat())]
res += [run("garbage date", False, "Invalid receipt date", receipt_date="2026-13-45")]
res += [run("before calc start", False, "earlier", receipt_date="2019-12-31")]
res += [run("ceiling default 10L", False, "maximum", amount="1000001", mode="upi", transaction_id="x")]
res += [run("society ceiling honoured", False, "maximum", amount="600", mode="upi", transaction_id="x", mutate=lambda db: db.soc.update(max_receipt_amount=500))]
res += [run("society lookup failure fails closed", False, "Could not check", mutate=lambda db: setattr(db, "fail_soc", True))]
res += [run("FY locked", False, "locked", mutate=lambda db: setattr(db, "lock", "Period locked through FY2025"))]
res += [run("admin may use deposits role", True, role="deposits", entity_id=None, mutate=lambda db: db.acc.update(drcr_account=None))]
res += [run("balance-sheet acct refused for other", False, "balance-sheet", role="other", entity_id=None, mutate=lambda db: db.acc.update(drcr_account=None))]
res += [run("bank account refused", False, "bank account", mutate=lambda db: db.acc.update(id=99))]
res += [run("expense acct refused", False, "Expense account", mutate=lambda db: db.acc.update(drcr_account="Dr"))]
res += [run("inactive acct refused", False, "inactive", mutate=lambda db: db.acc.update(is_active=False))]
res += [run("too-long particulars", False, "too long", particulars="x"*501)]
res += [run("too-long utr", False, "too long", mode="upi", transaction_id="x"*256)]
res += [run("client user_id mismatch", False, "does not match", user_id=999)]
res += [run("role not permitted for security", False, "not permitted", mutate=lambda db: state.update(role="security"), role="deposits")]
res += [run("security may not record a security payer", False, "not permitted", mutate=lambda db: state.update(role="security"), role="security")]
res += [run("security may record a flat's payment", True, mutate=lambda db: state.update(role="security"), role="apartment")]
res += [run("security may record a vendor's payment", True, mutate=lambda db: state.update(role="security"), role="vendor", entity_id=4)]
res += [run("security may record a visitor", True, mutate=lambda db: state.update(role="security"), role="other", source_reference="R. Sharma")]
res += [run("zero refused", False, "> 0", amount="0")]
res += [run("amount above the column maximum", False, "cannot exceed", amount="100000000")]
# audit failure shows warning but still saves
db = FakeDB(); state["audit"] = False; state["role"] = "admin"
ok, msg, rid = f(db, dict(amount="100", acc_id=7, particulars="x", entity_id=3, role="apartment", mode="cash", receipt_date=today), 1)
g = ok and "audit trail" in msg; print("PASS" if g else "FAIL", "audit failure surfaced, receipt still saved ->", msg[-70:]); res.append(g)
print("\n%d/%d passed" % (sum(res), len(res)))

# The stubs above must not leak into other test modules collected in the same pytest run: they replaced the real
# `app`, `app.security`, `service_guard` and `authorization` modules for every test file imported after this one.
for _n, _orig in _SAVED_MODULES.items():
    if _orig is None:
        sys.modules.pop(_n, None)
    else:
        sys.modules[_n] = _orig


def test_receipt_save_rules():
    assert all(res), "one or more receipt-save scenarios failed (see output above)"


if __name__ == "__main__":
    sys.exit(0 if all(res) else 1)
