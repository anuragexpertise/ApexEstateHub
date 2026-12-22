"""Uploads are copied to object storage and come back on a fresh disk."""
from pathlib import Path

import pytest

from app.services import object_store as st


class _Bucket:
    def __init__(self):
        self.objects = {}

    def upload_file(self, path, bucket, key):
        self.objects[key] = Path(path).read_bytes()

    def download_file(self, bucket, key, path):
        Path(path).write_bytes(self.objects[key])

    def get_paginator(self, _):
        keys = [{"Key": k} for k in self.objects]
        return type("P", (), {"paginate": lambda self, **kw: [{"Contents": keys}]})()


@pytest.fixture()
def bucket(tmp_path, monkeypatch):
    b = _Bucket()
    monkeypatch.setattr(st, "ROOT", tmp_path)
    monkeypatch.setattr(st, "_client", lambda: b)
    monkeypatch.setattr(st, "_seen", {})
    monkeypatch.setenv("R2_BUCKET", "t")
    return b


def test_only_new_uploads_are_pushed_and_restored(bucket, tmp_path):
    (tmp_path / "style.css").write_text("ships with the code")
    (tmp_path / "2" / "evidence").mkdir(parents=True)
    f = tmp_path / "2" / "evidence" / "a.pdf"
    f.write_bytes(b"one")
    assert st.push_changed() == 1 and st.push_changed() == 0
    assert list(bucket.objects) == ["2/evidence/a.pdf"]
    f.unlink()
    assert st.restore() == 1 and f.read_bytes() == b"one"


def test_a_key_cannot_leave_the_assets_folder(bucket, tmp_path):
    bucket.objects = {"../evil.txt": b"x", "style.css": b"y", "1/../../evil.txt": b"z"}
    assert st.restore() == 0 and not (tmp_path.parent / "evil.txt").exists()
