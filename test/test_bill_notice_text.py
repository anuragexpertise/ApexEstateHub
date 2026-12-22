"""notify_bill_issued: the words a resident sees when the 02:00 billing run raises their bill."""
from datetime import date

from app.services import push_service as ps


def _capture(monkeypatch):
    sent = []
    monkeypatch.setattr(ps, "send_push_notification", lambda uid, title, body, **kw: sent.append((uid, title, body, kw)) or (True, "ok"))
    return sent


def test_single_month_bill_names_the_month_amount_and_due_date(monkeypatch):
    sent = _capture(monkeypatch)
    ps.notify_bill_issued(5, 1, 3600, date(2027, 1, 5), "Jan 2027")
    uid, title, body, kw = sent[0]
    assert (uid, title) == (5, "🧾 New Maintenance Bill")
    assert body == "Your bill for Jan 2027 is ready: ₹3,600.00. Due by 05 Jan 2027."
    assert kw["url"] == "/dashboard/owner-receivables"


def test_several_months_are_summed_into_one_message(monkeypatch):
    sent = _capture(monkeypatch)
    ps.notify_bill_issued(5, 3, 10800, date(2026, 11, 5))
    assert sent[0][1:3] == ("🧾 New Maintenance Bills", "3 new bills are ready, ₹10,800.00 in all. Due by 05 Nov 2026.")


def test_no_user_sends_nothing(monkeypatch):
    sent = _capture(monkeypatch)
    assert ps.notify_bill_issued(None, 1, 100)[0] is False and sent == []
