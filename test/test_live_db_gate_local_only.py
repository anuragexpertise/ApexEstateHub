from test import live_db_gate as gate


def _env(monkeypatch, host):
    for k, v in (("ESTATEHUB_LIVE_TESTS", "1"), ("PGHOST", host), ("PGDATABASE", "d"), ("PGUSER", "u")):
        monkeypatch.setenv(k, v)


def test_live_tests_refuse_a_remote_database(monkeypatch):
    _env(monkeypatch, "pg-x.aivencloud.com")
    assert gate.live_db_enabled() is False


def test_live_tests_run_against_a_local_database(monkeypatch):
    _env(monkeypatch, "localhost")
    assert gate.live_db_enabled() is True
