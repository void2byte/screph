"""Bounded, cancellable execution of an explicit window-message request."""

import math
import threading
import time

from .input_contract import (
    CHAR_COMMANDS,
    KEY_COMMANDS,
    InputFailure,
    InputOutcome,
    InputRequest,
    InputStatus,
)

WM_CHAR, WM_KEYDOWN, WM_KEYUP = 0x102, 0x100, 0x101
WM_MOUSEMOVE, WM_LBUTTONDOWN, WM_LBUTTONUP = 0x200, 0x201, 0x202
_EXECUTION_LOCK = threading.Lock()
MAX_TEXT_UNITS = 20_000


def text_units(text):
    if (
        not isinstance(text, str)
        or not text
        or "\0" in text
        or len(text) > MAX_TEXT_UNITS
    ):
        raise InputFailure(InputStatus.UNSUPPORTED)
    try:
        encoded = text.replace("\r\n", "\r").replace("\n", "\r").encode("utf-16-le")
    except UnicodeEncodeError as exc:
        raise InputFailure(InputStatus.UNSUPPORTED) from exc
    if len(encoded) // 2 > MAX_TEXT_UNITS:
        raise InputFailure(InputStatus.UNSUPPORTED)
    return tuple(
        int.from_bytes(encoded[i : i + 2], "little") for i in range(0, len(encoded), 2)
    )


def validate_request(request):
    if not isinstance(request, InputRequest) or type(request.with_focus) is not bool:
        raise InputFailure(InputStatus.UNSUPPORTED)
    if request.kind == "text":
        text_units(request.value)
    elif request.kind == "command":
        if not isinstance(request.value, str) or request.value not in (
            *CHAR_COMMANDS,
            *KEY_COMMANDS,
        ):
            raise InputFailure(InputStatus.UNSUPPORTED)
    elif request.kind == "click":
        if (
            not isinstance(request.value, tuple)
            or len(request.value) != 2
            or any(
                type(value) is not int or not 0 <= value <= 32767
                for value in request.value
            )
        ):
            raise InputFailure(InputStatus.UNSUPPORTED)
    else:
        raise InputFailure(InputStatus.UNSUPPORTED)


class InputExecutor:
    def __init__(self, native, logger):
        self.native, self.logger = native, logger

    def execute(self, request, cancel):
        if not _EXECUTION_LOCK.acquire(blocking=False):
            return InputOutcome(InputStatus.BUSY)
        try:
            return _Operation(self.native, request, cancel, self.logger).run()
        finally:
            _EXECUTION_LOCK.release()


class _Operation:
    def __init__(self, native, request, cancel, logger):
        self.native, self.request, self.cancel, self.logger = (
            native,
            request,
            cancel,
            logger,
        )
        self.deadline = time.monotonic() + request.options.operation_timeout_s
        self.delivered = self.attempted = 0
        self.cleanup_failed = False
        self.target = request.target

    def check(self, *, focus=True):
        if self.cancel.is_set():
            raise InputFailure(InputStatus.CANCELLED)
        if time.monotonic() >= self.deadline:
            raise InputFailure(InputStatus.TIMED_OUT)
        self.native.check_target(self.target)
        if focus and self.request.with_focus and not self.native.has_focus(self.target):
            raise InputFailure(InputStatus.FOCUS_LOST)

    def wait(self, seconds):
        self.check()
        self.cancel.wait(min(seconds, max(0, self.deadline - time.monotonic())))
        self.check()

    def send(self, message, wparam, lparam=1):
        self.check()
        remaining = max(1, math.ceil((self.deadline - time.monotonic()) * 1000))
        self.attempted += 1
        self.native.send(
            self.target,
            message,
            wparam,
            lparam,
            min(self.request.options.message_timeout_ms, remaining),
        )
        self.delivered += 1

    def release(self, message, wparam, lparam):
        # A down that timed out may have been delivered. Cancellation/focus loss
        # must still release the original target, but never a reused window.
        try:
            self.native.check_target(self.target)
            self.attempted += 1
            self.native.send(
                self.target,
                message,
                wparam,
                lparam,
                self.request.options.message_timeout_ms,
            )
            self.delivered += 1
        except Exception:
            self.cleanup_failed = True
            self.logger.warning("window_input.release_unconfirmed")

    def run(self):
        status, error = InputStatus.DISPATCHED, 0
        try:
            validate_request(self.request)
            self.check(focus=False)
            if self.request.with_focus and not self.native.has_focus(self.target):
                if not self.native.activate(self.target):
                    raise InputFailure(InputStatus.FOCUS_LOST)
            self.check()
            kind, value = self.request.kind, self.request.value
            if kind == "text" or kind == "command" and value in CHAR_COMMANDS:
                if not self.native.is_unicode(self.target):
                    raise InputFailure(InputStatus.UNSUPPORTED)
                units = text_units(value) if kind == "text" else (CHAR_COMMANDS[value],)
                for index, unit in enumerate(units):
                    self.send(WM_CHAR, unit)
                    if index + 1 < len(units) and not 0xD800 <= unit <= 0xDBFF:
                        self.wait(self.request.options.char_delay_ms / 1000)
            elif kind == "command":
                key = KEY_COMMANDS[value]
                down = self.native.key_lparam(self.target, key)
                up = self.native.key_lparam(self.target, key, released=True)
                self.check()
                before = self.attempted
                try:
                    self.send(WM_KEYDOWN, key, down)
                finally:
                    if self.attempted > before:
                        self.release(WM_KEYUP, key, up)
            else:
                x, y = value
                width, height = self.native.client_size(self.target)
                if x >= width or y >= height:
                    raise InputFailure(InputStatus.UNSUPPORTED)
                position = (y << 16) | x
                self.send(WM_MOUSEMOVE, 0, position)
                self.check()
                before = self.attempted
                try:
                    self.send(WM_LBUTTONDOWN, 1, position)
                    self.wait(self.request.options.click_duration_ms / 1000)
                finally:
                    if self.attempted > before:
                        self.release(WM_LBUTTONUP, 0, position)
        except InputFailure as exc:
            status, error = exc.status, exc.error_code
        except Exception:
            self.logger.error("window_input.execution_failed")
            status = InputStatus.FAILED
        if self.cleanup_failed and status == InputStatus.DISPATCHED:
            status = InputStatus.FAILED
        return InputOutcome(
            status, self.delivered, self.attempted, error, self.cleanup_failed
        )
