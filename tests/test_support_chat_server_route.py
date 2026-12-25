"""Support-chat routes keep credentials, history, and in-flight work isolated."""

from types import SimpleNamespace
from contextlib import contextmanager
from threading import Barrier, Lock, Thread
import subprocess
import sys

import pytest
from PySide6.QtCore import QProcess, QTimer

from auth.chat.api import SupportChatApiError
from auth.chat.controller import _build_helper_environment
from auth.chat.guest_identity import GuestIdentityStore
from auth.chat.server_route import LOCAL_ORIGIN, REMOTE_ORIGIN, SERVER_TARGET_KEY
from auth.chat.session import SupportChatSession
from auth_core.token_origin import TokenOriginStore
from auth_core.auth_manager import ModernAuthManager
from auth_core.oauth_client import ModernOAuthClient
from utils.secret_types import SecretReadResult
from utils.secure_storage import SecureStorage


@pytest.fixture(autouse=True)
def _backend_checkout(monkeypatch):
    """The local route exists only next to the site backend."""
    monkeypatch.setattr("auth.chat.server_route.has_backend_checkout", lambda: True)


class MemorySecrets:
    def __init__(self):
        self.values = {}
        self.fail = False

    def read(self, key):
        if self.fail:
            return SecretReadResult.backend_error("unavailable")
        return (SecretReadResult.found(self.values[key]) if key in self.values
                else SecretReadResult.missing())

    def set(self, key, value):
        self.values[key] = value
        return True

    def delete(self, key):
        self.values.pop(key, None)
        return True


def _settings():
    values = {}
    return SimpleNamespace(
        values=values,
        get_setting=lambda key, default=None: values.get(key, default),
        set_setting=lambda key, value: values.__setitem__(key, value) is None,
    )


def test_guest_identity_is_per_server_stable_across_controller_instances(qtbot, monkeypatch, tmp_path):
    monkeypatch.setenv("SCREPH_CONFIG_DIR", str(tmp_path))
    backend = MemorySecrets()
    store = GuestIdentityStore(SecureStorage(namespace="support_chat_guest", backend=backend),
                               lock_path=tmp_path / "guest.lock")
    monkeypatch.setattr("auth.chat.controller.GuestIdentityStore", lambda: store)
    auth = SimpleNamespace(is_logged_in=lambda: False)
    settings = _settings()
    first = SupportChatSession(auth_manager=auth, settings_manager=settings)
    try:
        remote = first.controller._build_auth_context()["guest_token"]
        assert len(remote) == 32
        assert first.set_server_target("local")
        local = first.controller._build_auth_context()["guest_token"]
        assert local != remote
    finally:
        first.cleanup()

    second = SupportChatSession(auth_manager=auth, settings_manager=settings)
    try:
        assert second.server_target == "local"
        assert second.controller._build_auth_context()["guest_token"] == local
        assert second.set_server_target("remote")
        assert second.controller._build_auth_context()["guest_token"] == remote
        backend.fail = True
        with pytest.raises(SupportChatApiError) as exc:
            second.controller._build_auth_context()
        assert exc.value.code == "guest_token_read_failed"
    finally:
        second.cleanup()


def test_remote_does_not_ask_for_unscoped_or_local_profile_token(qtbot, monkeypatch, tmp_path):
    monkeypatch.setenv("SCREPH_CONFIG_DIR", str(tmp_path))
    backend = MemorySecrets()
    monkeypatch.setattr("auth.chat.controller.GuestIdentityStore", lambda: GuestIdentityStore(
        SecureStorage(namespace="support_chat_guest", backend=backend),
        lock_path=tmp_path / "guest.lock"))
    calls = []

    def scoped(origin):
        calls.append(origin)
        return "local-profile" if origin == LOCAL_ORIGIN else ""

    auth = SimpleNamespace(
        is_logged_in=lambda: True,
        get_access_token=lambda: pytest.fail("Unscoped token must not be read"),
        get_access_token_for_origin=scoped,
    )
    session = SupportChatSession(auth_manager=auth, settings_manager=_settings())
    try:
        assert session.controller.base_url == REMOTE_ORIGIN
        assert not session.effective_logged_in
        assert session.controller._build_auth_context()["mode"] == "guest"
        assert all(origin == REMOTE_ORIGIN for origin in calls)
        assert session.set_server_target("local")
        assert session.effective_logged_in
        assert session.controller._build_auth_context() == {"mode": "profile", "access_token": "local-profile"}
    finally:
        session.cleanup()


def test_switch_guard_preserves_draft_and_pending_scope(qtbot, monkeypatch, tmp_path):
    monkeypatch.setenv("SCREPH_CONFIG_DIR", str(tmp_path))
    settings = _settings()
    session = SupportChatSession(auth_manager=None, settings_manager=settings)
    try:
        session.set_draft_text("Keep this")
        session.controller._set_busy(True)
        assert not session.set_server_target("local")
        session.controller._set_busy(False)
        session._delivery.record = (SimpleNamespace(base_url=REMOTE_ORIGIN), False)
        assert not session.set_server_target("local")
        session._delivery.record = None
        session._thread = {"messages": [{"id": "old"}], "context_support": {"enabled": True}}
        session._recipient_scope = "old"
        assert session.set_server_target("local")
        assert settings.values[SERVER_TARGET_KEY] == "local"
        assert session.controller.base_url == LOCAL_ORIGIN
        assert session.thread is None and session._recipient_scope is None
        assert session.draft.text == "Keep this"
        assert session.scope_review_required
    finally:
        session.cleanup()


def test_hash_bound_token_origin_rejects_unknown_or_other_origin():
    backend = MemorySecrets()
    store = TokenOriginStore(SecureStorage(namespace="token_origins", backend=backend))
    assert not store.matches("access", "token", REMOTE_ORIGIN)
    assert store.bind("access", "token", LOCAL_ORIGIN)
    assert store.matches("access", "token", LOCAL_ORIGIN)
    assert not store.matches("access", "token", REMOTE_ORIGIN)
    assert not store.matches("access", "other", LOCAL_ORIGIN)


def test_guest_lock_does_not_follow_config_profile(monkeypatch, tmp_path):
    storage = SecureStorage(namespace="support_chat_guest", backend=MemorySecrets())
    monkeypatch.setenv("SCREPH_CONFIG_DIR", str(tmp_path / "one"))
    first = GuestIdentityStore(storage)
    monkeypatch.setenv("SCREPH_CONFIG_DIR", str(tmp_path / "two"))
    second = GuestIdentityStore(storage)
    assert first.lock_path == second.lock_path


def test_simultaneous_first_open_uses_one_persisted_guest_id(monkeypatch):
    backend = MemorySecrets()
    barrier = Barrier(2)
    mutex = Lock()
    state_lock = Lock()
    initial_reads = 0
    original_read = backend.read

    def overlapping_read(key):
        nonlocal initial_reads
        with state_lock:
            initial_reads += 1
            first = initial_reads <= 2
        result = original_read(key)
        if first:
            barrier.wait(timeout=2)
        return result

    backend.read = overlapping_read

    @contextmanager
    def serialized(_path):
        with mutex:
            yield

    monkeypatch.setattr("auth.chat.guest_identity.exclusive_file_lock", serialized)
    ids = []
    errors = []

    def open_chat():
        try:
            store = GuestIdentityStore(SecureStorage(namespace="support_chat_guest", backend=backend))
            ids.append(store.get_or_create(REMOTE_ORIGIN))
        except Exception as exc:
            errors.append(exc)

    workers = [Thread(target=open_chat), Thread(target=open_chat)]
    for worker in workers:
        worker.start()
    for worker in workers:
        worker.join(timeout=3)
    assert not errors
    assert len(ids) == 2 and ids[0] == ids[1]
    assert len(backend.values) == 1


def test_deadline_keeps_old_helper_retiring_until_finished(qtbot, monkeypatch, tmp_path):
    monkeypatch.setenv("SCREPH_CONFIG_DIR", str(tmp_path))
    session = SupportChatSession(auth_manager=None, settings_manager=_settings())
    controller = session.controller

    class DyingProcess:
        running = True

        def state(self):
            return (QProcess.ProcessState.Running if self.running
                    else QProcess.ProcessState.NotRunning)

        def waitForReadyRead(self, _timeout):
            return False

        def kill(self):
            self.running = False

    process = DyingProcess()
    controller._process = process
    monkeypatch.setattr(controller, "_read_stdout", lambda: None)
    timer = QTimer(controller)
    timer.start(10000)
    controller._pending["old"] = {"op": "chat.fetch", "timer": timer}
    controller._set_busy(True)
    try:
        controller._handle_deadline("old")
        assert controller._process_retiring and not session.busy
        assert not session.set_server_target("local")
        session.refresh()
        assert not controller._queued_commands
        controller._handle_process_finished(1, QProcess.ExitStatus.CrashExit)
        assert not controller._process_retiring
        assert session.set_server_target("local")
        assert controller.base_url == LOCAL_ORIGIN
    finally:
        session.cleanup()


def test_helper_environment_excludes_new_secret_names(monkeypatch):
    monkeypatch.setenv("SCREPH_SUPPORT_CHAT_GUEST_REMOTE", "synthetic")
    monkeypatch.setenv("SCREPH_TOKEN_ORIGINS_ACCESS", "synthetic")
    environment = _build_helper_environment()
    assert not environment.contains("SCREPH_SUPPORT_CHAT_GUEST_REMOTE")
    assert not environment.contains("SCREPH_TOKEN_ORIGINS_ACCESS")


def test_settings_registry_import_does_not_require_chat_package():
    result = subprocess.run(
        [sys.executable, "-c", "import sys; sys.modules['auth.chat']=None; "
         "from settings_modules.settings_registry import build_settings_registry; "
         "print(build_settings_registry().get('auth.support_chat.server_target').default_value())"],
        capture_output=True, text=True, timeout=20,
    )
    assert result.returncode == 0, result.stderr
    assert result.stdout.strip() == "remote"


def test_modern_oauth_grant_records_actual_token_endpoint_origin(qtbot, monkeypatch):
    settings = _settings()
    manager = ModernAuthManager(settings_manager=settings)
    manager.refresh_timer.stop()
    client = object.__new__(ModernOAuthClient)
    client.token_endpoint = "https://screph.com/o/token/"
    client.exchange_code_for_token = lambda _callback: {"access_token": "issued", "refresh_token": "refresh"}
    manager.oauth_client = client
    manager._callback_server = SimpleNamespace(get_callback_url=lambda: "http://127.0.0.1/callback")
    saved = []
    monkeypatch.setattr(manager, "_save_tokens", lambda **kwargs: saved.append(kwargs) or True)
    monkeypatch.setattr(manager, "_fetch_user_profile", lambda _token: None)
    try:
        assert manager._handle_modern_oauth_callback({"code": "sample"})
        assert saved[0]["origin"] == REMOTE_ORIGIN
    finally:
        manager.oauth_client = None
        manager._callback_server = None
        manager.stop()


def test_origin_bound_grant_is_returned_only_to_issuer(qtbot, monkeypatch):
    monkeypatch.delenv("SCREPH_DEV_USER_TOKEN", raising=False)
    backend = MemorySecrets()
    manager = ModernAuthManager(settings_manager=_settings())
    manager.refresh_timer.stop()
    manager.secure_storage = SecureStorage(namespace="tokens", backend=backend)
    manager._token_origins = TokenOriginStore(SecureStorage(namespace="token_origins", backend=backend))
    try:
        assert manager._save_tokens(access_token="issued", refresh_token="refresh", origin=LOCAL_ORIGIN)
        assert manager.get_access_token_for_origin(LOCAL_ORIGIN) == "issued"
        assert manager.get_access_token_for_origin(REMOTE_ORIGIN) == ""
    finally:
        manager.stop()


def test_local_account_update_does_not_reset_remote_guest_scope(qtbot, monkeypatch, tmp_path):
    monkeypatch.setenv("SCREPH_CONFIG_DIR", str(tmp_path))
    auth = SimpleNamespace(get_access_token_for_origin=lambda origin: "local" if origin == LOCAL_ORIGIN else "")
    session = SupportChatSession(auth_manager=auth, settings_manager=_settings())
    try:
        session._thread = {"messages": [{"id": "keep"}]}
        session.set_draft_text("Remote draft")
        session.set_account_state({"logged_in": True, "username": "local-user", "status": "success"})
        assert session.thread == {"messages": [{"id": "keep"}]}
        assert session._auth_scope == (REMOTE_ORIGIN, "guest", "")
        assert not session.scope_review_required
    finally:
        session.cleanup()
