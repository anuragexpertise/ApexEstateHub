"""Phase 4 Item 19: Amendment prompt button — verified already implemented.

- Button "Amendment prompt" next to "Save catalog entry" (master_rules_page.py:595-596)
- Amendment panel with Find usages & build prompt (line 618)
- Test step: test_amendment_sql callback (master_rules_callbacks.py:375) — dry_run_sql, rollback
- Export step: export_amendment_sql callback (line 397) — dcc.send_string .sql
- Integrate step: integrate_amendment_sql callback (line 413) — apply_sql, commit
- Service: app/services/amendment_prompt.py with build_prompt, check_sql, dry_run_sql, apply_sql
"""

import inspect

import pytest

amp = pytest.importorskip("app.services.amendment_prompt")
mrp = pytest.importorskip("app.dash_apps.pages.master_rules_page")
mrc = pytest.importorskip("app.dash_apps.callbacks.master_rules_callbacks")


def test_amendment_prompt_service_has_all_steps():
    """build_prompt, check_sql, dry_run_sql (test), apply_sql (integrate) all exist."""
    assert callable(amp.build_prompt)
    assert callable(amp.check_sql)
    assert callable(amp.dry_run_sql)   # Test step
    assert callable(amp.apply_sql)     # Integrate step


def test_build_prompt_mentions_test_export_integrate():
    """The built prompt tells the user about Test / Export / Integrate."""
    prompt = amp.build_prompt(
        {"id": 1, "title": "Test Act", "instrument_type": "Act", "regime": "UP_AOA_2010",
         "status": "draft", "last_verified": "", "applicability": "", "provisions": "",
         "source": "", "reason": ""},
        {"old": "7500", "new": "10000", "effective": "2026-04-01"},
        {"figure": "7500", "thresholds": [], "rules": [], "functions": [], "files": []},
    )
    assert "Test SQL runs it and rolls it back" in prompt
    assert "Export .sql saves it" in prompt
    assert "Integrate to DB applies it" in prompt


def test_master_rules_has_amendment_button_next_to_save():
    """Amendment prompt button sits next to Save catalog entry."""
    src = inspect.getsource(mrp)
    assert 'id="mrl-cat-save"' in src
    assert 'id="mrl-amend-toggle"' in src
    # Amendment panel follows the save button
    save_pos = src.index('id="mrl-cat-save"')
    amend_pos = src.index('id="mrl-amend-toggle"')
    assert amend_pos > save_pos


def test_master_rules_callbacks_has_test_export_integrate():
    """Test, Export, Integrate callbacks all exist."""
    src = inspect.getsource(mrc)
    assert "def test_amendment_sql" in src
    assert "def export_amendment_sql" in src
    assert "def integrate_amendment_sql" in src


def test_check_sql_rejects_destructive():
    """check_sql blocks DROP/TRUNCATE/DELETE."""
    assert amp.check_sql("DROP TABLE foo") is not None
    assert amp.check_sql("TRUNCATE bar") is not None
    assert amp.check_sql("DELETE FROM baz") is not None


def test_check_sql_allows_safe_update():
    """check_sql passes a safe UPDATE."""
    assert amp.check_sql("UPDATE state_compliance_thresholds SET value=100 WHERE threshold_key='k'") is None
