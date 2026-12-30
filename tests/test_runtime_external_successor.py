"""Recovery through an independently launched process, with actual leases, both journals and no live inputs."""

from __future__ import annotations

from dataclasses import asdict, replace
import json
from types import SimpleNamespace
from uuid import uuid4

import pytest

from runtime.host_capture.publisher import FramePublisher
from runtime.host_execution import exit_node, launcher_node, preparation_node, session_node, successor_node, window_route
from runtime.host_execution.application import WindowRun
from runtime.host_execution.attempt_owner import OwnerAttempt
from runtime.host_execution.owner import ConditionDevice, ExecutionNode, SessionWitness
from runtime.host_execution.process_contract import STOP
from runtime.host_execution.protocol import Refused
from runtime.host_execution.recovery import ApplicationIssue
from runtime.host_execution.session_handoff import SessionHandoff, SessionRun, restored_binding
from runtime.host_execution.session_plan import PreparationWindow, SessionRequest, SessionWindow
from runtime.host_execution.testing import connect
from runtime.host_execution.verification import Interruption
from runtime.host_execution.window_identity import Surface
from runtime.host_execution.window_plan import ExitWindow, FOCUS, LauncherWindow, WindowPlan
from runtime.program.frames import FrameView
from runtime.program.history import RunHistory
from runtime.program.observations import ObservationStage
from runtime.program.placement import Placement
from runtime.program.commands import Decision
from runtime.program.session import Observation, ObservationRefused
from tests.test_runtime_host_capture import Tape
from tests.test_runtime_process_execution import observe, prepare, slot
from tests.test_runtime_window_route import profile
from tests.test_runtime_window_step import Device


OLD_REV, NOW_REV, REF = "a" * 64, "b" * 64, "c" * 64
OLD = WindowPlan("client", "assigned-window", 101, 1000, "Panel ", 2, 2, OLD_REV, None, ())
PANEL = Surface(13, 101, 1000, "panel.exe", 1, "operator", "Panel A", "panel", 2, 3, 2, 2)
LAUNCHER = replace(PANEL, hwnd=14, pid=102, created_at=900, executable="console.exe", title="Console A")
NEW = replace(PANEL, hwnd=15, pid=103, created_at=3000)
PLAY = dict(hwnd=14, title_prefix="Console ", revision=NOW_REV, focus=False,
            operation="console.launch", element="control", backend="hid")


class FixtureDevice(Device, SessionWitness, ConditionDevice):
    foreground = False

    @property
    def conditions(self):
        return self.plan.conditions

    def condition(self, operation, binding):
        assert operation == FOCUS
        return self.foreground or bool(self.calls)

    def verify_surface(self):
        return 15_000_000_000


def placement(slot, *, active=False):
    doc = profile("server", OLD.node, {"mode": "embedded"})
    if not active:
        del doc["executor"]
    return replace(Placement.from_document(doc, local_node="computer"), client_id=slot.plan.client_id)


@pytest.fixture
def rig(tmp_path, slot, monkeypatch):
    context = SimpleNamespace(root=tmp_path, identity={}, devices=[], now=1500, slot=slot)
    for surface in (PANEL, LAUNCHER, NEW):
        context.identity[surface.pid] = dict(pid=surface.pid, running=True, created_at=surface.created_at,
                                             user_sid=surface.user, session_id=1, image=surface.executable)

    def read(pid=None, *, include_image=False):
        if pid is None:
            return dict(user_sid="operator", session_id=1)
        if pid == 101 and slot.device.instance is None:
            return None
        return context.identity.get(pid)

    def inspect(hwnd, pid=None):
        surface = {13: PANEL, 14: LAUNCHER, 15: NEW}[hwnd]
        assert pid in (None, surface.pid)
        return surface

    def lineage(child, root):
        return [(child["pid"], child["created_at"]), (root["pid"], root["created_at"])]

    monkeypatch.setattr(successor_node, "process_context", read)
    monkeypatch.setattr(successor_node, "_now", lambda: context.now)
    monkeypatch.setattr(launcher_node, "_now", lambda: context.now)
    monkeypatch.setattr(successor_node, "_image", lambda proc: proc["image"])
    monkeypatch.setattr(session_node, "_windows", lambda pid, birth: [15] if (pid, birth) == (103, 3000) else [])
    for module in (successor_node, launcher_node, session_node, preparation_node):
        monkeypatch.setattr(module, "inspect_surface", inspect)
    for module in (successor_node, launcher_node):
        monkeypatch.setattr(module, "live_lineage", lineage)

    def open_session(route, run_id, plan):
        tape = Tape()
        tape.spec = replace(tape.spec, kind="window")
        device = FixtureDevice(plan, tape)
        context.devices.append(device)

        def pair(stack):
            if isinstance(plan, ExitWindow):
                assert exit_node.approved(tmp_path, plan.release) == (plan, PANEL.hwnd)
                assert exit_node.selected(tmp_path, plan, PANEL.hwnd) == PANEL
            elif isinstance(plan, LauncherWindow):
                assert launcher_node.approved(tmp_path, plan.release) == (plan, LAUNCHER.hwnd)
                launcher_node.selected(tmp_path, plan, LAUNCHER.hwnd)
                if getattr(context, "busy", False):
                    raise Refused("window.operator_active")
            elif isinstance(plan, PreparationWindow):
                assert preparation_node.approved(tmp_path, plan.release) == (plan, NEW.hwnd)
                preparation_node.selected(stack, tmp_path, plan, NEW.hwnd)
            elif isinstance(plan, SessionWindow):
                session_node.consume(stack, tmp_path, plan, NEW.hwnd, run_id)
                def attest():
                    session_node.record_qualification(tmp_path, plan, NEW)
                    return 15_000_000_000
                device.verify_surface = attest
            else:
                session_node.remember_start(tmp_path, run_id, plan, PANEL)
            source = FramePublisher(tape, node=plan.node, slot=plan.slot, session_id="session", encoding="raw",
                                    clock="recording", timestamp_origin="sequence", origin=(-1200, 100))
            return source, device

        admission = launcher_node.LauncherAdmission if isinstance(plan, LauncherWindow) else OwnerAttempt
        if isinstance(plan, ExitWindow):
            admission = exit_node.ExitAdmission
        if isinstance(plan, PreparationWindow):
            admission = preparation_node.PreparationAdmission
        owner = None if isinstance(plan, SessionWindow) else admission(tmp_path, plan, run_id)
        return connect(ExecutionNode(tmp_path, resource=plan.resource, run=run_id, release=plan.release,
                                     open_pair=pair, clock_ns=lambda: tape.frames*100+5+int(slot.device.instance is None),
                                     instance_id=plan.instance_id, admission=owner))

    monkeypatch.setattr(window_route, "open_window", open_session)
    return context


def interrupt(rig):
    def offline(packet):
        raise ObservationRefused("link_lost")

    run = WindowRun(rig.root, placement(rig.slot), scenario="sample", scope="read")
    with run.open(None, OLD, markup_revision=OLD_REV):
        reads = run.bind_observations(revision=OLD_REV, stages=(ObservationStage("notice", offline, ()),),
                                      versions={"sample.notice": OLD_REV}, context={})
        step = reads.sample(1, timeout=1)
        run.record("read", step)
    run.fail(Refused("link_lost"), issues={"link_lost": ApplicationIssue.CLIENT_DISCONNECTED},
             interruption=Interruption(OLD_REV, REF))
    assert run.state["verification_request"]["revision"] == OLD_REV
    rig.incident = Interruption.recorded(rig.root, run_id=run.run_id, reference=REF, component="sample.notice")
    rig.original = run
    rig.anchor = successor_node.prepare(rig.root, run.run_id, LAUNCHER.pid, valid_for_s=600)["anchor_ref"]


def stop(rig):
    interrupt(rig)
    rig.read = observe(rig.root, rig.slot)
    run = rig.exited = prepare(rig.root, rig.slot, STOP)
    with run.open(rig.slot, after_run=rig.read.run_id, interrupted=(rig.original.run_id, rig.incident)) as session:
        session.stop()
    run.complete()
    rig.command = run.state["command_id"]
    rig.now = 2000
    rig.exit = successor_node.arm(rig.root, rig.anchor, run.state["grant"], rig.command)


def timed_out(rig):
    interrupt(rig)
    rig.read = observe(rig.root, rig.slot)
    run = rig.exited = prepare(rig.root, rig.slot, STOP)

    def needs_confirmation(expected, checkpoint):
        checkpoint()
        rig.slot.device.calls.append(STOP)
        raise Refused("process.exit_unconfirmed")

    rig.slot.device.stop = needs_confirmation
    with pytest.raises(Refused, match="process.exit_unconfirmed") as error:
        with run.open(rig.slot, after_run=rig.read.run_id, interrupted=(rig.original.run_id, rig.incident)) as session:
            session.stop()
    run.fail(error.value)
    rig.command = run.state["command_id"]
    rig.now = 2000
    return rig.root, rig.anchor, run.state["grant"], rig.command


def resolve_exit(rig, record):
    from runtime.host_execution.process_contract import RESOURCE
    from runtime.host_execution.reconcile import Operator, decision, prepare_assignment, receiver_evidence
    from runtime.host_execution.review_node import ReviewService
    from runtime.host_execution.review_policy import POLICY

    key = rig.root / "private"
    prepare_assignment(key, node=OLD.node, resource=RESOURCE, operator="reviewer", permission="reconcile",
                       duration_s=60)
    (key / POLICY).replace(rig.root / POLICY)
    channel = ReviewService(rig.root, assigned=(OLD.node, RESOURCE))
    operator = Operator(key / "operator.json")
    snapshot = operator.exchange(channel, "inspect", dict(grant=rig.exited.state["grant"], command_id=rig.command))
    assert snapshot["settled"] is False and snapshot["evidence_types"] == ["receiver"]
    proof = receiver_evidence(snapshot, record, "effect_confirmed")
    request = decision(snapshot, outcome="effect_confirmed", reason="process.exit_observed", evidence=proof)
    result = operator.exchange(channel, "decide", request)
    assert result["settled"] and snapshot["receipt"] == result["receipt"]
    assert result["receipt"]["status"] == "unknown" and "confirmation" not in result


def test_late_exit_requires_local_witness_and_separate_decision_preserving_stop(rig):
    from runtime.host_execution.ledger import Ledger
    from runtime.host_execution.protocol import DESKTOP_RESOURCE

    args = timed_out(rig)
    before = rig.exited.receipt.read_bytes()
    with pytest.raises(Refused, match="previous_active"):
        successor_node.witness_exit(*args)
    assert observe(rig.root, rig.slot).state["process"]["instance_id"] == OLD.instance_id
    rig.slot.device.instance = None
    record = successor_node.witness_exit(*args)
    assert successor_node.witness_exit(*args) == record
    Ledger(rig.root, DESKTOP_RESOURCE).close()
    with pytest.raises(Refused, match="session.exit_unverified"):
        successor_node.arm(*args, reviewed_exit=True)
    resolve_exit(rig, record)
    with pytest.raises(Refused, match="start_not_recorded"):
        successor_node.arm(*args)
    rig.exit = successor_node.arm(*args, reviewed_exit=True)
    assert rig.exit.exit_review and rig.exited.receipt.read_bytes() == before
    plan = launcher_node.approve(rig.root, rig.command, **PLAY)
    use(rig, plan)
    rig.now = 3500
    start = successor_node.observe(rig.root, rig.command, NEW.pid)
    assert rig.exited.run_id in handoff(rig, start).ancestors
    assert rig.slot.device.calls == [STOP]
    rig.exited.stop.touch()
    (rig.root / "successor.json").unlink()
    with pytest.raises(Refused, match="execution.stopped"):
        handoff(rig, start)


def test_late_exit_rejects_an_unrelated_receiver_reference(rig):
    args = timed_out(rig)
    rig.slot.device.instance = None
    record = successor_node.witness_exit(*args)
    resolve_exit(rig, dict(record, reference="e" * 64))
    with pytest.raises(Refused, match="exit_unverified"):
        successor_node.arm(*args, reviewed_exit=True)
    assert rig.slot.device.calls == [STOP]


def test_expired_anchor_needs_fresh_owner_selection_of_same_launcher_and_inherits_stop(rig, monkeypatch):
    args = timed_out(rig)
    original = successor_node._private(rig.root, rig.anchor)
    anchor = (original / "anchor.json").read_bytes()
    with pytest.raises(Refused, match="anchor_changed"):
        successor_node.recheck_exit(*args, valid_for_s=60)
    monkeypatch.setattr(successor_node, "time", lambda: json.loads(anchor)["expires_at"] + 1)
    with pytest.raises(Refused, match="anchor_changed"):
        successor_node.witness_exit(*args)
    rig.identity[LAUNCHER.pid]["created_at"] += 1
    with pytest.raises(Refused, match="launcher_changed"):
        successor_node.recheck_exit(*args, valid_for_s=60)
    rig.identity[LAUNCHER.pid]["created_at"] -= 1
    replacement = successor_node.recheck_exit(*args, valid_for_s=60)
    assert (original / "anchor.json").read_bytes() == anchor
    with pytest.raises(Refused, match="approval_used"):
        successor_node.recheck_exit(*args, valid_for_s=60)
    next_args = rig.root, replacement["anchor_ref"], *args[2:]
    with pytest.raises(Refused, match="previous_active"):
        successor_node.witness_exit(*next_args)
    rig.slot.device.instance = None
    record = successor_node.witness_exit(*next_args)
    resolve_exit(rig, record)
    successor_node.arm(*next_args, reviewed_exit=True)
    (original / "STOP").touch()
    with pytest.raises(Refused, match="execution.stopped"):
        successor_node.scope(rig.root, rig.command)
    assert rig.slot.device.calls == [STOP]


def confirm_plan(rig):
    args = timed_out(rig)
    plan = exit_node.approve(*args, hwnd=PANEL.hwnd, title_prefix="Panel ", revision=NOW_REV,
                             operation="close.confirm", element="control", backend="hid", area=[0, 0, 1, 1])
    assert WindowPlan.from_document(json.loads(json.dumps(asdict(plan)))) == plan
    return args, plan


def confirm_dialog(rig, plan, *, close=True, stop=False):
    from runtime.host_execution.ledger import Ledger
    from runtime.host_execution.protocol import DESKTOP_RESOURCE

    run = WindowRun(rig.root, placement(rig.slot, active=True), scenario="sample", scope="dialog")
    history = RunHistory(run.directory / "history.sqlite3", run_id=run.run_id, versions={"v": 1})
    with history, run.open(None, plan, markup_revision=NOW_REV, exit_interruption=rig.incident):
        program, commands = run.bind_program(revision=NOW_REV, operations=plan.capabilities,
                                            recognize=lambda packet: Observation(packet.frame_ref, {}),
                                            history=history, context={})
        with pytest.raises(Refused, match="resource_busy"):
            Ledger(rig.root, DESKTOP_RESOURCE)
        with pytest.raises(Refused, match="resource_busy"):
            with Ledger.exit_review(rig.root, plan.request.grant, rig.command, settled=False):
                pytest.fail("concurrent process review")
        with pytest.raises(Refused, match="exit_area_changed"):
            commands.click("close.confirm", [1, 1, 1, 1], reason="observed")
        with pytest.raises(ValueError, match="exit_condition_required"):
            program.step(lambda _: Decision("skip"), timeout=1, confirm=lambda _: True)

        def decide(_):
            return commands.click("close.confirm", plan.area, reason="observed")

        step = program.step(decide, confirm=run.exit_condition, timeout=1)
        run.record("send", step)
        assert step.status == "completed", step
        assert step.command_id and step.command_id != rig.command
        if close:
            rig.slot.device.instance = None
        if stop:
            run._link.executor.request_stop()
        proof = program.verify(timeout=1 if close else .02)
        run.record("verify", proof)
        assert proof.frame is None and rig.devices[-1].tape.frames == 1
        if stop or not close:
            assert proof.status == "unconfirmed"
        else:
            assert proof.status == "confirmed", proof
            assert proof.process_exit.command_id == step.command_id and proof.process_exit.request_id == rig.command
            assert proof.process_exit.observed_ns > step.evidence.boundary_ns
    if not close or stop:
        run.fail(Refused("session.exit_unverified"))
    else:
        run.complete(status="done", result={}, receipt={})
    return run


def refuse_after_reservation(rig, plan, monkeypatch):
    """The decision was fresh. The lease expired after the durable reservation and before movement."""
    reserve = exit_node.ExitAdmission.reserve_action

    def during_admission(self, grant, command):
        reserve(self, grant, command)
        raise Refused("execution.frame_expired")  # Reproduce a recorded rejection from an older peer.

    run = WindowRun(rig.root, placement(rig.slot, active=True), scenario="sample", scope="dialog")
    history = RunHistory(run.directory / "history.sqlite3", run_id=run.run_id, versions={"v": 1})
    with monkeypatch.context() as patch:
        patch.setattr(exit_node.ExitAdmission, "reserve_action", during_admission)
        with history, run.open(None, plan, markup_revision=NOW_REV, exit_interruption=rig.incident):
            program, commands = run.bind_program(revision=NOW_REV, operations=plan.capabilities,
                                                recognize=lambda packet: Observation(packet.frame_ref, {}),
                                                history=history, context={})
            step = program.step(lambda _: commands.click("close.confirm", plan.area, reason="observed"),
                                confirm=run.exit_condition, timeout=1)
            run.record("send", step)
            assert step.status == "rejected" and step.reason == "execution.frame_expired" and not rig.devices[-1].calls
    run.fail(Refused(step.reason))
    return run


def after_refusal(args, run, *, area=(0, 0, 1, 1)):
    return exit_node.approve(*args, hwnd=PANEL.hwnd, title_prefix="Panel ", revision=NOW_REV,
                             operation="close.confirm", element="control", backend="hid", area=area,
                             after_rejection=run.run_id)


def test_exit_dialog_refused_after_reservation_needs_both_journals_and_keeps_stop(rig, monkeypatch):
    args, first = confirm_plan(rig)
    expired = refuse_after_reservation(rig, first, monkeypatch)
    original = successor_node._private(rig.root, rig.command) / "exit-action.json"
    initial = original.read_bytes()
    with pytest.raises(Refused, match="approval_used"):
        confirm_dialog(rig, first)
    with pytest.raises(Refused, match="invalid_rejection"):
        after_refusal(args, expired, area=(1, 1, 1, 1))
    with pytest.raises(Refused, match="approval_used"):
        successor_node.witness_exit(*args)
    old = successor_node._recorded_anchor(rig.root, rig.anchor)
    monkeypatch.setattr(successor_node, "time", lambda: old["expires_at"] + 1)
    renewed = successor_node.recheck_exit(*args, valid_for_s=120)
    args = rig.root, renewed["anchor_ref"], *args[2:]
    plan = after_refusal(args, expired)
    assert plan.request.command_id == rig.command and plan.request.rejected_runs == (expired.run_id,)
    assert plan.release != first.release
    assert WindowPlan.from_document(json.loads(json.dumps(asdict(plan)))) == plan
    accepted = confirm_dialog(rig, plan)
    assert accepted.state["grant"] != expired.state["grant"]
    assert accepted.state["events"][0]["command_id"] != expired.state["events"][0]["command_id"]
    assert initial == original.read_bytes() and rig.slot.device.calls == [STOP]
    rig.exit = successor_node.arm(*args, exit_run=accepted.run_id)
    use(rig, launcher_node.approve(rig.root, rig.command, **PLAY))
    rig.now = 3500
    start = successor_node.observe(rig.root, rig.command, NEW.pid)
    assert expired.run_id in handoff(rig, start).ancestors
    expired.stop.touch()
    (rig.root / "successor.json").unlink()
    with pytest.raises(Refused, match="execution.stopped"):
        handoff(rig, start)


def test_exit_dialog_refusals_preserve_the_whole_chain(rig, monkeypatch):
    args, plan = confirm_plan(rig)
    for _ in range(2):
        expired = refuse_after_reservation(rig, plan, monkeypatch)
        plan = after_refusal(args, expired)
    last = refuse_after_reservation(rig, plan, monkeypatch)
    following = after_refusal(args, last)
    assert len(following.request.rejected_runs) == 3 and following.request.rejected_runs[-1] == last.run_id
    assert all(not d.calls for d in rig.devices) and rig.slot.device.calls == [STOP]


def test_exit_dialog_single_click_proves_disappearance_before_launcher_and_carries_stop(rig):
    from runtime.host_execution.ledger import Ledger
    from runtime.host_execution.protocol import DESKTOP_RESOURCE, PROCESS_RESOURCE

    args, plan = confirm_plan(rig)
    Ledger(rig.root, DESKTOP_RESOURCE).close()
    run = confirm_dialog(rig, plan)
    assert run.state["ok"] and not Ledger.inspect(rig.root, PROCESS_RESOURCE, rig.command)["settled"]
    with pytest.raises(Refused, match="approval_used"):
        confirm_dialog(rig, plan)
    with pytest.raises(Refused, match="invalid_exit"):
        successor_node.arm(*args, exit_run=uuid4().hex)
    assert not Ledger.inspect(rig.root, PROCESS_RESOURCE, rig.command)["settled"]
    rig.exit = successor_node.arm(*args, exit_run=run.run_id)
    row = Ledger.inspect(rig.root, PROCESS_RESOURCE, rig.command)
    assert rig.exit.exit_run == run.run_id and row["settled"] and row["receipt"]["status"] == "unknown"
    trigger = use(rig, launcher_node.approve(rig.root, rig.command, **PLAY))
    assert run.run_id in trigger.state["launcher"]["ancestors"]
    rig.now = 3500
    start = successor_node.observe(rig.root, rig.command, NEW.pid)
    assert run.run_id in handoff(rig, start).ancestors
    assert rig.slot.device.calls == [STOP] and len(rig.devices[1].calls) == 1
    run.stop.touch()
    (rig.root / "successor.json").unlink()
    with pytest.raises(Refused, match="execution.stopped"):
        handoff(rig, start)


@pytest.mark.parametrize("stop", (True, False))
def test_exit_dialog_never_confirms_by_click_alone_or_after_stop(rig, stop):
    from runtime.host_execution.ledger import Ledger
    from runtime.host_execution.protocol import PROCESS_RESOURCE

    args, plan = confirm_plan(rig)
    run = confirm_dialog(rig, plan, close=stop, stop=stop)
    with pytest.raises(Refused, match="session.exit_unverified"):
        successor_node.arm(*args, exit_run=run.run_id)
    assert not Ledger.inspect(rig.root, PROCESS_RESOURCE, rig.command)["settled"]
    assert not run.state["ok"] and len(rig.devices[1].calls) == 1


def use(rig, plan, *, skip_focus=False, delayed=False, decline=False):
    run = WindowRun(rig.root, placement(rig.slot, active=True), scenario="sample", scope=plan.purpose)
    history = RunHistory(run.directory / "history.sqlite3", run_id=run.run_id, versions={"v": 1},
                         fields=("element", "area", "changed", "transfer"))

    def read(packet):
        changed = (run.condition(FOCUS, FrameView(packet)) if plan.conditions else packet.pixels[0] == 6)
        return Observation(packet.frame_ref, dict(changed=changed))

    field = "successor_interruption" if isinstance(plan, PreparationWindow) else "launcher_interruption"
    with history, run.open(None, plan, markup_revision=NOW_REV, **{field: rig.incident}):
        program, commands = run.bind_program(revision=NOW_REV, operations=plan.capabilities,
                                              recognize=read, history=history, context={})
        action = (commands.focus(reason="focus") if plan.conditions else
                  commands.click(plan.operations[0], [0, 0, 1, 1], reason="start"))
        decision = Decision("unavailable") if decline else Decision("already_active") if skip_focus else action
        sent = program.step(lambda _: decision,
                            confirm=lambda v: v.values["changed"] and not delayed, timeout=1)
        run.record("send", sent)
        if skip_focus or decline:
            assert sent.status == "skipped" and not sent.command_id
        else:
            assert sent.status == "completed", sent
            proof = program.verify(timeout=1)
            run.record("verify", proof)
            assert proof.status == ("unconfirmed" if delayed else "confirmed"), proof
    if decline:
        run.fail(Refused(sent.reason))
        return run
    if delayed:
        run.fail(Refused("effect_not_observed"))
        return run
    run.complete(status="done", result={}, receipt={})
    return run


def handoff(rig, start):
    public = rig.root / "successor.json"
    public.write_text(json.dumps(asdict(start)))
    assert not any(word in public.read_text() for word in ("pid", "exe", "operator", "created_at"))
    return SessionHandoff.external(rig.root, placement(rig.slot), successor=public, interruption=rig.incident,
                                    title_prefix="Panel ", width=2, height=2, revision=NOW_REV)


def child_plan(rig, purpose, *, operation=None, element=None):
    plan = preparation_node.approve(rig.root, rig.command, hwnd=NEW.hwnd, title_prefix=NEW.title,
                                    revision=NOW_REV, observe=purpose == "observe", focus=purpose == "focus",
                                    operation=operation, element=element, backend="hid" if operation else None)
    assert plan.purpose == purpose
    assert WindowPlan.from_document(json.loads(json.dumps(asdict(plan)))) == plan
    return plan


def inspect_child(rig, plan):
    run = WindowRun(rig.root, placement(rig.slot), scenario="sample", scope="inspect")
    with run.open(None, plan, markup_revision=NOW_REV, successor_interruption=rig.incident):
        def recognize(packet):
            run.identify_frame(FrameView(packet))
            return Observation(packet.frame_ref, dict(visible=True))
        stage = ObservationStage("screen", recognize, ("visible",))
        sequence = run.bind_observations(revision=NOW_REV, stages=(stage,), versions={"v": 1}, context={})
        run.record("inspect", sequence.sample(1, timeout=1))
    run.complete(status="observed", result={}, receipt={})
    return run


@pytest.mark.parametrize("with_preparation", [True, False])
def test_confirmed_exit_launcher_and_external_child_restore_once_with_ancestral_stop(rig, with_preparation):
    stop(rig)
    focus = launcher_node.approve(rig.root, rig.command, **dict(PLAY, focus=True, operation=None, element=None, backend=None))
    first = use(rig, focus)
    plan = launcher_node.approve(rig.root, rig.command, **PLAY)
    assert WindowPlan.from_document(json.loads(json.dumps(asdict(plan)))) == plan
    trigger = use(rig, plan)
    assert rig.slot.device.calls == [STOP]
    assert [len(d.calls) for d in rig.devices] == [0, 1, 1]
    with pytest.raises(Refused, match="approval_used"):
        launcher_node.selected(rig.root, plan, LAUNCHER.hwnd)
    rig.now = 3500
    start = successor_node.observe(rig.root, rig.command, NEW.pid)
    assert successor_node.observe(rig.root, rig.command, NEW.pid) == start
    assert start.focus_run == first.run_id and start.trigger_run == trigger.run_id
    prior = []
    if with_preparation:
        inspect = inspect_child(rig, child_plan(rig, "observe"))
        active = use(rig, child_plan(rig, "focus"))
        dismiss = use(rig, child_plan(rig, "click", operation="notice.close", element="close"))
        select = use(rig, child_plan(rig, "click", operation="choose", element="panel"))
        assert [len(d.calls) for d in rig.devices] == [0, 1, 1, 0, 1, 1, 1]
        prior = [inspect.run_id, active.run_id, dismiss.run_id, select.run_id]
        start = successor_node.observe(rig.root, rig.command, NEW.pid)
        assert list(start.preparation_runs) == prior
        assert start.preparations[-1].command_id == select.last.command_id
        assert start.preparations[-1].frame_id == select.last.frame.frame_id
    transition = handoff(rig, start)
    assert set(transition.ancestors) == {rig.read.run_id, rig.exited.run_id, rig.original.run_id,
                                          first.run_id, trigger.run_id, *prior}
    request = SessionRequest.read(json.loads(json.dumps(asdict(transition.request))))
    draft = session_node.prepare(rig.root, request, valid_for_s=60, max_frames=2, wait_s=0, stopped=lambda: False)
    approved = session_node.issue(rig.root, draft)
    assert approved.instance_id == start.instance_id and not approved.operations
    run = SessionRun(rig.root, placement(rig.slot), scenario="sample", scope="ready")
    views = []

    def recognize(packet):
        views.append(FrameView(packet))
        return Observation(packet.frame_ref, dict(session_ready=True, session_mode="working"))

    with run.open(None, approved, handoff=transition, markup_revision=NOW_REV):
        stage = ObservationStage("ready", recognize, ("session_ready", "session_mode"))
        program = run.bind_observations(revision=NOW_REV, stages=(stage,), versions={"sample.notice": NOW_REV}, context={})
        result = program.sample(1, timeout=1)
        run.record("ready", result)
        run.qualify(views[-1])
    assert not run._history.closed
    run.complete(plan=approved, result={}, receipt={}, commit=lambda check: check() or "e" * 64)
    assert run._history.closed
    spec = dict(width=2, height=2)
    result = restored_binding(rig.root, run.run_id, placement(rig.slot), spec)
    assert result.spec["pid"] == NEW.pid and result.spec["created_at"] == NEW.created_at
    with pytest.raises(Refused, match="already_qualified"):
        child_plan(rig, "click", operation="other", element="another")
    assert set(prior).issubset(result.ancestors)
    (dismiss if with_preparation else trigger).stop.touch()
    with pytest.raises(Refused, match="execution.stopped"):
        restored_binding(rig.root, run.run_id, placement(rig.slot), spec)
    assert rig.slot.device.calls == [STOP]


@pytest.mark.parametrize("foreground", [False, True])
def test_launcher_can_skip_focus_only_if_owner_confirmed_this_frame(rig, monkeypatch, foreground):
    stop(rig)
    focus = launcher_node.approve(rig.root, rig.command, **dict(PLAY, focus=True, operation=None, element=None, backend=None))
    monkeypatch.setattr(FixtureDevice, "foreground", foreground)
    if not foreground:
        with pytest.raises(Refused, match="launcher_unconfirmed"):
            use(rig, focus, skip_focus=True)
        assert not any(d.calls for d in rig.devices)
        return
    skipped = use(rig, focus, skip_focus=True)
    trigger = use(rig, launcher_node.approve(rig.root, rig.command, **PLAY))
    assert [len(d.calls) for d in rig.devices] == [0, 0, 1]
    rig.now = 3500
    start = successor_node.observe(rig.root, rig.command, NEW.pid)
    assert start.focus_run == skipped.run_id and start.trigger_run == trigger.run_id
    assert skipped.run_id in handoff(rig, start).ancestors
    skipped.stop.touch()
    with pytest.raises(Refused, match="execution.stopped"):
        handoff(rig, start)


def test_recorded_revision_needs_history_and_an_unchanged_interruption(rig):
    interrupt(rig)
    original = rig.original
    with pytest.raises(Refused, match="evidence_revision_changed"):
        Interruption.recorded(rig.root, run_id=original.run_id, reference=REF, component="other")
    with pytest.raises(Refused, match="interruption_changed"):
        Interruption.recorded(rig.root, run_id=original.run_id, reference="e" * 64, component="sample.notice")
    request = original.directory / "verification-request.json"
    request.write_text(json.dumps(dict(original.state["verification_request"], revision=NOW_REV)))
    with pytest.raises(Refused, match="verification_mismatch"):
        Interruption.recorded(rig.root, run_id=original.run_id, reference=REF, component="sample.notice")
    assert not rig.slot.device.calls


def test_armed_exit_cannot_change_parent_instance_or_reuse_a_preexisting_process(rig, monkeypatch):
    stop(rig)
    with pytest.raises(Refused, match="approval_used"):
        successor_node.arm(rig.root, rig.anchor, rig.exited.state["grant"], rig.command)
    with pytest.raises(Refused, match="preexisting_process"):
        successor_node.observe(rig.root, rig.command, LAUNCHER.pid)
    rig.now = 3500
    with monkeypatch.context() as patch:
        patch.setattr(successor_node, "live_lineage", lambda *_: None)
        with pytest.raises(Refused, match="launcher_unproved"):
            successor_node.observe(rig.root, rig.command, NEW.pid)
    saved = rig.identity[LAUNCHER.pid]
    rig.identity[LAUNCHER.pid] = dict(saved, created_at=1005)
    with pytest.raises(Refused, match="launcher_changed"):
        successor_node.observe(rig.root, rig.command, NEW.pid)
    rig.identity[LAUNCHER.pid] = saved
    start = successor_node.observe(rig.root, rig.command, NEW.pid)
    assert not start.launcher_runs
    with pytest.raises(Refused, match="wrong_successor"):
        handoff(rig, replace(start, command_id=uuid4().hex))
    with pytest.raises(Refused, match="successor_changed"):
        successor_node.select_instance(rig.root, replace(start, successor_ref="9" * 64))
    with pytest.raises(Refused, match="approval_used"):
        launcher_node.approve(rig.root, rig.command, **PLAY)
    rig.identity[NEW.pid] = dict(rig.identity[NEW.pid], created_at=3001)
    with pytest.raises(Refused, match="successor_changed"):
        successor_node.select_instance(rig.root, start)
    assert rig.slot.device.calls == [STOP]


def rejected_trigger(rig, plan, monkeypatch, code="window.covered"):
    def covered(*args):
        raise Refused(code)
    run = WindowRun(rig.root, placement(rig.slot, active=True), scenario="sample", scope="trigger")
    history = RunHistory(run.directory / "history.sqlite3", run_id=run.run_id, versions={"v": 1})
    with monkeypatch.context() as patch:
        patch.setattr(FixtureDevice, "validate", covered)
        with history, run.open(None, plan, markup_revision=NOW_REV, launcher_interruption=rig.incident):
            program, commands = run.bind_program(revision=NOW_REV, operations=plan.capabilities,
                                                recognize=lambda packet: Observation(packet.frame_ref, {}),
                                                history=history, context={})
            action = commands.click(plan.operations[0], [0, 0, 1, 1], reason="observed")
            step = program.step(lambda _: action, confirm=lambda v: True, timeout=1)
            run.record("send", step)
            assert step.status == "rejected" and step.reason == code and not rig.devices[-1].calls
    run.fail(Refused(code))
    return run


def test_launcher_initial_admission_uses_the_same_immutable_document_for_release_and_family(rig):
    from runtime.host_execution.window_plan import plan_admission
    from runtime.host_execution.protocol import digest

    stop(rig)
    for fields in (dict(PLAY, focus=True, operation=None, element=None, backend=None), PLAY):
        plan = launcher_node.approve(rig.root, rig.command, **fields)
        document = json.loads(json.dumps(asdict(plan)))
        assert document.pop("trigger_refusals") == []
        assert WindowPlan.from_document(document) == plan
        assert plan.release == "launcher.1." + digest(document)
        rights = tuple(digest(op) for op in document.pop("capabilities"))
        admission = plan_admission(plan, "a" * 32)
        assert admission.family == digest(document) and admission.rights == rights
        if plan.conditions:
            use(rig, plan)


def test_late_effect_links_settled_receipt_only_and_keeps_stop(rig, monkeypatch):
    from runtime.host_execution import reconcile
    from runtime.host_execution.late_effect import attach_review
    from runtime.host_execution.protocol import DESKTOP_RESOURCE
    from runtime.host_execution.review_node import ReviewService
    from runtime.host_execution.review_policy import POLICY

    stop(rig)
    plan = launcher_node.approve(rig.root, rig.command, **PLAY)
    run = use(rig, plan, delayed=True)
    rig.now = 3500
    history = [(run.directory / name) for name in ("status.json", "history.sqlite3")]
    original = [p.read_bytes() for p in history]
    with pytest.raises(Refused, match="command_review_required"):
        successor_node.observe(rig.root, rig.command, NEW.pid)
    key = rig.root / "review"
    reconcile.prepare_assignment(key, node=OLD.node, resource=DESKTOP_RESOURCE, operator="reviewer",
                                 permission="reconcile", duration_s=60)
    (key / POLICY).replace(rig.root / POLICY)
    channel = ReviewService(rig.root, assigned=(OLD.node, DESKTOP_RESOURCE))
    operator = reconcile.Operator(key / "operator.json")
    params = dict(grant=run.state["grant"], command_id=run.state["command_id"])
    row = operator.exchange(channel, "inspect", params)
    with pytest.raises(Refused, match="effect_changed"):
        attach_review(run.directory, row, rig.root)
    evidence = dict(kind="frame", instance_id=plan.instance_id, slot=plan.slot, node=plan.node,
                    clock="recording", timestamp_origin="sequence", reference="later", frame_id="fresh.9",
                    captured_at_ns=row["receipt"]["evidence"]["boundary_ns"] + 500,
                    xxh3_128="2" * 32, artifact_sha256="3" * 64)
    request = reconcile.decision(row, outcome="effect_confirmed", reason="observed", evidence=evidence)
    settled = operator.exchange(channel, "decide", request)
    successor = successor_node.observe(rig.root, rig.command, NEW.pid)
    with pytest.raises(Refused, match="no_plan"):
        handoff(rig, successor)
    monkeypatch.setattr(reconcile, "frame_evidence", lambda *_: dict(evidence, frame_id="wrong"))
    with pytest.raises(Refused, match="wrong_observation"):
        attach_review(run.directory, settled, rig.root)
    monkeypatch.setattr(reconcile, "frame_evidence", lambda *_: evidence)
    proof = attach_review(run.directory, settled, rig.root)
    assert proof == attach_review(run.directory, settled, rig.root)
    assert not proof["input_authorized"] and not proof["retry_permitted"]
    assert run.run_id in handoff(rig, successor).ancestors
    assert [p.read_bytes() for p in history] == original
    assert sum(len(d.calls) for d in rig.devices) == 1
    run.stop.touch()
    with pytest.raises(Refused, match="execution.stopped"):
        handoff(rig, successor)


def test_rejected_trigger_requires_both_journals_and_keeps_stop_after_success(rig, monkeypatch):
    stop(rig)
    active = use(rig, launcher_node.approve(rig.root, rig.command, **dict(
        PLAY, focus=True, operation=None, element=None, backend=None)))
    first = launcher_node.approve(rig.root, rig.command, **PLAY)
    failed = rejected_trigger(rig, first, monkeypatch)
    assert failed.state["stop_report"]["command_id"] is None
    original = successor_node._private(rig.root, rig.command) / "trigger.json"
    initial = original.read_bytes()
    with pytest.raises(Refused, match="approval_used"):
        launcher_node.approve(rig.root, rig.command, **PLAY)
    with pytest.raises(Refused, match="launcher_changed"):
        launcher_node.approve(rig.root, rig.command, after_rejection=failed.run_id,
                              **dict(PLAY, element="another"))
    plan = launcher_node.approve(rig.root, rig.command, after_rejection=failed.run_id, **PLAY)
    assert WindowPlan.from_document(json.loads(json.dumps(asdict(plan)))) == plan
    assert plan.release != first.release and plan.trigger_refusals[0].run_id == failed.run_id
    with pytest.raises(Refused, match="invalid_rejection"):
        use(rig, replace(plan, trigger_refusals=(replace(plan.trigger_refusals[0], proof="e" * 64),)))
    with pytest.raises(Refused, match="approval_used"):
        launcher_node.selected(rig.root, first, LAUNCHER.hwnd)
    sent = use(rig, plan)
    assert original.read_bytes() == initial and failed.run_id in sent.state["launcher"]["ancestors"]
    assert sum(len(d.calls) for d in rig.devices) == 2  # one focus, one click
    with pytest.raises(Refused):
        launcher_node.approve(rig.root, rig.command, after_rejection=sent.run_id, **PLAY)
    rig.now = 3500
    successor = successor_node.observe(rig.root, rig.command, NEW.pid)
    assert successor.launcher_runs == (active.run_id, failed.run_id, sent.run_id)
    assert failed.run_id in handoff(rig, successor).ancestors
    failed.stop.touch()
    with pytest.raises(Refused, match="stopped"):
        handoff(rig, successor)


def test_trigger_accepts_a_verified_refusal_without_code_whitelist(rig, monkeypatch):
    stop(rig)
    plan = launcher_node.approve(rig.root, rig.command, **PLAY)
    failed = rejected_trigger(rig, plan, monkeypatch, "window.target_changed")
    ready = launcher_node.approve(rig.root, rig.command, after_rejection=failed.run_id, **PLAY)
    assert ready.trigger_refusals[-1].run_id == failed.run_id
    assert not any(d.calls for d in rig.devices)


def test_preflight_refusal_leaves_the_only_trigger_available_until_a_grant_exists(rig):
    stop(rig)
    plan = launcher_node.approve(rig.root, rig.command, **PLAY)
    rig.busy = True
    with pytest.raises(Refused, match="operator_active"):
        use(rig, plan)
    assert not any(d.calls for d in rig.devices)
    rig.busy = False
    use(rig, plan)
    with pytest.raises(Refused, match="approval_used"):
        use(rig, plan)
    assert sum(len(d.calls) for d in rig.devices) == 1


def test_interrupted_launcher_cannot_dispatch_or_authorize_a_second_attempt(rig):
    stop(rig)
    plan = launcher_node.approve(rig.root, rig.command, **PLAY)
    with pytest.raises(Refused, match="invalid_launcher"):
        replace(plan, capabilities=(replace(plan.capabilities[0], max_uses=None),))
    rig.original.stop.touch()
    with pytest.raises(Refused, match="execution.stopped"):
        use(rig, plan)
    assert not any(d.calls for d in rig.devices)
    assert rig.slot.device.calls == [STOP]


def test_successor_steps_cannot_be_substituted_reordered_omitted_or_replayed(rig):
    stop(rig)
    rig.now = 3500
    initial = successor_node.observe(rig.root, rig.command, NEW.pid)
    assigned = child_plan(rig, "click", operation="first", element="a")
    competing = child_plan(rig, "click", operation="other", element="b")
    wrong = replace(assigned.capabilities[0], max_uses=None)
    with pytest.raises(Refused, match="invalid_preparation"):
        replace(assigned, capabilities=(wrong,))
    run = use(rig, assigned)
    for plan in (assigned, competing):
        with pytest.raises(Refused, match="approval_used"):
            use(rig, plan)
    for name, element in (("first", "b"), ("other", "a")):
        assert child_plan(rig, "click", operation=name, element=element).release != assigned.release
    with pytest.raises(Refused, match="successor_changed"):
        successor_node.select_instance(rig.root, initial)
    current = successor_node.observe(rig.root, rig.command, NEW.pid)
    altered = replace(current.preparations[0], command_id=uuid4().hex)
    with pytest.raises(Refused, match="preparation_changed"):
        handoff(rig, replace(current, preparations=(altered,)))
    run.stop.touch()
    with pytest.raises(Refused, match="execution.stopped"):
        use(rig, child_plan(rig, "click", operation="second", element="b"))
    assert sum(len(device.calls) for device in rig.devices) == 1


@pytest.mark.parametrize("decline", [False, True])
def test_fresh_application_decision_after_nondispatch(rig, decline):
    stop(rig)
    rig.now = 3500
    successor_node.observe(rig.root, rig.command, NEW.pid)
    old = child_plan(rig, "click", operation="choose", element="a") if decline else child_plan(rig, "focus")
    failed = use(rig, old, decline=True)
    assert failed.state["stop_report"]["command_id"] is None and not any(d.calls for d in rig.devices)
    current = successor_node.observe(rig.root, rig.command, NEW.pid)
    assert current.preparations[-1].command_id is None and failed.run_id in handoff(rig, current).ancestors
    with pytest.raises(Refused, match="approval_used"):
        use(rig, old)
    fresh = child_plan(rig, "focus")
    assert fresh.release != old.release
    use(rig, fresh)
    assert sum(len(d.calls) for d in rig.devices) == 1
    failed.stop.touch()
    with pytest.raises(Refused, match="execution.stopped"):
        handoff(rig, successor_node.observe(rig.root, rig.command, NEW.pid))


def test_unconfirmed_selection_never_authorizes_a_second_step_or_export(rig):
    stop(rig)
    rig.now = 3500
    successor_node.observe(rig.root, rig.command, NEW.pid)
    plan = child_plan(rig, "click", operation="choose", element="panel")
    use(rig, plan, delayed=True)
    with pytest.raises(Refused, match="command_review_required"):
        successor_node.observe(rig.root, rig.command, NEW.pid)
    with pytest.raises(Refused, match="command_review_required"):
        child_plan(rig, "click", operation="later", element="new")
    assert sum(len(d.calls) for d in rig.devices) == 1


@pytest.mark.parametrize("recorded", [False, True])
def test_owner_can_recheck_only_the_same_existing_child_once_after_a_confirmed_trigger(rig, monkeypatch, recorded):
    stop(rig)
    command = use(rig, launcher_node.approve(rig.root, rig.command, **PLAY))
    rig.now = 3500
    args = rig.root, rig.command, NEW.pid
    before = successor_node.observe(*args) if recorded else None
    original = successor_node._private(rig.root, rig.anchor)
    anchor = (original / "anchor.json").read_bytes()
    with pytest.raises(Refused, match="anchor_changed"):
        successor_node.recheck_successor(*args, valid_for_s=60)
    now = json.loads(anchor)["expires_at"] + 1
    monkeypatch.setattr(successor_node, "time", lambda: now)
    with pytest.raises(Refused, match="anchor_changed"):
        successor_node.observe(*args)
    rig.identity[LAUNCHER.pid]["created_at"] += 1
    with pytest.raises(Refused, match="launcher_changed"):
        successor_node.recheck_successor(*args, valid_for_s=60)
    rig.identity[LAUNCHER.pid]["created_at"] -= 1
    rig.identity[NEW.pid]["created_at"] = rig.now = (now + 11644473600) * 10_000_000
    with pytest.raises(Refused, match="late_birth"):
        successor_node.recheck_successor(*args, valid_for_s=60)
    rig.identity[NEW.pid]["created_at"] = NEW.created_at
    start = successor_node.recheck_successor(*args, valid_for_s=60)
    assert (not recorded or start == before) and start == successor_node.observe(*args)
    assert (original / "anchor.json").read_bytes() == anchor
    assert command.run_id in handoff(rig, start).ancestors
    assert child_plan(rig, "observe").expires_at == now + 60
    with pytest.raises(Refused, match="approval_used"):
        successor_node.recheck_successor(*args, valid_for_s=60)
    with pytest.raises(Refused, match="anchor_changed"):
        launcher_node.approve(rig.root, rig.command, **PLAY)
    assert sum(len(d.calls) for d in rig.devices) == 1
    now += 60
    with pytest.raises(Refused, match="anchor_changed"):
        successor_node.select_instance(rig.root, start)
    (original / "STOP").touch()
    with pytest.raises(Refused, match="execution.stopped"):
        successor_node.select_instance(rig.root, start)


def test_replacement_is_explicit_pinned_to_the_verified_birth_and_does_not_change_the_anchor(rig, monkeypatch):
    from runtime.host_execution.successor_image import ImageUpdate

    stop(rig)
    use(rig, launcher_node.approve(rig.root, rig.command, **PLAY))
    root = successor_node._private(rig.root, rig.anchor)
    before = (root / "anchor.json").read_bytes()
    rig.now = 3500
    replacement = "1" * 64
    def image(proc):
        return replacement if proc["pid"] == NEW.pid else proc["image"]
    monkeypatch.setattr(successor_node, "_image", image)
    args = rig.root, rig.command, NEW.pid
    with pytest.raises(Refused, match="program_changed"):
        successor_node.observe(*args)
    expected = ImageUpdate("b" * 64, "c" * 64)
    def accept(anchor, target, request):
        assert request == expected and anchor["application_image"] == PANEL.executable and target["pid"] == NEW.pid
        return dict(image=replacement, **asdict(request))
    monkeypatch.setattr(successor_node, "pin", accept)
    successor = successor_node.recheck_successor(*args, valid_for_s=60, update=expected)
    assert successor == successor_node.observe(*args)
    assert (root / "anchor.json").read_bytes() == before
    assert successor_node.select_instance(rig.root, successor) == (NEW.pid, NEW.created_at)
    assert child_plan(rig, "observe").successor == successor
    with pytest.raises(Refused, match="approval_used"):
        successor_node.recheck_successor(*args, valid_for_s=60, update=expected)
    replacement = "2" * 64
    with pytest.raises(Refused, match="successor_changed"):
        successor_node.select_instance(rig.root, successor)
    assert sum(len(d.calls) for d in rig.devices) == 1


def test_update_rejects_wrong_path_file_or_signer(tmp_path, monkeypatch):
    from hashlib import sha256
    from runtime.host_execution import successor_image as image

    pytest.importorskip("win32file")
    first = tmp_path / "application.exe"
    first.write_bytes(b"fixture")
    other = tmp_path / "other" / first.name
    other.parent.mkdir()
    other.write_bytes(b"fixture")
    sha = sha256(first.read_bytes()).hexdigest()
    anchor = dict(previous=dict(image=str(first)), application_image="a" * 64)
    target = dict(image=str(other))
    approval = image.ImageUpdate(sha, "b" * 64)
    monkeypatch.setattr(image, "_signer", lambda path: approval.signer_sha256)
    with pytest.raises(Refused, match="wrong_update_path"):
        image.pin(anchor, target, approval)
    target = anchor["previous"]
    with pytest.raises(Refused, match="wrong_update_hash"):
        image.pin(anchor, target, replace(approval, sha256="d" * 64))
    with pytest.raises(Refused, match="wrong_update_signer"):
        image.pin(anchor, target, replace(approval, signer_sha256="e" * 64))
    pinned = image.pin(anchor, target, approval)
    assert pinned["sha256"] == sha and pinned["signer_sha256"] == approval.signer_sha256
    with pytest.raises(Refused, match="unchanged_image"):
        image.pin(dict(anchor, application_image=pinned["image"]), target, approval)


def test_successor_uses_the_original_local_deadline_and_stop(rig):
    stop(rig)
    rig.now = 3500
    successor_node.observe(rig.root, rig.command, NEW.pid)
    plan = child_plan(rig, "observe")
    with pytest.raises(Refused, match="anchor_changed"):
        preparation_node.check_active(rig.root, replace(plan, expires_at=plan.expires_at + 1))
    (successor_node._private(rig.root, rig.anchor) / "STOP").touch()
    with pytest.raises(Refused, match="execution.stopped"):
        inspect_child(rig, plan)
    assert not any(d.calls for d in rig.devices)


def test_title_may_return_to_the_previous_subject_only_after_delivery(rig):
    stop(rig)
    rig.now = 3500
    successor_node.observe(rig.root, rig.command, NEW.pid)
    plan = child_plan(rig, "click", operation="choose", element="panel")
    transient = replace(NEW, title="Panel")
    check = preparation_node._same_or_restored
    with pytest.raises(Refused, match="target_changed"):
        check(rig.root, plan, transient, NEW, delivered=False)
    with pytest.raises(Refused, match="target_changed"):
        check(rig.root, plan, transient, replace(NEW, hwnd=18), delivered=True)
    with pytest.raises(Refused, match="subject_changed"):
        check(rig.root, plan, transient, replace(NEW, title="Panel B"), delivered=True)
    check(rig.root, plan, transient, NEW, delivered=True)
