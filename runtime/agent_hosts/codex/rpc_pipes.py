"""Bounded nonblocking stdio without buffered file locks or pipe write stalls.

This object owns I/O, not process containment. The process owner must stop the
reader and writer before closing their descriptors.
"""
from __future__ import annotations

import os
import select
import time

from .errors import CodexCancelledError, CodexError, CodexTimeoutError


MAX_FRAME_BYTES = 8 * 1024 * 1024
IO_INTERVAL = .05


class _NonblockingRpcPipes:
    def __init__(self, process):
        if process.stdin is None or process.stdout is None:
            raise OSError("Codex stdio pipes are unavailable")
        self.stdin_fd = process.stdin.fileno()
        self.stdout_fd = process.stdout.fileno()
        os.set_blocking(self.stdin_fd, False)
        os.set_blocking(self.stdout_fd, False)

    def frames(self, stopped, has_exited):
        """Yield whole frames with one bounded buffer and interruptible reads."""
        buffer = bytearray()
        exit_observed = False
        while not stopped.is_set():
            try:
                chunk = os.read(self.stdout_fd, min(65536, MAX_FRAME_BYTES + 1 - len(buffer)))
            except (BlockingIOError, InterruptedError):
                if exit_observed:
                    return
                if not self._wait(self.stdout_fd, reading=True, timeout=IO_INTERVAL, stopped=stopped):
                    # Final bytes may have arrived during a polling wait just
                    # before the leader exited. Drain them before honoring exit.
                    exit_observed = has_exited()
                continue
            if not chunk:
                if buffer:
                    raise ValueError("truncated frame")
                return
            buffer.extend(chunk)
            while True:
                end = buffer.find(b"\n")
                if end < 0:
                    if len(buffer) >= MAX_FRAME_BYTES:
                        raise ValueError("oversized frame")
                    break
                end += 1
                if end > MAX_FRAME_BYTES:
                    raise ValueError("oversized frame")
                frame = bytes(buffer[:end])
                del buffer[:end]
                yield frame

    def send(self, encoded, *, deadline, cancelled, stopped):
        """Partial writes share the request deadline and retain dispatch truth."""
        pending = memoryview(encoded)
        sent = 0
        while sent < len(pending):
            try:
                cancellation_requested = cancelled is not None and cancelled()
            except Exception as exc:
                raise CodexError("Codex cancellation check failed.", code="cancelled", dispatched=sent > 0) from exc
            if cancellation_requested:
                error = CodexCancelledError()
                error.dispatched = sent > 0
                raise error
            if stopped.is_set():
                raise CodexError("Codex disconnected.", code="runtime_disconnected", dispatched=sent > 0)
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                error = CodexTimeoutError("Codex request could not be sent before its deadline")
                error.dispatched = sent > 0
                raise error
            try:
                count = os.write(self.stdin_fd, pending[sent:])
            except (BlockingIOError, InterruptedError):
                count = 0
            except OSError as exc:
                raise CodexError("Codex disconnected.", code="runtime_disconnected", dispatched=sent > 0) from exc
            if count < 0:
                raise CodexError("Codex disconnected.", code="runtime_disconnected", dispatched=sent > 0)
            if count == 0:
                # Windows byte pipes may make no progress when their buffer is
                # full. A zero count is not EOF and never proves dispatch.
                try:
                    self._wait(self.stdin_fd, reading=False, timeout=min(IO_INTERVAL, remaining), stopped=stopped)
                except (OSError, ValueError) as exc:
                    raise CodexError("Codex disconnected.", code="runtime_disconnected", dispatched=sent > 0) from exc
                continue
            sent += count


class LinuxRpcPipes(_NonblockingRpcPipes):
    def _wait(self, fd, *, reading, timeout, stopped):
        readable, writable, _ = select.select([fd] if reading else [], [] if reading else [fd], [], timeout)
        return bool(readable or writable)


class WindowsRpcPipes(_NonblockingRpcPipes):
    """Python 3.12 Windows pipe descriptors support immediate nonblocking I/O.

    ``select`` cannot wait on these handles. Poll the nonblocking descriptors
    with an interruptible, bounded wait; no background writer owns the bytes.
    """

    def _wait(self, fd, *, reading, timeout, stopped):
        # Several RPC round trips may share one short cleanup deadline. Keep
        # polling latency well below the general cancellation/readiness bound.
        stopped.wait(min(timeout, .005))
        return False
