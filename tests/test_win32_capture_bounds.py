"""WGC coordinates come from typed DWM physical bounds, never resize borders."""

import ctypes
from ctypes import wintypes
from types import SimpleNamespace

import pytest

from screph_capture import win32_targets as module
from screph_capture.contracts import CaptureTargetUnavailableError, PhysicalRect


class NativeFunction:
    argtypes = None
    restype = None

    def __init__(self, callback):
        self.callback = callback

    def __call__(self, *args):
        for expected, actual in zip(self.argtypes, args):
            expected.from_param(actual)
        return self.restype(self.callback(*args)).value


@pytest.fixture
def dwm_bounds(monkeypatch):
    state = {"hwnd": (1 << 40) + 12345, "result": 0, "rect": (-640, 120, -320, 390)}
    def get_attribute(hwnd, attribute, rect_ref, size):
        assert hwnd.value == state["hwnd"]
        assert attribute.value == 9
        assert size.value == ctypes.sizeof(wintypes.RECT)
        rect = rect_ref._obj
        rect.left, rect.top, rect.right, rect.bottom = state["rect"]
        return state["result"]
    function = NativeFunction(get_attribute)
    monkeypatch.setattr(module, "is_window", lambda hwnd: hwnd == state["hwnd"])
    monkeypatch.setattr(ctypes, "windll", SimpleNamespace(dwmapi=SimpleNamespace(DwmGetWindowAttribute=function)))
    monkeypatch.setattr(module, "get_window_rect", lambda hwnd: pytest.fail("invisible border fallback"))
    return state, function


def test_wgc_bounds_preserve_physical_origin_size_and_64bit_hwnd(dwm_bounds):
    state, function = dwm_bounds
    assert module.get_window_capture_rect(state["hwnd"]) == PhysicalRect(-640, 120, 320, 270)
    assert function.argtypes == [wintypes.HWND, wintypes.DWORD, ctypes.c_void_p, wintypes.DWORD]
    assert function.restype == ctypes.c_long


@pytest.mark.parametrize("failure", ["hresult", "empty", "deleted"])
def test_dwm_failure_rejects_capture_without_getwindowrect_fallback(dwm_bounds, failure):
    state, _ = dwm_bounds
    if failure == "hresult":
        state["result"] = -2147024809
    elif failure == "empty":
        state["rect"] = (10, 20, 10, 20)
    else:
        state["hwnd"] = 0
    with pytest.raises(CaptureTargetUnavailableError):
        module.get_window_capture_rect((1 << 40) + 12345)
