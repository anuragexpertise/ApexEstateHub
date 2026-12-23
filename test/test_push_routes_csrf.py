"""The browser posts its push subscription with a Bearer token and no CSRF token."""
import pytest


@pytest.mark.parametrize("method,url", [
    ("post", "/api/push/subscribe"),
    ("delete", "/api/push/subscription"),
    ("post", "/api/push/fcm-token"),
    ("delete", "/api/push/fcm-token"),
])
def test_push_writes_reach_the_bearer_check_without_a_csrf_token(method, url):
    from app import create_app

    app = create_app()
    app.config.update(TESTING=True, WTF_CSRF_ENABLED=True)
    r = getattr(app.test_client(), method)(url, json={"endpoint": "https://push.example/x", "fcm_token": "t"})
    assert r.status_code == 401, r.get_data(as_text=True)
