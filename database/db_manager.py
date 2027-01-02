# database/db_manager.py
"""
Database manager for Aiven PostgreSQL.

Uses psycopg2 under the hood but accepts SQLAlchemy-style named
parameters (:name) in all queries — they are converted to %(name)s
before execution so every caller can use the same syntax.

Usage:
    from database.db_manager import db

    row  = db._execute("SELECT * FROM societies WHERE id = :id",
                       {"id": 1}, fetch_one=True)
    rows = db._execute("SELECT * FROM societies", fetch_all=True)
    db._execute("INSERT INTO societies (name) VALUES (:name)",
               {"name": "Test"})
"""

import os
import re
import time
import logging
import threading
from contextlib import contextmanager
from urllib.parse import quote, urlsplit

import psycopg2
import psycopg2.extras
from psycopg2 import pool

log = logging.getLogger(__name__)

# Load .env early so this module can be imported directly in scripts
try:
    from dotenv import load_dotenv
    load_dotenv(override=False)
except Exception:
    # dotenv is optional at runtime; if unavailable, environment must be set externally
    pass


# ── Named-param conversion ────────────────────────────────────────────────────

_NAMED_RE = re.compile(r":([a-zA-Z_][a-zA-Z0-9_]*)")


def _to_pyformat(sql: str, params: dict | None) -> tuple[str, tuple | None]:
    """
    Convert :name → %(name)s so psycopg2 can handle SQLAlchemy-style params.
    Positional %s queries with a tuple/list pass through unchanged.
    """
    if params is None:
        return sql, None

    if isinstance(params, dict):
        converted = _NAMED_RE.sub(r"%(\1)s", sql)
        return converted, params          # psycopg2 accepts dict with %(name)s

    # Already a tuple/list — positional style, leave as-is
    return sql, params


class DatabaseUnavailable(RuntimeError):
    """No connection pool could be built (network down, server full, bad credentials)."""


# ── Connection pool wrapper ───────────────────────────────────────────────────

class DatabaseManager:
    """Thread-safe Aiven PostgreSQL connection pool."""

    def __init__(self):
        self._pool: pool.ThreadedConnectionPool | None = None
        self._last_error: str = ""
        self._init_lock = threading.Lock()
        self._failed_at: float | None = None
        self._init_pool()

    @staticmethod
    def _safe_target(dsn: str) -> str:
        """host:port/db from a DSN, with credentials and query string removed."""
        try:
            parts = urlsplit(dsn)
            return f"{parts.hostname}:{parts.port or 5432}{parts.path}"
        except Exception:
            return "<unparseable DSN>"

    # ── Pool init ─────────────────────────────────────────────────────────────

    def _dsn(self) -> str:
        raw = os.getenv("DATABASE_URL", "").strip()
        if raw:
            dsn = raw.replace("postgres://", "postgresql://", 1)
            # A single DATABASE_URL used to skip the timezone option below, so the session ran in the server default
            # (usually UTC). CURRENT_DATE then lagged today_ist() between 00:00 and 05:30 IST, and freshly seated
            # office-bearers (term_start = today_ist()) were invisible until the date rolled over in UTC.
            # Not applied when the URL already sets options, when PG_SKIP_STARTUP_OPTIONS=1, or for a host with
            # "-pooler" in its name. Connection poolers (PgBouncer on Aiven) can reject startup
            # options: behind one, set PG_SKIP_STARTUP_OPTIONS=1 and run
            #   ALTER DATABASE <db> SET timezone = 'Asia/Kolkata';
            # once instead, which applies whatever the connection path.
            host = (urlsplit(dsn).hostname or "").lower()
            skip = os.getenv("PG_SKIP_STARTUP_OPTIONS", "").strip().lower() in ("1", "true", "yes")
            if not skip and "options=" not in dsn and "-pooler" not in host:
                tz = os.getenv("TZ", "Asia/Kolkata")
                tz = {"Asia/Calcutta": "Asia/Kolkata"}.get(tz, tz)
                dsn += ("&" if "?" in dsn else "?") + f"options={quote(f'-c timezone={tz}')}"
            return dsn

        host   = os.getenv("PGHOST",     "").strip()
        port   = os.getenv("PGPORT",     "5432").strip() or "5432"
        dbname = os.getenv("PGDATABASE", "").strip()
        user   = os.getenv("PGUSER",     "").strip()
        pw     = os.getenv("PGPASSWORD", "").strip()
        ssl    = os.getenv("PGSSLMODE",  "require").strip()

        # Additional SSL CA env var names used across the codebase
        ssl_ca_env = os.getenv('PGSSLROOTCERT') or os.getenv('PGSSL_CA') or os.getenv('PGSSLROOTCA')

        if not all([host, dbname, user, pw]):
            raise RuntimeError(
                "Database env vars missing: PGHOST / PGDATABASE / PGUSER / PGPASSWORD"
            )

        dsn = f"postgresql://{user}:{quote(pw)}@{host}:{port}/{dbname}?sslmode={ssl}"

        # If an SSL root cert is provided as a file path, expand and append it to the DSN
        if ssl_ca_env:
            ca_path = os.path.expanduser(ssl_ca_env)
            ca_path = os.path.abspath(ca_path)
            if os.path.isfile(ca_path):
                # Only append if not already present
                if 'sslrootcert=' not in dsn:
                    dsn = dsn + f"&sslrootcert={ca_path}"
                    
        # Force PostgreSQL to operate in the local system timezone.
        # BUG (found while auditing Fund Management, 2026-09): only the
        # space in "-c timezone=<tz>" was percent-encoded (%20); the '='
        # inside the option value was left literal. libpq's URI parser reads
        # every "key=value" pair in the query string, so it saw
        # options=-c%20timezone as the key/value and then choked on the
        # SECOND '=' before the tz name with "extra key/value separator '='
        # in URI query parameter: options" — psycopg2 raised on every
        # connection attempt for any deployment using PGHOST/PGUSER/... (i.e.
        # not passing a single DATABASE_URL), which fails self._init_pool()
        # and leaves db._pool = None: every DB-backed card (Fund Management's
        # selector included) then shows a silent connection-pool error.
        # Fixed by percent-encoding the WHOLE "-c timezone=<tz>" value with
        # urllib.parse.quote(), which is what the DSN's own `quote(pw)` above
        # already does for the password for the identical reason.
        tz = os.getenv("TZ", "Asia/Kolkata")
        # "Asia/Calcutta" is the old name of the same zone and is a common TZ value on developer machines, but not every
        # Postgres build ships that alias ("invalid value for parameter TimeZone"), which refuses every connection.
        tz = {"Asia/Calcutta": "Asia/Kolkata"}.get(tz, tz)
        # Aiven's PgBouncer connection pools reject the "options" startup
        # parameter with "unsupported startup parameter: options", which
        # fails every connection. Set PG_SKIP_STARTUP_OPTIONS=1 on the host
        # (Render) when connecting through a PgBouncer pool.
        skip_opts = os.getenv("PG_SKIP_STARTUP_OPTIONS", "").strip().lower() in ("1", "true", "yes")
        if not skip_opts:
            dsn += f"&options={quote(f'-c timezone={tz}')}"

        return dsn

    def _ensure_pool(self):
        """Build the pool once. Without the lock every scheduler and request thread that found no pool opened its own
        `minconn` connections at the same moment, which alone can fill a small server."""
        with self._init_lock:
            if self._pool is not None:
                return
            # Threads that queued behind a failed attempt reuse its error instead of each dialling again.
            if self._failed_at is not None and time.monotonic() - self._failed_at < 5:
                return
            self._init_pool()

    def _init_pool(self):
        dsn = ""
        try:
            dsn = self._dsn()
            # psycopg2 CLOSES every returned connection once `minconn` idle ones are already held, and getconn() holds
            # a lock while it opens a new TLS connection. With minconn=1 any concurrent Dash callbacks therefore
            # reconnect on nearly every query, one at a time (the "getconn() took 0.8s, 1.6s, 2.4s" log pattern). Default to 4 idle connections; lower DB_POOL_MIN only if the database's connection limit
            # demands it. maxconn must stay >= minconn.
            _min = max(1, int(os.getenv("DB_POOL_MIN", "4")))
            _max = max(_min, int(os.getenv("DB_POOL_MAX", "10")))
            # psycopg2's pool never blocks: getconn() raises "connection pool exhausted" the instant all maxconn are
            # out. Dash fires bursts of concurrent callbacks (polls + a worker job), so callers queue on this
            # semaphore instead of failing. One slot per pooled connection; created once and kept across rebuilds.
            if getattr(self, "_slots", None) is None:
                self._slots = threading.BoundedSemaphore(_max)
                self._slot_wait = float(os.getenv("DB_POOL_WAIT", "20"))
            build = lambda minconn: pool.ThreadedConnectionPool(
                minconn=minconn,
                maxconn=_max,
                dsn=dsn,
                cursor_factory=psycopg2.extras.RealDictCursor,
                connect_timeout=15,
                keepalives=1,
                keepalives_idle=30,
                keepalives_interval=10,
                keepalives_count=5,
            )
            try:
                self._pool = build(_min)
            except psycopg2.OperationalError as exc:
                if _min == 1 or "connection slots" not in str(exc):
                    raise
                log.warning("Server is nearly full; starting the pool with 1 connection instead of %d", _min)
                self._pool = build(1)
            self._failed_at = None
            self._last_error = ""
            log.info("✅ DB pool initialised (%s)", self._safe_target(dsn))
        except Exception as exc:
            target = self._safe_target(dsn) if dsn else "<no DSN built>"
            self._last_error = f"{type(exc).__name__}: {exc}".strip()
            # print() as well: this module logs with print() elsewhere, and the
            # message must reach Render's log stream even if logging is unconfigured.
            print(f"❌ DB pool init failed for {target}: {self._last_error}")
            log.error("❌ DB pool init failed for %s: %s", target, self._last_error)
            self._pool = None
            self._failed_at = time.monotonic()

    # ── Connection context manager ────────────────────────────────────────────

    @staticmethod
    def _bind_actor(conn):
        """RESET and set the audit actor. This is also the liveness check: it is the first
        statement on a checkout, so a connection dropped while idle fails here."""
        try:
            from app.security.audit_context import get_actor
            _aid, _arole = get_actor()
        except Exception:  # noqa: BLE001
            # audit_context may not be importable in some contexts; actor stays NULL.
            _aid, _arole = None, None
        with conn.cursor() as _cur:
            _cur.execute("RESET app.actor_id")
            _cur.execute("RESET app.actor_role")
            if _aid is not None:
                _cur.execute("SET app.actor_id = %s", (str(_aid),))
            if _arole:
                _cur.execute("SET app.actor_role = %s", (_arole,))

    def _checkout(self, p):
        """Return a live connection with the actor bound, discarding dead pooled ones."""
        last = None
        # At most maxconn idle connections can be stale; one more try opens a fresh one.
        for _ in range(getattr(p, "maxconn", 10) + 1):
            _t0 = time.monotonic()
            conn = p.getconn()
            _elapsed = time.monotonic() - _t0
            if _elapsed > 0.5:
                print(f"    ↳ getconn() took {_elapsed:.2f}s (new/blocked connection)")
            try:
                self._bind_actor(conn)
                return conn
            except (psycopg2.OperationalError, psycopg2.InterfaceError) as exc:
                last = exc
                log.warning("Discarding dead pooled connection: %s", exc)
                p.putconn(conn, close=True)
            except Exception:  # noqa: BLE001
                log.warning("Could not bind the audit actor", exc_info=True)
                return conn
        raise psycopg2.OperationalError(f"No live database connection: {last}")

    @contextmanager
    def _conn(self):
        if self._pool is None:
            self._ensure_pool()
        p = self._pool                      # the pool this connection comes from; putconn must go back to the same one
        if p is None:
            raise DatabaseUnavailable(
                "Database connection pool unavailable"
                + (f" ({self._last_error})" if self._last_error else "")
            )

        if not self._slots.acquire(timeout=self._slot_wait):
            raise RuntimeError(
                f"Database busy: no free connection after {self._slot_wait:.0f}s "
                "(a connection is being held too long - check for long transactions)"
            )
        conn = None
        broken = False
        try:
            conn = self._checkout(p)
            try:
                yield conn
                try:
                    conn.commit()
                except (psycopg2.OperationalError, psycopg2.InterfaceError) as exc:
                    # The connection dropped while COMMIT was in flight: the server
                    # may or may not have committed. execute() must NOT re-run the
                    # statement (a ledger posting or insert would be applied twice).
                    exc.commit_outcome_unknown = True
                    raise
            except Exception as exc:
                broken = isinstance(exc, (psycopg2.OperationalError, psycopg2.InterfaceError))
                try:
                    conn.rollback()
                except Exception:
                    broken = True
                raise
        finally:
            if conn is not None:
                discard = broken or bool(conn.closed)
                if not discard:
                    try:
                        # Start the next checkout from a clean session.
                        with conn.cursor() as _cur:
                            _cur.execute("RESET app.actor_id")
                            _cur.execute("RESET app.actor_role")
                    except Exception:  # noqa: BLE001
                        discard = True
                # Always hand it back, or the pool counts it as in use for ever.
                try:
                    p.putconn(conn, close=discard)
                except Exception:
                    log.exception("could not return a connection to the pool")
            self._slots.release()

    # ── public execute ────────────────────────────────────────────────────────

    def execute(
        self,
        sql: str,
        params=None,
        fetch_one: bool = False,
        fetch_all: bool = False,
    ):
        """
        Execute a query and optionally return rows.

        Args:
            sql:       Query string with :name placeholders (or bare %s).
            params:    dict for named params, tuple/list for positional, None for no params.
            fetch_one: Return the first row as a dict (or None).
            fetch_all: Return all rows as a list of dicts.

        Returns:
            dict | list[dict] | None depending on fetch_* flags.
        """
        converted_sql, converted_params = _to_pyformat(sql, params)

        retries = 2
        for attempt in range(retries + 1):
            _t0 = time.monotonic()
            try:
                with self._conn() as conn:
                    _t_exec0 = time.monotonic()
                    cur = conn.cursor()
                    cur.execute(converted_sql, converted_params)
                    _exec_elapsed = time.monotonic() - _t_exec0

                    if fetch_one:
                        row = cur.fetchone()
                        print(f"  ⏱ DB query ok (attempt {attempt + 1}) total={time.monotonic() - _t0:.2f}s exec={_exec_elapsed:.2f}s")
                        return dict(row) if row else None

                    if fetch_all:
                        rows = cur.fetchall()
                        print(f"  ⏱ DB query ok (attempt {attempt + 1}) total={time.monotonic() - _t0:.2f}s exec={_exec_elapsed:.2f}s")
                        return [dict(r) for r in rows] if rows else []

                    print(f"  ⏱ DB query ok (attempt {attempt + 1}) total={time.monotonic() - _t0:.2f}s exec={_exec_elapsed:.2f}s")
                    return None          # DML with no fetch

            except psycopg2.OperationalError as exc:
                _elapsed = time.monotonic() - _t0
                if getattr(exc, "commit_outcome_unknown", False):
                    log.error("DB connection lost during COMMIT; outcome unknown, not retrying: %s", exc)
                    raise
                # Stale connection: _conn() already discarded it, so the retry gets a fresh one. The pool is NOT torn down
                # (that orphaned every in-flight connection and made other threads' putconn() fail).
                if attempt < retries:
                    print(f"⚠️  DB operational error (attempt {attempt + 1}, {_elapsed:.2f}s elapsed): {exc}")
                    time.sleep(0.5)
                else:
                    print(f"  ❌ DB query failed after {retries} retries ({_elapsed:.2f}s on final attempt): {exc}")
                    raise

    # Alias so existing code that calls db._execute() still works
    def _execute(self, sql, params=None, fetch_one=False, fetch_all=False):
        return self.execute(sql, params, fetch_one=fetch_one, fetch_all=fetch_all)

    # ── Health check ──────────────────────────────────────────────────────────

    def is_healthy(self) -> bool:
        try:
            self.execute("SELECT 1", fetch_one=True)
            return True
        except Exception:
            return False

    def close(self):
        if self._pool:
            self._pool.closeall()
            self._pool = None


# ── Singleton ─────────────────────────────────────────────────────────────────
db = DatabaseManager()
