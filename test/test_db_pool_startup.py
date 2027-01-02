"""Pool start-up: one pool however many threads ask, and a fallback when the server is nearly full."""
import threading
import time

import psycopg2

from database import db_manager as m


def _blank(monkeypatch):
    monkeypatch.setenv("DATABASE_URL", "postgresql://u:p@localhost:1/d")
    monkeypatch.setenv("DB_POOL_MIN", "4")
    d = m.DatabaseManager.__new__(m.DatabaseManager)
    d._pool, d._last_error, d._failed_at = None, "", None
    d._init_lock = threading.Lock()
    return d


def test_concurrent_callers_build_one_pool(monkeypatch):
    built = []

    def fake(**kw):
        time.sleep(0.05)
        built.append(kw["minconn"])
        return object()

    monkeypatch.setattr(m.pool, "ThreadedConnectionPool", fake)
    d = _blank(monkeypatch)
    threads = [threading.Thread(target=d._ensure_pool) for _ in range(8)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert built == [4]


def test_full_server_falls_back_to_one_connection(monkeypatch):
    asked = []

    def fake(**kw):
        asked.append(kw["minconn"])
        if kw["minconn"] > 1:
            raise psycopg2.OperationalError("FATAL: remaining connection slots are reserved")
        return object()

    monkeypatch.setattr(m.pool, "ThreadedConnectionPool", fake)
    d = _blank(monkeypatch)
    d._ensure_pool()
    assert asked == [4, 1] and d._pool is not None
