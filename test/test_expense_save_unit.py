"""Unit scenarios for the admin expense save path (_save_expense_v3 and _validate_transaction_account).

No database or Dash needed: the functions are loaded from source and run against a stub database.
Run:  python3 test/test_expense_save_unit.py     or     pytest test/test_expense_save_unit.py
The database-side rules (tenant scope, maker-checker, duplicates, account rules) are covered by
test/test_expense_creation_hardening_live.py, which needs a scratch PostgreSQL database.
"""
import logging
import sys
import types
from datetime import date as dt_date, datetime, timedelta
from decimal import Decimal
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
src = (ROOT / "app/dash_apps/callbacks/drilldown_callbacks.py").read_text(encoding="utf-8")
a = src.index("_RECEIPT_MODES = (")
b = src.index("# ════════════════════════════════════════════════════════════════════════════\n# 3.  NEW: Expense save")
e_end = src.index("\n# ═══", src.index("def _save_expense_v3("))
c = src.index("def _validate_transaction_account(")
d = src.index("# ════════════════════════════════════════════════════════════════════════════\n# 10. _apply_portal_filters")
code = src[a:b] + "\n" + src[b:e_end] + "\n" + src[c:d]


class FakeDB:
    def __init__(self):
        self.saved = []
        self.soc = {"calc_start_date": dt_date(2020, 1, 1)}
        self.acc = {"id": 7, "name": "Repairs", "drcr_account": "Dr", "is_active": True, "primary_bank_account_id": 99}
        self.acc_section = None
        self.known_sections = {"194C", "194J"}
        self.vendor_rcm = None
        self.fail_soc = False

    def _execute(self, q, params=None, fetch_one=False, fetch_all=False):
        if "FROM societies WHERE id" in q and "calc_start_date" in q:
            if self.fail_soc:
                raise RuntimeError("db down")
            return self.soc
        if "FROM accounts a JOIN societies" in q:
            return self.acc
        if "SELECT tds_section FROM accounts" in q:
            return {"tds_section": self.acc_section}
        if "FROM tds_section_rates" in q:
            return {"ok": 1} if params[1] in self.known_sections else None
        if "SELECT rcm_category FROM vendors" in q:
            return {"rcm_category": self.vendor_rcm} if self.vendor_rcm else None
        if "fn_save_expense" in q:
            self.saved.append(params)
            return {"expense_id": 42, "status": "pending", "cash_warning": None}
        raise AssertionError(q)


state = {"audit": True, "role": "admin", "sug": None, "sug_args": None}
audit_mod = types.ModuleType("app.security.service_guard")
audit_mod.audit_event = lambda *a, **k: state["audit"]
audit_mod.check = lambda *a, **k: types.SimpleNamespace(allowed=True)
audit_mod.blocks = lambda d: False
auth_mod = types.ModuleType("app.security.authorization")
auth_mod.Cap = types.SimpleNamespace(FINANCE_RECEIPT_PREPARE="finance.receipt.prepare", FINANCE_PAYMENT_PREPARE="finance.payment.prepare")
_STUBBED = (("app", types.ModuleType("app")), ("app.security", types.ModuleType("app.security")),
            ("app.security.service_guard", audit_mod), ("app.security.authorization", auth_mod))
_SAVED_MODULES = {n: sys.modules.get(n) for n, _ in _STUBBED}
for n, m in _STUBBED:
    sys.modules[n] = m


def _suggest(db, sid, acc_id, vendor_id, amount, expense_date=None, override_section=None, payment_nature=None, **_):
    state["sug_args"] = {"vendor_id": vendor_id, "override_section": override_section}
    section = override_section or db.acc_section
    base = {"tds_pct": Decimal(0), "tds_section": section, "tds_applies": False, "tds_basis": "below-threshold",
            "tds_discriminator": None, "tds_config_warning": None, "pan_captured": True, "pan_action": "warn",
            "pan_warning": None, "is_capital": False, "is_depreciable": False, "depreciation_percent": Decimal(0)}
    base.update(state["sug"] or {})
    return base


tds_stub = types.SimpleNamespace(
    suggest_expense_tax_fields=_suggest,
    account_is_depreciable=lambda db, sid, acc: {"is_capital": False, "is_depreciable": False, "depreciation_percent": Decimal(0)},
    flag_unconfigured_section=lambda *a, **k: None,
)
push_calls = []
push_stub = types.SimpleNamespace(notify_admin_payment_recorded=lambda *a, **k: push_calls.append(a))
ns = dict(Decimal=Decimal, datetime=datetime, dt_date=dt_date, log=logging.getLogger("t"),
          D=lambda v: Decimal(str(v).replace(",", "").strip()) if str(v).strip() else Decimal(0),
          get_current_user_id=lambda: 5, get_current_user_role=lambda: state["role"],
          _clean_pg_error=lambda e: str(e), _notify_receipt_saved=lambda *a, **k: None,
          error_toast=lambda e, m: {"message": m}, tds_compliance=tds_stub, PushService=push_stub)
exec(code, ns)
f = ns["_save_expense_v3"]
today = dt_date.today().isoformat()


def run(label, expect_ok, expect_sub=None, mutate=None, sug=None, check=None, **d):
    db = FakeDB(); state.update(audit=True, role="admin", sug=sug, sug_args=None); push_calls.clear()
    if mutate:
        mutate(db)
    base = dict(amount="1000", acc_id=7, particulars="Plumber", entity_id=3, role="vendor", mode="cash", expense_date=today)
    base.update(d)
    ok, msg, eid = f(db, base, 1)
    good = (ok == expect_ok) and (expect_sub is None or expect_sub.lower() in msg.lower()) and (check is None or check(db, msg))
    print(("PASS" if good else "FAIL"), label, "->", ok, msg[:100])
    return good


res = []
res += [run("cash ok", True)]
res += [run("creator is the server user, not the form", True, check=lambda db, m: db.saved[0][8] == 5)]
res += [run("client user_id mismatch refused", False, "does not match", user_id=999)]
res += [run("NaN refused (was an uncaught InvalidOperation)", False, "Invalid amount", amount="NaN")]
res += [run("Infinity refused", False, "Invalid amount", amount="Infinity")]
res += [run("3 decimals refused (was stored rounded while the toast said otherwise)", False, "2 decimal", amount="1000.005")]
res += [run("0.004 refused", False, "2 decimal", amount="0.004")]
res += [run("zero refused", False, "> 0", amount="0.00")]
res += [run("Rs 15 lakh now allowed (old hard cap was 10 lakh)", True, amount="1500000", mode="bank", transaction_id="U1")]
res += [run("over column width refused", False, "cannot exceed", amount="100000000")]
res += [run("role 'apartment' refused with a clear message", False, "Invalid payee type", role="apartment")]
res += [run("mode neft needs UTR", False, "UTR", mode="neft")]
res += [run("mode neft with UTR ok (was impossible)", True, mode="neft", transaction_id="UTR1")]
res += [run("mode rtgs ok", True, mode="rtgs", transaction_id="UTR2")]
res += [run("bogus mode", False, "Invalid payment mode", mode="barter")]
res += [run("cheque needs number", False, "Cheque", mode="cheque")]
res += [run("garbage date refused", False, "Invalid", expense_date="2026-13-45")]
res += [run("before calc start", False, "earlier", expense_date="2019-12-31")]
res += [run("society lookup failure fails closed", False, "Could not validate", mutate=lambda db: setattr(db, "fail_soc", True))]
res += [run("income/liability account refused", False, "income, liability", mutate=lambda db: db.acc.update(drcr_account="Cr"))]
res += [run("society bank account refused", False, "bank account", mutate=lambda db: db.acc.update(id=99))]
res += [run("inactive account refused", False, "inactive", mutate=lambda db: db.acc.update(is_active=False))]
res += [run("blank account refused", False, "Account is required", acc_id="")]
res += [run("too-long particulars", False, "too long", particulars="x" * 501)]
# EXP-M2: entity_id is a vendor only for role=vendor
res += [run("security payee is not looked up as a vendor", True, role="security",
            mutate=lambda db: setattr(db, "vendor_rcm", "gta"),
            check=lambda db, m: state["sug_args"]["vendor_id"] is None and db.saved[0][14] is False)]
res += [run("vendor payee still gets its RCM class", True, mutate=lambda db: setattr(db, "vendor_rcm", "gta"),
            check=lambda db, m: state["sug_args"]["vendor_id"] == 3 and db.saved[0][14] is True and db.saved[0][15] == "gta")]
# EXP-M3: TDS section chosen on the form is honoured
res += [run("chosen section reaches the TDS computation", True, tds_section="194J", sug={"tds_applies": True, "tds_pct": Decimal(10), "tds_basis": "single-bill"},
            tds_pct="10", check=lambda db, m: state["sug_args"]["override_section"] == "194J" and db.saved[0][13] == "194J")]
res += [run("unknown section refused", False, "not configured", tds_section="999Z")]
res += [run("account's own (unconfigured) section is saved and flagged, not refused", True, "No TDS rate",
            mutate=lambda db: setattr(db, "acc_section", "194X"), tds_section="194X",
            sug={"tds_basis": "section-not-configured"})]
res += [run("TDS % that differs from the computed rate refused", False, "does not match", tds_pct="5")]
# EXP-M4: no payee on a payee-typed section
res += [run("payee-less 194C: asks for the payee, no false 'not configured' alarm", True, "payee",
            role="other", entity_id=None, sug={"tds_basis": "payee-required", "tds_config_warning": "TDS under section 194C depends on the payee type."},
            check=lambda db, m: "No TDS rate is configured" not in m)]
res += [run("blank TDS % saves 0, not the old 10", True, check=lambda db, m: db.saved[0][12] == 0)]
# EXP-M7: audit + notification
res += [run("pending expense notifies the verifiers", True, check=lambda db, m: len(push_calls) == 1)]
db = FakeDB(); state.update(audit=False, role="admin", sug=None)
ok, msg, eid = f(db, dict(amount="100", acc_id=7, particulars="x", entity_id=None, role="other", mode="cash", expense_date=today), 1)
g = ok and "audit trail" in msg; print("PASS" if g else "FAIL", "audit failure surfaced, expense still saved ->", msg[-70:]); res.append(g)
print("\n%d/%d passed" % (sum(res), len(res)))

# The stubs above must not leak into other test modules collected in the same pytest run.
for _n, _orig in _SAVED_MODULES.items():
    if _orig is None:
        sys.modules.pop(_n, None)
    else:
        sys.modules[_n] = _orig


def test_expense_save_unit():  # pytest entry point
    assert all(res)


if __name__ == "__main__":
    sys.exit(0 if all(res) else 1)
