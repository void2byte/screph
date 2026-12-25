from types import SimpleNamespace
import pytest

import auth_core.secure_oauth_client as oauth_module
from auth_core.secure_oauth_client import SecureOAuthClient
from auth_core.oauth_callback_parameters import parse_oauth_callback


def test_oauth_token_exchange_uses_bounded_timeout_and_tls_verification(monkeypatch):
    monkeypatch.setattr(SecureOAuthClient, "_register_uri_scheme", lambda self: None)
    client = SecureOAuthClient(
        client_id="client-id",
        authorization_endpoint="https://screph.example/o/authorize/",
        token_endpoint="https://screph.example/o/token/",
        custom_scheme="screph",
    )
    client.session = None
    client.code_verifier = "verifier"
    calls = []

    def fake_post(url, **kwargs):
        calls.append((url, kwargs))
        return SimpleNamespace(
            raise_for_status=lambda: None,
            json=lambda: {"access_token": "token"},
        )

    monkeypatch.setattr(oauth_module, "OAuth2Session", None)
    monkeypatch.setattr("requests.post", fake_post)

    callback = parse_oauth_callback(
        "screph://oauth/callback?state=expected-state&code=authorization-code",
        redirect_uri=client.get_redirect_uri(),
    )
    operation = client.prepare_callback_exchange(
        callback, expected_state="expected-state", code_verifier="verifier",
    )
    result = operation()

    assert result == {"access_token": "token"}
    assert calls[0][1]["timeout"] == (5, 15)
    assert calls[0][1]["verify"]


@pytest.mark.parametrize("client_type", ["secure", "legacy"])
def test_authlib_refresh_has_a_network_timeout(monkeypatch, client_type):
    from auth_core.oauth_client import ModernOAuthClient

    client_class = SecureOAuthClient if client_type == "secure" else ModernOAuthClient
    client = client_class.__new__(client_class)
    client.client_id = "test-client"
    client.token_endpoint = "https://example.invalid/token"
    calls = []
    client.session = SimpleNamespace(
        refresh_token=lambda *args, **kwargs: calls.append(kwargs) or {"access_token": "new"},
    )
    monkeypatch.setattr(oauth_module, "OAuth2Session", object())

    assert client.refresh_token("old-refresh") == {"access_token": "new"}
    assert calls[0]["timeout"] == (5, 15)
