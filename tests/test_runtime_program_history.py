"""One owner, durable inspection and a second process which cannot dispatch input."""

import asyncio
from dataclasses import replace
import json
import sqlite3
import subprocess
import sys

import pytest
from xxhash import xxh3_128_hexdigest

from runtime.program.history import HistoryError, HistoryView, RunHistory, compare_steps
from runtime.program.commands import Decision
from runtime.program.session import Observation, ProgramSession
from tests.test_runtime_program import Camera, Counter, record


def fixture(path, *, run="run", fields=(), clock=lambda: 105, value=2):
    camera, counter = Camera(), Counter()
    history = RunHistory(path, run_id=run, versions={"recipe": "v1"}, fields=fields)
    program = ProgramSession(
        run_id=run, session_id="session", source=camera, executor=counter, clock_ns=clock,
        history=history, context={"entry": "counter.inspect"},
        recognize=lambda packet: Observation(packet.frame_ref, {"count": value, "secret": "private value"},
                                             {"area": [0, 0, 2, 1], "text": "private text"}))
    return camera, counter, program, HistoryView.open(path)


def advance(camera, seq):
    ref = replace(camera.packet.frame_ref, sequence=seq, frame_id=f"image-{seq}", captured_at_ns=105 + seq)
    camera.packet = replace(camera.packet, frame_ref=ref)


def test_lost_receipt_then_two_checks_preserve_one_step_and_resolve_incident(tmp_path):
    clock = [105]
    path = tmp_path / "run.db"
    camera, counter, program, reader = fixture(path, fields=("area", "count"), clock=lambda: clock[0])
    counter.answer = "lost"
    sent = program.step(record, timeout=0, confirm=lambda o: o.frame.sequence == 3)
    assert reader.steps(incidents=True)["steps"][0]["issue"] == "command_unknown"
    assert program.reconcile().status == "completed"
    assert reader.steps(incidents=True)["steps"][0]["issue"] == "verification_missing"
    for seq, expected in ((2, "unconfirmed"), (3, "confirmed")):
        clock[0] = 106 + seq
        advance(camera, seq)
        checked = program.verify(timeout=0)
        assert checked.status == expected
        assert checked.command_id == sent.command_id
    assert len(counter.calls) == 1 and camera.reads == 3
    assert reader.steps(incidents=True)["steps"] == []
    page = reader.step(sent.step_id, limit=3)
    assert page["next_after"] == 3
    events = page["events"] + reader.step(sent.step_id, after=3)["events"]
    assert [row["phase"] for row in events] == [
        "begin", "observation", "intent", "receipt", "reconcile", "observation",
        "verification", "observation", "verification"]
    assert [e["data"]["status"] for e in events if "status" in e["data"]] == [
        "unknown", "completed", "unconfirmed", "confirmed"]
    assert all(row["step_id"] == sent.step_id for row in events)
    assert events[1]["data"]["frame"]["xxh3_128"] == xxh3_128_hexdigest(camera.packet.pixels)
    assert events[1]["data"]["request"] == {"area": [0, 0, 2, 1]}
    assert events[2]["data"]["arguments"] == {"count": 2}
    assert events[4]["data"]["completed_at_ns"] == 105
    assert b"private" not in path.read_bytes() and camera.packet.pixels not in path.read_bytes()
    with pytest.raises(FileExistsError):
        RunHistory(path, run_id="new", versions={"v": 2})


def test_default_payload_redaction_scope_and_standalone_read_after_exit(tmp_path):
    path = tmp_path / "run.db"
    _, counter, program, reader = fixture(path)
    sent = program.step(record, timeout=0)
    args = [sys.executable, "-B", "-S", "-m", "runtime.program", "history", "--file", str(path)]
    result = json.loads(subprocess.check_output([*args, "--step-id", sent.step_id]))
    assert result["ok"] and result["summary"]["command_id"] == sent.command_id
    assert result["events"][1]["data"]["values"] == result["events"][2]["data"]["arguments"] == {}
    assert result["events"][1]["data"]["request"] == {}
    assert len(counter.calls) == 1
    with pytest.raises(HistoryError, match="run_changed"):
        HistoryView(path, run_id="other").steps()
    with pytest.raises(HistoryError, match="step_missing"):
        reader.step("other")
    with pytest.raises(ValueError):
        reader.steps(limit=0)
    other = tmp_path / "absent"
    with pytest.raises(HistoryError):
        HistoryView.open(other)
    assert not other.exists()


def test_intent_visible_before_submit_and_incomplete_run_never_claims_completion(tmp_path):
    _, counter, program, reader = fixture(tmp_path / "run.db")

    def power_lost(command):
        step, = reader.steps(incidents=True)["steps"]
        assert step["issue"] == "receipt_missing" and step["command_id"] == command.command_id
        raise KeyboardInterrupt

    counter.submit = power_lost
    with pytest.raises(KeyboardInterrupt):
        program.step(record, timeout=0)
    with pytest.raises(RuntimeError, match="reconcile_required"):
        program.step(record, timeout=0)
    assert reader.steps()["steps"][0]["issue"] == "receipt_missing"


def test_failed_storage_stops_before_submit_and_cannot_restart_a_partial_history(tmp_path):
    path = tmp_path / "run.db"
    camera, counter, program, reader = fixture(path)
    with sqlite3.connect(path) as db:
        db.execute("CREATE TRIGGER stop BEFORE INSERT ON events WHEN NEW.phase='intent' "
                   "BEGIN SELECT RAISE(FAIL,'disk'); END")
    with pytest.raises(HistoryError, match="write_failed"):
        program.step(record, timeout=0)
    with pytest.raises(HistoryError, match="writer_stopped"):
        program.step(record, timeout=0)
    assert camera.reads == 1 and not counter.calls
    assert reader.steps(incidents=True)["steps"][0]["issue"] == "observation_incomplete"


def test_slow_recognition_and_history_do_not_expire_the_frame(tmp_path):
    ticks = iter([10**12, 10**13, 10**14])
    _, counter, program, reader = fixture(tmp_path / "run.db", clock=lambda: next(ticks))
    sent = program.step(record, timeout=0)
    assert sent.status == "completed" and len(counter.calls) == 1
    assert "expires_at_ns" not in str(reader.step(sent.step_id))


def test_compare_pinpoints_changed_values_in_same_pixels_and_detects_a_gap(tmp_path):
    path = tmp_path / "original.db"
    _, _, program, original = fixture(path, fields=("count",))
    _, _, other, candidate = fixture(tmp_path / "test.db", run="candidate", fields=("count",), value=3)
    first, second = program.step(record, timeout=0), other.step(record, timeout=0)
    diff = compare_steps(original, first.step_id, candidate, second.step_id)
    assert diff["first_difference"] == {"index": 1, "field": "values", "original_seq": 2, "candidate_seq": 2}
    with sqlite3.connect(path) as db:
        db.execute("DELETE FROM events WHERE seq=2")
    with pytest.raises(HistoryError, match="sequence_gap"):
        original.steps()


def test_observation_only_does_not_need_an_executor_and_failures_have_no_private_text(tmp_path):
    camera = Camera()
    history = RunHistory(tmp_path / "camera.db", run_id="inspection", versions={"cv": "1"})
    def recognize(packet):
        if packet.frame_ref.sequence == 2:
            raise ValueError("private camera address")
        return Observation(packet.frame_ref, {})
    session = ProgramSession(run_id="inspection", session_id="session", source=camera, history=history,
                             recognize=recognize)
    ok = session.step(lambda obs: Decision("count_only"), timeout=0)
    advance(camera, 2)
    problem = session.step(record, timeout=0)
    reader = HistoryView.open(history.path)
    page = reader.steps(limit=1)
    assert page["steps"][0]["step_id"] == ok.step_id
    assert reader.steps(after=page["next_after"])["steps"][0]["step_id"] == problem.step_id
    assert reader.steps(incidents=True)["steps"][0]["issue"] == "recognition_error"
    assert "private" not in json.dumps(reader.step(problem.step_id))


def test_mcp_and_cli_agree_without_device_or_file_selection(tmp_path):
    import httpx
    from mcp import ClientSession
    from mcp.client.streamable_http import streamable_http_client
    from runtime.agent_hosts.mcp_server import AuthenticatedLoopbackMcpServer
    from runtime.agent_hosts.program_history import ProgramHistoryTools

    path = tmp_path / "run.db"
    _, counter, program, reader = fixture(path)
    counter.answer = "lost"
    sent = program.step(record, timeout=0)
    cli = json.loads(subprocess.check_output([sys.executable, "-B", "-S", "-m", "runtime.program",
                                            "history", "--file", str(path), "--incidents"]))
    tools = ProgramHistoryTools(reader)
    assert [s.name for s in tools.catalog()] == ["program.steps", "program.step", "program.events"]
    events = json.loads(subprocess.check_output([sys.executable, "-B", "-S", "-m", "runtime.program",
                                                "history", "--file", str(path), "--events", "--after", "1"]))
    assert tools.call("program.compare", {}).is_error
    _, _, second, replay = fixture(tmp_path / "replay.db", run="recording")
    sample = second.step(record, timeout=0)
    tools = ProgramHistoryTools(reader, candidate=reader, replay=lambda view, step_id: (replay, sample.step_id))
    with AuthenticatedLoopbackMcpServer(server_name="program-test", catalog=tools.catalog,
                                        call_tool=tools.call) as server:
        config = server.config
        async def exercise():
            async with httpx.AsyncClient(headers=config["http_headers"], trust_env=False) as client:
                async with streamable_http_client(config["url"], http_client=client) as (read, write):
                    async with ClientSession(read, write) as session:
                        await session.initialize()
                        result = await session.call_tool("program.steps", {"incidents": True})
                        assert json.loads(result.content[0].text)["steps"] == cli["steps"]
                        result = await session.call_tool("program.step", {"step_id": sent.step_id})
                        assert json.loads(result.content[0].text)["summary"]["command_id"] == sent.command_id
                        result = await session.call_tool("program.events", {"after": 1})
                        assert dict(ok=True, **json.loads(result.content[0].text)) == events
                        result = await session.call_tool("program.compare", {"step_id": sent.step_id,
                                                                          "candidate_step_id": sent.step_id})
                        assert json.loads(result.content[0].text)["same_behavior"]
                        result = await session.call_tool("program.replay", {"step_id": sent.step_id})
                        assert json.loads(result.content[0].text)["candidate_run_id"] == "recording"
                        assert (await session.call_tool("program.replay", {"step_id": sent.step_id,
                                                                         "live": True})).is_error
                        assert (await session.call_tool("program.steps", {"path": "other"})).is_error
        asyncio.run(exercise())
    assert len(counter.calls) == 1


def test_frames_and_commands_are_recorded_from_two_threads(tmp_path):
    """A frame read during input is recorded beside its command. Neither may end the audited run."""
    from concurrent.futures import ThreadPoolExecutor

    history = RunHistory(tmp_path / "run.db", run_id="run", versions={"io": 1})
    with ThreadPoolExecutor(4) as pool:
        rows = list(pool.map(lambda n: history.append(f"step-{n}", "session", "observation", status="observed"),
                             range(40)))
    assert sorted(rows) == list(range(min(rows), min(rows) + 40))
