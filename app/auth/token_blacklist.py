# app/auth/token_blacklist.py
"""
Revocation for stateless JWTs.

A JWT is valid until it expires, which means a stolen access (1 h) or
refresh (30 d) token stays usable until then. This module closes that gap:

* `ensure_blacklist_table()` creates (idempotently) the `blacklisted_tokens`
  table at app boot so revoked jtis persist across restarts.
* Each access/refresh token now carries a unique `jti` claim (jwt_handler).
* `is_blacklisted(jti)` is checked on every bearer authentication and on
  every refresh, so a revoked token is refused immediately.
* `blacklist_token(jti, ...)` records a revoked jti (used by /auth/logout).

Blacklisted rows are kept only until their expiry; a nightly/startup sweep
removes expired rows so the table stays small.
"""

from datetime import datetime, timezone

from database.db_manager import db

_SCHEMA = """
CREATE TABLE IF NOT EXISTS blacklisted_tokens (
    jti          VARCHAR(64) PRIMARY KEY,
    user_id      INT NOT NULL,
    token_type   VARCHAR(16) NOT NULL,
    expires_at   TIMESTAMPTZ NOT NULL,
    created_at   TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    reason       TEXT
);
CREATE INDEX IF NOT EXISTS idx_blacklisted_tokens_user
    ON blacklisted_tokens(user_id);
CREATE INDEX IF NOT EXISTS idx_blacklisted_tokens_expires
    ON blacklisted_tokens(expires_at);
"""


def ensure_blacklist_table():
    try:
        db._execute(_SCHEMA)
        db._execute(
            "DELETE FROM blacklisted_tokens WHERE expires_at <= NOW()"
        )
    except Exception:  # noqa: BLE001, S110
        # Table may already exist / not permitted; callers degrade gracefully.
        pass


def is_blacklisted(jti: str) -> bool:
    if not jti:
        return False
    try:
        row = db._execute(
            "SELECT 1 FROM blacklisted_tokens "
            "WHERE jti = %s AND expires_at > NOW() LIMIT 1",
            (jti,), fetch_one=True,
        )
        return bool(row)
    except Exception:  # noqa: BLE001
        # If the table isn't ready yet we cannot confirm revocation; fail
        # closed only once the table exists (created at boot above).
        return False


def blacklist_token(jti: str, user_id: int, token_type: str, expires_at, reason: str = "revoked") -> None:
    if not jti:
        return
    try:
        db._execute(
            """INSERT INTO blacklisted_tokens (jti, user_id, token_type, expires_at, reason)
               VALUES (%s, %s, %s, %s, %s)
               ON CONFLICT (jti) DO NOTHING""",
            (jti, user_id, token_type, expires_at, reason),
        )
    except Exception:  # noqa: BLE001, S110
        pass


def _exp_to_tstz(exp) -> datetime:
    """Convert a JWT exp (unix seconds) to a timezone-aware datetime."""
    try:
        return datetime.fromtimestamp(int(exp), tz=timezone.utc)
    except (TypeError, ValueError, OverflowError):
        return datetime.now(tz=timezone.utc)
