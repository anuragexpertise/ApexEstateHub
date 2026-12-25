"""Sign-out revokes tokens; push endpoints must be public HTTPS."""
import pytest

from app.auth import jwt_handler as jh
from app.routes.push_routes import _is_public_https


def test_revoke_token_blacklists_both_kinds(monkeypatch):
    seen = []
    monkeypatch.setattr(jh, 'blacklist_token', lambda jti, uid, kind, exp, reason: seen.append((jti, uid, kind)))
    access, refresh, ajti, rjti = jh.generate_tokens_for(7, 'a@b.in', 'apartment', 1)
    assert jh.revoke_token(access) == 7
    assert jh.revoke_token(refresh) == 7
    assert seen == [(ajti, 7, 'access'), (rjti, 7, 'refresh')]
    assert jh.revoke_token(None) is None
    assert jh.revoke_token('not-a-token') is None


@pytest.mark.parametrize('url', ['https://fcm.googleapis.com/fcm/send/abc',
                                 'https://updates.push.services.mozilla.com/wpush/v2/abc',
                                 'https://web.push.apple.com/abc'])
def test_real_push_services_accepted(url):
    assert _is_public_https(url)


@pytest.mark.parametrize('url', ['http://fcm.googleapis.com/x', 'https://localhost/x', 'https://127.0.0.1/x',
                                 'https://169.254.169.254/x', 'https://10.0.0.5/x', 'https://[::1]/x', '', None, 5])
def test_local_or_plain_endpoints_refused(url):
    assert not _is_public_https(url)
