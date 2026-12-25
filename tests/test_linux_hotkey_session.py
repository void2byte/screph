"""Bounded named-action/Qt lifecycle checks, without observing native keys."""
import threading
import sys
import json

import pytest

from screen_selector.tray.hotkey_protocol import (
    MAX_COUNTER, MAX_HOTKEY_MESSAGE_BYTES, decode_command, encode_message,
)
from screen_selector.tray.hotkey_session import LinuxHotkeySession


class FakeTransport:
    def __init__(self, _command=()):
        self.commands = []
        self.output = bytearray()
        self.started = False
        self.killed = False
        self.cleanup_complete = False
        self.thread_alive = True
        self.exit_code = None
        self.error = ""
        self.lock = threading.Lock()

    def start(self):
        self.started = True

    def send(self, raw):
        self.commands.append(decode_command(raw))

    def feed(self, kind, command=None, **values):
        command = self.commands[-1] if command is None else command
        if kind != "error":
            values.setdefault("observation_epoch", command["generation"])
        self.output.extend(encode_message({
            "kind": kind,
            **{name: command[name] for name in ("session_id", "request_id", "generation")},
            **values,
        }))

    def drain(self):
        raw = bytes(self.output)
        self.output.clear()
        return raw, 0

    def kill(self):
        self.killed = True

    def snapshot(self):
        return {
            "running": self.started and self.exit_code is None,
            "contained": self.started, "thread_alive": self.thread_alive,
            "error": self.error, "exit_code": self.exit_code,
            "cleanup": {"complete": self.cleanup_complete},
        }

    def finish(self):
        self.exit_code = 0
        self.cleanup_complete = True
        self.thread_alive = False


@pytest.fixture
def owner():
    transports = []
    now = [10.0]

    def factory(command):
        transport = FakeTransport(command)
        transports.append(transport)
        return transport

    session = LinuxHotkeySession(transport_factory=factory, clock=lambda: now[0])
    try:
        yield session, transports, now
    finally:
        session.stop()
        for transport in transports:
            transport.finish()


def _open(owner, readiness="ready"):
    session, transports, _now = owner
    ticket = session.replace_bindings({"tray.screenshot": "Ctrl+Alt+S"})
    transport = transports[-1]
    transport.feed("ack", readiness=readiness)
    session.poll()
    assert ticket.poll().ok
    return session, transport, ticket


def test_construction_is_inert_and_registration_requires_ack(owner):
    session, transports, _now = owner
    assert not transports
    assert session.cleanup_snapshot()["complete"]
    ticket = session.replace_bindings({"tray.screenshot": "Ctrl+Alt+S"})
    assert transports[0].started
    assert ticket.poll() is None
    with pytest.raises(TypeError):
        bool(ticket)
    transports[0].feed("ack", readiness="arming")
    assert session.poll() == ()
    assert ticket.poll().ok and session.readiness == "arming"
    transports[0].feed("event", action_id="tray.screenshot")
    assert session.poll() == ()
    transports[0].feed("status", readiness="ready")
    transports[0].feed("event", action_id="tray.screenshot")
    assert [event.action_id for event in session.poll()] == ["tray.screenshot"]


def test_rebind_keeps_old_assignment_until_ack_and_drops_old_generation(owner):
    session, transport, old_ticket = _open(owner)
    old_command = transport.commands[-1]
    ticket = session.replace_bindings({"tray.screenshot": "Alt+F10"})
    transport.feed("event", old_command, action_id="tray.screenshot")
    assert [event.generation for event in session.poll()] == [old_ticket.generation]
    assert ticket.poll() is None
    transport.feed("event", old_command, action_id="tray.screenshot")
    transport.feed("ack", readiness="ready")
    assert session.poll() == ()  # ACK in the same batch retires its old event.
    assert ticket.poll().ok
    transport.feed("event", old_command, action_id="tray.screenshot")
    transport.feed("event", action_id="tray.screenshot")
    assert [event.generation for event in session.poll()] == [ticket.generation]


@pytest.mark.parametrize("bindings", [
    {"tray.screenshot": "Ctrl+Alt+S", "tray.settings": "Ctrl+Alt+S"},
    {"tray.screenshot": "Ctrl+Alt+arbitrary text"},
    {"arbitrary text\n": "F2"},
])
def test_invalid_replacement_never_mutates_old_assignment(owner, bindings):
    session, transport, ticket = _open(owner)
    count = len(transport.commands)
    rejected = session.replace_bindings(bindings)
    assert rejected.poll().error_code == "x11_bindings_invalid"
    assert len(transport.commands) == count
    transport.feed("event", action_id="tray.screenshot")
    assert session.poll()[0].generation == ticket.generation


def test_timeout_kills_and_requires_complete_cleanup_before_explicit_recovery(owner):
    session, transports, now = owner
    ticket = session.replace_bindings({"tray.screenshot": "Ctrl+Alt+S"}, timeout=.5)
    transport = transports[0]
    now[0] += .6
    assert session.poll() == ()
    assert ticket.poll().error_code == "hotkey_request_timeout" and ticket.poll().terminal
    assert transport.killed
    assert not session.recover()
    transport.cleanup_complete = True
    assert not session.cleanup_snapshot()["complete"]  # Live I/O thread is not proof.
    assert not session.recover()
    transport.finish()
    assert session.cleanup_snapshot()["complete"]
    assert session.recover()
    next_ticket = session.replace_bindings({"tray.screenshot": "Ctrl+Alt+S"})
    assert next_ticket.poll() is None and len(transports) == 2
    assert transports[1].commands[0]["session_id"] != transport.commands[0]["session_id"]


def test_late_ack_cannot_erase_expired_ticket_deadline(owner):
    session, transports, now = owner
    ticket = session.replace_bindings({"tray.screenshot": "Ctrl+Alt+S"}, timeout=.5)
    transport = transports[0]
    transport.feed("ack", readiness="ready")
    now[0] += .6
    assert session.poll() == ()
    assert ticket.poll().error_code == "hotkey_request_timeout"
    assert session.generation == 0 and transport.killed


def test_expired_queued_request_retires_inflight_before_its_ack(owner):
    session, transports, now = owner
    first = session.replace_bindings({"tray.screenshot": "Ctrl+Alt+S"}, timeout=5)
    second = session.replace_bindings({"tray.screenshot": "Alt+F10"}, timeout=.1)
    transports[0].feed("ack", readiness="ready")
    now[0] += .2
    assert session.poll() == ()
    assert first.poll().error_code == second.poll().error_code == "hotkey_request_timeout"
    assert transports[0].killed and len(transports[0].commands) == 1


@pytest.mark.parametrize("raw", [
    b'{"kind":"event","raw_key":"secret"}\n',
    b'{"kind":"event","kind":"ack"}\n',
    b"x" * (MAX_HOTKEY_MESSAGE_BYTES + 1),
])
def test_bad_output_is_terminal_and_does_not_escape_as_diagnostic(owner, raw):
    session, transport, _ticket = _open(owner)
    transport.output.extend(raw)
    assert session.poll() == ()
    assert session.error_code == "hotkey_protocol_failed"
    assert transport.killed
    assert "secret" not in str(session.cleanup_snapshot())


def test_stop_invalidates_before_reentrant_transport_send_and_retains_owner(owner):
    session, transport, _ticket = _open(owner)
    delivered = []
    send = transport.send

    def reentrant(raw):
        transport.feed("event", action_id="tray.screenshot")
        delivered.extend(session.poll())
        send(raw)

    transport.send = reentrant
    session.stop()
    assert not delivered
    assert transport.commands[-1]["op"] == "stop"
    assert not session.cleanup_snapshot()["complete"]
    assert session.replace_bindings({}).poll().error_code == "hotkey_recovery_required"
    transport.finish()
    assert session.cleanup_snapshot()["complete"]


def test_focus_barrier_requires_rearm_ack_and_baseline(owner):
    session, transport, _ticket = _open(owner)
    old_command = transport.commands[-1]
    session.suspend_dispatch()
    mute = session.replace_bindings({})
    rearm = session.replace_bindings({"tray.screenshot": "Ctrl+Alt+S"})
    transport.feed("event", old_command, action_id="tray.screenshot")
    transport.feed("ack", readiness="muted")
    assert session.poll() == () and mute.poll().ok
    transport.feed("ack", readiness="arming")
    assert session.poll() == () and rearm.poll().ok
    assert session.resume_dispatch(rearm.generation)
    transport.feed("event", action_id="tray.screenshot")
    assert session.poll() == ()
    transport.feed("status", readiness="ready")
    transport.feed("event", action_id="tray.screenshot")
    assert session.poll()[0].generation == rearm.generation


def test_native_uncertainty_retires_session_without_automatic_restart(owner):
    session, transport, _ticket = _open(owner)
    transport.feed("error", code="x11_mapping_changed", terminal=True)
    assert session.poll() == ()
    assert session.error_code == "x11_mapping_changed" and transport.killed
    assert session.replace_bindings({"tray.screenshot": "F2"}).poll().error_code == "hotkey_recovery_required"
    transport.finish()
    session.poll()
    assert len(owner[1]) == 1


def test_observation_reset_retires_earlier_batch_actions_and_rearms_without_request(owner):
    session, transport, registration = _open(owner)
    command_count = len(transport.commands)
    transport.feed("event", action_id="tray.screenshot", observation_epoch=1)
    transport.feed("status", readiness="arming", observation_epoch=2)
    transport.feed("event", action_id="tray.screenshot", observation_epoch=2)
    assert session.poll() == ()
    assert session.generation == registration.generation and session.observation_epoch == 2
    # A second layout change retires the first baseline before it becomes ready.
    transport.feed("status", readiness="arming", observation_epoch=3)
    transport.feed("event", action_id="tray.screenshot", observation_epoch=2)
    assert session.poll() == () and session.readiness == "arming"
    transport.feed("status", readiness="ready", observation_epoch=3)
    transport.feed("event", action_id="tray.screenshot", observation_epoch=2)
    transport.feed("event", action_id="tray.screenshot", observation_epoch=3)
    actions = session.poll()
    assert len(actions) == 1 and actions[0].observation_epoch == 3
    assert actions[0].generation == registration.generation
    assert registration.poll().observation_epoch == 1 and registration.poll().ok
    assert session.accepting and not session.error_code and len(transport.commands) == command_count


def test_ready_to_ready_epoch_change_filters_old_batch_and_next_assignment_advances_native_epoch(owner):
    session, transport, original = _open(owner)
    old_command = transport.commands[-1]
    transport.feed("event", action_id="tray.screenshot", observation_epoch=1)
    transport.feed("status", readiness="ready", observation_epoch=7)
    assert session.poll() == () and session.observation_epoch == 7
    replacement = session.replace_bindings({"tray.screenshot": "Alt+F10"})
    transport.feed("ack", readiness="ready", observation_epoch=8)
    transport.feed("event", old_command, action_id="tray.screenshot", observation_epoch=100)
    transport.feed("event", action_id="tray.screenshot", observation_epoch=8)
    events = session.poll()
    assert len(events) == 1 and events[0].observation_epoch == 8
    assert events[0].generation == replacement.generation != original.generation
    assert replacement.poll().observation_epoch == 8


@pytest.mark.parametrize("value", [None, False, 0, -1, 1.0, "1", MAX_COUNTER + 1])
def test_malformed_observation_epoch_is_terminal(owner, value):
    session, transport, _registration = _open(owner)
    packet = {"kind": "event", "action_id": "tray.screenshot", "observation_epoch": value,
              **{key: transport.commands[-1][key] for key in ("session_id", "request_id", "generation")}}
    transport.output.extend(json.dumps(packet).encode("ascii") + b"\n")
    assert session.poll() == () and session.error_code == "hotkey_protocol_failed" and transport.killed


@pytest.mark.parametrize("kind, values", [
    ("status", {"readiness": "ready", "observation_epoch": 1}),
    ("status", {"readiness": "arming", "observation_epoch": 2}),
    ("event", {"action_id": "tray.screenshot", "observation_epoch": 3}),
])
def test_regressive_status_or_unaccepted_future_event_retires_authority(owner, kind, values):
    session, transport, _registration = _open(owner)
    transport.feed("status", readiness="ready", observation_epoch=2)
    session.poll()
    transport.feed(kind, **values)
    assert session.poll() == () and session.error_code == "hotkey_protocol_failed"
    assert session.generation == 0 and session.observation_epoch == 2 and transport.killed


def test_replacement_ack_must_advance_native_epoch_independently_of_command_generation(owner):
    session, transport, _registration = _open(owner)
    replacement = session.replace_bindings({"tray.screenshot": "Alt+F10"})
    transport.feed("ack", readiness="ready", observation_epoch=1)
    assert session.poll() == () and session.error_code == "hotkey_protocol_failed"
    assert not replacement.poll().ok and replacement.poll().terminal


@pytest.mark.parametrize("replace_existing", [False, True])
def test_action_for_unacknowledged_assignment_is_terminal(owner, replace_existing):
    session, transports, _now = owner
    if replace_existing:
        _open(owner)
    ticket = session.replace_bindings({"tray.screenshot": "Alt+F10"})
    transport = transports[-1]
    # A pending command is not a stale retired authority. Its actions cannot
    # introduce an observation epoch before its binding ACK has been accepted.
    transport.feed("event", action_id="tray.screenshot")
    assert session.poll() == () and session.error_code == "hotkey_protocol_failed"
    assert not ticket.poll().ok and session.generation == 0 and transport.killed


def test_real_contained_process_glue_acks_named_generations_mutes_and_proves_cleanup(qtbot):
    # This observes no keyboard: the child uses a fixed named-action fixture.
    # Keep real worker framing, command reader, process containment and pipes.
    child_source = """
import time
from screen_selector.tray.x11_hotkey_worker import serve

class InertNative:
    readiness = 'closed'
    observation_epoch = 0
    def open(self, bindings):
        self.replace_bindings(bindings)
    def replace_bindings(self, bindings):
        self.observation_epoch += 1
        self.bindings = dict(bindings)
        self.readiness = 'ready' if bindings else 'muted'
        self.emitted = False
    def poll(self, timeout):
        time.sleep(timeout)
        if self.bindings and not self.emitted:
            self.emitted = True
            return tuple(self.bindings)
        return ()
    def close(self):
        self.observation_epoch += 1
        self.readiness = 'closed'

raise SystemExit(serve(InertNative, parent_guard=lambda: True))
"""
    session = LinuxHotkeySession(command=(sys.executable, "-u", "-c", child_source))
    events = []

    def completed_with_event(ticket):
        events.extend(session.poll())
        return ticket.done and any(event.generation == ticket.generation for event in events)

    try:
        first = session.replace_bindings({"tray.screenshot": "Ctrl+Alt+S"})
        qtbot.waitUntil(lambda: completed_with_event(first), timeout=5000)
        assert first.poll().ok and first.poll().readiness == "ready"
        assert first.poll().observation_epoch == events[-1].observation_epoch == 1
        assert events[-1].action_id == "tray.screenshot"
        snapshot = session.cleanup_snapshot()["transport"]
        assert snapshot["contained"] and not session.cleanup_snapshot()["complete"]
        replacement = session.replace_bindings({"tray.screenshot": "Alt+F10"})
        qtbot.waitUntil(lambda: completed_with_event(replacement), timeout=5000)
        assert replacement.poll().ok and events[-1].generation == replacement.generation
        assert replacement.poll().observation_epoch == events[-1].observation_epoch == 2
        mute = session.replace_bindings({})

        def muted():
            assert session.poll() == ()
            return mute.done

        qtbot.waitUntil(muted, timeout=5000)
        assert mute.poll().ok and mute.poll().readiness == "muted"
    finally:
        session.stop()
        qtbot.waitUntil(lambda: session.cleanup_snapshot()["complete"], timeout=5000)
    snapshot = session.cleanup_snapshot()["transport"]
    assert snapshot["cleanup"]["complete"] is True and snapshot["thread_alive"] is False


@pytest.fixture
def linux_manager(qapp, monkeypatch):
    from screen_selector.tray import hotkeys
    monkeypatch.setattr(hotkeys, "supports_global_hotkeys", lambda: True)
    transport = FakeTransport()
    transports = [transport]

    def factory(_command):
        if not transport.started:
            return transport
        replacement = FakeTransport()
        transports.append(replacement)
        return replacement

    session = LinuxHotkeySession(transport_factory=factory)
    manager = hotkeys.KeyboardHotkeyManager(platform="linux", session_factory=lambda: session)
    try:
        yield manager, session, transport
    finally:
        from shiboken6 import isValid
        if isValid(manager):
            manager.stop()
        else:
            session.stop()
        for owned in transports:
            owned.finish()
        if isValid(manager):
            manager._poll()
            manager.deleteLater()


def _manager_open(linux_manager):
    manager, session, transport = linux_manager
    fired = []
    manager.hotkey_triggered.connect(fired.append)
    ticket = manager.request_bindings({"tray.screenshot": ("Ctrl+Alt+S", lambda: None)})
    transport.feed("ack", readiness="ready")
    manager._poll()
    manager._poll_timer.stop()
    return manager, session, transport, ticket, fired


def test_linux_qt_facade_has_no_synchronous_success_and_delivers_through_queue(linux_manager):
    from PySide6.QtCore import QCoreApplication, QEvent
    manager, _session, transport = linux_manager
    assert manager.register_hotkey("F2", lambda: None) is False
    ticket = manager.request_bindings({"tray.screenshot": ("Ctrl+Alt+S", lambda: None)})
    assert manager.callbacks == {} and ticket.poll() is None
    transport.feed("ack", readiness="ready")
    manager._poll()
    assert manager.callbacks.keys() == {"Ctrl+Alt+S"}
    fired = []
    manager.hotkey_triggered.connect(fired.append)
    transport.feed("event", action_id="tray.screenshot")
    manager._poll()
    assert not fired
    QCoreApplication.sendPostedEvents(manager, QEvent.Type.MetaCall.value)
    assert fired == ["Ctrl+Alt+S"]


def test_linux_qt_rebind_same_action_rejects_queued_old_generation(linux_manager):
    from PySide6.QtCore import QCoreApplication, QEvent
    manager, _session, transport, _ticket, fired = _manager_open(linux_manager)
    transport.feed("event", action_id="tray.screenshot")
    manager._poll()
    replacement = manager.request_bindings({"tray.screenshot": ("Alt+F10", lambda: None)})
    assert manager.callbacks.keys() == {"Ctrl+Alt+S"}
    transport.feed("ack", readiness="ready")
    manager._poll()
    assert replacement.poll().ok and manager.callbacks.keys() == {"Alt+F10"}
    QCoreApplication.sendPostedEvents(manager, QEvent.Type.MetaCall.value)
    assert not fired
    transport.feed("event", action_id="tray.screenshot")
    manager._poll()
    QCoreApplication.sendPostedEvents(manager, QEvent.Type.MetaCall.value)
    assert fired == ["Alt+F10"]


@pytest.mark.parametrize("readiness", ["arming", "ready"])
def test_linux_qt_queued_action_cannot_cross_automatic_observation_reset(linux_manager, readiness):
    from PySide6.QtCore import QCoreApplication, QEvent
    manager, session, transport, registration, fired = _manager_open(linux_manager)
    transport.feed("event", action_id="tray.screenshot", observation_epoch=1)
    manager._poll()  # Its command generation remains current during automatic rearm.
    transport.feed("status", readiness=readiness, observation_epoch=2)
    manager._poll()
    QCoreApplication.sendPostedEvents(manager, QEvent.Type.MetaCall.value)
    assert not fired and session.generation == registration.generation
    if readiness == "arming":
        transport.feed("status", readiness="ready", observation_epoch=2)
    transport.feed("event", action_id="tray.screenshot", observation_epoch=1)
    transport.feed("event", action_id="tray.screenshot", observation_epoch=2)
    manager._poll()
    QCoreApplication.sendPostedEvents(manager, QEvent.Type.MetaCall.value)
    assert fired == ["Ctrl+Alt+S"] and manager.callbacks.keys() == {"Ctrl+Alt+S"}
    assert len(transport.commands) == 1 and not manager.error_code


def test_completed_ack_before_facade_stop_cannot_restore_callbacks_or_ui_receipt(linux_manager):
    manager, session, transport = linux_manager
    finished = []
    manager.request_finished.connect(finished.append)
    ticket = manager.request_bindings({"tray.screenshot": ("Ctrl+Alt+S", lambda: None)})
    transport.feed("ack", readiness="ready")
    session.poll()  # Helper ACK exists; Qt facade has not committed it yet.
    assert ticket.poll().ok and manager.callbacks == {}
    manager.stop()
    manager._poll()
    assert manager.callbacks == manager.registered_hotkeys == {}
    assert manager._native_generation == 0 and not finished


def test_reentrant_facade_stop_retires_remaining_completed_receipts(linux_manager):
    manager, session, transport = linux_manager
    first = manager.request_bindings({"tray.screenshot": ("Ctrl+Alt+S", lambda: None)})
    second = manager.request_bindings({"tray.screenshot": ("Alt+F10", lambda: None)})
    transport.feed("ack", readiness="ready")
    session.poll()
    transport.feed("ack", readiness="ready")
    session.poll()
    assert first.poll().ok and second.poll().ok
    finished = []

    def finish_and_stop(ticket):
        finished.append(ticket)
        manager.stop()

    manager.request_finished.connect(finish_and_stop)
    manager._poll()
    assert finished == [first]
    assert manager.callbacks == manager.registered_hotkeys == {}
    assert manager._native_generation == 0


def test_terminal_failure_delivers_failure_receipt_without_committing_bindings(linux_manager):
    manager, _session, transport = linux_manager
    finished = []
    manager.request_finished.connect(finished.append)
    ticket = manager.request_bindings({"tray.screenshot": ("Ctrl+Alt+S", lambda: None)})
    transport.feed("error", code="x11_mapping_unsupported", terminal=True)
    manager._poll()
    assert finished == [ticket] and ticket.poll().error_code == "x11_mapping_unsupported"
    assert manager.callbacks == manager.registered_hotkeys == {}


@pytest.mark.parametrize("synchronous", [False, True])
def test_initial_registration_failure_recovery_keeps_intended_declaration(linux_manager, synchronous):
    manager, session, transport = linux_manager
    callback = lambda: None
    if synchronous:
        def failed_start():
            transport.started = True
            raise RuntimeError("injected start failure")
        transport.start = failed_start
    ticket = manager.request_bindings({"tray.screenshot": ("Ctrl+Alt+S", callback)})
    if not synchronous:
        transport.feed("error", code="x11_display_unavailable", terminal=True)
    manager._poll()
    assert not ticket.poll().ok and not manager.callbacks
    transport.finish()
    recovery = manager.recover_hotkeys()
    replacement = session._lease.transport
    assert replacement.commands[-1]["bindings"] == {"tray.screenshot": "Ctrl+Alt+S"}
    replacement.feed("ack", readiness="ready")
    manager._poll()
    assert recovery.poll().ok and manager.callbacks == {"Ctrl+Alt+S": callback}


def test_failed_replacement_recovers_previously_committed_assignment(linux_manager):
    manager, session, transport, _ticket, _fired = _manager_open(linux_manager)
    original = dict(manager.callbacks)
    replacement = manager.request_bindings({"tray.screenshot": ("Alt+F10", lambda: None)})
    transport.feed("error", code="x11_state_unproven", terminal=True)
    manager._poll()
    assert not replacement.poll().ok and manager.callbacks == original
    transport.finish()
    recovery = manager.recover_hotkeys()
    recovered_transport = session._lease.transport
    assert recovered_transport.commands[-1]["bindings"] == {"tray.screenshot": "Ctrl+Alt+S"}
    recovered_transport.feed("ack", readiness="ready")
    manager._poll()
    assert recovery.poll().ok and manager.callbacks == original


def test_saturated_recorder_control_queue_has_explicit_recoverable_failure(linux_manager, monkeypatch):
    from screen_selector.tray import hotkeys
    manager, session, transport, _ticket, _fired = _manager_open(linux_manager)
    original = dict(manager.callbacks)
    snapshot = [False, 0]
    monkeypatch.setattr(hotkeys, "shortcut_recording_snapshot", lambda: tuple(snapshot))
    for epoch in range(1, 10):
        snapshot[:] = [bool(epoch % 2), epoch]
        manager._on_recorder_focus_changed(*snapshot)
    assert session.error_code == "hotkey_focus_barrier_failed" and transport.killed
    manager._poll()
    assert manager.callbacks == original and manager.error_code == "hotkey_focus_barrier_failed"
    snapshot[:] = [False, 10]
    transport.finish()
    recovery = manager.recover_hotkeys()
    replacement = session._lease.transport
    assert replacement.commands[-1]["bindings"] == {"tray.screenshot": "Ctrl+Alt+S"}
    replacement.feed("ack", readiness="ready")
    manager._poll()
    assert recovery.poll().ok and manager.callbacks == original


def test_explicit_recovery_cannot_revive_queued_event_from_previous_helper(linux_manager):
    from PySide6.QtCore import QCoreApplication, QEvent
    manager, session, transport, _ticket, fired = _manager_open(linux_manager)
    transport.feed("event", action_id="tray.screenshot")
    manager._poll()  # Leave its named event in the Qt queue.
    session.stop()  # Do not let the facade observe failure/stop before recovery.
    assert manager.recover_hotkeys() is None  # Unproved cleanup cannot restart.
    transport.finish()
    recovery = manager.recover_hotkeys()
    replacement = session._lease.transport
    assert replacement is not transport
    replacement.feed("ack", readiness="ready")
    manager._poll()
    assert recovery.poll().ok and recovery.generation == 1
    QCoreApplication.sendPostedEvents(manager, QEvent.Type.MetaCall.value)
    assert not fired  # The old helper also used generation 1.
    replacement.feed("event", action_id="tray.screenshot")
    manager._poll()
    QCoreApplication.sendPostedEvents(manager, QEvent.Type.MetaCall.value)
    assert fired == ["Ctrl+Alt+S"]


def test_barrier_destroyed_before_manager_uses_pure_session_cleanup(request, qapp, monkeypatch):
    from PySide6.QtCore import QCoreApplication, QEvent
    from shiboken6 import isValid
    from ui_common import application_shutdown
    barrier = application_shutdown.ApplicationShutdownBarrier(qapp, exit_callback=lambda: None)
    monkeypatch.setattr(application_shutdown, "application_shutdown_barrier", lambda: barrier)
    linux_manager = request.getfixturevalue("linux_manager")
    manager, session, transport, _ticket, _fired = _manager_open(linux_manager)
    assert manager._shutdown_barrier is barrier
    barrier.deleteLater()
    QCoreApplication.sendPostedEvents(barrier, QEvent.Type.DeferredDelete.value)
    assert not isValid(barrier) and isValid(manager)
    manager.deleteLater()
    QCoreApplication.sendPostedEvents(manager, QEvent.Type.DeferredDelete.value)
    assert not isValid(manager)
    assert transport.commands[-1]["op"] == "stop"
    assert not session.cleanup_snapshot()["complete"]


def test_recorder_enter_exit_between_ticks_requires_native_mute_rearm(linux_manager, qtbot):
    from PySide6.QtCore import QCoreApplication, QEvent
    from PySide6.QtWidgets import QKeySequenceEdit, QLineEdit, QVBoxLayout, QWidget
    from ui_common.shortcut_recording import protect_shortcut_recorder, is_shortcut_recording
    manager, _session, transport, _ticket, fired = _manager_open(linux_manager)
    surface = QWidget()
    qtbot.addWidget(surface)
    layout = QVBoxLayout(surface)
    ordinary, recorder = QLineEdit(surface), QKeySequenceEdit(surface)
    layout.addWidget(ordinary)
    layout.addWidget(recorder)
    protect_shortcut_recorder(recorder)
    surface.show()
    surface.activateWindow()
    ordinary.setFocus()
    qtbot.waitUntil(ordinary.hasFocus)
    manager._poll_timer.stop()
    old_command = transport.commands[-1]
    transport.feed("event", action_id="tray.screenshot")
    manager._poll()
    recorder.setFocus()
    assert is_shortcut_recording()
    ordinary.setFocus()
    assert not is_shortcut_recording()
    manager._poll_timer.stop()
    QCoreApplication.sendPostedEvents(manager, QEvent.Type.MetaCall.value)
    assert not fired
    assert transport.commands[-1]["bindings"] == {}
    transport.feed("event", old_command, action_id="tray.screenshot")
    transport.feed("ack", readiness="muted")
    manager._poll()
    assert transport.commands[-1]["bindings"] == {"tray.screenshot": "Ctrl+Alt+S"}
    transport.feed("ack", readiness="arming")
    manager._poll()
    transport.feed("event", action_id="tray.screenshot")
    manager._poll()
    QCoreApplication.sendPostedEvents(manager, QEvent.Type.MetaCall.value)
    assert not fired
    transport.feed("status", readiness="ready")
    transport.feed("event", action_id="tray.screenshot")
    manager._poll()
    QCoreApplication.sendPostedEvents(manager, QEvent.Type.MetaCall.value)
    assert fired == ["Ctrl+Alt+S"]
    surface.hide()


def test_manager_destruction_keeps_cleanup_owner_until_thread_release(linux_manager, qtbot):
    from PySide6.QtCore import QCoreApplication, QEvent
    from screen_selector.tray import hotkey_session
    manager, session, transport, _ticket, _fired = _manager_open(linux_manager)
    lease = session._lease
    manager.deleteLater()
    QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete.value)
    assert transport.commands[-1]["op"] == "stop"
    qtbot.waitUntil(lambda: transport.killed, timeout=1000)
    assert lease in hotkey_session._leases
    transport.cleanup_complete = True
    assert not session.cleanup_snapshot()["complete"]
    assert lease in hotkey_session._leases
    transport.finish()
    qtbot.waitUntil(lambda: lease not in hotkey_session._leases, timeout=1000)
