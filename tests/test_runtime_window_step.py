"""The local review tool uses the real application session, grant and ledger with recorded pixels."""

from contextlib import ExitStack
from dataclasses import asdict, replace
import json
from pathlib import Path

import cv2
import numpy as np
import pytest

from runtime.host_capture.protocol import CaptureError
from runtime.host_execution import verification_node, window_route, window_tool
from runtime.host_execution.application import WindowRun, WindowInstallation
from runtime.host_execution.attempt_owner import OwnerAttempt
from runtime.host_execution.ledger import Ledger
from runtime.host_execution.owner import ExecutionNode
from runtime.host_execution.protocol import Refused
from runtime.host_execution.testing import connect, RecordingDrag
from runtime.host_execution.window_focus import focus_window
from runtime.host_execution.window_plan import CLICK, WindowAllowance, WindowOperation, WindowPlan
from runtime.host_execution.window_step import check_assignment, manual_plan, run_window_step
from runtime.program import clients
from runtime.program.history import HistoryView
from runtime.program.placement import Placement
from tests.test_runtime_host_capture import Tape, endpoint
from tests.test_runtime_window_route import profile


READER = WindowPlan("workcell", "assigned-window", 11, 12, "exercise", 2, 2, "c" * 64, None, ())
PLAN = manual_plan(READER, backend="hid", actions=["click", "scroll"])
AREA = [0, 0, 1, 1]


class Device(RecordingDrag):
    def __init__(self, plan, tape):
        super().__init__(plan.resource)
        self.operations = plan.operations
        self.plan, self.tape = plan, tape

    def validate(self, operation, arguments, binding):
        self.plan.capabilities[self.operations.index(operation)].placement(arguments, binding)

    def perform(self, operation, arguments, binding, checkpoint):
        checkpoint("moving")
        checkpoint("applying")
        self.calls.append((operation, arguments))
        self.tape.value = 6
        return "not_held" if operation == "manual.scroll" else "confirmed"


def fixture(tmp_path, monkeypatch, plan=PLAN, *, lost=False, label="server", disconnect=False):
    tape = Tape()
    tape.spec = replace(tape.spec, kind="window")
    device = Device(plan, tape)
    doc = profile(label, READER.node, {"mode": "embedded"})
    if not plan.operations:
        doc.pop("executor")
    placement = Placement.from_document(doc, local_node="computer")

    def open_session(route, run_id, approved):
        assert approved == plan
        node = ExecutionNode(tmp_path, resource=plan.resource, run=run_id, release=plan.release,
                             admission=OwnerAttempt(tmp_path, plan, run_id) if disconnect else None,
                             open_pair=lambda _: (endpoint(tape, slot=plan.slot), device),
                             clock_ns=lambda: tape.frames*100+5)
        link = connect(node, lose_receipt=lost)
        if disconnect:
            def unavailable(*args, **kwargs):
                node.watch.stop("execution.disconnected")
                raise CaptureError("capture.disconnected")

            def lost_read(*args, **kwargs):
                assert link.executor.wait_stopped(5)
                raise CaptureError("capture.disconnected")

            link._control.exchange = unavailable
            link.frames.read_next = lost_read
        return link

    monkeypatch.setattr(window_route, "open_window", open_session)
    run = WindowRun(tmp_path, placement, scenario="window-step", scope="observe" if not plan.operations else "step")
    return run, tape, device


def test_refused_focus_releases_history_even_before_binding(tmp_path, monkeypatch):
    run, tape, device = fixture(tmp_path, monkeypatch)
    with run.open(None, PLAN, markup_revision=PLAN.revision):
        with pytest.raises(Refused, match="window.assignment_changed"):
            focus_window(run, revision="other", versions={"v": 1}, check_frame=lambda frame: True)
    archive = (run.directory / "history.sqlite3").rename(tmp_path / "refused.sqlite3")
    assert HistoryView.open(archive).events()["head"] == 0
    assert not tape.frames and not device.calls


@pytest.mark.parametrize(("label", "action", "lost"), [("server", "click", True), ("client", "scroll", False)])
def test_review_single_input_reconcile_and_explicit_newer_confirmation(tmp_path, monkeypatch, label, action, lost):
    run, tape, device = fixture(tmp_path, monkeypatch, lost=lost, label=label)

    def respond(preview, command):
        image = cv2.imdecode(np.fromfile(preview["image"], np.uint8), cv2.IMREAD_COLOR)
        assert image[0, 0, 0] == (6 if command else 1)
        if not command:
            return dict(frame_id=preview["frame_id"], action=action, area=AREA, reason="inspect",
                        **({"ticks": 2} if action == "scroll" else {}))
        reply = dict(command_id=command, frame_id=preview["frame_id"])
        assert not Ledger.inspect(tmp_path, PLAN.resource, command)["settled"]
        if preview["sequence"] == 3:
            return dict(reply, read=True)
        return dict(reply, effect=AREA, reason="panel_changed")

    state = run_window_step(run, None, PLAN, request=respond)
    assert state["ok"] and state["cleanup_complete"] and state["revoked"], state
    assert len(device.calls) == 1 and device.calls[0][0] == "manual." + action
    result = json.loads(run.receipt.read_bytes())
    assert result["status"] == "confirmed" and result["reason"] == "panel_changed"
    assert result["preview"]["sequence"] == 1 and result["before"]["sequence"] == 2
    assert result["before"]["captured_at_ns"] < result["boundary_ns"] < result["after"]["captured_at_ns"]
    assert result["after"]["sequence"] == 4 and result["confirmation"]["sequence"] == tape.frames == 5
    assert Ledger.inspect(tmp_path, PLAN.resource, result["command_id"])["settled"]
    events = HistoryView.open(run.directory / "history.sqlite3").events()["events"]
    assert sum(e["phase"] == "intent" for e in events) == 1
    assert sum(e["phase"] == "reconcile" for e in events) == int(lost)


@pytest.mark.parametrize(("case", "reason"), [
    ("stale", "window.review_frame_changed"), ("changed", "window.context_changed"),
    ("unknown", "window.operation_denied"), ("outside", "execution.outside_source"),
    ("stop", "execution.stopped"), ("wrong_command", "window.review_command_changed"),
    ("unchanged", "window.effect_unchanged"), ("changed_again", "execution.stopped"),
])
def test_review_cannot_confirm_another_effect_or_resend(tmp_path, monkeypatch, case, reason):
    run, tape, device = fixture(tmp_path, monkeypatch)

    def respond(preview, command):
        reply = dict(frame_id=preview["frame_id"])
        if not command:
            if case == "changed":
                tape.value = 9
            if case == "stop":
                run.stop.touch()
            if case == "stale":
                reply["frame_id"] = "old"
            return dict(reply, action="key" if case == "unknown" else "click", reason="inspect",
                        area=[2, 0, 1, 1] if case == "outside" else AREA)
        if case == "changed_again":
            if preview["sequence"] > 3:
                run.stop.touch()
                return dict(reply, command_id=command, read=True)
            tape.value = 7
        return dict(reply, effect=[1, 0, 1, 1] if case == "unchanged" else AREA,
                    command_id="other" if case == "wrong_command" else command, reason="inspected")

    state = run_window_step(run, None, PLAN, request=respond)
    assert state["terminal"] and not state["ok"] and state["reason"] == reason, state
    assert not run.receipt.exists()
    assert len(device.calls) == int(case in ("wrong_command", "unchanged", "changed_again"))
    if device.calls:
        cid = state["stop_report"]["command_id"]
        assert cid and not Ledger.inspect(tmp_path, PLAN.resource, cid)["settled"]


def test_cli_installed_reader_and_prepare_without_opening_a_device(tmp_path, monkeypatch):
    _, tape, device = fixture(tmp_path, monkeypatch, READER)
    monkeypatch.setattr(clients, "owner_directory", lambda: tmp_path / "private")
    client = clients.Client.enroll(READER.node)
    monkeypatch.setattr(window_route, "window_route", lambda placement, installation: None)
    doc = profile("server", READER.node, {"mode": "embedded"})
    settings = dict(runtime=dict(node="computer", windows={READER.node: dict(
        pid=11, created_at=12, width=2, height=2, backend="hid", installation={})}))
    (tmp_path / "settings.json").write_text(json.dumps(settings))
    reader, assignment = tmp_path / "reader.json", tmp_path / "profile.json"
    reader.write_text(json.dumps(asdict(READER)))
    assignment.write_text(json.dumps(doc))
    output = tmp_path / "proposal.json"
    seen = []
    monkeypatch.setattr(window_tool, "_emit", seen.append)
    args = ["--profile", str(assignment), "--plan", str(reader)]
    assert window_tool.main(["prepare", *args, "--allow", "click", "scroll", "--output", str(output)]) == 0
    assert not seen[-1]["installed"] and WindowPlan.from_document(json.loads(output.read_bytes())) == PLAN
    drag_file = tmp_path / "drag.json"
    drag = ["prepare", *args, "--output", str(drag_file), "--drag-ms", "800", "--allow"]
    assert window_tool.main([*drag, "click"]) == 3 and not drag_file.exists()
    assert window_tool.main([*drag, "drag"]) == 0
    timed = WindowPlan.from_document(json.loads(drag_file.read_bytes()))
    assert timed.manual and timed.capabilities[0].duration_ms == 800 and not device.calls
    default = manual_plan(READER, backend="hid", actions=["drag"])
    assert default.capabilities[0].duration_ms == 500 and default.release != timed.release
    spec = {k: getattr(PLAN, k) for k in ("pid", "created_at", "width", "height", "backend")}
    application = replace(PLAN, capabilities=(WindowOperation("panel.open", CLICK, "panel"),))
    with pytest.raises(Refused, match="operation_denied"):
        check_assignment(WindowInstallation(Placement.from_document(doc, local_node="computer"), None, spec, client),
                         application, interactive=True)
    doc.pop("executor")
    assignment.write_text(json.dumps(doc))
    with ExitStack() as held:
        assert window_tool._reserve(held, client.directory)
        assert window_tool.main(["observe", *args]) == 3
        assert seen[-1]["reason"] == "source_busy" and not tape.frames
    assert window_tool.main(["observe", *args]) == 0
    assert seen[-1]["status"] == "observed" and not seen[-1]["result"]["command_id"]
    assert not device.calls and tape.frames == 1 and Path(seen[-1]["result"]["before"]["image"]).is_file()
    assert window_tool.main(["observe", *args, "--frames", "3"]) == 0
    result = seen[-1]
    images = [result["result"]["before"], *result["result"]["following"]]
    assert [image["sequence"] for image in images] == [2, 3, 4]
    assert len({image["session_id"] for image in images}) == 1
    assert len({image["frame_id"] for image in images}) == 3
    assert all(Path(image["image"]).is_file() for image in images)
    assert result["revoked"] and result["cleanup_complete"] and not device.calls and tape.frames == 4
    assert window_tool.main(["observe", *args, "--frames", "9"]) == 0
    assert len(seen[-1]["result"]["following"]) == 8 and tape.frames == 13
    assert window_tool.main(["observe", *args, "--frames", "0"]) == 3
    assert seen[-1]["reason"] == "window.invalid_frame_count" and tape.frames == 13


@pytest.mark.parametrize("reason", ["no_frame", "execution.stopped"])
def test_requested_series_never_replaces_one_missing_frame_or_continues_after_stop(tmp_path, monkeypatch, reason):
    run, tape, device = fixture(tmp_path, monkeypatch, READER)
    read = tape.read_next

    def interrupt(timeout):
        if tape.frames == 1:
            if reason == "no_frame":
                return None
            run.stop.touch()
        return read(timeout)

    tape.read_next = interrupt
    state = run_window_step(run, None, READER, frame_count=4)
    assert state["terminal"] and not state["ok"] and state["reason"] == reason
    assert len(list(run.directory.glob("*.png"))) == 1
    assert state["revoked"] and state["cleanup_complete"] and not device.calls
    assert not run.receipt.exists() and tape.frames <= 2


def test_manual_plan_cannot_be_used_for_a_passive_series(tmp_path, monkeypatch):
    run, tape, device = fixture(tmp_path, monkeypatch)
    state = run_window_step(run, None, PLAN, request=lambda *_: pytest.fail("unexpected prompt"), frame_count=2)
    assert state["reason"] == "window.invalid_frame_count" and not tape.frames and not device.calls


def test_observation_review_matches_the_owner_after_frame_and_control_loss(tmp_path, monkeypatch):
    run, tape, device = fixture(tmp_path, monkeypatch, READER, disconnect=True)
    state = run_window_step(run, None, READER)
    assert state["terminal"] and not state["revoked"] and not state["cleanup_complete"]
    assert state["reason"] == "capture.disconnected" and not state["operations"], state
    assert state["link_failure"] == "execution.control_unavailable"
    assert state["recovery"]["checks"] == ["verify_owner_stop", "check_control", "check_source"]
    before = run.status.read_bytes()
    owner = OwnerAttempt(tmp_path, READER, run.run_id)
    seen = []

    def review(route, run_id, plan, *, resolve, closure_only):
        assert run_id == run.run_id and plan == READER and resolve and closure_only
        seen.append(run_id)
        return owner.inspect(resolve=resolve, closure_only=closure_only)

    def confirm():
        return window_tool.review_window_attempt(tmp_path, run.placement, None, READER, run.run_id)

    monkeypatch.setattr(window_route, "review_attempt", review)
    with pytest.raises(Refused, match="reader_required"):
        window_tool.review_window_attempt(tmp_path, run.placement, None, PLAN, run.run_id)
    with pytest.raises(Refused, match="observation_changed"):
        window_tool.review_window_attempt(tmp_path, run.placement, None, replace(READER, pid=22), run.run_id)
    assert not seen
    result = confirm()
    assert result["status"] == "released" and result["grant"] == state["grant"] and not result["commands"]
    assert result["reason"] == "execution.disconnected" and not result["retry_permitted"]
    assert not result["input_authorized"] and json.loads(Path(result["receipt"]).read_bytes())["run_id"] == run.run_id
    assert confirm() == result and run.status.read_bytes() == before and not tape.frames and not device.calls
    monkeypatch.setattr(window_route, "review_attempt", lambda *a, **k: dict(owner.inspect(), grant="1" * 64))
    with pytest.raises(Refused, match="release_unverified"):
        confirm()


@pytest.mark.parametrize("opened", [False, True])
def test_observation_review_before_publication_requires_a_closed_or_fenced_owner(tmp_path, monkeypatch, opened):
    run, tape, device = fixture(tmp_path, monkeypatch, READER, disconnect=True)
    original = window_route.open_window

    def interrupted(route, run_id, approved):
        if opened:
            with original(route, run_id, approved):
                raise Refused("execution.control_unavailable")
        raise Refused("execution.control_unavailable")

    monkeypatch.setattr(window_route, "open_window", interrupted)
    state = run_window_step(run, None, READER)
    assert state["terminal"] and not state["ok"] and "grant" not in state and not state["events"]
    before = run.status.read_bytes()
    owner = OwnerAttempt(tmp_path, READER, run.run_id)
    monkeypatch.setattr(window_route, "review_attempt", lambda *args, **kwargs: owner.inspect(**kwargs))
    result = window_tool.review_window_attempt(tmp_path, run.placement, None, READER, run.run_id)
    assert result["status"] == ("released" if opened else "refused") and bool(result["grant"]) == opened
    assert not result["commands"] and not result["retry_permitted"] and not result["input_authorized"]
    assert run.status.read_bytes() == before and not tape.frames and not device.calls
    with ExitStack() as stack, pytest.raises(Refused):
        owner.reserve(stack)
    run.status.write_text(json.dumps(dict(state, bound_source={})))
    with pytest.raises(Refused, match="observation_changed"):
        window_tool.review_window_attempt(tmp_path, run.placement, None, READER, run.run_id)


def test_stopped_reader_can_prove_closure_without_authorizing_continuation(tmp_path, monkeypatch):
    from runtime.host_execution.attempts import check_result

    run, tape, device = fixture(tmp_path, monkeypatch, READER, disconnect=True)
    original = window_route.open_window

    def interrupted(route, run_id, approved):
        with original(route, run_id, approved) as link:
            link._control.node.watch.stop("execution.stopped")
            raise Refused("execution.control_unavailable")

    monkeypatch.setattr(window_route, "open_window", interrupted)
    state = run_window_step(run, None, READER)
    assert state["terminal"] and not state["ok"] and "grant" not in state
    owner = OwnerAttempt(tmp_path, READER, run.run_id)
    before = run.status.read_bytes(), owner.journal.entries()
    with pytest.raises(Refused, match="owner_stopped"):
        owner.inspect(resolve=True)
    with pytest.raises(Refused, match="reader_required"):
        OwnerAttempt(tmp_path, replace(READER, backend="hid", capabilities=(
            WindowOperation("sample", CLICK, "panel"),)), run.run_id).inspect(resolve=True, closure_only=True)
    monkeypatch.setattr(window_route, "review_attempt", lambda *args, **kwargs: owner.inspect(**kwargs))

    def review():
        return window_tool.review_window_attempt(tmp_path, run.placement, None, READER, run.run_id)

    result = review()
    assert result["status"] == "closed" and result["reason"] == "execution.stopped"
    assert not result["commands"] and not result["retry_permitted"] and not result["input_authorized"]
    assert result["grant"] == result["stop"]["grant"] == before[1][0].grant
    assert result["stop"]["cancellation"] == "returned" and result["stop"]["command_id"] is None
    assert review() == result and (run.status.read_bytes(), owner.journal.entries()) == before
    assert not owner.journal.entries()[0].resolution and not device.calls and not tape.frames
    with pytest.raises(Refused, match="owner_stopped"):
        owner.inspect(resolve=True)
    closure = json.loads(Path(result["receipt"]).read_bytes())["resolution"]
    with pytest.raises(Refused, match="invalid_resolution"):
        check_result(owner.admission, closure)
    monkeypatch.setattr(window_route, "review_attempt", lambda *a, **k: dict(closure, grant="3" * 64))
    with pytest.raises(Refused, match="grant_changed"):
        review()


def test_file_reply_bound_to_review_and_not_replaceable(tmp_path, monkeypatch):
    run, _, _ = fixture(tmp_path, monkeypatch)
    run.state["operations"] = PLAN.operations

    def respond(message):
        path = Path(message["prompt"])
        assert window_tool.respond(path, {"read": True})["status"] == "submitted"
        with pytest.raises(Refused, match="approval_used"):
            window_tool.respond(path, {"read": True})

    monkeypatch.setattr(window_tool, "_emit", respond)
    answer = window_tool._wait(run, dict(image="frame.png", frame_id="chosen", frame_size=[2, 2]), "command")
    assert answer == dict(read=True, command_id="command", frame_id="chosen")


def test_cli_can_correct_malformed_answers_on_the_same_prompt_without_repeating_input(tmp_path, monkeypatch):
    run, _, device = fixture(tmp_path, monkeypatch)
    prompts = []

    def review(message):
        path = Path(message["prompt"])
        prompts.append(path)
        if message["phase"] == "before":
            valid = dict(action="scroll", ticks=1, area=AREA, reason="inspect")
            mistakes = [(dict(valid, ticks=True), "invalid_scroll"), (dict(valid, action="drag"), "operation_denied")]
        else:
            valid = dict(effect=AREA, reason="panel_changed")
            mistakes = [({"effect": AREA}, "invalid_confirmation"),
                        (dict(valid, effect=[2, 0, 1, 1]), "outside_source"),
                        (dict(valid, command_id="other"), "invalid_reply")]
        for data, reason in mistakes:
            with pytest.raises(Refused, match=reason):
                window_tool.respond(path, data)
            assert not path.with_suffix(".reply").exists()
        assert window_tool.respond(path, valid)["status"] == "submitted"

    monkeypatch.setattr(window_tool, "_emit", review)
    state = run_window_step(run, None, PLAN, request=lambda preview, command: window_tool._wait(run, preview, command))
    assert state["ok"] and state["status"] == "confirmed" and len(prompts) == 2, state
    assert len(device.calls) == 1
    with pytest.raises(Refused, match="review_closed"):
        window_tool.respond(prompts[-1], {"read": True})


@pytest.mark.parametrize("when", ["before", "after"])
def test_control_loss_ends_the_current_prompt_immediately(tmp_path, monkeypatch, when):
    run, tape, device = fixture(tmp_path, monkeypatch)
    prompt = []

    def interrupt(message):
        path = Path(message["prompt"])
        if message["phase"] == when:
            prompt.append(path)
            run._link.executor.request_stop(cause="control_lost", failure="execution.control_unavailable")
        else:
            window_tool.respond(path, dict(action="click", area=AREA, reason="inspect"))

    monkeypatch.setattr(window_tool, "_emit", interrupt)
    # Never sleep through a lost lease or wait for the full interactive deadline.
    clock = type("Clock", (), dict(monotonic_ns=window_tool.time.monotonic_ns,
                                   sleep=lambda _: pytest.fail("waited after control loss")))
    monkeypatch.setattr(window_tool, "time", clock)
    state = run_window_step(run, None, PLAN, request=lambda preview, command: window_tool._wait(run, preview, command))
    assert state["terminal"] and not state["ok"] and state["link_failure"] == "execution.control_unavailable"
    assert state["cleanup_complete"] and state["revoked"] and not run.receipt.exists()
    assert len(device.calls) == (1 if when == "after" else 0)
    assert tape.frames == (3 if when == "after" else 1)
    if when == "after":
        assert state["command_id"] and state["review"]
    with pytest.raises(Refused, match="review_closed"):
        window_tool.respond(prompt[0], {"read": True})


@pytest.mark.parametrize("opened", [False, True])
def test_manual_review_fences_only_offers_that_never_received_a_grant(tmp_path, monkeypatch, opened):
    run, tape, device = fixture(tmp_path, monkeypatch, PLAN, disconnect=True)
    original = window_route.open_window

    def interrupted(route, run_id, approved):
        if opened:
            with original(route, run_id, approved):
                raise Refused("execution.control_unavailable")
        raise CaptureError("capture.execution.release_guard_deadline")

    monkeypatch.setattr(window_route, "open_window", interrupted)
    state = run_window_step(run, None, PLAN, request=lambda *args: pytest.fail("unexpected prompt"))
    assert not state["ok"] and not state["events"] and "grant" not in state
    before = run.status.read_bytes()
    owner = OwnerAttempt(tmp_path, PLAN, run.run_id)
    monkeypatch.setattr(window_route, "review_attempt", lambda *args, **kwargs: owner.inspect(**kwargs))

    def resolve():
        return window_tool.review_window_attempt(tmp_path, run.placement, None, PLAN, run.run_id)

    if opened:
        with pytest.raises(Refused, match="manual_grant_started"):
            resolve()
        assert not (run.directory / "manual-refusal.json").exists()
    else:
        result = resolve()
        assert result == resolve() and result["status"] == "refused" and not result["grant"]
        assert not result["commands"] and not result["retry_permitted"] and not result["input_authorized"]
        assert Path(result["receipt"]).name == "manual-refusal.json"
        with ExitStack() as stack, pytest.raises(Refused):
            owner.reserve(stack)
    assert run.status.read_bytes() == before and not tape.frames and not device.calls


def test_expired_review_cannot_accept_a_late_answer(tmp_path, monkeypatch):
    run, _, _ = fixture(tmp_path, monkeypatch)
    run.state["operations"] = PLAN.operations
    clock = iter((0, 180_000_000_000, 180_000_000_001))
    monkeypatch.setattr(window_tool, "time", type("Clock", (), {"monotonic_ns": clock.__next__}))

    def respond(message):
        path = Path(message["prompt"])
        with pytest.raises(Refused, match="review_timeout"):
            window_tool.respond(path, {"read": True})
        assert not path.with_suffix(".reply").exists()

    monkeypatch.setattr(window_tool, "_emit", respond)
    with pytest.raises(Refused, match="review_timeout"):
        window_tool._wait(run, dict(image="frame.png", frame_id="chosen", frame_size=[2, 2]), None)


def test_named_manual_approval_cannot_replace_application_or_authorize_a_second_operation(tmp_path):
    journal = tmp_path / "ledger"
    application = replace(PLAN, capabilities=(WindowOperation("panel.open", CLICK, "panel"),))
    path = tmp_path / "window-plan.json"
    path.write_text(json.dumps(asdict(application)))
    with pytest.raises(Refused, match="no_plan"):
        verification_node.approved_plan(tmp_path, journal, PLAN.release)
    with pytest.raises(Refused, match="invalid_manual_plan"):
        verification_node.approve_manual(tmp_path, PLAN.node, application)
    with pytest.raises(Refused, match="invalid_manual_plan"):
        replace(PLAN, capabilities=(*PLAN.capabilities, *application.capabilities))
    with pytest.raises(Refused, match="invalid_manual_plan"):
        replace(PLAN, capabilities=(replace(PLAN.capabilities[0], max_uses=None),))
    verification_node.approve_manual(tmp_path, PLAN.node, PLAN)
    assert PLAN.release.startswith("manual.1.")
    assert verification_node.approved_plan(tmp_path, journal, PLAN.release) == (PLAN, None)
    assert verification_node.approved_plan(tmp_path, journal, application.release) == (application, None)
    with pytest.raises(Refused, match="approval_used"):
        verification_node.approve_manual(tmp_path, PLAN.node, PLAN)
    allowance = WindowAllowance(PLAN)
    allowance.consume("manual.scroll")
    with pytest.raises(Refused, match="limit"):
        allowance.check("manual.click")


def test_private_keyboard_recipe_never_enters_history_or_requests(tmp_path, monkeypatch):
    keyboard = dict(find=dict(key="F", modifiers=["CTRL"]), submit=dict(key="ENTER"),
                    search=dict(text="sample phrase"))
    plan = manual_plan(READER, backend="hid", actions=[], keyboard=keyboard)
    assert WindowPlan.from_document(json.loads(json.dumps(asdict(plan)))) == plan
    for bad in (dict(key="ALT+TAB"), dict(key="F", modifiers=["CTRL", "CTRL"]), dict(text="line\n"),
                dict(text=""), dict(key="F", modifiers=["META"]), dict(key="F", text="other")):
        with pytest.raises(Refused):
            manual_plan(READER, backend="hid", actions=[], keyboard=dict(bad=bad))
    run, _, device = fixture(tmp_path, monkeypatch, plan)

    def respond(preview, command):
        data = dict(frame_id=preview["frame_id"], reason="reviewed")
        return (dict(data, command_id=command, effect=AREA) if command
                else dict(data, action="search", anchor=AREA))

    state = run_window_step(run, None, plan, request=respond)
    assert state["ok"] and device.calls == [("manual.search", {"element": plan.slot})]
    assert "sample phrase" not in json.dumps(state)
    assert "sample phrase" not in json.dumps(HistoryView.open(run.directory / "history.sqlite3").events())
