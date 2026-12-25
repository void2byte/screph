"""A restored instance gets a new observation session, not a replay of the old actions."""

from concurrent.futures import ThreadPoolExecutor
from contextlib import nullcontext
from dataclasses import asdict, replace
import json
import sys
from types import SimpleNamespace
from uuid import uuid4

import pytest

from runtime.host_capture.protocol import Binding
from runtime.host_execution import window_route
from runtime.host_execution.application import WindowRun
from runtime.host_execution.continuation import ScenarioProgress
from runtime.host_execution.liveness import StopReport
from runtime.host_execution.protocol import Grant, Refused, digest
from runtime.host_execution.recovery import ApplicationIssue
from runtime.host_execution.scenario_store import ScenarioDefinition
from runtime.host_execution.session_handoff import RestoredWindow
from runtime.host_execution.verification import Interruption, interrupted_run
from runtime.host_execution.verification_node import approved_plan
from runtime.host_execution.attempts import Admission, AttemptJournal, ResumeBinding
from runtime.host_execution.window_plan import CLICK, RESOURCE, ResumedWindow, WindowOperation, WindowPlan
from runtime.inspection import FrameReference
from runtime.program.checkpoints import Checkpoint
from runtime.program.clients import SourceWorkspace
from runtime.program.history import HistoryView
from runtime.program.observations import ObservationStage
from runtime.program.placement import Placement, Recognition
from runtime.program.commands import Decision
from runtime.program.session import Observation, ObservationRefused
from runtime.sources import SourceFrame


CLIENT = "c" * 32
REVISION = "a" * 64
LOSS = Interruption(REVISION, "f" * 64)
READ = Placement("server", "host", "client", "station", Recognition("embedded", "host"), None, CLIENT)
PLAN = WindowPlan("client", "station", 42, 100, "demo ", 2, 1, REVISION, None, ())
SCOPE = dict(scenario="inspection", scope="sequence")


def definition(root, **fields):
    workspace = SourceWorkspace(root / "private", root)
    return ScenarioDefinition(workspace, fields)


def progress(root, plan, *, arguments=("size", "count", "label")):
    return ScenarioProgress(READ, plan, **SCOPE, definition=definition(root, checks=arguments),
                            parameters={"version": 1}, read_count=len(arguments))


def lease(plan, run_id):
    session = uuid4().hex
    source = Binding(plan.node, plan.slot, session, "b" * 32, "window", "1", "pixels",
                     0, 0, 2, 1, "monotonic", "recording", "raw")
    grant = Grant(run_id, plan.release, source.digest, plan.resource, uuid4().hex,
                  plan.operations, (), 1000000000)
    report = StopReport(grant.identity, "execution.finished", 1, 100, 4, 5, 6, 7, "returned", None, None, None)
    spec = source.spec()
    counter = iter(range(1, 100))

    def capture(timeout):
        n = next(counter)
        ref = FrameReference(session, spec.source_id, f"frame-{n}", n, "pixels", n * 100,
                              metadata=dict(node=plan.node, clock=source.clock, timestamp_origin=source.timestamp_origin))
        return SourceFrame(ref, 2, 1, 6, "bgr8", b"abcdef")

    return SimpleNamespace(run_id=run_id, binding=source, session_id=session, spec=spec, read_next=capture,
                           executor=SimpleNamespace(grant=grant, revoked=True, stop_report=report,
                                                    link_failure=None, wait_stopped=lambda timeout: False),
                           cleanup_complete=True)


def sample(root, monkeypatch, track, *, fail_at=None, watched=False, session=None, seal_error=None):
    monkeypatch.setattr(window_route, "open_window", lambda _, rid, plan: nullcontext(lease(plan, rid)))
    run = WindowRun(root, READ, **SCOPE)
    if session:
        run.link_session(session.ancestors)
    elif track.resume:
        run.link_session(track.ancestors)
    run.track(track)
    visited = []

    def read(index):
        def observe(packet):
            visited.append(index)
            if index == fail_at:
                raise ObservationRefused("line.down")
            return Observation(packet.frame_ref, {"value": index})

        return ObservationStage(f"stage-{index}", observe, ("value",))

    with run.open(None, track.plan, markup_revision=REVISION):
        sequence = run.bind_observations(revision=REVISION, stages=[read(i) for i in range(1, 4)],
                                         versions={"demo": "1"}, context={})
        for i in range(run.read_offset + 1, 4):
            for _ in range(35 if watched and i == 1 else 1):
                step = sequence.sample(i, timeout=1)
                run.record("inspect", step, stage=i)
            if step.status == "blocked":
                break
            run.finish_unit(f"read.{i}", result_ref=digest(dict(value=i)))
    if fail_at:
        run.fail(Refused("line.down"), issues={"line.down": ApplicationIssue.CLIENT_DISCONNECTED},
                 interruption=LOSS)
        if track.resume and not track.completed:
            seal_error = "resume.no_progress"
        if seal_error:
            assert run.state["resume_error"] == seal_error
            assert "checkpoint_ref" not in run.state and "definition_ref" not in run.state
        else:
            assert "checkpoint_ref" in run.state, run.state.get("resume_error")
    else:
        run.complete(status="observed", result={}, receipt={})
    return run, visited


def restored(root, run, birth):
    origin = interrupted_run(root, run_id=run.run_id, client_id=CLIENT, node=PLAN.node, slot=PLAN.slot,
                             revision=REVISION, interruption_ref=LOSS.reference)
    return RestoredWindow(dict(pid=PLAN.pid, created_at=birth), (uuid4().hex, run.run_id), "b" * 64, origin)


@pytest.mark.skipif(sys.platform != "win32", reason="Windows deny-delete handle on status.json")
@pytest.mark.parametrize("outcome", ["released", "busy", "stop"])
def test_status_reader_during_resume_never_reissues_an_offer(tmp_path, monkeypatch, outcome):
    from utils import file_publication

    source, _ = sample(tmp_path, monkeypatch, progress(tmp_path, PLAN), fail_at=2)
    session = restored(tmp_path, source, 200)
    track = progress(tmp_path, replace(PLAN, created_at=200))
    track.restore(session, source.run_id, revision=REVISION)
    run = WindowRun(tmp_path, READ, **SCOPE)
    run.link_session(track.ancestors)
    run.track(track)
    before = run.status.read_bytes()
    offers = []
    waits = []

    def offer(_, rid, plan):
        offers.append(rid)
        return nullcontext(lease(plan, rid))

    monkeypatch.setattr(window_route, "open_window", offer)
    with run.status.open("rb") as reader:
        def while_locked(delay):
            waits.append(delay)
            assert run.status.read_bytes() == before and not offers and track.admission is None
            if outcome == "stop":
                source.stop.touch()
            if outcome != "busy":
                reader.close()

        monkeypatch.setattr(file_publication, "sleep", while_locked)
        expect = {"released": nullcontext(), "busy": pytest.raises(PermissionError),
                  "stop": pytest.raises(Refused, match="execution.stopped")}
        with expect[outcome], run.open(None, track.plan, markup_revision=REVISION):
            assert outcome == "released" and run.read_offset == 1

    assert waits and sum(waits) < 2
    assert offers == ([run.run_id] if outcome == "released" else [])
    assert (track.admission is not None) == (outcome == "released")
    if outcome == "busy":
        assert run.status.read_bytes() == before
    assert digest(json.loads(run.status.read_bytes())) == digest(run.state)
    assert not list(run.directory.glob("*.tmp"))


def test_busy_resume_before_first_frame_allows_a_new_read_approval(tmp_path, monkeypatch):
    from contextlib import closing, ExitStack
    from runtime.host_execution import bridge, verification_node, window_console
    from runtime.host_execution.ledger import Ledger

    source, _ = sample(tmp_path, monkeypatch, progress(tmp_path, PLAN), fail_at=2)
    session = restored(tmp_path, source, 200)
    plan = replace(PLAN, created_at=200)
    track = progress(tmp_path, plan)
    track.restore(session, source.run_id, revision=REVISION)
    run = WindowRun(tmp_path, READ, **SCOPE)
    run.link_session(session.ancestors)
    run.track(track)
    journal = tmp_path / "owner"
    monkeypatch.setattr(bridge, "journal_directory", lambda: journal)
    monkeypatch.setattr(window_console, "journal_directory", lambda: journal)
    monkeypatch.setattr(verification_node, "approved_plan", lambda *args: (track.plan, None))

    def open_busy(route, rid, assigned):
        with ExitStack() as stack:
            window_console._start(stack, dict(node=assigned.node, run=rid, encoding="raw", release=assigned.release))
            pytest.fail("no worker may start while another owner holds the ledger")

    def review(route, rid, assigned, *, resolve):
        return window_console._review(dict(node=assigned.node, run=rid, release=assigned.release), resolve=resolve)

    monkeypatch.setattr(window_route, "review_attempt", review)
    monkeypatch.setattr(window_route, "open_window", open_busy)
    with closing(Ledger(journal, track.plan.resource)), pytest.raises(Refused, match="execution.resource_busy") as err:
        with run.open(None, track.plan, markup_revision=REVISION):
            pytest.fail("no first frame")
    run.fail(err.value)
    assert run.state["events"] == [] and not run.state.get("session_id")
    with closing(Ledger(journal, track.plan.resource)):
        pass
    retry = progress(tmp_path, plan)
    retry.restore(session, source.run_id, revision=REVISION)
    assert run.state["attempt_state"] == "refused" and retry.plan.admission == 2
    assert run.state["attempt_recovery"] == dict(**track.resume, attempt_run=run.run_id, retry_permitted=False,
                                                next="prepare_new_plan")
    assert retry.plan.release != track.plan.release and retry.read_offset == 1
    assert run.run_id in retry.ancestors
    # Even a delayed duplicate of the original request is rejected before device construction.
    with pytest.raises(Refused, match="resume.already_claimed"):
        open_busy(None, run.run_id, track.plan)
    done, visits = sample(tmp_path, monkeypatch, retry)
    assert visits == [2, 3] and done.state["ok"]


def test_composed_reads_keep_their_indices_and_the_whole_stop_chain(tmp_path, monkeypatch):
    original, visits = sample(tmp_path, monkeypatch, progress(tmp_path, PLAN), fail_at=2, watched=True)
    assert visits == [1] * 35 + [2]  # Multiple history pages and samples still make one completed stage.
    session = restored(tmp_path, original, 200)
    middle = progress(tmp_path, replace(PLAN, created_at=200))
    middle.restore(session, original.run_id, revision=REVISION)
    assert isinstance(middle.plan, ResumedWindow) and not middle.plan.operations and middle.read_offset == 1
    from runtime.host_execution.verification_node import approve_observation
    approve_observation(tmp_path, middle.plan.node, middle.plan)
    assert approved_plan(tmp_path, None, middle.plan.release) == (middle.plan, None)
    next_run, visits = sample(tmp_path, monkeypatch, middle, fail_at=3)
    assert visits == [2, 3]
    current = restored(tmp_path, next_run, 300)
    final = progress(tmp_path, replace(PLAN, created_at=300))
    final.restore(current, next_run.run_id, revision=REVISION)
    assert [p.run_id for p in final.carried] == [original.run_id, next_run.run_id]
    assert final.interrupted_ns == original.state["progress"]["interrupted_ns"] == middle.interrupted_ns
    from runtime.host_execution import attempts
    with monkeypatch.context() as patch:
        patch.setattr(attempts, "time_ns", lambda: final.interrupted_ns + 3_600_000_000_000)
        progress(tmp_path, final.full).restore(current, next_run.run_id, revision=REVISION)
        assert not final.journal.entries()
    done, visits = sample(tmp_path, monkeypatch, final)
    assert visits == [3] and done.state["progress"]["next"] is None
    assert done.state["progress"]["attempt"] == 3
    event = HistoryView.open(done.directory / "history.sqlite3").events()["events"][1]
    assert event["data"]["request"]["stage"] == 3
    assert done.state["events"][0]["stage"] == 3 and not done.state["events"][0]["command_id"]
    assert original.run_id in current.interruption["stop_ancestors"]
    original.stop.touch()
    assert done.stopped()


def test_a_separate_task_on_the_restored_window_also_carries_the_earlier_stop(tmp_path, monkeypatch):
    first, _ = sample(tmp_path, monkeypatch, progress(tmp_path, PLAN), fail_at=1)
    session = restored(tmp_path, first, 200)
    separate, _ = sample(tmp_path, monkeypatch, progress(tmp_path, replace(PLAN, created_at=200)),
                         fail_at=1, session=session)
    assert separate.state["progress"]["attempt"] == 1
    assert restored(tmp_path, separate, 300).interruption["stop_ancestors"] == list(session.ancestors)
    first.stop.touch()
    with pytest.raises(Refused, match="execution.stopped"):
        restored(tmp_path, separate, 300)


def test_refuse_other_contract_stop_no_progress_or_modified_journal(tmp_path, monkeypatch):
    original, _ = sample(tmp_path, monkeypatch, progress(tmp_path, PLAN), fail_at=2)
    session = restored(tmp_path, original, 200)
    new = replace(PLAN, created_at=200)
    with pytest.raises(Refused, match="resume.required"):
        progress(tmp_path, new).restore(session, None, revision=REVISION)
    progress(tmp_path, new, arguments=("other",)).restore(session, None, revision=REVISION)
    for wrong in (progress(tmp_path, new, arguments=("size", "other", "label")), progress(tmp_path, replace(new, revision="e" * 64))):
        with pytest.raises(Refused, match="resume.contract_changed"):
            wrong.restore(session, original.run_id, revision=REVISION)
    with pytest.raises(Refused, match="resume.wrong_session"):
        progress(tmp_path, new).restore(session, "d" * 32, revision=REVISION)
    original.stop.touch()
    with pytest.raises(Refused, match="execution.stopped"):
        progress(tmp_path, new).restore(session, original.run_id, revision=REVISION)
    original.stop.unlink()
    first = progress(tmp_path, new)
    first.restore(session, original.run_id, revision=REVISION)
    stuck, _ = sample(tmp_path, monkeypatch, first, fail_at=2)
    unable = restored(tmp_path, stuck, 300)
    with pytest.raises(Refused, match="resume.no_progress"):
        progress(tmp_path, replace(PLAN, created_at=300)).restore(unable, stuck.run_id, revision=REVISION)
    state = json.loads(original.status.read_bytes())
    state["progress"]["completed"][0]["frame_id"] = "different"
    original.status.write_text(json.dumps(state))
    with pytest.raises(Refused, match="resume.invalid_history"):
        progress(tmp_path, new).restore(session, original.run_id, revision=REVISION)


def test_no_decision_when_an_inherited_effect_is_no_longer_visible(tmp_path):
    capabilities = tuple(WindowOperation(key, CLICK, key, order=i) for i, key in enumerate(("open", "choose")))
    assignment = replace(PLAN, backend="hid", capabilities=capabilities)
    placement = replace(READ, resource=RESOURCE)
    track = ScenarioProgress(placement, assignment, **SCOPE, definition=definition(tmp_path, panel=1), parameters={})
    # A missing seal must not turn a separate assignment into an implicit retry.
    incomplete = RestoredWindow({}, (uuid4().hex,), "b" * 64, {"actions_unverified": True})
    with pytest.raises(Refused, match="resume.unverified"):
        track.restore(incomplete, None, revision=REVISION)
    progress(tmp_path, PLAN).restore(incomplete, None, revision=REVISION)
    track.carried = (Checkpoint("open", "1" * 32, "previous", "before", "original", "effect_observed"),)
    run = WindowRun(tmp_path, placement, **SCOPE)
    run.track(track)
    program = SimpleNamespace(step=lambda decide, **_: SimpleNamespace(status="skipped", reason=decide(None).reason))
    with pytest.raises(Refused, match="resume.wrong_order"):
        track.decision("choose", None, None)
    with pytest.raises(Refused, match="resume.state_changed"):
        run.run_unit("open", program, lambda _: pytest.fail("must not dispatch"), lambda _: False, lambda _: None)
    assert track.checking and not track.completed
    actual = track.decision("open", lambda _: pytest.fail("must not dispatch"), lambda _: True)
    assert actual(None) == Decision("resume.verified")


def test_only_one_consumer_across_parallel_runs_and_different_restorations(tmp_path):
    def claim(i):
        try:
            binding = ResumeBinding("a" * 32, f"{i:032x}", "b" * 64)
            attempt = Admission(1, "", f"{i+5:032x}", PLAN.release, binding, REVISION, ())
            AttemptJournal(tmp_path, binding).append(attempt, "reserved")
            return "consumed"
        except Refused as exc:
            return exc.code

    with ThreadPoolExecutor(max_workers=2) as pool:
        assert sorted(pool.map(claim, (1, 2))) == ["consumed", "resume.already_claimed"]


def test_definition_write_failure_preserves_diagnostics_but_never_offers_continuation(tmp_path, monkeypatch):
    track = progress(tmp_path, PLAN)
    owner = track.definition.workspace.home
    owner.mkdir()
    collision = owner / "interrupted-scenarios"
    collision.write_text("untouched")
    failed, _ = sample(tmp_path, monkeypatch, track, fail_at=2, seal_error="resume.definition_write_failed")
    session = restored(tmp_path, failed, 200)
    assert session.interruption["previous_run"] == failed.run_id and "checkpoint_ref" not in session.interruption
    with pytest.raises(Refused, match="resume.unverified"):
        progress(tmp_path, replace(PLAN, created_at=200)).restore(session, failed.run_id, revision=REVISION)
    assert collision.read_text() == "untouched" and not (owner / "continuations").exists()


def test_only_interrupted_work_creates_a_private_definition_bound_to_the_source_run(tmp_path, monkeypatch):
    labels = ("first", "private-label", "third")
    track = progress(tmp_path, PLAN, arguments=labels)
    workspace = track.definition.workspace
    complete, _ = sample(tmp_path, monkeypatch, track)
    assert not (workspace.home / "interrupted-scenarios").exists()
    assert "definition_ref" not in complete.state
    interrupted, _ = sample(tmp_path, monkeypatch, progress(tmp_path, PLAN, arguments=labels), fail_at=2)
    session = restored(tmp_path, interrupted, 200)
    rid = interrupted.run_id
    private = workspace.home / "interrupted-scenarios" / (rid + ".json")
    assert ScenarioDefinition.for_session(workspace, session, rid).fields["checks"] == labels
    assert b"private-label" in private.read_bytes()
    assert all(b"private-label" not in path.read_bytes() for path in interrupted.directory.rglob("*") if path.is_file())
    with pytest.raises(Refused, match="resume.wrong_session"):
        ScenarioDefinition.for_session(workspace, session, complete.run_id)
    private.write_bytes(private.read_bytes().replace(b"private-label", b"changed"))
    with pytest.raises(Refused, match="resume.definition_changed"):
        progress(tmp_path, replace(PLAN, created_at=200), arguments=labels).restore(session, rid, revision=REVISION)
    private.unlink()
    with pytest.raises(Refused, match="resume.definition_missing"):
        ScenarioDefinition.for_session(workspace, session, rid)
    assert not (workspace.home / "continuations").exists()


def test_a_lost_offer_needs_an_owner_fence_even_when_the_ledger_is_free(tmp_path, monkeypatch):
    from contextlib import ExitStack
    from runtime.host_execution.attempt_owner import OwnerAttempt
    from runtime.host_execution import attempts

    before, _ = sample(tmp_path, monkeypatch, progress(tmp_path, PLAN), fail_at=2)
    session = restored(tmp_path, before, 200)
    plan = replace(PLAN, created_at=200)

    def prepare(review=None):
        track = progress(tmp_path, plan)
        track.restore(session, before.run_id, revision=REVISION, review_run=review)
        return track

    track = prepare()
    run = WindowRun(tmp_path, READ, **SCOPE)
    run.link_session(session.ancestors)
    run.track(track)
    owner = OwnerAttempt(tmp_path / "node", track.plan, run.run_id)

    def unavailable(*a, **k):
        raise Refused("execution.resource_busy")

    monkeypatch.setattr(window_route, "open_window", unavailable)
    monkeypatch.setattr(window_route, "review_attempt", unavailable)
    with pytest.raises(Refused, match="resource_busy"):
        with run.open(None, track.plan, markup_revision=REVISION):
            pytest.fail("the offer was lost")
    # Simulate host death before fail() and an unavailable owner during the first review.
    assert run.state["attempt_state"] == "reserved" and not run.state["terminal"]
    with pytest.raises(Refused, match="already_claimed"):
        prepare()
    with pytest.raises(Refused, match="resource_busy"):
        prepare(run.run_id).resolve(None)
    with pytest.raises(Refused, match="no_owner_record"):
        owner.inspect()

    def resolve(*args, resolve):
        # The reply itself can be lost. Re-reading the immutable decision is safe.
        result = owner.inspect(resolve=resolve)
        if not replies:
            replies.append(result)
            raise Refused("execution.disconnected")
        assert replies == [result]
        return result

    replies = []
    monkeypatch.setattr(window_route, "review_attempt", resolve)
    with pytest.raises(Refused, match="disconnected"):
        prepare(run.run_id).resolve(None)
    with pytest.raises(Refused, match="already_claimed"):
        prepare()
    assert prepare(run.run_id).resolve(None)["reason"] == "resume.fenced"
    with ExitStack() as stack, pytest.raises(Refused, match="already_claimed"):
        owner.reserve(stack)
    next_plan = prepare().plan
    assert next_plan.admission == 2 and next_plan.previous == digest(replies[0])
    run.stop.touch()
    with pytest.raises(Refused, match="execution.stopped"):
        prepare()
    run.stop.unlink()
    first = track.journal.entries()[0]
    monkeypatch.setattr(attempts, "time_ns", lambda: first.reserved_ns + 3_600_000_000_000)
    assert prepare().plan == next_plan


@pytest.mark.parametrize("reason", ["capture.zenoh_start", "capture.deadline", "capture.window.operator_active"])
def test_failed_transport_needs_explicit_resolution_and_must_not_fence_an_operator_stop(
        tmp_path, monkeypatch, reason):
    from runtime.host_capture.protocol import CaptureError
    from runtime.host_execution.attempt_owner import OwnerAttempt

    original, _ = sample(tmp_path, monkeypatch, progress(tmp_path, PLAN), fail_at=2)
    session = restored(tmp_path, original, 200)
    plan = replace(PLAN, created_at=200)

    def prepare(review=None):
        task = progress(tmp_path, plan)
        task.restore(session, original.run_id, revision=REVISION, review_run=review)
        return task

    task = prepare()
    run = WindowRun(tmp_path, READ, **SCOPE)
    run.link_session(session.ancestors)
    run.track(task)
    owner = OwnerAttempt(tmp_path / "owner", task.plan, run.run_id)

    def disconnect(*args):
        raise CaptureError(reason)

    def review(route, rid, assignment, *, resolve):
        assert reason != "capture.window.operator_active", "Operator refusal must not change the owner journal"
        assert rid == run.run_id and assignment == task.plan and resolve
        return owner.inspect(resolve=True)

    monkeypatch.setattr(window_route, "open_window", disconnect)
    monkeypatch.setattr(window_route, "review_attempt", review)
    with pytest.raises(CaptureError) as err:
        with run.open(None, task.plan, markup_revision=REVISION):
            pytest.fail("no worker")
    run.fail(err.value)
    assert run.state["terminal"] and run.state["attempt_state"] == "reserved"
    with pytest.raises(Refused, match="resume.already_claimed"):
        prepare()
    if reason == "capture.window.operator_active":
        assert "attempt_recovery" not in run.state
        with pytest.raises(Refused, match="resume.review_denied"):
            prepare(run.run_id).resolve(None)
        assert not owner.journal.path.exists()
    else:
        assert run.state["attempt_recovery"]["next"] == "resolve_attempt"
        result = prepare(run.run_id).resolve(None)
        assert result["reason"] == "resume.fenced" and result["next"] == "prepare_new_plan"
        assert prepare().plan.admission == 2


def test_closed_refusals_do_not_limit_later_admissions(tmp_path):
    from runtime.host_execution.attempts import next_permit, refused

    binding = ResumeBinding(uuid4().hex, uuid4().hex, REVISION)
    journal = AttemptJournal(tmp_path, binding)
    for i in range(17):
        number, previous = next_permit(journal.entries())
        request = Admission(number, previous, uuid4().hex, PLAN.release, binding, REVISION, ())
        journal.append(request, "reserved")
        journal.append(request, "resolved", refused(request, "execution.resource_busy"))
    assert next_permit(journal.entries())[0] == 18
