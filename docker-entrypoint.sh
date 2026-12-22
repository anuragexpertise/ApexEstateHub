#!/bin/sh
set -e
python -m app.services.object_store restore
exec gunicorn wsgi:server --bind "0.0.0.0:${PORT:-10000}" \
  --workers "${WEB_CONCURRENCY:-1}" --threads "${WEB_THREADS:-8}" --timeout 120
