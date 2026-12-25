"""Linux RPC must obtain strong process ownership before dispatch or release."""
from __future__ import annotations

import os
import signal
import sys
import threading
import time
from types import SimpleNamespace

import pytest

from runtime.agent_hosts.codex import rpc
from runtime.agent_hosts.codex.errors import CodexError, CodexTimeoutError


@pytest.fixture
def scope_case(monkeypatch, tmp_path):
    state = SimpleNamespace(calls=[], faults=set(), owner=None, process=None, writes=[], reader=None)

    class Pipe:
        def __init__(self, name):
            self.name = name

        def close(self):
            state.calls.append(self.name + "_close")

    class Process:
        pid = 314

        def __init__(self):
            self.stdin, self.stdout = Pipe("stdin"), Pipe("stdout")
            self.exited = False

        def poll(self):
            pytest.fail("Popen.poll reaps the Linux owner before cgroup cleanup")

        def terminate(self):
            pytest.fail("A numeric Linux PID is not process-tree authority")

        def kill(self):
            pytest.fail("A numeric Linux PID is not process-tree authority")

    class Owner:
        def __init__(self):
            state.owner = self
            self.process = None
            self.leader_reaped = self.released = False
            self.cleanup_status = "not_started"
            self.issue_codes = ()

        def start(self, command, *, cwd, env):
            state.calls.append("scope_preflight")
            assert command == ["selected-native-codex"]
            assert cwd == str(tmp_path) and env == {"CODEX_HOME": "isolated"}
            if "preflight" in state.faults:
                raise RuntimeError("strong process ownership unavailable")
            state.calls.append("gated_spawn")
            self.process = state.process = Process()
            self.cleanup_status = "scope_unconfirmed"
            if "ownership" in state.faults:
                raise RuntimeError("scope was not confirmed")
            state.calls.append("scope_confirmed")
            state.calls.append("target_activation")
            self.cleanup_status = "scope_active"

        def has_exited(self):
            state.calls.append("waitid_WNOWAIT")
            return self.process.exited

        def signal_stop(self):
            state.calls.append("cgroup_kill")
            self.process.exited = True

        def finish(self, *, deadline):
            state.calls.append("scope_finish")
            if self.cleanup_status == "scope_unconfirmed" or "survivor" in state.faults:
                self.issue_codes = tuple(sorted(set(self.issue_codes) | {"scope_cleanup_unconfirmed"}))
                return False
            self.signal_stop()
            state.calls.extend(("cgroup_empty", "helper_reap", "scope_release"))
            self.leader_reaped = self.released = True
            self.cleanup_status = "cgroup_empty"
            return True

    class Pipes:
        def __init__(self, process):
            state.calls.append("nonblocking_pipes")
            assert "scope_confirmed" in state.calls
            if "pipe_setup" in state.faults:
                raise OSError("pipe setup failed after strong ownership")

        def send(self, encoded, **kwargs):
            assert "scope_confirmed" in state.calls
            state.writes.append(encoded)
            if "partial_write" in state.faults:
                raise CodexTimeoutError("injected partial write timeout")
            if "broken_stdin" in state.faults:
                raise CodexError("Codex disconnected.", code="runtime_disconnected", dispatched=False)

    class Reader:
        def __init__(self, **kwargs):
            self.alive = False
            state.reader = self

        def start(self):
            state.calls.append("reader_start")
            assert "scope_confirmed" in state.calls
            self.alive = True

        def is_alive(self):
            return self.alive

        def join(self, *, timeout):
            self.alive = False

    module = SimpleNamespace(LinuxScopeProcessOwner=Owner)
    monkeypatch.setitem(sys.modules, "screph_process.linux_scope", module)
    monkeypatch.setattr(rpc, "sys", SimpleNamespace(platform="linux"))
    monkeypatch.setattr(rpc, "LinuxRpcPipes", Pipes)
    monkeypatch.setattr(rpc, "threading", SimpleNamespace(
        Lock=threading.Lock, RLock=threading.RLock, Event=threading.Event,
        Thread=Reader, current_thread=threading.current_thread,
    ))
    monkeypatch.setattr(rpc.subprocess, "Popen", lambda *args, **kwargs: pytest.fail("RPC bypassed the scope owner"))
    state.create = lambda: rpc.CodexRpcClient(["selected-native-codex"], cwd=str(tmp_path),
                                             env={"CODEX_HOME": "isolated"}, server_requests=True)
    return state


def test_linux_scope_precedes_reader_and_first_rpc_without_root_poll(scope_case):
    client = scope_case.create()
    assert scope_case.calls.index("scope_confirmed") < scope_case.calls.index("reader_start")
    client.notify("initialized")
    assert client.running and scope_case.writes
    assert client.close()
    receipt = client.cleanup_receipt
    assert receipt.complete and receipt.containment == "linux_cgroup_v2_scope"
    assert receipt.process_tree_cleanup == "cgroup_empty"
    assert scope_case.calls.index("cgroup_empty") < scope_case.calls.index("helper_reap")
    assert scope_case.calls.index("helper_reap") < scope_case.calls.index("scope_release")


def test_no_strong_linux_owner_rejects_before_spawn(scope_case):
    scope_case.faults.add("preflight")
    with pytest.raises(CodexError) as failure:
        scope_case.create()
    assert failure.value.code == "runtime_containment_unavailable" and not failure.value.dispatched
    assert scope_case.calls == ["scope_preflight"]


@pytest.mark.parametrize("fault", ["ownership", "pipe_setup"])
def test_postspawn_linux_failure_keeps_owner_and_never_initializes(scope_case, fault):
    scope_case.faults.add(fault)
    client = scope_case.create()
    assert not client.running and scope_case.process is not None
    assert "reader_start" not in scope_case.calls
    responses = []
    with pytest.raises(CodexError) as failure:
        client.request("initialize", on_response=responses.append)
    assert failure.value.code == "runtime_ownership_unconfirmed" and not failure.value.dispatched
    assert responses == [None] and not scope_case.writes
    assert client.close() is (fault == "pipe_setup")
    if fault == "ownership":
        assert not client.cleanup_complete and "helper_reap" not in scope_case.calls


def test_scope_survivor_keeps_helper_unreaped_and_can_be_verified_later(scope_case):
    client = scope_case.create()
    scope_case.faults.add("survivor")
    assert client.close() is False
    assert "helper_reap" not in scope_case.calls
    assert not client.cleanup_receipt.leader_reaped
    assert "scope_cleanup_unconfirmed" in client.cleanup_receipt.issue_codes
    scope_case.faults.clear()
    assert client.close()
    assert "scope_cleanup_unconfirmed" in client.cleanup_receipt.issue_codes


def test_partial_linux_frame_stops_physical_connection_but_keeps_dispatch_unknown(scope_case):
    client = scope_case.create()
    scope_case.faults.add("partial_write")
    responses = []
    with pytest.raises(CodexError) as failure:
        client.request("initialize", on_response=responses.append)
    assert failure.value.code == "timeout" and failure.value.dispatched
    assert responses == [] and not client.running
    assert "cgroup_kill" in scope_case.calls
    assert client.close()


def test_failed_scope_finish_cannot_be_overridden_by_stale_release_fields(scope_case, monkeypatch):
    client = scope_case.create()
    scope_case.owner.released = scope_case.owner.leader_reaped = True
    monkeypatch.setattr(scope_case.owner, "finish", lambda **kwargs: False)
    assert client.close() is False
    assert not client.cleanup_complete


def test_broken_linux_stdin_stops_host_even_when_no_frame_was_dispatched(scope_case):
    client = scope_case.create()
    scope_case.faults.add("broken_stdin")
    responses = []
    with pytest.raises(CodexError) as failure:
        client.request("initialize", on_response=responses.append)
    assert failure.value.code == "runtime_disconnected" and not failure.value.dispatched
    assert responses == [None] and not client.running
    assert "cgroup_kill" in scope_case.calls
    assert client.close()


def test_scope_cleanup_exception_retains_owner_and_safe_historical_evidence(scope_case, monkeypatch):
    client = scope_case.create()
    finish = scope_case.owner.finish

    def fail(**kwargs):
        raise RuntimeError("private provider response must not enter the receipt")

    monkeypatch.setattr(scope_case.owner, "finish", fail)
    assert client.close() is False
    assert client.cleanup_receipt.issue_codes == ("scope_cleanup_failed",)
    assert not scope_case.owner.leader_reaped
    monkeypatch.setattr(scope_case.owner, "finish", finish)
    assert client.close()
    assert client.cleanup_receipt.issue_codes == ("scope_cleanup_failed",)


def test_proved_unactivated_gate_cleanup_can_release_failed_startup(scope_case, monkeypatch):
    scope_case.faults.add("ownership")
    client = scope_case.create()

    def finish(**kwargs):
        scope_case.owner.leader_reaped = scope_case.owner.released = True
        scope_case.owner.cleanup_status = "gate_stopped"
        return True

    monkeypatch.setattr(scope_case.owner, "finish", finish)
    assert client.close()
    assert client.cleanup_receipt.process_tree_cleanup == "gate_stopped"
    assert "target_activation" not in scope_case.calls and not scope_case.writes


@pytest.mark.skipif(
    sys.platform != "linux" or os.environ.get("SCREPH_TEST_LINUX_CGROUP") != "1",
    reason="native qualification requires Linux user systemd/cgroup-v2 and SCREPH_TEST_LINUX_CGROUP=1",
)
@pytest.mark.parametrize("crash", [False, True])
def test_native_scope_shutdown_and_crash_remove_descendant_in_new_session(tmp_path, crash):
    """Exercise a real child which escapes SID the same way a sandbox can."""
    program = tmp_path / "rpc_server.py"
    child_source = "import signal,time;signal.signal(signal.SIGTERM,signal.SIG_IGN);time.sleep(60)"
    program.write_text(
        "import json,os,subprocess,sys\n"
        f"child=subprocess.Popen([sys.executable,'-c',{child_source!r}],start_new_session=True,"
        "stdin=subprocess.DEVNULL,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)\n"
        "for line in sys.stdin:\n"
        " packet=json.loads(line)\n"
        " if packet.get('method')=='fixture/crash':os._exit(0)\n"
        " if 'id' in packet:print(json.dumps({'id':packet['id'],'result':{'child_pid':child.pid}}),flush=True)\n",
        encoding="utf-8",
    )
    client = rpc.CodexRpcClient([sys.executable, str(program)], cwd=str(tmp_path),
                               env=dict(os.environ), server_requests=True)
    child_descriptor = None
    try:
        result = client.request("initialize", timeout=5)
        child_descriptor = os.pidfd_open(result["child_pid"], 0)
        assert os.getsid(result["child_pid"]) == result["child_pid"]
        if crash:
            client.notify("fixture/crash")
            deadline = time.monotonic() + 5
            while client.running and time.monotonic() < deadline:
                time.sleep(.01)
            assert not client.running
        assert client.close(timeout=5)
        assert client.cleanup_receipt.process_tree_cleanup == "cgroup_empty"
        assert client.cleanup_receipt.containment == "linux_cgroup_v2_scope"
        import select
        assert select.select([child_descriptor], [], [], 0)[0] == [child_descriptor]
    finally:
        assert client.close(timeout=5), client.cleanup_receipt
        if child_descriptor is not None:
            try:
                signal.pidfd_send_signal(child_descriptor, signal.SIGKILL)
            except ProcessLookupError:
                pass
            os.close(child_descriptor)
