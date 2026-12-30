"""No device or windows: mixed-DPI feedback must use one physical read scope."""
import ctypes
from ctypes import wintypes
from types import SimpleNamespace

import pytest

from screph_input.input_devices import desktop, windows_coordinates
from screph_input.input_devices.errors import InputCancelled, InputEmulationError


class Function:
    def __init__(self, call):
        self.call = call

    def __call__(self, *args):
        return self.call(*args)


def test_reusing_desktop_bindings_still_samples_foreground_activity_and_release(monkeypatch):
    loads = []
    state = SimpleNamespace(window=11, tick=7, down=True)

    def last_input(pointer):
        ctypes.cast(pointer, ctypes.POINTER(desktop._LastInputInfo)).contents.tick = state.tick
        return True

    def load(name, **kwargs):
        loads.append(name)
        return SimpleNamespace(
            GetForegroundWindow=Function(lambda: state.window),
            GetWindowThreadProcessId=Function(lambda *args: 24),
            GetLastInputInfo=Function(last_input),
            GetAsyncKeyState=Function(lambda key: 0x8000 if state.down and key == 1 else 1),
        )

    monkeypatch.setattr(desktop.sys, "platform", "win32")
    monkeypatch.setattr(ctypes, "WinDLL", load, raising=False)
    desktop._user32.cache_clear()
    try:
        assert desktop.foreground_identity()[0] == 11
        assert desktop.input_activity() == (7, True)
        assert desktop.mouse_button_held("left")
        state.window, state.tick, state.down = 12, 15, False
        assert desktop.foreground_identity()[0] == 12
        assert desktop.input_activity() == (15, False)
        assert not desktop.mouse_button_held("left")
        assert loads == ["user32"]
    finally:
        desktop._user32.cache_clear()


class Windows:
    def __init__(self, initial=101):
        self.context = initial
        self.initial = initial
        self.events = []
        self.reject_entry = self.reject_restore = False
        self.ignore_entry = self.ignore_restore = False
        self.fail_read = False
        self.SetThreadDpiAwarenessContext = Function(self.set_context)
        self.GetThreadDpiAwarenessContext = Function(lambda: self.context)
        self.AreDpiAwarenessContextsEqual = Function(lambda a, b: self.value(a) == self.value(b))
        self.GetAwarenessFromDpiAwarenessContext = Function(lambda value: 2 if self.value(value) == -4 else 0)
        self.GetPhysicalCursorPos = Function(self.read)

    @staticmethod
    def value(value):
        # Windows pseudo handles are signed constants carried by a void*.
        return ctypes.c_ssize_t(value.value).value if isinstance(value, ctypes.c_void_p) else value

    def set_context(self, value):
        value = self.value(value)
        self.events.append(("context", value))
        entering = value == -4
        if (entering and self.reject_entry) or (not entering and self.reject_restore):
            return 0
        previous = self.context
        if not ((entering and self.ignore_entry) or (not entering and self.ignore_restore)):
            self.context = value
        return previous

    def read(self, pointer):
        self.events.append(("read", self.context))
        if self.fail_read:
            return False
        # Reproduces the observed OS contract: even this API virtualizes the
        # result in an unaware caller; only the PMv2 result is input space.
        position = (-650, 629) if self.context == -4 else (-904, 502)
        point = ctypes.cast(pointer, ctypes.POINTER(wintypes.POINT)).contents
        point.x, point.y = position
        return True


@pytest.fixture
def windows(monkeypatch):
    api = Windows()
    monkeypatch.setattr(desktop.sys, "platform", "win32")
    monkeypatch.setattr(windows_coordinates.ctypes, "WinDLL", lambda *_a, **_kw: api, raising=False)
    monkeypatch.setattr(windows_coordinates.ctypes, "get_last_error", lambda: 0, raising=False)
    return api


def test_unaware_cursor_read_is_physical_and_restores_exact_thread_context(windows):
    assert desktop.cursor_position() == (-650, 629)
    assert windows.events == [("context", -4), ("read", -4), ("context", 101)]
    assert windows.context == 101


def test_nested_scope_keeps_outer_physical_context_and_restores_original(windows):
    with windows_coordinates.physical_coordinates() as outer:
        assert desktop.cursor_position() == (-650, 629)
        assert windows.context == -4
    assert outer == {"before_awareness": 0, "active_awareness": 2, "restored": True}
    assert windows.context == 101


@pytest.mark.parametrize("failure", ["reject_entry", "ignore_entry", "fail_read", "reject_restore", "ignore_restore"])
def test_context_or_read_failure_is_not_a_coordinate_fallback(windows, failure):
    setattr(windows, failure, True)
    with pytest.raises(InputEmulationError):
        desktop.cursor_position()
    if failure in {"reject_entry", "ignore_entry"}:
        assert not any(event[0] == "read" for event in windows.events)
    if failure not in {"reject_restore", "ignore_restore"}:
        assert windows.context == windows.initial


def test_unavailable_thread_context_api_cannot_read_cursor(windows):
    del windows.SetThreadDpiAwarenessContext
    with pytest.raises(InputEmulationError, match="thread DPI context support"):
        desktop.cursor_position()
    assert not windows.events


def test_cancellation_inside_coordinate_scope_preserves_cancellation_and_restores(windows):
    with pytest.raises(InputCancelled, match="cancel test"):
        with windows_coordinates.physical_coordinates():
            raise InputCancelled("cancel test")
    assert windows.context == windows.initial
    assert windows.events == [("context", -4), ("context", 101)]


def test_read_failure_restores_context_before_error_reaches_caller(windows):
    windows.fail_read = True
    with pytest.raises(InputEmulationError, match="Cannot read physical cursor"):
        desktop.cursor_position()
    assert windows.events == [("context", -4), ("read", -4), ("context", 101)]
