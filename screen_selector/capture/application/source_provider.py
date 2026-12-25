"""Capture-owned adapters from exact Workbench source specs to frame sessions."""

from __future__ import annotations

import hashlib
import os
import tempfile
import threading
import time
from collections.abc import Mapping
from pathlib import Path
from typing import Callable, TYPE_CHECKING

from screen_selector.capture.domain.video_position import (
    VideoFramePositionError,
    seek_video_frame,
    verify_next_video_frame,
)

from runtime.inspection import FrameReference
from runtime.sources import (
    SourceFrame,
    SourceGap,
    SourceKind,
    SourceProvider,
    SourceSession,
    SourceSpec,
    SourceUnavailableError,
    SourceTimingMode,
)
from screph_process import platform_support
from screph_process.platform_support import supports_screen_capture

CAPTURE_SOURCE_PROVIDER_ID = "screph.capture.runtime_sources"

if TYPE_CHECKING:
    from screph_capture.window_capture_session import WindowCaptureSession
    from screph_capture.window_capture_usage import WindowCaptureUsage


class CaptureSourceProvider:
    """Resolve only source kinds that Capture can currently prove exactly."""

    def __init__(
        self,
        *,
        live_backend_factories: dict[str, Callable[[], object]] | None = None,
        window_session: WindowCaptureSession | None = None,
        window_usage: WindowCaptureUsage | None = None,
    ) -> None:
        if ((window_session is None) != (window_usage is None)
                or window_usage is not None and window_usage.session is not window_session):
            raise ValueError("Window source provider requires the original matching session and usage")
        self._live_backend_factories = dict(live_backend_factories or {})
        self._window_session = window_session
        self._window_usage = window_usage

    @property
    def provider_id(self) -> str:
        return CAPTURE_SOURCE_PROVIDER_ID

    def supported_kinds(self) -> tuple[SourceKind, ...]:
        kinds = (
            SourceKind.CURRENT_IMAGE,
            SourceKind.VIDEO,
            SourceKind.MONITOR,
            SourceKind.REGION,
        )
        return kinds + ((SourceKind.WINDOW,) if self._window_session is not None else ())

    def open_source(
        self,
        spec: SourceSpec,
        *,
        session_id: str,
    ) -> SourceSession:
        if not isinstance(spec, SourceSpec):
            raise TypeError("spec must be a SourceSpec")
        normalized_session = str(session_id or "").strip()
        if not normalized_session:
            raise ValueError("session_id must be a non-empty string")
        if spec.kind not in self.supported_kinds():
            raise SourceUnavailableError(
                f"Capture provider does not support source kind {spec.kind.value}"
            )
        if spec.color_space.upper() != "BGRA":
            raise SourceUnavailableError(
                "Capture source provider currently publishes exact BGRA frames only"
            )
        if spec.kind is SourceKind.CURRENT_IMAGE:
            return _ImageFileSourceSession(spec, normalized_session)
        if spec.kind is SourceKind.VIDEO:
            return _VideoSourceSession(spec, normalized_session)
        if spec.kind is SourceKind.WINDOW:
            from .window_source import _WindowSourceSession
            return _WindowSourceSession(
                spec, normalized_session,
                window_session=self._window_session, window_usage=self._window_usage,
            )
        return _LiveDesktopSourceSession(
            spec,
            normalized_session,
            backend_factory=self._resolve_live_backend_factory(spec),
        )

    def _resolve_live_backend_factory(
        self,
        spec: SourceSpec,
    ) -> Callable[[], object]:
        backend_id = str(spec.details.get("backend_id") or "").strip()
        if not backend_id:
            raise SourceUnavailableError(
                "live source requires an exact backend_id"
            )
        if (
            backend_id in {"windows-capture-desktop", "mss", "x11"}
            and not supports_screen_capture()
        ):
            raise SourceUnavailableError(
                "Desktop Capture sources are unavailable on this platform"
            )
        injected = self._live_backend_factories.get(backend_id)
        if backend_id == "windows-capture-desktop" and platform_support.current_platform() != "windows":
            raise SourceUnavailableError("Windows Graphics Capture is available only on Windows")
        if backend_id == "x11" and platform_support.current_platform() != "linux":
            raise SourceUnavailableError("X11 desktop capture is available only on Linux")
        if injected is not None:
            return injected
        if backend_id == "x11":
            from screph_capture.x11_desktop_backend import X11DesktopCaptureBackend

            return X11DesktopCaptureBackend
        if backend_id == "windows-capture-desktop":
            from screph_capture.wgc_desktop_backend import (
                WgcDesktopCaptureBackend,
            )

            target_fps = spec.details.get("target_fps")
            if (
                isinstance(target_fps, bool)
                or not isinstance(target_fps, int)
                or target_fps <= 0
            ):
                raise SourceUnavailableError(
                    "WGC live source requires an exact positive target_fps"
                )
            return lambda: WgcDesktopCaptureBackend(target_fps=target_fps)
        if backend_id == "mss":
            from screph_capture.mss_backend import (
                MssRegionCaptureBackend,
            )

            return MssRegionCaptureBackend
        raise SourceUnavailableError(
            f"unknown live capture backend: {backend_id}"
        )


class _BaseSourceSession:
    def __init__(self, spec: SourceSpec, session_id: str) -> None:
        self._spec = spec
        self._session_id = session_id
        self._closed = False
        self._lock = threading.RLock()
        self._close_requested = threading.Event()
        self._reader_thread: threading.Thread | None = None
        self._reading = False
        self._resources_closed = False

    @property
    def spec(self) -> SourceSpec:
        return self._spec

    @property
    def cleanup_complete(self) -> bool:
        # One cached terminal flag; GUI inspection never waits for native
        # cleanup, which can still be running under the reader's lock.
        return self._resources_closed

    def request_stop(self, reason: str) -> None:
        del reason
        self._close_requested.set()

    def read_next(self, timeout: float | None = None) -> SourceFrame | SourceGap | None:
        with self._lock:
            if self._closed:
                raise RuntimeError("source session is closed")
            current = threading.current_thread()
            if self._reader_thread is not None and self._reader_thread is not current:
                raise RuntimeError("source must be read on one owning thread")
            if self._reading:
                raise RuntimeError("source read is not reentrant")
            self._reader_thread = current
            self._reading = True
        try:
            if self._close_requested.is_set():
                return None
            frame = self._read_next(timeout)
            return None if self._close_requested.is_set() else frame
        finally:
            with self._lock:
                self._reading = False
                if self._close_requested.is_set():
                    self._close_resources_once()

    def _read_next(self, timeout: float | None) -> SourceFrame | SourceGap | None:
        raise NotImplementedError

    def close(self, reason: str) -> None:
        """Cancel from any thread; release resources on the reader's final close."""
        self.request_stop(reason)
        with self._lock:
            self._closed = True
            if not self._reading and (
                self._reader_thread is None
                or self._reader_thread is threading.current_thread()
            ):
                self._close_resources_once()

    def _close_resources_once(self) -> None:
        if not self._resources_closed:
            self._close_resources()
            self._resources_closed = True

    def _close_resources(self) -> None:
        raise NotImplementedError

    def _frame_ref(
        self,
        sequence: int,
        *,
        captured_at_ns: int | None,
        media_timestamp_ns: int | None,
    ) -> FrameReference:
        return FrameReference(
            session_id=self._session_id,
            source_id=self._spec.source_id,
            frame_id=f"{self._spec.source_id}:{sequence}",
            sequence=sequence,
            coordinate_space_revision=self._spec.coordinate_space.revision,
            captured_at_ns=captured_at_ns,
            media_timestamp_ns=media_timestamp_ns,
        )


class _ImageFileSourceSession(_BaseSourceSession):
    def __init__(self, spec: SourceSpec, session_id: str) -> None:
        super().__init__(spec, session_id)
        self._snapshot = _ExactFileSnapshot(spec)
        self._path = self._snapshot.path
        self._emitted = False

    def _read_next(self, timeout: float | None) -> SourceFrame | None:
        del timeout
        if self._emitted:
            return None
        image = _read_bgra_image(self._path)
        _validate_frame_dimensions(self._spec, image.shape[1], image.shape[0])
        self._emitted = True
        captured_at_ns = time.monotonic_ns()
        return _array_frame(
            self._frame_ref(
                0,
                captured_at_ns=captured_at_ns,
                media_timestamp_ns=0,
            ),
            image,
            metadata={
                "path": str(self._snapshot.source_path),
                "source_kind": self._spec.kind.value,
            },
        )

    def _close_resources(self) -> None:
        self._snapshot.close()


class _VideoSourceSession(_BaseSourceSession):
    def __init__(self, spec: SourceSpec, session_id: str) -> None:
        super().__init__(spec, session_id)
        self._start_frame = _non_negative_detail_int(
            spec,
            "start_frame",
            default=0,
        )
        configured_count = _non_negative_detail_int(
            spec,
            "frame_count",
            default=0,
        )
        self._frame_count = configured_count or None
        self._snapshot = _ExactFileSnapshot(spec)
        self._path = self._snapshot.path
        self._capture = None
        self._sequence = 0
        self._started_monotonic = 0.0
        self._media_origin_ns: int | None = None

    def _read_next(self, timeout: float | None) -> SourceFrame | None:
        del timeout
        if self._frame_count is not None and self._sequence >= self._frame_count:
            return None
        capture = self._ensure_capture()
        ordinal = self._start_frame + self._sequence
        try:
            verify_next_video_frame(capture, _cv2(), ordinal)
            ok, image = capture.read()
            if ok and image is not None:
                verify_next_video_frame(capture, _cv2(), ordinal + 1)
        except (VideoFramePositionError, _cv2().error) as exc:
            self.close("video_position_failed")
            raise SourceUnavailableError(str(exc)) from exc
        if not ok or image is None:
            return None
        image = _to_bgra(image)
        _validate_frame_dimensions(self._spec, image.shape[1], image.shape[0])
        media_timestamp_ns = max(
            0,
            int(float(capture.get(_cv2().CAP_PROP_POS_MSEC)) * 1_000_000),
        )
        self._pace(media_timestamp_ns)
        sequence = self._sequence
        self._sequence += 1
        return _array_frame(
            self._frame_ref(
                sequence,
                captured_at_ns=time.monotonic_ns(),
                media_timestamp_ns=media_timestamp_ns,
            ),
            image,
            metadata={
                "path": str(self._snapshot.source_path),
                "source_kind": self._spec.kind.value,
                "source_frame_ordinal": self._start_frame + sequence,
            },
        )

    def _close_resources(self) -> None:
        capture = self._capture
        if capture is not None:
            capture.release()
            self._capture = None
        self._snapshot.close()

    def _ensure_capture(self):
        if self._capture is not None:
            return self._capture
        cv2 = _cv2()
        capture = cv2.VideoCapture(str(self._path))
        if not capture.isOpened():
            capture.release()
            raise SourceUnavailableError(
                f"OpenCV could not open exact video source: {self._path}"
            )
        try:
            width = int(capture.get(cv2.CAP_PROP_FRAME_WIDTH))
            height = int(capture.get(cv2.CAP_PROP_FRAME_HEIGHT))
            _validate_frame_dimensions(self._spec, width, height)
            if self._start_frame:
                seek_video_frame(capture, cv2, self._start_frame)
            verify_next_video_frame(capture, cv2, self._start_frame)
        except Exception as exc:
            capture.release()
            if isinstance(exc, (VideoFramePositionError, cv2.error)):
                raise SourceUnavailableError(str(exc)) from exc
            raise
        self._capture = capture
        self._started_monotonic = time.monotonic()
        return capture

    def _pace(self, media_timestamp_ns: int) -> None:
        if self._spec.timing is SourceTimingMode.FASTEST:
            return
        if self._spec.timing is SourceTimingMode.FIXED_FPS:
            target_elapsed = self._sequence / float(self._spec.fixed_fps)
        else:
            if self._media_origin_ns is None:
                self._media_origin_ns = media_timestamp_ns
            target_elapsed = (
                media_timestamp_ns - self._media_origin_ns
            ) / 1_000_000_000
        while not self._close_requested.is_set():
            remaining = self._started_monotonic + target_elapsed - time.monotonic()
            if remaining <= 0:
                return
            # Avoid platform wait overflow for very slow configured sources.
            self._close_requested.wait(min(remaining, 60.0))


class _LiveDesktopSourceSession(_BaseSourceSession):
    def __init__(
        self,
        spec: SourceSpec,
        session_id: str,
        *,
        backend_factory: Callable[[], object],
    ) -> None:
        super().__init__(spec, session_id)
        self._backend_factory = backend_factory
        self._backend = None
        self._target = None

    def _read_next(self, timeout: float | None) -> SourceFrame | None:
        del timeout
        backend, target = self._ensure_backend()
        packet = backend.capture(target)
        _validate_frame_dimensions(self._spec, packet.width, packet.height)
        return SourceFrame(
            frame_ref=self._frame_ref(
                packet.sequence,
                captured_at_ns=packet.captured_at_ns,
                media_timestamp_ns=None,
            ),
            width=packet.width,
            height=packet.height,
            stride=packet.stride,
            pixel_format=packet.pixel_format,
            pixels=packet.pixels,
            metadata={
                "source_kind": packet.source_kind,
                "backend_id": str(self._spec.details["backend_id"]),
            },
        )

    def _close_resources(self) -> None:
        backend = self._backend
        if backend is not None:
            backend.close()
            self._backend = None
            self._target = None

    def _ensure_backend(self):
        if self._backend is not None:
            return self._backend, self._target
        from screph_capture.contracts import (
            CaptureTarget,
            PhysicalRect,
        )

        raw_rect = self._spec.details.get("physical_rect")
        if not isinstance(raw_rect, Mapping):
            raise SourceUnavailableError(
                "live source requires details.physical_rect"
            )
        try:
            if any(
                isinstance(raw_rect[key], bool) or not isinstance(raw_rect[key], int)
                for key in ("left", "top", "width", "height")
            ):
                raise ValueError("physical coordinates must be integers")
            rect = PhysicalRect(
                left=raw_rect["left"],
                top=raw_rect["top"],
                width=raw_rect["width"],
                height=raw_rect["height"],
            )
        except (KeyError, TypeError, ValueError) as exc:
            raise SourceUnavailableError(
                "live source physical_rect is malformed"
            ) from exc
        _validate_frame_dimensions(self._spec, rect.width, rect.height)
        backend = self._backend_factory()
        target = CaptureTarget(
            kind="monitor" if self._spec.kind is SourceKind.MONITOR else "region",
            rect=rect,
            source_id=self._spec.source_ref,
        )
        self._backend = backend
        self._target = target
        return backend, target


class _ExactFileSnapshot:
    def __init__(self, spec: SourceSpec) -> None:
        source_path, expected = _validated_file_identity(spec)
        temporary = tempfile.TemporaryDirectory(
            prefix="screph-runtime-source-"
        )
        snapshot_path = Path(temporary.name) / f"source{source_path.suffix.lower()}"
        digest = hashlib.sha256()
        try:
            try:
                with source_path.open("rb") as source, snapshot_path.open(
                    "xb"
                ) as target:
                    before = os.fstat(source.fileno())
                    declared_size = spec.details.get("size_bytes")
                    if declared_size is not None and (
                        isinstance(declared_size, bool)
                        or not isinstance(declared_size, int)
                        or declared_size != before.st_size
                    ):
                        raise SourceUnavailableError("source file size differs from the exact source spec")
                    remaining = before.st_size
                    while remaining:
                        chunk = source.read(min(1024 * 1024, remaining))
                        if not chunk:
                            raise SourceUnavailableError("source file changed while creating snapshot")
                        target.write(chunk)
                        digest.update(chunk)
                        remaining -= len(chunk)
                    if source.read(1):
                        raise SourceUnavailableError("source file grew while creating snapshot")
                    after = os.fstat(source.fileno())
                    if (
                        before.st_dev, before.st_ino, before.st_size, before.st_mtime_ns
                    ) != (
                        after.st_dev, after.st_ino, after.st_size, after.st_mtime_ns
                    ):
                        raise SourceUnavailableError("source file changed while creating snapshot")
                    target.flush()
                    os.fsync(target.fileno())
            except OSError as exc:
                raise SourceUnavailableError(
                    f"source file could not be snapshotted: {source_path}: {exc}"
                ) from exc
            actual = "sha256:" + digest.hexdigest()
            if actual != expected:
                raise SourceUnavailableError(
                    f"source digest mismatch for {source_path}: "
                    f"expected {expected}, got {actual}"
                )
        except BaseException:
            temporary.cleanup()
            raise
        self.source_path = source_path
        self.path = snapshot_path
        self._temporary: tempfile.TemporaryDirectory[str] | None = temporary

    def close(self) -> None:
        temporary = self._temporary
        if temporary is None:
            return
        temporary.cleanup()
        self._temporary = None


def _validated_file_identity(spec: SourceSpec) -> tuple[Path, str]:
    path = Path(spec.source_ref)
    if not path.is_absolute():
        raise SourceUnavailableError(
            "file source_ref must be an absolute path"
        )
    try:
        path = path.resolve(strict=True)
    except OSError as exc:
        raise SourceUnavailableError(
            f"source file is unavailable: {path}"
        ) from exc
    if not path.is_file():
        raise SourceUnavailableError(f"source is not a file: {path}")
    expected = str(spec.source_revision or "").strip().lower()
    if (
        not expected.startswith("sha256:")
        or len(expected) != 71
        or any(character not in "0123456789abcdef" for character in expected[7:])
    ):
        raise SourceUnavailableError(
            "file source_revision must be sha256:<64 hex characters>"
        )
    return path, expected


def _non_negative_detail_int(
    spec: SourceSpec,
    field_name: str,
    *,
    default: int,
) -> int:
    value = spec.details.get(field_name, default)
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        raise SourceUnavailableError(
            f"video details.{field_name} must be a non-negative integer"
        )
    return value


def _cv2():
    import cv2

    return cv2


def _read_bgra_image(path: Path):
    cv2 = _cv2()
    image = cv2.imread(str(path), cv2.IMREAD_UNCHANGED)
    if image is None:
        raise SourceUnavailableError(f"OpenCV could not decode image: {path}")
    return _to_bgra(image)


def _to_bgra(image):
    cv2 = _cv2()
    if len(image.shape) == 2:
        return cv2.cvtColor(image, cv2.COLOR_GRAY2BGRA)
    channels = int(image.shape[2])
    if channels == 3:
        return cv2.cvtColor(image, cv2.COLOR_BGR2BGRA)
    if channels == 4:
        return image
    raise SourceUnavailableError(
        f"unsupported decoded image channel count: {channels}"
    )


def _validate_frame_dimensions(
    spec: SourceSpec,
    width: int,
    height: int,
) -> None:
    expected = spec.coordinate_space
    if width != expected.width or height != expected.height:
        raise SourceUnavailableError(
            "source frame dimensions do not match exact coordinate space: "
            f"{width}x{height} != {expected.width}x{expected.height}"
        )


def _array_frame(
    frame_ref: FrameReference,
    image,
    *,
    metadata: dict,
) -> SourceFrame:
    contiguous = image if image.flags.c_contiguous else image.copy(order="C")
    height, width = contiguous.shape[:2]
    return SourceFrame(
        frame_ref=frame_ref,
        width=int(width),
        height=int(height),
        stride=int(contiguous.strides[0]),
        pixel_format="bgra8",
        pixels=contiguous.tobytes(),
        metadata=metadata,
    )


assert isinstance(CaptureSourceProvider(), SourceProvider)

__all__ = [
    "CAPTURE_SOURCE_PROVIDER_ID",
    "CaptureSourceProvider",
]
