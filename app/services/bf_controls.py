"""Brought Forward Annex C controls (Plan Streamlining_Brought_Forward, section 6).

Pure: no Dash, no database. The three constants and the three Annex C controls
live here; onboarding_service re-exports them so existing readers keep working.
"Do not import onboarding_service from bf_controls" (circular import).
"""
from __future__ import annotations

from decimal import Decimal

from database.money import money

FUND_TABS = ("SinkFund", "RepFund", "CorpusFund", "MajRepFund", "DepFund", "Gifts")
BANK_TABS = ("BkAc", "SBI", "ICICI", "CiH", "Dp")
RECEIVABLE_TABS = ("SDr", "SDrCash", "SDrDig")


def totals(rows, accs) -> dict:
    """dr, cr, fund_cr, bank_dr, debtors_dr (plus row count ``n``) from BF rows.

    rows: [{"acc_id","bf_amount",...}]; accs: {id: {"tab_name","drcr_account"}}
    """
    dr = cr = fund_cr = bank_dr = debtors_dr = Decimal(0)
    n = 0
    for r in rows or []:
        a = accs.get(int(r["acc_id"]))
        if not a:
            continue
        n += 1
        amt = money(r.get("bf_amount"))
        side = a["drcr_account"] or "Dr"
        if side == "Dr":
            dr += amt
            if a["tab_name"] in BANK_TABS:
                bank_dr += amt
            if a["tab_name"] in RECEIVABLE_TABS:
                debtors_dr += amt
        else:
            cr += amt
            if a["tab_name"] in FUND_TABS:
                fund_cr += amt
    return {"dr": dr, "cr": cr, "fund_cr": fund_cr, "bank_dr": bank_dr,
            "debtors_dr": debtors_dr, "n": n}


def _ctl(passed: bool, reason: str, blocking: bool = True) -> dict:
    return {"passed": bool(passed), "reason": reason, "blocking": bool(blocking)}


def three_controls(t, arrears_total) -> dict:
    """balanced, funds_backed, arrears_tie (each {"passed","reason","blocking"})."""
    dr, cr, n = t["dr"], t["cr"], t.get("n", 0)
    balanced = _ctl(
        dr == cr and n > 0,
        f"Debits Rs {dr} equal credits Rs {cr}." if dr == cr and n > 0 else
        (f"Debits Rs {dr} and credits Rs {cr} differ." if n > 0 else
         "No opening balances are declared."),
    )
    funds_backed = _ctl(
        t["fund_cr"] <= t["bank_dr"],
        f"Funds Rs {t['fund_cr']} are covered by bank, cash and deposits Rs {t['bank_dr']}." if t["fund_cr"] <= t["bank_dr"] else
        f"Funds of Rs {t['fund_cr']} exceed bank, cash and deposits of Rs {t['bank_dr']}: an unbacked fund would let general money be spent.",
    )
    arrears_tie = _ctl(
        t["debtors_dr"] == arrears_total,
        f"Apt-Arrears total (Rs {arrears_total}) does not match Brought Forward receivables (Rs {t['debtors_dr']})." if t["debtors_dr"] != arrears_total else
        f"Arrears by flat (Rs {arrears_total}) tie to the receivables control (Rs {t['debtors_dr']}).",
    )
    return {"balanced": balanced, "funds_backed": funds_backed, "arrears_tie": arrears_tie}


def fixed_asset_tie(register_gross, register_accum_dep, chart_gross, chart_accum_dep):
    """fixed_asset_tie: the fixed-asset register must tie to the chart of
    accounts — gross cost equals the sum of the asset-class accounts, and
    accumulated depreciation equals the Accumulated Depreciation (1190)
    balance. Returns a control dict like the Annex C controls."""
    passed = register_gross == chart_gross and register_accum_dep == chart_accum_dep
    if passed:
        reason = f"Fixed-asset register ties: gross Rs {register_gross} and accumulated depreciation Rs {register_accum_dep} match the chart."
    else:
        reason = (f"Fixed-asset register does not tie: register gross Rs {register_gross} "
                  f"vs chart gross Rs {chart_gross}; register accumulated depreciation Rs {register_accum_dep} "
                  f"vs chart Rs {chart_accum_dep}.")
    return _ctl(passed, reason, blocking=True)


def creditors_tie(split_total, sundry_creditors):
    """creditors_tie (F-23): the creditors split total (MSE + others from
    ``fn_creditors_split``) must equal the Sundry Creditors balance on the
    balance sheet. Returns a control dict like the Annex C controls."""
    passed = split_total == sundry_creditors
    if passed:
        reason = f"Creditors split total Rs {split_total} ties to Sundry Creditors Rs {sundry_creditors}."
    else:
        reason = (f"Creditors split total Rs {split_total} does not tie to Sundry Creditors "
                  f"Rs {sundry_creditors}: the MSE/other split does not reconcile to the ledger.")
    return _ctl(passed, reason, blocking=True)


# ── Historical Upload controls (Historical Upload.md, Phase 5) ──────────────────────────────
# Pure helpers over STAGED batches/lines; history_import_service feeds them DB rows and
# onboarding_service folds the verdicts into Annex C as blocking controls. The same three
# rules are re-checked in SQL by fn_history_gap_clear at activation.

def history_coverage(batches, required_acc_ids, period_from, period_to_excl):
    """Do the active batches chain-cover [period_from, period_to_excl) for every required
    account? batches: [{"bank_acc_id", "period_from", "period_to"}] (period_to inclusive).
    Returns {"ok": bool, "gaps": [str]} — one gap string per uncovered account/segment."""
    from datetime import timedelta

    gaps = []
    by_acc = {}
    for b in batches or []:
        by_acc.setdefault(int(b["bank_acc_id"]), []).append(b)
    for acc_id in required_acc_ids or []:
        cur = period_from
        for b in sorted(by_acc.get(int(acc_id), []),
                        key=lambda x: (x["period_from"],)):
            if b["period_from"] > cur:
                gaps.append(f"Account {acc_id}: no staged statement covers {cur} to before {b['period_from']}.")
                cur = b["period_from"]
            nxt = b["period_to"] + timedelta(days=1)
            if nxt > cur:
                cur = nxt
        if cur < period_to_excl:
            gaps.append(f"Account {acc_id}: staged statements end at {cur - timedelta(days=1) if cur > period_from else 'nothing'}; "
                        f"coverage to {period_to_excl} is missing.")
    return {"ok": not gaps, "gaps": gaps}


def account_tie_out(opening, rows, closing):
    """opening + sum(credit - debit over rows) == closing, exactly. Returns
    (passed, computed_closing, difference) with difference = computed - closing."""
    computed = money(opening)
    for r in rows or []:
        computed += money(r.get("credit")) - money(r.get("debit"))
    target = money(closing)
    return computed == target, computed, computed - target


def history_controls(*, required, coverage, tie_outs, unreviewed_count):
    """The three Annex C history controls. tie_outs: [{"acc_id", "difference"}].
    When no historical gap exists (control date == calc_start) all three pass trivially,
    so societies that never open the Historical Import panel are unaffected."""
    if not required:
        why = "No historical gap: Brought Forward date equals the calculation start date."
        return {"history_coverage": _ctl(True, why),
                "history_tie_out": _ctl(True, why),
                "history_reviewed": _ctl(True, why)}
    gaps = (coverage or {}).get("gaps") or []
    cov_ok = bool((coverage or {}).get("ok"))
    bad = [t for t in (tie_outs or []) if money(t.get("difference")) != 0]
    return {
        "history_coverage": _ctl(
            cov_ok,
            "Staged statements cover the full historical period for every bank/cash account."
            if cov_ok else "Historical coverage gaps: " + "; ".join(gaps[:4])),
        "history_tie_out": _ctl(
            not bad,
            "Opening balance plus staged movements ties to the statement closing for every account."
            if not bad else "Tie-out differences: " + "; ".join(
                f"account {t.get('acc_id')} off by Rs {money(t.get('difference'))}" for t in bad[:4])),
        "history_reviewed": _ctl(
            int(unreviewed_count or 0) == 0,
            "Every staged historical line is reviewed and has a counter account."
            if not int(unreviewed_count or 0) else
            f"{unreviewed_count} staged historical line(s) still need review or a counter account."),
    }
