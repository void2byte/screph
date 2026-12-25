"""Managed proxy startup and drain without a real proxy, network or runtime."""

import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from runtime.agent_hosts.codex.errors import CodexError
from runtime.agent_hosts.opencodex import lifecycle, service


class Process:
    pid = 8123
    is_running = True
    close_failures = 0
    close_calls = 0
    cleanup_error = ""

    def close(self):
        self.close_calls += 1
        if self.close_failures:
            self.close_failures -= 1
            raise TimeoutError("fixture drain is pending")
        self.is_running = False

    def wait(self, timeout):
        return SimpleNamespace(exit_code=0, process_tree_cleanup_error=self.cleanup_error)


@pytest.fixture
def proxy(monkeypatch, tmp_path):
    roots = [tmp_path / "proxy"]
    process = Process()
    started, locks = [], []
    foreign = [False]

    class Lock:
        def __init__(self, path, **kwargs):
            self.path = path
            self.releases = 0
            locks.append(self)

        def acquire(self):
            if self.path.name == "owner.lock" and foreign[0]:
                raise service.LockUnavailableError("fixture has another owner")

        def release(self):
            self.releases += 1

        def __enter__(self):
            self.acquire()
            return self

        def __exit__(self, *args):
            self.release()

    def start(*args, **kwargs):
        assert service._owner.phase == "starting"
        started.append(process)
        process.is_running = True
        return process

    def health(path="/healthz"):
        if path == "/healthz":
            return None
        if not foreign[0]:
            assert service._owner.process is process
            assert service._owner.phase == "starting"
        return {"service": "opencodex", "version": service.VERSION,
                "pid": process.pid, "port": service.PORT, "status": "ready"}

    monkeypatch.setattr(service, "_owner", None)
    monkeypatch.setattr(service, "state_root", lambda: roots[0])
    monkeypatch.setattr(service, "AdvisoryFileLock", Lock)
    monkeypatch.setattr(service, "installation", lambda: tmp_path / "runtime")
    monkeypatch.setattr(service, "isolated_environment", lambda *args: {})
    monkeypatch.setattr(service, "get_resource_file", lambda *args: Path("fixture.ts"))
    monkeypatch.setattr(service, "start_process", start)
    monkeypatch.setattr(service, "_health", health)
    yield SimpleNamespace(process=process, roots=roots, started=started, locks=locks, foreign=foreign,
                          health=health)
    # Clear injected fixture faults only for test teardown, not as a claim
    # that a real immutable failure receipt can be repaired by close().
    process.close_failures = 0
    process.cleanup_error = ""
    assert service.shutdown()


@pytest.mark.parametrize("failure", ["cancel", "readiness"])
def test_failed_start_retains_process_and_lock_until_repeated_drain(proxy, monkeypatch, failure):
    process = proxy.process
    process.close_failures = 2
    if failure == "readiness":
        health = service._health

        def fail_ready(path="/healthz"):
            if path == "/readyz":
                raise CodexError("fixture readiness failed", code="fixture_readiness")
            return health(path)

        monkeypatch.setattr(service, "_health", fail_ready)
    with pytest.raises(CodexError) as caught:
        service.ensure_started(cancelled=lambda: failure == "cancel" and bool(proxy.started))
    assert caught.value.code == ("cancelled" if failure == "cancel" else "fixture_readiness")
    owner = service._owner
    lock = owner.ownership
    assert owner.process is process and owner.phase == "stopping"
    assert process.is_running and lock.releases == 0
    # A still-running stopping owner is neither reusable nor replaceable.
    with pytest.raises(CodexError) as caught:
        service.ensure_started()
    assert caught.value.code == "stop_unconfirmed"
    assert service._owner is owner and len(proxy.started) == 1 and lock.releases == 0
    assert service.shutdown()
    assert service._owner is None and lock.releases == 1
    assert service.shutdown() and lock.releases == 1
    monkeypatch.setattr(service, "_health", proxy.health)
    assert service.ensure_started() == process.pid and len(proxy.started) == 2


def test_ready_reuse_and_shutdown_use_the_original_root(proxy, monkeypatch, caplog):
    assert service.ensure_started() == proxy.process.pid
    assert service.ensure_started() == proxy.process.pid
    assert len(proxy.started) == 1
    owner = service._owner
    original_record = owner.root / "owner.json"
    proxy.roots[0] = owner.root.parent / "another-profile"
    proxy.roots[0].mkdir()
    other_record = proxy.roots[0] / "owner.json"
    other_record.write_text('{"pid":9999}', encoding="utf-8")
    proxy.process.close_failures = 1
    assert not service.shutdown()
    assert not original_record.exists() and owner.ownership.releases == 0
    assert "retaining process ownership" in caplog.text
    # A separate process has no local lifecycle object. Even a still-ready
    # health endpoint cannot make the revoked owner record reusable.
    proxy.roots[0] = owner.root
    proxy.foreign[0] = True
    with monkeypatch.context() as borrower:
        borrower.setattr(service, "_owner", None)
        with pytest.raises(CodexError) as caught:
            service.ensure_started()
        assert caught.value.code == "opencodex_owner_unavailable"
    proxy.foreign[0] = False
    proxy.roots[0] = other_record.parent
    assert service.shutdown()
    assert not original_record.exists()
    assert json.loads(other_record.read_text(encoding="utf-8")) == {"pid": 9999}
    assert owner.ownership.releases == 1


def test_readiness_publication_failure_retains_custody(proxy, monkeypatch):
    def publish_then_fail(path, text, **kwargs):
        path.write_text(text, encoding="utf-8")
        raise OSError("fixture publication failed")

    proxy.process.close_failures = 1
    monkeypatch.setattr(lifecycle, "write_text_atomic", publish_then_fail)
    with pytest.raises(OSError, match="publication failed"):
        service.ensure_started()
    owner = service._owner
    assert owner.process is proxy.process and owner.phase == "stopping"
    assert not (owner.root / "owner.json").exists() and owner.ownership.releases == 0
    assert service.shutdown()
    assert not (owner.root / "owner.json").exists()


def test_terminal_cleanup_failure_does_not_release_ownership(proxy):
    service.ensure_started()
    owner = service._owner
    proxy.process.cleanup_error = "fixture descendants could not be stopped"
    assert not service.shutdown()
    assert service._owner is owner and owner.phase == "stopping"
    assert owner.ownership.releases == 0 and not (owner.root / "owner.json").exists()
    # A terminal cleanup-error receipt is not repaired by repeating close.
    assert not service.shutdown()
    assert service._owner is owner and owner.ownership.releases == 0


def test_failure_before_spawn_releases_claim_without_a_process(proxy, monkeypatch):
    def unavailable():
        raise CodexError("fixture runtime missing", code="opencodex_not_installed")

    monkeypatch.setattr(service, "installation", unavailable)
    with pytest.raises(CodexError) as caught:
        service.ensure_started()
    assert caught.value.code == "opencodex_not_installed"
    assert service._owner is None and not proxy.started
    assert next(lock for lock in proxy.locks if lock.path.name == "owner.lock").releases == 1


def test_foreign_ready_owner_is_reused_without_taking_custody(proxy):
    proxy.foreign[0] = True
    root = proxy.roots[0]
    (root / "proxy").mkdir(parents=True)
    (root / "proxy/config.json").write_text(json.dumps(service.initial_config()), encoding="utf-8")
    record = root / "owner.json"
    record.write_text(json.dumps({"pid": proxy.process.pid}), encoding="utf-8")
    assert service.ensure_started() == proxy.process.pid
    assert not proxy.started and service._owner is None
    assert service.shutdown() and record.is_file()
