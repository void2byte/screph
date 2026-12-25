"""Physical desktop regions composed from bounded Windows Graphics Capture slots."""

from __future__ import annotations

import threading
import time
from dataclasses import dataclass
from typing import Callable

import numpy as np

from .contracts import (
    CaptureBackendError, CaptureCancelledError, CaptureCapabilities,
    CaptureFrameTimeoutError, CaptureTarget, CaptureTargetUnavailableError,
    FramePacket, PhysicalRect,
)
from .wgc_backend import WgcCaptureSession
from .win32_targets import MonitorInfo, enumerate_monitors
from screph_process.messages import translate


@dataclass(frozen=True)
class _MonitorSession:
    monitor: MonitorInfo
    session: WgcCaptureSession
    intersection: PhysicalRect


def _intersection(a: PhysicalRect, b: PhysicalRect) -> PhysicalRect | None:
    left, top = max(a.left, b.left), max(a.top, b.top)
    right = min(a.left + a.width, b.left + b.width)
    bottom = min(a.top + a.height, b.top + b.height)
    return PhysicalRect(left, top, right - left, bottom - top) if right > left and bottom > top else None


class WgcDesktopCaptureBackend:
    """Own native sessions on the caller's capture thread; never access Qt.

    Each native callback owns one immutable latest frame. Region composition is
    cached until a monitor changes, and uses physical offsets even across DPI
    boundaries and negative virtual-desktop coordinates.
    """

    capabilities = CaptureCapabilities(
        backend_name="windows-capture-desktop",
        supports_regions=True, supports_monitors=True,
    )

    def __init__(
        self, *, target_fps: int = 60, cancel_event: threading.Event | None = None,
        session_factory: Callable = WgcCaptureSession,
        monitor_provider: Callable[[], list[MonitorInfo]] | None = None,
        first_frame_timeout_ms: int = 2500,
    ) -> None:
        if first_frame_timeout_ms <= 0:
            raise ValueError("First-frame timeout must be positive")
        self._fps = max(1, int(target_fps))
        self._cancel = cancel_event if cancel_event is not None else threading.Event()
        self._session_factory = session_factory
        self._monitors = monitor_provider or (lambda: enumerate_monitors(native_order=True))
        self._first_frame_timeout_ms = first_frame_timeout_ms
        self._sessions: list[_MonitorSession] = []
        self._topology: tuple[MonitorInfo, ...] = ()
        self._next_topology_check = 0.0
        self._target: CaptureTarget | None = None
        self._packet: FramePacket | None = None
        self._frame_versions: tuple = ()
        self._sequence = 0
        self._oldest_captured_at_ns = None

    def set_target_fps(self, target_fps: int) -> None:
        fps = max(1, int(target_fps))
        if fps != self._fps:
            self.close()
            self._fps = fps

    def _check_cancelled(self) -> None:
        if self._cancel.is_set():
            raise CaptureCancelledError(translate("CaptureMessages", "Захват экрана отменён"))

    def prepare_rect(self, rect: PhysicalRect, *, source_kind="region", source_id="") -> None:
        self._check_cancelled()
        if source_kind not in {"region", "monitor"}:
            raise CaptureTargetUnavailableError(translate(
                "CaptureMessages",
                "WGC desktop не поддерживает {source_kind!r}",
            ).format(source_kind=source_kind))
        target = CaptureTarget(kind=source_kind, rect=rect, source_id=source_id)
        if self._target == target:
            return
        self.close()
        topology = tuple(self._monitors())
        selected = []
        for index, monitor in enumerate(topology, start=1):
            if source_kind == "monitor" and monitor.device_name.casefold() != source_id.casefold():
                continue
            intersection = _intersection(rect, monitor.rect)
            if intersection is None:
                continue
            if source_kind == "monitor" and monitor.rect != rect:
                raise CaptureTargetUnavailableError(translate(
                    "CaptureMessages",
                    "Геометрия выбранного монитора изменилась",
                ))
            selected.append((index, monitor, intersection))
        if not selected:
            raise CaptureTargetUnavailableError(translate(
                "CaptureMessages",
                "Выбранная область или монитор недоступны для захвата",
            ))

        self._topology = topology
        try:
            # Indexes refer to the original native enumeration, not the selected
            # subset, primary-first UI order, or the DISPLAY device-name suffix.
            for index, monitor, intersection in selected:
                self._check_cancelled()
                session = self._session_factory(
                    minimum_update_interval_ms=max(1, 1000 // self._fps),
                )
                self._sessions.append(_MonitorSession(monitor, session, intersection))
                session.start_monitor(index)
            self._target = target
            self._validate_topology()
            deadline = time.monotonic() + self._first_frame_timeout_ms / 1000
            while True:
                self._check_cancelled()
                if self._compose() is not None:
                    return
                if time.monotonic() >= deadline:
                    raise CaptureFrameTimeoutError(
                        translate(
                            "CaptureMessages",
                            "Windows Graphics Capture не получил первый кадр за "
                            "{first_frame_timeout_ms} мс",
                        ).format(first_frame_timeout_ms=self._first_frame_timeout_ms)
                    )
                self._cancel.wait(0.01)
        except BaseException:
            # Retain any session whose native teardown fails for an owner retry.
            self.close()
            raise

    def _validate_topology(self) -> None:
        if tuple(self._monitors()) != self._topology:
            raise CaptureTargetUnavailableError(
                translate(
                    "CaptureMessages",
                    "Конфигурация мониторов изменилась. Выберите область захвата заново.",
                )
            )
        self._next_topology_check = time.monotonic() + 0.5

    def latest_frame(self) -> FramePacket:
        self._check_cancelled()
        if self._target is None:
            raise CaptureBackendError(translate(
                "CaptureMessages",
                "WGC desktop session не подготовлена",
            ))
        if time.monotonic() >= self._next_topology_check:
            self._validate_topology()
        packet = self._compose()
        if packet is None:
            raise CaptureBackendError(translate(
                "CaptureMessages",
                "Подготовленная WGC-сессия потеряла кадр",
            ))
        return packet

    def _compose(self) -> FramePacket | None:
        packets = [item.session.latest_frame() for item in self._sessions]
        if any(packet is None for packet in packets):
            return None
        versions = tuple((packet.sequence, packet.captured_at_ns) for packet in packets)
        if versions == self._frame_versions and self._packet is not None:
            return self._packet
        rect = self._target.rect
        pixels = np.zeros((rect.height, rect.width, 4), dtype=np.uint8)
        pixels[:, :, 3] = 255
        for item, packet in zip(self._sessions, packets):
            monitor, intersection = item.monitor, item.intersection
            if (packet.width, packet.height) != (monitor.rect.width, monitor.rect.height):
                raise CaptureTargetUnavailableError(
                    translate(
                        "CaptureMessages",
                        "Размер кадра WGC {width}×{height} не совпадает с физической "
                        "геометрией {device_name} {width2}×{height2}",
                    ).format(
                        width=packet.width,
                        height=packet.height,
                        device_name=monitor.device_name,
                        width2=monitor.rect.width,
                        height2=monitor.rect.height,
                    )
                )
            data = np.frombuffer(packet.pixels, dtype=np.uint8).reshape(packet.height, packet.stride)
            data = data[:, :packet.width * 4].reshape(packet.height, packet.width, 4)
            sx, sy = intersection.left - monitor.rect.left, intersection.top - monitor.rect.top
            dx, dy = intersection.left - rect.left, intersection.top - rect.top
            width, height = intersection.width, intersection.height
            pixels[dy:dy + height, dx:dx + width] = data[sy:sy + height, sx:sx + width]
        # A composed desktop is opaque. WGC may leave transparent pixels where
        # capture-excluded windows were present; keep their RGB mask, not alpha
        # that makes Canvas and strip-alpha storage display different results.
        pixels[:, :, 3] = 255
        self._sequence += 1
        self._oldest_captured_at_ns = min(packet.captured_at_ns for packet in packets)
        self._packet = FramePacket(
            sequence=self._sequence,
            captured_at_ns=max(packet.captured_at_ns for packet in packets),
            width=rect.width, height=rect.height, stride=rect.width * 4,
            pixels=pixels.tobytes(), source_kind=self._target.kind,
            source_id=self._target.source_id or f"{rect.left},{rect.top},{rect.width},{rect.height}",
        )
        self._frame_versions = versions
        return self._packet

    def capture_rect(self, rect: PhysicalRect, *, source_kind="region", source_id="") -> FramePacket:
        self.prepare_rect(rect, source_kind=source_kind, source_id=source_id)
        return self.latest_frame()

    def capture(self, target: CaptureTarget) -> FramePacket:
        if target.rect is None:
            raise CaptureTargetUnavailableError(translate(
                "CaptureMessages",
                "Не задан физический прямоугольник захвата",
            ))
        return self.capture_rect(target.rect, source_kind=target.kind, source_id=target.source_id)

    def close(self) -> None:
        self._target = None
        self._oldest_captured_at_ns = None
        self._packet = None
        self._frame_versions = ()
        pending, errors = [], []
        for item in self._sessions:
            try:
                item.session.stop()
            except Exception as exc:
                pending.append(item)
                errors.append(str(exc))
        self._sessions = pending
        if errors:
            raise CaptureBackendError("; ".join(errors))

    def get_diagnostics(self) -> dict:
        return {
            "backend": self.capabilities.backend_name,
            "state": "running" if self._target is not None else "stopped",
            "target_fps": self._fps,
            "latest_sequence": self._sequence,
            "oldest_captured_at_ns": self._oldest_captured_at_ns,
            "monitors": [
                {"device_name": item.monitor.device_name, **item.session.get_diagnostics()}
                for item in self._sessions
            ],
        }
