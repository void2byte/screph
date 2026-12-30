"""Callbacks cannot disclose secrets, steal another login or replay a claim."""

from dataclasses import FrozenInstanceError
import json
import logging
import multiprocessing
from pathlib import Path
from threading import Event, Thread
from types import SimpleNamespace

import pytest

from auth_core.oauth_callback_parameters import OAuthCallbackError, parse_oauth_callback
from auth_core.oauth_pending_context import (
    OAuthPendingContextStore, OAuthPendingContextError, OAuthPendingContextErrorCode,
    PENDING_OAUTH_CONTEXT_KEY, pending_oauth_lock_path,
)
from auth_core.secure_oauth_client import SecureOAuthClient
from utils.secret_types import SecretReadResult, SecretReadStatus

REDIRECT = "screph://oauth/callback"
STATE = "synthetic-state-marker"
CODE = "synthetic-code-marker"
VERIFIER = "synthetic-verifier-marker"


class MemoryStorage:
    namespace = "OAUTH"

    def __init__(self):
        self.values = {}

    def set_secret(self, key, value):
        self.values[key] = value
        return True

    def read_secret(self, key):
        value = self.values.get(key)
        return SecretReadResult.found(value) if value else SecretReadResult.missing()

    def delete_secret(self, key):
        self.values.pop(key, None)
        return True


def make_store(tmp_path, storage=None, **kwargs):
    return OAuthPendingContextStore(storage or MemoryStorage(), lock_path=tmp_path / "oauth.lock", **kwargs)


@pytest.mark.parametrize("uri", [
    "https://oauth/callback?state=s&code=c", "screph://other/callback?state=s&code=c",
    "screph://oauth/other?state=s&code=c", "screph://user@oauth/callback?state=s&code=c",
    "screph://oauth:42/callback?state=s&code=c", "screph://oauth/callback?state=s&code=c#",
    "screph://oauth/callback?state=s&code=c#token=private", "screph://oauth/callback?state=s&code=c\n",
    "screph://oauth/callback?state=s&code=c&code=second", "screph://oauth/callback?state=s&state=second&code=c",
    "screph://oauth/callback?state=s&error=denied&error_description=a&error_description=b",
    "screph://oauth/callback?state=&code=c", "screph://oauth/callback?code=c",
    "screph://oauth/callback?state=s&code=", "screph://oauth/callback?state=s&error=",
    "screph://oauth/callback?state=s&code=c&error=denied", "screph://oauth/callback?state=s",
    "screph://oauth/callback?state=s&code=%XX", "screph://oauth/callback?state=s&code=%FF",
])
def test_parser_rejects_foreign_or_ambiguous_callback_without_echoing_contents(uri):
    with pytest.raises(OAuthCallbackError) as caught:
        parse_oauth_callback(uri, redirect_uri=REDIRECT)
    assert str(caught.value).startswith("oauth_callback_")
    assert uri not in str(caught.value)


def test_callback_snapshot_is_immutable_and_does_not_repr_secrets():
    callback = parse_oauth_callback(f"{REDIRECT}?state={STATE}&code={CODE}", redirect_uri=REDIRECT)
    assert callback.state == STATE and callback.code == CODE
    assert STATE not in repr(callback) and CODE not in repr(callback)
    with pytest.raises(FrozenInstanceError):
        callback.state = "other"
    denied = parse_oauth_callback(f"{REDIRECT}?state={STATE}&error=denied&error_description={CODE}", redirect_uri=REDIRECT)
    assert denied.code is None and CODE not in repr(denied)


def test_foreign_state_preserves_pending_login_and_matching_claim_is_one_time(tmp_path):
    storage = MemoryStorage()
    store = make_store(tmp_path, storage, clock=lambda: 100.)
    saved = store.save(state=STATE, code_verifier=VERIFIER)
    before = dict(storage.values)
    with pytest.raises(OAuthPendingContextError) as caught:
        store.consume(expected_state="foreign")
    assert caught.value.code is OAuthPendingContextErrorCode.STATE_MISMATCH
    assert storage.values == before
    assert store.consume(expected_state=STATE) == saved
    with pytest.raises(OAuthPendingContextError) as caught:
        store.consume(expected_state=STATE)
    assert caught.value.code is OAuthPendingContextErrorCode.MISSING
    assert STATE not in repr(saved) and VERIFIER not in repr(saved)
    assert STATE.encode() not in (tmp_path / "oauth.lock").read_bytes()
    assert VERIFIER.encode() not in (tmp_path / "oauth.lock").read_bytes()


@pytest.mark.parametrize("timestamp", [0., float("nan"), float("inf"), 1000.])
def test_invalid_or_expired_context_is_not_claimed_or_deleted(tmp_path, timestamp):
    storage = MemoryStorage()
    storage.values[PENDING_OAUTH_CONTEXT_KEY] = json.dumps({
        "version": 1, "state": STATE, "code_verifier": VERIFIER, "created_at": timestamp,
    })
    store = make_store(tmp_path, storage, clock=lambda: 100., ttl_seconds=10)
    with pytest.raises(OAuthPendingContextError) as caught:
        store.consume(expected_state=STATE)
    assert caught.value.code is OAuthPendingContextErrorCode.EXPIRED
    assert PENDING_OAUTH_CONTEXT_KEY in storage.values


def test_secret_backend_failure_cannot_become_claim_or_raw_diagnostic(tmp_path):
    storage = MemoryStorage()
    storage.read_secret = lambda key: SecretReadResult.backend_error(CODE)
    with pytest.raises(OAuthPendingContextError) as caught:
        make_store(tmp_path, storage).consume(expected_state=STATE)
    assert caught.value.code is OAuthPendingContextErrorCode.STORAGE_ERROR
    assert CODE not in str(caught.value)


class SharedStorage:
    """Synthetic credentials remain in shared memory, never in a fixture file."""

    def __init__(self, buffer):
        self.buffer = buffer

    def read_secret(self, key):
        value = self.buffer.value.decode()
        return SecretReadResult.found(value) if value else SecretReadResult.missing()

    def set_secret(self, key, value):
        self.buffer.value = value.encode()
        return True

    def delete_secret(self, key):
        self.buffer.value = b""
        return True


def _consume_in_process(buffer, lock_path, start, connection):
    store = OAuthPendingContextStore(SharedStorage(buffer), lock_path=lock_path)
    start.wait(10)
    try:
        store.consume(expected_state=STATE)
        connection.send("claimed")
    except OAuthPendingContextError as exc:
        connection.send(exc.code.value)
    finally:
        connection.close()


def test_two_processes_cannot_claim_the_same_pending_context(tmp_path):
    context = multiprocessing.get_context("spawn")
    buffer = context.Array("c", 16384, lock=False)
    lock_path = tmp_path / "oauth.lock"
    store = OAuthPendingContextStore(SharedStorage(buffer), lock_path=lock_path)
    store.save(state=STATE, code_verifier=VERIFIER)
    start = context.Event()
    processes, receivers = [], []
    try:
        for _ in range(2):
            receive, send = context.Pipe(duplex=False)
            process = context.Process(target=_consume_in_process, args=(buffer, lock_path, start, send))
            process.start()
            send.close()
            processes.append(process)
            receivers.append(receive)
        start.set()
        assert all(receiver.poll(15) for receiver in receivers)
        outcomes = sorted(receiver.recv() for receiver in receivers)
        assert outcomes == ["claimed", "missing"]
        assert buffer.value == b""
    finally:
        start.set()
        for process in processes:
            process.join(10)
            if process.is_alive():
                process.terminate()
                process.join(5)
            assert process.exitcode == 0
        for receiver in receivers:
            receiver.close()


@pytest.mark.parametrize("contender", ["save", "discard", "consume"])
def test_every_pending_operation_serializes_with_a_claim(tmp_path, contender):
    storage = MemoryStorage()
    store = make_store(tmp_path, storage)
    store.save(state=STATE, code_verifier=VERIFIER)
    entered, release = Event(), Event()
    original_read = storage.read_secret
    def blocked_read(key):
        entered.set()
        assert release.wait(5)
        return original_read(key)
    storage.read_secret = blocked_read
    claimed = []
    worker = Thread(target=lambda: claimed.append(store.consume(expected_state=STATE)))
    worker.start()
    try:
        assert entered.wait(5)
        other = make_store(tmp_path, storage)
        with pytest.raises(OAuthPendingContextError) as caught:
            if contender == "save":
                other.save(state="new-state", code_verifier="new-verifier")
            elif contender == "discard":
                other.discard()
            else:
                other.consume(expected_state=STATE)
        assert caught.value.code is OAuthPendingContextErrorCode.STORAGE_ERROR
    finally:
        release.set()
        worker.join(5)
    assert not worker.is_alive() and len(claimed) == 1
    assert storage.values == {}


def test_lock_scope_tracks_keyring_namespace_and_not_config_dir(monkeypatch, tmp_path):
    monkeypatch.setenv("SCREPH_CONFIG_DIR", str(tmp_path / "one"))
    first = pending_oauth_lock_path("oauth")
    monkeypatch.setenv("SCREPH_CONFIG_DIR", str(tmp_path / "two"))
    assert pending_oauth_lock_path("OAUTH") == first
    assert pending_oauth_lock_path("other") != first


def test_persistent_policy_bypasses_cache_env_and_cannot_resurrect_after_bulk_save(monkeypatch):
    from utils import secrets_config as module
    from utils.secure_storage import SecureStorage

    class PasswordDeleteError(Exception):
        pass
    values = {}
    fake_keyring = SimpleNamespace(
        get_password=lambda app, key: values.get(key),
        set_password=lambda app, key, value: values.__setitem__(key, value),
        delete_password=lambda app, key: values.pop(key, None),
        errors=SimpleNamespace(PasswordDeleteError=PasswordDeleteError),
    )
    monkeypatch.setattr(module, "KEYRING_AVAILABLE", True)
    monkeypatch.setattr(module, "keyring", fake_keyring, raising=False)
    monkeypatch.setattr(module.secrets, "_cache", {"SCREPH_OAUTH_PENDING": "stale", "OTHER": "kept"})
    monkeypatch.setenv("SCREPH_OAUTH_PENDING", "environment-fallback")
    persistent = SecureStorage(namespace="oauth", persistence="persistent_only")
    assert persistent.read_secret("pending").status is SecretReadStatus.MISSING
    module.secrets._cache["SCREPH_OAUTH_PENDING"] = "stale-before-write"
    assert persistent.set_secret("pending", CODE)
    assert "SCREPH_OAUTH_PENDING" not in module.secrets._cache
    assert persistent.read_secret("pending").value == CODE
    assert "SCREPH_OAUTH_PENDING" not in module.secrets._cache
    # A different process consumed the actual keyring entry.
    values.pop("SCREPH_OAUTH_PENDING")
    assert module.secrets.save()
    assert values == {"OTHER": "kept"}
    assert persistent.read_secret("pending").status is SecretReadStatus.MISSING


def test_persistent_backend_failures_do_not_echo_exception_payload(monkeypatch, caplog):
    from utils import secrets_config as module
    from utils.secure_storage import SecureStorage
    def fail(*args):
        raise RuntimeError(CODE)
    monkeypatch.setattr(module, "KEYRING_AVAILABLE", True)
    monkeypatch.setattr(module, "keyring", SimpleNamespace(get_password=fail, set_password=fail), raising=False)
    monkeypatch.setattr(module.secrets, "_cache", {})
    persistent = SecureStorage(namespace="oauth", persistence="persistent_only")
    result = persistent.read_secret("pending")
    assert result.status is SecretReadStatus.BACKEND_ERROR
    assert not persistent.set_secret("pending", VERIFIER)
    assert CODE not in caplog.text and CODE not in result.error


def test_captured_exchange_is_independent_of_new_client_login(monkeypatch):
    import auth_core.secure_oauth_client as module
    calls = []
    original_session = SimpleNamespace(fetch_token=lambda endpoint, **kwargs: calls.append((endpoint, kwargs)) or {"access_token": "safe"})
    client = SecureOAuthClient.__new__(SecureOAuthClient)
    client.custom_scheme, client.client_id = "screph", "client"
    client.token_endpoint, client.session = "https://original.invalid/token", original_session
    monkeypatch.setattr(module, "OAuth2Session", object())
    callback = parse_oauth_callback(f"{REDIRECT}?state={STATE}&code={CODE}", redirect_uri=REDIRECT)
    operation = client.prepare_callback_exchange(callback, expected_state=STATE, code_verifier=VERIFIER)
    client.state, client.code_verifier = "new-state", "new-verifier"
    client.token_endpoint, client.session = "https://new.invalid/token", None
    assert operation() == {"access_token": "safe"}
    assert calls == [("https://original.invalid/token", {"code": CODE, "code_verifier": VERIFIER, "timeout": 15})]
    assert CODE not in repr(operation) and VERIFIER not in repr(operation)


def test_provider_error_description_and_exchange_exception_are_safe(monkeypatch, caplog):
    import auth_core.secure_oauth_client as module
    client = SecureOAuthClient.__new__(SecureOAuthClient)
    client.custom_scheme, client.state, client.code_verifier = "screph", STATE, VERIFIER
    client.client_id, client.token_endpoint = "client", "https://example.invalid/token"
    def fail(*args, **kwargs):
        raise RuntimeError(CODE + STATE + VERIFIER)
    client.session = SimpleNamespace(fetch_token=fail)
    monkeypatch.setattr(module, "OAuth2Session", object())
    for uri in (f"{REDIRECT}?state={STATE}&error=denied&error_description={CODE}",
                f"{REDIRECT}?state={STATE}&code={CODE}"):
        with pytest.raises(OAuthCallbackError) as caught:
            client.handle_callback_uri(uri)
        for marker in (CODE, STATE, VERIFIER):
            assert marker not in str(caught.value) and marker not in caplog.text


@pytest.fixture
def callback_manager(monkeypatch, tmp_path, qt_application):
    import auth_core.auth_manager as module
    monkeypatch.setattr(module, "SecureStorage", lambda **kwargs: SimpleNamespace(namespace=kwargs["namespace"].upper()))
    settings = SimpleNamespace(get_setting=lambda key, default=None: default, set_setting=lambda *args: True)
    manager = module.ModernAuthManager(settings_manager=settings)
    manager.refresh_timer.stop()
    manager._oauth_pending_context_store = make_store(tmp_path)
    manager._oauth_pending_context_store.save(state=STATE, code_verifier=VERIFIER)
    client = SecureOAuthClient.__new__(SecureOAuthClient)
    client.custom_scheme, client.client_id = "screph", "client"
    client.token_endpoint, client.session = "https://original.invalid/token", None
    manager.secure_oauth_client = client
    manager.refresh_account = lambda **kwargs: None
    yield manager
    manager.stop()


@pytest.mark.parametrize("asynchronous", [False, True])
def test_manager_rejects_malformed_and_foreign_callbacks_before_claim(callback_manager, asynchronous, caplog):
    manager = callback_manager
    handler = manager.handle_secure_oauth_callback_async if asynchronous else manager.handle_secure_oauth_callback
    for uri in (f"screph://untrusted/{CODE}?state={STATE}&code={CODE}", f"{REDIRECT}?state=foreign&code={CODE}"):
        assert handler(uri) is False
    context = manager._oauth_pending_context_store.consume(expected_state=STATE)
    assert context.code_verifier == VERIFIER
    assert CODE not in caplog.text and STATE not in caplog.text


def test_async_callback_drops_late_result_after_new_generation(callback_manager, monkeypatch, qtbot):
    import auth_core.secure_oauth_client as module
    manager = callback_manager
    entered, release = Event(), Event()
    def fetch(*args, **kwargs):
        entered.set()
        assert release.wait(5)
        return {"access_token": "late-token"}
    manager.secure_oauth_client.session = SimpleNamespace(fetch_token=fetch)
    monkeypatch.setattr(module, "OAuth2Session", object())
    writes, successes = [], []
    manager._save_tokens = lambda **kwargs: writes.append(kwargs) or True
    manager.auth_success.connect(successes.append)
    try:
        assert manager.handle_secure_oauth_callback_async(f"{REDIRECT}?state={STATE}&code={CODE}")
        worker = manager._oauth_callback_worker
        assert entered.wait(5)
        manager._invalidate_auth_operations()
        release.set()
        assert worker.wait(5000)
        qtbot.waitUntil(lambda: manager._oauth_callback_worker is None)
        assert not writes and not successes
    finally:
        release.set()


def test_reentrant_logout_after_auth_success_does_not_refresh_old_account(callback_manager, monkeypatch):
    manager = callback_manager
    refreshed, terminal = [], []
    manager._save_tokens = lambda **kwargs: True
    manager._clear_tokens = lambda: None
    manager.refresh_account = lambda **kwargs: refreshed.append(kwargs)
    manager.auth_success.connect(manager.logout)
    manager.oauth_callback_terminal.connect(lambda *args: terminal.append(args))
    monkeypatch.setattr("requests.post", lambda *args, **kwargs: SimpleNamespace(
        raise_for_status=lambda: None, json=lambda: {"access_token": "accepted-token"},
    ))
    assert manager.handle_secure_oauth_callback(f"{REDIRECT}?state={STATE}&code={CODE}")
    assert manager.secure_oauth_client is None
    assert not refreshed
    assert terminal == [(True, "")]


def test_async_worker_start_failure_is_terminal_and_safe(callback_manager, monkeypatch, caplog):
    manager = callback_manager
    terminal = []
    manager.oauth_callback_terminal.connect(lambda *args: terminal.append(args))
    def fail(*args, **kwargs):
        raise RuntimeError(CODE + STATE + VERIFIER)
    monkeypatch.setattr(manager, "_start_background_call", fail)
    assert manager.handle_secure_oauth_callback_async(f"{REDIRECT}?state={STATE}&code={CODE}") is False
    assert terminal == [(False, "oauth_callback_failed")]
    assert all(marker not in caplog.text for marker in (CODE, STATE, VERIFIER))


def test_bootstrap_logs_no_callback_payload_even_if_terminal_message_is_untrusted(caplog):
    from runtime.startup import session
    result = SimpleNamespace(exit_code=1, status="failed", message=CODE + STATE + VERIFIER)
    app = SimpleNamespace(handle_oauth_callback=lambda uri: result)
    with caplog.at_level(logging.INFO):
        assert session.handle_oauth_callback(app, f"{REDIRECT}?state={STATE}&code={CODE}") == 1
    assert all(marker not in caplog.text for marker in (CODE, STATE, VERIFIER))
    source = Path(session.__file__).read_text(encoding="utf-8")
    assert 'logger.info(f"Получен OAuth callback: {args.oauth_callback}")' not in source
