"""A password change or reset voids every JWT issued before it.

Until now a reset cleared the PIN, the pattern and the trusted devices but a stolen refresh token (30 days) kept minting
access tokens. users.password_changed_at is stamped by the trg_users_password_changed trigger, and jwt_handler refuses a
token whose `iat` is before it: in authenticate_bearer (every bearer route), in refresh_access_token, and in the live
/auth/refresh route, which has its own decode path and does not call refresh_access_token.

The first half runs anywhere. The last tests need a real Postgres and the explicit opt-in (test/live_db_gate.py):

    ESTATEHUB_LIVE_TESTS=1 PGHOST=127.0.0.1 PGPORT=... PGDATABASE=... PGUSER=... pytest test/test_token_revocation_on_password_change.py
"""
import re
import time
from pathlib import Path

import jwt
import pytest
from flask import Flask

from test.live_db_gate import LIVE_DB_REASON, live_db_enabled

ROOT = Path(__file__).resolve().parent.parent
SCHEMA = (ROOT / "database" / "estatehub.sql").read_text(encoding="utf-8")
# A cutoff in the recent past, so every token below can carry a real, not-in-the-future `iat` (PyJWT rejects a future one).
NOW = int(time.time()) - 100


class _FakeUser:
    def __init__(self, uid=7, role="staff", society_id=1):
        self.id, self.role, self.society_id, self.linked_id, self.email = uid, role, society_id, None, "u@x.in"


@pytest.fixture()
def handler(monkeypatch):
    from app.auth import jwt_handler
    monkeypatch.setattr(jwt_handler.User, "get", staticmethod(lambda uid, **kw: _FakeUser(uid)))
    monkeypatch.setattr(jwt_handler, "is_blacklisted", lambda jti: False)
    return jwt_handler


def _token(handler, *, iat, typ="access", drop_iat=False, uid=7):
    payload = {"user_id": uid, "type": typ, "jti": f"j{iat}{typ}", "exp": int(time.time()) + 600}
    if not drop_iat:
        payload["iat"] = iat
    return jwt.encode(payload, handler.JWT_SECRET, algorithm="HS256")


def _cutoff(monkeypatch, handler, changed):
    monkeypatch.setattr(handler, "password_changed_epoch", lambda uid: changed)


# ── the decision ─────────────────────────────────────────────────────────────────────────────────────────────────

def test_a_token_issued_before_the_change_is_revoked(handler, monkeypatch):
    _cutoff(monkeypatch, handler, NOW)
    user, err = handler.authenticate_bearer(_token(handler, iat=NOW - 1))
    assert user is None and err == "Token revoked"


@pytest.mark.parametrize("offset", [0, 1, 90])
def test_a_token_issued_in_or_after_the_change_second_is_accepted(handler, monkeypatch, offset):
    """A sign-in right after the change must work. The cutoff is whole seconds, so iat == cutoff is NOT stale."""
    _cutoff(monkeypatch, handler, NOW)
    user, err = handler.authenticate_bearer(_token(handler, iat=NOW + offset))
    assert err is None and user.id == 7


def test_no_cutoff_means_nothing_is_revoked(handler, monkeypatch):
    """password_changed_at is NULL until a password changes, so existing sessions are untouched by the migration."""
    _cutoff(monkeypatch, handler, None)
    assert handler.authenticate_bearer(_token(handler, iat=1))[1] is None


def test_a_token_without_iat_is_stale_only_when_there_is_a_cutoff(handler, monkeypatch):
    _cutoff(monkeypatch, handler, NOW)
    assert handler.authenticate_bearer(_token(handler, iat=0, drop_iat=True))[1] == "Token revoked"
    _cutoff(monkeypatch, handler, None)
    assert handler.authenticate_bearer(_token(handler, iat=0, drop_iat=True))[1] is None


def test_refresh_token_cannot_outlive_a_password_change(handler, monkeypatch):
    """The real exposure: a 30-day refresh token must stop minting access tokens after a reset."""
    monkeypatch.setattr(handler, "blacklist_token", lambda *a, **k: None)
    _cutoff(monkeypatch, handler, NOW)
    new_access, err = handler.refresh_access_token(_token(handler, iat=NOW - 60, typ="refresh"))
    assert new_access is None and err == "Token revoked"
    _cutoff(monkeypatch, handler, NOW - 120)
    new_access, err = handler.refresh_access_token(_token(handler, iat=NOW - 60, typ="refresh"))
    assert err is None and new_access


def test_the_revoked_token_is_not_retired_into_the_blacklist(handler, monkeypatch):
    """A rejected refresh must not spend a blacklist write: nothing was rotated."""
    calls = []
    monkeypatch.setattr(handler, "blacklist_token", lambda *a, **k: calls.append(a))
    _cutoff(monkeypatch, handler, NOW)
    handler.refresh_access_token(_token(handler, iat=NOW - 60, typ="refresh"))
    assert calls == []


# ── the lookup ───────────────────────────────────────────────────────────────────────────────────────────────────

def test_the_epoch_is_floored_not_rounded(handler, monkeypatch):
    """::BIGINT of a numeric ROUNDS, so a change at 12:00:00.7 would read 12:00:01 and a sign-in at 12:00:00.9
    (iat 12:00:00) would be revoked as stale. The query must FLOOR."""
    seen = {}

    class FakeDb:
        def _execute(self, sql, params=None, **kw):
            seen["sql"], seen["params"] = sql, params
            return {"changed": NOW}

    monkeypatch.setattr(handler, "db", FakeDb())
    assert handler.password_changed_epoch(7) == NOW
    assert re.search(r"FLOOR\(\s*EXTRACT\(EPOCH FROM password_changed_at\)\s*\)", seen["sql"]) and seen["params"] == (7,)


def test_a_missing_column_or_db_error_does_not_lock_everyone_out(handler, monkeypatch, caplog):
    """A deploy that lands before `alter_database.py --upsert` must still serve requests; it is logged."""
    class BrokenDb:
        def _execute(self, *a, **k):
            raise RuntimeError('column "password_changed_at" does not exist')

    monkeypatch.setattr(handler, "db", BrokenDb())
    with caplog.at_level("WARNING"):
        assert handler.password_changed_epoch(7) is None
        assert handler.authenticate_bearer(_token(handler, iat=1))[1] is None
    assert "no cutoff applied" in caplog.text


# ── /auth/refresh: the route that does not use refresh_access_token ──────────────────────────────────────────────

@pytest.fixture()
def client(handler, monkeypatch):
    from app.routes import auth as auth_routes
    monkeypatch.setattr(auth_routes.User, "get", staticmethod(lambda uid, **kw: _FakeUser(uid)))
    app = Flask(__name__)
    app.config.update(SECRET_KEY="t", TESTING=True)
    app.register_blueprint(auth_routes.auth_bp, url_prefix="/auth")
    return app.test_client()


def test_auth_refresh_route_refuses_a_refresh_token_older_than_the_change(handler, client, monkeypatch):
    _cutoff(monkeypatch, handler, NOW)
    old = _token(handler, iat=NOW - 60, typ="refresh")
    r = client.post("/auth/refresh", json={"refresh_token": old})
    assert r.status_code == 401 and r.get_json()["success"] is False
    assert "access_token" not in r.get_json()


def test_auth_refresh_route_still_refreshes_a_token_issued_after_the_change(handler, client, monkeypatch):
    _cutoff(monkeypatch, handler, NOW - 120)
    fresh = _token(handler, iat=NOW - 60, typ="refresh")
    r = client.post("/auth/refresh", json={"refresh_token": fresh})
    assert r.status_code == 200 and r.get_json()["access_token"]


# ── the schema ───────────────────────────────────────────────────────────────────────────────────────────────────

def test_schema_has_the_column_and_the_trigger():
    users = re.search(r"CREATE TABLE users \((.*?)\n\);", SCHEMA, re.S).group(1)
    assert re.search(r"password_changed_at\s+TIMESTAMPTZ,", users)          # nullable: NULL = no cutoff
    assert re.search(r"CREATE TRIGGER trg_users_password_changed\s+BEFORE UPDATE OF password_hash ON users\s+"
                     r"FOR EACH ROW EXECUTE FUNCTION trg_users_password_changed\(\);", SCHEMA)
    body = re.search(r"CREATE OR REPLACE FUNCTION trg_users_password_changed\(\).*?\$\$;", SCHEMA, re.S).group(0)
    assert "NEW.password_hash IS DISTINCT FROM OLD.password_hash" in body and "NEW.password_changed_at := NOW()" in body


def test_upsert_generator_adds_the_column_and_recreates_the_trigger():
    """A live database is brought up with alter_database.py --upsert, which generates its SQL from estatehub.sql."""
    import importlib.util
    spec = importlib.util.spec_from_file_location("make_upsert_sql", ROOT / "database" / "make_upsert_sql.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    upsert_sql, _summary = mod.build()
    assert "ADD COLUMN IF NOT EXISTS password_changed_at TIMESTAMPTZ" in upsert_sql
    assert "DROP TRIGGER IF EXISTS trg_users_password_changed ON users;" in upsert_sql
    assert "CREATE OR REPLACE FUNCTION trg_users_password_changed()" in upsert_sql


# ── real Postgres ────────────────────────────────────────────────────────────────────────────────────────────────

live = pytest.mark.skipif(not live_db_enabled(), reason=LIVE_DB_REASON)


@pytest.fixture()
def world():
    from werkzeug.security import generate_password_hash

    from database.db_manager import db
    if not db._execute("SELECT 1 AS x FROM information_schema.columns WHERE table_name='users' "
                       "AND column_name='password_changed_at'", fetch_one=True):
        pytest.skip("users.password_changed_at is not installed (run alter_database.py --upsert)")
    sid = db._execute("INSERT INTO societies (name) VALUES ('Token Revocation Test') RETURNING id", fetch_one=True)["id"]
    uid = db._execute(
        "INSERT INTO users (email, password_hash, role, society_id, must_change_password) "
        "VALUES (%s, %s, 'staff', %s, FALSE) RETURNING id",
        (f"staff-{sid}@example.test", generate_password_hash("Old!Passw0rd1"), sid), fetch_one=True)["id"]
    yield {"db": db, "uid": uid, "sid": sid}
    db._execute("DELETE FROM societies WHERE id = %s", (sid,))


@live
@pytest.mark.postgres_integration
@pytest.mark.parametrize("how", ["self_service", "forgot_password", "admin_team_reset"])
def test_every_password_writer_voids_old_tokens_and_spares_new_ones(world, how):
    """The three real writers, end to end against a real database: tokens minted before are refused, one minted after works."""
    from app.auth import jwt_handler as jh
    from app.services import auth_service, team_service

    uid, db = world["uid"], world["db"]
    old_access, old_refresh, _, _ = jh.generate_tokens_for(uid, "u@x.in", "staff", world["sid"])
    # Pin both tokens in the past so the same-second window cannot make this flaky.
    def aged(tok):
        p = jwt.decode(tok, jh.JWT_SECRET, algorithms=["HS256"])
        p["iat"] -= 30
        return jwt.encode(p, jh.JWT_SECRET, algorithm="HS256")
    old_access, old_refresh = aged(old_access), aged(old_refresh)

    assert jh.authenticate_bearer(old_access)[1] is None                      # valid before any change
    assert jh.password_changed_epoch(uid) is None

    if how == "self_service":
        assert auth_service.change_password(uid, "Old!Passw0rd1", "New!Passw0rd2")[0]
    elif how == "forgot_password":
        import hashlib
        db._execute("UPDATE users SET reset_token=%s, reset_token_expires=NOW()+interval '1 hour' WHERE id=%s",
                    (hashlib.sha256(b"tok").hexdigest(), uid))
        assert auth_service.reset_password("tok", "New!Passw0rd2")[0]
    else:
        admin = db._execute("INSERT INTO users (email, password_hash, role, society_id) VALUES (%s,'x','admin',%s) "
                            "RETURNING id", (f"adm-{world['sid']}@example.test", world["sid"]), fetch_one=True)["id"]
        ok, msg = team_service.reset_password(admin, "admin", world["sid"], uid, "New!Passw0rd2",
                                              actor_society_id=world["sid"])
        assert ok, msg

    assert jh.password_changed_epoch(uid) is not None
    assert jh.authenticate_bearer(old_access) == (None, "Token revoked")
    assert jh.refresh_access_token(old_refresh) == (None, "Token revoked")
    new_access, new_refresh, _, _ = jh.generate_tokens_for(uid, "u@x.in", "staff", world["sid"])
    assert jh.authenticate_bearer(new_access)[1] is None
    assert jh.refresh_access_token(new_refresh)[1] is None


@live
@pytest.mark.postgres_integration
def test_trigger_stamps_only_a_real_password_change(world):
    db, uid = world["db"], world["uid"]
    stamp = lambda: db._execute("SELECT password_changed_at AS t FROM users WHERE id=%s", (uid,), fetch_one=True)["t"]  # noqa: E731
    assert stamp() is None
    db._execute("UPDATE users SET last_login = NOW() WHERE id=%s", (uid,))
    assert stamp() is None                                                    # unrelated column
    same = db._execute("SELECT password_hash AS h FROM users WHERE id=%s", (uid,), fetch_one=True)["h"]
    db._execute("UPDATE users SET password_hash=%s, pin_hash=NULL WHERE id=%s", (same, uid))
    assert stamp() is None                                                    # named but unchanged
    db._execute("UPDATE users SET password_hash='different' WHERE id=%s", (uid,))
    assert stamp() is not None                                                # a real change
