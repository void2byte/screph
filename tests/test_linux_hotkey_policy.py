"""Only the native X11 observer has a Linux global-hotkey implementation."""

import pytest

from screph_process import platform_support


@pytest.mark.parametrize("host, environment, supported", [
    ("windows", {}, True),
    ("linux", {"DISPLAY": ":7", "XDG_SESSION_TYPE": "x11"}, True),
    ("linux", {"DISPLAY": ":7", "XDG_SESSION_TYPE": "X11"}, True),
    ("linux", {"DISPLAY": ":7"}, False),
    ("linux", {"XDG_SESSION_TYPE": "x11"}, False),
    ("linux", {"DISPLAY": ":7", "XDG_SESSION_TYPE": "wayland"}, False),
    ("linux", {"DISPLAY": ":7", "XDG_SESSION_TYPE": "x11", "WAYLAND_DISPLAY": "wayland-0"}, False),
    ("linux", {"DISPLAY": ":7", "XDG_SESSION_TYPE": "x11", "XWAYLAND_DISPLAY": ":8"}, False),
    ("macos", {"DISPLAY": ":7", "XDG_SESSION_TYPE": "x11"}, False),
])
def test_global_hotkey_policy_requires_explicit_x11_session(monkeypatch, host, environment, supported):
    monkeypatch.setattr(platform_support, "current_platform", lambda: host)
    for name in ("DISPLAY", "XDG_SESSION_TYPE", "WAYLAND_DISPLAY", "XWAYLAND_DISPLAY"):
        monkeypatch.delenv(name, raising=False)
    for name, value in environment.items():
        monkeypatch.setenv(name, value)
    assert platform_support.supports_global_hotkeys() is supported
