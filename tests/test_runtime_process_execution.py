"""A process uses the same command journal and STOP as a window. No desktop or game required."""

from contextlib import contextmanager, closing, ExitStack
from dataclasses import asdict, replace
import json
import sys
from threading import Event, Thread
from time import time
from types import SimpleNamespace
from uuid import uuid4

import pytest

from runtime.host_capture.protocol import CaptureError, message
from runtime.host_execution import process_run
from runtime.host_execution.ledger import Ledger
from runtime.host_execution.process_contract import (RESOURCE, START, STOP, ProcessBinding, ProcessCommand,
                                                     ProcessGrant, ProcessObservation, ProcessPlan)
from runtime.host_execution.process_owner import Instance, ProcessOwner, ProcessSlot
from runtime.host_execution.process_session import ProcessPlacement
from runtime.host_execution.protocol import Refused, invoke, read, window_instance
from runtime.host_execution.reconcile import Operator, prepare_assignment
from runtime.host_execution.review_node import ReviewService
from runtime.host_execution.review_policy import POLICY
from runtime.host_execution.session import ExecutionLease
from runtime.program.history import HistoryView


class Device:
    def __init__(self):
        self.instance = Instance(101, 1000)
        self.calls = []
        self.before = lambda: None
        self.after = lambda: None

    def current(self):
        return self.instance

    def stop(self, expected, checkpoint):
        assert self.instance == expected
        self.before()
        checkpoint()
        self.calls.append(STOP)
        self.instance = None
        self.after()

    def start(self, checkpoint):
        self.before()
        checkpoint()
        self.calls.append(START)
        self.instance = Instance(101, 2000)
        return self.instance


class Lane:
    def __init__(self, owner, name, *, lose=None):
        self.owner, self.name, self.lose = owner, name, lose

    def exchange(self, request, timeout, stop):
        answer = self.owner.exchange(self.name, request)
        if self.lose and read(request)["op"] == self.lose:
            raise CaptureError("capture.disconnected")
        return answer


@pytest.fixture
def slot(tmp_path, monkeypatch):
    plan = ProcessPlan("client", "1" * 32, "assigned-window", "2" * 64, int(time()) + 600, (STOP, START))
    slot = ProcessSlot(plan, Device())
    slot.lose = None

    @contextmanager
    def connect(access, binding, run_id):
        assert access is slot
        with closing(ProcessOwner(tmp_path, slot, binding, run_id)) as node:
            commands, control = Lane(node, "commands", lose=slot.lose), Lane(node, "control")
            with closing(ExecutionLease(commands, control, run_id=run_id, release=plan.release, binding=binding,
                                        grant_type=ProcessGrant)) as lease:
                yield lease

    monkeypatch.setattr(process_run, "process_lease", connect)
    return slot


def prepare(tmp_path, slot, *scope):
    placement = ProcessPlacement("server", "host", ProcessBinding(slot.plan, scope))
    return process_run.ProcessRun(tmp_path, placement, scenario="sample", scope="process")


def observe(tmp_path, slot):
    run = prepare(tmp_path, slot)
    with run.open(slot) as session:
        session.observe()
    run.complete()
    return run


def inspect(tmp_path, run):
    key = tmp_path / "private"
    prepare_assignment(key, node="client", resource=RESOURCE, operator="reviewer", permission="inspect", duration_s=60)
    (key / POLICY).replace(tmp_path / POLICY)
    service = ReviewService(tmp_path, assigned=("client", RESOURCE))
    operator = Operator(key / "operator.json")

    return operator.exchange(service, "inspect", dict(grant=run.state["grant"], command_id=run.state["command_id"]))


def test_restart_requires_two_independent_proofs_and_keeps_history(tmp_path, slot):
    initial = observe(tmp_path, slot)
    run = prepare(tmp_path, slot, STOP, START)
    with run.open(slot, after_run=initial.run_id) as session:
        assert session.stop().state == "stopped"
        assert session.start().state == "running"
    run.complete()
    proof = inspect(tmp_path, run)
    assert proof["confirmation"] == run.state["process"] and proof["settled"]
    assert run.state["result"]["instance_id"] == window_instance("client", "assigned-window", 101, 2000)
    assert initial.state["process"]["instance_id"] != run.state["process"]["instance_id"]
    assert slot.device.calls == [STOP, START] and not run.state["result"]["window_verified"]
    events = HistoryView.open(run.directory / "history.sqlite3").events()["events"]
    assert [row["phase"] for row in events] == ["intent", "receipt", "confirmation"] * 2
    assert [row["data"]["observation"]["sequence"] for row in events if "observation" in row["data"]] == [1, 2, 3, 4]
    assert len(set(run.state["result"]["commands"])) == 2
    with pytest.raises(Refused, match="instance_changed"):
        with prepare(tmp_path, slot, STOP).open(slot, after_run=initial.run_id) as session:
            session.stop()
    assert slot.device.calls == [STOP, START]


def test_previous_protocol_cannot_open_an_owner_without_the_shared_interlock(tmp_path, slot):
    binding = ProcessBinding(slot.plan, (STOP,))
    with closing(ProcessOwner(tmp_path, slot, binding, uuid4().hex)) as owner:
        request = message(dict(v="screph.execution.4", request=uuid4().hex, op="open", run=owner.grant.run,
                               release=slot.plan.release, binding=binding.digest))
        with pytest.raises(Refused, match="execution.invalid_message"):
            owner.exchange("commands", request)
        assert not owner.watch.contacted and not slot.device.calls


def test_prior_stop_and_rewritten_observation_prevent_dispatch(tmp_path, slot):
    initial = observe(tmp_path, slot)
    initial.stop.touch()
    with pytest.raises(Refused, match="execution.stopped"):
        with prepare(tmp_path, slot, STOP).open(slot, after_run=initial.run_id):
            pytest.fail("opened after STOP")
    fresh = observe(tmp_path, slot)
    state = json.loads(fresh.status.read_bytes())
    state["process"]["revision"] = "0" * 32
    fresh.status.write_text(json.dumps(state), encoding="utf-8")
    with pytest.raises(Refused, match="invalid_history"):
        with prepare(tmp_path, slot, STOP).open(slot, after_run=fresh.run_id):
            pytest.fail("opened after tampering")
    assert not slot.device.calls


def test_stop_between_operations_keeps_confirmed_exit(tmp_path, slot):
    initial = observe(tmp_path, slot)
    run = prepare(tmp_path, slot, STOP, START)
    try:
        with run.open(slot, after_run=initial.run_id) as session:
            session.stop()
            initial.stop.touch()
            session.start()
    except Refused as exc:
        run.fail(exc)
    assert slot.device.calls == [STOP]
    assert run.state["status"] == "stopped" and not run.state["review"]
    last = run.state["recovery"]["last_confirmed"]
    assert last["operation"] == STOP and last["process"]["instance_id"] is None


@pytest.mark.parametrize("lose", ("submit", "confirm"))
def test_lost_reply_is_reviewable_and_never_resent(tmp_path, slot, lose):
    initial = observe(tmp_path, slot)
    slot.lose = lose
    run = prepare(tmp_path, slot, STOP, START)
    try:
        with run.open(slot, after_run=initial.run_id) as session:
            session.stop()
            session.start()
    except Refused as exc:
        run.fail(exc)
    assert slot.device.calls == [STOP] and not run.state["ok"]
    assert run.state["review"]["action"] == "inspect" and not run.state["retry_permitted"]
    record = inspect(tmp_path, run)
    assert record["receipt"]["status"] == "completed" and record["settled"] == (lose == "confirm")
    if lose == "submit":
        assert record["evidence_types"] == ["receiver"]
        with pytest.raises(Refused, match="reconciliation_required"):
            Ledger(tmp_path, RESOURCE)
        Ledger(tmp_path, "desktop.pointer").close()
        assert observe(tmp_path, slot).state["result"]["state"] == "stopped"
    else:
        assert record["confirmation"]["instance_id"] is None


def test_lease_denies_arbitrary_arguments_duplicate_effect_and_old_proof(tmp_path, slot):
    binding = ProcessBinding(slot.plan, (STOP, START))
    with closing(ProcessOwner(tmp_path, slot, binding, uuid4().hex)) as owner:
        grant = owner.grant.identity
        lane = Lane(owner, "commands")
        with pytest.raises(Refused, match="control_required"):
            invoke(lane, "process.observe", grant=grant)
        invoke(Lane(owner, "control"), "pulse", grant=grant, serial=1)
        before = ProcessObservation.read(invoke(lane, "process.observe", grant=grant), grant)
        command = ProcessCommand(uuid4().hex, uuid4().hex, owner.grant.run, STOP, before)
        for extra in (dict(pid=101), dict(path="file"), dict(argv=[]), dict(operation="system.run")):
            with pytest.raises(Refused, match="invalid_command"):
                invoke(lane, "submit", grant=grant, intent=dict(asdict(command), **extra))
        assert not slot.device.calls
        intent = asdict(command)
        receipt = invoke(lane, "submit", grant=grant, intent=intent)
        assert invoke(lane, "submit", grant=grant, intent=intent) == receipt
        with pytest.raises(Refused, match="id_conflict"):
            invoke(lane, "submit", grant=grant, intent=dict(intent, step=uuid4().hex))
        with pytest.raises(Refused, match="not_confirmed"):
            invoke(lane, "confirm", grant=grant, id=command.id, after=asdict(before))
        assert slot.device.calls == [STOP]
        after = invoke(lane, "process.observe", grant=grant)
        slot.device.instance = Instance(101, 2000)
        with pytest.raises(Refused, match="instance_changed"):
            invoke(lane, "confirm", grant=grant, id=command.id, after=after)
        assert not Ledger.inspect(tmp_path, RESOURCE, command.id)["settled"]


def test_live_control_vetoes_pending_dispatch_and_busy_window_blocks_admission(tmp_path, slot):
    binding = ProcessBinding(slot.plan, (STOP,))
    with closing(Ledger(tmp_path, "desktop.pointer")), pytest.raises(Refused, match="resource_busy"):
        ProcessOwner(tmp_path, slot, binding, uuid4().hex)
    with closing(Ledger(tmp_path, "window.observe.101")), pytest.raises(Refused, match="resource_busy"):
        ProcessOwner(tmp_path, slot, binding, uuid4().hex)
    with closing(ProcessOwner(tmp_path, slot, binding, uuid4().hex)) as owner:
        commands, control = Lane(owner, "commands"), Lane(owner, "control")
        grant = owner.grant.identity
        invoke(control, "pulse", grant=grant, serial=1)
        before = ProcessObservation.read(invoke(commands, "process.observe", grant=grant), grant)
        intent = asdict(ProcessCommand(uuid4().hex, uuid4().hex, owner.grant.run, STOP, before))
        ready, resume, receipts = Event(), Event(), []
        slot.device.before = lambda: (ready.set(), resume.wait(3))
        worker = Thread(target=lambda: receipts.append(invoke(commands, "submit", grant=grant, intent=intent)))
        worker.start()
        try:
            assert ready.wait(2)
            assert invoke(control, "stop", grant=grant, cause="requested") == "revoked"
        finally:
            resume.set()
            worker.join(3)
        assert receipts[0]["status"] == "rejected" and not slot.device.calls
    with pytest.raises(Refused, match="scope_denied"):
        ProcessBinding(replace(slot.plan, allowed=(STOP,)), (START,))


def test_unresolved_click_does_not_prevent_process_access(tmp_path, slot):
    with closing(Ledger(tmp_path, "desktop.pointer")) as held:
        held.insert("other", "old", dict(id="click", status="unknown"), origin={}, settled=False)
    initial = observe(tmp_path, slot)
    run = prepare(tmp_path, slot, STOP)
    with run.open(slot, after_run=initial.run_id) as session:
        session.stop()
    assert slot.device.calls == [STOP]
    assert not Ledger.inspect(tmp_path, "desktop.pointer", "click")["settled"]


def test_live_process_identity_after_slow_call_does_not_repeat_an_effect(tmp_path, slot):
    tick = [1]
    binding = ProcessBinding(slot.plan, (STOP,))
    with closing(ProcessOwner(tmp_path, slot, binding, uuid4().hex, now=lambda: tick[0])) as owner:
        grant = owner.grant.identity
        lane = Lane(owner, "commands")
        invoke(Lane(owner, "control"), "pulse", grant=grant, serial=1)
        before = ProcessObservation.read(invoke(lane, "process.observe", grant=grant), grant)
        command = ProcessCommand(uuid4().hex, uuid4().hex, owner.grant.run, STOP, before)
        tick[0] += owner.grant.max_age_ns
        receipt = invoke(lane, "submit", grant=grant, intent=asdict(command))
        assert receipt["status"] == "completed" and slot.device.calls == [STOP]
        assert invoke(lane, "submit", grant=grant, intent=asdict(command)) == receipt
        tick[0] += 1
        fresh = invoke(lane, "process.observe", grant=grant)
        assert invoke(lane, "confirm", grant=grant, id=command.id, after=fresh) is True
    assert Ledger.inspect(tmp_path, RESOURCE, command.id)["settled"] and slot.device.calls == [STOP]


@pytest.mark.parametrize("exit_received", (True, False))
def test_preassigned_window_only_requests_close_and_requires_process_exit(tmp_path, monkeypatch, slot, exit_received):
    from runtime.host_execution import process_windows as windows

    initial = windows.InitialWindow(37, 101, 1000)
    app = SimpleNamespace(verify_owner=lambda: None, initial=initial, executable="fixture.exe")
    closed, messages = [], []
    lifetime = SimpleNamespace(alive=lambda: not closed, close=lambda: closed.append(True))
    monkeypatch.setattr(windows, "WindowsWindowLifetime", lambda identity: lifetime)
    monkeypatch.setattr(windows.InitialWindow, "inspect", lambda hwnd, exe: initial)
    monkeypatch.setattr(windows, "_gone", lambda expected: bool(messages) and exit_received)
    monkeypatch.setattr(windows, "monotonic", iter((0, 11)).__next__)
    monkeypatch.setitem(sys.modules, "win32con", SimpleNamespace(WM_CLOSE=16))
    monkeypatch.setitem(sys.modules, "win32gui", SimpleNamespace(PostMessage=lambda *args: messages.append(args)))
    slot.device = windows.WindowsProcess(app)
    before = observe(tmp_path, slot)
    run = prepare(tmp_path, slot, STOP)
    try:
        with run.open(slot, after_run=before.run_id) as session:
            session.stop()
        run.complete()
    except Refused as exc:
        run.fail(exc)
    assert messages == [(37, 16, 0, 0)]
    assert run.state["ok"] is exit_received and bool(closed) is exit_received
    if not exit_received:
        assert run.state["reason"] == "process.exit_unconfirmed"
        assert run.state["review"]["action"] == "inspect"
        assert not Ledger.inspect(tmp_path, RESOURCE, run.state["command_id"])["settled"]
    slot.device.retire()
    assert closed == [True]


def test_window_qualification_requires_same_subject_exact_birth_and_a_single_use_read(tmp_path, slot, monkeypatch):
    from runtime.host_execution import session_node as node
    from runtime.host_execution.session_handoff import SessionHandoff
    from runtime.host_execution.window_plan import WindowPlan

    initial = observe(tmp_path, slot)
    run = prepare(tmp_path, slot, STOP, START)
    with run.open(slot, after_run=initial.run_id) as session:
        session.stop()
        session.start()
    run.complete()
    placement = SimpleNamespace(client_id=slot.plan.client_id, capture_node="client", source="assigned-window",
                                resource=None)
    handoff = SessionHandoff.load(tmp_path, placement, title_prefix="Device ", width=500, height=300,
                                  revision="a" * 64, process_run=run.run_id, interruption=None)
    request = handoff.request
    assert request.start.previous_instance_id == initial.state["process"]["instance_id"]
    assert request.start.command_id == run.state["result"]["commands"][-1]
    handoff.write_request(tmp_path / "request.json")
    assert b'"pid"' not in (tmp_path / "request.json").read_bytes()
    old = WindowPlan("client", "assigned-window", 101, 1000, "Device ", 500, 300, "a" * 64, None, ())
    surface = node.Surface(123, 101, 2000, "test.exe", 1, "owner", "Device A", "Console", 20, 40, 500, 300)
    windows = []
    monkeypatch.setattr(node, "_windows", lambda pid, birth: windows if (pid, birth) == (101, 2000) else None)
    monkeypatch.setattr(node, "inspect_surface", lambda hwnd, pid: surface)
    options = dict(valid_for_s=60, max_frames=2, wait_s=0, stopped=lambda: False)
    with pytest.raises(Refused, match="window_timeout"):
        node.prepare(tmp_path, request, **options)
    with pytest.raises(Refused, match="execution.stopped"):
        node.prepare(tmp_path, request, **dict(options, stopped=lambda: True))
    windows.extend([123, 456])
    with pytest.raises(Refused, match="ambiguous_window"):
        node.prepare(tmp_path, request, **options)
    windows.pop()
    with pytest.raises(Refused, match="subject_missing"):
        node.prepare(tmp_path, request, **options)
    node.remember_subject(tmp_path, old, replace(surface, created_at=1000))
    draft = node.prepare(tmp_path, request, **options)
    with pytest.raises(Refused, match="subject_changed"):
        node.issue(tmp_path, replace(draft, surface=replace(surface, title="Device B")))
    with pytest.raises(Refused, match="invalid_window"):
        node.issue(tmp_path, replace(draft, surface=replace(surface, created_at=2001)))
    with pytest.raises(Refused, match="start_not_recorded"):
        node.prepare(tmp_path, replace(request, start=replace(request.start, command_id=uuid4().hex)), **options)
    plan = node.issue(tmp_path, draft)
    assert not plan.operations and plan.backend is None and plan.max_frames == 2
    assert node.approved(tmp_path, plan.release) == (plan, surface.hwnd)
    from runtime.host_capture import window as capture
    from runtime.host_execution import verification_node, window_console
    from runtime.host_execution.owner import SessionWitness

    window = SimpleNamespace(title=surface.title, process_id=surface.pid, rect=surface,
                             reference=SimpleNamespace(native_id=surface.hwnd))
    lifetime = SimpleNamespace(alive=lambda: True, close=lambda: None)
    monkeypatch.setattr("screph_process.windows_window_lifetime.WindowsWindowLifetime", lambda identity: lifetime)
    monkeypatch.setattr(window_console, "journal_directory", lambda: tmp_path)
    monkeypatch.setattr("runtime.host_execution.ledger.journal_directory", lambda: tmp_path)
    monkeypatch.setattr("runtime.host_execution.window_device._actuator", lambda *_: pytest.fail("input opened"))

    def source(pid, *, hwnd, read_limit):
        assert pid == plan.pid and hwnd == surface.hwnd and read_limit == 2
        return SimpleNamespace(native_window=window)

    def serve(stack, assignment, prepare, **kwargs):
        selected, bind = prepare(stack)
        with closing(bind(window)) as witness:
            assert isinstance(witness, SessionWitness)
            selected.check_frame()
            assert witness.verify_surface() > 0
            monkeypatch.setattr(node, "inspect_surface", lambda *_: replace(surface, hwnd=456))
            with pytest.raises(Refused, match="target_changed"):
                witness.verify_surface()
            monkeypatch.setattr(node, "inspect_surface", lambda *_: surface)

    monkeypatch.setattr(capture, "WindowSource", source)
    monkeypatch.setattr(window_console.bridge, "serve", serve)
    restored_id = uuid4().hex
    with ExitStack() as owner:
        window_console._start(owner, dict(node=plan.node, release=plan.release, run=restored_id, encoding="raw"))
    from runtime.host_execution.attempts import ResumeBinding
    from runtime.host_execution.window_plan import ResumedWindow

    resume = ResumeBinding(uuid4().hex, restored_id, "c" * 64)
    continuation = ResumedWindow(plan.node, plan.slot, plan.pid, plan.created_at, plan.title_prefix,
                                 plan.width, plan.height, plan.revision, None, (), resume=resume, admission=1, previous="")
    assert node.resumed_surface(tmp_path, continuation) == surface
    with pytest.raises(Refused, match="qualification_missing"):
        node.resumed_surface(tmp_path, replace(continuation, resume=replace(resume, session_run=uuid4().hex)))
    monkeypatch.setattr(node, "inspect_surface", lambda *_: replace(surface, hwnd=456))
    with pytest.raises(Refused, match="target_changed"):
        node.resumed_surface(tmp_path, continuation)
    monkeypatch.setattr(node, "inspect_surface", lambda *_: surface)
    with ExitStack() as owner, pytest.raises(Refused, match="approval_used"):
        node.consume(owner, tmp_path, plan, surface.hwnd, uuid4().hex)

    def resumed_source(pid, *, hwnd, read_limit):
        assert pid == plan.pid and hwnd == surface.hwnd and read_limit is None
        return SimpleNamespace(native_window=window)

    def read_only(stack, assignment, prepare, **kwargs):
        kwargs["admission"].reserve(stack)
        selected, bind = prepare(stack)
        with closing(bind(window)) as reader:
            assert not reader.operations
            selected.check_frame()
            monkeypatch.setattr(window_console, "inspect_surface", lambda *_: replace(surface, title="Device B"))
            with pytest.raises(window_console.CaptureError, match="target_changed"):
                selected.check_frame()

    monkeypatch.setattr(capture, "WindowSource", resumed_source)
    monkeypatch.setattr(verification_node, "approved_plan", lambda *args: (continuation, None))
    monkeypatch.setattr(window_console, "inspect_surface", lambda *_: surface)
    monkeypatch.setattr(window_console.bridge, "serve", read_only)
    assignment = dict(node=plan.node, release=continuation.release, run=uuid4().hex, encoding="raw")
    with ExitStack() as owner:
        window_console._start(owner, assignment)
    with ExitStack() as owner, pytest.raises(Refused, match="resume.already_claimed"):
        window_console._start(owner, dict(assignment, run=uuid4().hex))
    assert slot.device.calls == [STOP, START]
