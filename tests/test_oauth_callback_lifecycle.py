from __future__ import annotations

import json

import pytest

from auth_core.oauth_pending_context import (
    PENDING_OAUTH_CONTEXT_KEY,
    OAuthPendingContextError,
    OAuthPendingContextErrorCode,
    OAuthPendingContextStore,
)
from gui.oauth_callback import (
    OAuthCallbackCoordinator,
    OAuthCallbackStatus,
)
from runtime.startup import session
from utils.secret_types import SecretReadResult


pytestmark = pytest.mark.usefixtures("qt_application")


class _Storage:
    def __init__(self):
        self.values = {}
        self.reject_delete = False

    def set_secret(self, key, value):
        self.values[key] = value
        return True

    def get_secret(self, key):
        return self.values.get(key, "")

    def read_secret(self, key):
        value = self.values.get(key, "")
        return SecretReadResult.found(value) if value else SecretReadResult.missing()

    def delete_secret(self, key):
        if self.reject_delete:
            return False
        self.values.pop(key, None)
        return True


class _Signal:
    def __init__(self):
        self.callbacks = []

    def connect(self, callback):
        self.callbacks.append(callback)

    def disconnect(self, callback):
        self.callbacks.remove(callback)

    def emit(self, *payload):
        for callback in tuple(self.callbacks):
            callback(*payload)


class _AuthManager:
    def __init__(self, outcome):
        self.oauth_callback_terminal = _Signal()
        self.outcome = outcome
        self.start_kwargs = None
        self._oauth_callback_worker = None

    def handle_secure_oauth_callback_async(self, uri, **kwargs):
        self.start_kwargs = {"uri": uri, **kwargs}
        if self.outcome == "success":
            self.oauth_callback_terminal.emit(True, "")
            return True
        if self.outcome == "failure":
            self.oauth_callback_terminal.emit(False, "exchange failed")
            return True
        return False


def test_pending_pkce_context_is_one_time_and_versioned(tmp_path):
    storage = _Storage()
    store = OAuthPendingContextStore(storage, clock=lambda: 100.0, lock_path=tmp_path / "oauth.lock")

    saved = store.save(state="state-1", code_verifier="verifier-1")
    raw_payload = json.loads(storage.values[PENDING_OAUTH_CONTEXT_KEY])
    consumed = store.consume(expected_state="state-1")

    assert raw_payload["version"] == 1
    assert saved == consumed
    assert PENDING_OAUTH_CONTEXT_KEY not in storage.values
    with pytest.raises(OAuthPendingContextError) as exc_info:
        store.consume(expected_state="state-1")
    assert exc_info.value.code is OAuthPendingContextErrorCode.MISSING


def test_expired_pending_pkce_context_is_rejected_without_a_claim(tmp_path):
    storage = _Storage()
    writer = OAuthPendingContextStore(storage, clock=lambda: 100.0, lock_path=tmp_path / "oauth.lock")
    writer.save(state="state-1", code_verifier="verifier-1")

    reader = OAuthPendingContextStore(
        storage,
        ttl_seconds=10,
        clock=lambda: 111.0,
        lock_path=tmp_path / "oauth.lock",
    )
    with pytest.raises(OAuthPendingContextError) as exc_info:
        reader.consume(expected_state="state-1")

    assert exc_info.value.code is OAuthPendingContextErrorCode.EXPIRED
    assert PENDING_OAUTH_CONTEXT_KEY in storage.values


def test_pending_pkce_nan_timestamp_cannot_bypass_expiration(tmp_path):
    storage = _Storage()
    storage.values[PENDING_OAUTH_CONTEXT_KEY] = json.dumps({
        "version": 1, "state": "state", "code_verifier": "verifier",
        "created_at": float("nan"),
    })
    store = OAuthPendingContextStore(storage, clock=lambda: 100.0, lock_path=tmp_path / "oauth.lock")
    with pytest.raises(OAuthPendingContextError) as exc_info:
        store.consume(expected_state="state")
    assert exc_info.value.code is OAuthPendingContextErrorCode.EXPIRED
    assert PENDING_OAUTH_CONTEXT_KEY in storage.values


def test_pending_pkce_context_fails_closed_when_delete_is_rejected(tmp_path):
    storage = _Storage()
    store = OAuthPendingContextStore(storage, clock=lambda: 100.0, lock_path=tmp_path / "oauth.lock")
    store.save(state="state-1", code_verifier="verifier-1")
    storage.reject_delete = True

    with pytest.raises(OAuthPendingContextError) as exc_info:
        store.consume(expected_state="state-1")

    assert exc_info.value.code is OAuthPendingContextErrorCode.STORAGE_ERROR


def test_pending_pkce_context_reports_secret_backend_failure(tmp_path):
    class FailingReadStorage(_Storage):
        def read_secret(self, key):
            return SecretReadResult.backend_error("credential manager unavailable")

    store = OAuthPendingContextStore(FailingReadStorage(), clock=lambda: 100.0, lock_path=tmp_path / "oauth.lock")

    with pytest.raises(OAuthPendingContextError) as exc_info:
        store.consume(expected_state="state-1")

    assert exc_info.value.code is OAuthPendingContextErrorCode.STORAGE_ERROR


@pytest.mark.parametrize(
    ("outcome", "expected_status"),
    [
        ("success", OAuthCallbackStatus.SUCCEEDED),
        ("failure", OAuthCallbackStatus.FAILED),
        ("rejected", OAuthCallbackStatus.REJECTED),
    ],
)
def test_callback_coordinator_returns_terminal_result(outcome, expected_status):
    manager = _AuthManager(outcome)

    result = OAuthCallbackCoordinator(timeout_ms=50).run(
        manager,
        "screph://oauth/callback?code=one",
    )

    assert result.status is expected_status
    assert result.exit_code == (0 if outcome == "success" else 1)
    assert manager.start_kwargs["refresh_profile_after_success"] is False
    assert manager.oauth_callback_terminal.callbacks == []


def test_callback_coordinator_times_out_without_terminal_signal():
    class NoResultAuthManager(_AuthManager):
        def handle_secure_oauth_callback_async(self, uri, **kwargs):
            self.start_kwargs = {"uri": uri, **kwargs}
            return True

    result = OAuthCallbackCoordinator(timeout_ms=10).run(
        NoResultAuthManager("none"),
        "screph://oauth/callback?code=one",
    )

    assert result.status is OAuthCallbackStatus.TIMED_OUT
    assert result.exit_code == 1


def test_callback_coordinator_ignores_unrelated_auth_success_signal():
    class RefreshingAuthManager(_AuthManager):
        def __init__(self):
            super().__init__("none")
            self.auth_success = _Signal()

        def handle_secure_oauth_callback_async(self, uri, **kwargs):
            self.start_kwargs = {"uri": uri, **kwargs}
            self.auth_success.emit({"source": "background_refresh"})
            self.oauth_callback_terminal.emit(False, "exchange failed")
            return True

    result = OAuthCallbackCoordinator(timeout_ms=50).run(
        RefreshingAuthManager(),
        "screph://oauth/callback?code=one",
    )

    assert result.status is OAuthCallbackStatus.FAILED
    assert result.message == "exchange failed"


def test_main_callback_process_propagates_terminal_exit_code():
    class Result:
        status = OAuthCallbackStatus.FAILED
        message = "exchange failed"
        exit_code = 7

    class App:
        def handle_oauth_callback(self, uri):
            assert uri == "screph://oauth/callback?code=one"
            return Result()

    assert (
        session.handle_oauth_callback(
            App(),
            "screph://oauth/callback?code=one",
        )
        == 7
    )
