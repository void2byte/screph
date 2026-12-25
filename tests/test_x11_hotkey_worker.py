"""The helper emits finite named actions only; no physical observer is opened."""
from io import BytesIO
from types import SimpleNamespace
import threading

import pytest

from screen_selector.tray.hotkey_protocol import (
    MAX_COUNTER, HotkeyProtocolError, decode_message, encode_command,
)
from screen_selector.tray import x11_hotkey_worker as worker


SESSION = "0" * 32


def command(op, identity=1, bindings=None):
    result = {"op": op, "session_id": SESSION, "request_id": identity, "generation": identity}
    if op != "stop":
        result["bindings"] = {"tray.screenshot": "Ctrl+Alt+S"} if bindings is None else bindings
    return result


class NativeDouble:
    def __init__(self):
        self.calls = []
        self.readiness = "closed"
        self.observation_epoch = 0
        self.actions = ()
        self.bindings = {}
        self.poll_error = None

    def open(self, bindings):
        self.observation_epoch += 1
        self.calls.append(("open", dict(bindings)))
        self.bindings = bindings
        self.readiness = "arming" if bindings else "muted"

    def replace_bindings(self, bindings):
        self.observation_epoch += 1
        self.calls.append(("replace", dict(bindings)))
        self.bindings = bindings
        self.readiness = "arming" if bindings else "muted"

    def poll(self, timeout):
        self.calls.append(("poll", timeout))
        if self.poll_error is not None:
            raise self.poll_error
        self.readiness = "ready" if self.bindings else "muted"
        return self.actions

    def close(self):
        self.observation_epoch += 1
        self.calls.append(("close",))
        self.readiness = "closed"


class ScriptedCommands:
    def __init__(self, commands):
        self.commands = iter(commands)
        self.failed = threading.Event()
        self.done = threading.Event()

    def next(self):
        try:
            return next(self.commands)
        except StopIteration:
            self.done.set()
            return None


def run(native, commands, *, first=None, guard=None):
    output = BytesIO()
    created = []
    raw = encode_command(first or command("open"))
    reader = BytesIO(raw)

    def factory():
        assert reader.tell() == len(raw)  # No construction before the first frame.
        created.append(native)
        return native

    status = worker.serve(
        factory, reader=reader, writer=output, parent_guard=guard,
        command_reader_factory=lambda _reader: ScriptedCommands(commands),
    )
    packets = [decode_message(raw + b"\n") for raw in output.getvalue().splitlines()]
    return status, packets, created


def test_worker_waits_for_frame_then_reports_baseline_and_finite_actions():
    native = NativeDouble()
    native.actions = ("tray.screenshot",)
    status, packets, created = run(native, [None, command("stop", 2)])
    assert status == 0 and created == [native]
    assert [packet["kind"] for packet in packets] == ["ack", "status", "event", "ack"]
    assert packets[0]["readiness"] == "arming"
    assert packets[1]["readiness"] == "ready"
    assert packets[2]["action_id"] == "tray.screenshot"
    assert packets[2]["generation"] == 1
    assert packets[-1]["readiness"] == "closed"
    assert [packet["observation_epoch"] for packet in packets] == [1, 1, 1, 2]
    assert native.calls == [("open", {"tray.screenshot": "Ctrl+Alt+S"}), ("poll", .01), ("close",)]


def test_worker_mute_and_rearm_change_generation_before_named_delivery():
    native = NativeDouble()
    native.actions = ("tray.screenshot",)
    status, packets, _created = run(native, [
        command("replace", 2, {}), command("replace", 3), None, command("stop", 4),
    ])
    assert status == 0
    assert [(packet["generation"], packet["readiness"]) for packet in packets if packet["kind"] == "ack"] == [
        (1, "arming"), (2, "muted"), (3, "arming"), (4, "closed"),
    ]
    assert [packet["generation"] for packet in packets if packet["kind"] == "event"] == [3]
    assert [packet["observation_epoch"] for packet in packets if packet["kind"] == "ack"] == [1, 2, 3, 4]


def test_worker_sends_epoch_status_before_actions_during_ready_and_repeated_layout_resets():
    native = NativeDouble()
    states = iter([(1, "ready", ("tray.screenshot",)), (2, "ready", ("tray.screenshot",)),
                   (3, "arming", ()), (3, "ready", ("tray.screenshot",))])

    def poll(_timeout):
        native.observation_epoch, native.readiness, actions = next(states)
        return actions

    native.poll = poll
    status, packets, _created = run(native, [None, None, None, None, command("stop", 2)])
    assert status == 0
    assert [(packet["kind"], packet["observation_epoch"]) for packet in packets] == [
        ("ack", 1), ("status", 1), ("event", 1), ("status", 2), ("event", 2),
        ("status", 3), ("status", 3), ("event", 3), ("ack", 4),
    ]
    assert all(packet["generation"] == 1 for packet in packets[:-1])


def test_worker_and_actual_matcher_rearm_after_group_reset_before_publishing_named_action():
    # Reuse the native owner's finite synthetic keyboard map. Only the adapter
    # is doubled: construction, matcher idle fence, epoch and worker stay real.
    from tests import test_x11_hotkey_connection as matcher_fixture
    from screen_selector.tray.x11_hotkey_connection import NativeBatch, X11HotkeyConnection
    native = matcher_fixture.FakeNative()
    native.idle_batches.extend([
        NativeBatch(held=frozenset({matcher_fixture.CTRL}), state=matcher_fixture.state(base=4)),
        NativeBatch(state=matcher_fixture.state()),
        NativeBatch(held=frozenset({matcher_fixture.CTRL}), state=matcher_fixture.state(base=4, group=1)),
        NativeBatch(state=matcher_fixture.state(group=1), settled=False),
        NativeBatch(state=matcher_fixture.state(group=1)),
    ])
    native.queue(matcher_fixture.press(matcher_fixture.F2), matcher_fixture.changed_state(group=1))
    native.queue(matcher_fixture.press(matcher_fixture.F2))
    connection = X11HotkeyConnection(
        worker_process=True, native_factory=lambda: native,
        environment=matcher_fixture.ENVIRONMENT, platform="linux",
    )
    assert not native.calls and connection.observation_epoch == 0
    status, packets, created = run(
        connection, [None] * 5 + [command("stop", 2)],
        first=command("open", bindings={"tray.settings": "F2"}),
    )
    assert status == 0 and created == [connection]
    assert [(packet["kind"], packet.get("readiness"), packet["observation_epoch"])
            for packet in packets] == [
        ("ack", "arming", 1), ("status", "ready", 1), ("status", "arming", 2),
        ("status", "ready", 2), ("event", None, 2), ("ack", "closed", 3),
    ]
    assert packets[-2]["action_id"] == "tray.settings" and packets[-2]["generation"] == 1
    assert connection.readiness == "closed" and connection.observation_epoch == 3 and native.closed
    assert native.calls.count(("prepare",)) == 2


@pytest.mark.parametrize("epoch", [None, True, 0, -1, 1.0, "1", MAX_COUNTER + 1])
def test_worker_rejects_unproved_native_observation_epoch(epoch):
    native = NativeDouble()
    opened = native.open

    def open_unproved(bindings):
        opened(bindings)
        native.observation_epoch = epoch

    native.open = open_unproved
    # Cleanup remains callable even when a deliberately malformed double cannot
    # increment its epoch; no typed/native event data may leave the helper.
    native.close = lambda: None
    status, packets, _created = run(native, [])
    assert status == 1 and len(packets) == 1
    assert packets[0]["kind"] == "error" and packets[0]["code"] == "hotkey_protocol_failed"
    assert "observation_epoch" not in packets[0]


def test_worker_rejects_regressive_native_epoch_and_nonadvancing_replacement():
    native = NativeDouble()

    def regressive_poll(_timeout):
        native.observation_epoch = 0
        return ()

    native.poll = regressive_poll
    status, packets, _created = run(native, [None])
    assert status == 1 and packets[-1]["code"] == "hotkey_protocol_failed"
    native = NativeDouble()
    native.replace_bindings = lambda _bindings: None
    status, packets, _created = run(native, [command("replace", 2)])
    assert status == 1 and packets[-1]["code"] == "hotkey_protocol_failed"


def test_stop_before_open_acks_positive_synthetic_epoch_without_native_construction():
    native = NativeDouble()
    status, packets, created = run(native, [], first=command("stop"))
    assert status == 0 and not created and not native.calls
    assert len(packets) == 1 and packets[0]["readiness"] == "closed"
    assert packets[0]["observation_epoch"] == 1


@pytest.mark.parametrize("first", [b"", b"arbitrary private keys\n", b"x" * 4097,
    encode_command(command("replace")),
])
def test_invalid_or_missing_first_frame_never_constructs_native(first):
    created = []
    status = worker.serve(lambda: created.append(True), reader=BytesIO(first), writer=BytesIO())
    assert status == int(bool(first))
    assert not created


def test_parent_identity_loss_prevents_native_open():
    native = NativeDouble()
    status, packets, created = run(native, [], guard=lambda: False)
    assert status == 1 and not created and not native.calls
    assert packets[0]["code"] == "hotkey_parent_guard_failed"


@pytest.mark.parametrize("exc, expected", [
    (HotkeyProtocolError("x11_mapping_changed"), "x11_mapping_changed"),
    (HotkeyProtocolError("x11_controls_unsupported"), "x11_controls_unsupported"),
    (RuntimeError("secret typed text"), "x11_native_failed"),
])
def test_native_failure_is_finite_and_closes_observer(exc, expected):
    native = NativeDouble()
    native.poll_error = exc
    status, packets, _created = run(native, [None])
    assert status == 1 and packets[-1]["code"] == expected and packets[-1]["terminal"]
    assert native.calls[-1] == ("close",)
    assert "secret typed text" not in str(packets)


def test_unknown_native_action_is_never_serialized():
    native = NativeDouble()
    native.actions = ("secret typed text",)
    status, packets, _created = run(native, [None])
    assert status == 1
    assert not any(packet["kind"] == "event" for packet in packets)
    assert packets[-1]["code"] == "hotkey_protocol_failed"
    assert "secret typed text" not in str(packets)


def test_failed_replacement_preserves_old_generation_and_assignment():
    native = NativeDouble()
    native.actions = ("tray.screenshot",)

    def reject(_bindings):
        raise HotkeyProtocolError("x11_bindings_invalid")

    native.replace_bindings = reject
    status, packets, _created = run(native, [command("replace", 2, {"tray.screenshot": "Alt+F10"}), None,
                                                  command("stop", 3)])
    assert status == 0
    rejected = [packet for packet in packets if packet["kind"] == "error"]
    assert rejected[0]["code"] == "x11_bindings_invalid" and not rejected[0]["terminal"]
    assert [packet["generation"] for packet in packets if packet["kind"] == "event"] == [1]


def test_close_failure_is_terminal_and_finite():
    native = NativeDouble()
    native.close = lambda: (_ for _ in ()).throw(RuntimeError("secret native diagnostic"))
    status, packets, _created = run(native, [command("stop", 2)])
    assert status == 1 and packets[-1]["code"] == "hotkey_native_cleanup_failed"
    assert "secret native diagnostic" not in str(packets)


def test_parent_death_signal_has_before_after_and_later_identity_guard(monkeypatch):
    import ctypes
    calls = []

    class Prctl:
        def __call__(self, *args):
            calls.append(args)
            return 0

    prctl = Prctl()
    monkeypatch.setattr(worker.sys, "platform", "linux")
    monkeypatch.setattr(worker.signal, "SIGKILL", 9, raising=False)
    monkeypatch.setattr(ctypes, "CDLL", lambda *_args, **_kwargs: SimpleNamespace(prctl=prctl))
    parent = [123]
    monkeypatch.setattr(worker.os, "getppid", lambda: parent[0])
    guard = worker._parent_death_guard()
    assert calls == [(1, worker.signal.SIGKILL, 0, 0, 0)] and guard()
    parent[0] = 1
    assert not guard()


def test_parent_guard_failure_stops_worker_before_connection_import(monkeypatch):
    monkeypatch.setattr(worker, "_parent_death_guard", lambda: (_ for _ in ()).throw(RuntimeError("private")))
    monkeypatch.setattr(worker, "_connection", lambda: pytest.fail("native constructed without guard"))
    assert worker.worker_main() == 1
