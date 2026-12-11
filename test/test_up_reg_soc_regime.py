"""UP_REG_SOC: the Uttar Pradesh Registered Society (Societies Registration Act, 1860) regime."""
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def _pack(code):
    from schemes.loader import load_all
    return {s.code: s for s in load_all()}[code]


def test_pack_is_up_registered_society():
    s = _pack("UP_REG_SOC")
    assert (s.state_code, s.constitution) == ("UP", "REG_SOCIETY")
    assert "1860" in s.primary_law


def test_no_apartment_act_statutory_rules_leak_in():
    keys = {p.key: p for p in _pack("UP_REG_SOC").params}
    for k in ("s22_default_months", "s22_notice_days", "s22_wait_months", "s22_appeal_days",
              "s20_recovery_months", "tenant_joint_liability", "billing_basis_required", "transfer_fee_pct"):
        assert k not in keys, k
    # only statutory rows: the 1860 Act deadlines plus the central cash-receipt limit
    stat = {k for k, p in keys.items() if p.nature == "statutory"}
    assert stat == {"cash_receipt_limit", "renewal_years", "renewal_apply_months", "annual_list_days",
                    "rule_change_notify_days", "member_list_update_months", "name_change_majority_pct",
                    "election_dispute_reference_pct"}
    assert keys["renewal_years"].value == 5
    assert keys["annual_list_days"].value == 14


def test_society_policy_values_match_aoa_starting_point():
    aoa = {p.key: p for p in _pack("UP_AOA_2010").params}
    reg = {p.key: p for p in _pack("UP_REG_SOC").params}
    for k in ("poll_quorum_pct", "poll_majority_pct", "entrance_fee", "share_face_value", "petty_cash_limit",
              "reserve_appropriation_pct"):
        assert reg[k].value == aoa[k].value, k
        assert reg[k].base_source == "engine_default" and reg[k].enforcement == "policy"


def test_generated_sql_block_is_current():
    r = subprocess.run([sys.executable, str(ROOT / "scripts" / "build_scheme_sql.py"), "--check"],
                       capture_output=True, text=True, cwd=ROOT)
    assert r.returncode == 0, r.stdout + r.stderr


def test_instruments_valid_and_present():
    from database import legal_reference as lr
    assert lr.validate_instruments() == []
    titles = [r["title"] for r in lr.INSTRUMENTS if r["regime_code"] == "UP_REG_SOC"]
    assert any("Societies Registration Act, 1860" in t for t in titles)
    assert any("Societies Registration Rules, 1976" in t for t in titles)


def test_display_regime_follows_constitution():
    from app.services.statutory_rules import regime_for_society
    assert regime_for_society(None, "UP", "REG_SOCIETY") == "UP_REG_SOC"
    assert regime_for_society(None, "UP", "AOA") == "UP_AOA_2010"
    assert regime_for_society(None, "UP") == "UP_AOA_2010"          # no constitution given: unchanged behaviour
    assert regime_for_society(None, "MH", "REG_SOCIETY") == "MH_COOP_1965"   # no MH pack for it: old state-only map


def test_reg_soc_heads_exclude_aoa_only_funds():
    from database import seed
    codes = {h[1] for h in seed.STATUTORY_HEADS_UP_REG_SOC}
    assert not codes & {"IFMS_CORPUS", "MAJOR_REPAIR_FUND"}
    assert "RESERVE_FUND" in codes
    assert not any(h[6] for h in seed.STATUTORY_HEADS_UP_REG_SOC)     # none is statutory-required


def test_wizard_gates_keep_aoa_only_cards():
    src = (ROOT / "app/dash_apps/pages/setup_wizard.py").read_text()
    assert 'fp["regime"] == "UP_AOA_2010"' in src     # IFMS / fund-register cards stay AOA-only


def test_s22_functions_are_gated_to_the_aoa_regime():
    sql = (ROOT / "database/estatehub.sql").read_text()
    assert "CREATE OR REPLACE FUNCTION fn_s22_applies(" in sql
    assert "slr.regime_code = 'UP_AOA_2010'" in sql
    for fn in ("fn_service_cutoff_check", "fn_get_standing"):
        start = sql.index(f"CREATE OR REPLACE FUNCTION {fn}(")
        body = sql[start:sql.index("END $$;", start)]
        assert "fn_s22_applies(" in body, fn
