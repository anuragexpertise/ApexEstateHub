# test/live_db_gate.py
"""
Guard for the tests that talk to a real PostgreSQL.

Those tests are skipped unless a database is configured, and the obvious way to
configure one — `load_dotenv()` picking up `PGHOST`/`DATABASE_URL` from .env —
is exactly the wrong trigger. .env in this repo points at a real remote Aiven
database, and these tests write through application handlers, so a plain
`pytest test/` would silently execute against it. That is not hypothetical: a
full-suite run did exactly this and wrote to the remote database.

So the live tests require an explicit opt-in as well as a reachable database:

    ESTATEHUB_LIVE_TESTS=1 PGHOST=... PGDATABASE=... PGUSER=... pytest test/

Use the local, throwaway instance — not a shared or remote database.
"""

import os
from urllib.parse import urlsplit

# Set this to run the tests marked as needing a real database.
OPT_IN_ENV = "ESTATEHUB_LIVE_TESTS"

LIVE_DB_REASON = (
    f"needs a real Postgres and explicit opt-in: {OPT_IN_ENV}=1 "
    "(see test/live_db_gate.py) — and point PGHOST at a local throwaway "
    "instance, never a shared or remote database"
)


def live_db_enabled() -> bool:
    """True only when the live tests may run.

    Note pytest.mark.skipif() evaluates its first argument as Python source,
    so this must be a plain bool expression — passing the reason text there is a
    SyntaxError at collection time.
    """
    if os.getenv(OPT_IN_ENV, "").strip().lower() not in ("1", "true", "yes"):
        return False
    return bool(os.getenv("PGHOST")) and target_is_local()


def target_is_local() -> bool:
    """True only if the database the app would actually connect to is on this machine.

    These tests commit rows, so a remote target is refused even with the opt-in. The check uses the same
    resolution as the app: an incomplete PG* set falls back to DATABASE_URL, which may be the live database.
    """
    from database.db_config import connection_params, pg_vars_complete
    if pg_vars_complete():
        host = connection_params()["host"]
    else:
        url = os.getenv("DATABASE_URL", "").strip()
        if not url:
            return False
        host = urlsplit(url).hostname or ""
    return host in ("localhost", "127.0.0.1", "::1") or host.startswith("/")


# Back-compat alias for callers that want a reason string.
def live_db_skip_reason() -> str | None:
    return None if live_db_enabled() else LIVE_DB_REASON

_IMMUTABLE_TRIGGERS = {
    "receivables": "trg_receivables_immutable",
    "payables": "trg_payables_immutable",
}


def purge_rows(cur, table: str, where_sql: str, params=()):
    """Test-fixture cleanup of receivables / payables.

    Both tables are append-only in production (trg_*_immutable refuses every DELETE and locks settled rows), so a
    fixture cannot simply DELETE. This switches that one trigger off, deletes, and switches it back on. ALTER TABLE
    is transactional: the live tests run inside a transaction that is rolled back, so the trigger is never left
    disabled, and the re-enable below covers a test that commits. Needs the table owner, as the tests already use.
    """
    trg = _IMMUTABLE_TRIGGERS[table]
    cur.execute(f"ALTER TABLE {table} DISABLE TRIGGER {trg}")
    try:
        cur.execute(f"DELETE FROM {table} WHERE {where_sql}", tuple(params))
    finally:
        cur.execute(f"ALTER TABLE {table} ENABLE TRIGGER {trg}")
