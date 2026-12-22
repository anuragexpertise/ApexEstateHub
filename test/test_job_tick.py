"""One hourly cron covers all seven jobs."""
from app.services.job_runner import JOBS
from scripts.run_job import due_jobs


def test_daily_jobs_run_only_in_the_2am_run():
    assert due_jobs(14) == ["patrol", "watchdog"]
    assert due_jobs(2) == ["patrol", "billing", "anchors", "ratification", "expiry", "compliance", "watchdog"]
    assert set(due_jobs(2)) == set(JOBS)
