"""DXcam backend for monitor and multi-output desktop-region capture."""

from __future__ import annotations

import importlib
import logging
import threading
import time
from dataclasses import dataclass
from types import ModuleType
from typing import Callable

import numpy as np

from .contracts import (
    CaptureBackendError,
    CaptureBackendUnavailableError,
    CaptureCancelledError,
    CaptureCapabilities,
    CaptureFramePendingError,
    CaptureFrameTimeoutError,
    CaptureTarget,
    CaptureTargetUnavailableError,
    FramePacket,
    PhysicalRect,
)
from .win32_targets import enumerate_monitors
from .dxcam_resources import create_camera, release_claim, reload_factory
from screph_process.messages import translate

logger = logging.getLogger(__name__)


@dataclass(frozen=True, slots=True)
class DxcamOutputDescriptor:
    """DXGI output identity and physical virtual-desktop geometry."""

    device_idx: int
    output_idx: int
    device_name: str
    rect: PhysicalRect
    rotation_angle: int


@dataclass(slots=True)
class _ActiveOutput:
    descriptor: DxcamOutputDescriptor
    intersection: PhysicalRect
    local_region: tuple[int, int, int, int]
    camera: object
    claim: tuple[object, int, int]
    last_frame_time: float | None = None
    unavailable_since_ns: int | None = None
    release_failed: bool = False


class DxcamDesktopCaptureBackend:
    """Capture physical desktop regions through one DXcam worker per output."""

    capabilities = CaptureCapabilities(
        backend_name="dxcam-dxgi",
        supports_regions=True,
        supports_monitors=True,
        supports_cursor_toggle=False,
    )

    def __init__(
        self,
        *,
        module_loader: Callable[[], ModuleType] | None = None,
        topology_provider: Callable[[], object] | None = None,
        target_fps: int = 60,
        first_frame_timeout_ms: int = 1500,
        topology_check_interval_ms: int = 1000,
        clock_ns: Callable[[], int] = time.monotonic_ns,
        cancel_event: threading.Event | None = None,
    ):
        self._module_loader = module_loader
        self._topology_provider = topology_provider
        self._module: ModuleType | None = None
        self._target_fps = max(1, int(target_fps))
        self._first_frame_timeout_ms = max(1, int(first_frame_timeout_ms))
        self._topology_check_interval_ns = (
            max(0, int(topology_check_interval_ms)) * 1_000_000
        )
        self._clock_ns = clock_ns
        self._cancel_event = cancel_event or threading.Event()
        self._lease_owner = object()
        self._frame_pending_count = 0
        self._active_outputs: list[_ActiveOutput] = []
        self._pending_release_outputs: list[_ActiveOutput] = []
        self._target_rect: PhysicalRect | None = None
        self._source_kind = "region"
        self._source_id = ""
        self._topology_signature: object | None = None
        self._next_topology_check_ns = 0
        self._topology_restart_count = 0
        self._last_topology_change_ns = 0
        self._last_topology_error = ""
        self._sequence = 0
        self._last_capture_ns = 0
        self._last_source_frame_age_ms: float | None = None
        self._last_output_skew_ms: float | None = None
        self._last_capture_duration_ms: float | None = None
        self._last_read_duration_ms: float | None = None
        self._last_compose_duration_ms: float | None = None
        self._frames_read = 0
        self._reused_output_frames = 0
        self._estimated_dropped_frames = 0
        self._consumer_duplicate_frames = 0
        self._last_composite_signature: tuple[float | None, ...] | None = None
        self._uncovered_pixels = 0

    def _load_module(self) -> ModuleType:
        if self._module is not None:
            return self._module
        try:
            module = (
                self._module_loader()
                if self._module_loader is not None
                else importlib.import_module("dxcam")
            )
        except ImportError as exc:
            raise CaptureBackendUnavailableError(
                translate(
                    "CaptureMessages",
                    "Backend DXcam не установлен. Установите dxcam==0.3.0.",
                )
            ) from exc

        if not callable(getattr(module, "create", None)) or not callable(
            getattr(module, "DXFactory", None)
        ):
            raise CaptureBackendUnavailableError(
                translate(
                    "CaptureMessages",
                    "Установленный DXcam несовместим: отсутствует API create/DXFactory.",
                )
            )
        self._module = module
        return module

    def ensure_available(self) -> None:
        self._load_module()
        self.enumerate_outputs()

    def set_target_fps(self, target_fps: int) -> None:
        """Apply worker pacing, restarting active output sessions when needed."""

        normalized_fps = max(1, int(target_fps))
        if normalized_fps == self._target_fps:
            return
        target_rect = self._target_rect
        source_kind = self._source_kind
        source_id = self._source_id
        if self._active_outputs:
            self.close()
        self._target_fps = normalized_fps
        if target_rect is not None:
            self.prepare_rect(
                target_rect,
                source_kind=source_kind,
                source_id=source_id,
            )

    def enumerate_outputs(self) -> list[DxcamOutputDescriptor]:
        """Return attached DXGI outputs with stable Win32 device names."""

        module = self._load_module()
        try:
            factory = module.__dict__.get("__factory")
            if factory is None:
                factory = module.DXFactory()
            factory_outputs = factory.outputs
        except Exception as exc:
            raise CaptureBackendUnavailableError(
                translate(
                    "CaptureMessages",
                    "DXcam не смог перечислить DXGI outputs: {exc}",
                ).format(exc=exc)
            ) from exc

        descriptors: list[DxcamOutputDescriptor] = []
        try:
            for device_idx, outputs in enumerate(factory_outputs):
                for output_idx, output in enumerate(outputs):
                    output.update_desc()
                    if not output.attached_to_desktop:
                        continue
                    coordinates = output.desc.DesktopCoordinates
                    descriptors.append(
                        DxcamOutputDescriptor(
                            device_idx=device_idx,
                            output_idx=output_idx,
                            device_name=str(output.devicename),
                            rect=PhysicalRect(
                                left=int(coordinates.left),
                                top=int(coordinates.top),
                                width=int(coordinates.right - coordinates.left),
                                height=int(coordinates.bottom - coordinates.top),
                            ),
                            rotation_angle=int(output.rotation_angle),
                        )
                    )
        except Exception as exc:
            raise CaptureBackendUnavailableError(
                translate(
                    "CaptureMessages",
                    "DXcam 0.3.0 изменил внутренний output descriptor; невозможно "
                    "безопасно сопоставить монитор: {exc}",
                ).format(exc=exc)
            ) from exc

        if not descriptors:
            raise CaptureTargetUnavailableError(
                translate(
                    "CaptureMessages",
                    "DXcam не обнаружил ни одного подключенного desktop output.",
                )
            )
        return descriptors

    def prepare_rect(
        self,
        rect: PhysicalRect,
        *,
        source_kind: str = "region",
        source_id: str = "",
    ) -> None:
        if self._pending_release_outputs:
            self.close()
        if source_kind not in {"region", "monitor"}:
            raise CaptureTargetUnavailableError(
                f"DXcam does not support source kind {source_kind!r}"
            )

        normalized_source_id = str(source_id or "")
        if (
            self._target_rect == rect
            and self._source_kind == source_kind
            and self._source_id == normalized_source_id
            and self._active_outputs
        ):
            return

        all_descriptors = self.enumerate_outputs()
        descriptors = all_descriptors
        if source_kind == "monitor" and normalized_source_id.startswith("\\\\.\\"):
            descriptors = [
                output
                for output in descriptors
                if output.device_name.casefold() == normalized_source_id.casefold()
            ]
            if not descriptors:
                raise CaptureTargetUnavailableError(
                    translate(
                        "CaptureMessages",
                        "DXcam не нашел выбранный output {normalized_source_id!r}.",
                    ).format(normalized_source_id=normalized_source_id)
                )

        plans: list[
            tuple[
                DxcamOutputDescriptor,
                PhysicalRect,
                tuple[int, int, int, int],
            ]
        ] = []
        covered_pixels = 0
        for output in descriptors:
            intersection = _intersect_rects(rect, output.rect)
            if intersection is None:
                continue
            local_region = (
                intersection.left - output.rect.left,
                intersection.top - output.rect.top,
                intersection.left - output.rect.left + intersection.width,
                intersection.top - output.rect.top + intersection.height,
            )
            plans.append((output, intersection, local_region))
            covered_pixels += intersection.width * intersection.height

        if not plans:
            raise CaptureTargetUnavailableError(
                translate(
                    "CaptureMessages",
                    "DXcam не нашел output, пересекающий область ({left}, {top}, {width}, "
                    "{height}).",
                ).format(left=rect.left, top=rect.top, width=rect.width, height=rect.height)
            )
        if source_kind == "monitor":
            if len(plans) != 1 or plans[0][1] != rect:
                raise CaptureTargetUnavailableError(
                    translate(
                        "CaptureMessages",
                        "Выбранный монитор не совпадает с физической геометрией DXGI "
                        "output: {normalized_source_id}.",
                    ).format(normalized_source_id=normalized_source_id or rect)
                )

        self.close()
        module = self._load_module()
        active_outputs: list[_ActiveOutput] = []
        try:
            for descriptor, intersection, local_region in plans:
                self._check_cancelled()
                camera, claim = create_camera(
                    module, owner=self._lease_owner,
                    device_idx=descriptor.device_idx,
                    output_idx=descriptor.output_idx,
                    region=local_region,
                    output_color="BGRA",
                    max_buffer_len=2,
                    backend="dxgi",
                    processor_backend="numpy",
                )
                active_outputs.append(
                    _ActiveOutput(
                        descriptor=descriptor,
                        intersection=intersection,
                        local_region=local_region,
                        camera=camera,
                        claim=claim,
                    )
                )
            for active in active_outputs:
                active.camera.start(
                    region=active.local_region,
                    target_fps=self._target_fps,
                    video_mode=True,
                )
        except Exception as exc:
            cleanup_errors = self._release_outputs(active_outputs)
            self._pending_release_outputs.extend(active_outputs)
            cleanup_message = "; " + "; ".join(cleanup_errors) if cleanup_errors else ""
            raise CaptureBackendError(
                translate(
                    "CaptureMessages",
                    "Не удалось запустить DXcam output-сессии: {exc}{cleanup_message}",
                ).format(exc=exc, cleanup_message=cleanup_message)
            ) from exc

        self._active_outputs = active_outputs
        self._target_rect = rect
        self._source_kind = source_kind
        self._source_id = normalized_source_id
        self._next_topology_check_ns = (
            self._clock_ns() + self._topology_check_interval_ns
        )
        self._last_topology_error = ""
        self._uncovered_pixels = max(
            0,
            rect.width * rect.height - covered_pixels,
        )
        if self._uncovered_pixels:
            logger.warning(
                "DXcam target contains %s pixels outside attached outputs; "
                "those pixels will be opaque black.",
                self._uncovered_pixels,
            )
        try:
            self._topology_signature = self._read_topology_signature(all_descriptors)
            self._wait_for_first_frames()
        except Exception as exc:
            try:
                self.close()
            except CaptureBackendError as cleanup_error:
                raise CaptureBackendError(f"{exc}; cleanup failed: {cleanup_error}") from exc
            raise
        logger.info(
            "DXcam capture prepared: target=%s outputs=%s fps=%s",
            rect,
            [item.descriptor.device_name for item in active_outputs],
            self._target_fps,
        )

    def capture_rect(
        self,
        rect: PhysicalRect,
        *,
        source_kind: str = "region",
        source_id: str = "",
    ) -> FramePacket:
        self.prepare_rect(
            rect,
            source_kind=source_kind,
            source_id=source_id,
        )
        # Source readers treat None as end-of-source. Wait through a
        # bounded recovery here; the GUI uses DesktopCaptureSession instead.
        while True:
            self._check_cancelled()
            try:
                return self.latest_frame()
            except CaptureFramePendingError:
                self._cancel_event.wait(0.005)

    def capture(self, target: CaptureTarget) -> FramePacket:
        if target.rect is None:
            raise CaptureTargetUnavailableError(
                translate(
                    "CaptureMessages",
                    "Для цели {kind!r} не задан физический прямоугольник",
                ).format(kind=target.kind)
            )
        return self.capture_rect(
            target.rect,
            source_kind=target.kind,
            source_id=target.source_id,
        )

    def latest_frame(self) -> FramePacket:
        self._refresh_for_topology_change_if_needed()
        rect = self._target_rect
        if rect is None or not self._active_outputs:
            raise CaptureBackendError("DXcam capture session is not prepared.")

        capture_started_ns = self._clock_ns()
        allocation_started_ns = self._clock_ns()
        composed = np.zeros((rect.height, rect.width, 4), dtype=np.uint8)
        composed[:, :, 3] = 255
        compose_duration_ns = self._clock_ns() - allocation_started_ns
        read_duration_ns = 0
        output_timestamps: list[float] = []
        composite_signature: list[float | None] = []
        for active in self._active_outputs:
            camera = active.camera
            read_started_ns = self._clock_ns()
            frame = self._read_output(active, copy=True)
            read_duration_ns += self._clock_ns() - read_started_ns
            if frame is None:
                now_ns = self._clock_ns()
                if active.unavailable_since_ns is None:
                    active.unavailable_since_ns = now_ns
                elapsed_ms = (now_ns - active.unavailable_since_ns) / 1_000_000
                if elapsed_ms >= self._first_frame_timeout_ms:
                    raise CaptureFrameTimeoutError(
                        translate(
                            "CaptureMessages",
                            "DXcam не восстановил кадры {device_name} за "
                            "{first_frame_timeout_ms} мс.",
                        ).format(
                            device_name=active.descriptor.device_name,
                            first_frame_timeout_ms=self._first_frame_timeout_ms,
                        )
                    )
                self._frame_pending_count += 1
                raise CaptureFramePendingError(
                    translate(
                        "CaptureMessages",
                        "DXcam восстанавливает кадры {device_name}.",
                    ).format(device_name=active.descriptor.device_name)
                )
            active.unavailable_since_ns = None

            destination_x = active.intersection.left - rect.left
            destination_y = active.intersection.top - rect.top
            compose_started_ns = self._clock_ns()
            composed[
                destination_y : destination_y + active.intersection.height,
                destination_x : destination_x + active.intersection.width,
            ] = frame
            compose_duration_ns += self._clock_ns() - compose_started_ns
            timestamp = getattr(camera, "latest_frame_time", None)
            if timestamp is not None:
                normalized_timestamp = float(timestamp)
                output_timestamps.append(normalized_timestamp)
                self._record_output_timestamp(active, normalized_timestamp)
                composite_signature.append(normalized_timestamp)
            else:
                composite_signature.append(None)
            self._frames_read += 1

        captured_at_ns = self._clock_ns()
        if output_timestamps:
            captured_at_ns = int(max(output_timestamps) * 1_000_000_000)
            self._last_output_skew_ms = (
                max(output_timestamps) - min(output_timestamps)
            ) * 1000
        else:
            self._last_output_skew_ms = None

        signature = tuple(composite_signature)
        if (
            self._last_composite_signature is not None
            and signature == self._last_composite_signature
        ):
            self._consumer_duplicate_frames += 1
        self._last_composite_signature = signature

        self._sequence += 1
        self._last_capture_ns = self._clock_ns()
        self._last_source_frame_age_ms = max(
            0.0,
            (self._last_capture_ns - captured_at_ns) / 1_000_000,
        )
        self._last_read_duration_ms = read_duration_ns / 1_000_000
        self._last_compose_duration_ms = compose_duration_ns / 1_000_000
        self._last_capture_duration_ms = (
            self._last_capture_ns - capture_started_ns
        ) / 1_000_000
        return FramePacket(
            sequence=self._sequence,
            captured_at_ns=captured_at_ns,
            width=rect.width,
            height=rect.height,
            stride=rect.width * 4,
            pixels=composed.tobytes(order="C"),
            source_kind=self._source_kind,
            source_id=self._source_id
            or f"{rect.left},{rect.top},{rect.width},{rect.height}",
        )

    def _record_output_timestamp(
        self,
        active: _ActiveOutput,
        timestamp: float,
    ) -> None:
        previous = active.last_frame_time
        if previous is not None:
            if timestamp == previous:
                self._reused_output_frames += 1
            elif timestamp > previous:
                elapsed_frames = round((timestamp - previous) * self._target_fps)
                self._estimated_dropped_frames += max(0, elapsed_frames - 1)
        active.last_frame_time = timestamp

    def _refresh_for_topology_change_if_needed(self) -> None:
        if not self._active_outputs:
            return
        now_ns = self._clock_ns()
        if now_ns < self._next_topology_check_ns:
            return
        self._next_topology_check_ns = now_ns + self._topology_check_interval_ns

        current_signature = self._read_topology_signature()
        if current_signature == self._topology_signature:
            return

        target_rect = self._target_rect
        source_kind = self._source_kind
        source_id = self._source_id
        logger.warning(
            "Display topology changed; restarting DXcam sessions for target=%s",
            target_rect,
        )
        try:
            self.close()
            self._reload_module_after_topology_change()
            self._topology_restart_count += 1
            self._last_topology_change_ns = now_ns
            if target_rect is None:
                raise CaptureBackendError(
                    "DXcam target disappeared during topology recovery."
                )
            self.prepare_rect(
                target_rect,
                source_kind=source_kind,
                source_id=source_id,
            )
        except Exception as exc:
            self._last_topology_error = str(exc)
            raise CaptureTargetUnavailableError(
                translate(
                    "CaptureMessages",
                    "Не удалось восстановить DXcam после изменения конфигурации мониторов: "
                    "{exc}",
                ).format(exc=exc)
            ) from exc

    def _read_topology_signature(
        self,
        descriptors: list[DxcamOutputDescriptor] | None = None,
    ) -> object:
        try:
            if self._topology_provider is not None:
                return self._topology_provider()
            if self._module_loader is not None:
                outputs = (
                    descriptors
                    if descriptors is not None
                    else self.enumerate_outputs()
                )
                return _dxcam_topology_signature(outputs)
            return _win32_topology_signature()
        except Exception as exc:
            raise CaptureBackendError(
                translate(
                    "CaptureMessages",
                    "Не удалось получить конфигурацию мониторов: {exc}",
                ).format(exc=exc)
            ) from exc

    def _reload_module_after_topology_change(self) -> None:
        module = self._module
        if module is None:
            return
        if self._module_loader is not None:
            self._module = None
            self._load_module()
            return
        try:
            self._module = reload_factory(module, importlib.reload)
        except Exception as exc:
            self._module = None
            raise CaptureBackendError(
                translate(
                    "CaptureMessages",
                    "Не удалось переинициализировать DXcam: {exc}",
                ).format(exc=exc)
            ) from exc

    def _wait_for_first_frames(self) -> None:
        deadline = time.monotonic() + self._first_frame_timeout_ms / 1000
        pending = list(self._active_outputs)
        while pending and time.monotonic() < deadline:
            self._check_cancelled()
            next_pending: list[_ActiveOutput] = []
            for active in pending:
                if self._read_output(active, copy=False) is None:
                    next_pending.append(active)
            pending = next_pending
            if pending:
                self._cancel_event.wait(0.005)

        if pending:
            names = ", ".join(item.descriptor.device_name for item in pending)
            raise CaptureFrameTimeoutError(
                translate(
                    "CaptureMessages",
                    "DXcam не получил первый кадр за {first_frame_timeout_ms} мс: {names}.",
                ).format(first_frame_timeout_ms=self._first_frame_timeout_ms, names=names)
            )

    def _check_cancelled(self) -> None:
        if self._cancel_event.is_set():
            raise CaptureCancelledError(translate("CaptureMessages", "Запуск захвата отменён."))

    @staticmethod
    def _read_output(active: _ActiveOutput, *, copy: bool):
        camera = active.camera
        # grab() silently switches to synchronous native I/O after worker exit.
        # Never restart that path from a consumer (especially the GUI thread).
        if not getattr(camera, "is_capturing", False):
            raise CaptureBackendError(
                translate(
                    "CaptureMessages",
                    "DXcam worker {device_name} остановлен.",
                ).format(device_name=active.descriptor.device_name)
            )
        try:
            frame = camera.grab(copy=copy)
        except Exception as exc:
            raise CaptureBackendError(
                translate(
                    "CaptureMessages",
                    "DXcam не смог прочитать {device_name}: {exc}",
                ).format(device_name=active.descriptor.device_name, exc=exc)
            ) from exc
        if frame is not None:
            expected_shape = (active.intersection.height, active.intersection.width, 4)
            if frame.shape != expected_shape or frame.dtype != np.uint8:
                raise CaptureBackendError(
                    translate(
                        "CaptureMessages",
                        "DXcam output {device_name} вернул shape {shape}/{dtype}, ожидался "
                        "{expected_shape}/uint8.",
                    ).format(
                        device_name=active.descriptor.device_name,
                        shape=frame.shape,
                        dtype=frame.dtype,
                        expected_shape=expected_shape,
                    )
                )
        return frame

    def close(self) -> None:
        self._pending_release_outputs.extend(self._active_outputs)
        self._active_outputs = []
        self._target_rect = None
        self._source_id = ""
        self._topology_signature = None
        self._next_topology_check_ns = 0
        self._last_composite_signature = None
        self._uncovered_pixels = 0
        if not self._pending_release_outputs:
            return
        errors = self._release_outputs(self._pending_release_outputs)
        if errors:
            raise CaptureBackendError("; ".join(errors))

    def _release_outputs(self, active_outputs: list[_ActiveOutput]) -> list[str]:
        errors: list[str] = []
        for active in reversed(tuple(active_outputs)):
            try:
                if active.release_failed:
                    raise CaptureBackendError(
                        "DXcam invalidated the camera before a failed native release; "
                        "restart the application before creating another session."
                    )
                # DXcam 0.3.0 marks release irreversible before its internal
                # stop/join. Stop first so a join timeout remains retryable.
                active.camera.stop()
                active.camera.release()
            except Exception as exc:
                if getattr(active.camera, "is_released", False):
                    active.release_failed = True
                errors.append(
                    translate(
                        "CaptureMessages",
                        "Не удалось освободить DXcam {device_name}: {exc}",
                    ).format(device_name=active.descriptor.device_name, exc=exc)
                )
            else:
                release_claim(active.claim, owner=self._lease_owner)
                active_outputs.remove(active)
        return errors

    def get_diagnostics(self) -> dict:
        frame_age_ms = None
        if self._last_capture_ns:
            frame_age_ms = max(
                0,
                (self._clock_ns() - self._last_capture_ns) // 1_000_000,
            )
        return {
            "backend": self.capabilities.backend_name,
            "state": (
                "stop_failed" if self._pending_release_outputs
                else "running" if self._active_outputs else "stopped"
            ),
            "pending_release_outputs": [
                active.descriptor.device_name for active in self._pending_release_outputs
            ],
            "target_fps": self._target_fps,
            "ring_buffer_size_per_output": 2,
            "latest_sequence": self._sequence,
            "latest_frame_age_ms": frame_age_ms,
            "source_frame_age_ms": self._last_source_frame_age_ms,
            "output_skew_ms": self._last_output_skew_ms,
            "capture_duration_ms": self._last_capture_duration_ms,
            "read_duration_ms": self._last_read_duration_ms,
            "compose_duration_ms": self._last_compose_duration_ms,
            "frames_read": self._frames_read,
            "frame_pending_count": self._frame_pending_count,
            "reused_output_frames": self._reused_output_frames,
            "estimated_dropped_frames": self._estimated_dropped_frames,
            "consumer_duplicate_frames": self._consumer_duplicate_frames,
            "topology_restart_count": self._topology_restart_count,
            "last_topology_change_ns": self._last_topology_change_ns,
            "last_topology_error": self._last_topology_error,
            "uncovered_pixels": self._uncovered_pixels,
            "outputs": [
                {
                    "device_idx": active.descriptor.device_idx,
                    "output_idx": active.descriptor.output_idx,
                    "device_name": active.descriptor.device_name,
                    "rect": {
                        "left": active.intersection.left,
                        "top": active.intersection.top,
                        "width": active.intersection.width,
                        "height": active.intersection.height,
                    },
                    "local_region": list(active.local_region),
                    "worker_running": bool(
                        getattr(active.camera, "is_capturing", False)
                    ),
                    "latest_frame_time": active.last_frame_time,
                }
                for active in self._active_outputs
            ],
        }


def _intersect_rects(
    first: PhysicalRect,
    second: PhysicalRect,
) -> PhysicalRect | None:
    left = max(first.left, second.left)
    top = max(first.top, second.top)
    right = min(first.left + first.width, second.left + second.width)
    bottom = min(first.top + first.height, second.top + second.height)
    if right <= left or bottom <= top:
        return None
    return PhysicalRect(
        left=left,
        top=top,
        width=right - left,
        height=bottom - top,
    )


def _dxcam_topology_signature(
    outputs: list[DxcamOutputDescriptor],
) -> tuple[tuple[object, ...], ...]:
    return tuple(
        sorted(
            (
                output.device_name.casefold(),
                output.rect.left,
                output.rect.top,
                output.rect.width,
                output.rect.height,
                output.rotation_angle,
            )
            for output in outputs
        )
    )


def _win32_topology_signature() -> tuple[tuple[object, ...], ...]:
    return tuple(
        (
            monitor.device_name.casefold(),
            monitor.rect.left,
            monitor.rect.top,
            monitor.rect.width,
            monitor.rect.height,
            monitor.primary,
        )
        for monitor in enumerate_monitors()
    )
