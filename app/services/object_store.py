"""Mirror of uploaded files (app/assets/<folder>/...) in Cloudflare R2 or any S3-compatible store.

The app keeps reading and writing local files. This module copies them out after each POST request and copies them back
before the server starts, so a host with a throwaway filesystem (Render) loses nothing. Off unless all R2_* are set.

    python -m app.services.object_store restore   # bucket -> disk (container start)
    python -m app.services.object_store push      # disk -> bucket (one-off, for files that already exist)

Deletions are not mirrored: a file deleted locally stays in the bucket and returns on the next restore.
"""
from __future__ import annotations

import logging
import os
import sys
from pathlib import Path

log = logging.getLogger(__name__)

ROOT = Path(__file__).resolve().parents[1] / "assets"
_VARS = ("R2_ENDPOINT_URL", "R2_BUCKET", "R2_ACCESS_KEY_ID", "R2_SECRET_ACCESS_KEY")
_SKIP = (".part", ".tmp")
_seen: dict[str, tuple[int, int]] = {}


def enabled() -> bool:
    return all(os.getenv(v) for v in _VARS)


def _client():
    import boto3
    from botocore.config import Config
    return boto3.client(
        "s3", endpoint_url=os.environ["R2_ENDPOINT_URL"], region_name=os.getenv("R2_REGION", "auto"),
        aws_access_key_id=os.environ["R2_ACCESS_KEY_ID"], aws_secret_access_key=os.environ["R2_SECRET_ACCESS_KEY"],
        config=Config(connect_timeout=5, read_timeout=20, retries={"max_attempts": 3},
                      request_checksum_calculation="when_required", response_checksum_validation="when_required"))


def _uploads():
    """Files inside a sub-folder of assets. The CSS / JS at the top level ship with the code and are left alone."""
    for p in ROOT.glob("*/**/*"):
        if p.is_file() and p.suffix not in _SKIP:
            yield p.relative_to(ROOT).as_posix(), p


def _signature(p: Path) -> tuple[int, int]:
    s = p.stat()
    return s.st_size, s.st_mtime_ns


def mark_existing() -> None:
    for key, p in _uploads():
        _seen[key] = _signature(p)


def push_changed() -> int:
    """Upload files that are new or changed. A failure is logged and retried on the next call."""
    client, sent = None, 0
    for key, p in _uploads():
        try:
            sig = _signature(p)
            if _seen.get(key) == sig:
                continue
            client = client or _client()
            client.upload_file(str(p), os.environ["R2_BUCKET"], key)
            _seen[key] = sig
            sent += 1
        except Exception:  # noqa: BLE001 - never fail the person's request over the copy
            log.exception("R2 upload failed: %s", key)
    return sent


def _download(client, key: str) -> bool:
    root = ROOT.resolve()
    dest = (root / key).resolve()
    if root not in dest.parents or dest.parent == root:
        return False
    dest.parent.mkdir(parents=True, exist_ok=True)
    tmp = dest.with_name(f"{dest.name}.{os.getpid()}.part")
    try:
        client.download_file(os.environ["R2_BUCKET"], key, str(tmp))
        os.replace(tmp, dest)
    finally:
        tmp.unlink(missing_ok=True)
    return True


def restore() -> int:
    """Copy every object to disk. Raises on failure, so a container never starts with files missing."""
    client, count = _client(), 0
    for page in client.get_paginator("list_objects_v2").paginate(Bucket=os.environ["R2_BUCKET"]):
        for obj in page.get("Contents", []):
            count += _download(client, obj["Key"])
    return count


def fetch(key: str) -> None:
    """Fetch one file that is not on disk (uploaded after this instance restored). Missing objects are ignored."""
    if not enabled() or (ROOT / key).is_file():
        return
    try:
        _download(_client(), key)
    except Exception as e:  # noqa: BLE001
        log.warning("R2 fetch failed for %s: %s", key, e)


def init_app(app) -> None:
    if not enabled():
        return
    from flask import request
    mark_existing()

    @app.after_request
    def _mirror_uploads(response):
        if request.method == "POST":
            push_changed()
        return response


def main(argv: list[str]) -> int:
    if argv not in (["restore"], ["push"]):
        print("usage: python -m app.services.object_store restore|push", file=sys.stderr)
        return 2
    if not enabled():
        print("R2 not configured (R2_* unset): nothing to do")
        return 0
    if argv == ["restore"]:
        print(f"restored {restore()} file(s) from R2")
        return 0
    total = sum(1 for _ in _uploads())
    sent = push_changed()
    print(f"pushed {sent} of {total} file(s) to R2")
    return 0 if sent == total else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
