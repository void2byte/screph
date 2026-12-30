"""Recover a closed application lease on the same restored window. No OS, SSH or real inputs."""

from contextlib import ExitStack
from dataclasses import replace
from time import perf_counter_ns
from uuid import uuid4

import pytest

from runtime.host_capture.publisher import FramePublisher
from runtime.host_execution import window_route
from runtime.host_execution.application import WindowRun
from runtime.host_execution.attempt_owner import OwnerAttempt
from runtime.host_execution.continuation import ScenarioProgress
from runtime.host_execution.liveness import ControlLoss, InterlockedDevice
from runtime.host_execution.owner import ExecutionNode
from runtime.host_execution.protocol import Refused
from runtime.host_execution.recovery import ApplicationIssue
from runtime.host_execution.testing import connect
from runtime.host_execution.window_plan import CLICK, RESOURCE, WindowOperation
from runtime.program.history import RunHistory
from runtime.program.session import Observation, ObservationRefused
from tests.test_runtime_continuation import LOSS, PLAN, READ, REVISION, SCOPE, definition, restored
from tests.test_runtime_host_capture import Tape


class HostExit(BaseException):
    """Stop the caller without updating terminal status or its checkpoint."""


@pytest.fixture
def initial_line(tmp_path, monkeypatch):
    from runtime.host_execution.ledger import journal_directory
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "owner"))
    site = journal_directory()
    placement = replace(READ, resource=RESOURCE)
    operations = tuple(WindowOperation(key, CLICK, key, order=i) for i, key in enumerate(("open", "choose")))
    plan = replace(PLAN, backend="hid", height=2, capabilities=operations)
    effects = []

    def fixture(route, rid, assigned):
        tape = Tape()
        tape.spec = replace(tape.spec, kind="window")
        publisher = FramePublisher(tape, node=plan.node, slot=plan.slot, session_id="session", encoding="raw",
                                   clock="recording", timestamp_origin="sequence")

        class Device(InterlockedDevice):
            signal = None
            resource, operations = assigned.resource, assigned.operations

            def control_loss(self):
                return self.signal

            def validate(self, operation, arguments, binding):
                if operation == "choose" and route == "stale_admission":
                    raise Refused("execution.frame_expired")
                if operation == "choose" and route == "owner_stop":
                    node.watch.stop()
                    raise Refused("no_frame")
                if operation == "choose" and route in ("window.operator_active",):
                    self.signal = ControlLoss(route, perf_counter_ns())
                    raise Refused(route)
                next(op for op in assigned.capabilities if op.name == operation).placement(arguments, binding)

            def perform(self, operation, arguments, binding, checkpoint):
                from runtime.host_execution.protocol import Interrupted

                checkpoint("applying")
                effects.append(operation)
                if route in ("partial", "held"):
                    self.signal = ControlLoss("window.operator_active", perf_counter_ns())
                    raise Interrupted("window.operator_active", "applying",
                                      "confirmed" if route == "partial" else "unknown")
                return "confirmed"

            def close(self):
                pass

            cancel = close

        def clock():
            expire_at = {"stale_before": 3, "stale_after": 2}.get(route)
            return tape.frames * 100 + (85 if tape.frames == expire_at else 5)

        admission = OwnerAttempt(site, assigned, rid)
        node = ExecutionNode(site, resource=assigned.resource, run=rid, release=assigned.release,
                             open_pair=lambda _: (publisher, Device()), instance_id=assigned.instance_id,
                             admission=admission, clock_ns=clock)
        return connect(node, lose_receipt=route == "lost_receipt")

    review_channel = window_route.review_attempt

    def query(route, rid, assigned, *, resolve):
        if route is not None:
            return review_channel(route, rid, assigned, resolve=resolve)
        return OwnerAttempt(site, assigned, rid).inspect(resolve=resolve)

    monkeypatch.setattr(window_route, "open_window", fixture)
    monkeypatch.setattr(window_route, "review_attempt", query)

    def track(assignment):
        return ScenarioProgress(placement, assignment, **SCOPE, definition=definition(tmp_path, job="panel"),
                                parameters={"revision": 1})

    def run(progress, mode):
        current = WindowRun(tmp_path, placement, **SCOPE)
        if progress.resume:
            current.link_session(progress.ancestors)
        current.track(progress)
        history = RunHistory(current.directory / "history.sqlite3", run_id=current.run_id,
                             versions={"markup": "v1"}, fields=("done",))

        def recognize(packet):
            if mode == "interruption":
                raise ObservationRefused("line.down")
            if mode == "before":
                raise HostExit()
            return Observation(packet.frame_ref, dict(done=mode != "changed"))

        def record(step):
            current.record("check", step)
            if ((mode == "after" and step.status == "confirmed")
                    or (mode == "unsettled" and step.status == "completed")):
                raise HostExit()

        try:
            with history, current.open(mode, progress.plan, markup_revision=REVISION):
                program, commands = current.bind_program(revision=REVISION, operations=operations, recognize=recognize,
                                                         history=history, context={"cycle": "panel"})
                for unit in plan.operations:
                    def decide(observation):
                        assert unit not in effects
                        return commands.click(unit, (0, 0, 1, 1), reason="required")

                    step = current.run_unit(unit, program, decide, lambda obs: obs.values["done"], record)
                    if step.status in ("blocked", "rejected", "unknown"):
                        break
                    current.finish_unit(unit)
                    if mode == "finished":
                        raise HostExit()
        except HostExit:
            assert not current.state["terminal"]
            return current
        if mode in ("window.operator_active", "partial", "held", "owner_stop"):
            current.fail(Refused("no_frame"))
        elif mode == "stale_admission":
            current.fail(ValueError())
        elif mode == "interruption":
            current.fail(Refused("line.down"), issues={"line.down": ApplicationIssue.CLIENT_DISCONNECTED},
                         interruption=LOSS)
        elif mode == "write_error":
            with pytest.raises(Refused, match="window.receipt_unwritten") as error:
                current.complete(status="confirmed", result={}, receipt={})
            current.fail(error.value)
        else:
            current.complete(status="confirmed", result={}, receipt={})
        return current

    return plan, track, run, effects, site


@pytest.fixture
def line(tmp_path, initial_line):
    plan, track, run, effects, site = initial_line
    before = run(track(plan), "interruption")
    session = restored(tmp_path, before, 200)

    def prepare(review=None, *, separate=False):
        progress = track(replace(plan, created_at=200))
        progress.restore(session, None if separate else before.run_id, revision=REVISION, review_run=review)
        return progress

    return prepare, run, effects, site


@pytest.mark.parametrize("cut", ["before", "after", "finished", "unsettled"])
def test_crash_recovers_only_the_settled_suffix(line, cut):
    prepare, run, effects, site = line
    failed = run(prepare(), cut)
    # No effect had been confirmed in the original run. The later attempt still owns this work.
    with pytest.raises(Refused, match="resume.required"):
        prepare(separate=True)
    with pytest.raises(Refused, match="resume.already_claimed"):
        prepare()
    with pytest.raises(Refused, match="resume.wrong_attempt"):
        prepare(uuid4().hex)
    if cut == "unsettled":
        with pytest.raises(Refused, match="resume.command_review_required"):
            prepare(failed.run_id).resolve(None)
        assert effects == ["open"]
        _review_delivered(site, failed)
    result = prepare(failed.run_id).resolve(None)
    assert result["status"] == "released" and not result["input_authorized"]
    fresh = prepare()
    assert fresh.plan.operations == (("open", "choose") if cut == "before" else ("choose",))
    latest = run(fresh, "lost_receipt")
    assert latest.state["ok"] and latest.state["progress"]["next"] is None
    assert effects == ["open", "choose"]
    if cut != "before":
        assert latest.state["events"][0]["reason"] == "resume.verified"
        assert result["reconciled"][0]["id"] == failed.state["events"][0]["command_id"]
    assert sum(e["status"] == "unknown" for e in latest.state["events"]) == 1
    with pytest.raises(Refused, match="already_claimed"):
        prepare()


def _review_delivered(site, failed):
    from runtime.host_execution.reconcile import Operator, decision, prepare_assignment, receiver_evidence
    from runtime.host_execution.review_node import ReviewService
    from runtime.host_execution.review_policy import POLICY

    key = site / "operator"
    prepare_assignment(key, node=PLAN.node, resource=RESOURCE, operator="reviewer", permission="reconcile", duration_s=60)
    (key / POLICY).replace(site / POLICY)
    channel = ReviewService(site, assigned=(PLAN.node, RESOURCE))
    operator = Operator(key / "operator.json")
    cid = failed.state["events"][0]["command_id"]
    snapshot = operator.exchange(channel, "inspect", dict(grant=failed.state["grant"], command_id=cid))
    assert snapshot["origin"]["run_id"] == failed.run_id and not snapshot["settled"]
    outcome = "effect_confirmed"
    record = dict(command_id=cid, node=PLAN.node, resource=RESOURCE, instance_id=snapshot["origin"]["instance_id"],
                  reference="fixture.confirmed", outcome=outcome)
    request = decision(snapshot, outcome=outcome, reason="fixture.observed",
                       evidence=receiver_evidence(snapshot, record, outcome))
    assert operator.exchange(channel, "decide", request)["settled"]


def test_a_changed_postcondition_stops_the_remaining_command(line):
    prepare, run, effects, _ = line
    failed = run(prepare(), "after")
    prepare(failed.run_id).resolve(None)
    with pytest.raises(Refused, match="resume.state_changed"):
        run(prepare(), "changed")
    assert effects == ["open"]


@pytest.mark.parametrize(("cut", "birth"), [("before", 100), ("after", 100), ("unsettled", 200), ("finished", 200)])
def test_first_crash_preserves_the_original_history_and_proves_the_suffix(tmp_path, initial_line, cut, birth):
    from runtime.host_execution.start_recovery import resolve_start

    plan, track, run, effects, site = initial_line
    failed = run(track(plan), cut)
    original = failed.status.read_bytes()
    with pytest.raises(Refused, match="resume.start_review_required"):
        run(track(plan), "before")

    def inspect():
        return resolve_start(track(plan), None, failed.run_id, interruption=LOSS)

    if cut == "unsettled":
        with pytest.raises(Refused, match="resume.command_review_required"):
            inspect()
        assert effects == ["open"]
        _review_delivered(site, failed)
    result = inspect()
    assert result["next"] == "restore_session" and not result["input_authorized"]
    assert inspect() == result and failed.status.read_bytes() == original
    session = restored(tmp_path, failed, birth)
    assert session.interruption["checkpoint_ref"] == result["checkpoint_ref"]
    task = track(replace(plan, created_at=birth))
    task.restore(session, failed.run_id, revision=REVISION)
    assert task.plan.operations == (("open", "choose") if cut == "before" else ("choose",))
    latest = run(task, "lost_receipt")
    assert latest.state["ok"] and effects == ["open", "choose"]
    assert latest.state["progress"]["interrupted_ns"] == result["progress"]["interrupted_ns"]
    assert not (tmp_path / "private" / "active-scenario.json").exists()


def test_initial_review_refuses_changed_status_and_ancestor_stop(tmp_path, initial_line):
    from runtime.host_execution.start_recovery import resolve_start

    plan, track, run, effects, _ = initial_line
    failed = run(track(plan), "after")
    resolve_start(track(plan), None, failed.run_id, interruption=LOSS)
    failed.stop.touch()
    with pytest.raises(Refused, match="execution.stopped"):
        restored(tmp_path, failed, 100)
    failed.stop.unlink()
    failed._publish(reason="changed")
    with pytest.raises(Refused, match="resume.start_changed"):
        restored(tmp_path, failed, 100)
    assert effects == ["open"]


@pytest.mark.parametrize("cut", ["before_draft", "before_offer", "lost_offer"])
def test_visible_draft_always_has_reviewable_admission(tmp_path, monkeypatch, initial_line, cut):
    from runtime.host_execution.scenario_store import ScenarioDefinition
    from runtime.host_execution.start_recovery import resolve_start

    plan, track, _, effects, site = initial_line
    task = track(plan)
    workspace = task.definition.workspace
    caller = WindowRun(tmp_path, task.placement, **SCOPE)
    caller.track(task)
    begin = ScenarioDefinition.begin

    def publish(self, *args):
        if cut == "before_draft":
            raise HostExit
        result = begin(self, *args)
        if cut == "before_offer":
            raise HostExit
        return result

    def disconnected(*args):
        assert cut == "lost_offer"
        raise Refused("execution.disconnected")

    with monkeypatch.context() as patch:
        patch.setattr(ScenarioDefinition, "begin", publish)
        patch.setattr(window_route, "open_window", disconnected)
        try:
            with caller.open(None, plan, markup_revision=REVISION):
                pytest.fail("the offer must not reach the device")
        except HostExit:
            assert not caller.state["terminal"]
        except Refused as error:
            assert error.code == "execution.disconnected"
            caller.fail(error)
            assert caller.state["attempt_recovery"] == dict(next="resolve_start", attempt_run=caller.run_id,
                                                            retry_permitted=False)
    assert not effects
    if cut == "before_draft":
        assert ScenarioDefinition.pending(workspace) is None
        return
    original = caller.status.read_bytes()
    assert ScenarioDefinition.pending(workspace) == caller.run_id
    owner = OwnerAttempt(site, plan, caller.run_id)
    with pytest.raises(Refused, match="resume.no_owner_record"):
        owner.inspect()
    review = resolve_start(track(plan), None, caller.run_id, interruption=None)
    assert review["next"] == "prepare_initial_plan" and review["reason"] == "resume.fenced"
    assert not review["retry_permitted"] and caller.status.read_bytes() == original
    assert ScenarioDefinition.pending(workspace) is None
    with ExitStack() as stack, pytest.raises(Refused, match="resume.already_claimed"):
        owner.reserve(stack)


def test_late_review_does_not_prevent_restoration(tmp_path, monkeypatch, initial_line):
    from runtime.host_execution import attempts
    from runtime.host_execution.start_recovery import check_pending, resolve_start

    plan, track, run, effects, _ = initial_line
    task = track(plan)
    crashed = run(task, "finished")
    activity = task.journal.entries()[0].last_activity_ns
    monkeypatch.setattr(attempts, "time_ns", lambda: activity + 3_600_000_000_000)
    result = resolve_start(track(plan), None, crashed.run_id, interruption=LOSS)
    assert result["next"] == "restore_session" and effects == ["open"]
    session = restored(tmp_path, crashed, 100)
    check_pending(task.definition.workspace, session.interruption)
    track(plan).restore(session, crashed.run_id, revision=REVISION)


def test_first_grant_review_in_a_separate_window_kit(tmp_path, initial_line):
    """The real frames lane can inspect a closed simulated effect with no WGC or input worker."""
    from dataclasses import asdict
    import json
    from pathlib import Path
    import sys
    from zipfile import ZipFile

    from runtime.host_execution.start_recovery import resolve_start
    from scripts.dev.build_executor_node import build

    if sys.platform != "win32":
        pytest.skip("LocalWindow runs the Windows kit")
    pytest.importorskip("zenoh")
    plan, track, run, effects, _ = initial_line
    failed = run(track(plan), "after")
    kit = tmp_path / "kit"
    archive = tmp_path / "window-node.zip"
    build(archive, window=True)
    with ZipFile(archive) as source:
        source.extractall(kit)
    route = window_route.LocalWindow(plan.node, kit, Path(sys.executable), "warp", plan.resource)
    approval = kit / "window-plan.json"
    changed = replace(plan, created_at=plan.created_at + 1)
    approval.write_text(json.dumps(asdict(changed)), encoding="utf-8")
    with pytest.raises(Refused, match="window.plan_changed"):
        resolve_start(track(plan), route, failed.run_id, interruption=LOSS)
    approval.write_text(json.dumps(asdict(plan)), encoding="utf-8")
    decision = resolve_start(track(plan), route, failed.run_id, interruption=LOSS)
    assert decision["status"] == "released" and decision["next"] == "restore_session"
    assert decision["reconciled"][0]["id"] == failed.state["events"][0]["command_id"]
    assert decision["progress"]["next"] == "choose" and effects == ["open"]


@pytest.mark.parametrize("cut", ["exit_before", "exit_after", "write_error"])
def test_all_effects_accounted_even_when_final_receipt_is_lost(monkeypatch, initial_line, cut):
    from runtime.host_execution import application
    from runtime.host_execution.start_recovery import resolve_start

    plan, track, run, effects, _ = initial_line
    task = track(plan)
    workspace = task.definition.workspace
    write = application.write_document

    def stop_at_receipt(path, data):
        if path.name != "receipt.json":
            return write(path, data)
        if cut == "write_error":
            raise OSError("no space")
        if cut == "exit_after":
            write(path, data)
        raise HostExit

    with monkeypatch.context() as patch:
        patch.setattr(application, "write_document", stop_at_receipt)
        if cut == "write_error":
            interrupted = run(task, cut)
            assert interrupted.state["attempt_recovery"]["next"] == "resolve_start"
        else:
            with pytest.raises(HostExit):
                run(task, "end")
    rid = task.definition.pending(workspace)
    assert rid == task.admission.run
    decision = resolve_start(track(plan), None, rid, interruption=LOSS)
    assert decision["next"] == "effects_accounted" and not decision["input_authorized"]
    assert effects == [point["unit"] for point in decision["completed"]] == ["open", "choose"]
    assert len({c["id"] for c in decision["reconciled"]}) == 2
    assert task.definition.pending(workspace) is None


@pytest.mark.parametrize("cut", ["stale_before", "stale_admission", "stale_after"])
def test_slow_frames_continue_while_a_recorded_admission_refusal_preserves_work(tmp_path, initial_line, cut):
    from runtime.host_execution.start_recovery import resolve_start

    plan, track, run, effects, site = initial_line
    failed = run(track(plan), cut)
    state = failed.state
    if cut != "stale_admission":
        assert state["ok"] and effects == ["open", "choose"]
        return
    assert state["reason"] == "execution.frame_expired"
    assert state["status"] == "blocked" and state["notice"] and effects == ["open"]
    assert state["attempt_recovery"]["next"] == "resolve_start"
    with pytest.raises(Refused, match="resume.start_review_required"):
        run(track(plan), "before")
    result = resolve_start(track(plan), None, failed.run_id, interruption=LOSS)
    assert result["next"] == "restore_session" and not result["input_authorized"]
    remaining = track(plan)
    remaining.restore(restored(tmp_path, failed, plan.created_at), failed.run_id, revision=REVISION)
    assert remaining.plan.operations == ("choose",)
    assert run(remaining, "normal").state["ok"] and effects == ["open", "choose"]


def test_confirmed_owner_stop_takes_precedence_over_a_missing_frame(initial_line):
    plan, track, run, effects, _ = initial_line
    stopped = run(track(plan), "owner_stop")
    assert not stopped.stop.exists() and stopped.state["stop_report"]["reason"] == "execution.stopped"
    assert stopped.state["status"] == "stopped" and stopped.state["reason"] == "execution.stopped"
    assert "attempt_recovery" not in stopped.state and effects == ["open"]


@pytest.mark.parametrize("reason", ["window.operator_active"])
def test_control_return_is_a_pause_with_explicit_initial_review(initial_line, tmp_path, reason):
    from runtime.host_execution.start_recovery import resolve_start

    plan, track, run, effects, _ = initial_line
    paused = run(track(plan), reason)
    state = paused.state
    assert state["stop_report"]["reason"] == reason
    assert state["status"] == "paused" and state["terminal"] and not state["ok"]
    assert state["recovery"]["next"] == "await_operator" and "notice" not in state
    assert state["attempt_recovery"]["next"] == "resolve_start"
    assert not state["attempt_recovery"]["retry_permitted"] and effects == ["open"]
    with pytest.raises(Refused, match="resume.start_review_required"):
        run(track(plan), "before")
    result = resolve_start(track(plan), None, paused.run_id, interruption=LOSS)
    assert not result["input_authorized"] and result["next"] == "restore_session"
    assert [row["outcome"] for row in result["reconciled"]] == ["effect_confirmed", "no_effect"]
    task = track(plan)
    task.restore(restored(tmp_path, paused, plan.created_at), paused.run_id, revision=REVISION)
    assert task.plan.operations == ("choose",)
    success = run(task, "normal")
    assert success.state["ok"] and success.state["events"][0]["reason"] == "resume.verified"
    assert effects == ["open", "choose"]


@pytest.mark.parametrize("stop", [False, True])
def test_pause_after_resume_preserves_stop_and_confirmed_work(line, stop):
    prepare, run, effects, _ = line
    paused = run(prepare(), "window.operator_active")
    assert paused.state["status"] == "paused" and effects == ["open"]
    assert paused.state["attempt_recovery"]["next"] == "resolve_attempt"
    with pytest.raises(Refused, match="resume.already_claimed"):
        prepare()
    if stop:
        paused.stop.touch()
        with pytest.raises(Refused, match="execution.stopped"):
            prepare(paused.run_id).resolve(None)
        assert effects == ["open"]
        return
    answer = prepare(paused.run_id).resolve(None)
    assert answer["next"] == "prepare_new_plan" and not answer["input_authorized"]
    fresh = prepare()
    assert fresh.plan.operations == ("choose",)
    assert run(fresh, "normal").state["ok"] and effects == ["open", "choose"]


@pytest.mark.parametrize(("cut", "code"), [("partial", "resume.command_review_required"),
                                         ("held", "resume.release_unverified")])
def test_pause_does_not_settle_a_partial_effect_or_an_unknown_release(tmp_path, initial_line, cut, code):
    from runtime.host_execution.start_recovery import resolve_start

    plan, track, run, effects, site = initial_line
    failed = run(track(plan), cut)
    assert failed.state["status"] == "blocked" and failed.state["notice"]
    assert failed.state["review"]["command_id"] == failed.state["events"][0]["command_id"]
    assert failed.state["attempt_recovery"]["next"] == "resolve_start"
    with pytest.raises(Refused, match=code):
        resolve_start(track(plan), None, failed.run_id, interruption=LOSS)
    assert effects == ["open"]
    if cut == "partial":
        _review_delivered(site, failed)
        proof = resolve_start(track(plan), None, failed.run_id, interruption=LOSS)
        assert not proof["input_authorized"] and proof["next"] == "restore_session"
        task = track(plan)
        task.restore(restored(tmp_path, failed, plan.created_at), failed.run_id, revision=REVISION)
        assert task.plan.operations == ("choose",)
        assert run(task, "normal").state["ok"] and effects == ["open", "choose"]


@pytest.mark.parametrize("reason", ["capture.window.operator_active",                                     "capture.console_task"])
def test_no_start_refusal_does_not_reopen_the_previous_offer(tmp_path, initial_line, monkeypatch, reason):
    from runtime.host_capture.protocol import CaptureError
    from runtime.host_execution.start_recovery import resolve_start

    plan, track, _, _, site = initial_line
    task = track(plan)
    paused = WindowRun(tmp_path, task.placement, **SCOPE)

    def inactive(*args):
        raise CaptureError(reason)

    monkeypatch.setattr(window_route, "open_window", inactive)
    paused.track(task)
    with pytest.raises(CaptureError) as err:
        with paused.open(None, plan, markup_revision=REVISION):
            pytest.fail("no permission")
    paused.fail(err.value)
    handover = reason != "capture.console_task"
    assert paused.state["status"] == ("paused" if handover else "blocked") and paused.state["events"] == []
    assert paused.state["attempt_recovery"]["next"] == "resolve_start"
    assert ("notice" not in paused.state) is handover
    assert not OwnerAttempt(site, plan, paused.run_id).journal.path.exists()
    result = resolve_start(track(plan), None, paused.run_id, interruption=None)
    assert result["status"] == "refused" and result["reason"] == "resume.fenced"
    assert result["next"] == "prepare_initial_plan" and not result["input_authorized"]
    with pytest.raises(Refused, match="resume.already_claimed"):
        with ExitStack() as owner:
            OwnerAttempt(site, plan, paused.run_id).reserve(owner)
