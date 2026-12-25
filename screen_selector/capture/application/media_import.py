"""Background media import and video frame decode workers."""

from __future__ import annotations

import logging
import time
from dataclasses import dataclass, replace
from collections.abc import Callable
from pathlib import Path

from PySide6.QtCore import QCoreApplication, QObject, QThread, Signal, Slot
from PySide6.QtGui import QImage

from ..domain.external_sources import (
    SOURCE_KIND_IMAGE_FILE,
    SOURCE_KIND_IMAGE_FOLDER,
    SOURCE_KIND_VIDEO_FILE,
    MediaSourceSpec,
    MediaSourceValidationCancelled,
    _resolve_cv2_backend,
    validate_media_source_spec,
)

from ..domain.video_position import seek_video_frame, verify_next_video_frame
from .media_timing_scan import MediaTimingUnavailable, scan_video_timing

logger = logging.getLogger(__name__)
_VIDEO_DECODE_SLOW_MS = 40.0
_VIDEO_DECODE_FORWARD_GRAB_LIMIT = 12


def _elapsed_ms(start: float) -> float:
    return (time.perf_counter() - start) * 1000.0


def _path_label(path: object) -> str:
    value = str(path or "").strip()
    if not value:
        return ""
    return Path(value).name or value


@dataclass(frozen=True)
class MediaImportResult:
    job_id: int
    operation: str
    success: bool
    specs: list[MediaSourceSpec]
    status_message: str
    error_message: str = ""
    first_frame_index: int = 0
    first_frame: QImage | None = None


@dataclass(frozen=True)
class VideoFrameDecodeResult:
    job_id: int
    success: bool
    source_path: str
    global_frame_index: int
    local_frame_index: int
    image: QImage | None = None
    error_message: str = ""
    request_id: int = 0
    source_generation: int = 0
    purpose: str = ""
    session_reused: bool = False
    open_ms: float = 0.0
    seek_ms: float = 0.0
    read_ms: float = 0.0
    grab_ms: float = 0.0
    convert_ms: float = 0.0
    total_ms: float = 0.0
    forward_grab_count: int = 0


def import_media_sources(
    *, job_id: int, operation: str, specs: list[MediaSourceSpec],
    backend: str, success_message: str, status_callback: Callable[[str], None],
) -> MediaImportResult:
    """Prepare detached metadata and a QImage without owning any GUI objects."""
    try:
        enriched_specs: list[MediaSourceSpec] = []
        errors: list[str] = []
        timing_cache = {}
        timing_issues = []
        for index, spec in enumerate(specs, start=1):
            if _current_thread_interrupted():
                return MediaImportResult(
                    job_id=job_id,
                    operation=operation,
                    success=False,
                    specs=[],
                    status_message="",
                    error_message=QCoreApplication.translate(
                        "CaptureMessages",
                        "Импорт источников отменён",
                    ),
                )
            label = Path(spec.path).name or spec.path
            status_callback(
                f"Проверка источника {index}/{len(specs)}: {label}"
            )
            try:
                validation = validate_media_source_spec(
                    spec,
                    backend=backend,
                    strict_folder_contents=False,
                    cancelled=_current_thread_interrupted,
                )
            except MediaSourceValidationCancelled:
                return MediaImportResult(
                    job_id=job_id,
                    operation=operation,
                    success=False,
                    specs=[],
                    status_message="",
                    error_message=QCoreApplication.translate(
                        "CaptureMessages",
                        "Импорт источников отменён",
                    ),
                )
            if not validation.is_usable:
                errors.append(f"{_path_label(spec.path)}: {validation.message}")
                continue
            try:
                enriched = _enrich_spec(spec, validation)
                if enriched.kind == SOURCE_KIND_VIDEO_FILE:
                    status_callback(QCoreApplication.translate("MediaImport", "Подготовка времени видео: {label}").format(label=label))
                    source_path = Path(enriched.path)
                    signature = source_path.stat()
                    cached = spec.frame_timing
                    cache_key = (str(source_path.resolve()), signature.st_size, signature.st_mtime_ns)
                    if (cached is not None and cached.source_size_bytes == signature.st_size
                            and cached.source_modified_ns == signature.st_mtime_ns):
                        timing_cache[cache_key] = cached
                    try:
                        timing = timing_cache.get(cache_key)
                        if timing is None:
                            timing = scan_video_timing(
                                source_path, expected_frames=enriched.frame_count,
                                cancelled=_current_thread_interrupted,
                                progress=lambda count: status_callback(QCoreApplication.translate("MediaImport", "Подготовка времени видео: {label} · {count} кадров").format(label=label, count=count)),
                            )
                            timing_cache[cache_key] = timing
                        # OpenCV's metadata count may be duration * nominal FPS,
                        # including a nonzero source origin or VFR gaps.
                        last_hold = timing.frame_duration_ns(timing.frame_count - 1)
                        span_ns = (timing.pts_ns[-1] - timing.pts_ns[0] + last_hold
                                   if last_hold is not None else None)
                        enriched = replace(enriched, frame_count=timing.frame_count,
                            frame_timing=timing, timing_issue="",
                            duration_seconds=span_ns / 1_000_000_000 if span_ns is not None else 0.0)
                    except MediaTimingUnavailable as exc:
                        enriched = replace(enriched, frame_timing=None, timing_issue=str(exc))
                        timing_issues.append(f"{label}: {exc}")
                        logger.warning("Original video timing unavailable: %s", timing_issues[-1])
                enriched_specs.append(enriched)
            except MediaSourceValidationCancelled:
                return MediaImportResult(job_id, operation, False, [], "", error_message=QCoreApplication.translate(
                    "CaptureMessages",
                    "Импорт источников отменён",
                ))
            except Exception as exc:
                logger.exception("Failed to enrich media source: %s", label)
                errors.append(f"{_path_label(spec.path)}: {exc}")

        if errors:
            return MediaImportResult(
                job_id=job_id,
                operation=operation,
                success=False,
                specs=[],
                status_message="",
                error_message="; ".join(errors),
            )
        if not enriched_specs:
            return MediaImportResult(
                job_id=job_id,
                operation=operation,
                success=False,
                specs=[],
                status_message="",
                error_message=QCoreApplication.translate(
                    "CaptureMessages",
                    "Не выбраны поддерживаемые файлы или папки для источника кадров",
                ),
            )

        if _current_thread_interrupted():
            return MediaImportResult(
                job_id=job_id,
                operation=operation,
                success=False,
                specs=[],
                status_message="",
                error_message=QCoreApplication.translate(
                    "CaptureMessages",
                    "Импорт источников отменён",
                ),
            )
        first_frame = None
        status_callback("Подготовка первого кадра...")
        try:
            first_frame = _load_first_frame(enriched_specs[0], backend=backend)
        except Exception as exc:
            logger.exception("Failed to decode first media frame")
            return MediaImportResult(
                job_id=job_id,
                operation=operation,
                success=False,
                specs=[],
                status_message="",
                error_message=QCoreApplication.translate(
                    "CaptureMessages",
                    "Не удалось подготовить первый кадр: {exc}",
                ).format(exc=exc),
            )

        if _current_thread_interrupted():
            return MediaImportResult(
                job_id=job_id,
                operation=operation,
                success=False,
                specs=[],
                status_message="",
                error_message=QCoreApplication.translate(
                    "CaptureMessages",
                    "Импорт источников отменён",
                ),
            )
        return MediaImportResult(
            job_id=job_id,
            operation=operation,
            success=True,
            specs=enriched_specs,
            status_message=(success_message if not timing_issues else
                            QCoreApplication.translate("MediaImport", "{message} · Исходное время некоторых видео недоступно").format(message=success_message)),
            first_frame_index=0,
            first_frame=first_frame,
        )
    except Exception as exc:
        logger.exception("Media import worker failed")
        return MediaImportResult(
            job_id, operation, False, [], "",
            error_message=QCoreApplication.translate(
                "CaptureMessages",
                "Ошибка импорта источников кадров: {exc}",
            ).format(exc=exc),
        )


class _VideoDecodeSession:
    def __init__(self) -> None:
        self._cv2 = None
        self._capture = None
        self._key: tuple[str, str, int] | None = None
        self._last_frame_index: int | None = None

    def close(self) -> None:
        if self._capture is not None:
            try:
                self._capture.release()
            except Exception:
                logger.exception("Video decode session release failed")
        self._capture = None
        self._key = None
        self._last_frame_index = None

    def decode(
        self,
        path: Path,
        frame_index: int,
        *,
        backend: str,
        source_generation: int = 0,
    ) -> tuple[QImage, dict[str, float | bool | int]]:
        try:
            return self._decode_frame(path, frame_index, backend, source_generation)
        except Exception:
            # Failed reads/conversion/grabs leave the native cursor ambiguous.
            # The next request must open a fresh cursor, never infer its position
            # from a previously returned frame.
            self.close()
            raise

    def _decode_frame(self, path: Path, frame_index: int, backend: str, source_generation: int):
        if type(frame_index) is not int or frame_index < 0:
            raise ValueError("Video frame index must be a non-negative integer")
        total_started = time.perf_counter()
        metrics: dict[str, float | bool | int] = {
            "session_reused": False, "open_ms": 0.0, "seek_ms": 0.0,
            "read_ms": 0.0, "grab_ms": 0.0, "convert_ms": 0.0,
            "total_ms": 0.0, "forward_grab_count": 0,
        }
        _raise_if_decode_interrupted()
        capture, cv2, session_reused, open_ms = self._ensure_capture(
            str(path.resolve()), str(backend or "auto"), source_generation,
        )
        metrics["session_reused"] = session_reused
        metrics["open_ms"] = open_ms
        next_frame = 0 if self._last_frame_index is None else self._last_frame_index + 1
        distance = frame_index - next_frame
        if self._last_frame_index is not None and 0 < distance < _VIDEO_DECODE_FORWARD_GRAB_LIMIT:
            grab_started = time.perf_counter()
            for _ in range(distance):
                _raise_if_decode_interrupted()
                if not capture.grab():
                    raise RuntimeError(QCoreApplication.translate(
                        "CaptureMessages",
                        "Не удалось перейти к кадру {value}: {path_label}",
                    ).format(value=frame_index + 1, path_label=_path_label(path)))
                metrics["forward_grab_count"] += 1
            metrics["grab_ms"] = _elapsed_ms(grab_started)
        elif distance != 0:
            _raise_if_decode_interrupted()
            seek_started = time.perf_counter()
            seek_video_frame(capture, cv2, frame_index)
            metrics["seek_ms"] = _elapsed_ms(seek_started)
        verify_next_video_frame(capture, cv2, frame_index)
        _raise_if_decode_interrupted()
        read_started = time.perf_counter()
        ok, frame = capture.read()
        metrics["read_ms"] = _elapsed_ms(read_started)
        if not ok or frame is None:
            raise RuntimeError(QCoreApplication.translate(
                "CaptureMessages",
                "Не удалось прочитать кадр {value}: {path_label}",
            ).format(value=frame_index + 1, path_label=_path_label(path)))
        verify_next_video_frame(capture, cv2, frame_index + 1)
        _raise_if_decode_interrupted()
        convert_started = time.perf_counter()
        frame = cv2.cvtColor(frame, cv2.COLOR_BGR2RGB)
        height, width, _ = frame.shape
        image = QImage(
            frame.data, width, height, frame.strides[0], QImage.Format_RGB888,
        ).copy()
        if image.isNull():
            raise RuntimeError(QCoreApplication.translate(
                "CaptureMessages",
                "Получен пустой кадр {value}: {path_label}",
            ).format(value=frame_index + 1, path_label=_path_label(path)))
        metrics["convert_ms"] = _elapsed_ms(convert_started)
        metrics["total_ms"] = _elapsed_ms(total_started)
        self._last_frame_index = frame_index
        return image, metrics

    def _ensure_capture(
        self,
        normalized_path: str,
        normalized_backend: str,
        source_generation: int,
    ):
        key = (normalized_path, normalized_backend, source_generation)
        if self._capture is not None and self._key == key:
            try:
                if self._capture.isOpened():
                    return self._capture, self._cv2, True, 0.0
            except Exception:
                logger.exception(
                    "Video decode session isOpened check failed: source=%s backend=%s",
                    _path_label(normalized_path),
                    normalized_backend,
                )
            self.close()

        self.close()
        open_started = time.perf_counter()
        try:
            import cv2
        except Exception as exc:
            raise RuntimeError(QCoreApplication.translate(
                "CaptureMessages",
                "OpenCV недоступен для декодирования видео: {exc}",
            ).format(exc=exc)) from exc
        backend_id = _resolve_cv2_backend(cv2, normalized_backend)
        capture = (
            cv2.VideoCapture(normalized_path)
            if backend_id == cv2.CAP_ANY
            else cv2.VideoCapture(normalized_path, backend_id)
        )
        # Take ownership before probing: isOpened() itself can raise.
        self._capture = capture
        open_ms = _elapsed_ms(open_started)
        if capture is None or not capture.isOpened():
            raise RuntimeError(
                QCoreApplication.translate(
                    "CaptureMessages",
                    "Не удалось открыть видеофайл: {path_label}",
                ).format(path_label=_path_label(normalized_path))
            )
        self._cv2 = cv2
        self._key = key
        self._last_frame_index = None
        logger.debug(
            "Video decode session opened: source=%s backend=%s open_ms=%.1f",
            _path_label(normalized_path),
            normalized_backend,
            open_ms,
        )
        return capture, cv2, False, open_ms


class VideoFrameDecodeWorker(QObject):
    finished = Signal(object)

    def __init__(
        self,
        *,
        job_id: int = 0,
        source_path: str = "",
        global_frame_index: int = 0,
        local_frame_index: int = 0,
        backend: str = "auto",
        request_id: int = 0,
        source_generation: int = 0,
        purpose: str = "",
    ) -> None:
        super().__init__()
        self._job_id = int(job_id)
        self._request_id = int(request_id)
        self._source_generation = int(source_generation)
        self._purpose = str(purpose or "")
        self._source_path = str(source_path)
        self._global_frame_index = int(global_frame_index)
        self._local_frame_index = int(local_frame_index)
        self._backend = str(backend or "auto")
        self._session = _VideoDecodeSession()

    @Slot(object)
    def decode(self, payload: object) -> None:
        if not isinstance(payload, dict):
            logger.error("Video decode worker received invalid payload: %r", payload)
            return
        result = self._decode_request(
            job_id=int(payload.get("job_id") or 0),
            request_id=int(payload.get("request_id") or 0),
            source_generation=int(payload.get("source_generation") or 0),
            purpose=str(payload.get("purpose") or ""),
            source_path=str(payload.get("source_path") or ""),
            global_frame_index=int(payload.get("global_frame_index") or 0),
            local_frame_index=int(payload.get("local_frame_index") or 0),
            backend=str(payload.get("backend") or "auto"),
        )
        self.finished.emit(result)

    @Slot()
    def close_session(self) -> None:
        self._session.close()

    def run(self) -> None:
        self.finished.emit(
            self._decode_request(
                job_id=self._job_id,
                request_id=self._request_id,
                source_generation=self._source_generation,
                purpose=self._purpose,
                source_path=self._source_path,
                global_frame_index=self._global_frame_index,
                local_frame_index=self._local_frame_index,
                backend=self._backend,
            )
        )

    def _decode_request(
        self,
        *,
        job_id: int,
        request_id: int,
        source_generation: int,
        purpose: str,
        source_path: str,
        global_frame_index: int,
        local_frame_index: int,
        backend: str,
    ) -> VideoFrameDecodeResult:
        decode_started = time.perf_counter()
        result = VideoFrameDecodeResult(
            job_id=job_id,
            request_id=request_id,
            source_generation=source_generation,
            purpose=purpose,
            success=False,
            source_path=source_path,
            global_frame_index=global_frame_index,
            local_frame_index=local_frame_index,
            error_message=QCoreApplication.translate(
                "CaptureMessages",
                "Декодирование кадра отменено",
            ),
        )
        try:
            if not _current_thread_interrupted():
                image, metrics = self._session.decode(
                    Path(source_path),
                    local_frame_index,
                    backend=backend,
                    source_generation=source_generation,
                )
                if not _current_thread_interrupted():
                    result = VideoFrameDecodeResult(
                        job_id=job_id,
                        request_id=request_id,
                        source_generation=source_generation,
                        purpose=purpose,
                        success=True,
                        source_path=source_path,
                        global_frame_index=global_frame_index,
                        local_frame_index=local_frame_index,
                        image=image,
                        session_reused=bool(metrics.get("session_reused", False)),
                        open_ms=float(metrics.get("open_ms", 0.0)),
                        seek_ms=float(metrics.get("seek_ms", 0.0)),
                        read_ms=float(metrics.get("read_ms", 0.0)),
                        grab_ms=float(metrics.get("grab_ms", 0.0)),
                        convert_ms=float(metrics.get("convert_ms", 0.0)),
                        total_ms=float(metrics.get("total_ms", 0.0)),
                        forward_grab_count=int(metrics.get("forward_grab_count", 0)),
                    )
        except Exception as exc:
            logger.exception(
                "Video frame decode failed: source=%s frame=%s",
                _path_label(source_path),
                local_frame_index,
            )
            result = VideoFrameDecodeResult(
                job_id=job_id,
                request_id=request_id,
                source_generation=source_generation,
                purpose=purpose,
                success=False,
                source_path=source_path,
                global_frame_index=global_frame_index,
                local_frame_index=local_frame_index,
                error_message=str(exc),
                total_ms=_elapsed_ms(decode_started),
            )
        log_method = logger.warning if result.total_ms >= _VIDEO_DECODE_SLOW_MS else logger.debug
        log_method(
            "Video frame decode finished: job_id=%s request_id=%s generation=%s "
            "purpose=%s success=%s reused=%s source=%s global_frame=%s local_frame=%s "
            "open_ms=%.1f seek_ms=%.1f grab_ms=%.1f grabs=%s read_ms=%.1f "
            "convert_ms=%.1f total_ms=%.1f",
            job_id,
            request_id,
            source_generation,
            purpose,
            result.success,
            result.session_reused,
            _path_label(source_path),
            global_frame_index,
            local_frame_index,
            result.open_ms,
            result.seek_ms,
            result.grab_ms,
            result.forward_grab_count,
            result.read_ms,
            result.convert_ms,
            result.total_ms,
        )
        return result


def _enrich_spec(spec: MediaSourceSpec, validation: object) -> MediaSourceSpec:
    kind = str(getattr(validation.spec, "kind", spec.kind) or spec.kind)
    resolved_frame_paths: tuple[str, ...] = ()
    if kind == SOURCE_KIND_IMAGE_FILE:
        resolved_frame_paths = (spec.path,)
    elif kind == SOURCE_KIND_IMAGE_FOLDER:
        resolved_frame_paths = tuple(
            str(path) for path in getattr(validation, "resolved_frame_paths", ())
        )
    frame_count = max(0, int(getattr(validation, "frame_count", 0) or 0))
    if kind in {SOURCE_KIND_IMAGE_FILE, SOURCE_KIND_IMAGE_FOLDER} and resolved_frame_paths:
        frame_count = len(resolved_frame_paths)

    return replace(
        spec,
        kind=kind,
        frame_count=frame_count,
        duration_seconds=max(
            0.0,
            float(getattr(validation, "duration_seconds", 0.0) or 0.0),
        ),
        fps=max(0.0, float(getattr(validation, "fps", 0.0) or 0.0)),
        width=max(0, int(getattr(validation, "width", 0) or 0)),
        height=max(0, int(getattr(validation, "height", 0) or 0)),
        resolved_frame_paths=resolved_frame_paths,
        frame_timing=(spec.frame_timing if kind == SOURCE_KIND_VIDEO_FILE
                      and spec.frame_timing is not None
                      and spec.frame_timing.frame_count == frame_count else None),
    )


def _load_first_frame(spec: MediaSourceSpec, *, backend: str) -> QImage | None:
    if spec.kind == SOURCE_KIND_VIDEO_FILE:
        return _decode_video_frame(
            Path(spec.path),
            spec.source_start_frame,
            backend=backend,
        )
    frame_path = spec.path
    if spec.kind == SOURCE_KIND_IMAGE_FOLDER:
        if not spec.resolved_frame_paths:
            raise ValueError(QCoreApplication.translate(
                "CaptureMessages",
                "Папка не содержит подготовленных кадров: {path}",
            ).format(path=spec.path))
        source_index = max(0, int(spec.source_start_frame))
        if source_index >= len(spec.resolved_frame_paths):
            raise ValueError(
                QCoreApplication.translate(
                    "CaptureMessages",
                    "Начало сегмента папки выходит за пределы списка кадров: {path_label} "
                    "[{source_index}]",
                ).format(path_label=_path_label(spec.path), source_index=source_index)
            )
        frame_path = spec.resolved_frame_paths[source_index]
    image = QImage(str(frame_path))
    if image.isNull():
        raise ValueError(QCoreApplication.translate(
            "CaptureMessages",
            "Не удалось прочитать первый кадр: {frame_path}",
        ).format(frame_path=frame_path))
    return image


def _decode_video_frame(path: Path, frame_index: int, *, backend: str) -> QImage:
    session = _VideoDecodeSession()
    try:
        image, _ = session.decode(path, frame_index, backend=backend)
        return image
    finally:
        session.close()


def _raise_if_decode_interrupted() -> None:
    if _current_thread_interrupted():
        raise InterruptedError(QCoreApplication.translate(
            "CaptureMessages",
            "Декодирование кадра отменено",
        ))


def _current_thread_interrupted() -> bool:
    thread = QThread.currentThread()
    return bool(thread is not None and thread.isInterruptionRequested())
