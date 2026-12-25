"""Failure boundaries of the typed systemd control port, without a host bus."""
import ctypes
import time

import pytest

from screph_process.linux_scope_bus import LinuxScopeError, SystemdUserScopeBus


class NativeReplies:
    def __init__(self):
        self.calls = []
        self.result = 1
        self.text = b""
        self.invocation = ctypes.create_string_buffer(bytes(range(16)))
        self.length = 16

    def sd_bus_message_new_method_call(self, bus, message, *args):
        message._obj.value = 11
        return 0

    def sd_bus_message_append_basic(self, *args):
        return 0

    def sd_bus_call(self, bus, message, timeout, error, reply):
        self.calls.append(("call", timeout))
        reply._obj.value = 12
        return self.result

    def sd_bus_error_free(self, error):
        self.calls.append("error_free")

    def sd_bus_message_unref(self, message):
        self.calls.append(("unref", message.value))

    def sd_bus_message_enter_container(self, *args):
        return 1

    def sd_bus_message_read_basic(self, message, kind, value):
        value._obj.value = self.text
        return 1

    def sd_bus_message_read_array(self, message, kind, value, size):
        value._obj.value = ctypes.addressof(self.invocation)
        size._obj.value = self.length
        return 1

    def sd_bus_close(self, bus):
        self.calls.append(("close", bus.value))

    def sd_bus_unref(self, bus):
        self.calls.append(("bus_unref", bus.value))


@pytest.fixture
def port():
    bus = SystemdUserScopeBus.__new__(SystemdUserScopeBus)
    bus._bus = ctypes.c_void_p(10)
    bus._lib = NativeReplies()
    return bus


def test_pruned_scope_can_have_empty_control_group(port):
    assert port.property("/scope", "unit", "ControlGroup", deadline=time.monotonic() + 1) == ""
    assert port._lib.calls[-2:] == [("unref", 12), ("unref", 11)]


def test_empty_unit_object_path_is_invalid_and_releases_replies(port):
    with pytest.raises(LinuxScopeError, match="systemd_scope_invalid_reply"):
        port.unit_path("scope", deadline=time.monotonic() + 1)
    assert port._lib.calls[-2:] == [("unref", 12), ("unref", 11)]


@pytest.mark.parametrize("length", [0, 15, 16, 17])
def test_invocation_id_requires_exactly_16_bytes(port, length):
    port._lib.length = length
    if length == 16:
        assert port.property("/scope", "unit", "InvocationID", deadline=time.monotonic() + 1) == bytes(range(16))
    else:
        with pytest.raises(LinuxScopeError, match="systemd_scope_invalid_reply"):
            port.property("/scope", "unit", "InvocationID", deadline=time.monotonic() + 1)
    assert port._lib.calls[-2:] == [("unref", 12), ("unref", 11)]


def test_failed_call_frees_partial_reply_and_error(port):
    port._lib.result = -5
    with pytest.raises(LinuxScopeError, match="systemd_scope_call_failed"):
        port.property("/scope", "unit", "ActiveState", deadline=time.monotonic() + 1)
    assert port._lib.calls[1:] == [("unref", 12), "error_free", ("unref", 11)]


def test_expired_deadline_never_dispatches_and_releases_request(port):
    with pytest.raises(LinuxScopeError, match="systemd_scope_timeout"):
        port.unit_path("scope", deadline=time.monotonic() - 1)
    assert port._lib.calls == [("unref", 11)]


def test_bus_reference_is_closed_exactly_once(port):
    port.close()
    port.close()
    assert port._lib.calls == [("close", 10), ("bus_unref", 10)]
