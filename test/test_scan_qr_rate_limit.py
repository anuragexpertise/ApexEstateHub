"""/api/scan-qr must tolerate the camera's steady one-frame-per-2s posting."""
from types import SimpleNamespace

from flask import Flask

from app.routes import scan
from app.utils import rate_limit


def _client(monkeypatch):
    monkeypatch.setattr(scan, "current_user", SimpleNamespace(
        is_authenticated=True, get_id=lambda: "7"))
    app = Flask(__name__)
    app.register_blueprint(scan.scan_bp)
    return app.test_client()


def test_limit_has_headroom_and_429_says_when_to_retry(monkeypatch):
    rate_limit.reset()
    client = _client(monkeypatch)
    # Empty imageData returns 400 before OpenCV runs, but still counts.
    codes = [client.post("/api/scan-qr", json={}).status_code for _ in range(90)]
    assert set(codes) == {400}
    blocked = client.post("/api/scan-qr", json={})
    assert blocked.status_code == 429
    assert 1 <= int(blocked.headers["Retry-After"]) <= 60
    rate_limit.reset()
