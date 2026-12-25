"""Small typed sd-bus port for one caller-owned systemd user scope.

The persistent connection holds AddRef; a one-shot busctl invocation cannot.
No environment, command, credentials or model data crosses this control port.
"""
from __future__ import annotations

import ctypes
import time


class LinuxScopeError(RuntimeError):
    def __init__(self, code: str):
        super().__init__(code)
        self.code = code


class _BusError(ctypes.Structure):
    _fields_ = [("name", ctypes.c_char_p), ("message", ctypes.c_char_p),
                ("need_free", ctypes.c_int)]


DESTINATION = b"org.freedesktop.systemd1"
MANAGER_PATH = b"/org/freedesktop/systemd1"
MANAGER_INTERFACE = b"org.freedesktop.systemd1.Manager"


class SystemdUserScopeBus:
    """One connection, used sequentially by the process owner, never shared."""

    def __init__(self):
        self._bus = ctypes.c_void_p()
        try:
            self._lib = ctypes.CDLL("libsystemd.so.0")
        except OSError as exc:
            raise LinuxScopeError("systemd_library_unavailable") from exc
        ptr = ctypes.c_void_p
        pointer = ctypes.POINTER
        definitions = {
            "sd_bus_open_user": ([pointer(ptr)], ctypes.c_int),
            "sd_bus_close": ([ptr], None),
            "sd_bus_unref": ([ptr], ptr),
            "sd_bus_message_unref": ([ptr], ptr),
            "sd_bus_error_free": ([pointer(_BusError)], None),
            "sd_bus_message_new_method_call":
                ([ptr, pointer(ptr), ctypes.c_char_p, ctypes.c_char_p,
                  ctypes.c_char_p, ctypes.c_char_p], ctypes.c_int),
            "sd_bus_message_append_basic": ([ptr, ctypes.c_char, ptr], ctypes.c_int),
            "sd_bus_message_open_container":
                ([ptr, ctypes.c_char, ctypes.c_char_p], ctypes.c_int),
            "sd_bus_message_close_container": ([ptr], ctypes.c_int),
            "sd_bus_message_enter_container":
                ([ptr, ctypes.c_char, ctypes.c_char_p], ctypes.c_int),
            "sd_bus_message_read_basic": ([ptr, ctypes.c_char, ptr], ctypes.c_int),
            "sd_bus_message_read_array":
                ([ptr, ctypes.c_char, pointer(ptr), pointer(ctypes.c_size_t)], ctypes.c_int),
            "sd_bus_call":
                ([ptr, ptr, ctypes.c_uint64, pointer(_BusError), pointer(ptr)], ctypes.c_int),
        }
        try:
            for name, (arguments, result) in definitions.items():
                function = getattr(self._lib, name)
                function.argtypes, function.restype = arguments, result
            self._check(self._lib.sd_bus_open_user(ctypes.byref(self._bus)), "systemd_user_bus_unavailable")
        except BaseException:
            self.close()
            raise

    @staticmethod
    def _check(result, code="systemd_scope_call_failed"):
        if result < 0:
            raise LinuxScopeError(code)
        return result

    def _new(self, path, interface, method):
        message = ctypes.c_void_p()
        self._check(self._lib.sd_bus_message_new_method_call(
            self._bus, ctypes.byref(message), DESTINATION, path, interface, method))
        return message

    def _append(self, message, kind, value):
        if kind in {b"s", b"o"}:
            native = ctypes.c_char_p(str(value).encode("utf-8"))
            address = ctypes.cast(native, ctypes.c_void_p)
        else:
            native = {b"u": ctypes.c_uint32, b"t": ctypes.c_uint64,
                      b"b": ctypes.c_int}[kind](value)
            address = ctypes.cast(ctypes.byref(native), ctypes.c_void_p)
        self._check(self._lib.sd_bus_message_append_basic(message, kind, address))

    def _open(self, message, kind, contents):
        self._check(self._lib.sd_bus_message_open_container(message, kind, contents))

    def _end(self, message):
        self._check(self._lib.sd_bus_message_close_container(message))

    def _property(self, message, name, signature, value):
        self._open(message, b"r", b"sv")
        self._append(message, b"s", name)
        self._open(message, b"v", signature)
        if signature == b"au":
            self._open(message, b"a", b"u")
            self._append(message, b"u", value)
            self._end(message)
        else:
            self._append(message, signature, value)
        self._end(message)
        self._end(message)

    def _call(self, message, *, deadline):
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise LinuxScopeError("systemd_scope_timeout")
        error, reply = _BusError(), ctypes.c_void_p()
        try:
            self._check(self._lib.sd_bus_call(
                self._bus, message, max(1, int(remaining * 1_000_000)),
                ctypes.byref(error), ctypes.byref(reply)))
            return reply
        except BaseException:
            if reply.value:
                self._lib.sd_bus_message_unref(reply)
            raise
        finally:
            self._lib.sd_bus_error_free(ctypes.byref(error))

    def create(self, unit: str, pid: int, *, deadline: float):
        message = self._new(MANAGER_PATH, MANAGER_INTERFACE, b"StartTransientUnit")
        reply = None
        try:
            self._append(message, b"s", unit)
            self._append(message, b"s", "fail")
            self._open(message, b"a", b"(sv)")
            for name, signature, value in (
                ("Description", b"s", "Screph owned agent process"),
                ("PIDs", b"au", pid), ("AddRef", b"b", 1),
                ("Delegate", b"b", 1), ("KillMode", b"s", "control-group"),
                ("TimeoutStopUSec", b"t", 1_000_000), ("SendSIGKILL", b"b", 1),
            ):
                self._property(message, name, signature, value)
            self._end(message)
            self._open(message, b"a", b"(sa(sv))")
            self._end(message)
            reply = self._call(message, deadline=deadline)
        finally:
            if reply is not None:
                self._lib.sd_bus_message_unref(reply)
            self._lib.sd_bus_message_unref(message)

    def _read_string(self, reply, kind):
        value = ctypes.c_char_p()
        if self._check(self._lib.sd_bus_message_read_basic(reply, kind, ctypes.byref(value))) == 0:
            raise LinuxScopeError("systemd_scope_invalid_reply")
        if value.value is None or len(value.value) > 8192 or (kind == b"o" and not value.value):
            raise LinuxScopeError("systemd_scope_invalid_reply")
        return value.value.decode("utf-8", errors="strict")

    def unit_path(self, unit, *, deadline):
        message = self._new(MANAGER_PATH, MANAGER_INTERFACE, b"GetUnit")
        reply = None
        try:
            self._append(message, b"s", unit)
            reply = self._call(message, deadline=deadline)
            return self._read_string(reply, b"o")
        finally:
            if reply is not None:
                self._lib.sd_bus_message_unref(reply)
            self._lib.sd_bus_message_unref(message)

    def property(self, unit_path, interface, name, *, deadline):
        message = self._new(unit_path.encode(), b"org.freedesktop.DBus.Properties", b"Get")
        reply = None
        try:
            self._append(message, b"s", interface)
            self._append(message, b"s", name)
            reply = self._call(message, deadline=deadline)
            signature = b"ay" if name == "InvocationID" else b"s"
            if self._check(self._lib.sd_bus_message_enter_container(reply, b"v", signature)) == 0:
                raise LinuxScopeError("systemd_scope_invalid_reply")
            if signature == b"ay":
                pointer, size = ctypes.c_void_p(), ctypes.c_size_t()
                if (self._check(self._lib.sd_bus_message_read_array(
                        reply, b"y", ctypes.byref(pointer), ctypes.byref(size))) == 0
                        or size.value != 16 or not pointer.value):
                    raise LinuxScopeError("systemd_scope_invalid_reply")
                return ctypes.string_at(pointer, size.value)
            return self._read_string(reply, b"s")
        finally:
            if reply is not None:
                self._lib.sd_bus_message_unref(reply)
            self._lib.sd_bus_message_unref(message)

    def close(self):
        bus, self._bus = self._bus, ctypes.c_void_p()
        if bus.value:
            self._lib.sd_bus_close(bus)
            self._lib.sd_bus_unref(bus)
