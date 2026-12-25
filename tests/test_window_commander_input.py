import logging
import threading
from dataclasses import replace

import pytest

from ide_interaction.window_commander.core.input_contract import (
    InputFailure,
    InputOptions,
    InputStatus,
    WindowTarget,
)
from ide_interaction.window_commander.core.input_executor import (
    WM_CHAR,
    WM_KEYDOWN,
    WM_KEYUP,
    WM_LBUTTONDOWN,
    WM_LBUTTONUP,
)
from ide_interaction.window_commander.core.window_manager import WindowManager


class FakeWindows:
    def __init__(self):
        self.targets = set()
        self.messages = []
        self.focused = True
        self.unicode = True
        self.on_send = None
        self.serial = 0

    def bind(self, hwnd):
        self.serial += 1
        target = WindowTarget(hwnd, 42, 43, "Edit", str(self.serial))
        self.targets.add(target)
        return target

    def unbind(self, target):
        self.targets.discard(target)

    def check_target(self, target):
        if target not in self.targets:
            raise InputFailure(InputStatus.TARGET_CHANGED)

    def is_unicode(self, target):
        return self.unicode

    def activate(self, target):
        return False

    def has_focus(self, target):
        return self.focused

    def client_size(self, target):
        return 200, 100

    def key_lparam(self, target, key, *, released=False):
        return 1 | (0xC0000000 if released else 0)

    def send(self, target, message, wparam, lparam, timeout_ms):
        self.messages.append((target.hwnd, message, wparam, lparam, timeout_ms))
        if self.on_send:
            self.on_send(message)
        return 0


@pytest.fixture
def manager():
    native = FakeWindows()
    manager = WindowManager(logging.getLogger("test.window_input"), native=native)
    manager.set_window_info({"hwnd": 0x1_2345_6789, "pid": 42, "class_name": "Edit"})
    manager.apply_settings({"char_delay": 0})
    yield manager
    manager.clear_window_info()


def test_zero_result_dispatches_exact_unicode_without_retry_or_text_log(
    manager, caplog
):
    value = "  confidential\tЖ🙂\r\nX  "
    result = manager.execute(manager.prepare("text", value))
    assert result.dispatched
    units = [message[2] for message in manager.native.messages]
    assert b"".join(unit.to_bytes(2, "little") for unit in units).decode(
        "utf-16-le"
    ) == value.replace("\r\n", "\r")
    assert result.delivered_messages == len(units)
    assert {message[1] for message in manager.native.messages} == {WM_CHAR}
    assert all(message[0] == 0x1_2345_6789 for message in manager.native.messages)
    assert "confidential" not in caplog.text


@pytest.mark.parametrize(
    "kind,value",
    [
        ("text", "\0"),
        ("text", "\ud800"),
        ("text", "a" * 20_001),
        ("text", ""),
        ("command", "Ctrl+V"),
        ("click", (-1, 0)),
        ("click", (32768, 0)),
        ("click", (True, 1)),
    ],
)
def test_invalid_request_is_rejected_before_input(manager, kind, value):
    with pytest.raises(InputFailure):
        manager.prepare(kind, value)
    assert manager.native.messages == []


def test_queued_request_does_not_follow_selection_or_changed_settings(manager):
    request = manager.prepare("text", "x")
    manager.apply_settings({"message_timeout_ms": 500})
    assert request.options.message_timeout_ms == 250
    # Even the same HWND/PID/class is a new selection with a different marker.
    manager.set_window_info(manager.get_window_info())
    result = manager.execute(request)
    assert result.status == InputStatus.TARGET_CHANGED
    assert not manager.native.messages


@pytest.mark.parametrize(
    "change,status",
    [
        ("cancel", InputStatus.CANCELLED),
        ("focus", InputStatus.FOCUS_LOST),
        ("target", InputStatus.TARGET_CHANGED),
        ("timeout", InputStatus.TIMED_OUT),
    ],
)
def test_partial_text_stops_without_retry(manager, change, status):
    cancel = threading.Event()

    def on_send(message):
        if change == "cancel":
            cancel.set()
        elif change == "focus":
            manager.native.focused = False
        elif change == "target":
            manager.native.targets.clear()
        else:
            raise InputFailure(InputStatus.TIMED_OUT, 1460)

    manager.native.on_send = on_send
    result = manager.execute(manager.prepare("text", "abc", with_focus=True), cancel)
    assert result.status == status
    assert len(manager.native.messages) == 1
    assert result.attempted_messages == 1
    assert result.delivered_messages == (0 if change == "timeout" else 1)


@pytest.mark.parametrize(
    "kind,value,down,up",
    [
        ("click", (10, 20), WM_LBUTTONDOWN, WM_LBUTTONUP),
        ("command", "Delete", WM_KEYDOWN, WM_KEYUP),
    ],
)
def test_cancel_or_failed_down_still_releases_original_target(
    manager, kind, value, down, up
):
    def fail_down(message):
        if message == down:
            manager.native.focused = False
            raise InputFailure(InputStatus.TIMED_OUT, 1460)

    manager.native.on_send = fail_down
    result = manager.execute(manager.prepare(kind, value, with_focus=True))
    assert result.status == InputStatus.TIMED_OUT
    assert manager.native.messages[-1][1] == up
    assert not result.cleanup_failed
    if kind == "command":
        assert manager.native.messages[-1][3] & 0xC0000000 == 0xC0000000


def test_cancel_held_click_releases_and_never_releases_reused_window(manager):
    cancel = threading.Event()
    manager.native.on_send = lambda message: (
        cancel.set() if message == WM_LBUTTONDOWN else None
    )
    result = manager.execute(manager.prepare("click", (10, 20)), cancel)
    assert result.status == InputStatus.CANCELLED
    assert manager.native.messages[-1][1] == WM_LBUTTONUP
    manager.native.messages.clear()

    def replace_target(message):
        if message == WM_LBUTTONDOWN:
            manager.native.targets.clear()

    manager.native.on_send = replace_target
    result = manager.execute(manager.prepare("click", (10, 20)))
    assert result.status == InputStatus.TARGET_CHANGED
    assert result.cleanup_failed
    assert manager.native.messages[-1][1] == WM_LBUTTONDOWN


def test_execution_is_serial_and_cancel_before_start_sends_nothing(manager):
    entered, release, cancel = threading.Event(), threading.Event(), threading.Event()
    manager.native.on_send = lambda message: (entered.set(), release.wait(2))
    request = manager.prepare("text", "x")
    results = []
    worker = threading.Thread(target=lambda: results.append(manager.execute(request)))
    worker.start()
    try:
        assert entered.wait(1)
        assert manager.execute(request).status == InputStatus.BUSY
    finally:
        release.set()
        worker.join(2)
    assert not worker.is_alive() and results[0].dispatched
    manager.native.messages.clear()
    cancel.set()
    assert manager.execute(request, cancel).status == InputStatus.CANCELLED
    assert not manager.native.messages


def test_deadline_bounds_typing_delay_and_click_requires_client_coordinates(
    manager, monkeypatch
):
    from ide_interaction.window_commander.core import input_executor

    clock = [0.0]
    monkeypatch.setattr(input_executor.time, "monotonic", lambda: clock[0])
    manager.native.on_send = lambda message: clock.__setitem__(0, 30.0)
    result = manager.execute(manager.prepare("text", "xy"))
    assert result.status == InputStatus.TIMED_OUT
    assert len(manager.native.messages) == 1
    manager.native.messages.clear()
    assert (
        manager.execute(manager.prepare("click", (200, 10))).status
        == InputStatus.UNSUPPORTED
    )
    assert not manager.native.messages
