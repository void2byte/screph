"""Native architecture admission must not rely on inherited environment text."""
import ctypes
import platform
import sys
from types import SimpleNamespace

import pytest

from screph_process import windows_process_tree_native as native
from screph_process.windows_process_tree_contracts import WindowsProcessTreeError


@pytest.fixture
def architecture_probe(monkeypatch):
    calls = []
    state = SimpleNamespace(architecture=9, handle_bytes=8, wchar_bytes=2)
    original_sizeof = ctypes.sizeof

    def sizeof(value):
        if value is native._HANDLE:
            return state.handle_bytes
        if value is ctypes.c_wchar:
            return state.wchar_bytes
        return original_sizeof(value)

    def get_info(pointer):
        calls.append("native_architecture")
        ctypes.cast(pointer, ctypes.POINTER(native._SYSTEM_INFO)).contents.wProcessorArchitecture = state.architecture

    def load_kernel(*args, **kwargs):
        calls.append("kernel")
        return SimpleNamespace(GetNativeSystemInfo=get_info)

    def forbidden_platform_string():
        pytest.fail("architecture admission read platform.machine")

    monkeypatch.setattr(sys, "platform", "win32")
    monkeypatch.setattr(sys, "getwindowsversion", lambda: SimpleNamespace(major=10), raising=False)
    monkeypatch.setitem(sys.modules, "msvcrt", SimpleNamespace())
    monkeypatch.setattr(ctypes, "sizeof", sizeof)
    monkeypatch.setattr(ctypes, "WinDLL", load_kernel, raising=False)
    monkeypatch.setattr(native.WindowsProcessTreeNative, "_bind", lambda self: None)
    monkeypatch.setattr(platform, "machine", forbidden_platform_string)
    monkeypatch.delenv("PROCESSOR_ARCHITECTURE", raising=False)
    monkeypatch.delenv("PROCESSOR_ARCHITEW6432", raising=False)
    return state, calls


@pytest.mark.parametrize("architecture", [9, 12])
def test_supported_native_architecture_without_environment(architecture_probe, architecture):
    state, calls = architecture_probe
    state.architecture = architecture
    native.WindowsProcessTreeNative()
    assert calls == ["kernel", "native_architecture"]


@pytest.mark.parametrize("architecture", [0, 5, 6, 0xffff])
def test_unsupported_native_architecture_remains_rejected(architecture_probe, architecture):
    state, calls = architecture_probe
    state.architecture = architecture
    with pytest.raises(WindowsProcessTreeError) as error:
        native.WindowsProcessTreeNative()
    assert error.value.code == "windows_tree_arch_unsupported"
    assert calls == ["kernel", "native_architecture"]


@pytest.mark.parametrize("handle_bytes,wchar_bytes", [(4, 2), (8, 4)])
def test_wrong_abi_fails_before_loading_native_api(architecture_probe, handle_bytes, wchar_bytes):
    state, calls = architecture_probe
    state.handle_bytes, state.wchar_bytes = handle_bytes, wchar_bytes
    with pytest.raises(WindowsProcessTreeError) as error:
        native.WindowsProcessTreeNative()
    assert error.value.code == "windows_tree_arch_unsupported"
    assert calls == []
