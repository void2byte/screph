"""Windows Graphics Capture lifecycle for exact native monitor targets."""

from __future__ import annotations

import importlib
import math
import sys
import threading
import time
from types import ModuleType
from typing import Callable

from .contracts import (
    CaptureBackendError,
    CaptureBackendUnavailableError,
    CaptureCapabilities,
    CaptureTargetUnavailableError,
    FramePacket,
)
from screph_process.messages import translate


class WgcCaptureSession:
    """Own one free-threaded Windows Graphics Capture session."""

    capabilities = CaptureCapabilities(
        backend_name="windows-capture",
        supports_monitors=True,
        supports_windows=False,
        supports_occluded_windows=False,
        supports_cursor_toggle=True,
    )

    def __init__(
        self,
        *,
        module_loader: Callable[[], ModuleType] | None = None,
        cursor_capture: bool = True,
        draw_border: bool = False,
        minimum_update_interval_ms: int | None = None,
        stop_timeout_seconds: float = 2.0,
    ):
        if not math.isfinite(stop_timeout_seconds) or stop_timeout_seconds <= 0:
            raise ValueError("WGC stop timeout must be finite and positive")
        self._module_loader = module_loader
        self._cursor_capture = cursor_capture
        self._draw_border = draw_border
        self._minimum_update_interval_ms = minimum_update_interval_ms
        self._lock = threading.Lock()
        self._lifecycle_lock = threading.RLock()
        self._stop_timeout_seconds = stop_timeout_seconds
        self._stop_worker: threading.Thread | None = None
        self._stop_error: str | None = None
        self._frame_ready = threading.Event()
        self._capture = None
        self._control = None
        self._target: tuple[str, int] | None = None
        self._latest_frame: FramePacket | None = None
        self._closed = False
        self._callback_error: str | None = None
        self._sequence = 0
        self._generation = 0

    def _load_module(self) -> ModuleType:
        try:
            if self._module_loader is not None:
                return self._module_loader()
            return importlib.import_module("windows_capture")
        except ImportError as exc:
            raise CaptureBackendUnavailableError(
                translate(
                    "CaptureMessages",
                    "Backend Windows Graphics Capture не установлен. Установите "
                    "windows-capture==2.0.0.",
                )
            ) from exc

    def ensure_available(self) -> None:
        self._load_module()

    def configure(self, *, cursor_capture: bool, draw_border: bool) -> None:
        """Apply session options, restarting only when an active option changes."""
        with self._lifecycle_lock:
            self._configure_locked(cursor_capture=cursor_capture, draw_border=draw_border)

    def _configure_locked(self, *, cursor_capture: bool, draw_border: bool) -> None:
        normalized_cursor = bool(cursor_capture)
        normalized_border = bool(draw_border)
        if (
            normalized_cursor == self._cursor_capture
            and normalized_border == self._draw_border
        ):
            return
        if self._control is not None:
            self.stop()
        self._cursor_capture = normalized_cursor
        self._draw_border = normalized_border

    def start_monitor(self, monitor_index: int) -> None:
        """Start the one-based native EnumDisplayMonitors index, not a UI index."""
        with self._lifecycle_lock:
            self._start_locked(monitor_index)

    def _start_locked(self, identifier: int) -> None:
        kind = "monitor"
        if identifier <= 0:
            raise CaptureTargetUnavailableError(translate(
                "CaptureMessages",
                "Некорректная цель WGC: {kind}={identifier}",
            ).format(kind=kind, identifier=identifier))
        target = (kind, int(identifier))
        if self._target == target and self._control is not None and not self._closed:
            return

        self.stop()
        module = self._load_module()
        # windows-capture leaves an option untouched when passed None.
        build = sys.getwindowsversion().build if sys.platform == "win32" else None
        draw_border = self._draw_border if build is None or build >= 20348 else None
        minimum_interval = self._minimum_update_interval_ms if build is None or build >= 26100 else None
        try:
            capture = module.WindowsCapture(
                cursor_capture=self._cursor_capture,
                draw_border=draw_border,
                minimum_update_interval=minimum_interval,
                monitor_index=identifier,
            )
        except Exception as exc:
            raise CaptureBackendError(
                translate(
                    "CaptureMessages",
                    "Не удалось создать WGC-сессию для {kind}={identifier}: {exc}",
                ).format(kind=kind, identifier=identifier, exc=exc)
            ) from exc

        self._target = target
        self._capture = capture
        with self._lock:
            self._generation += 1
            generation = self._generation
            self._closed = False
            self._callback_error = None
            self._latest_frame = None
            self._frame_ready.clear()

        @capture.event
        def on_frame_arrived(frame, _capture_control):
            try:
                with self._lock:
                    if generation != self._generation:
                        return
                # windows-capture 2.0.0 passes WGC SystemRelativeTime.Duration
                # unchanged. Preserve the compositor's QPC time, in 100 ns units.
                from .win32_capture_native import native_timestamp_ns
                captured_at_ns = native_timestamp_ns(getattr(frame, "timespan", None))
                pixels = frame.frame_buffer.tobytes(order="C")
                width = int(frame.width)
                height = int(frame.height)
                with self._lock:
                    if generation != self._generation:
                        return
                    self._sequence += 1
                    self._latest_frame = FramePacket(
                        sequence=self._sequence,
                        captured_at_ns=captured_at_ns,
                        width=width,
                        height=height,
                        stride=width * 4,
                        pixels=pixels,
                        source_kind=kind,
                        source_id=f"monitor-index:{identifier}",
                    )
                    self._callback_error = None
                    self._frame_ready.set()
            except Exception as exc:
                with self._lock:
                    if generation == self._generation:
                        self._callback_error = str(exc)
                        self._frame_ready.set()

        @capture.event
        def on_closed():
            with self._lock:
                if generation == self._generation:
                    self._closed = True
                    self._frame_ready.set()

        try:
            self._control = capture.start_free_threaded()
        except Exception as exc:
            self.stop()
            raise CaptureBackendError(
                translate(
                    "CaptureMessages",
                    "Не удалось запустить WGC-сессию для {kind}={identifier}: {exc}",
                ).format(kind=kind, identifier=identifier, exc=exc)
            ) from exc

    def latest_frame(self) -> FramePacket | None:
        with self._lock:
            callback_error = self._callback_error
            closed = self._closed
            frame = self._latest_frame
        if callback_error:
            raise CaptureBackendError(
                translate(
                    "CaptureMessages",
                    "Ошибка обработки кадра Windows Graphics Capture: {callback_error}",
                ).format(callback_error=callback_error)
            )
        if closed:
            raise CaptureTargetUnavailableError(
                translate(
                    "CaptureMessages",
                    "WGC-сессия для {target} закрыта",
                ).format(target=self._target)
            )
        return frame

    def wait_for_frame(self, timeout_ms: int) -> FramePacket | None:
        """Wait briefly for the first frame of a newly started session."""

        self._frame_ready.wait(max(0, timeout_ms) / 1000)
        return self.latest_frame()

    def get_diagnostics(self) -> dict:
        with self._lock:
            frame = self._latest_frame
            closed = self._closed
            callback_error = self._callback_error
            stop_worker = self._stop_worker
            stop_error = self._stop_error
        if stop_worker is not None and stop_worker.is_alive():
            state = "stopping"
        elif stop_error:
            state = "stop_failed"
        elif self._control is None:
            state = "stopped"
        elif callback_error:
            state = "error"
        elif closed:
            state = "closed"
        else:
            state = "running"
        frame_age_ms = None
        if frame is not None:
            # The frame time is QPC. On Windows before Python 3.13 monotonic_ns is
            # another clock; perf_counter_ns is always QPC.
            frame_age_ms = max(
                0,
                (time.perf_counter_ns() - frame.captured_at_ns) // 1_000_000,
            )
        return {
            "backend": self.capabilities.backend_name,
            "state": state,
            "target": self._target,
            "cursor_capture": self._cursor_capture,
            "draw_border": self._draw_border,
            "latest_sequence": frame.sequence if frame is not None else 0,
            "latest_frame_age_ms": frame_age_ms,
            "callback_error": callback_error or "",
            "stop_error": stop_error or "",
        }

    def stop(self) -> None:
        with self._lifecycle_lock:
            self._stop_locked()

    def _stop_locked(self) -> None:
        with self._lock:
            self._generation += 1
            self._latest_frame = None
            self._closed = True
            self._callback_error = None
            self._frame_ready.set()
        control = self._control
        if control is not None:
            if self._stop_worker is None:
                with self._lock:
                    self._stop_error = None

                def stop_native():
                    try:
                        control.stop()
                        control.wait()
                    except Exception as exc:
                        with self._lock:
                            self._stop_error = str(exc) or type(exc).__name__

                worker = threading.Thread(
                    target=stop_native, name="screph-wgc-stop", daemon=True,
                )
                self._stop_worker = worker
                try:
                    worker.start()
                except BaseException:
                    self._stop_worker = None
                    raise
            worker = self._stop_worker
            worker.join(self._stop_timeout_seconds)
            if worker.is_alive():
                raise CaptureBackendError(
                    translate(
                        "CaptureMessages",
                        "WGC-сессия не завершилась за отведённое время; повторный запуск "
                        "заблокирован до её остановки.",
                    )
                )
            self._stop_worker = None
            if self._stop_error:
                raise CaptureBackendError(
                    translate(
                        "CaptureMessages",
                        "Не удалось остановить WGC-сессию: {stop_error}",
                    ).format(stop_error=self._stop_error)
                )
        # Release ownership only after the native stop/join has completed.
        self._control = None
        self._capture = None
        self._target = None
