from __future__ import annotations

import pytest

from utils import secrets_config
from llm.core.profiles import read_profile_secret
from utils.secret_types import SecretBackendError, SecretReadResult, SecretReadStatus
from voice_control import runtime_settings


class _FailingKeyring:
    def __init__(self):
        self.reads = 0

    def get_password(self, _service, _key):
        self.reads += 1
        raise OSError("credential manager unavailable")


def test_secret_backend_error_is_typed_and_not_cached_or_replaced_by_env(
    monkeypatch,
):
    manager = secrets_config.SecretsManager()
    monkeypatch.setattr(manager, "_cache", {})
    keyring = _FailingKeyring()
    monkeypatch.setattr(secrets_config, "KEYRING_AVAILABLE", True)
    monkeypatch.setattr(secrets_config, "keyring", keyring)
    monkeypatch.setenv("TEST_SECRET_CONTRACT", "environment-value")

    first = manager.read("TEST_SECRET_CONTRACT")
    second = manager.read("TEST_SECRET_CONTRACT")

    assert first.status is SecretReadStatus.BACKEND_ERROR
    assert second.status is SecretReadStatus.BACKEND_ERROR
    assert keyring.reads == 2
    with pytest.raises(SecretBackendError):
        manager.get("TEST_SECRET_CONTRACT")


def test_llm_profile_secret_does_not_hide_backend_error(monkeypatch):
    monkeypatch.setattr(
        secrets_config,
        "read_secret",
        lambda _key: SecretReadResult.backend_error("keyring failed"),
    )

    with pytest.raises(SecretBackendError):
        read_profile_secret("LLM_PROFILE_TEST_API_KEY", "fallback")


def test_voice_runtime_does_not_use_env_alias_after_secret_backend_error(
    monkeypatch,
):
    def fail_read(_key, _default=""):
        raise SecretBackendError("YANDEX_IAM_TOKEN", "keyring failed")

    monkeypatch.setattr(secrets_config.secrets, "get", fail_read)
    monkeypatch.setenv("YC_IAM_TOKEN", "environment-fallback")

    with pytest.raises(SecretBackendError):
        runtime_settings._load_secret("YANDEX_IAM_TOKEN", "YC_IAM_TOKEN")
