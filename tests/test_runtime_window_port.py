"""An external loop calls physical I/O directly. No application, OS input or live socket required."""

from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from dataclasses import asdict, replace
import json
import sqlite3
from threading import Event
from time import perf_counter_ns
from types import SimpleNamespace
from uuid import uuid4

import pytest

from runtime.host_capture.protocol import CaptureError
from runtime.host_execution import window_resource_node as devices, window_route
from runtime.host_execution.ledger import Ledger
from runtime.host_execution.liveness import ControlLoss, InterlockedDevice
from runtime.host_execution.owner import ConditionDevice, DevicePort, ExecutionNode
from runtime.host_execution.protocol import DESKTOP_RESOURCE, Refused, window_instance
from runtime.host_execution.reservation import ResourceReservation
from runtime.host_execution.testing import connect
from runtime.host_execution.window_identity import Surface
from runtime.host_execution.drag import DRAG
from runtime.host_execution.window_actions import CLICK, CTRL_CLICK, FOCUS, HOTKEY, KEY, MOVE, SCROLL, TEXT
from runtime.host_execution.window_port import InputState, WindowResource, open_window, read_input_state, read_receipt
from runtime.program.history import HistoryError, HistoryView, RunHistory
from tests.test_runtime_host_capture import Tape, endpoint


class WindowTape(Tape):
    def __init__(self):
        super().__init__()
        self.session = uuid4().hex

    def read_next(self, timeout=None):
        packet = super().read_next(timeout)
        return replace(packet, frame_ref=replace(packet.frame_ref, session_id=self.session))


class Display(DevicePort, ConditionDevice, InterlockedDevice):
    direct = True

    def __init__(self, mounted):
        self.port = mounted
        self.resource = mounted.resource
        self.operations = mounted.operations
        self.calls = []
        self.focused = not self.conditions
        self.loss = None

    def control_loss(self):
        return self.loss

    @property
    def conditions(self):
        return self.port.conditions

    def metadata(self, binding, operation):
        if operation == "window.layout":
            return 0x04090409
        if operation == "window.pointer":
            return [0, 1]
        return dict(instance_id=self.port.endpoint.instance_id, pid=3, native_id=55, title="Private window",
                    client_rect=[0, 0, 2, 2], width=2, height=2, work_area=[0, 0, 10, 10],
                    foreground=self.focused, reference=binding.digest)

    def condition(self, operation, binding):
        return self.focused

    def validate(self, operation, arguments, binding):
        self.port.resolve(operation, arguments, binding)

    def perform(self, operation, arguments, binding, checkpoint):
        checkpoint("applying")
        self.focused = True
        self.calls.append(operation)
        return "not_held" if operation in (FOCUS, MOVE, SCROLL) else "confirmed"

    def cancel(self):
        pass

    close = cancel


@pytest.fixture
def io(tmp_path, monkeypatch):
    surface = Surface(55, 3, 5, "private.exe", 1, "private", "Private window", "edit", -1200, 100, 2, 2)
    peer = "d" * 64
    monkeypatch.setattr(devices, "inspect_surface", lambda *args, **kwargs: surface)
    assignment = dict(node="workcell", slot="left", pairing=peer, hwnd=55, backend="hid",
                      operations=(FOCUS, CLICK, MOVE, SCROLL, CTRL_CLICK, KEY, HOTKEY, TEXT, DRAG),
                      instance_id=window_instance("workcell", "left", 3, 5))
    ref = devices.assign(tmp_path, **assignment)
    path = tmp_path / "resource.json"
    path.write_text(json.dumps(asdict(ref)))
    assert all(value not in path.read_text() for value in ("Private", "hwnd", "pid", "exe", "pairing"))
    route = window_route.ResidentWindow(SimpleNamespace(binding=SimpleNamespace(node=ref.node)), DESKTOP_RESOURCE)
    rig = SimpleNamespace(assignment=assignment, resource=WindowResource.read(path), route=route, lost=False,
                          history=RunHistory(tmp_path / "history.sqlite3", run_id="program", versions={"io": 1}),
                          stop=Event(), opens=0)

    def launch(route, run_id, *, release, validate, approval, **kw):
        mounted = devices.mount(tmp_path, node=ref.node, pairing=peer, release=release)
        expected = {"presentation_run": rig.history.run_id} if mounted.endpoint.access in ("input", "focus") else {}
        assert kw["optional"] == expected and "presentation_run" not in approval
        rig.opens += 1
        rig.device = device = Display(mounted)
        tape = WindowTape()
        publisher = endpoint(tape)
        publisher.binding = replace(publisher.binding, kind="window", session_id=tape.session)
        node = ExecutionNode(tmp_path, resource=mounted.resource, open_pair=lambda _: (publisher, device),
                             instance_id=ref.instance_id,
                             admission=ResourceReservation.for_endpoint(tmp_path, mounted.endpoint, run_id),
                             run=run_id, release=release, clock_ns=lambda: tape.frames * 100 + 5)
        validate(node.binding, node.grant)
        rig.node = node
        rig.watch = node.watch
        return connect(node, lose_receipt=rig.lost)

    monkeypatch.setattr(window_route, "open_lanes", launch)
    rig.open = lambda **kwargs: open_window(route, rig.resource, history=rig.history, stopped=rig.stop.is_set, **kwargs)
    with rig.history:
        yield rig


@pytest.mark.parametrize("phase", ["capture", "observation", "before_claim", "intent"])
def test_revoked_frame_stops_the_lease_before_return_or_input(io, monkeypatch, phase):
    with io.open() as port:
        read, event = port._link.read_next, port._event
        buffers = []

        def borrowed(timeout):
            packet = read(timeout)
            buffers.append(memoryview(packet.pixels))
            result = replace(packet, pixels=buffers[-1])
            if phase == "capture":
                buffers[-1].release()
            return result

        def record(step, name, **fields):
            event(step, name, **fields)
            if phase == name:
                buffers[-1].release()

        monkeypatch.setattr(port._link, "read_next", borrowed)
        monkeypatch.setattr(port, "_event", record)
        if phase in ("capture", "observation"):
            with pytest.raises(CaptureError, match="capture.frame_invalidated"):
                port.capture()
        else:
            frame = port.capture()
            if phase == "before_claim":
                frame.packet.pixels.release()
                # A newer valid frame cannot authorize an operation on the revoked one.
                assert port.capture().packet.pixels_valid
            with pytest.raises(Refused, match="execution.frame_invalidated"):
                port.click_area((0, 0, 1, 1), frame=frame)
        assert port.control().stopped
    assert port.cleanup_complete and not io.device.calls
    rows = HistoryView.open(io.history.path).events()["events"]
    assert not any(row["phase"] == "receipt" for row in rows)
    assert sum(row["phase"] == "intent" for row in rows) == int(phase == "intent")
    if phase == "intent":
        blocked, = [row["data"] for row in rows if row["phase"] == "decision"]
        assert blocked["status"] == "blocked" and blocked["reason"] == "execution.frame_invalidated"


@pytest.mark.parametrize("phase", ["intent", "receipt"])
def test_failed_history_stops_the_lease_and_prevents_reopening(io, phase):
    with closing(sqlite3.connect(io.history.path)) as db:
        db.execute(f"CREATE TRIGGER stop BEFORE INSERT ON events WHEN NEW.phase='{phase}' "
                   "BEGIN SELECT RAISE(FAIL,'disk'); END")
    with pytest.raises(HistoryError, match="history.write_failed"):
        with io.open() as port:
            port.click_area((0, 0, 1, 1), frame=port.capture())
    assert port.cleanup_complete and port.stop_report.reason == "execution.stopped"
    assert io.device.calls == ([] if phase == "intent" else [CLICK])
    assert io.history.closed
    with pytest.raises(HistoryError, match="history.writer_stopped"):
        with io.open():
            pytest.fail("failed history reopened")
    assert io.opens == 1
    events = HistoryView.open(io.history.path).events()["events"]
    assert events[-1]["phase"] == ("observation" if phase == "intent" else "intent")


def test_interrupt_during_history_write_stops_without_masking_the_interrupt(io, monkeypatch):
    def interrupt(path, expected):
        assert path == io.history.path
        raise KeyboardInterrupt

    with pytest.raises(KeyboardInterrupt):
        with io.open() as port:
            frame = port.capture()
            monkeypatch.setattr("runtime.program.history._check_path", interrupt)
            port.click_area((0, 0, 1, 1), frame=frame)
    assert not io.device.calls and io.history.closed
    assert port.cleanup_complete and port.stop_report.reason == "execution.stopped"


def test_physical_calls_have_no_application_plan_or_literal_history(io, tmp_path):
    with io.open() as port:
        rect = (0, 0, 1, 1)
        first = port.capture()
        for bad in (True, -1, float("inf"), float("nan")):
            with pytest.raises(Refused, match="invalid_drag_duration"):
                port.drag_from_to(rect, rect, duration=bad, frame=first)
        with pytest.raises(Refused, match="outside_source"):
            port.drag_from_to(rect, (2, 0, 1, 1), duration=1, frame=first)
        with pytest.raises(Refused, match="invalid_stationary_point"):
            port.click_area((0, 0, 2, 2), move=False, frame=first)
        with pytest.raises(Refused, match="invalid_key"):
            port.press_hotkey("Ctrl", "Ctrl", "A", frame=first)
        with pytest.raises(Refused, match="invalid_key"):
            port.press_key("unexpected", frame=first)
        with pytest.raises(Refused, match="invalid_text"):
            port.type_text("two\nlines", frame=first)
        with pytest.raises(Refused, match="invalid_layout"):
            port.type_text("ok", layout=True, frame=first)
        assert not io.device.calls
        assert port.drag_from_to(rect, (1, 1, 1, 1), duration=.8, frame=first).release == "confirmed"
        assert port.click_area(rect, frame=port.capture(), move=False, modifiers=("Ctrl",)).status == "completed"
        assert port.press_key("Escape", frame=port.capture()).status == "completed"
        assert port.press_hotkey("Ctrl", "a", frame=port.capture()).status == "completed"
        layout = port.keyboard_layout()
        assert layout == 0x04090409
        assert port.type_text("PrivateLiteral", layout=layout, frame=port.capture()).release == "confirmed"
    assert io.device.calls == [DRAG, CTRL_CLICK, KEY, HOTKEY, TEXT]
    assert all(b"PrivateLiteral" not in p.read_bytes() for p in tmp_path.rglob("*") if p.is_file())


def test_frames_arrive_while_a_command_moves_the_pointer(io, monkeypatch):
    """By default neither side waits for or refuses the other, and the command still completes once."""
    moving, arrived = Event(), Event()
    perform = Display.perform

    def slow(self, operation, arguments, binding, checkpoint):
        moving.set()
        assert arrived.wait(5)
        return perform(self, operation, arguments, binding, checkpoint)

    monkeypatch.setattr(Display, "perform", slow)
    with io.open() as port, ThreadPoolExecutor(1) as pool:
        first = port.capture()
        work = pool.submit(port.drag_from_to, (0, 0, 1, 1), (1, 1, 1, 1), duration=1, frame=first)
        try:
            assert moving.wait(3)
            during = [port.capture(timeout=2) for _ in range(3)]
            assert not work.done()
        finally:
            arrived.set()
        receipt = work.result(timeout=3)
        assert receipt.status == "completed" and io.device.calls == [DRAG]
        assert [f.sequence for f in (first, *during)] == [1, 2, 3, 4]
        settled = port.capture(after_ns=receipt.boundary_ns)
        assert settled.captured_at_ns > receipt.boundary_ns > during[-1].captured_at_ns
        assert port.click_area((0, 0, 1, 1), frame=settled).status == "completed"
    assert port.cleanup_complete


def test_input_is_accepted_while_a_frame_is_awaited(io, monkeypatch):
    waiting, resume = Event(), Event()
    read = WindowTape.read_next

    def late(self, timeout=None):
        if self.frames:
            waiting.set()
            assert resume.wait(5)
        return read(self, timeout)

    monkeypatch.setattr(WindowTape, "read_next", late)
    with io.open() as port, ThreadPoolExecutor(1) as pool:
        first = port.capture()
        work = pool.submit(port.capture)
        try:
            assert waiting.wait(3)
            assert port.click_area((0, 0, 1, 1), frame=first).status == "completed"
            assert not work.done()
        finally:
            resume.set()
        assert work.result(timeout=3).sequence == 2
    assert port.cleanup_complete and io.device.calls == [CLICK]


def test_capture_timeout_applies_to_one_exchange_only(io):
    with io.open() as port:
        assert port.capture(timeout=125).sequence == 1


def test_application_selects_parameters_and_issued_observation(io):
    with io.open() as port:
        rect = (0, 0, 1, 1)
        frame = port.capture()
        assert port.drag_from_to(rect, rect, duration=3.5, frame=frame).status == "completed"
        with pytest.raises(Refused, match="execution.message_size"):
            port.type_text("a" * 8192, frame=frame)
        assert not port.control().stopped
        assert port.type_text("a" * 60, frame=frame).status == "completed"
        assert port.type_text(" ", frame=frame).status == "completed"
        assert port.scroll(60, area=rect, frame=frame).status == "completed"
        assert io.device.calls == [DRAG, TEXT, TEXT, SCROLL]


@pytest.mark.parametrize("lost", [True, False])
def test_resource_loop_reuses_calls_and_never_plays_a_lost_receipt(io, tmp_path, lost):
    io.lost = lost
    with io.open() as port:
        first = port.capture(timeout=1)
        info = port.info()
        assert port.get_cursor_position() == (0, 1) and info.native_id == 55 and info.foreground
        assert first.reference == info.reference and not first.image.flags.writeable
        assert port.spec.source_id == first.frame_ref.source_id and port.session_id == first.frame_ref.session_id
        assert info.title not in repr(info) and "native_id" not in repr(info)
        assert port.clock_ns() == first.captured_at_ns + 5
        with pytest.raises(Refused, match="outside_source"):
            port.click_area((2, 1, 1, 1), frame=first)
        result = port.click_area((0, 0, 1, 1), frame=first)
        if lost:
            assert result.status == "unknown"
            result = port.receipt(result.command_id)
        assert result.status == "completed" and result.boundary_ns == 105 and result.release == "confirmed"
        assert Ledger.inspect(tmp_path, DESKTOP_RESOURCE, result.command_id)["settled"]
        after = port.capture(after_ns=result.boundary_ns)
        assert after.captured_at_ns > result.boundary_ns
        assert port.move_to_area((1, 1, 1, 1), frame=first).release == "not_held"
        assert port.move_to_area((1, 0, 1, 1), frame=first).status == "completed"
        assert port.scroll(-32, frame=after).status == "completed"
        assert port.receipt(result.command_id) == result
        assert io.device.calls == [CLICK, MOVE, MOVE, SCROLL]
        assert first.image[0, 0].tolist() == [1, 2, 3]
    assert port.cleanup_complete and port.stop_report.reason == "execution.finished"
    rows = HistoryView.open(io.history.path).events(limit=100)["events"]
    assert sum(e["phase"] == "intent" for e in rows) == 4 and "Private" not in str(rows)


@pytest.fixture
def control_lane(io, tmp_path, monkeypatch):
    from runtime.host_execution import window_console, window_service
    from runtime.host_execution.protocol import invoke

    io.route.access.pairing = io.assignment["pairing"]
    monkeypatch.setattr(window_console, "journal_directory", lambda: tmp_path)

    def endpoint(route, lane):
        assert lane == "control"
        send = window_service._session(None, route.access, lane, contact=None)
        channel = SimpleNamespace(exchange=lambda body, timeout, stop: send(body), close=lambda: None)
        invoke(channel, "window.bind", lane=lane, pairing=route.access.pairing, purpose="run")
        return channel

    monkeypatch.setattr(window_route.ResidentWindow, "channel", endpoint)


def test_input_probe_between_leases_is_bound_and_cannot_clear_a_loss(io, control_lane, monkeypatch):
    from screph_input.input_devices import desktop

    with io.open() as first:
        old = first.capture()
        sent = first.click_area((0, 0, 1, 1), frame=old)
        io.device.loss = ControlLoss("window.operator_active", perf_counter_ns())
        io.watch.observe()
    assert first.cleanup_complete and first.control().stopped
    assert first.stop_report.command_id == sent.command_id and sent.release == "confirmed"

    monkeypatch.setattr(desktop, "foreground_identity", lambda: (55, 3, 5))
    monkeypatch.setattr(desktop, "input_busy", lambda: True)
    assert read_input_state(io.route, io.resource) == InputState(operator_active=True, foreground=True)
    monkeypatch.setattr(desktop, "foreground_identity", lambda: (18, 8, 2))
    monkeypatch.setattr(desktop, "input_busy", lambda: False)
    assert read_input_state(io.route, io.resource, access="focus") == InputState(False, False)
    with pytest.raises(Refused, match="input_required"):
        read_input_state(io.route, io.resource, access="observe")
    io.route.access.pairing = "0" * 64
    with pytest.raises(Refused, match="wrong_peer"):
        read_input_state(io.route, io.resource)
    io.route.access.pairing = io.assignment["pairing"]
    monkeypatch.setattr(desktop, "foreground_identity", lambda: (55, 3, 5))
    assert read_input_state(io.route, io.resource) == InputState(False, True)
    assert first.control().stopped and io.opens == 1 and io.device.calls == [CLICK]
    with io.open() as resumed:
        with pytest.raises(Refused, match="frame_changed"):
            resumed.move_to_area((1, 1, 1, 1), frame=old)
        resumed.move_to_area((1, 1, 1, 1), frame=resumed.capture())
    assert resumed.cleanup_complete and resumed.grant != first.grant
    rows = HistoryView.open(io.history.path).events(limit=100)["events"]
    assert [r["data"]["operation"] for r in rows if r["phase"] == "intent"] == [CLICK, MOVE]


def test_input_probe_never_grants_control_on_error_or_changed_resource(io, control_lane, monkeypatch):
    from screph_input.input_devices import desktop

    monkeypatch.setattr(desktop, "foreground_identity", lambda: None)
    monkeypatch.setattr(desktop, "input_busy", lambda: False)
    # An unknown foreground is information, never a refusal.
    assert read_input_state(io.route, io.resource) == InputState(False, False)
    changed = replace(devices.inspect_surface(55), created_at=42)
    monkeypatch.setattr(devices, "inspect_surface", lambda *args, **kwargs: changed)
    with pytest.raises(Refused, match="target_changed"):
        read_input_state(io.route, io.resource)
    assert io.opens == 0


def test_read_back_after_close_is_bound_to_the_same_assignment_and_grant(io, control_lane, monkeypatch):
    with io.open() as port:
        sent = port.click_area((0, 0, 1, 1), frame=port.capture())
    assert sent.status == "completed" and port.cleanup_complete
    monkeypatch.setattr(devices, "inspect_surface", lambda *args, **kwargs: pytest.fail("must not reopen"))
    record = read_receipt(io.route, io.resource, grant=port.grant, command_id=sent.command_id)
    assert record.receipt == sent and record.stop_report == port.stop_report and record.settled
    with pytest.raises(Refused, match="execution.not_found"):
        read_receipt(io.route, io.resource, grant="f" * 64, command_id=sent.command_id)
    with pytest.raises(Refused, match="execution.wrong_resource"):
        read_receipt(io.route, io.resource, grant=port.grant, command_id=sent.command_id, access="focus")
    assert io.opens == 1 and io.device.calls == [CLICK]


def _interrupted_click(io, monkeypatch, *, phase="moving", release="not_held", legacy=False):
    from runtime.host_execution import window_actions
    from runtime.host_execution.protocol import Interrupted

    def interrupt(operation, arguments, binding, checkpoint):
        checkpoint("moving")
        if phase != "moving":
            checkpoint("applying")
        io.device.loss = ControlLoss("window.operator_active", perf_counter_ns())
        raise Interrupted("window.input_failed", phase, release)

    with monkeypatch.context() as patch:
        if legacy:
            patch.setattr(window_actions, "interrupted_approach", lambda *args: False)
        with io.open() as port:
            patch.setattr(io.device, "perform", interrupt)
            sent = port.click_area((0, 0, 1, 1), frame=port.capture())
    assert port.cleanup_complete and port.stop_report.command_id == sent.command_id
    return port, sent


def test_movement_towards_button_is_distinct_from_press(io, monkeypatch, control_lane):
    port, sent = _interrupted_click(io, monkeypatch)
    assert sent.status == "rejected" and sent.code == "window.operator_active"
    saved = read_receipt(io.route, io.resource, grant=port.grant, command_id=sent.command_id)
    assert saved.settled and saved.receipt == sent and saved.stop_report.release == "not_held"
    with io.open() as new:
        assert new.capture().reference and not io.device.calls


@pytest.mark.parametrize("operation", [MOVE, SCROLL])
def test_unheld_motion_can_be_interrupted_without_locking_new_input(io, monkeypatch, tmp_path, control_lane, operation):
    from runtime.host_execution.protocol import Interrupted

    with io.open() as port:
        def partial(kind, arguments, binding, checkpoint):
            checkpoint("applying")
            io.device.loss = ControlLoss("window.operator_active", perf_counter_ns())
            raise Interrupted("window.operator_active", "applying", "not_held")
        monkeypatch.setattr(io.device, "perform", partial)
        frame = port.capture()
        sent = port.scroll(-2, frame=frame) if operation == SCROLL else port.move_to_area((0, 0, 1, 1), frame=frame)
    assert sent.status == "interrupted" and sent.boundary_ns is None and sent.release == "not_held"
    assert port.control().stopped and not port.control().paused
    assert port.cleanup_complete and port.stop_report.cancellation == "returned"
    with io.open() as resumed:
        assert resumed.capture().reference and not io.device.calls


def test_takeover_after_actuator_return_does_not_change_physical_receipt(io, monkeypatch):
    with io.open() as port:
        perform = io.device.perform
        def completed(*args):
            release = perform(*args)
            io.device.loss = ControlLoss("window.operator_active", perf_counter_ns())
            io.watch.observe()
            return release
        monkeypatch.setattr(io.device, "perform", completed)
        result = port.click_area((0, 0, 1, 1), frame=port.capture())
    assert result.status == "completed" and result.release == "confirmed"
    assert port.control().stopped and io.device.calls == [CLICK]


def test_elapsed_time_does_not_expire_a_decision_or_a_press(io, monkeypatch):
    with io.open() as port:
        clock = [10**12]
        io.node.clock_ns = lambda: clock[0]
        frame = port.capture()
        clock[0] += 900_000_000_000
        def slow(operation, arguments, binding, checkpoint):
            checkpoint("moving")
            clock[0] += 60_000_000_000
            checkpoint("applying")
            io.device.calls.append(operation)
            return "confirmed"
        monkeypatch.setattr(io.device, "perform", slow)
        assert port.click_area((0, 0, 1, 1), frame=frame).status == "completed"
        assert io.device.calls == [CLICK]
    rows = HistoryView.open(io.history.path).events(limit=100)["events"]
    assert all("expires_at_ns" not in row["data"] for row in rows)


def test_same_reference_narrows_access_and_stop_prevents_new_leases(io):
    with io.open(access="focus") as port:
        first = port.capture()
        assert not port.info().foreground
        assert port.focus(frame=first).status == "completed"
        assert port.info().foreground
        with pytest.raises(Refused, match="operation_denied"):
            port.click_area([0, 0, 1, 1], frame=port.capture())
    with io.open(access="observe") as reader:
        assert reader.info().foreground and reader.capture().reference != first.reference
        with pytest.raises(Refused, match="pointer_denied"):
            reader.get_cursor_position()
        with pytest.raises(Refused, match="operation_denied"):
            reader.focus(frame=reader.capture())
    with io.open() as port:
        port.capture()
        with pytest.raises(Refused, match="frame_changed"):
            port.click_area((0, 0, 2, 2), frame=first)
        io.stop.set()
        assert port.control().stopped
        with pytest.raises(Refused, match="stopped"):
            port.capture()
    assert port.cleanup_complete and port.stop_report.reason == "execution.stopped"
    with pytest.raises(Refused, match="stopped"), io.open():
        pytest.fail()
    assert io.opens == 3 and not io.device.calls


def test_clean_focus_loss_allows_new_leases_in_same_history_without_replaying_input(io):
    with io.open() as first:
        initial = first.capture()
        sent = first.click_area((0, 0, 1, 1), frame=initial)
        assert sent.status == "completed" and sent.release == "confirmed"
        io.device.loss = ControlLoss("window.operator_active", perf_counter_ns())
        io.watch.observe()
        assert not io.watch.stopped.is_set()
        assert first.resume().reason == "window.operator_active"
        with pytest.raises(Refused, match="window.operator_active"):
            first.click_area((0, 0, 1, 1), frame=initial)
    assert first.cleanup_complete and first.control().stopped
    assert first.stop_report.reason == "window.operator_active"
    assert first.stop_report.command_id == sent.command_id and first.stop_report.release == "confirmed"
    assert not io.stop.is_set()

    with io.open(access="focus") as focus:
        assert not focus.info().foreground
        assert focus.focus(frame=focus.capture()).status == "completed"
        assert focus.info().foreground and io.device.calls == [FOCUS]
    assert focus.cleanup_complete

    with io.open() as resumed:
        assert resumed.info().foreground
        fresh = resumed.capture()
        with pytest.raises(Refused, match="frame_changed"):
            resumed.click_area((0, 0, 1, 1), frame=initial)
        assert resumed.move_to_area((1, 1, 1, 1), frame=fresh).status == "completed"
    assert resumed.cleanup_complete
    assert len({first.grant, focus.grant, resumed.grant}) == 3
    rows = HistoryView.open(io.history.path).events(limit=100)["events"]
    assert [r["session_id"] for r in rows if r["phase"] == "open"] == [
        first.session_id, focus.session_id, resumed.session_id]
    assert [r["data"]["operation"] for r in rows if r["phase"] == "intent"] == [CLICK, FOCUS, MOVE]


def test_observer_delay_preserves_a_later_signal_and_does_not_mask_eof(monkeypatch):
    from runtime.host_execution import release_observer

    probe = object.__new__(release_observer.ReleaseObserver)
    probe._scope, probe._last, probe._loss = "window", 1, None
    now = 3_000_000_000
    monkeypatch.setattr(release_observer, "perf_counter_ns", lambda: now)
    assert probe.loss().code == "window.control_pending"
    probe._last = now
    assert probe.loss() is None
    active = ControlLoss("window.operator_active", 5)
    probe._last, probe._loss = 1, active
    assert probe.loss().code == "window.control_pending"
    probe._last = now
    assert probe.loss() is active
    probe._last, probe._loss = 1, ControlLoss("execution.control_unavailable", 6)
    assert probe.loss().code == "execution.control_unavailable"


@pytest.mark.parametrize("reason", ["window.operator_active",
                                    "window.operator_paused", "window.control_pending"])
def test_closing_while_paused_is_terminal_even_when_the_reason_is_transient(io, reason):
    with io.open() as port:
        io.device.loss = ControlLoss(reason, perf_counter_ns())
        assert port.resume().paused and not port.control().stopped
    assert port.cleanup_complete and port.stop_report.reason == reason
    assert port.control().stopped and not port.control().paused
    assert port.resume() == port.control() and port.control().reason == reason
    assert not io.device.calls


@pytest.mark.parametrize("reason", ["window.operator_active", "window.control_pending"])
def test_idle_takeover_preserves_control_and_resumes_without_replay(io, reason):
    with io.open() as port:
        initial = port.capture()
        assert port.click_area((0, 0, 1, 1), frame=initial).status == "completed"
        grant = port.grant
        io.device.loss = ControlLoss(reason, perf_counter_ns())
        io.watch.observe()
        assert not io.watch.stopped.is_set()
        assert port.resume().paused and not port.control().stopped
        io.device.loss = None
        ready = port.resume()
        assert not ready.paused and not ready.stopped and port.grant == grant
        assert port.move_to_area((1, 1, 1, 1), frame=port.capture()).status == "completed"
        assert io.device.calls == [CLICK, MOVE]
    assert port.cleanup_complete and port.stop_report.reason == "execution.finished"


def test_stop_overrides_idle_pause(io):
    with io.open() as port:
        io.device.loss = ControlLoss("window.operator_active", perf_counter_ns())
        assert port.resume().paused
        io.stop.set()
        assert port.resume().stopped and not port.control().paused
    assert port.stop_report.reason == "execution.stopped"


def test_direct_reservation_consumes_only_its_own_open_id(io, tmp_path):
    from contextlib import ExitStack

    endpoint = io.resource.select("input")
    run = uuid4().hex
    first = ResourceReservation.for_endpoint(tmp_path, endpoint, run)
    with ExitStack() as stack:
        first.reserve(stack)
        first.started("d" * 64)
        first.closed("d" * 64)
    same = ResourceReservation.for_endpoint(tmp_path, endpoint, run)
    entry, = same.journal.entries()
    assert entry.closed and entry.grant == "d" * 64 and entry.admission == first.admission
    with ExitStack() as stack, pytest.raises(Refused, match="already_claimed"):
        same.reserve(stack)
    other = ResourceReservation.for_endpoint(tmp_path, endpoint, uuid4().hex)
    with ExitStack() as stack:
        other.reserve(stack)
        other.busy()
    assert other.journal.entries()[0].resolution["reason"] == "execution.resource_busy"
    assert same.journal.entries() == [entry]


def test_unknown_click_is_a_record_not_a_future_window_lock(io, tmp_path, monkeypatch, control_lane):
    port, result = _interrupted_click(io, monkeypatch, phase="applying", release="not_held")
    assert result.status == "unknown" and port.cleanup_complete
    key = dict(grant=port.grant, command_id=result.command_id)
    old = read_receipt(io.route, io.resource, **key)
    assert not old.settled and old.receipt == result
    with io.open(access="focus") as focus:
        assert focus.capture() and not io.device.calls
    with io.open() as fresh:
        assert fresh.move_to_area((0, 0, 1, 1), frame=fresh.capture()).status == "completed"
        assert io.device.calls == [MOVE]
    assert read_receipt(io.route, io.resource, **key) == old


def test_direct_input_and_focus_check_current_activity_instead_of_a_quiet_timer(io, tmp_path, monkeypatch):
    from contextlib import nullcontext
    import sys
    from runtime.host_execution import window_device
    from screph_input.input_devices import desktop
    from screph_input.input_devices.emergency import InputSafetyCoordinator
    from screph_input.input_devices.protocol import CURSOR_STABLE_SECONDS
    from screph_capture.contracts import PhysicalRect

    coordinator = InputSafetyCoordinator()
    pause = coordinator.pause
    state = SimpleNamespace(key=False, mouse=False, position=(2, 1), tick=3, foreground=(55, 3, 5))
    waits, activations = [], []
    monkeypatch.setattr(desktop, "idle_seconds", lambda: pytest.fail("no idle countdown on the direct port"))
    monkeypatch.setattr(desktop, "sleep", waits.append)
    monkeypatch.setattr(desktop, "input_activity", lambda: (state.tick, state.mouse))
    monkeypatch.setattr(desktop, "focus_controls_held", lambda: state.key)
    monkeypatch.setattr(desktop, "cursor_position", lambda: state.position)
    monkeypatch.setattr(desktop, "foreground_identity", lambda: state.foreground)
    monkeypatch.setattr(desktop, "window_identity", lambda hwnd: (hwnd, 3, 5))
    monkeypatch.setattr(window_device, "_request_focus", activations.append)
    monkeypatch.setattr(window_device, "_actuator", lambda _: SimpleNamespace(close=lambda: None))
    monkeypatch.setattr("screph_input.input_devices.emergency.input_safety_coordinator",
                        lambda: coordinator)
    monkeypatch.setattr("screph_process.windows_window_lifetime.WindowsWindowLifetime",
                        lambda _: SimpleNamespace(alive=lambda: True, close=lambda: None))
    monkeypatch.setattr("screph_input.input_devices.windows_coordinates.physical_coordinates", nullcontext)
    monkeypatch.setattr("runtime.host_capture._interactive.require_console", lambda _: None)
    monkeypatch.setitem(sys.modules, "win32gui", SimpleNamespace(IsWindowVisible=lambda _: True, IsIconic=lambda _: False))
    monkeypatch.setitem(sys.modules, "screph_capture.win32_targets", SimpleNamespace(
        get_window_capture_rect=lambda _: PhysicalRect(-1200, 100, 2, 2)))

    window = SimpleNamespace(title="Private", process_id=3, class_name="edit", rect=SimpleNamespace(width=2, height=2),
                             reference=SimpleNamespace(native_id=55))
    binding = SimpleNamespace(node="workcell", slot="left", kind="window", width=2, height=2, left=-1200, top=100)

    def lease(access):
        mounted = devices.mount(tmp_path, node=io.resource.node, pairing=io.assignment["pairing"],
                                release=io.resource.select(access).release)
        cls = window_device.WindowDevice if access == "input" else window_device.WindowFocusDevice
        return cls(window, mounted)

    for name in ("mouse", "key"):
        setattr(state, name, True)
        with pytest.raises(Refused, match="operator_active"):
            lease("input")
        setattr(state, name, False)
    assert not waits
    quiet = pause.QUIET_SECONDS
    device = lease("input")
    try:
        assert waits == [CURSOR_STABLE_SECONDS]
        pause.request("cursor_moved")
        assert device.control_loss().code == "window.operator_active"
        assert coordinator.status().phase == "operator_active"
        device.resume()
        device.resume()
        assert device.control_loss() is None
        pause.toggle_manual()
        device.resume()
        assert device.control_loss().code == "window.operator_paused"
        assert coordinator.status().phase == "manual_pause"
        pause.toggle_manual()
        device.resume()
        device.resume()
        assert device.control_loss() is None
    finally:
        device.close()
    assert pause.QUIET_SECONDS == quiet
    state.foreground = (9, 8, 7)
    for name, value in (("position", (2, 2)), ("tick", 4), ("key", True)):
        monkeypatch.setattr(desktop, "sleep", lambda _: setattr(state, name, value))
        with pytest.raises(Refused, match="operator_active"):
            lease("focus")
    state.key = False
    monkeypatch.setattr(desktop, "sleep", waits.append)
    for intervened in (True, False):
        focus = lease("focus")
        try:
            def checkpoint(phase):
                if intervened:
                    state.tick += 1

            def activate():
                return focus.perform(FOCUS, {"element": "left"}, binding, checkpoint)
            if intervened:
                with pytest.raises(Refused, match="operator_active"):
                    activate()
                assert not activations and focus.control_loss().code == "window.operator_active"
            else:
                assert activate() == "not_held" and activations == [55]
        finally:
            focus.close()
    assert waits == [CURSOR_STABLE_SECONDS] * 7  # open, four samples and two focus opens


def test_resource_is_private_and_bound_to_the_same_process_and_peer(io, tmp_path, monkeypatch):
    release = io.resource.select("input").release
    with pytest.raises(Refused, match="wrong_peer"):
        devices.mount(tmp_path, node="workcell", pairing=None, release=release)
    with pytest.raises(Refused, match="wrong_instance"):
        devices.assign(tmp_path, **dict(io.assignment, instance_id="f" * 64))
    with pytest.raises(Refused, match="invalid_resource"):
        replace(io.resource, operations=("choose_next_task",))
    surface = devices.inspect_surface(55)
    def mount():
        return devices.mount(tmp_path, node="workcell", pairing=io.assignment["pairing"], release=release)

    bound = mount()
    current = replace(surface, title="A new document")
    monkeypatch.setattr(devices, "inspect_surface", lambda *args, **kwargs: current)
    assert surface.stamp != current.stamp and bound.check_live() == current and mount().surface == current
    for changed in (dict(created_at=6), dict(hwnd=2), dict(pid=4), dict(window_class="other"),
                    dict(user="other"), dict(session=7), dict(left=1), dict(width=3), dict(executable="other")):
        current = replace(surface, **changed)
        with pytest.raises(Refused, match="target_changed"):
            bound.check_live()
        with pytest.raises(Refused, match="target_changed"):
            mount()


@pytest.mark.parametrize("variable_title", [False, True])
def test_capture_only_allows_mutable_caption_on_a_bound_resource(variable_title):
    from runtime.host_capture.protocol import CaptureError
    from runtime.host_capture.window import WindowSource
    from tests.test_runtime_host_capture import windows

    provider, owner = windows()
    window = WindowSource(20, hwnd=10, owner=owner, variable_title=variable_title,
                          clock=lambda: 50 + provider.sequence, timeout=2)
    try:
        first = window.read_next(2)
        provider.windows[10] = replace(provider.windows[10], title="A new caption")
        if variable_title:
            after = window.read_next(2)
            assert first.frame_ref.source_id == after.frame_ref.source_id
            provider.windows[10] = replace(provider.windows[10], geometry_revision=2)
        with pytest.raises(CaptureError, match="window_changed"):
            window.read_next(2)
    finally:
        window.close("test cleanup")
