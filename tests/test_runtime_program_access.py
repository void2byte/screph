"""An autonomous worker, an observer and a revocable controller. Never open a device."""

import asyncio
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing, contextmanager
from dataclasses import replace
from functools import partial
import json
import sqlite3
import subprocess
import sys
from threading import Event

import pytest

from runtime.agent_hosts.program_access import ProgramAccessTools
from runtime.program.access import AccessError, ProgramAccess
from runtime.program.control import ProgramControl
from runtime.program.history import HistoryError, HistoryView, RunHistory
from runtime.program.commands import Decision
from runtime.program.session import Observation, ProgramSession
from tests.test_runtime_program import Camera, Counter, record


ACTIONS = ("pause", "advance", "resume", "stop")


@pytest.fixture
def worker(request):
    return partial(_worker, request)


def _worker(request, path, *, paused=False, history=None, session="session", observe=False, clock=lambda: 105):
    camera, counter = Camera(), None if observe else Counter()
    camera.packet = replace(camera.packet, frame_ref=replace(camera.packet.frame_ref, session_id=session))
    if history is None:
        history = RunHistory(path, run_id=path.stem, versions={"recipe": "v1"}, fields=("count",))
        request.addfinalizer(history.close)
    gate = ProgramControl(history.run_id, paused=paused)
    program = ProgramSession(run_id=history.run_id, session_id=session, source=camera, executor=counter,
                             history=history, control=gate, clock_ns=clock,
                             recognize=lambda p: Observation(p.frame_ref, {"count": 2, "private": "other"}))
    return gate, program, camera, counter


def request(state, command_id="cmd", **changes):
    args = {k: state[k] for k in ("run_id", "session_id", "attachment_id")}
    return {**args, "expected_revision": state["revision"], "command_id": command_id,
            "correlation_id": "task", **changes}


def at(gate, access, checkpoint):
    with gate._changed:
        assert gate._changed.wait_for(lambda: gate.state.checkpoint == checkpoint
                                      and gate.state.mode == "paused", timeout=5)
        return access.state()


@contextmanager
def running(gate, program):
    with ThreadPoolExecutor(max_workers=1) as pool:
        task = pool.submit(program.step, record, timeout=0)
        try:
            yield task
        finally:
            gate.stop()


def test_one_exact_pass_and_no_future_permission(tmp_path, worker):
    gate, program, camera, counter = worker(tmp_path / "r.db")
    with ProgramAccess(program, actions=ACTIONS) as access, ProgramAccess(program) as reader:
        assert access.state()["actions"] == list(ACTIONS)
        assert not reader.state()["actions"]
        assert access.request("pause", **request(access.state()))["status"] == "accepted"
        with running(gate, program) as task:
            capture = at(gate, access, "capture")
            assert capture["cursor"] == 1 and not camera.reads
            assert access.receipt("cmd", "task")["status"] == "applied"
            one = request(capture, "one")
            assert access.request("advance", **one)["status"] == "accepted"
            decision = at(gate, access, "decision")
            assert decision["cursor"] == 2 and camera.reads == 1 and not counter.calls
            assert access.request("advance", **one) == access.receipt("one", "task")
            assert access.receipt("one", "task")["status"] == "applied"
            with pytest.raises(AccessError, match="command_conflict"):
                access.request("resume", **one)
            with pytest.raises(AccessError, match="receipt_missing"):
                access.receipt("one", "other")
            assert access.request("advance", **request(capture, "late"))["reason"] == "stale_revision"
            assert access.request("advance", **request(decision, "two"))["status"] == "accepted"
            dispatch = at(gate, access, "dispatch")
            assert dispatch["cursor"] == 3 and not counter.calls and dispatch["effect_command_id"]
            assert reader.events()["events"][-1]["phase"] == "intent"
            access.request("resume", **request(dispatch, "last"))
            result = task.result(timeout=5)
            assert result.status == "completed" and len(counter.calls) == 1
            assert dispatch["effect_command_id"] == result.command_id != "last"
            assert access.receipt("last", "task")["status"] == "applied"
            assert reader.state()["status"] == result.status
            assert reader.state()["cursor"] == 4 == reader.events()["head"]
            assert gate.finish() and reader.state()["mode"] == "finished"
            assert access.request("stop", **request(access.state(), "ended"))["status"] == "rejected"


@pytest.mark.parametrize("field", ["run_id", "session_id", "attachment_id"])
def test_explicit_scope_and_reconnect(tmp_path, field, worker):
    gate, program, _, counter = worker(tmp_path / "r.db", paused=True)
    with running(gate, program) as task, ProgramAccess(program) as observer:
        old = ProgramAccess(program, actions=("resume",))
        state = at(gate, old, "capture")
        with pytest.raises(AccessError, match="controller_busy"):
            ProgramAccess(program, actions=("stop",))
        with pytest.raises(AccessError, match="action_denied"):
            observer.request("stop", **request(observer.state()))
        with pytest.raises(AccessError, match="assignment_changed"):
            old.request("resume", **request(state, **{field: "different"}))
        with pytest.raises(AccessError, match="action_denied"):
            old.request("advance", **request(state))
        old.close()
        with pytest.raises(AccessError, match="access_revoked"):
            old.request("resume", **request(state))
        with ProgramAccess(program, actions=("stop",)) as new:
            with pytest.raises(AccessError, match="assignment_changed"):
                new.request("stop", **request(state))
            assert new.request("stop", **request(new.state()))["reason"] == "admission_closed"
            assert task.result(timeout=5).reason == "operator_stopped"
            assert not counter.calls and observer.state()["mode"] == "stopped"


def test_revoke_unconsumed_resume_and_do_not_wake_on_disconnect(tmp_path, worker):
    gate, program, camera, _ = worker(tmp_path / "r.db", paused=True)
    with running(gate, program) as task:
        access = ProgramAccess(program, actions=("resume",))
        state = at(gate, access, "capture")
        with gate._changed:  # hold the worker until both operations have linearized
            access.request("resume", **request(state))
            access.close()
        with ProgramAccess(program) as observer:
            assert at(gate, observer, "capture")["revision"] > state["revision"]
        assert not camera.reads and not task.done()
        gate.stop()
        assert task.result(timeout=5).reason == "operator_stopped"


def test_two_independent_runs_and_a_lost_device_receipt(tmp_path, worker):
    a, first, left, one = worker(tmp_path / "A.db", paused=True)
    b, second, right, two = worker(tmp_path / "B.db", paused=True)
    two.answer = "lost"
    with (running(a, first) as f1, running(b, second) as f2,
          ProgramAccess(first, actions=ACTIONS) as x, ProgramAccess(second, actions=ACTIONS) as y):
        sa, sb = at(a, x, "capture"), at(b, y, "capture")
        with pytest.raises(AccessError, match="assignment_changed"):
            y.request("resume", **request(sa))
        x.request("stop", **request(sa))
        assert not f2.done() and not right.reads
        y.request("resume", **request(sb))
        assert f1.result(timeout=5).reason == "operator_stopped"
        sent = f2.result(timeout=5)
        assert sent.status == "unknown" and not one.calls and not left.reads
        assert y.state()["pending_command_id"] == sent.command_id
        y.request("stop", **request(y.state(), "stop"))
        assert second.reconcile().status == "completed" and len(two.calls) == 1
        assert second.step(record, timeout=0).reason == "operator_stopped" and right.reads == 1
        assert y.state()["pending_command_id"] is None
        assert [e["phase"] for e in y.step(sent.step_id)["events"]][-2:] == ["receipt", "reconcile"]


def test_slow_reader_and_pagination_restrict_sessions_in_one_run(tmp_path, worker):
    path = tmp_path / "shared.db"
    history = RunHistory(path, run_id="shared", versions={"recipe": "v1"})
    _, p, _, _ = worker(path, history=history, session="a", observe=True)
    _, q, _, _ = worker(path, history=history, session="b")
    with pytest.raises(HistoryError, match="session_already_bound"):
        worker(path, history=history, session="a")
    with history, ProgramAccess(p) as reader, closing(sqlite3.connect(path)) as slow:
        slow.execute("BEGIN")
        assert slow.execute("SELECT COUNT(*) FROM events").fetchone()[0] == 0
        other = q.step(record, timeout=0)
        own = p.step(lambda _: Decision("count_only"), timeout=0)
        assert slow.execute("SELECT COUNT(*) FROM events").fetchone()[0] == 0
        assert other.status == "completed" and own.status == "skipped"
        assert not reader.state()["operations"] and reader.state()["target_id"] is None
        with pytest.raises(HistoryError, match="step_missing"):
            reader.step(other.step_id)
        page = reader.events(limit=2)
        assert page["more"] and page["cursor"] == 6 and page["head"] == 7
        last = reader.events(after=page["cursor"])
        assert last["cursor"] == 7 and not last["more"]
        assert reader.events(after=7)["events"] == [] and reader.events(after=7)["cursor"] == 7
        assert page["events"] + last["events"] == reader.step(own.step_id)["events"]
        assert all(e["session_id"] == "a" for e in page["events"] + last["events"])
        assert "private" not in json.dumps(page)
        with pytest.raises(HistoryError, match="cursor_ahead"):
            reader.events(after=8)
        with pytest.raises(ValueError, match="invalid_page"):
            reader.events(after=True)


@pytest.mark.parametrize("seq", [2, 4])
def test_gap_including_lost_tail_is_reported(tmp_path, seq, worker):
    path = tmp_path / "r.db"
    _, program, _, _ = worker(path)
    with ProgramAccess(program) as reader:
        program.step(record, timeout=0)
        with closing(sqlite3.connect(path)) as db, db:
            db.execute("DELETE FROM events WHERE seq=?", (seq,))
        with pytest.raises(HistoryError, match="sequence_gap"):
            reader.events()


def test_revoking_during_read_releases_worker_and_discards_response(tmp_path, monkeypatch, worker):
    _, program, _, counter = worker(tmp_path / "r.db")
    started, release = Event(), Event()
    read = HistoryView.events

    def slow(*args, **kwargs):
        started.set()
        assert release.wait(5)
        return read(*args, **kwargs)

    monkeypatch.setattr(HistoryView, "events", slow)
    reader = ProgramAccess(program)
    with ThreadPoolExecutor(max_workers=2) as pool:
        job = pool.submit(reader.events)
        try:
            assert started.wait(5)
            assert pool.submit(program.step, record, timeout=0).result(timeout=3).status == "completed"
            reader.close()
        finally:
            release.set()
        with pytest.raises(AccessError, match="access_revoked"):
            job.result(timeout=3)
    assert len(counter.calls) == 1


@pytest.mark.parametrize("with_frame", [False, True])
def test_program_access_without_site_packages(tmp_path, with_frame):
    # Only the writer of actual pixels needs xxhash. Access and control stay stdlib-only.
    if with_frame:
        from pathlib import Path
        import shutil
        import xxhash
        shutil.copytree(Path(xxhash.__file__).parent, tmp_path / "xxhash")

    source = """
import sys
from pathlib import Path
from runtime.program.__main__ import _FixtureSource
from runtime.program.access import ProgramAccess
from runtime.program.control import ProgramControl
from runtime.program.history import RunHistory
from runtime.program.commands import Decision
from runtime.program.session import Observation, ProgramSession
sys.path.insert(0, str(Path(sys.argv[1]).parent))
with_frame = sys.argv[2] == 'yes'
camera = _FixtureSource()
if not with_frame:
    camera.read_next = lambda timeout: None
gate = ProgramControl('run')
history = RunHistory(Path(sys.argv[1]), run_id='run', versions={'recipe':'1'})
program = ProgramSession(run_id='run', session_id='fixture.session', source=camera,
                         recognize=lambda p: Observation(p.frame_ref, {}), control=gate, history=history)
program.step(lambda _: Decision('observed'), timeout=0)
with ProgramAccess(program) as reader:
    assert reader.state()['cursor'] == reader.events()['cursor'] == (3 if with_frame else 2)
    assert reader.state()['status'] == ('skipped' if with_frame else 'blocked')
history.close()
assert ('xxhash' in sys.modules) == with_frame
assert not {'PySide6', 'mcp', 'ai_agent', 'cv2', 'numpy'}.intersection(sys.modules)
"""
    subprocess.run([sys.executable, "-B", "-S", "-c", source, str(tmp_path / "r.db"),
                    "yes" if with_frame else "no"], check=True)


def test_authenticated_mcp_for_one_controller_and_an_independent_reader(tmp_path, worker):
    import httpx
    from mcp import ClientSession
    from mcp.client.streamable_http import streamable_http_client
    from runtime.agent_hosts.mcp_server import AuthenticatedLoopbackMcpServer

    gate, program, camera, counter = worker(tmp_path / "r.db", paused=True)
    access = ProgramAccess(program, actions=("advance", "stop"))
    tools = ProgramAccessTools(access)
    with running(gate, program) as task, ProgramAccess(program) as reader:
        at(gate, reader, "capture")
        read_only = ProgramAccessTools(reader)
        assert {tool.name for tool in read_only.catalog()} == {"program.state", "program.step", "program.events"}
        assert read_only.call("program.stop", request(reader.state())).is_error
        assert read_only.call("program.events", {"session_id": "different"}).is_error
        assert tools.call("program.state", {"path": "other"}).is_error
        with AuthenticatedLoopbackMcpServer(server_name="assigned-program", catalog=tools.catalog,
                                            call_tool=tools.call, close_callback=access.close) as server:
            config = server.config

            async def exercise():
                async with httpx.AsyncClient(headers=config["http_headers"], trust_env=False) as client:
                    async with streamable_http_client(config["url"], http_client=client) as (read, write):
                        async with ClientSession(read, write) as session:
                            await session.initialize()
                            names = {tool.name for tool in (await session.list_tools()).tools}
                            assert names == {"program.state", "program.events", "program.step", "program.receipt",
                                             "program.advance", "program.stop"}

                            async def call(name, **args):
                                result = await session.call_tool("program." + name, args)
                                assert not result.is_error
                                return json.loads(result.content[0].text)

                            state = await call("state")
                            args = request(state)
                            assert (await call("advance", **args))["status"] == "accepted"
                            at(gate, reader, "decision")
                            assert await call("advance", **args) == await call(
                                "receipt", command_id="cmd", correlation_id="task")
                            assert await call("events", after=1) == reader.events(after=1)
                            assert await call("step", step_id=state["step_id"]) == reader.step(state["step_id"])
                            assert (await call("stop", **request(await call("state"), "end")))["status"] == "applied"
            asyncio.run(exercise())
        assert tools.call("program.state", {}).is_error
        assert task.result(timeout=5).reason == "operator_stopped"
        assert reader.state()["mode"] == "stopped" and camera.reads == 1 and not counter.calls


def test_receipts_remain_replayable_after_many_requests(tmp_path, worker):
    gate, program, _, _ = worker(tmp_path / "r.db")
    with ProgramAccess(program, actions=ACTIONS) as access:
        for index in range(260):
            rejected = access.request("resume", **request(access.state(), f"request-{index}"))
            assert rejected["reason"] == "invalid_transition"
        previous = request(access.state())
        assert access.request("pause", **previous)["status"] == "accepted"
        assert access.request("stop", **request(access.state(), "final"))["status"] == "applied"
        assert access.request("pause", **previous)["status"] == "failed"
        assert gate.state.mode == "stopped"


def test_assignment_requires_audited_owner_and_distinct_session(tmp_path, worker):
    gate, program, _, _ = worker(tmp_path / "r.db")
    with pytest.raises(AccessError, match="audited_control_required"):
        ProgramAccess(HistoryView.open(tmp_path / "r.db"))
    with pytest.raises(AccessError, match="invalid_grant"):
        ProgramAccess(program, actions=("submit",))
    with pytest.raises(ValueError, match="already_bound"):
        ProgramSession(run_id="r", session_id="different", control=gate, source=Camera(),
                       recognize=lambda frame: Observation(frame.frame_ref, {}))
    with ProgramAccess(program, actions=ACTIONS) as access:
        state = access.state()
        assert access.request("resume", **request(state))["reason"] == "invalid_transition"
        for field, value in [("command_id", ""), ("expected_revision", True), ("correlation_id", " bad ")]:
            with pytest.raises(AccessError, match="invalid_request"):
                access.request("stop", **request(state, **{field: value}))
        assert access.state() == state
