from __future__ import annotations

import pytest

from auth.chat.api import get_default_verify_ssl
from auth_core.tls_policy import (
    INSECURE_LOOPBACK_FLAG,
    resolve_auth_tls_policy,
)


def test_auth_tls_verification_stays_enabled_in_development_by_default():
    policy = resolve_auth_tls_policy(
        "https://auth.example.invalid",
        environ={"SCREPH_MODE": "development"},
    )

    assert policy.verify_ssl is True
    assert policy.insecure_loopback is False


@pytest.mark.parametrize(
    "url",
    [
        "https://localhost:8443",
        "https://127.0.0.1:8443",
        "https://[::1]:8443",
    ],
)
def test_auth_tls_can_be_disabled_explicitly_for_https_loopback(url):
    policy = resolve_auth_tls_policy(
        url,
        environ={
            "SCREPH_MODE": "development",
            INSECURE_LOOPBACK_FLAG: "true",
        },
    )

    assert policy.verify_ssl is False
    assert policy.insecure_loopback is True


@pytest.mark.parametrize(
    ("url", "mode"),
    [
        ("https://auth.example.invalid", "development"),
        ("http://127.0.0.1:8000", "development"),
        ("https://127.0.0.1:8443", "production"),
    ],
)
def test_auth_tls_rejects_insecure_flag_outside_dev_https_loopback(url, mode):
    with pytest.raises(ValueError):
        resolve_auth_tls_policy(
            url,
            environ={
                "SCREPH_MODE": mode,
                INSECURE_LOOPBACK_FLAG: "1",
            },
        )


def test_support_chat_never_disables_tls_from_development_mode(monkeypatch):
    monkeypatch.setenv("SCREPH_MODE", "development")

    assert get_default_verify_ssl() is True
