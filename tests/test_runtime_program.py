"""Local adapters, one command per decision and one mailbox record per incident."""
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
import json
from pathlib import Path
import subprocess
import sys

import pytest

from runtime.inspection import FrameReference
from runtime.sources import CoordinateSpace, SourceFrame, SourceGap, SourceSpec
from runtime.program.notices import FileMailbox, Notice, report
from runtime.program.commands import Decision, Receipt, Target
from runtime.program.session import Observation, ProgramSession
from runtime.program.testing import RecordingExecutor


class Camera:
    spec = SourceSpec("station-A", "current_image", "source", "1", CoordinateSpace("pixels", "v1", 2, 1))

    def __init__(self):
        ref = FrameReference("session", "station-A", "frame-1", 1, "v1", captured_at_ns=100)
        self.packet = SourceFrame(ref, 2, 1, 8, "bgra8", b"12345678")
        self.reads = 0

    def read_next(self, timeout):
        self.reads += 1
        return self.packet


class Counter:
    target = Target("counter", "one", ("record",))

    def __init__(self):
        self.calls = []
        self.answer = "completed"

    def describe(self):
        return self.target

    def submit(self, command):
        self.calls.append(command)
        if self.answer == "lost":
            raise TimeoutError("private endpoint")
        return Receipt(command.command_id, command.target, self.answer)

    def status(self, command_id):
        return Receipt(command_id, self.target, "completed")


def session(camera, counter=None, *, vision=None, clock=lambda: 105):
    recognize = vision or (lambda frame: Observation(frame.frame_ref, {"count": 2}))
    return ProgramSession(run_id="run", session_id="session", source=camera, executor=counter,
                          recognize=recognize, clock_ns=clock)


def record(obs):
    return Decision("read_count", "record", obs.values)


def test_read_only_and_custom_executor_share_the_same_source_contract():
    camera = Camera()
    observer = session(camera)
    assert observer.describe()["operations"] == [] and not camera.reads
    result = observer.step(lambda obs: Decision("counted"), timeout=0)
    assert result.status == "skipped" and result.frame == camera.packet.frame_ref
    assert session(camera).step(record, timeout=0).reason == "operation_unavailable"
    counter = Counter()
    program = session(camera, counter)
    assert program.describe()["operations"] == ["record"]
    done = program.step(record, timeout=0)
    cmd, = counter.calls
    assert done.status == "completed" and done.command_id == cmd.command_id
    assert cmd.frame == camera.packet.frame_ref and cmd.step_id == done.step_id
    assert not hasattr(cmd, "expires_at_ns") and cmd.decision.arguments == {"count": 2}
    assert program.step(record, timeout=0).reason == "frame_repeated"
    assert len(counter.calls) == 1


@pytest.mark.parametrize("change", [
    {"session_id": "other"}, {"source_id": "other"}, {"coordinate_space_revision": "new"},
    {"captured_at_ns": None}, {"captured_at_ns": 106},
])
def test_future_foreign_or_unclocked_frame_cannot_authorize_an_effect(change):
    camera, counter = Camera(), Counter()
    camera.packet = replace(camera.packet, frame_ref=replace(camera.packet.frame_ref, **change))
    outcome = session(camera, counter).step(record, timeout=0)
    assert outcome.status == "blocked" and not counter.calls
    assert json.loads(outcome.incident().body)["code"] == outcome.reason


def test_source_and_recognition_failures_do_not_reach_decision_or_target():
    camera, counter = Camera(), Counter()
    for packet, expected in [(None, "no_frame"), (SourceGap("session", "station-A", 2,
                           "lost", "input gap"), "source_gap")]:
        camera.packet = packet
        assert session(camera, counter).step(record, timeout=0).reason == expected
    camera = Camera()
    bad = session(camera, counter, vision=lambda f: Observation(replace(f.frame_ref, frame_id="other"), {}))
    assert bad.step(record, timeout=0).reason == "observation_mismatch"
    error = session(camera, counter, vision=lambda f: Observation(f.frame_ref, {"raw": f.pixels}))
    assert error.step(record, timeout=0).reason == "recognition_error"
    assert not counter.calls


def test_explicit_observation_refusal_has_one_public_reason_and_no_effect():
    from runtime.program.session import ObservationRefused

    for code, expected in (("client.changed", "client.changed"), ("private path/123", "recognition_error")):
        camera, counter = Camera(), Counter()

        def refused(_):
            raise ObservationRefused(code) from RuntimeError("private details")

        step = session(camera, counter, vision=refused).step(record, timeout=0)
        assert (step.status, step.reason) == ("blocked", expected) and not counter.calls
        notice = step.incident()
        assert "private" not in notice.body and json.loads(notice.body)["code"] == expected


def test_program_rechecks_owner_after_decision_and_rejects_unlisted_operations():
    camera, counter = Camera(), Counter()
    program = session(camera, counter)
    def change_target(obs):
        counter.target = replace(counter.target, generation="two")
        return record(obs)
    assert program.step(change_target, timeout=0).reason == "target_changed"
    denied = session(camera, counter).step(lambda obs: Decision("test", "unlisted"), timeout=0)
    assert denied.reason == "operation_unavailable" and not counter.calls


@pytest.mark.parametrize("answer", ["lost", "accepted", "unknown", "malformed"])
def test_one_unresolved_command_blocks_resubmission_until_matching_owner_receipt(answer):
    camera, counter = Camera(), Counter()
    counter.answer = answer
    program = session(camera, counter)
    result = program.step(record, timeout=0)
    assert result.status == ("accepted" if answer == "accepted" else "unknown")
    assert result.reason == ("read_count" if answer == "accepted" else "execution.uncertain")
    assert program.describe()["pending_command_id"] == result.command_id
    with pytest.raises(RuntimeError, match="reconcile_required"):
        program.step(record, timeout=0)
    original = counter.target
    counter.target = replace(original, generation="unrelated")
    unknown = program.reconcile()
    assert (unknown.status, unknown.reason) == ("unknown", "execution.uncertain")
    counter.target = original
    assert program.reconcile().status == "completed"
    assert program.describe()["pending_command_id"] is None
    assert len(counter.calls) == camera.reads == 1
    with pytest.raises(RuntimeError, match="no_pending_command"):
        program.reconcile()


def test_offline_recorder_checks_binding_and_retains_only_the_original_command():
    executor = RecordingExecutor(operations=("record",))
    assert executor.status("absent").status == "unknown"
    result = session(Camera(), executor).step(record, timeout=0)
    command, = executor.commands
    assert result.status == executor.submit(command).status == "completed"
    other = replace(command.target, generation="other")
    assert executor.submit(replace(command, command_id="other", target=other)).status == "rejected"
    with pytest.raises(ValueError, match="command_id_conflict"):
        executor.submit(replace(command, step_id="other"))
    assert executor.commands == (command,)


def advance(camera, **changes):
    ref = camera.packet.frame_ref
    fields = dict(sequence=ref.sequence + 1, frame_id=f"frame-{ref.sequence + 1}", captured_at_ns=106)
    camera.packet = replace(camera.packet, frame_ref=replace(ref, **(fields | changes)))


@pytest.mark.parametrize("reply", ["completed", "lost", "accepted"])
def test_one_command_can_wait_for_several_observations_including_after_reconciliation(reply):
    camera, counter = Camera(), Counter()
    counter.answer = reply
    now = 105
    program = session(camera, counter, clock=lambda: now)
    sent = program.step(record, timeout=0, confirm=lambda obs: obs.frame.sequence == 3)
    if reply != "completed":
        with pytest.raises(RuntimeError, match="no_verification_pending"):
            program.verify(timeout=0)
        assert program.reconcile().status == "completed"
    assert program.describe()["verification_command_id"] == sent.command_id
    now = 108
    advance(camera)
    first = program.verify(timeout=0)
    assert first.status == "unconfirmed"
    assert json.loads(first.incident().body)["command_id"] == sent.command_id
    with pytest.raises(RuntimeError, match="verification_required"):
        program.step(record, timeout=0)
    advance(camera, captured_at_ns=107)
    final = program.verify(timeout=0)
    assert final.status == "confirmed" and final.frame == camera.packet.frame_ref
    assert final.step_id == sent.step_id and final.command_id == sent.command_id
    assert program.describe()["verification_command_id"] is None
    assert len(counter.calls) == 1 and camera.reads == 3
    with pytest.raises(RuntimeError, match="no_verification_pending"):
        program.verify(timeout=0)


@pytest.mark.parametrize(("changes", "code"), [
    ({"frame_id": "frame-1"}, "frame_repeated"), ({"sequence": 1}, "frame_repeated"),
    ({"captured_at_ns": 105}, "frame_before_completion"), ({"captured_at_ns": None}, "frame_before_completion"),
    ({"captured_at_ns": 121}, "frame_clock_changed"),
    ({"source_id": "other"}, "source_changed"), ({"session_id": "other"}, "source_changed"),
])
def test_wrong_evidence_never_unlocks_another_command(changes, code):
    camera, counter = Camera(), Counter()
    now = 105
    program = session(camera, counter, clock=lambda: now)
    sent = program.step(record, timeout=0, confirm=lambda obs: pytest.fail("invalid frame reached check"))
    now = 120
    advance(camera, **changes)
    blocked = program.verify(timeout=0)
    assert blocked.status == "blocked" and blocked.reason == code and blocked.command_id == sent.command_id
    assert program.describe()["verification_command_id"] == sent.command_id
    assert len(counter.calls) == 1


def test_verification_rechecks_binding_and_never_treats_a_decision_as_a_bool():
    camera, counter = Camera(), Counter()
    now = 105
    program = session(camera, counter, clock=lambda: now)
    program.step(record, timeout=0, confirm=record)
    now = 107
    advance(camera)
    assert program.verify(timeout=0).reason == "confirmation_error"
    advance(camera)
    assert program.verify(timeout=0).reason == "frame_not_later"
    advance(camera, captured_at_ns=107)
    counter.target = replace(counter.target, generation="other")
    assert program.verify(timeout=0).reason == "target_changed"
    assert len(counter.calls) == 1


def test_skip_or_rejection_never_arms_verification():
    camera, counter = Camera(), Counter()
    program = session(camera, counter)
    assert program.step(lambda obs: Decision("done"), timeout=0, confirm=bool).status == "skipped"
    counter.answer = "rejected"
    advance(camera, captured_at_ns=104)
    assert program.step(record, timeout=0, confirm=bool).status == "rejected"
    with pytest.raises(RuntimeError, match="no_verification_pending"):
        program.verify(timeout=0)


def test_mailbox_route_is_bound_before_post_and_survives_concurrent_replay(tmp_path):
    notice = Notice("run-1/frame/failed", "Ошибка", "Диагностика", "request")
    def post(_):
        return report(FileMailbox(tmp_path, "program", "quality"), notice)
    with ThreadPoolExecutor(max_workers=4) as pool:
        replies = list(pool.map(post, range(16)))
    assert len(set(replies)) == 1 and replies[0].status == "queued"
    path, = (tmp_path / "messages").iterdir()
    original = path.read_bytes()
    route = FileMailbox(tmp_path, "program", "quality")
    assert route.status(notice.event_id) == "queued"
    bad = report(route, replace(notice, body="different"))
    assert bad.status == "failed" and bad.error == "NoticeConflict"
    assert path.read_bytes() == original
    other = FileMailbox(tmp_path, "program", "maintenance")
    assert other.status(notice.event_id) == "missing"
    assert report(other, notice).message_id != replies[0].message_id
    with pytest.raises(ValueError):
        FileMailbox(tmp_path, "program", "../other")


def test_notice_failure_does_not_change_command_outcome_or_expose_private_details(tmp_path, monkeypatch):
    camera, counter = Camera(), Counter()
    counter.answer = "lost"
    program = session(camera, counter)
    outcome = program.step(record, timeout=0)
    incident = outcome.incident()
    def unavailable(*args):
        raise OSError("private endpoint")
    monkeypatch.setattr("runtime.program.notices.os.link", unavailable)
    receipt = report(FileMailbox(tmp_path, "program", "agent"), incident)
    assert receipt.status == "failed" and "private" not in repr((receipt, incident))
    assert not list((tmp_path / "messages").iterdir())
    assert program.reconcile().status == "completed" and len(counter.calls) == 1


def test_agent_self_check_needs_no_installed_packages():
    result = subprocess.run([sys.executable, "-B", "-S", "-m", "runtime.program", "self-test"],
                            cwd=Path(__file__).resolve().parents[1], check=True, capture_output=True)
    evidence = json.loads(result.stdout)
    assert evidence["ok"] and not evidence["real_device"] and evidence["mailbox_records"] == 1
    assert evidence["verification"] == "confirmed"


def test_agent_can_read_and_explicitly_acknowledge_only_its_own_incident(tmp_path, capsys):
    from runtime.program.__main__ import main
    own = FileMailbox(tmp_path, "program", "quality")
    other = FileMailbox(tmp_path, "program", "maintenance")
    event = Notice("same-event", "Error", "Diagnostic data")
    first, second = report(own, event), report(other, event)
    args = ["--root", str(tmp_path), "--sender", own.sender, "--recipient", own.recipient]
    assert main(["inbox", *args]) == 0
    message, = json.loads(capsys.readouterr().out)["events"]
    assert message["message_id"] == first.message_id and message["body"] == event.body
    assert own.status(event.event_id) == "queued"
    with pytest.raises(ValueError, match="receipt_mismatch"):
        own.acknowledge(event.event_id, second.message_id)
    assert main(["ack", *args, "--event-id", event.event_id, "--message-id", first.message_id]) == 0
    assert json.loads(capsys.readouterr().out)["status"] == "acknowledged"
    assert own.pending() == [] and other.status(event.event_id) == "queued"
    assert report(own, event) == first and own.pending() == []
    with pytest.raises(ValueError, match="invalid_limit"):
        own.pending(limit=0)


@pytest.mark.parametrize("interrupt", ["stop", "stale", "order", "watch-stop", "none"])
def test_observation_stages_share_one_capture_boundary_and_stop(tmp_path, interrupt, request):
    from runtime.host_capture.protocol import Binding
    from runtime.host_execution.application import WindowRun
    from runtime.host_execution.protocol import Refused
    from runtime.program.history import HistoryView
    from runtime.program.observations import ObservationSequence, ObservationStage
    from runtime.program.placement import Placement

    placement = Placement.from_document(dict(application=dict(placement="server", node="host"),
        capture=dict(node="client", source="assigned-window"), recognition=dict(mode="embedded")), local_node="host")
    run = WindowRun(tmp_path, placement, scenario="check", scope="sequence")
    camera = Camera()
    camera.binding = Binding("client", "assigned-window", "session", "a" * 32, "window", "1", "v1",
                             0, 0, 2, 1, "monotonic", "local", "raw")
    camera.run_id, camera.session_id = run.run_id, "session"
    camera.spec = camera.binding.spec()
    ref = replace(camera.packet.frame_ref, source_id=camera.spec.source_id,
                  metadata=dict(node="client", clock="monotonic", timestamp_origin="local"))
    camera.packet = replace(camera.packet, frame_ref=ref)
    calls = []

    def read(packet):
        calls.append(packet.frame_ref.frame_id)
        return Observation(packet.frame_ref, {"count": 1, "label": "local-only"})

    stages = (ObservationStage("count", read, ("count",)), ObservationStage("label", read, ("label",)))
    path = run.directory / "history.sqlite3"
    sequence = ObservationSequence(placement, camera, stages=stages, history_path=path, versions={"demo": "1"},
                                   context={}, checkpoint=run.checkpoint)
    request.addfinalizer(sequence.close)
    assert sequence.sample(1, timeout=1).reason == "observed"
    later = replace(ref, sequence=2, frame_id="frame-2", captured_at_ns=100 if interrupt == "stale" else 101)
    camera.packet = replace(camera.packet, frame_ref=later)
    if interrupt == "watch-stop":
        series = sequence.watch(2, seconds=30, interval=1, timeout=1, after=ref)
        assert next(series).frame == later
        with pytest.raises(RuntimeError, match="observation.busy"):
            sequence.sample(2, timeout=1)
        run.stop.touch()
        with pytest.raises(Refused, match="execution.stopped"):
            next(series)
        run.stop.unlink()
        with pytest.raises(RuntimeError, match="observation.blocked"):
            sequence.sample(2, timeout=1)
        assert calls == ["frame-1", "frame-2"] and camera.reads == 2
        return
    if interrupt == "stop":
        run.stop.touch()
        with pytest.raises(Refused, match="execution.stopped"):
            sequence.sample(2, timeout=1)
    elif interrupt == "order":
        with pytest.raises(ValueError, match="invalid_order"):
            sequence.sample(3, timeout=1)
    elif interrupt == "stale":
        stale = sequence.sample(2, timeout=1)
        assert (stale.status, stale.reason) == ("blocked", "frame_not_later")
    else:
        assert sequence.sample(2, timeout=1).reason == "observed"
        events = HistoryView.open(path).events()["events"]
        assert [e["data"]["values"] for e in events if e["phase"] == "observation"] == [
            {"count": 1}, {"label": "local-only"}]
        return
    with pytest.raises(RuntimeError, match="observation.blocked"):
        sequence.sample(2, timeout=1)
    assert calls == ["frame-1"] and camera.reads == (2 if interrupt == "stale" else 1)


@pytest.mark.parametrize("changed", ["node", "clock", "timestamp_origin"])
def test_first_assigned_frame_must_use_the_bound_source_clock(changed):
    camera = Camera()
    capture = dict(node="client", clock="sensor", timestamp_origin="camera")
    camera.spec = replace(camera.spec, details=dict(capture=capture))
    ref = replace(camera.packet.frame_ref, metadata=dict(capture, **{changed: "host"}))
    camera.packet = replace(camera.packet, frame_ref=ref)
    calls = []
    step = session(camera, vision=calls.append).step(lambda _: Decision("read"), timeout=1)
    assert (step.status, step.reason) == ("blocked", "frame_clock_changed")
    assert calls == []


def test_step_after_uses_the_previous_source_frame_not_host_time():
    camera = Camera()
    program = session(camera)
    first = program.step(lambda _: Decision("read"), timeout=1).frame
    assert first.captured_at_ns == 100
    for invalid in (100, replace(first, session_id="other"), replace(first, captured_at_ns=99)):
        with pytest.raises(ValueError, match="invalid_frame_boundary"):
            program.step(lambda _: Decision("read"), timeout=1, after=invalid)
    assert camera.reads == 1
    advance(camera, captured_at_ns=110)
    second = program.step(lambda _: Decision("read"), timeout=1, after=first)
    assert second.reason == "read" and second.frame.captured_at_ns == 110
    with pytest.raises(ValueError, match="invalid_frame_boundary"):
        program.step(lambda _: Decision("read"), timeout=1, after=first)
    advance(camera, captured_at_ns=120, metadata={"clock": "different"})
    assert program.step(lambda _: Decision("read"), timeout=1, after=second.frame).reason == "frame_clock_changed"


def test_frame_view_borrows_pixels_without_padding_or_alpha_and_keeps_source_identity():
    import numpy as np
    from runtime.program.frames import FrameView
    from runtime.sources import frame_checksum

    camera = Camera()
    raw = b"abc0def1--ghi2jkl3--"
    frame = FrameView(replace(camera.packet, height=2, stride=10, pixels=raw))
    assert np.shares_memory(frame.image, np.frombuffer(raw, np.uint8))
    assert frame.image.tobytes() == b"abcdefghijkl"
    assert frame.evidence()["xxh3_128"] == frame.packet.pixel_checksum == frame_checksum(raw)
    assert frame.evidence()["xxh3_128"] != frame_checksum(frame.image.tobytes())
    with pytest.raises(ValueError):
        frame.image.setflags(write=True)
    assert frame.evidence()["frame_id"] == frame.frame_ref.frame_id
    with pytest.raises(ValueError, match="invalid_bgr_layout"):
        FrameView(replace(camera.packet, pixel_format="rgb8"))


def test_frame_view_rechecks_its_owner_even_after_caching_the_checksum():
    from runtime.program.frames import FrameInvalidated, FrameView
    from runtime.sources import SourceContractError
    from runtime.sources.contracts import pixel_owner_valid

    class Buffer(bytes):
        valid = True

    pixel_owner_valid.register(Buffer, lambda owner: owner.valid)
    camera = Camera()
    owner = Buffer(camera.packet.pixels)
    packet = replace(camera.packet, pixels=memoryview(owner))
    view = FrameView(packet)
    assert packet.pixels_valid and view.evidence()["xxh3_128"] == packet.pixel_checksum
    owner.valid = False
    assert not packet.pixels_valid
    with pytest.raises(SourceContractError):
        replace(packet)
    with pytest.raises(FrameInvalidated):
        FrameView(packet)
    with pytest.raises(FrameInvalidated):
        _ = view.image
    with pytest.raises(FrameInvalidated):
        view.evidence()
    assert camera.packet.pixels_valid


def test_frame_markup_trace_exposes_only_the_current_readers_requests():
    from runtime.program.markup import FrameMarkupTrace

    declared = [{"id": name, "private": "omit"} for name in ("title", "area", "row", "unused")]
    trace = FrameMarkupTrace(declared, width=100, height=50)
    trace.record("title")
    trace.record("area", (-1, 10, 81, 60))
    trace.record("area", (0, 10, 80, 40))
    trace.record("row", (1, 3, 10, 5))
    trace.record("row", (2, 4, 10, 5))
    trace.record("row", (1, 3, 10, 5))
    with pytest.raises(ValueError, match="undeclared_element"):
        trace.record("from another reader")
    with pytest.raises(ValueError, match="invalid_region"):
        trace.record("unused", (0, 0, True, 9))
    assert trace.request() == {"element_ids": ["title", "area", "row"], "regions": {"area": [0, 10, 80, 40]}}
    other = FrameMarkupTrace(declared, width=100, height=50)
    assert other.request() == {"element_ids": [], "regions": {}}
