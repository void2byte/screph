from __future__ import annotations

import logging
import pytest
import requests
import time
import threading
from types import SimpleNamespace
from PySide6.QtCore import QCoreApplication, QEventLoop, QTimer

import auth_core.auth_manager as auth_manager_module
from auth_core.auth_manager import ModernAuthManager, _request_account_profile
from utils.secret_types import SecretBackendError, SecretReadResult


class _Response:
    def __init__(self, status_code: int, payload: dict | None = None):
        self.status_code = status_code
        self.ok = 200 <= status_code < 300
        self._payload = payload or {}

    def json(self) -> dict:
        return self._payload


class _Settings:
    def get_setting(self, _key, default=None, **_kwargs):
        return default

    def set_setting(self, _key, _value):
        return True


class _PendingContextStore:
    def __init__(self):
        self.saved = []
        self.discarded = 0

    def save(self, **payload):
        self.saved.append(payload)

    def discard(self):
        self.discarded += 1


def test_desktop_login_requests_profile_support_and_diagnostics(monkeypatch):
    app = QCoreApplication.instance() or QCoreApplication([])
    manager = ModernAuthManager(settings_manager=_Settings())
    manager.refresh_timer.stop()
    manager._get_base_url_and_token = lambda: ("https://example.invalid", "")
    requested = []
    monkeypatch.setattr(auth_manager_module, "DeviceAuthClient", lambda **kwargs: SimpleNamespace(
        start_device_authorization=lambda **request: requested.append(request) or {}
    ))
    monkeypatch.setattr(manager, "_start_background_call", lambda attr, call, *args: call())
    try:
        manager.login_with_device_flow()
        assert requested == [{"scope": "profile support diagnostics"}]
    finally:
        manager.stop()
        app.processEvents()


def test_profile_request_does_not_retry_network_failure(monkeypatch):
    calls = []

    def fail(*args, **kwargs):
        calls.append((args, kwargs))
        raise requests.Timeout("offline")

    monkeypatch.setattr(requests, "get", fail)

    result = _request_account_profile("https://example.invalid", "token", True)

    assert result["kind"] == "network_error"
    assert len(calls) == 1


def test_profile_request_tries_bearer_only_after_auth_rejection(monkeypatch):
    responses = iter(
        [
            _Response(401),
            _Response(200, {"user": {"username": "alice"}}),
        ]
    )
    headers = []

    def respond(*args, **kwargs):
        headers.append(kwargs["headers"]["Authorization"])
        return next(responses)

    monkeypatch.setattr(requests, "get", respond)

    result = _request_account_profile("https://example.invalid", "token", True)

    assert result["kind"] == "success"
    assert headers == ["Token token", "Bearer token"]


def test_profile_request_does_not_retry_server_failure(monkeypatch):
    calls = []

    def respond(*args, **kwargs):
        calls.append((args, kwargs))
        return _Response(503)

    monkeypatch.setattr(requests, "get", respond)

    result = _request_account_profile("https://example.invalid", "token", True)

    assert result["kind"] == "http_error"
    assert result["status"] == 503
    assert len(calls) == 1


def test_account_refresh_keeps_qt_event_loop_responsive(monkeypatch):
    app = QCoreApplication.instance() or QCoreApplication([])
    manager = ModernAuthManager(settings_manager=_Settings())
    manager.refresh_timer.stop()
    manager._get_base_url_and_token = lambda: ("https://example.invalid", "token")

    def slow_profile_request(*_args):
        time.sleep(0.15)
        return {
            "kind": "success",
            "data": {"user": {"username": "alice"}},
            "attempts": [],
        }

    monkeypatch.setattr(
        auth_manager_module,
        "_request_account_profile",
        slow_profile_request,
    )
    ticks = []
    results = []
    heartbeat = QTimer()
    heartbeat.setInterval(10)
    heartbeat.timeout.connect(lambda: ticks.append(True))
    heartbeat.start()
    loop = QEventLoop()
    manager.account_updated.connect(lambda payload: (results.append(payload), loop.quit()))
    QTimer.singleShot(1000, loop.quit)

    manager.refresh_account()
    loop.exec()

    heartbeat.stop()
    manager.stop()
    app.processEvents()
    assert len(ticks) >= 5
    assert results and results[-1]["username"] == "alice"


def test_missing_access_token_is_cached(monkeypatch):
    reads = []

    def read_missing(_storage, key):
        reads.append(key)
        return SecretReadResult.missing()

    monkeypatch.setattr(
        auth_manager_module.SecureStorage,
        "read_secret",
        read_missing,
    )
    manager = ModernAuthManager(settings_manager=_Settings())
    manager.refresh_timer.stop()

    assert manager.get_access_token() == ""
    assert manager.get_access_token() == ""

    manager.stop()
    assert reads.count("access_token") == 1


def test_secret_backend_error_is_not_cached(monkeypatch):
    reads = []

    def read_failure(_storage, key):
        reads.append(key)
        return SecretReadResult.backend_error("credential manager unavailable")

    monkeypatch.setattr(
        auth_manager_module.SecureStorage,
        "read_secret",
        read_failure,
    )
    manager = ModernAuthManager(settings_manager=_Settings())
    manager.refresh_timer.stop()

    with pytest.raises(SecretBackendError):
        manager.get_access_token()
    with pytest.raises(SecretBackendError):
        manager.get_access_token()

    manager.stop()
    assert reads.count("access_token") == 2


def test_profile_failure_backoff_skips_next_timer_refresh():
    manager = ModernAuthManager(settings_manager=_Settings())
    manager.refresh_timer.stop()
    calls = []
    manager._get_base_url_and_token = lambda: calls.append(True) or ("https://example.invalid", "token")

    manager._on_profile_failure("ConnectionError: offline")
    manager.refresh_account()

    manager.stop()
    assert calls == []


def test_duplicate_account_error_updates_are_suppressed():
    manager = ModernAuthManager(settings_manager=_Settings())
    manager.refresh_timer.stop()
    emitted = []
    manager.account_updated.connect(lambda payload: emitted.append(payload))

    manager._on_profile_failure("ConnectionError: object at 0x111")
    manager._on_profile_failure("ConnectionError: object at 0x222")

    manager.stop()
    assert len(emitted) == 1
    assert emitted[0]["status"] == "error"


def test_profile_access_warning_is_summarized_on_stop(caplog):
    manager = ModernAuthManager(settings_manager=_Settings())
    manager.refresh_timer.stop()

    with caplog.at_level(logging.WARNING, logger="auth_core.auth_manager"):
        manager._on_profile_result({
            "kind": "success",
            "data": {"user": {"username": "alice"}},
        })
        manager._on_profile_failure("ConnectionError: offline")
        manager._on_profile_failure("ConnectionError: still offline")
        manager.stop()
        manager.stop()

    messages = [record.getMessage() for record in caplog.records]
    assert not any("Account refresh backoff enabled" in message for message in messages)
    summaries = [
        message
        for message in messages
        if message.startswith("Account backend access warning at shutdown:")
    ]
    assert len(summaries) == 1
    assert "failed_attempts=2" in summaries[0]
    assert "successful_attempts=1" in summaries[0]
    assert "last_error=ConnectionError: still offline" in summaries[0]


def test_profile_failure_is_logged_once_until_recovery(caplog):
    manager = ModernAuthManager(settings_manager=_Settings())
    manager.refresh_timer.stop()

    with caplog.at_level(logging.ERROR, logger="auth_core.auth_manager"):
        manager._on_profile_failure("ConnectionError: offline")
        manager._on_profile_failure("ConnectionError: still offline")
        manager._reset_profile_refresh_backoff()
        manager._on_profile_failure("ConnectionError: offline again")

    manager.stop()
    failures = [
        record
        for record in caplog.records
        if record.getMessage().startswith("Account refresh failed:")
    ]
    assert [record.getMessage() for record in failures] == [
        "Account refresh failed: ConnectionError: offline",
        "Account refresh failed: ConnectionError: offline again",
    ]


def test_auth_transitions_do_not_mutate_voice_provider_settings():
    class RecordingSettings(_Settings):
        def __init__(self):
            self.writes = []

        def set_setting(self, key, value):
            self.writes.append((key, value))
            return True

    settings = RecordingSettings()
    manager = ModernAuthManager(settings_manager=settings)
    manager.refresh_timer.stop()
    manager._save_tokens = lambda **_kwargs: True
    manager.refresh_account = lambda *_args, **_kwargs: None

    assert manager._handle_legacy_token_callback(
        {
            "token": "token",
            "username": "alice",
            "email": "alice@example.invalid",
            "remaining_minutes": "12",
        }
    ) is True
    assert not any(key.startswith("voice_recognition.") for key, _ in settings.writes)

    settings.writes.clear()
    manager._clear_tokens = lambda: None
    manager._oauth_pending_context_store = _PendingContextStore()
    manager.logout()
    manager.stop()

    assert not any(key.startswith("voice_recognition.") for key, _ in settings.writes)


def test_login_persists_pkce_before_opening_browser():
    manager = ModernAuthManager(settings_manager=_Settings())
    manager.refresh_timer.stop()
    manager._get_base_url_and_token = lambda: ("https://example.invalid", "")
    events = []

    class Client:
        state = "pending-state"
        code_verifier = "pending-verifier"

        def get_authorization_url(self):
            events.append("prepared")
            return "https://example.invalid/authorize"

        def open_authorization_url(self, url):
            events.append(("opened", url))

        def get_redirect_uri(self):
            return "screph://oauth/callback"

        def cleanup(self):
            return None

    pending_store = _PendingContextStore()
    pending_store.save = lambda **payload: (
        events.append(("saved", payload)),
        pending_store.saved.append(payload),
    )[-1]
    manager.secure_oauth_client = Client()
    manager._oauth_pending_context_store = pending_store

    manager.open_login_page()

    manager.stop()
    assert events == [
        "prepared",
        (
            "saved",
            {
                "state": "pending-state",
                "code_verifier": "pending-verifier",
            },
        ),
        ("opened", "https://example.invalid/authorize"),
    ]


@pytest.mark.parametrize("operation", ["profile", "refresh", "device", "failure"])
def test_logout_ignores_inflight_auth_results(monkeypatch, operation):
    app = QCoreApplication.instance() or QCoreApplication([])
    manager = ModernAuthManager(settings_manager=_Settings())
    manager.refresh_timer.stop()
    manager._get_base_url_and_token = lambda: ("https://example.invalid", "test-token")
    manager._clear_tokens = lambda: None
    manager._oauth_pending_context_store = _PendingContextStore()
    writes, updates, errors = [], [], []
    manager._save_tokens = lambda **values: writes.append(values) or True
    manager.account_updated.connect(updates.append)
    manager.auth_error.connect(errors.append)
    started, release = threading.Event(), threading.Event()

    def request(*_args):
        started.set()
        assert release.wait(3)
        if operation == "failure":
            raise RuntimeError("late auth failure")
        if operation == "profile":
            return {"kind": "success", "data": {"user": {"username": "old-account"}}}
        return {"access_token": "late-token", "refresh_token": "late-refresh"}

    if operation in {"profile", "failure"}:
        monkeypatch.setattr(auth_manager_module, "_request_account_profile", request)
        manager.refresh_account(access_token="test-token")
        worker = manager._profile_worker
    elif operation == "refresh":
        manager._load_refresh_token = lambda: "test-refresh"
        manager.secure_oauth_client = SimpleNamespace(
            refresh_token=request, cleanup=lambda: None, base_url="https://screph.com")
        manager._token_origins.matches = lambda *_args: True
        manager._start_token_refresh()
        worker = manager._token_refresh_worker
    else:
        manager.device_auth_client = SimpleNamespace(poll_token=request)
        manager._device_poll_state["pending"] = True
        manager._device_poll_tick()
        worker = manager._device_poll_worker
    try:
        assert started.wait(1)
        manager.logout()
        release.set()
        assert worker.wait(2000)
        app.processEvents()
        assert writes == []
        assert [update["status"] for update in updates] == ["logged_out"]
        assert errors == []
        assert not manager._device_poll_state
        assert not manager._device_poll_timer.isActive()
    finally:
        release.set()
        manager.stop()
        app.processEvents()


def test_old_worker_completion_cannot_clear_its_replacement():
    app = QCoreApplication.instance() or QCoreApplication([])
    manager = ModernAuthManager(settings_manager=_Settings())
    manager.refresh_timer.stop()
    first_release, second_release = threading.Event(), threading.Event()
    results = []
    manager._start_background_call(
        "_profile_worker", lambda: first_release.wait(3) and "old", "old request",
        results.append, results.append,
    )
    first = manager._profile_worker
    manager._invalidate_auth_operations()
    manager._start_background_call(
        "_profile_worker", lambda: second_release.wait(3) and "new", "new request",
        results.append, results.append,
    )
    second = manager._profile_worker
    try:
        first_release.set()
        assert first.wait(2000)
        app.processEvents()
        assert manager._profile_worker is second
        assert second.isRunning()
        assert not results
        second_release.set()
        assert second.wait(2000)
        app.processEvents()
        assert results == ["new"]
        assert manager._profile_worker is None
    finally:
        first_release.set()
        second_release.set()
        manager.stop()
        app.processEvents()
