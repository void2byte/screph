import pytest

from utils.secure_storage import SecureStorage
from utils.secret_types import SecretBackendError, SecretReadResult, SecretReadStatus


class _FakeBackend:
    def __init__(self):
        self.values = {}
        self.deleted = []

    def read(self, key):
        value = self.values.get(key, "")
        return SecretReadResult.found(value) if value else SecretReadResult.missing()

    def set(self, key, value):
        self.values[key] = value
        return True

    def delete(self, key):
        self.deleted.append(key)
        self.values.pop(key, None)
        return True


def test_secure_storage_stores_and_deletes_namespaced_secrets():
    backend = _FakeBackend()
    storage = SecureStorage(
        namespace="tokens",
        backend=backend,
    )

    assert storage.set_secret("access_token", "secret-token") is True
    assert backend.values == {"SCREPH_TOKENS_ACCESS_TOKEN": "secret-token"}
    assert storage.get_secret("access_token") == "secret-token"

    assert storage.set_secret("access_token", "") is True
    assert backend.deleted == ["SCREPH_TOKENS_ACCESS_TOKEN"]


def test_secure_storage_normalizes_namespace_and_key():
    backend = _FakeBackend()
    storage = SecureStorage(namespace="my tokens", backend=backend)

    storage.set_secret("refresh-token", "value")

    assert backend.values == {"SCREPH_MY_TOKENS_REFRESH_TOKEN": "value"}


def test_secure_storage_distinguishes_backend_error_from_missing_secret():
    class FailingBackend(_FakeBackend):
        def read(self, key):
            raise OSError("credential manager unavailable")

    storage = SecureStorage(namespace="tokens", backend=FailingBackend())

    result = storage.read_secret("access_token")

    assert result.status is SecretReadStatus.BACKEND_ERROR
    assert "credential manager unavailable" in result.error
    with pytest.raises(SecretBackendError):
        storage.get_secret("access_token")


def test_secure_storage_does_not_report_failed_delete_as_success():
    class FailingDeleteBackend(_FakeBackend):
        def delete(self, key):
            return False

    storage = SecureStorage(namespace="tokens", backend=FailingDeleteBackend())

    assert storage.set_secret("access_token", "") is False


def test_secret_result_repr_does_not_include_the_secret():
    result = SecretReadResult.found("sensitive-value")
    assert "sensitive-value" not in repr(result)
    assert result.value == "sensitive-value"
