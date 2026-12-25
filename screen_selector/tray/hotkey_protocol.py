"""Finite, bounded IPC for the contained X11 shortcut observer.

This protocol carries named registrations and named actions only. It is separate
from Capture metadata and never serializes raw keys, text or native event data.
"""
from __future__ import annotations

import json
import re

HOTKEY_MAPPING = {
    "Alt+Shift+E": "alt+shift+e",
    "Ctrl+Alt+S": "ctrl+alt+s",
    "Ctrl+Shift+E": "ctrl+shift+e",
    "Alt+F10": "alt+f10",
    "F11": "f11",
    "F2": "f2",
    "Ctrl+Alt+R": "ctrl+alt+r",
    "Ctrl+Alt+P": "ctrl+alt+p",
}
MAX_HOTKEY_BINDINGS = len(HOTKEY_MAPPING)
MAX_HOTKEY_MESSAGE_BYTES = 4096
MAX_HOTKEY_STDOUT_BYTES = 64 * 1024
MAX_HOTKEY_EVENTS = 64
MAX_COUNTER = (1 << 63) - 1
_ACTION = re.compile(r"[A-Za-z0-9_.:-]{1,64}\Z")
_SESSION = re.compile(r"[0-9a-f]{32}\Z")
READINESS = frozenset({"closed", "arming", "ready", "muted", "mapping_changed", "unsupported"})
NATIVE_ERRORS = frozenset({
    "x11_worker_required", "x11_worker_thread_required", "x11_connection_closed",
    "x11_session_unsupported", "x11_display_unavailable", "x11_native_library_missing",
    "x11_xinput_unavailable", "x11_xkb_unavailable", "x11_topology_unsupported",
    "x11_mapping_unsupported", "x11_mapping_changed", "x11_state_unproven",
    "x11_event_budget_exceeded", "x11_protocol_error", "x11_native_failed",
    "x11_bindings_invalid",
    "x11_controls_unsupported",
})
WORKER_ERRORS = NATIVE_ERRORS | frozenset({
    "hotkey_bad_command", "hotkey_protocol_failed", "hotkey_output_failed",
    "hotkey_native_cleanup_failed", "hotkey_parent_guard_failed",
})
SESSION_ERRORS = WORKER_ERRORS | frozenset({
    "hotkey_request_timeout", "hotkey_transport_failed", "hotkey_worker_exited",
    "hotkey_queue_full", "hotkey_cancelled", "hotkey_recovery_required",
    "hotkey_cleanup_incomplete", "hotkey_unavailable", "hotkey_callback_invalid",
    "hotkey_windows_registration_failed",
    "hotkey_focus_barrier_failed",
})
_BASE = frozenset({"session_id", "request_id", "generation"})


class HotkeyProtocolError(ValueError):
    def __init__(self, code="hotkey_protocol_failed"):
        self.code = code
        super().__init__(code)


def validate_bindings(value):
    if type(value) is not dict or len(value) > MAX_HOTKEY_BINDINGS:
        raise HotkeyProtocolError("x11_bindings_invalid")
    shortcuts = set()
    for action, shortcut in value.items():
        if (type(action) is not str or _ACTION.fullmatch(action) is None
                or type(shortcut) is not str or shortcut not in HOTKEY_MAPPING
                or shortcut in shortcuts):
            raise HotkeyProtocolError("x11_bindings_invalid")
        shortcuts.add(shortcut)
    return dict(value)


def _unique_object(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise HotkeyProtocolError()
        result[key] = value
    return result


def _bad_constant(_value):
    raise HotkeyProtocolError()


def _decode(raw):
    if (type(raw) is not bytes or not raw or len(raw) > MAX_HOTKEY_MESSAGE_BYTES
            or not raw.endswith(b"\n")):
        raise HotkeyProtocolError()
    try:
        value = json.loads(raw, object_pairs_hook=_unique_object, parse_constant=_bad_constant)
    except (ValueError, TypeError, UnicodeError, RecursionError) as exc:
        raise HotkeyProtocolError() from exc
    if type(value) is not dict:
        raise HotkeyProtocolError()
    return value


def _identity(value):
    if (type(value.get("session_id")) is not str
            or _SESSION.fullmatch(value["session_id"]) is None):
        raise HotkeyProtocolError()
    for key in ("request_id", "generation"):
        if type(value.get(key)) is not int or not 1 <= value[key] <= MAX_COUNTER:
            raise HotkeyProtocolError()


def decode_command(raw):
    try:
        value = _decode(raw)
        op = value.get("op")
        if type(op) is not str or op not in {"open", "replace", "stop"}:
            raise HotkeyProtocolError()
        if set(value) != _BASE | {"op"} | ({"bindings"} if op != "stop" else set()):
            raise HotkeyProtocolError()
        _identity(value)
        if op != "stop":
            validate_bindings(value["bindings"])
        return value
    except HotkeyProtocolError as exc:
        raise HotkeyProtocolError("hotkey_bad_command") from exc


def decode_message(raw):
    value = _decode(raw)
    kind = value.get("kind")
    fields = {"ack": {"readiness", "observation_epoch"},
              "status": {"readiness", "observation_epoch"},
              "event": {"action_id", "observation_epoch"}, "error": {"code", "terminal"}}
    if type(kind) is not str or kind not in fields or set(value) != _BASE | {"kind"} | fields[kind]:
        raise HotkeyProtocolError()
    _identity(value)
    if kind != "error" and (type(value["observation_epoch"]) is not int
                            or not 1 <= value["observation_epoch"] <= MAX_COUNTER):
        raise HotkeyProtocolError()
    if kind in {"ack", "status"}:
        if type(value["readiness"]) is not str or value["readiness"] not in READINESS:
            raise HotkeyProtocolError()
    elif kind == "event":
        if type(value["action_id"]) is not str or _ACTION.fullmatch(value["action_id"]) is None:
            raise HotkeyProtocolError()
    elif (type(value["code"]) is not str or value["code"] not in WORKER_ERRORS
          or type(value["terminal"]) is not bool):
        raise HotkeyProtocolError()
    return value


def encode_command(value):
    raw = _encode(value)
    decode_command(raw)
    return raw


def encode_message(value):
    raw = _encode(value)
    decode_message(raw)
    return raw


def _encode(value):
    try:
        raw = json.dumps(value, ensure_ascii=True, separators=(",", ":"), allow_nan=False).encode("ascii") + b"\n"
    except (ValueError, TypeError, UnicodeError, RecursionError) as exc:
        raise HotkeyProtocolError() from exc
    if len(raw) > MAX_HOTKEY_MESSAGE_BYTES:
        raise HotkeyProtocolError()
    return raw


def safe_error(exc):
    code = getattr(exc, "code", None)
    return code if type(code) is str and code in WORKER_ERRORS else "x11_native_failed"
