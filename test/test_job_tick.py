"""One hourly cron covers all seven jobs."""
from app.services.job_runner import JOBS
from scripts.run_job import DAILY, due_jobs


def test_daily_jobs_run_once_from_2am():
    assert due_jobs(1) == ["patrol", "watchdog"]
    assert due_jobs(14, set(DAILY)) == ["patrol", "watchdog"]
    assert due_jobs(14, set(DAILY) - {"billing"}) == ["patrol", "billing", "watchdog"]
    assert due_jobs(2) == ["patrol", "billing", "anchors", "ratification", "expiry", "compliance", "watchdog"]
    assert set(due_jobs(2)) == set(JOBS)
