"""Exact, bounded window messages and finite trusted provider catalogues.

The entrypoint selects a provider before stdin is read. A reference describes
an existing claim; its native identifier never selects a module or a backend.
"""
from __future__ import annotations

from dataclasses import dataclass
import json
import re

from .window_contracts import (
    MAX_WINDOW_FRAME_BYTES, MAX_WINDOW_ROWS, WindowFrame, WindowInfo, validate_frame_metadata,
)
from .window_target import WindowReference

MAX_WINDOW_HEADER_BYTES = 4096
MAX_WINDOW_COMMAND_BYTES = 8192
MAX_WINDOW_PIPE_BYTES = MAX_WINDOW_FRAME_BYTES + MAX_WINDOW_HEADER_BYTES + 4
MAX_COUNTER = (1 << 63) - 1
# Longest time one capture request may wait in the worker for a newer native frame.
MAX_FRAME_WAIT_MS = 1000
_HEX = re.compile(r"[0-9a-f]{32}\Z")
_REFERENCE_KEYS = {"provider", "authority", "token", "native_id"}
_WINDOW_KEYS = {"reference", "process_id", "title", "class_name", "mapped",
                "minimized", "rect", "geometry_revision"}
_FRAME_KEYS = {"window", "sequence", "captured_at_ns", "width", "height",
               "stride", "pixel_format"}
BASE_COMMAND_KEYS = frozenset({"op", "request_id", "generation"})
_ARGUMENTS = {"open": set(), "enumerate": {"exclude_process_id"},
              "foreground": {"exclude_process_id"}, "resolve": {"reference"},
              "capture": {"reference", "cursor_capture", "after_ns"},
              "suspend_capture": set(), "close": set()}
_FRAME_WAIT_ARGUMENT = "wait_ms"
_WORKER_ERROR_NAMES = frozenset({
    "bad_command", "not_open", "already_open", "native_failed",
    "native_cleanup_failed", "output_limit", "protocol_failed", "protocol_error",
})
_PROVIDER_ERROR_NAMES = frozenset({
    "cancelled", "timeout", "closed", "epoch_changed", "reopen_required",
    "cleanup_incomplete", "transport_failed", "transport_start_failed",
})


class WindowWorkerProtocolError(ValueError):
    def __init__(self, code: str):
        self.code = code
        super().__init__(code)


@dataclass(frozen=True, slots=True)
class WindowWorkerProtocol:
    """Trusted fixed provider identity and the only codes allowed on its pipe."""

    provider: str
    pending_codes: frozenset[str]
    target_codes: frozenset[str]
    backend_request_codes: frozenset[str]
    backend_terminal_codes: frozenset[str]
    # Pixels travel in one shared-memory block; the pipe carries only the header.
    shared_frames: bool = False
    # A capture request may wait in the worker for a frame newer than its boundary.
    frame_wait: bool = False

    def __post_init__(self):
        if self.provider not in {"x11", "win32"}:
            raise ValueError("Unsupported window worker provider")
        for codes in (self.pending_codes, self.target_codes,
                      self.backend_request_codes, self.backend_terminal_codes):
            if type(codes) is not frozenset or any(
                    type(code) is not str or not code.startswith(self.provider + "_")
                    for code in codes):
                raise ValueError("Invalid window worker error catalogue")

    @property
    def entry_flag(self) -> str:
        """Flag a frozen Screph executable dispatches to the worker."""
        return {"x11": "--internal-x11-window-worker",
                "win32": "--internal-win32-window-worker"}[self.provider]

    @property
    def worker_module(self) -> str:
        """Module run with ``python -m`` when the library runs from sources."""
        return {"x11": "screph_capture.x11_window_worker",
                "win32": "screph_capture.win32_window_worker"}[self.provider]

    def code(self, name: str) -> str:
        return self.provider + "_" + name

    @property
    def request_error_codes(self) -> frozenset[str]:
        return self.pending_codes | self.target_codes | self.backend_request_codes

    @property
    def error_codes(self) -> frozenset[str]:
        return (self.request_error_codes | self.backend_terminal_codes
                | frozenset(self.code(name) for name in _WORKER_ERROR_NAMES))

    @property
    def provider_error_codes(self) -> frozenset[str]:
        return self.error_codes | frozenset(self.code(name) for name in _PROVIDER_ERROR_NAMES)

    def failure(self, name="protocol_failed") -> WindowWorkerProtocolError:
        return WindowWorkerProtocolError(self.code(name))

    def integer(self, value, minimum=0, maximum=MAX_COUNTER):
        if type(value) is not int or not minimum <= value <= maximum:
            raise self.failure()
        return value

    def object(self, value, keys):
        if type(value) is not dict or set(value) != keys:
            raise self.failure()

    def identity(self, value):
        if type(value) is not str or _HEX.fullmatch(value) is None:
            raise self.failure()
        return value

    def _reference_shape(self, value):
        self.object(value, _REFERENCE_KEYS)
        if value["provider"] != self.provider:
            raise self.failure()

    def validate_reference(self, value):
        """Validate an opaque claim without rebinding its numeric native ID."""
        self._reference_shape(value)
        try:
            WindowReference.from_dict(value)
        except (ValueError, TypeError) as exc:
            raise self.failure() from exc
        return value

    def validate_window(self, value):
        self.object(value, _WINDOW_KEYS)
        self._reference_shape(value["reference"])
        self.object(value["rect"], {"left", "top", "width", "height"})
        try:
            return WindowInfo.from_dict(value)
        except (ValueError, TypeError, UnicodeError) as exc:
            raise self.failure() from exc

    def _frame_shape(self, value):
        self.object(value, _FRAME_KEYS)
        self.object(value["window"], _WINDOW_KEYS)
        self._reference_shape(value["window"]["reference"])
        self.object(value["window"]["rect"], {"left", "top", "width", "height"})

    def validate_frame(self, value, pixels):
        self._frame_shape(value)
        try:
            return WindowFrame.from_payload(value, pixels)
        except (ValueError, TypeError) as exc:
            raise self.failure() from exc

    def validate_shared_frame(self, value, byte_count):
        """Check the native BGRA layout on both sides before interpreting the shared block."""
        self._frame_shape(value)
        try:
            return validate_frame_metadata(value, byte_count)
        except (ValueError, TypeError) as exc:
            raise self.failure() from exc

    def capture_arguments(self):
        return _ARGUMENTS["capture"] | ({_FRAME_WAIT_ARGUMENT} if self.frame_wait else set())

    def unique_object(self, pairs):
        value = {}
        for key, item in pairs:
            if key in value:
                raise self.failure("bad_command")
            value[key] = item
        return value

    def bad_constant(self, _value):
        raise self.failure("bad_command")

    def command(self, raw):
        if (not isinstance(raw, bytes) or len(raw) > MAX_WINDOW_COMMAND_BYTES
                or not raw.endswith(b"\n")):
            raise self.failure("bad_command")
        try:
            value = json.loads(raw, object_pairs_hook=self.unique_object,
                               parse_constant=self.bad_constant)
            if type(value) is not dict:
                raise self.failure()
            operation = value.get("op")
            if type(operation) is not str or operation not in _ARGUMENTS:
                raise self.failure()
            self.object(value, BASE_COMMAND_KEYS | (
                self.capture_arguments() if operation == "capture" else _ARGUMENTS[operation]))
            self.integer(value["request_id"], 1)
            self.identity(value["generation"])
            if operation in {"enumerate", "foreground"}:
                excluded = value["exclude_process_id"]
                if excluded is not None:
                    self.integer(excluded, 0, (1 << 32) - 1)
            if operation in {"resolve", "capture"}:
                self.validate_reference(value["reference"])
            if operation == "capture" and type(value["cursor_capture"]) is not bool:
                raise self.failure()
            if operation == "capture":
                self.integer(value["after_ns"], 0)
                if self.frame_wait:
                    self.integer(value[_FRAME_WAIT_ARGUMENT], 0, MAX_FRAME_WAIT_MS)
            return value
        except (ValueError, TypeError, KeyError, UnicodeError, RecursionError) as exc:
            raise self.failure("bad_command") from exc

    def safe_error(self, exc):
        code = getattr(exc, "code", "")
        return code if type(code) is str and code in self.error_codes else self.code("native_failed")


X11_PROTOCOL = WindowWorkerProtocol(
    "x11",
    pending_codes=frozenset({"x11_frame_pending", "x11_frame_generation_changed", "x11_frame_not_newer"}),
    target_codes=frozenset({"x11_reference_invalid", "x11_reference_stale", "x11_window_unavailable"}),
    backend_request_codes=frozenset({
        "x11_cursor_unavailable", "x11_frame_budget_exceeded", "x11_pixel_format_unsupported",
        "x11_pixel_buffer_invalid", "x11_cursor_image_invalid", "x11_property_invalid",
        "x11_window_list_unavailable", "x11_window_limit_exceeded", "x11_window_hierarchy_unsupported",
    }),
    backend_terminal_codes=frozenset({
        "x11_worker_required", "x11_worker_thread_required", "x11_native_library_missing",
        "x11_display_unavailable", "x11_composite_unavailable", "x11_damage_unavailable",
        "x11_connection_closed",
    }),
    shared_frames=True,
    frame_wait=True,
)

WIN32_PROTOCOL = WindowWorkerProtocol(
    "win32",
    pending_codes=frozenset({
        "win32_frame_pending", "win32_frame_generation_changed", "win32_geometry_unavailable",
        "win32_frame_not_newer", "win32_frame_incomplete",
    }),
    target_codes=frozenset({
        "win32_reference_invalid", "win32_reference_stale", "win32_window_unavailable",
    }),
    backend_request_codes=frozenset({
        "win32_cursor_unavailable", "win32_frame_budget_exceeded", "win32_pixel_format_unsupported",
        "win32_pixel_buffer_invalid", "win32_timestamp_invalid", "win32_claim_limit_exceeded",
        "win32_window_limit_exceeded",
    }),
    backend_terminal_codes=frozenset({
        "win32_worker_required", "win32_worker_thread_required", "win32_native_library_missing",
        "win32_wgc_unavailable", "win32_com_unavailable", "win32_d3d_unavailable", "win32_d3d_driver_invalid",
        "win32_window_list_unavailable", "win32_connection_closed",
    }),
    shared_frames=True,
    frame_wait=True,
)
