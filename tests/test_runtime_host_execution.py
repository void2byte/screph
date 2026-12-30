"""All tests are headless. No window, SSH connection, OS input or game state."""

from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict, replace
import subprocess
import sys
from threading import Event
from time import perf_counter_ns

import pytest

from runtime.host_execution.drag import DRAG, areas
from runtime.host_execution.ledger import Ledger
from runtime.host_execution.liveness import ControlLoss, InterlockedDevice, StopReport, Watchdog
from runtime.host_execution.owner import ConditionDevice, ExecutionNode
from runtime.host_execution.protocol import Interrupted, Refused, intent, invoke
from runtime.host_execution.testing import LocalLane, RecordingDrag, connect
from runtime.program.commands import Command, Decision
from runtime.program.history import HistoryView, RunHistory
from runtime.program.session import Observation, ProgramSession
from tests.test_runtime_host_capture import Tape, endpoint


def node(tmp_path, *, tape=None, device=None, **options):
    tape = tape or Tape()
    device = device or RecordingDrag()
    return ExecutionNode(tmp_path, resource=device.resource, open_pair=lambda _: (endpoint(tape), device),
                         run="run", release="project.1",
                         clock_ns=lambda: tape.frames * 100 + 5, **options)


def session(link, *, history=None):
    return ProgramSession(run_id="run", session_id=link.session_id, source=link, history=history,
                          recognize=lambda packet: Observation(packet.frame_ref, dict(pixel=packet.pixels[0])),
                          executor=link.executor, clock_ns=lambda: pytest.fail("The host clock is unrelated to the node"))


def drag(_observation):
    return Decision("move", DRAG, dict(start=(0, 0, 1, 1), end=(1, 1, 1, 1)))


def issue(link):
    frame = link.read_next(1).frame_ref
    return Command("run", "step", "cmd", link.executor.describe(), frame, drag(None))


@pytest.mark.parametrize("lost", [False, True])
def test_one_command_has_one_return_and_fresh_visual_settlement(tmp_path, lost):
    endpoint_ = node(tmp_path)
    history = RunHistory(tmp_path / "run.db", run_id="run", versions={"markup": "v1"}, fields=("transfer",))
    with history, connect(endpoint_, lose_receipt=lost) as link:
        program = session(link, history=history)
        with pytest.raises(ValueError, match="confirmation_required"):
            program.step(drag, timeout=1)
        result = program.step(drag, timeout=1, confirm=lambda after: after.values["pixel"] == 1)
        command_id = result.command_id
        assert result.operation == DRAG
        if lost:
            assert result.status == "unknown"
            with pytest.raises(RuntimeError, match="reconcile_required"):
                program.step(drag, timeout=1, confirm=bool)
            result = program.reconcile()
        assert result.status == "completed" and result.command_id == command_id
        assert result.evidence.release == "confirmed" and result.evidence.boundary_ns == 105
        assert not Ledger.inspect(tmp_path, endpoint_.device.resource, command_id)["settled"]
        with pytest.raises(RuntimeError, match="verification_required"):
            program.step(drag, timeout=1, confirm=bool)
        checked = program.verify(timeout=1)
        assert checked.status == "confirmed" and checked.command_id == command_id
        assert checked.operation == result.operation == DRAG
        assert checked.frame.captured_at_ns > result.evidence.boundary_ns
        assert Ledger.inspect(tmp_path, endpoint_.device.resource, command_id)["settled"]
        events = HistoryView.open(history.path).events()["events"]
        assert sum(e["phase"] == "intent" for e in events) == 1
        assert events[-3]["data"]["execution"]["boundary_ns"] == 105
        assert events[-2]["data"]["frame"]["captured_at_ns"] == 200
        assert endpoint_.device.calls == [((-1200, 100, 1, 1), (-1199, 101, 1, 1))]
        assert link.frames.spec.details["observation_only"]
    assert link.cleanup_complete and link.executor.revoked
    with connect(node(tmp_path)) as new:
        assert new.executor.describe() != link.executor.describe()


class CheckedDevice(RecordingDrag, ConditionDevice):
    conditions = (DRAG,)
    satisfied = False

    def condition(self, operation, binding):
        assert operation == DRAG
        return self.satisfied


def test_device_can_restrict_conditions_to_a_subset_of_its_operations(tmp_path):
    class MixedDevice(CheckedDevice):
        operations = (DRAG, "readout")

    with connect(node(tmp_path, device=MixedDevice())) as link:
        assert link.executor.grant.conditions == (DRAG,)
        with pytest.raises(Refused, match="condition_denied"):
            link.executor.condition("readout", link.read_next(1).frame_ref)


def test_resource_condition_is_bound_to_the_frame_and_rechecked_at_settlement(tmp_path):
    device = CheckedDevice()
    owner = node(tmp_path, device=device)
    with connect(owner) as link:
        executor = link.executor
        command = issue(link)
        assert executor.grant.conditions == (DRAG,)
        with pytest.raises(Refused, match="condition_denied"):
            executor.condition("other", command.frame)
        with pytest.raises(Refused, match="frame_changed"):
            executor.condition(DRAG, replace(command.frame, sequence=99))
        assert executor.condition(DRAG, command.frame) is False
        with pytest.raises(Refused, match="already_read"):
            executor.condition(DRAG, command.frame)
        receipt = executor.submit(command)
        assert receipt.status == "completed" and len(device.calls) == 1
        with pytest.raises(Refused, match="frame_changed"):
            executor.confirm(command, command.frame)
        proof = link.read_next(1).frame_ref
        with pytest.raises(Refused, match="condition_unconfirmed"):
            executor.confirm(command, proof)
        device.satisfied = True
        assert executor.condition(DRAG, proof) is True
        device.satisfied = False  # owner sees a change between the read and acknowledgement
        with pytest.raises(Refused, match="condition_unconfirmed"):
            executor.confirm(command, proof)
        assert not Ledger.inspect(tmp_path, device.resource, command.command_id)["settled"]
        device.satisfied = True
        with pytest.raises(Refused, match="frame_changed"):
            executor.confirm(command, proof)
        other = link.read_next(1).frame_ref
        with pytest.raises(Refused, match="condition_unconfirmed"):
            executor.confirm(command, other)
        assert executor.condition(DRAG, other) and executor.confirm(command, other)
        assert Ledger.inspect(tmp_path, device.resource, command.command_id)["settled"]
        assert len(device.calls) == 1


@pytest.mark.parametrize("initial", [None, True])
def test_effect_requires_an_explicit_unmet_condition_on_the_decision_frame(tmp_path, initial):
    device = CheckedDevice()
    with connect(node(tmp_path, device=device)) as link:
        cmd = issue(link)
        if initial:
            device.satisfied = True
            assert link.executor.condition(DRAG, cmd.frame)
        receipt = link.executor.submit(cmd)
        assert receipt.status == "rejected" and receipt.evidence.code == "execution.condition_required"
        assert not device.calls


def test_condition_changes_before_dispatch_leave_no_unsettled_effect(tmp_path):
    device = CheckedDevice()
    with connect(node(tmp_path, device=device)) as link:
        cmd = issue(link)
        assert not link.executor.condition(DRAG, cmd.frame)
        device.satisfied = True
        receipt = link.executor.submit(cmd)
        assert receipt.status == "rejected" and receipt.evidence.code == "execution.condition_changed"
        assert not device.calls and Ledger.inspect(tmp_path, device.resource, cmd.command_id)["settled"]


def test_repeated_id_same_ack_conflict_or_new_id_blocked_until_confirmed(tmp_path):
    owner = node(tmp_path)
    with connect(owner) as link:
        cmd = issue(link)
        ack = link.executor.submit(cmd)
        assert ack.status == "completed" and link.executor.submit(cmd) == ack
        with pytest.raises(Refused, match="id_conflict"):
            link.executor.submit(replace(cmd, decision=Decision("changed", DRAG, cmd.decision.arguments)))
        blocked = link.executor.submit(replace(cmd, command_id="cmd2"))
        assert blocked.status == "rejected" and blocked.evidence.code == "execution.reconciliation_required"
        assert len(owner.device.calls) == 1
    # A new owner may open without clearing the old receipt.
    node(tmp_path).close()


@pytest.mark.parametrize(("key", "changed"), [
    ("frame", "fake"), ("timestamp", 10), ("geometry", "elsewhere"), ("source", "elsewhere"),
    ("sequence", True), ("session", "wrong"), ("state", 12), ("xxh3_128", "0" * 32)])
def test_wrong_or_out_of_date_witness_has_no_effect(tmp_path, key, changed):
    owner = node(tmp_path)
    with connect(owner) as link:
        cmd = issue(link)
        row = intent(cmd, dict(link.executor._frame(cmd.frame), **{key: changed}))
        answer = invoke(LocalLane(owner, "commands"), "submit", grant=owner.grant.identity, intent=row)
        assert answer["status"] == "rejected" and answer["evidence"]["code"] == "execution.frame_changed"
        assert not owner.device.calls


def test_rejected_operation_cannot_be_submitted_under_a_control_grant(tmp_path):
    owner = node(tmp_path)
    with connect(owner) as link:
        cmd = issue(link)
        for channel in ("control", "commands"):
            with pytest.raises(Refused, match="grant_changed"):
                invoke(LocalLane(owner, channel), "submit", grant="other", intent={})
        with pytest.raises(Refused, match="control_only"):
            invoke(LocalLane(owner, "control"), "submit", grant=owner.grant.identity, intent={})
        with pytest.raises(Refused):
            invoke(LocalLane(owner, "commands"), "open", run="run", binding=owner.binding.digest, release="old")
        first = link.executor.submit(replace(cmd, decision=Decision("bad", "raw.down")))
        assert first.status == "rejected" and first.evidence.code == "execution.unsupported"
        stale = link.executor.submit(replace(cmd, command_id="without_reobservation"))
        assert stale.status == "rejected" and stale.evidence.code == "execution.frame_changed"
        assert not owner.device.calls
        owner.clock_ns = lambda: 10**12
        second = link.executor.submit(replace(issue(link), command_id="late"))
        assert second.status == "completed" and len(owner.device.calls) == 1


@pytest.mark.parametrize("rect", [None, [-1, 0, 1, 1], [True, 1, 1, 1], [0, 1, 3, 1],
                                   [1, 0, 1, 0], [1, 1, 1.0, 1], [0, 0, 1]])
def test_invalid_shapes_are_not_silently_clipped(rect):
    with pytest.raises(Refused):
        areas(DRAG, dict(start=rect, end=[0, 0, 1, 1]), endpoint(Tape()).binding)


def test_one_resource_shared_by_two_windows_and_old_grant_is_never_reusable(tmp_path):
    first = node(tmp_path)
    with connect(first) as original:
        old = issue(original)
        with pytest.raises(Refused, match="resource_busy"):
            node(tmp_path)
        with connect(node(tmp_path, device=RecordingDrag("other.pointer"))) as independent:
            original.request_stop("owner")
            assert first.device.cancelled.wait(2)
            assert session(independent).step(drag, timeout=1, confirm=bool).status == "completed"
    with connect(node(tmp_path)) as second:
        with pytest.raises(Refused):
            second.executor.submit(old)
        with pytest.raises(ValueError, match="execution_binding"):
            ProgramSession(run_id="run", session_id=second.session_id, source=second, recognize=bool,
                           executor=original.executor)


def test_worker_excludes_live_owners_and_keeps_old_receipts(tmp_path, monkeypatch):
    from contextlib import ExitStack, closing
    from runtime.host_execution import bridge

    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    directory = tmp_path / "Screph/ScrephData/runtime/host-execution"
    resource = "fixture.pointer"

    def refused(code):
        def prepare(owner):
            pytest.fail("A busy resource cannot open a surface, source or device")

        with ExitStack() as stack, pytest.raises(Refused, match=code):
            bridge.serve(stack, dict(run="run", node="vm"), prepare, resource=resource, slot="fixture",
                         release="project.1")

    with closing(Ledger(directory, resource)) as ledger:
        refused("resource_busy")
        ledger.insert("grant", "fingerprint", dict(id="pending", status="unknown"), settled=False, origin={})
    with closing(Ledger(directory, resource)) as new:
        assert new.lookup("grant", "pending")["status"] == "unknown"
    assert not Ledger.inspect(directory, resource, "pending")["settled"]


def test_open_pair_is_checked_and_unwound_while_the_resource_is_still_reserved(tmp_path):
    resource = "fixture.pointer"
    events = []

    def finalizer():
        with pytest.raises(Refused, match="resource_busy"):
            Ledger(tmp_path, resource)
        events.append("surface closed")

    def start(actual):
        tape = Tape()
        device = RecordingDrag(actual)

        def prepare(owner):
            owner.callback(finalizer)
            return endpoint(tape), device

        try:
            active = ExecutionNode(tmp_path, resource=resource, open_pair=prepare, run="run", release="project.1",
                                   clock_ns=lambda: 0)
            active.close()
            active.close()
        finally:
            assert device.cancelled.is_set() and tape.cleanup_complete

    with pytest.raises(Refused, match="resource_changed"):
        start("wrong.pointer")
    start(resource)
    assert events == ["surface closed", "surface closed"]


def test_loss_of_liveness_cannot_renew_an_expired_lease():
    t = [0]
    cancelled = Event()
    watch = Watchdog(100, cancelled.set, now=lambda: t[0])
    try:
        watch.check(1)
        with pytest.raises(Refused, match="pulse_order"):
            watch.check(1)
        t[0] = 100
        with pytest.raises(Refused, match="lease_expired"):
            watch.check(2)
        assert cancelled.wait(2)
    finally:
        watch.close()


def test_heartbeat_loss_stops_without_eof_or_a_call_from_the_host(tmp_path):
    owner = node(tmp_path, heartbeat_ns=50_000_000)
    try:
        assert owner.device.cancelled.wait(2)
        with pytest.raises(Refused, match="lease_expired"):
            owner.watch.check(1)
    finally:
        owner.close()


def test_stop_without_a_local_request_is_still_a_source_failure(tmp_path):
    from runtime.host_capture.protocol import CaptureError

    owner = node(tmp_path)
    with connect(owner) as link:
        owner.watch.stop("execution.disconnected")
        with pytest.raises(CaptureError, match="capture.stopped"):
            link.read_next(1)
        assert not owner.device.calls


@pytest.mark.parametrize(("lane", "op"), [("commands", "submit"), ("control", "clock")])
def test_transport_loss_is_attributed_to_the_executor_lane_and_stops_the_pair(tmp_path, monkeypatch, lane, op):
    from runtime.host_capture.protocol import CaptureError
    from runtime.host_execution.protocol import read
    from runtime.host_execution.recovery import assess

    owner = node(tmp_path)
    with connect(owner) as link:
        original = LocalLane.exchange

        def exchange(self, request, timeout, stop):
            result = original(self, request, timeout, stop)
            if self.lane == lane and read(request)["op"] == op:
                raise CaptureError("capture.disconnected")
            return result

        monkeypatch.setattr(LocalLane, "exchange", exchange)
        expected = "execution." + lane + "_unavailable"
        with pytest.raises(Refused, match=expected):
            if lane == "commands":
                link.executor.submit(issue(link))
            else:
                link.executor.clock_ns()
        assert link.executor.wait_stopped(1)
        assert owner.device.cancelled.wait(1)
        assert len(owner.device.calls) == (1 if lane == "commands" else 0)
    report = link.executor.stop_report
    assert report.reason == "execution.disconnected" and link.executor.link_failure == expected
    state = dict(events=[], grant=report.grant, stop_report=asdict(report), link_failure=link.executor.link_failure,
                 revoked=link.executor.revoked, cleanup_complete=link.cleanup_complete)
    command, review, recovery = assess(state, "capture.stopped", owner=dict(node="fixture", resource="fixture.pointer"))
    assert recovery.code == expected and recovery.last_confirmed is None
    if lane == "commands":
        assert command == review["command_id"] == "cmd" and review["grant"] == report.grant
        assert recovery.checks == ("review_command", "check_executor")
    else:
        assert not command and not review and recovery.checks == ("check_control",)


def test_stop_preempts_a_blocked_device_condition_at_settlement(tmp_path):
    checking, resume = Event(), Event()

    class SlowConfirmation(CheckedDevice):
        wait = False

        def condition(self, operation, binding):
            if self.wait:
                checking.set()
                assert resume.wait(6)
            return self.satisfied

    device = SlowConfirmation()
    owner = node(tmp_path, device=device)
    with connect(owner) as link, ThreadPoolExecutor(1) as pool:
        cmd = issue(link)
        assert not link.executor.condition(DRAG, cmd.frame)
        assert link.executor.submit(cmd).status == "completed"
        frame = link.read_next(1).frame_ref
        device.satisfied = True
        assert link.executor.condition(DRAG, frame)
        device.wait = True
        confirming = pool.submit(link.executor.confirm, cmd, frame)
        try:
            assert checking.wait(3)
            link.request_stop("operator")
            assert device.cancelled.wait(2) and not confirming.done()
        finally:
            resume.set()
        with pytest.raises(Refused, match="execution.stopped"):
            confirming.result()
    assert link.executor.revoked and len(device.calls) == 1
    assert not Ledger.inspect(tmp_path, device.resource, cmd.command_id)["settled"]


def test_stop_does_not_wait_for_a_stalled_frame_channel(tmp_path):
    sending, resume = Event(), Event()

    class SlowTape(Tape):
        def read_next(self, timeout=None):
            sending.set()
            assert resume.wait(6)
            return super().read_next(timeout)

    owner = node(tmp_path, tape=SlowTape())
    with connect(owner) as link, ThreadPoolExecutor(1) as pool:
        read = pool.submit(link.read_next, 8)
        try:
            assert sending.wait(3)
            link.request_stop("operator")
            assert owner.device.cancelled.wait(2) and not read.done()
        finally:
            resume.set()
        assert read.result() is None
        assert owner.device.calls == []


@pytest.mark.parametrize("expire", [False, True])
def test_interruption_after_move_before_press_and_unknown_release_fence_restart(tmp_path, expire):
    moved, resume = Event(), Event()
    now = [105]

    class Interrupted(RecordingDrag):
        def perform(self, operation, arguments, binding, checkpoint):
            checkpoint("moving")
            moved.set()
            assert resume.wait(6)
            checkpoint("applying")
            return "confirmed"

    owner = node(tmp_path, device=Interrupted())
    owner.clock_ns = lambda: now[0]
    with connect(owner) as link, ThreadPoolExecutor(1) as pool:
        command = issue(link)
        work = pool.submit(link.executor.submit, command)
        try:
            assert moved.wait(2)
            assert Ledger.inspect(tmp_path, owner.device.resource, "cmd")["receipt"]["status"] == "unknown"
            if expire:
                now[0] = 200
            else:
                link.request_stop("operator")
                assert owner.device.cancelled.wait(2) and not work.done()
        finally:
            resume.set()
        answer = work.result()
        if expire:
            assert answer.status == "completed" and answer.evidence.release == "confirmed"
            return
        assert answer.status == "unknown" and answer.evidence.phase == "moving"
        assert answer.evidence.release == "unknown" and link.executor.status("cmd") == answer
    # A new owner may open without clearing the old receipt.
    node(tmp_path).close()


def test_rejected_after_durable_reservation_has_no_effect(tmp_path):
    class LostFocus(RecordingDrag):
        def perform(self, operation, arguments, binding, checkpoint):
            raise Refused("execution.window_owner")

    owner = node(tmp_path, device=LostFocus())
    with connect(owner) as link:
        cmd = issue(link)
        answer = link.executor.submit(cmd)
        assert answer.status == "rejected" and answer.evidence.code == "execution.window_owner"
        assert link.executor.submit(cmd) == answer
    with connect(node(tmp_path)):
        pass


def test_process_killed_inside_effect_cannot_be_followed_by_a_new_owner(tmp_path):
    child = """
import os, sys
from pathlib import Path
from tests.test_runtime_host_execution import RecordingDrag, connect, issue, node

root = Path(sys.argv[1])

class PowerLoss(RecordingDrag):
    def perform(self, operation, arguments, binding, checkpoint):
        checkpoint("applying")
        (root / "effect").write_bytes(b"one")
        os._exit(73)

with connect(node(root, device=PowerLoss())) as link:
    link.executor.submit(issue(link))
"""
    caller = subprocess.run([sys.executable, "-B", "-c", child, str(tmp_path)], timeout=40)
    assert caller.returncode == 73 and (tmp_path / "effect").read_bytes() == b"one"
    saved = Ledger.inspect(tmp_path, "fixture.pointer", "cmd")
    assert not saved["settled"] and saved["receipt"]["status"] == "unknown"
    assert saved["receipt"]["evidence"]["release"] == "unknown"
    assert saved["receipt"]["evidence"]["phase"] == "applying"
    # A new owner may open without clearing the old receipt.
    node(tmp_path).close()
    assert saved == Ledger.inspect(tmp_path, "fixture.pointer", "cmd")


def test_stop_at_checkpoint_precedes_normal_lease_close(tmp_path, monkeypatch):
    """The application can see STOP and unwind before the supervisor polls even once."""
    from runtime.host_execution import session

    class NoTick(Event):
        def wait(self, timeout=None):
            return super().wait(3)

    stopped = Event()
    with connect(node(tmp_path)) as link:
        monkeypatch.setattr(session, "Event", NoTick)
        with pytest.raises(Refused, match="execution.stopped"):
            with session.supervising(link, stopped.is_set):
                stopped.set()
                raise Refused("execution.stopped")
    assert link.cleanup_complete and link.executor.revoked
    assert link.executor.stop_report.reason == "execution.stopped"


def test_read_during_held_command_is_served_but_cannot_become_evidence(tmp_path):
    """The read and close have their own ordered reply. A plan never decides on a frame of its own motion."""
    from runtime.host_capture.protocol import CaptureError

    held = Event()

    class Held(RecordingDrag):
        def perform(self, operation, arguments, binding, checkpoint):
            checkpoint("applying")
            self.calls.append(operation)
            held.set()
            assert self.cancelled.wait(5)
            raise Interrupted("execution.stopped", "dragging", "confirmed")

    tape = Tape()
    owner = node(tmp_path, device=Held(), tape=tape)
    with connect(owner) as link, ThreadPoolExecutor(1) as pool:
        command = issue(link)
        work = pool.submit(link.executor.submit, command)
        try:
            assert held.wait(3)
            during = link.read_next(1)
            assert during.frame_ref.sequence == tape.frames == 2 and not tape.cleanup_complete
            assert not work.done() and owner._latest["sequence"] == 1
            with pytest.raises(CaptureError, match=r"^capture\.not_read$"):
                link.frames._request("close", 1000)  # The source stays open until the command returns.
            link.frames._index -= 1
        finally:
            link.request_stop("owner")
        receipt = work.result(timeout=3)
        assert receipt.status == "unknown" and receipt.evidence.release == "confirmed"
        assert owner.device.calls == [DRAG] and link.executor.status("cmd") == receipt
    assert link.cleanup_complete and link.executor.revoked and tape.cleanup_complete
    assert link.executor.stop_report.reason == "execution.stopped"


def test_stop_during_press_records_release_but_never_claims_visual_success(tmp_path):
    held, released = Event(), Event()

    class Held(RecordingDrag):
        def perform(self, operation, arguments, binding, checkpoint):
            checkpoint("moving")
            checkpoint("applying")
            self.calls.append(True)
            held.set()
            try:
                assert self.cancelled.wait(5)
            finally:
                released.set()
            raise Interrupted("execution.stopped", "dragging", "confirmed")

    owner = node(tmp_path, device=Held())
    with connect(owner) as link, ThreadPoolExecutor(1) as pool:
        command = issue(link)
        work = pool.submit(link.executor.submit, command)
        assert held.wait(3)
        pending = link.executor.status(command.command_id)
        assert pending.status == "unknown" and pending.evidence.phase == "applying"
        assert pending.evidence.release == "unknown"
        link.request_stop("owner")
        assert released.wait(3)
        receipt = work.result(timeout=3)
        assert receipt.status == "unknown" and receipt.evidence.release == "confirmed"
        assert receipt.evidence.phase == "dragging" and link.executor.status("cmd") == receipt
        assert len(owner.device.calls) == 1
    report = link.executor.stop_report
    assert report.reason == "execution.stopped" and report.command_id == "cmd"
    assert report.signal_ns <= report.revoked_ns <= report.cancel_started_ns <= report.release_observed_ns
    assert report.release == "confirmed" and report.cancellation == "returned"
    # A new owner may open without clearing the old receipt.
    node(tmp_path).close()


def test_device_cancellation_failure_is_not_reported_as_clean(tmp_path):
    class Broken(RecordingDrag):
        def cancel(self):
            raise RuntimeError("unavailable")

        def close(self):
            self.cancelled.set()

    tape = Tape()
    link = connect(node(tmp_path, tape=tape, device=Broken()))
    with pytest.raises(Refused, match="shutdown_unconfirmed"):
        link.close()
    assert not link.cleanup_complete and tape.cleanup_complete
    assert link.executor.revoked and link.executor.stop_report.cancellation == "failed"


def test_wrong_evidence_type_is_unknown_and_does_not_break_history(tmp_path, monkeypatch):
    history = RunHistory(tmp_path / "run.db", run_id="run", versions={"markup": "v1"})
    with history, connect(node(tmp_path)) as link:
        submit = link.executor.submit
        monkeypatch.setattr(link.executor, "submit", lambda cmd: replace(submit(cmd), evidence={"ok": True}))
        api = session(link, history=history)
        assert api.step(drag, timeout=1, confirm=bool).status == "unknown"
        assert api.reconcile().status == "completed"
        assert api.verify(timeout=1).status == "confirmed"


@pytest.mark.parametrize("version", [0, 2, True])
def test_invalid_return_version_requires_reconciliation_without_reissue(tmp_path, version):
    from runtime.host_capture.protocol import message, parse

    owner = node(tmp_path)
    with connect(owner) as link:
        original = link.executor._commands.exchange

        def malformed(*args):
            envelope = parse(original(*args))[0]
            if envelope["op"] == "submit":
                envelope["result"]["evidence"]["state_version"] = version
            return message(envelope)

        link.executor._commands.exchange = malformed
        program = session(link)
        assert program.step(drag, timeout=1, confirm=bool).status == "unknown"
        assert program.reconcile().status == "completed"
        assert program.verify(timeout=1).status == "confirmed"
        assert len(owner.device.calls) == 1


def test_repeat_after_lost_reply_needs_a_new_step_and_a_new_frame(tmp_path):
    owner = node(tmp_path)
    with connect(owner, lose_receipt=True) as link:
        program = session(link)
        lost = program.step(drag, timeout=1, confirm=bool)
        assert lost.status == "unknown"
        assert program.reconcile().status == "completed"
        proof = program.verify(timeout=1)
        assert proof.status == "confirmed"
        stale = Command("run", "another", "bad-proof", link.executor.describe(), proof.frame,
                        drag(None))
        assert link.executor.submit(stale).evidence.code == "execution.frame_changed"
        used = replace(issue(link), step_id=lost.step_id, command_id="bad-step")
        assert link.executor.submit(used).evidence.code == "execution.step_reused"
        assert len(owner.device.calls) == 1
        again = program.step(drag, timeout=1, confirm=bool)
        assert again.status == "completed" and again.step_id != lost.step_id
        assert again.frame.sequence > proof.frame.sequence
        assert program.verify(timeout=1).status == "confirmed"
        assert len(owner.device.calls) == 2


def test_verification_limit_ends_readback_without_unlocking_or_resending(tmp_path):
    from runtime.host_execution.run import run_step
    owner = node(tmp_path)
    events = []
    with connect(owner) as link:
        program = session(link)
        with pytest.raises(ValueError, match="invalid_verification_limit"):
            run_step(program, drag, bool, events.append, max_verifications=0)
        final = run_step(program, drag, lambda _: False, events.append, max_verifications=2)
        assert [e.status for e in events] == ["completed", "unconfirmed", "unconfirmed"]
        assert final.frame.captured_at_ns > events[1].frame.captured_at_ns > events[0].evidence.boundary_ns
        assert len({e.command_id for e in events}) == len(owner.device.calls) == 1
        with pytest.raises(RuntimeError, match="verification_required"):
            program.step(drag, timeout=1, confirm=bool)


@pytest.mark.parametrize("gap", [False, True])
def test_owner_filters_queued_pre_effect_pixels_before_encoding_but_never_skips_a_gap(tmp_path, gap):
    class Queue(Tape):
        def read_next(self, timeout=None):
            packet = super().read_next(timeout)
            # Two buffered samples arrived after return but were acquired at or before it.
            stamp = (100, 103, 105, 109)[self.frames - 1]
            ref = replace(packet.frame_ref, captured_at_ns=stamp, gap_count=int(gap and self.frames == 2))
            return replace(packet, frame_ref=ref, pixels=bytes([self.frames]) * len(packet.pixels))

    tape = Queue()
    owner = node(tmp_path, tape=tape)
    owner.clock_ns = lambda: 105 if tape.frames == 1 else 110
    history = RunHistory(tmp_path / "run.db", run_id="run", versions={"test": "1"})
    with history, connect(owner, lose_receipt=True) as link:
        program = session(link, history=history)
        checks = []

        def confirm(observation):
            checks.append(observation.values["pixel"])
            return True

        first = program.step(drag, timeout=1, confirm=confirm)
        assert first.status == "unknown"
        assert program.reconcile().evidence.boundary_ns == 105
        result = program.verify(timeout=1)
        assert len(owner.device.calls) == 1
        if gap:
            assert result.reason == "source_gap" and tape.frames == 2 and not checks
            assert program.describe()["verification_command_id"] == first.command_id
        else:
            assert result.status == "confirmed" and result.frame.sequence == 4 and checks == [4]
            assert link.frames._index == 3  # open, one decision and one verification request
            rows = [e["data"] for e in HistoryView.open(history.path).events()["events"]
                    if e["phase"] == "observation"]
            assert rows[1]["after"] == dict(frame_id=first.frame.frame_id, sequence=1,
                                             captured_at_ns=100, completed_at_ns=105)
            assert rows[1]["frame"]["captured_at_ns"] == 109



def test_local_pause_revokes_a_held_command_without_another_host_request(tmp_path, monkeypatch):
    from runtime.host_execution.window_guard import WindowGuard
    from screph_input.input_devices import desktop
    from screph_input.input_devices.pause import InputPauseController

    monkeypatch.setattr(desktop, "window_identity", lambda _: (1, 2, 3))
    monkeypatch.setattr(desktop, "input_activity", lambda: (1, False))
    monkeypatch.setattr(desktop, "foreground_identity", lambda: (1, 2, 3))
    guard = WindowGuard(1, "fixture", "window")
    pause = InputPauseController()
    guard.observe_pause(pause)
    held = Event()

    class Held(RecordingDrag, InterlockedDevice):
        def control_loss(self):
            return guard.control_loss()

        def perform(self, operation, arguments, binding, checkpoint):
            checkpoint("applying")
            self.calls.append(True)
            held.set()
            assert self.cancelled.wait(3)
            raise Interrupted("window.operator_active", "dragging", "confirmed")

    owner = node(tmp_path, device=Held())
    with connect(owner) as link, ThreadPoolExecutor(1) as pool:
        future = pool.submit(link.executor.submit, issue(link))
        assert held.wait(3)
        pause.request("user_takeover")
        observed = pause.last_request[0]
        pause.reset()  # A transient pause also revokes the grant. No reliance on a later idle timeout.
        receipt = future.result(timeout=3)
        assert receipt.status == "unknown" and receipt.evidence.release == "confirmed"
        with pytest.raises(Refused, match="window.operator_active"):
            owner.watch.check(2)
        assert owner.device.calls == [True]
    report = link.executor.stop_report
    assert report.reason == "window.operator_active" and report.signal_ns == observed
    assert report.signal_ns <= report.revoked_ns <= report.cancel_started_ns <= report.release_observed_ns
    assert report.cancellation == "returned" and report.release == "confirmed"
    with pytest.raises(Refused, match="execution.grant_changed"):
        StopReport.read(asdict(report), "another")
    with pytest.raises(Refused, match="invalid_stop_report"):
        StopReport.read(dict(asdict(report), revoked_ns=observed - 1), report.grant)
    assert not Ledger.inspect(tmp_path, owner.device.resource, "cmd")["settled"]


def test_signal_before_reservation_revokes_without_an_effect_or_a_pending_command(tmp_path):
    class Withdrawn(RecordingDrag, InterlockedDevice):
        signal = None

        def control_loss(self):
            return self.signal

    owner = node(tmp_path, device=Withdrawn())
    with connect(owner) as link:
        command = issue(link)
        owner.device.signal = ControlLoss("cell.operator_present", perf_counter_ns())
        with pytest.raises(Refused, match="operator_present"):
            owner.watch.check()
        assert owner.device.cancelled.wait(2)
        assert not owner.device.calls
        assert Ledger.inspect(tmp_path, owner.device.resource, command.command_id) is None
    assert link.executor.stop_report.reason == "cell.operator_present"
    assert link.executor.stop_report.command_id is None and link.executor.stop_report.release is None
    node(tmp_path).close()
