"""State safeguard, STEP_FIELDS removal, certificate-first registration (onboarding hardening round 2)."""
import pytest

from app.services import onboarding_service as ob


@pytest.mark.parametrize("state", ["registered", "committee seated", "setup draft", "active", "suspended"])
def test_known_states_have_a_rank(state):
    assert ob.is_known_state(state)
    assert state in ob.STATE_RANK


def test_none_counts_as_known():
    assert ob.is_known_state(None)


def test_unknown_state_is_not_known():
    assert not ob.is_known_state("archived")


def test_stage_report_unknown_state_does_not_raise_and_marks_nothing_current(monkeypatch):
    monkeypatch.setattr(ob, "state_of", lambda sid: "archived")
    rows = ob.stage_report(1)
    assert len(rows) == len(ob.STAGES)
    assert {r["status"] for r in rows} == {"todo"}          # never 'current': no wrong "you are here"


def test_stage_report_known_state_still_works(monkeypatch):
    monkeypatch.setattr(ob, "state_of", lambda sid: "committee seated")
    rows = ob.stage_report(1)
    assert [r["status"] for r in rows[:3]] == ["done", "done", "current"]


def test_state_rank_matches_database_check_constraint():
    import pathlib
    sql = pathlib.Path("database/estatehub.sql").read_text()
    start = sql.index("onboarding_state VARCHAR(20)")
    block = sql[start:start + 400]
    for state in ob.STATE_RANK:
        assert f"'{state}'" in block, f"{state} missing from the CHECK constraint; update STATE_RANK or the schema"


def test_step_fields_is_gone_and_registry_still_imports():
    from app.dash_apps.pages import wizard_registry as wr
    assert not hasattr(wr, "STEP_FIELDS")
    assert wr.DEPENDS and wr.SKIPPED_WHEN and wr.STEP_KEYS


def test_registration_requires_certificate_source_check():
    """The master callback must refuse a registration with no certificate and write the hash in the society INSERT."""
    import pathlib
    src = pathlib.Path("app/dash_apps/callbacks/drilldown_callbacks.py").read_text()
    assert "Upload the registration certificate before creating the society." in src
    assert '_payload["reg_cert_hash"] = cert_sha' in src


# ── constitution confirmation (Option B) ─────────────────────────────────────────────────────────────────────────
def _details(**over):
    d = {"address": "A-1 Road", "state": "UP", "constitution": "AOA"}
    d.update(over)
    return {"society_details": d}


def _errs(draft):
    return ob.validate_step("society_details", draft, 1)


def test_prefilled_constitution_is_refused_until_confirmed():
    errs = _errs(_details())
    assert any("Confirm the constitution" in e for e in errs)


def test_confirming_the_selected_constitution_passes():
    assert _errs(_details(constitution_confirmed="AOA")) == []


def test_confirmation_goes_stale_when_the_constitution_changes():
    errs = _errs(_details(constitution="COOP", constitution_confirmed="AOA"))
    assert any("Confirm the constitution" in e for e in errs)


def test_unknown_constitution_code_is_refused():
    errs = _errs(_details(constitution="XYZ", constitution_confirmed="XYZ"))
    assert any("listed constitutions" in e for e in errs)


def test_constitution_is_confirmed_helper():
    assert ob.constitution_is_confirmed({"constitution": "COOP", "constitution_confirmed": "COOP"})
    assert not ob.constitution_is_confirmed({"constitution": "COOP", "constitution_confirmed": "AOA"})
    assert not ob.constitution_is_confirmed({"constitution": "COOP"})
    assert not ob.constitution_is_confirmed({})
    assert not ob.constitution_is_confirmed(None)


# ── the wizard's choice, not the stale row, is what counts ───────────────────────────────────────────────────────
def test_draft_choice_beats_the_row(monkeypatch):
    monkeypatch.setattr(ob, "_row", lambda sql, params=None: {"state": None, "constitution": "AOA"})
    assert ob.draft_state_constitution(1, {"society_details": {"state": "MH", "constitution": "coop"}}) == ("MH", "COOP")


def test_row_then_defaults_when_draft_is_silent(monkeypatch):
    monkeypatch.setattr(ob, "_row", lambda sql, params=None: {"state": "KA", "constitution": "REG_SOCIETY"})
    assert ob.draft_state_constitution(1, {}) == ("KA", "REG_SOCIETY")
    monkeypatch.setattr(ob, "_row", lambda sql, params=None: None)
    assert ob.draft_state_constitution(1, None) == ("UP", "AOA")


def test_submit_writes_state_and_constitution_before_seeding_accounts(monkeypatch):
    """Regression: fn_complete_society_setup never writes constitution, and the old code passed back the values it had
    just read from the row, so the admin's State/Constitution never reached societies."""
    import contextlib

    import database.seed as seed
    from app.services import signing_service
    log = []

    class Cur:
        def execute(self, sql, params=None):
            log.append((" ".join(str(sql).split()), params))

        def fetchone(self):
            return {"result": "OK"}

    class Conn:
        def cursor(self):
            return Cur()

    @contextlib.contextmanager
    def fake_conn():
        yield Conn()

    monkeypatch.setattr(ob.db, "_conn", fake_conn)
    monkeypatch.setattr(ob.db, "_execute", lambda sql, params=None, fetch_one=False, fetch_all=False:
                        ([] if fetch_all else ({"id": 1} if fetch_one else None)))
    monkeypatch.setattr(ob, "_row", lambda sql, params=None: {"state": None, "constitution": "AOA", "registration_number": "R1"})
    monkeypatch.setattr(ob, "charge_errors", lambda d, sid: [])
    monkeypatch.setattr(ob, "_fund_flags_fn", lambda sid, st, constitution=None: {
        "sinking": False, "repair": False,
        "plan": {"sinking": {"mode": "off", "basis": "per_sq_ft"}, "repair": {"mode": "off", "basis": "per_sq_ft"}}})
    monkeypatch.setattr(signing_service, "ensure_society_keys", lambda *a, **k: None)
    monkeypatch.setattr(seed, "seed_accounts", lambda cur, conn, sid, commit=False: log.append(("SEED", None)))
    draft = {"society_details": {"state": "MH", "constitution": "COOP", "constitution_confirmed": "COOP", "address": "A"},
             "administrator": {"stepup_hash": "h"}}
    try:
        ob._submit_from_draft(1, 1, draft)
    except Exception:                                    # later, unrelated steps are not under test
        pass
    kinds = [("SEED" if sql == "SEED" else "UPDATE" if sql.startswith("UPDATE societies SET state") else "OTHER") for sql, _ in log]
    assert "UPDATE" in kinds and "SEED" in kinds, kinds
    assert kinds.index("UPDATE") < kinds.index("SEED")
    upd = next(p for sql, p in log if sql.startswith("UPDATE societies SET state"))
    assert upd == ("MH", "COOP", 1)
    fn = next(p for sql, p in log if "fn_complete_society_setup" in sql)
    assert fn["s_state"] == "MH" and fn["s_constitution"] == "COOP"


# ── society + admin are one transaction ──────────────────────────────────────────────────────────────────────────
def _soc_data(tag="tx"):
    return {"name": f"Soc {tag}", "address": "A", "pan": "ABCDE1234F", "reg_num": "R1", "reg_cert_hash": "a" * 64,
            "plan": "Free", "validity": "2027-03-31", "admin_email": f"adm_{tag}@example.com",
            "admin_password": "Passw0rd!"}


def test_society_and_admin_commit_together(patched_db, fake_db):
    from app.services import society_service as ss
    sid = ss.create_society_checked(_soc_data("ok"))
    assert any(r["id"] == sid for r in fake_db.tables["societies"])
    assert any(u["society_id"] == sid and u["role"] == "admin" for u in fake_db.tables["users"])


def test_a_failing_admin_insert_leaves_no_society_behind(patched_db, fake_db, monkeypatch):
    from app.services import society_service as ss

    def boom(*a, **k):
        raise RuntimeError("db went away between the two inserts")
    monkeypatch.setattr(ss, "_insert_admin", boom)
    before = len(fake_db.tables["societies"])
    with pytest.raises(RuntimeError):
        ss.create_society_checked(_soc_data("boom"))
    assert len(fake_db.tables["societies"]) == before           # rolled back, not compensated


def test_an_admin_email_taken_between_check_and_insert_rolls_back(patched_db, fake_db, monkeypatch):
    from app.services import society_service as ss
    monkeypatch.setattr(ss, "_insert_admin", lambda *a, **k: None)       # ON CONFLICT DO NOTHING returned no row
    before = len(fake_db.tables["societies"])
    with pytest.raises(ss.SocietyCreateError, match="already registered"):
        ss.create_society_checked(_soc_data("race"))
    assert len(fake_db.tables["societies"]) == before
