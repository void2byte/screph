"""Win32 integration uses hidden windows owned exclusively by this test."""

import logging
import sys
import threading
import time
import uuid

import pytest

from ide_interaction.window_commander.core.input_contract import InputStatus
from ide_interaction.window_commander.core.window_manager import WindowManager

pytestmark = pytest.mark.skipif(sys.platform != "win32", reason="Win32 contract")


@pytest.fixture
def native_target():
    import win32con
    import win32gui

    ready, unblock, blocked = threading.Event(), threading.Event(), threading.Event()
    state = {}

    def owner():
        name = "ScrephInputTest_" + uuid.uuid4().hex

        def procedure(hwnd, message, wparam, lparam):
            if message == win32con.WM_CHAR:
                blocked.set()
                unblock.wait(3)
                return 0
            if message == win32con.WM_DESTROY:
                win32gui.PostQuitMessage(0)
                return 0
            return win32gui.DefWindowProc(hwnd, message, wparam, lparam)

        try:
            definition = win32gui.WNDCLASS()
            definition.lpszClassName = name
            definition.lpfnWndProc = procedure
            win32gui.RegisterClass(definition)
            state["parent"] = win32gui.CreateWindow(
                name, "Test only", 0, 0, 0, 400, 200, 0, 0, 0, None
            )
            state["edit"] = win32gui.CreateWindow(
                "Edit",
                "",
                win32con.WS_CHILD | win32con.ES_MULTILINE,
                0,
                0,
                300,
                100,
                state["parent"],
                0,
                0,
                None,
            )
            ready.set()
            win32gui.PumpMessages()
        except Exception as exc:
            state["error"] = repr(exc)
            ready.set()
        finally:
            win32gui.UnregisterClass(name, 0)

    thread = threading.Thread(target=owner, daemon=True)
    thread.start()
    try:
        assert ready.wait(3) and "error" not in state, state
        yield state, blocked
    finally:
        unblock.set()
        if state.get("parent") and win32gui.IsWindow(state["parent"]):
            win32gui.PostMessage(state["parent"], win32con.WM_CLOSE, 0, 0)
        thread.join(4)
        assert not thread.is_alive()


def test_real_edit_receives_exact_text_once_and_window_marker_is_enforced(
    native_target,
):
    import win32gui

    state, _ = native_target
    manager = WindowManager(logging.getLogger("test.native_input"))
    manager.set_window_info(manager.native.window_info(state["edit"]))
    manager.apply_settings({"char_delay": 0})
    try:
        request = manager.prepare("text", "  Привет🙂\nZ  ")
        result = manager.execute(request)
        assert result.dispatched
        assert win32gui.GetWindowText(state["edit"]) == "  Привет🙂\r\nZ  "
        manager.native.user32.RemovePropW(request.target.hwnd, request.target.marker)
        result = manager.execute(request)
        assert result.status == InputStatus.TARGET_CHANGED
        assert result.attempted_messages == 0
        assert win32gui.GetWindowText(state["edit"]) == "  Привет🙂\r\nZ  "
    finally:
        manager.clear_window_info()


def test_hung_real_window_returns_bounded_failure_without_retry(native_target):
    state, blocked = native_target
    manager = WindowManager(logging.getLogger("test.native_input"))
    manager.set_window_info(manager.native.window_info(state["parent"]))
    manager.apply_settings({"message_timeout_ms": 100, "char_delay": 0})
    try:
        started = time.monotonic()
        result = manager.execute(manager.prepare("text", "xy"))
        assert blocked.is_set()
        assert time.monotonic() - started < 1.0
        assert result.status in (InputStatus.TIMED_OUT, InputStatus.FAILED)
        assert result.attempted_messages == 1 and not result.dispatched
    finally:
        manager.clear_window_info()
