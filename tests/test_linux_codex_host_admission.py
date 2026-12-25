"""Shared host admission keeps OS custody until process cleanup is proved."""

from concurrent.futures import ThreadPoolExecutor
from contextlib import nullcontext
import os
import sys
import threading
from types import SimpleNamespace

import pytest

from project_core.locking import AdvisoryFileLock, LockUnavailableError
from runtime.agent_hosts.codex import discovery, service
from runtime.agent_hosts.codex.errors import CodexError
from runtime.agent_hosts.codex.host import CodexHost


class ControlledRpc:
    pid = 42

    def __init__(self, *, close_result=True, failure=""):
        self.running = failure != "postspawn"
        self.close_result = close_result
        self.failure = failure
        self.close_calls = 0
        self.requests = []
        self.on_initialize = None
        self.on_close = None

    def observe(self, callback):
        self.observer = callback
        if self.failure == "observe":
            raise CodexError("Observer registration failed", code="startup_failed")

    def request(self, method, params=None, **kwargs):
        self.requests.append(method)
        if method == "initialize":
            if self.on_initialize:
                self.on_initialize()
            if self.failure in {"initialize", "postspawn"}:
                raise CodexError("Startup failed", code="startup_failed", dispatched=self.running)
        return {}

    def notify(self, method, params=None):
        if self.failure == "notify":
            raise CodexError("Initialization notification failed", code="startup_failed")

    def close(self):
        self.close_calls += 1
        if self.on_close:
            self.on_close()
        if isinstance(self.close_result, Exception):
            raise self.close_result
        if self.close_result is True:
            self.running = False
        return self.close_result


class MemorySecrets:
    def __init__(self):
        self.values = {}

    def get_secret(self, key):
        return self.values.get(key, "")

    def set_secret(self, key, value):
        self.values[key] = value
        return True

    def delete_secret(self, key):
        self.values.pop(key, None)
        return True


def assert_locked(path):
    with pytest.raises(LockUnavailableError):
        with AdvisoryFileLock(path, timeout_seconds=0):
            pass


def assert_unlocked(path):
    with AdvisoryFileLock(path, timeout_seconds=0):
        pass


@pytest.fixture
def admission(tmp_path, monkeypatch):
    from runtime.dependencies import codex

    monkeypatch.setattr(codex, "probe", lambda _: "0.159.2")
    monkeypatch.setattr(codex, "runtime_lock", nullcontext)
    monkeypatch.setattr(service, "_hosts", {})
    monkeypatch.setattr(service, "_publications", {})
    state = SimpleNamespace(home=tmp_path / "home", rpcs=[], publications=[], failure="", on_publish=None)
    secrets = MemorySecrets()

    class Publication(discovery.HostPublication):
        def __init__(self, home, identity):
            super().__init__(home, identity, secrets_store=secrets)
            self.close_calls = 0
            state.publications.append(self)

        def publish(self, host):
            if state.on_publish:
                state.on_publish(host)
            if state.failure == "publish_before":
                raise CodexError("Publication failed", code="startup_failed")
            super().publish(host)
            if state.failure == "publish_after":
                raise CodexError("Publication failed", code="startup_failed")

        def close(self):
            self.close_calls += 1
            return super().close()

    monkeypatch.setattr(discovery, "HostPublication", Publication)

    def install_factory(*rpcs):
        pending = iter(rpcs)

        def factory(command, *, cwd, env, server_requests):
            rpc = next(pending)
            if isinstance(rpc, Exception):
                raise rpc
            state.rpcs.append(rpc)
            return rpc

        monkeypatch.setattr(service, "CodexRpcClient", factory)
        return factory

    state.install_factory = install_factory
    yield state
    for rpc in state.rpcs:
        rpc.close_result, rpc.on_close = True, None
    service.shutdown_all()
    assert not service._hosts and not service._publications


@pytest.mark.parametrize("result", [False, None, 1, RuntimeError("cleanup failure")])
def test_host_retains_workspace_and_owner_until_literal_cleanup_confirmation(tmp_path, result):
    rpc = ControlledRpc(close_result=result)
    host = CodexHost(rpc, identity="failed-tree", start_maintenance=False)
    lease = host.acquire("coding")
    host.claim_workspace(lease, str(tmp_path))
    workspace_lock = host._leases[lease].workspace_lock
    rpc.running = False  # Leader exit does not establish descendant cleanup.
    try:
        assert host.shutdown() is False
        assert host._closing and not host._closed.is_set()
        assert host._leases[lease].workspace_lock is workspace_lock
        assert_locked(tmp_path / ".screph-codex-session.lock")
        assert host.release(lease, timeout=.2) is False
        assert lease in host._leases
        with pytest.raises(CodexError) as denied:
            host.acquire("agent")
        assert denied.value.code == "runtime_disconnected"
        rpc.close_result = True
        assert host.shutdown() is True
        assert host._closed.is_set()
        assert host._leases[lease].workspace_lock is None
        assert_unlocked(tmp_path / ".screph-codex-session.lock")
        calls = rpc.close_calls
        assert host.shutdown() is True and rpc.close_calls == calls
        assert host.release(lease) is True
    finally:
        rpc.close_result = True
        host.shutdown()


def test_concurrent_shutdown_and_release_use_one_cleanup_owner(tmp_path):
    rpc = ControlledRpc()
    host = CodexHost(rpc, identity="single-owner", start_maintenance=False)
    lease = host.acquire("coding")
    host.claim_workspace(lease, str(tmp_path))
    entered, proceed, release_entered = threading.Event(), threading.Event(), threading.Event()

    def pause_close():
        entered.set()
        assert proceed.wait(3)

    def release():
        release_entered.set()
        return host.release(lease)

    rpc.on_close = pause_close
    try:
        with ThreadPoolExecutor(max_workers=2) as pool:
            closing = pool.submit(host.shutdown)
            try:
                assert entered.wait(3)
                releasing = pool.submit(release)
                assert release_entered.wait(3)
                assert not host._closed.is_set() and not releasing.done()
                assert_locked(tmp_path / ".screph-codex-session.lock")
            finally:
                proceed.set()
            assert closing.result(timeout=3) is True
            assert releasing.result(timeout=3) is True
        assert rpc.close_calls == 1 and not host.in_use
        assert_unlocked(tmp_path / ".screph-codex-session.lock")
    finally:
        proceed.set()
        rpc.on_close = None
        host.shutdown()


def test_global_cleanup_failure_fences_an_already_finished_lease(tmp_path):
    rpc = ControlledRpc(close_result=False)
    host = CodexHost(rpc, identity="finished-lease", start_maintenance=False)
    lease = host.acquire("coding")
    host.claim_workspace(lease, str(tmp_path))
    try:
        assert host.finish(lease) is True
        assert host.shutdown() is False
        assert host.release(lease) is False
        assert lease in host._leases
        assert_locked(tmp_path / ".screph-codex-session.lock")
        rpc.close_result = True
        assert host.release(lease) is True
    finally:
        rpc.close_result = True
        host.shutdown()


def test_account_shutdown_failure_keeps_lease_unfinished():
    rpc = ControlledRpc(close_result=False)
    host = CodexHost(rpc, identity="login-owner", start_maintenance=False)
    lease = host.acquire("account")
    host._account_control = lease
    try:
        assert host.release(lease) is False
        assert lease in host._leases and not host._leases[lease].finished
        assert host._closing and not host._closed.is_set()
        rpc.close_result = True
        assert host.release(lease) is True
    finally:
        rpc.close_result = True
        host.shutdown()


def test_release_rechecks_global_shutdown_before_dropping_custody(tmp_path, monkeypatch):
    rpc = ControlledRpc(close_result=False)
    host = CodexHost(rpc, identity="release-race", start_maintenance=False)
    lease = host.acquire("coding")
    host.claim_workspace(lease, str(tmp_path))
    finished, proceed = threading.Event(), threading.Event()
    finish = host._finish

    def pause_finished(owned_lease, *, deadline):
        result = finish(owned_lease, deadline=deadline)
        finished.set()
        assert proceed.wait(3)
        return result

    monkeypatch.setattr(host, "_finish", pause_finished)
    try:
        with ThreadPoolExecutor(max_workers=1) as pool:
            releasing = pool.submit(host.release, lease)
            try:
                assert finished.wait(3)
                assert host.shutdown() is False
            finally:
                proceed.set()
            assert releasing.result(timeout=3) is False
        assert lease in host._leases
        assert_locked(tmp_path / ".screph-codex-session.lock")
        rpc.close_result = True
        assert host.release(lease) is True
    finally:
        proceed.set()
        rpc.close_result = True
        host.shutdown()


@pytest.mark.parametrize("failure", ["observe", "initialize", "notify", "postspawn", "publish_before", "publish_after", "runtime_exit"])
def test_failed_startup_retains_host_and_publication_in_existing_registries(admission, failure, monkeypatch):
    rpc = ControlledRpc(close_result=False, failure=failure)
    factory = admission.install_factory(rpc)
    admission.failure = failure
    key = os.path.normcase(str(admission.home.resolve()))
    if failure == "runtime_exit":
        class FailedAdmissionExit:
            def __enter__(self):
                return self

            def __exit__(self, *_):
                raise CodexError("Runtime admission cleanup failed", code="startup_failed")

        monkeypatch.setattr("runtime.dependencies.codex.runtime_lock", FailedAdmissionExit)

    def registered_before_initialize():
        assert service._hosts[key].rpc is rpc
        assert service._publications[key] is admission.publications[0]
        assert service._hosts[key]._maintenance.ident is None

    rpc.on_initialize = registered_before_initialize
    with pytest.raises(CodexError) as startup:
        service.get_host(executable=sys.executable, home=admission.home, client_factory=factory)
    assert startup.value.code == "startup_failed"
    host, publication = service._hosts[key], service._publications[key]
    assert host.rpc is rpc and host._closing and not host._closed.is_set()
    assert host._maintenance.ident is None
    assert rpc.close_calls == 1 and publication.close_calls == 0
    assert publication.owned and publication.lock.is_held
    assert_locked(admission.home / "screph-host.lock")

    with pytest.raises(CodexError) as replacement:
        service.get_host(executable=sys.executable, home=admission.home, client_factory=factory)
    assert replacement.value.code == "stop_unconfirmed"
    service.shutdown_all()
    assert service._hosts[key] is host and service._publications[key] is publication
    assert admission.rpcs == [rpc] and publication.close_calls == 0
    assert_locked(admission.home / "screph-host.lock")

    rpc.close_result = True
    service.shutdown_all()
    assert not service._hosts and not service._publications
    assert publication.close_calls == 1 and not publication.owned
    assert_unlocked(admission.home / "screph-host.lock")


@pytest.mark.parametrize("failure", ["observe", "initialize", "publish_after"])
def test_confirmed_failed_startup_releases_publication_exactly_once(admission, failure):
    rpc = ControlledRpc(failure=failure)
    factory = admission.install_factory(rpc)
    admission.failure = failure
    with pytest.raises(CodexError) as startup:
        service.get_host(executable=sys.executable, home=admission.home, client_factory=factory)
    assert startup.value.code == "startup_failed"
    assert not service._hosts and not service._publications
    assert rpc.close_calls == 1
    assert admission.publications[0].close_calls == 1
    assert_unlocked(admission.home / "screph-host.lock")


def test_pre_spawn_failure_releases_claim_without_retaining_a_transport(admission):
    factory = admission.install_factory(CodexError("Spawn failed", code="runtime_unavailable"))
    with pytest.raises(CodexError) as startup:
        service.get_host(executable=sys.executable, home=admission.home, client_factory=factory)
    assert startup.value.code == "runtime_unavailable"
    assert not service._hosts and not service._publications and not admission.rpcs
    assert admission.publications[0].close_calls == 1
    assert_unlocked(admission.home / "screph-host.lock")


def test_existing_failed_owner_blocks_replacement_until_process_cleanup(admission, tmp_path):
    first, second = ControlledRpc(close_result=False), ControlledRpc()
    factory = admission.install_factory(first, second)
    original = service.get_host(executable=sys.executable, home=admission.home, client_factory=factory)
    original._maintenance_stop.set()
    first.running = False
    different_runtime = tmp_path / "another-runtime"
    different_runtime.write_bytes(b"offline runtime fixture")
    with pytest.raises(CodexError) as replacement:
        service.get_host(executable=different_runtime, home=admission.home, client_factory=factory)
    assert replacement.value.code == "stop_unconfirmed"
    assert admission.rpcs == [first]
    assert admission.publications[0].close_calls == 0
    assert_locked(admission.home / "screph-host.lock")
    first.close_result = True
    replacement = service.get_host(executable=different_runtime, home=admission.home, client_factory=factory)
    assert replacement is not original and replacement.rpc is second
    assert admission.rpcs == [first, second]
    assert admission.publications[0].close_calls == 1


def test_shutdown_all_keeps_incomplete_owner_and_cleans_independent_host(admission, tmp_path):
    incomplete, complete = ControlledRpc(close_result=False), ControlledRpc()
    factory = admission.install_factory(incomplete, complete)
    first = service.get_host(executable=sys.executable, home=admission.home, client_factory=factory)
    other_home = tmp_path / "other-home"
    second = service.get_host(executable=sys.executable, home=other_home, client_factory=factory)
    service.shutdown_all()
    key = os.path.normcase(str(admission.home.resolve()))
    assert service._hosts == {key: first}
    assert service._publications == {key: admission.publications[0]}
    assert not first._closed.is_set() and second._closed.is_set()
    assert admission.publications[0].close_calls == 0
    assert admission.publications[1].close_calls == 1
    assert_locked(admission.home / "screph-host.lock")
    assert_unlocked(other_home / "screph-host.lock")


def test_idle_shutdown_failure_reports_false_and_keeps_admission_owner(admission):
    rpc = ControlledRpc(close_result=False)
    factory = admission.install_factory(rpc)
    host = service.get_host(executable=sys.executable, home=admission.home, client_factory=factory)
    assert host.shutdown_if_idle() is False
    service.shutdown_idle()
    key = os.path.normcase(str(admission.home.resolve()))
    assert service._hosts[key] is host and not host._closed.is_set()
    assert admission.publications[0].close_calls == 0
    with pytest.raises(CodexError):
        host.acquire("agent")
    rpc.close_result = True
    service.shutdown_idle()
    assert not service._hosts and not service._publications
    assert admission.publications[0].close_calls == 1


def test_service_starts_maintenance_only_after_initialize_and_publication(admission):
    rpc = ControlledRpc()
    factory = admission.install_factory(rpc)
    observed = []
    key = os.path.normcase(str(admission.home.resolve()))

    def initializing():
        host = service._hosts[key]
        assert host._maintenance.ident is None and rpc.close_calls == 0
        observed.append("initialize")

    def publishing(host):
        assert host._maintenance.ident is None and rpc.close_calls == 0
        observed.append("publish")

    rpc.on_initialize, admission.on_publish = initializing, publishing
    host = service.get_host(executable=sys.executable, home=admission.home, client_factory=factory)
    assert observed == ["initialize", "publish"] and host._maintenance.is_alive()


def test_account_home_case_preserves_native_filesystem_identity(admission, tmp_path):
    first, second = ControlledRpc(), ControlledRpc()
    factory = admission.install_factory(first, second)
    upper, lower = tmp_path / "Account", tmp_path / "account"
    upper.mkdir()
    lower.mkdir(exist_ok=True)
    one = service.get_host(executable=sys.executable, home=upper, client_factory=factory)
    two = service.get_host(executable=sys.executable, home=lower, client_factory=factory)
    if upper.samefile(lower):
        assert one is two and admission.rpcs == [first]
    else:
        assert one is not two and admission.rpcs == [first, second]
        assert os.path.normcase(str(upper.resolve())) != os.path.normcase(str(lower.resolve()))
