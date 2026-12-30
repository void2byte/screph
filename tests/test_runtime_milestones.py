"""A bounded flow records many repeated operations per private application result."""

from contextlib import contextmanager
from dataclasses import asdict, replace
from hashlib import sha256
import json

import pytest

from runtime.host_capture.publisher import FramePublisher
from runtime.host_execution import window_route
from runtime.host_execution.application import WindowRun, write_window_plan
from runtime.host_execution.attempt_owner import OwnerAttempt
from runtime.host_execution.continuation import ScenarioProgress
from runtime.host_execution.milestones import MilestoneProgress
from runtime.host_execution.owner import ExecutionNode
from runtime.host_execution.protocol import Refused
from runtime.host_execution.recovery import ApplicationIssue
from runtime.host_execution.start_recovery import resolve_start
from runtime.host_execution.testing import connect
from runtime.host_execution.window_plan import CLICK, RESOURCE, WindowAllowance, WindowOperation, WindowPlan
from runtime.program.history import RunHistory
from runtime.program.commands import Decision
from runtime.program.session import Observation, ObservationRefused
from tests.test_runtime_continuation import LOSS, PLAN, READ, REVISION, SCOPE, definition, restored
from tests.test_runtime_host_capture import Tape
from tests.test_runtime_window_step import AREA, Device


PLACEMENT = replace(READ, resource=RESOURCE)
CATALOGUE = (WindowOperation("arm", CLICK, "ready"), WindowOperation("advance", CLICK, "next", max_uses=4))
PLAN_A = replace(PLAN, backend="hid", height=2, capabilities=CATALOGUE)
MILESTONES = ("batch.0", "batch.1", "batch.2")


def check_files(root, points):
    for point in points:
        data = (root / point.run_id / point.unit).read_bytes()
        if sha256(data).hexdigest() != point.result_ref or json.loads(data)["command_id"] != point.command_id:
            raise Refused("result.changed")


def track(root, *, birth=100, plan=PLAN_A, placement=PLACEMENT):
    return MilestoneProgress(placement, replace(plan, created_at=birth), **SCOPE,
                             definition=definition(root, job="batch"), parameters={"revision": 1},
                             milestones=MILESTONES, verify_results=check_files)


@pytest.fixture
def line(tmp_path, monkeypatch):
    site = tmp_path / "owner"
    effects = []

    def fixture(route, rid, plan):
        tape = Tape()
        tape.spec = replace(tape.spec, kind="window")
        publisher = FramePublisher(tape, node=plan.node, slot=plan.slot, session_id="session",
                                   encoding="raw", clock="recording", timestamp_origin="sequence")
        allowance = WindowAllowance(plan)

        class Recorder(Device):
            def validate(self, operation, arguments, binding):
                allowance.check(operation).placement(arguments, binding)

            def perform(self, operation, arguments, binding, checkpoint):
                allowance.consume(operation)
                result = super().perform(operation, arguments, binding, checkpoint)
                effects.append((rid, operation, tape.frames))
                return result

        device = Recorder(plan, tape)
        node = ExecutionNode(site, resource=plan.resource, run=rid, release=plan.release,
                             open_pair=lambda _: (publisher, device), instance_id=plan.instance_id,
                             admission=OwnerAttempt(site, plan, rid), clock_ns=lambda: tape.frames*100+5)
        return connect(node, lose_receipt=route == "lost")

    def review(route, rid, plan, *, resolve):
        return OwnerAttempt(site, plan, rid).inspect(resolve=resolve)

    monkeypatch.setattr(window_route, "open_window", fixture)
    monkeypatch.setattr(window_route, "review_attempt", review)
    return effects


class Batch:
    def __init__(self, root, progress):
        self.progress = progress
        self.run = WindowRun(root, progress.placement, **SCOPE)
        if progress.resume:
            self.run.link_session(progress.ancestors)
        self.run.track(progress)
        self.lost = False

    @contextmanager
    def open(self, mode=None):
        def read(packet):
            if self.lost:
                raise ObservationRefused("line.down")
            return Observation(packet.frame_ref, dict(active=True))

        with self.run.open(mode, self.progress.plan, markup_revision=REVISION):
            history = RunHistory(self.run.directory / "history.sqlite3", run_id=self.run.run_id,
                                 versions={"batch": "v1"}, fields=("active",))
            with history:
                self.program, self.commands = self.run.bind_program(
                    revision=REVISION, operations=CATALOGUE, history=history, recognize=read, context=dict(cycle="batch"))
                yield self

    def record(self, step):
        self.run.record("check", step)

    def act(self, name="advance"):
        step = self.run.run_unit(name, self.program, lambda _: self.commands.click(name, AREA, reason="required"),
                                 lambda obs: obs.values["active"], self.record)
        assert step.status == "confirmed", step.reason
        self.run.finish_unit(name)
        return step

    def read(self):
        return self.run.run_unit("preview", self.program, lambda _: Decision("observed"),
                                 lambda _: False, self.record)

    def finish(self, index):
        unit = MILESTONES[index]
        command = next((e["command_id"] for e in reversed(self.run.state["events"])
                        if e["status"] == "confirmed"), "") if self.progress.snapshot()["open_effects"] else ""
        data = json.dumps(dict(batch=index, command_id=command)).encode()
        (self.run.directory / unit).write_bytes(data)
        self.run.finish_milestone(unit, result_ref=sha256(data).hexdigest())

    def recheck(self, expected=True):
        return self.run.recheck_milestone(self.program, lambda obs: expected and obs.values["active"], self.record)

    def disconnect(self):
        self.lost = True
        assert self.read().status == "blocked"

    def interrupt(self):
        self.run.fail(Refused("line.down"), issues={"line.down": ApplicationIssue.CLIENT_DISCONNECTED},
                      interruption=LOSS)

    def complete(self):
        self.run.complete(status="confirmed", result={}, receipt={})
        assert self.run.state["ok"] and self.run.state["cleanup_complete"]


def start(root, *, crash=False, late=False, placement=PLACEMENT):
    batch = Batch(root, track(root, placement=placement))
    with batch.open("lost"):
        batch.act("arm")
        batch.act()
        batch.act()
        batch.read()
        batch.finish(0)
        if late:
            batch.act()
        if not crash:
            batch.disconnect()
    if not crash:
        batch.interrupt()
    return batch.run


def resume(root, previous, birth=200, *, review_run=None, placement=PLACEMENT):
    progress = track(root, birth=birth, placement=placement)
    # All resolutions for the same interruption must use the same restored application session.
    session = restored(root, previous, birth)
    session = replace(session, ancestors=(f"{birth:032x}", previous.run_id))
    progress.restore(session, previous.run_id, revision=REVISION, review_run=review_run)
    return progress


def test_repeated_operations_debit_each_grant_and_recheck_only_last_boundary(tmp_path, line):
    first = start(tmp_path)
    assert "checkpoint_ref" in first.state, first.state.get("resume_error")
    p = resume(tmp_path, first)
    assert p.checking and p.carried[0].command_id == first.state["stop_report"]["command_id"]
    assert p.plan.operations == ("advance",) and p.plan.permitted[0].max_uses == 2
    path = tmp_path / "assignment.json"
    write_window_plan(path, PLACEMENT, p.plan)
    assert WindowPlan.read(path) == p.plan
    with Batch(tmp_path, p).open() as second:
        with pytest.raises(Refused, match="resume.recheck_required"):
            second.act()
        with pytest.raises(Refused, match="resume.recheck_required"):
            second.run._link.executor.command("submit", intent={}, timeout=2)
        result = second.recheck()
        with pytest.raises(Refused, match="execution.frame_changed"):
            second.run._link.executor.recheck_milestone(result.frame, p.plan.boundary)
        with pytest.raises(Refused, match="window.operation_denied"):
            second.commands.click("arm", AREA, reason="invalid")
        second.act()
        second.finish(1)
        second.disconnect()
    second.interrupt()
    assert "checkpoint_ref" in second.run.state, second.run.state.get("resume_error")
    last = resume(tmp_path, second.run, 300)
    assert last.pending == ("batch.2",) and last.plan.permitted[0].max_uses == 1
    assert len(last.plan.debits) == 2 and first.run_id in last.ancestors
    with Batch(tmp_path, last).open() as third:
        third.recheck()
        third.act()
        third.finish(2)
    third.complete()
    assert [op for _, op, _ in line] == ["arm"] + ["advance"] * 4
    assert line[-1][2] > 1 and len(third.run.state["progress"]["rechecked"]) == 1
    with pytest.raises(Refused, match="resume.already_claimed"):
        resume(tmp_path, second.run, 300)


@pytest.mark.parametrize("cut", ["start", "continuation"])
def test_crash_rechecks_private_receipt_and_durable_boundary(tmp_path, line, cut):
    first = start(tmp_path, crash=cut == "start")
    if cut == "start":
        proof = resolve_start(track(tmp_path), None, first.run_id, interruption=LOSS)
        assert proof["next"] == "restore_session" and len(proof["reconciled"]) == 3
        assert not proof["input_authorized"] and not proof["retry_permitted"]
    else:
        with Batch(tmp_path, resume(tmp_path, first)).open() as failed:
            failed.recheck()
            failed.act()
            failed.finish(1)
        assert not failed.run.state["terminal"]
        with pytest.raises(Refused, match="resume.already_claimed"):
            resume(tmp_path, first)
        result = resume(tmp_path, first, review_run=failed.run.run_id).resolve(None)
        assert result["status"] == "released" and result["progress"]["next"] == MILESTONES[2]
    restored_progress = resume(tmp_path, first)
    assert restored_progress.plan.permitted[0].max_uses == (2 if cut == "start" else 1)
    with Batch(tmp_path, restored_progress).open() as last:
        last.recheck()
        for unit in restored_progress.pending:
            last.act()
            last.finish(MILESTONES.index(unit))
    last.complete()
    assert [op for _, op, _ in line] == ["arm"] + ["advance"] * 4


@pytest.mark.parametrize("cut", ["interruption", "start", "continuation"])
def test_unbounded_effect_after_milestone_cannot_be_reconciled_into_a_result(tmp_path, line, cut):
    first = start(tmp_path, crash=cut == "start", late=cut != "continuation")
    if cut == "interruption":
        assert "checkpoint_ref" not in first.state and first.state["resume_error"] == "resume.uncheckpointed_effect"
        with pytest.raises(Refused, match="resume.unverified"):
            resume(tmp_path, first)
    elif cut == "start":
        with pytest.raises(Refused, match="resume.uncheckpointed_effect"):
            resolve_start(track(tmp_path), None, first.run_id, interruption=LOSS)
        assert not (first.directory / "start-recovery.json").exists()
    else:
        with Batch(tmp_path, resume(tmp_path, first)).open() as failed:
            failed.recheck()
            failed.act()
        with pytest.raises(Refused, match="resume.uncheckpointed_effect"):
            resume(tmp_path, first, review_run=failed.run.run_id).resolve(None)
        with pytest.raises(Refused, match="resume.already_claimed"):
            resume(tmp_path, first)
    assert len(line) == 4


@pytest.mark.parametrize("veto", ["result", "state", "stop", "owner"])
def test_changed_boundary_or_stop_never_unlocks_an_operation(tmp_path, line, veto):
    first = start(tmp_path)
    progress = resume(tmp_path, first)
    if veto == "result":
        (first.directory / MILESTONES[0]).write_text("{}", encoding="utf-8")
        with pytest.raises(Refused, match="result.changed"):
            resume(tmp_path, first)
    elif veto == "owner":
        debit, = progress.plan.debits
        progress.plan = replace(progress.plan, debits=(replace(debit, counts=(1, 0)),))
        with pytest.raises(Refused, match="resume.budget_changed"):
            with Batch(tmp_path, progress).open():
                pytest.fail("unverified counts opened the source")
    else:
        with Batch(tmp_path, progress).open() as batch:
            if veto == "state":
                with pytest.raises(Refused, match="resume.state_changed"):
                    batch.recheck(False)
                with pytest.raises(Refused, match="resume.recheck_denied"):
                    batch.recheck()
                with pytest.raises(Refused, match="resume.recheck_required"):
                    batch.act()
            else:
                first.stop.touch()
                with pytest.raises(Refused, match="execution.stopped"):
                    batch.recheck()
    assert len(line) == 3


def test_opt_in_keeps_linear_constraints_and_forbids_unbounded_catalogues(tmp_path):
    with pytest.raises(Refused, match="resume.unsupported_plan"):
        ScenarioProgress(PLACEMENT, PLAN_A, **SCOPE, definition=definition(tmp_path, job="batch"), parameters={})
    for invalid in (dict(max_uses=None), dict(order=0)):
        op = replace(CATALOGUE[0], **invalid)
        with pytest.raises(Refused, match="resume.unsupported_plan"):
            track(tmp_path, plan=replace(PLAN_A, capabilities=(op,)))
