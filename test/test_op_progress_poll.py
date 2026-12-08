"""The progress modal's poll result: what the bar, label and message show at each stage of a tracked action."""
from dash import no_update

from app.dash_apps.callbacks import op_progress_callbacks as opc
from app.services import op_progress


def _row(status="running", step=0, total=5, message="Starting"):
    return {"status": status, "step": step, "steps_total": total, "message": message}


def test_running_row_moves_the_bar_and_shows_the_step_message():
    out = opc.poll_outputs(_row(step=2, message="Creating the society"), {"miss": 3})
    assert out[0] == 40 and out[1] == "40%" and out[2] == "Creating the society"
    assert out[3] is no_update and out[4] is False          # modal stays open; disabled=False re-arms the next poll
    assert out[6] == {"miss": 0}                             # a real row resets the miss counter


def test_narrow_bar_has_no_clipped_label():
    out = opc.poll_outputs(_row(step=0), {})
    assert out[0] == 5 and out[1] == ""                      # 5% is too narrow to hold text


def test_done_fills_the_bar_labels_it_and_closes_the_modal():
    out = opc.poll_outputs(_row("done", step=5, message="Society registered"), {})
    assert out[0] == 100 and out[1] == "100%" and out[2] == "Society registered"
    assert out[3] is False and out[4] is True
    assert out[5]["token"] and out[5]["token"] != "x"        # fresh token for the next action


def test_done_without_message_still_says_done():
    assert opc.poll_outputs(_row("done", message=None), {})[2] == "Done"


def test_failed_closes_quietly_and_keeps_the_toast_as_the_reason():
    out = opc.poll_outputs(_row("failed", step=1, message="Failed"), {})
    assert out[:3] == (no_update, no_update, no_update)
    assert out[3] is False and out[4] is True and out[5]["token"]


def test_each_registration_step_is_a_distinct_increasing_percent():
    pcts = [op_progress.percent(_row(step=n)) for n in range(0, 5)]
    assert pcts == sorted(set(pcts)) and pcts[-1] < 100     # 100 is reserved for done


def test_poll_cadence_and_give_up_window_agree():
    assert opc.POLL_MS * opc.MAX_MISSES >= 5000              # the modal waits >=5s for a row that never comes


# ── the table check must not need CREATE privilege ────────────────────────────────────────────────────────────
class _GuardedDB:
    """A database login like estatehub_app: it can read and write op_progress but any DDL is refused."""

    def __init__(self, table_exists):
        self.table_exists, self.sql = table_exists, []

    def _execute(self, sql, params=None, fetch_one=False, **kw):
        s = " ".join(sql.split())
        self.sql.append(s)
        if s.startswith("CREATE TABLE"):
            if self.table_exists:
                raise RuntimeError("permission denied for schema public")
            self.table_exists = True
            return None
        if "to_regclass" in s:
            return {"present": self.table_exists}
        return None


def test_restricted_login_does_not_run_ddl_when_the_table_exists(monkeypatch):
    fake = _GuardedDB(table_exists=True)
    monkeypatch.setattr(op_progress, "db", fake)
    monkeypatch.setattr(op_progress, "_ensured", False)
    op_progress._ensure_table()                              # used to raise, which switched tracking off
    assert not any(q.startswith("CREATE TABLE") for q in fake.sql)
    assert op_progress._ensured is True


def test_owner_login_still_creates_a_missing_table(monkeypatch):
    fake = _GuardedDB(table_exists=False)
    monkeypatch.setattr(op_progress, "db", fake)
    monkeypatch.setattr(op_progress, "_ensured", False)
    op_progress._ensure_table()
    assert any(q.startswith("CREATE TABLE") for q in fake.sql)


def test_every_poll_that_continues_rearms_the_interval():
    # Single-flight polling: each tick stops the Interval, so a poll that does not say disabled=False would end the polling.
    assert opc.poll_outputs(_row(step=1), {})[4] is False
    assert opc.poll_outputs(_row("done", step=5), {})[4] is True
    assert opc.poll_outputs(_row("failed"), {})[4] is True


def test_poll_is_driven_by_op_tick_not_the_interval_directly():
    import inspect
    src = inspect.getsource(opc.register_op_progress_callbacks)
    assert 'Input("op-tick", "data")' in src
    assert 'Input("op-poll", "n_intervals"),\n        State("op-token-store"' not in src
