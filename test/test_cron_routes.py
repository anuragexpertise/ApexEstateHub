"""The external scheduler's trigger: secret required, one run at a time, restricted login for the child."""
import pytest
from flask import Flask

from app.routes import cron_routes as cr


@pytest.fixture()
def setup(monkeypatch):
    started = []

    class _Proc:
        def __init__(self, args, cwd, env):
            started.append(env)

        def poll(self):
            return None

    monkeypatch.setattr(cr.subprocess, "Popen", _Proc)
    monkeypatch.setattr(cr, "_child", None)
    monkeypatch.setenv("CRON_SECRET", "s3cret")
    monkeypatch.setenv("JOB_DATABASE_URL", "postgresql://job@h/db")
    app = Flask(__name__)
    app.register_blueprint(cr.cron_bp)
    return app.test_client(), started


def test_tick(setup):
    client, started = setup
    url, auth = "/internal/cron/tick", {"Authorization": "Bearer s3cret"}
    assert client.post(url).status_code == 401
    assert client.post(url, headers=auth).status_code == 202
    assert client.post(url, headers=auth).status_code == 409
    assert len(started) == 1 and started[0]["DATABASE_URL"] == "postgresql://job@h/db"


def test_previous_failure_is_reported(setup, monkeypatch):
    client, _ = setup
    monkeypatch.setattr(cr, "_child", type("Done", (), {"returncode": 1, "poll": lambda self: 1})())
    res = client.post("/internal/cron/tick", headers={"Authorization": "Bearer s3cret"})
    assert res.status_code == 202 and res.get_json()["previous_exit"] == 1


def test_off_without_configuration(setup, monkeypatch):
    client, _ = setup
    monkeypatch.delenv("CRON_SECRET")
    assert client.post("/internal/cron/tick").status_code == 503
