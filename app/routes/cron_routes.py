"""Hourly job trigger for an external scheduler (Cloudflare Cron Triggers, see cloudflare/cron-worker).

POST /internal/cron/tick with "Authorization: Bearer $CRON_SECRET" starts `scripts/run_job.py tick` in a child process
and answers 202 at once, with the previous run's exit status. Results are in job_runs. The child logs in with JOB_DATABASE_URL (the restricted
estatehub_login), never the web app's DATABASE_URL.
"""
import hmac
import os
import subprocess
import sys
import threading
import time
from pathlib import Path

from flask import Blueprint, jsonify, request

cron_bp = Blueprint("cron", __name__)

_ROOT = Path(__file__).resolve().parents[2]
_MAX_SECONDS = 50 * 60          # a run still alive after this is hung: kill it so the next hour can start
_lock = threading.Lock()        # enough for WEB_CONCURRENCY=1
_child = None
_started = 0.0


@cron_bp.post("/internal/cron/tick")
def tick():
    global _child, _started
    secret, job_url = os.getenv("CRON_SECRET", ""), os.getenv("JOB_DATABASE_URL", "")
    if not secret or not job_url:
        return jsonify(error="cron not configured"), 503
    given = request.headers.get("Authorization", "")
    if not hmac.compare_digest(given.encode(), f"Bearer {secret}".encode()):
        return jsonify(error="unauthorized"), 401
    with _lock:
        if _child is not None and _child.poll() is None:
            if time.monotonic() - _started < _MAX_SECONDS:
                return jsonify(status="already running"), 409
            _child.kill()
            _child.wait()
        # Exit status of the run before this one (None after a restart): the trigger only ever sees 202 otherwise.
        previous = _child.returncode if _child is not None else None
        env = {**os.environ, "DATABASE_URL": job_url, "DB_POOL_MIN": "1", "DB_POOL_MAX": "2"}
        _child = subprocess.Popen([sys.executable, "scripts/run_job.py", "tick"], cwd=_ROOT, env=env)
        _started = time.monotonic()
    return jsonify(status="started", previous_exit=previous), 202
