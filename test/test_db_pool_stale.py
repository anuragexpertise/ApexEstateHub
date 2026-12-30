"""A pooled connection dropped while idle must be replaced, never leaked."""
import threading

import psycopg2

from database.db_manager import DatabaseManager


class _Cursor:
    def __init__(self, conn):
        self.conn = conn

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def execute(self, sql, params=None):
        if self.conn.dead:
            # What psycopg2 does when the server has gone: fail, then mark closed.
            self.conn.closed = 2
            raise psycopg2.OperationalError("server closed the connection unexpectedly")

    def fetchone(self):
        return {"ok": 1}


class _Conn:
    def __init__(self, dead=False):
        self.dead, self.closed = dead, 0

    def cursor(self):
        if self.closed:
            raise psycopg2.InterfaceError("connection already closed")
        return _Cursor(self)

    def commit(self):
        pass

    def rollback(self):
        pass


class _Pool:
    maxconn = 4

    def __init__(self, idle):
        self.idle, self.in_use = list(idle), set()

    def getconn(self):
        conn = self.idle.pop(0) if self.idle else _Conn()
        self.in_use.add(conn)
        return conn

    def putconn(self, conn, close=False):
        self.in_use.remove(conn)
        if not close:
            self.idle.append(conn)


def _db(pool):
    db = object.__new__(DatabaseManager)
    db._pool, db._slots, db._slot_wait, db._last_error = pool, threading.BoundedSemaphore(4), 1.0, ""
    return db


def test_every_idle_connection_dead_is_replaced():
    pool = _Pool([_Conn(dead=True) for _ in range(4)])
    assert _db(pool).execute("SELECT 1", fetch_one=True) == {"ok": 1}
    assert not pool.in_use
    assert [c.dead for c in pool.idle] == [False]


def test_connection_dying_during_use_is_still_returned():
    pool = _Pool([])
    with_conn = _db(pool)._conn()
    conn = with_conn.__enter__()
    conn.dead = True            # cleanup RESET now fails
    try:
        with_conn.__exit__(psycopg2.InterfaceError, psycopg2.InterfaceError("gone"), None)
    except psycopg2.InterfaceError:
        pass
    assert not pool.in_use and not pool.idle
