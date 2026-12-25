from concurrent.futures import ThreadPoolExecutor
from contextlib import nullcontext
from pathlib import Path
import sys
import threading
import time

import pytest

from project_core.locking import AdvisoryFileLock, LockUnavailableError
from runtime.agent_hosts.codex.client import CodexClient
from runtime.agent_hosts.codex.errors import CodexError
from runtime.agent_hosts.codex.rpc import CodexRpcClient
from runtime.agent_hosts.codex.service import get_host, shutdown_all


@pytest.fixture
def host_factory(tmp_path, monkeypatch):
    from runtime.dependencies import codex

    monkeypatch.setattr(codex, "probe", lambda _: "0.159.2")
    monkeypatch.setattr(codex, "runtime_lock", nullcontext)
    created = []

    def factory(command, *, cwd, env, server_requests):
        rpc = CodexRpcClient([sys.executable, str(Path(__file__).parent / "fixtures/codex_shared_server.py")],
                             cwd=cwd, env=env, server_requests=server_requests)
        created.append(rpc)
        return rpc

    def acquire():
        return get_host(executable=sys.executable, home=tmp_path / "home", client_factory=factory)

    yield acquire, created
    shutdown_all()
    assert all(not p.running and not p._reader.is_alive() for p in created)


def start(client, workspace, model="fixture"):
    if client.role == "coding":
        client.claim_workspace(workspace)
    result = client.request("thread/start", {"model": model, "cwd": str(workspace),
        "sandbox": "workspace-write" if client.role == "coding" else "read-only", "approvalPolicy": "on-request"})
    return result["thread"]["id"]


def turn(client, tid, text="wait"):
    return client.request("turn/start", {"threadId": tid, "input": [{"type": "text", "text": text}]})["turn"]["id"]


def test_simultaneous_consumers_start_one_server_with_separate_threads(host_factory, tmp_path):
    acquire, processes = host_factory
    with ThreadPoolExecutor(max_workers=2) as pool:
        hosts = list(pool.map(lambda _: acquire(), range(2)))
    assert hosts[0] is hosts[1] and len(processes) == 1
    host = hosts[0]
    with CodexClient(host, "coding") as code, CodexClient(host, "agent") as agent:
        with code.events() as code_events, agent.events() as agent_events:
            ctid, atid = start(code, tmp_path), start(agent, tmp_path)
            assert ctid != atid and code.pid == agent.pid
            assert code_events.get(timeout=2)[1]["thread"]["id"] == ctid
            assert agent_events.get(timeout=2)[1]["thread"]["id"] == atid
            turn(code, ctid)
            turn(agent, atid, "fast")
            assert agent.close()
            assert code.running
            packets = host.rpc.request("fixture/inspect")["requests"]
            starts = [p["params"] for p in packets if p["method"] == "thread/start"]
            assert starts[0]["config"]["features.shell_tool"] is True
            assert starts[1]["config"]["features.shell_tool"] is False
            assert all(p["config"]["model_reasoning_effort"] == "low" for p in starts)
            assert len([p for p in packets if p["method"] == "initialize"]) == 1


def test_foreign_and_duplicate_approvals_are_rejected_before_native_response(host_factory, tmp_path):
    host = host_factory[0]()
    with CodexClient(host, "coding") as code, CodexClient(host, "agent") as agent:
        ctid, atid = start(code, tmp_path), start(agent, tmp_path)
        with code.events() as code_events, agent.events() as agent_events:
            turn(code, ctid, "approve")
            rows = []
            while not code_events.empty():
                rows.append(code_events.get_nowait())
            approval = next(p for m, p in rows if m == "screph/serverRequest")
            assert agent_events.empty()
            with pytest.raises(CodexError, match="Unknown or already answered"):
                agent.respond(approval["request_id"], {"decision": "accept"})
            code.respond(approval["request_id"], {"decision": "decline"})
            with pytest.raises(CodexError):
                code.respond(approval["request_id"], {"decision": "accept"})
            assert host.rpc.request("fixture/inspect")["answers"] == [
                {"id": approval["request_id"], "result": {"decision": "decline"}}]
            with pytest.raises(CodexError, match="outside"):
                agent.request("turn/start", {"threadId": ctid, "input": []})


def test_early_terminal_event_does_not_leave_a_phantom_active_turn(host_factory, tmp_path):
    host = host_factory[0]()
    with CodexClient(host, "agent") as client:
        tid = start(client, tmp_path)
        first, second = turn(client, tid, "fast"), turn(client, tid, "fast")
        assert first != second
        assert client.close() and host.running


def test_live_thread_cannot_be_resumed_by_a_second_owner(host_factory, tmp_path):
    host = host_factory[0]()
    with CodexClient(host, "agent") as first, CodexClient(host, "agent") as second:
        tid = start(first, tmp_path)
        with pytest.raises(CodexError) as failure:
            second.request("thread/resume", {"threadId": tid, "cwd": str(tmp_path)})
        assert failure.value.code == "conversation_busy"


def test_workspace_stays_locked_until_background_writer_is_confirmed_stopped(host_factory, tmp_path):
    host = host_factory[0]()
    code = CodexClient(host, "coding")
    tid = start(code, tmp_path)
    turn(code, tid, "fast")
    host.rpc.request("fixture/background", {"threadId": tid, "active": True})
    assert host.finish(code.lease_id, timeout=.1) is False
    with pytest.raises(LockUnavailableError):
        with AdvisoryFileLock(tmp_path / ".screph-codex-session.lock", timeout_seconds=0):
            pass
    host.rpc.request("fixture/background", {"threadId": tid, "active": False})
    assert code.close()
    with AdvisoryFileLock(tmp_path / ".screph-codex-session.lock", timeout_seconds=0):
        pass


@pytest.mark.parametrize("operation", ["finish", "release"])
def test_contended_cleanup_lock_times_out_without_releasing_custody(host_factory, tmp_path, operation):
    host = host_factory[0]()
    code = CodexClient(host, "coding")
    start(code, tmp_path)
    lease = host._lease(code.lease_id)
    lease.cleanup_lock.acquire()
    started = time.monotonic()
    try:
        assert getattr(host, operation)(code.lease_id, timeout=.05) is False
        assert time.monotonic() - started < .5
        assert lease.closing and not lease.finished
        assert lease.failure == "stop_unconfirmed"
        assert host._leases[code.lease_id] is lease
        with pytest.raises(LockUnavailableError):
            with AdvisoryFileLock(tmp_path / ".screph-codex-session.lock", timeout_seconds=0):
                pass
    finally:
        lease.cleanup_lock.release()
    assert code.close()
    assert host.running


def test_background_release_and_client_cleanup_share_bounded_lock_wait(host_factory, tmp_path, monkeypatch):
    host = host_factory[0]()
    code = CodexClient(host, "coding")
    start(code, tmp_path)
    entered, proceed = threading.Event(), threading.Event()
    request = host.rpc.request

    def paused_cleanup(method, *args, **kwargs):
        if method == "thread/backgroundTerminals/clean":
            entered.set()
            assert proceed.wait(2)
        return request(method, *args, **kwargs)

    monkeypatch.setattr(host.rpc, "request", paused_cleanup)
    with ThreadPoolExecutor(max_workers=1) as pool:
        # Maintenance and IPC/client release use this exact owner boundary.
        future = pool.submit(host.release, code.lease_id, timeout=1)
        try:
            assert entered.wait(2)
            assert host.finish(code.lease_id, timeout=.05) is False
            assert code.lease_id in host._leases
        finally:
            proceed.set()
        assert future.result(timeout=2)
    assert code.close() and host.running


def test_second_client_close_after_false_retries_exact_fenced_owner(host_factory, tmp_path, monkeypatch):
    host = host_factory[0]()
    code = CodexClient(host, "coding")
    tid = start(code, tmp_path)
    turn(code, tid, "fast")
    release = host.release
    monkeypatch.setattr(host, "release", lambda lease_id: release(lease_id, timeout=.05))
    host.rpc.request("fixture/background", {"threadId": tid, "active": True})
    assert code.close() is False
    assert not code._released and code.lease_id in host._leases
    host.rpc.request("fixture/background", {"threadId": tid, "active": False})
    assert code.close() is True
    assert code._released and host.running


def test_cleanup_rpc_budgets_use_remaining_deadline_after_lock_wait(host_factory, tmp_path, monkeypatch):
    host = host_factory[0]()
    code = CodexClient(host, "coding")
    start(code, tmp_path)
    lease = host._lease(code.lease_id)
    lease.cleanup_lock.acquire()
    release_lock = threading.Timer(.08, lease.cleanup_lock.release)
    observed = []
    request = host.rpc.request

    def consume_remaining(method, *args, **kwargs):
        if method == "thread/backgroundTerminals/clean":
            observed.append(kwargs["timeout"])
            time.sleep(kwargs["timeout"])
            return {}
        if method == "thread/backgroundTerminals/list":
            observed.append("unexpected dispatch")
        return request(method, *args, **kwargs)

    monkeypatch.setattr(host.rpc, "request", consume_remaining)
    release_lock.start()
    try:
        assert host.finish(code.lease_id, timeout=.15) is False
        assert len(observed) == 1 and 0 < observed[0] < .12
        assert not lease.finished and lease.workspace_lock is not None
    finally:
        release_lock.join()
        monkeypatch.setattr(host.rpc, "request", request)
        assert code.close()


def test_inference_rejects_tools_and_cannot_control_account(host_factory, tmp_path):
    host = host_factory[0]()
    with CodexClient(host, "inference") as inference:
        tid = start(inference, tmp_path)
        with inference.events() as events:
            turn(inference, tid, "approve")
            assert any(events.get_nowait()[0] == "screph/toolRejected" for _ in range(events.qsize()))
        assert "error" in host.rpc.request("fixture/inspect")["answers"][0]
        with pytest.raises(CodexError, match="Account control"):
            inference.request("account/logout")


def test_account_change_does_not_cross_an_active_conversation(host_factory, tmp_path):
    host = host_factory[0]()
    with CodexClient(host, "agent") as agent, CodexClient(host, "account") as account:
        start(agent, tmp_path)
        with pytest.raises(CodexError) as failure:
            account.request("account/logout")
        assert failure.value.code == "account_busy"
        assert agent.running


def test_late_thread_reply_after_cancellation_keeps_cleanup_ownership(host_factory, tmp_path):
    host = host_factory[0]()
    code = CodexClient(host, "coding")
    code.claim_workspace(tmp_path)
    cancelled = threading.Event()
    timer = threading.Timer(.05, cancelled.set)
    timer.start()
    try:
        with pytest.raises(CodexError) as error:
            code.request("thread/start", {"model": "late-thread", "cwd": str(tmp_path), "sandbox": "workspace-write"},
                         cancelled=cancelled.is_set)
        assert error.value.code == "cancelled"
        code.close()
        deadline = time.monotonic() + 5
        while host.in_use and time.monotonic() < deadline:
            time.sleep(.05)
        assert not host.in_use and host.running
        with AdvisoryFileLock(tmp_path / ".screph-codex-session.lock", timeout_seconds=0):
            pass
    finally:
        timer.join()
        code.close()


@pytest.mark.parametrize("operation", ["thread", "turn", "unsent", "precancelled"])
def test_rejected_start_releases_its_workspace_without_stopping_other_chats(host_factory, tmp_path, operation):
    host = host_factory[0]()
    with CodexClient(host, "agent") as agent:
        atid = start(agent, tmp_path)
        code = CodexClient(host, "coding")
        try:
            code.claim_workspace(tmp_path)
            params = {"model": "reject-thread", "cwd": str(tmp_path), "sandbox": "workspace-write"}
            method, kwargs = "thread/start", {}
            if operation == "turn":
                params["model"] = "fixture"
                tid = code.request(method, params)["thread"]["id"]
                method, params = "turn/start", {"threadId": tid, "input": [{"type": "text", "text": "reject-turn"}]}
            elif operation == "unsent":
                params["model"] = "x" * (8 * 1024 * 1024)
            elif operation == "precancelled":
                params["model"] = "fixture"
                kwargs["cancelled"] = lambda: True
            with pytest.raises(CodexError):
                code.request(method, params, **kwargs)
            assert code.close() and agent.running
            with AdvisoryFileLock(tmp_path / ".screph-codex-session.lock", timeout_seconds=0):
                pass
            turn(agent, atid, "fast")
        finally:
            code.close()


def test_cancelled_direct_exec_keeps_workspace_until_its_late_reply(host_factory, tmp_path):
    host = host_factory[0]()
    with CodexClient(host, "agent") as agent:
        atid = start(agent, tmp_path)
        code = CodexClient(host, "coding")
        try:
            start(code, tmp_path)
            with pytest.raises(CodexError) as failure:
                code.request("command/exec", {"cwd": str(tmp_path), "command": ["fixture-deferred-command"]}, timeout=.1)
            assert failure.value.code == "timeout"
            assert not host.finish(code.lease_id, timeout=.1)
            with pytest.raises(LockUnavailableError):
                with AdvisoryFileLock(tmp_path / ".screph-codex-session.lock", timeout_seconds=0):
                    pass
            turn(agent, atid, "fast")
            host.rpc.request("fixture/completeCommands")
            assert code.close() and agent.running
            with AdvisoryFileLock(tmp_path / ".screph-codex-session.lock", timeout_seconds=0):
                pass
        finally:
            host.rpc.request("fixture/completeCommands")
            code.close()


def test_start_waiting_for_admission_cannot_outlive_released_owner(host_factory, tmp_path, monkeypatch):
    host = host_factory[0]()
    code = CodexClient(host, "coding")
    code.claim_workspace(tmp_path)
    waiting, proceed = threading.Event(), threading.Event()

    class PausedAdmission:
        def __enter__(self):
            waiting.set()
            assert proceed.wait(3)

        def __exit__(self, *_):
            pass

    monkeypatch.setattr(host, "_admission", PausedAdmission())
    with ThreadPoolExecutor(max_workers=1) as pool:
        future = pool.submit(code.request, "thread/start", {"cwd": str(tmp_path), "sandbox": "workspace-write"})
        try:
            assert waiting.wait(3)
            assert not host.release(code.lease_id)
            with pytest.raises(LockUnavailableError):
                with AdvisoryFileLock(tmp_path / ".screph-codex-session.lock", timeout_seconds=0):
                    pass
        finally:
            proceed.set()
        with pytest.raises(CodexError) as failure:
            future.result(timeout=3)
        assert failure.value.code == "lease_closed"
    assert code.close()
    assert not any(p["method"] == "thread/start" for p in host.rpc.request("fixture/inspect")["requests"])
    with AdvisoryFileLock(tmp_path / ".screph-codex-session.lock", timeout_seconds=0):
        pass


def test_workspace_claim_revalidates_owner_after_path_resolution(host_factory, tmp_path, monkeypatch):
    host = host_factory[0]()
    code = CodexClient(host, "coding")
    resolving, proceed = threading.Event(), threading.Event()
    original = Path.resolve

    def resolve(path, *args, **kwargs):
        if str(path) == str(tmp_path) and threading.current_thread() is not threading.main_thread():
            resolving.set()
            assert proceed.wait(3)
        return original(path, *args, **kwargs)

    monkeypatch.setattr(Path, "resolve", resolve)
    with ThreadPoolExecutor(max_workers=1) as pool:
        future = pool.submit(code.claim_workspace, tmp_path)
        try:
            assert resolving.wait(3)
            assert code.close()
        finally:
            proceed.set()
        with pytest.raises(CodexError) as failure:
            future.result(timeout=3)
        assert failure.value.code == "lease_closed"
    with AdvisoryFileLock(tmp_path / ".screph-codex-session.lock", timeout_seconds=0):
        pass


def test_idle_shutdown_commits_before_accepting_another_lease(host_factory, monkeypatch):
    from runtime.agent_hosts.codex.service import shutdown_idle

    host = host_factory[0]()
    closing, proceed = threading.Event(), threading.Event()
    shutdown = host.shutdown

    def pause_shutdown():
        closing.set()
        assert proceed.wait(3)
        return shutdown()

    monkeypatch.setattr(host, "shutdown", pause_shutdown)
    with ThreadPoolExecutor(max_workers=1) as pool:
        future = pool.submit(shutdown_idle)
        try:
            assert closing.wait(3)
            with pytest.raises(CodexError) as failure:
                host.acquire("agent")
            assert failure.value.code == "runtime_disconnected"
        finally:
            proceed.set()
        future.result(timeout=3)
    assert not host.running and not host.in_use
