"""Bounded, generation-aware video frame decode scheduling for Capture."""

from __future__ import annotations

import logging
import time
from collections import OrderedDict
from pathlib import Path
from typing import TYPE_CHECKING, Callable

from PySide6.QtCore import QCoreApplication, QObject, Qt, QThread, QTimer, Signal, Slot
from PySide6.QtGui import QPixmap

from .media_import import VideoFrameDecodeResult, VideoFrameDecodeWorker

if TYPE_CHECKING:
    from ..domain.frame_manager import FrameManager

logger = logging.getLogger(__name__)
_DETACHED_CLEANUP_JOBS: list[tuple[QThread, QObject | None]] = []
_LIVE_VIDEO_DECODE_JOBS: list[tuple[QThread, QObject | None]] = []
_VIDEO_PREFETCH_SLOW_DECODE_MS = 80.0
_VIDEO_PREFETCH_BACKPRESSURE_MS = 750


def _elapsed_ms(start: float) -> float:
    return (time.perf_counter() - start) * 1000.0


def _path_label(path: object) -> str:
    value = str(path or "").strip()
    if not value:
        return ""
    return Path(value).name or value


def _hold_running_job(thread: QThread, worker: QObject | None) -> None:
    """Keep unparented native decode objects alive until their QThread exits."""
    job = (thread, worker)
    _LIVE_VIDEO_DECODE_JOBS.append(job)

    def _release_running_job() -> None:
        try:
            _LIVE_VIDEO_DECODE_JOBS.remove(job)
        except ValueError:
            pass

    thread.finished.connect(_release_running_job)


def _detach_running_job(thread: QThread | None, worker: QObject | None) -> None:
    if thread is None:
        return
    try:
        thread.setParent(None)
    except RuntimeError:
        return
    job = (thread, worker)
    if job not in _DETACHED_CLEANUP_JOBS:
        _DETACHED_CLEANUP_JOBS.append(job)

    def _release_detached_job() -> None:
        try:
            _DETACHED_CLEANUP_JOBS.remove(job)
        except ValueError:
            pass

    thread.finished.connect(_release_detached_job)
    if thread.isFinished():
        _release_detached_job()


class VideoFrameScheduler(QObject):
    """Owns preview and prefetch decoder lanes plus external-frame UI state."""

    _video_decode_requested = Signal(object)
    _video_prefetch_decode_requested = Signal(object)
    preview_updated = Signal(object)
    error_occurred = Signal(str)
    external_frame_state_changed = Signal(object)
    external_frame_ready = Signal(int)

    MAX_VIDEO_PREFETCH_REQUESTS = 2

    def __init__(
        self,
        frame_manager: "FrameManager",
        backend_provider: Callable[[], str],
        parent: QObject | None = None,
    ) -> None:
        super().__init__(parent)
        self.frame_manager = frame_manager
        self._backend_provider = backend_provider
        self._closed = False
        self._external_frame_states: dict[int, dict[str, object]] = {}
        self._video_request_id = 0
        self._latest_preview_request_id = 0
        self._video_decode_job_id = 0
        self._video_decode_thread: QThread | None = None
        self._video_decode_worker: VideoFrameDecodeWorker | None = None
        self._video_decode_active_request: dict[str, object] | None = None
        self._video_decode_active_job_id: int | None = None
        self._video_decode_active_frame_index: int | None = None
        self._video_decode_active_update_preview = False
        self._video_decode_completed_job_id: int | None = None
        self._video_prefetch_decode_thread: QThread | None = None
        self._video_prefetch_decode_worker: VideoFrameDecodeWorker | None = None
        self._video_prefetch_decode_active_request: dict[str, object] | None = None
        self._video_prefetch_decode_active_job_id: int | None = None
        self._video_prefetch_decode_active_frame_index: int | None = None
        self._video_prefetch_decode_completed_job_id: int | None = None
        self._video_prefetch_backpressure_until = 0.0
        self._video_prefetch_backpressure_reason = ""
        self._video_decode_pending_request: dict[str, object] | None = None
        self._video_decode_prefetch_requests: OrderedDict[int, dict[str, object]] = OrderedDict()
        self._video_decode_interrupted_job_ids: set[int] = set()
        self._video_decode_start_timer = QTimer(self)
        self._video_decode_start_timer.setSingleShot(True)
        self._video_decode_start_timer.timeout.connect(self._start_next_video_decode)

    @staticmethod
    def _safe_int(value: object, *, default: int = 0) -> int:
        try:
            return int(value)
        except (TypeError, ValueError):
            return default

    def clear_frame_states(self) -> None:
        self._external_frame_states.clear()

    def mark_frame_ready(self, frame_index: int) -> None:
        generation = self._current_source_generation()
        self._set_external_frame_state(frame_index, "ready")
        if not self._closed and self._current_source_generation() == generation:
            self.external_frame_ready.emit(max(0, int(frame_index)))

    def cancel(self, *, timeout_ms: int = 0, emit_state: bool = True) -> None:
        self._cancel_video_frame_request(timeout_ms=timeout_ms, emit_state=emit_state)

    def cleanup(self) -> None:
        if self._closed:
            return
        self._closed = True
        self._cancel_video_frame_request(timeout_ms=5000, emit_state=False)

    def _set_external_frame_state(
        self,
        frame_index: int,
        state: str,
        *,
        request: dict[str, object] | None = None,
        error: str = "",
    ) -> None:
        normalized_frame = max(0, int(frame_index))
        request_generation = (
            self._safe_int(request.get("source_generation"), default=-1)
            if request
            else -1
        )
        current_generation = self._current_source_generation()
        if request_generation >= 0 and request_generation != current_generation:
            logger.debug(
                "external_frame_state.suppressed_stale_generation frame=%s "
                "state=%s request_generation=%s current_generation=%s "
                "request_id=%s purpose=%s",
                normalized_frame,
                state,
                request_generation,
                current_generation,
                request.get("request_id") if request else "",
                request.get("purpose") if request else "",
            )
            return
        payload: dict[str, object] = {
            "frame_index": normalized_frame,
            "state": str(state or "unknown"),
            "error": str(error or ""),
            "source_generation": current_generation,
        }
        if request:
            payload.update(
                {
                    "request_id": self._safe_int(
                        request.get("request_id"),
                        default=0,
                    ),
                    "source_generation": self._safe_int(
                        request.get("source_generation"),
                        default=current_generation,
                    ),
                    "purpose": str(request.get("purpose") or ""),
                    "update_preview": bool(request.get("update_preview")),
                    "source_path": str(request.get("source_path") or ""),
                    "local_frame_index": self._safe_int(
                        request.get("local_frame_index"),
                        default=0,
                    ),
                    "global_frame_index": self._safe_int(
                        request.get("global_frame_index"),
                        default=normalized_frame,
                    ),
                    "clip_id": str(request.get("clip_id") or ""),
                    "asset_id": str(request.get("asset_id") or ""),
                }
            )
        self._external_frame_states[normalized_frame] = payload
        if self._closed:
            return
        self.external_frame_state_changed.emit(dict(payload))

    def get_external_frame_state(self, frame_index: int) -> dict[str, object]:
        normalized_frame = max(0, int(frame_index))
        return dict(
            self._external_frame_states.get(
                normalized_frame,
                {
                    "frame_index": normalized_frame,
                    "state": "unknown",
                    "error": "",
                },
            )
        )

    def _current_source_generation(self) -> int:
        return self._safe_int(
            getattr(self.frame_manager, "external_source_generation", 0),
            default=0,
        )

    def _request_is_current(self, request: dict[str, object]) -> bool:
        if self._closed:
            return False
        generation = self._safe_int(
            request.get("source_generation"), default=self._current_source_generation(),
        )
        if generation != self._current_source_generation():
            return False
        request_id = self._safe_int(request.get("request_id"), default=0)
        return (
            not request.get("update_preview") or request_id <= 0
            or request_id == self._latest_preview_request_id
        )

    def _prepare_video_request(
        self,
        request: dict[str, object],
        *,
        update_preview: bool,
        force_new_request_id: bool,
    ) -> dict[str, object]:
        prepared = dict(request)
        request_id = self._safe_int(prepared.get("request_id"), default=0)
        if force_new_request_id or request_id <= 0:
            self._video_request_id += 1
            request_id = self._video_request_id
        prepared["request_id"] = request_id
        prepared["source_generation"] = self._current_source_generation()
        prepared["update_preview"] = bool(update_preview)
        prepared["purpose"] = "preview" if update_preview else str(
            prepared.get("purpose") or "thumbnail"
        )
        return prepared

    def _active_video_request_for_state(
        self,
        fallback: dict[str, object] | None = None,
    ) -> dict[str, object]:
        if self._video_decode_active_request is not None:
            return dict(self._video_decode_active_request)
        request = dict(fallback or {})
        if self._video_decode_active_job_id is not None:
            request["job_id"] = self._video_decode_active_job_id
        if self._video_decode_active_frame_index is not None:
            request["global_frame_index"] = self._video_decode_active_frame_index
        request["update_preview"] = bool(self._video_decode_active_update_preview)
        request.setdefault("source_generation", self._current_source_generation())
        return request

    def _active_prefetch_video_request_for_state(
        self,
        fallback: dict[str, object] | None = None,
    ) -> dict[str, object]:
        if self._video_prefetch_decode_active_request is not None:
            return dict(self._video_prefetch_decode_active_request)
        request = dict(fallback or {})
        if self._video_prefetch_decode_active_job_id is not None:
            request["job_id"] = self._video_prefetch_decode_active_job_id
        if self._video_prefetch_decode_active_frame_index is not None:
            request["global_frame_index"] = self._video_prefetch_decode_active_frame_index
        request["update_preview"] = bool(request.get("update_preview", False))
        request.setdefault("purpose", "thumbnail")
        request.setdefault("source_generation", self._current_source_generation())
        return request

    def _has_any_active_video_decode(self) -> bool:
        return (
            self._video_decode_active_job_id is not None
            or self._video_prefetch_decode_active_job_id is not None
        )

    def _has_preview_decode_pressure(self) -> bool:
        return bool(
            self._video_decode_pending_request is not None
            or (
                self._video_decode_active_job_id is not None
                and self._video_decode_active_update_preview
            )
        )

    def _video_prefetch_backpressure_remaining_ms(self) -> int:
        remaining = self._video_prefetch_backpressure_until - time.monotonic()
        if remaining <= 0.0:
            return 0
        return max(1, int(remaining * 1000.0))

    def _has_video_prefetch_backpressure(self) -> bool:
        return self._video_prefetch_backpressure_remaining_ms() > 0

    @staticmethod
    def _video_decode_work_ms(result: VideoFrameDecodeResult) -> float:
        metric_total = (
            max(0.0, float(result.seek_ms))
            + max(0.0, float(result.grab_ms))
            + max(0.0, float(result.read_ms))
            + max(0.0, float(result.convert_ms))
        )
        if metric_total > 0.0:
            return metric_total
        return max(0.0, float(result.total_ms) - max(0.0, float(result.open_ms)))

    def _set_video_prefetch_backpressure(
        self,
        reason: str,
        *,
        decode_work_ms: float,
        total_ms: float,
        lane: str,
        frame_index: int,
        job_id: int,
        request_id: int,
    ) -> None:
        now = time.monotonic()
        until = now + (_VIDEO_PREFETCH_BACKPRESSURE_MS / 1000.0)
        previous_remaining_ms = self._video_prefetch_backpressure_remaining_ms()
        self._video_prefetch_backpressure_until = max(
            self._video_prefetch_backpressure_until,
            until,
        )
        self._video_prefetch_backpressure_reason = str(reason or "unknown")
        logger.warning(
            "Video prefetch backpressure enabled: reason=%s lane=%s job_id=%s "
            "request_id=%s frame=%s decode_work_ms=%.1f total_ms=%.1f "
            "cooldown_ms=%s previous_remaining_ms=%s queued_prefetch=%s "
            "preview_pressure=%s",
            self._video_prefetch_backpressure_reason,
            lane,
            job_id,
            request_id,
            frame_index,
            decode_work_ms,
            total_ms,
            _VIDEO_PREFETCH_BACKPRESSURE_MS,
            previous_remaining_ms,
            len(self._video_decode_prefetch_requests),
            self._has_preview_decode_pressure(),
        )

    def _apply_video_prefetch_backpressure_from_result(
        self,
        result: VideoFrameDecodeResult,
        *,
        lane: str,
        request_id: int,
    ) -> None:
        if not result.success:
            return
        decode_work_ms = self._video_decode_work_ms(result)
        if decode_work_ms < _VIDEO_PREFETCH_SLOW_DECODE_MS:
            return
        reason = "slow_prefetch_decode" if lane == "prefetch" else "slow_preview_decode"
        self._set_video_prefetch_backpressure(
            reason,
            decode_work_ms=decode_work_ms,
            total_ms=float(result.total_ms),
            lane=lane,
            frame_index=result.global_frame_index,
            job_id=result.job_id,
            request_id=request_id,
        )

    def _schedule_video_decode_start_if_pending(self) -> None:
        if self._closed:
            return
        if self._video_decode_pending_request is not None:
            self._video_decode_start_timer.start(0)
            return
        if not self._video_decode_prefetch_requests:
            return
        remaining_ms = self._video_prefetch_backpressure_remaining_ms()
        if remaining_ms > 0:
            logger.debug(
                "Video prefetch decode start delayed by backpressure: "
                "remaining_ms=%s reason=%s queued_prefetch=%s",
                remaining_ms,
                self._video_prefetch_backpressure_reason,
                len(self._video_decode_prefetch_requests),
            )
            self._video_decode_start_timer.start(remaining_ms)
            return
        self._video_decode_start_timer.start(0)

    def _promote_external_frame_image_cache(
        self,
        frame_index: int,
        *,
        source_generation: int | None = None,
    ) -> QPixmap | None:
        promoter = getattr(
            self.frame_manager,
            "promote_cached_external_frame_image",
            None,
        )
        if callable(promoter):
            return promoter(
                int(frame_index),
                source_generation=source_generation,
            )
        image_getter = getattr(
            self.frame_manager,
            "get_cached_external_frame_image",
            None,
        )
        if not callable(image_getter):
            return None
        image = image_getter(int(frame_index))
        if image is None or image.isNull():
            return None
        pixmap = QPixmap.fromImage(image)
        if pixmap.isNull():
            logger.error(
                "Failed to promote external frame image cache to pixmap: frame=%s",
                int(frame_index),
            )
            return None
        cache = getattr(self.frame_manager, "cache_external_frame", None)
        if callable(cache):
            cache(
                int(frame_index),
                pixmap,
                source_generation=source_generation,
                preserve_image_cache=True,
            )
        return pixmap

    def _serve_cached_video_frame(
        self,
        normalized_frame: int,
        request: dict[str, object],
        *,
        update_preview: bool,
        request_started: float,
    ) -> bool:
        cached_getter = getattr(self.frame_manager, "get_cached_external_frame", None)
        cached = cached_getter(normalized_frame) if callable(cached_getter) else None
        cache_source = "pixmap"
        if cached is None or cached.isNull():
            cached = self._promote_external_frame_image_cache(
                normalized_frame,
                source_generation=self._current_source_generation(),
            )
            cache_source = "image"
        if cached is None or cached.isNull():
            return False
        ready_request = self._prepare_video_request(
            dict(request),
            update_preview=update_preview,
            force_new_request_id=True,
        )
        if update_preview:
            self._latest_preview_request_id = self._safe_int(
                ready_request.get("request_id"),
                default=self._latest_preview_request_id,
            )
        self._set_external_frame_state(
            normalized_frame,
            "ready",
            request=ready_request,
        )
        if update_preview and self._request_is_current(ready_request):
            self.preview_updated.emit(cached)
        logger.debug(
            "video_frame_request.cache_hit frame=%s source=%s update_preview=%s "
            "request_id=%s generation=%s pixmap=%sx%s elapsed_ms=%.1f",
            normalized_frame,
            cache_source,
            update_preview,
            ready_request.get("request_id"),
            ready_request.get("source_generation"),
            cached.width(),
            cached.height(),
            _elapsed_ms(request_started),
        )
        return True

    def request_external_frame(self, frame_index: int) -> bool:
        return self._request_video_frame(
            frame_index,
            update_preview=True,
        )

    def request_external_thumbnail_frame(self, frame_index: int) -> bool:
        return self._request_video_frame(
            frame_index,
            update_preview=False,
        )

    def _request_video_frame(
        self,
        frame_index: int,
        *,
        update_preview: bool,
    ) -> bool:
        request_started = time.perf_counter()
        if self._closed:
            logger.debug(
                "video_frame_request.ignored_cleanup frame=%s update_preview=%s",
                frame_index,
                update_preview,
            )
            return False
        normalized_frame = max(0, int(frame_index))
        request_getter = getattr(self.frame_manager, "video_frame_request_for_index", None)
        if not callable(request_getter):
            logger.debug(
                "video_frame_request.no_request_getter frame=%s update_preview=%s "
                "elapsed_ms=%.1f",
                normalized_frame,
                update_preview,
                _elapsed_ms(request_started),
            )
            return False
        request = request_getter(normalized_frame)
        if not request:
            logger.debug(
                "video_frame_request.not_video_frame frame=%s update_preview=%s "
                "elapsed_ms=%.1f",
                normalized_frame,
                update_preview,
                _elapsed_ms(request_started),
            )
            return False
        logger.debug(
            "video_frame_request.start frame=%s local=%s update_preview=%s "
            "generation=%s preview_active_job=%s preview_active_frame=%s "
            "prefetch_active_job=%s prefetch_active_frame=%s pending_preview=%s "
            "prefetch_count=%s latest_preview_request=%s",
            normalized_frame,
            request.get("local_frame_index"),
            update_preview,
            self._current_source_generation(),
            self._video_decode_active_job_id,
            self._video_decode_active_frame_index,
            self._video_prefetch_decode_active_job_id,
            self._video_prefetch_decode_active_frame_index,
            self._pending_preview_frame(),
            len(self._video_decode_prefetch_requests),
            self._latest_preview_request_id,
        )

        if self._serve_cached_video_frame(
            normalized_frame,
            dict(request),
            update_preview=update_preview,
            request_started=request_started,
        ):
            return True

        if update_preview:
            self._discard_prefetch_requests(except_frame=normalized_frame)
            self._interrupt_active_prefetch_for_preview(normalized_frame)

        if (
            self._video_decode_active_job_id is not None
            and self._video_decode_active_frame_index == normalized_frame
        ):
            active_request = self._active_video_request_for_state(dict(request))
            if update_preview:
                self._video_decode_active_update_preview = True
                active_request["update_preview"] = True
                active_request["purpose"] = "preview"
                active_request.setdefault(
                    "source_generation",
                    self._current_source_generation(),
                )
                active_request_id = self._safe_int(
                    active_request.get("request_id"),
                    default=0,
                )
                if active_request_id > 0:
                    self._latest_preview_request_id = active_request_id
                if self._video_decode_active_request is not None:
                    self._video_decode_active_request.update(active_request)
            self._set_external_frame_state(
                normalized_frame,
                "decoding",
                request=active_request,
            )
            logger.debug(
                "video_frame_request.active_decode frame=%s job_id=%s update_preview=%s "
                "request_id=%s generation=%s elapsed_ms=%.1f",
                normalized_frame,
                self._video_decode_active_job_id,
                update_preview,
                active_request.get("request_id"),
                active_request.get("source_generation"),
                _elapsed_ms(request_started),
            )
            return True

        if (
            self._video_prefetch_decode_active_job_id is not None
            and self._video_prefetch_decode_active_frame_index == normalized_frame
        ):
            active_request = self._active_prefetch_video_request_for_state(dict(request))
            if update_preview:
                active_request["update_preview"] = True
                active_request["purpose"] = "preview"
                active_request.setdefault(
                    "source_generation",
                    self._current_source_generation(),
                )
                active_request_id = self._safe_int(
                    active_request.get("request_id"),
                    default=0,
                )
                if active_request_id > 0:
                    self._latest_preview_request_id = active_request_id
                if self._video_prefetch_decode_active_request is not None:
                    self._video_prefetch_decode_active_request.update(active_request)
                active_job_id = self._video_prefetch_decode_active_job_id
                if active_job_id is not None:
                    self._video_decode_interrupted_job_ids.discard(active_job_id)
            self._set_external_frame_state(
                normalized_frame,
                "decoding",
                request=active_request,
            )
            logger.debug(
                "video_frame_request.active_prefetch_decode frame=%s job_id=%s "
                "promoted_to_preview=%s request_id=%s generation=%s elapsed_ms=%.1f",
                normalized_frame,
                self._video_prefetch_decode_active_job_id,
                update_preview,
                active_request.get("request_id"),
                active_request.get("source_generation"),
                _elapsed_ms(request_started),
            )
            return True

        pending_preview_frame = self._pending_preview_frame()
        if pending_preview_frame == normalized_frame:
            pending_request = dict(self._video_decode_pending_request or request)
            if update_preview:
                pending_request["update_preview"] = True
                pending_request["purpose"] = "preview"
                pending_request_id = self._safe_int(
                    pending_request.get("request_id"),
                    default=0,
                )
                if pending_request_id > 0:
                    self._latest_preview_request_id = pending_request_id
            self._set_external_frame_state(
                normalized_frame,
                "queued",
                request=pending_request,
            )
            logger.debug(
                "video_frame_request.pending_preview frame=%s update_preview=%s "
                "request_id=%s generation=%s elapsed_ms=%.1f",
                normalized_frame,
                update_preview,
                pending_request.get("request_id"),
                pending_request.get("source_generation"),
                _elapsed_ms(request_started),
            )
            return True
        if normalized_frame in self._video_decode_prefetch_requests:
            existing_request = self._video_decode_prefetch_requests.get(
                normalized_frame,
                {},
            )
            if update_preview:
                self._video_decode_prefetch_requests.pop(normalized_frame, None)
                promoted_request = self._prepare_video_request(
                    dict(existing_request or request),
                    update_preview=True,
                    force_new_request_id=True,
                )
                self._queue_preview_request(promoted_request)
                state_request = promoted_request
            else:
                self._video_decode_prefetch_requests.move_to_end(normalized_frame)
                state_request = dict(existing_request)
            self._set_external_frame_state(
                normalized_frame,
                "queued",
                request=state_request,
            )
            self._start_next_video_decode()
            logger.debug(
                "video_frame_request.prefetch_promoted frame=%s update_preview=%s "
                "request_id=%s generation=%s decode_active=%s prefetch_count=%s "
                "elapsed_ms=%.1f",
                normalized_frame,
                update_preview,
                state_request.get("request_id"),
                state_request.get("source_generation"),
                self._has_any_active_video_decode(),
                len(self._video_decode_prefetch_requests),
                _elapsed_ms(request_started),
            )
            return True

        if not update_preview:
            if self._has_preview_decode_pressure():
                logger.debug(
                    "video_frame_request.thumbnail_suppressed_preview_pressure "
                    "frame=%s active_job=%s active_frame=%s pending_preview=%s "
                    "elapsed_ms=%.1f",
                    normalized_frame,
                    self._video_decode_active_job_id,
                    self._video_decode_active_frame_index,
                    self._pending_preview_frame(),
                    _elapsed_ms(request_started),
                )
                return False
            backpressure_remaining_ms = (
                self._video_prefetch_backpressure_remaining_ms()
            )
            if backpressure_remaining_ms > 0:
                logger.debug(
                    "video_frame_request.thumbnail_suppressed_backpressure "
                    "frame=%s remaining_ms=%s reason=%s queued_prefetch=%s "
                    "elapsed_ms=%.1f",
                    normalized_frame,
                    backpressure_remaining_ms,
                    self._video_prefetch_backpressure_reason,
                    len(self._video_decode_prefetch_requests),
                    _elapsed_ms(request_started),
                )
                return False
            thumbnail_request = self._prepare_video_request(
                dict(request),
                update_preview=False,
                force_new_request_id=True,
            )
            self._queue_prefetch_request(thumbnail_request)
            self._set_external_frame_state(
                normalized_frame,
                "queued",
                request=thumbnail_request,
            )
            self._start_next_video_decode()
            logger.debug(
                "video_frame_request.prefetch_queued frame=%s decode_active=%s "
                "request_id=%s generation=%s prefetch_count=%s elapsed_ms=%.1f",
                normalized_frame,
                self._has_any_active_video_decode(),
                thumbnail_request.get("request_id"),
                thumbnail_request.get("source_generation"),
                len(self._video_decode_prefetch_requests),
                _elapsed_ms(request_started),
            )
            return True

        preview_request = self._prepare_video_request(
            dict(request),
            update_preview=True,
            force_new_request_id=True,
        )
        if (
            self._video_decode_active_job_id is not None
            and self._video_decode_active_update_preview
            and self._video_decode_active_frame_index != normalized_frame
        ):
            active_request = self._active_video_request_for_state()
            active_frame = self._safe_int(
                active_request.get("global_frame_index"),
                default=self._video_decode_active_frame_index or -1,
            )
            if active_frame >= 0:
                self._set_external_frame_state(
                    active_frame,
                    "stale",
                    request=active_request,
                )
        self._queue_preview_request(preview_request)
        self._set_external_frame_state(
            normalized_frame,
            "queued",
            request=preview_request,
        )
        self._start_next_video_decode()
        logger.debug(
            "video_frame_request.preview_queued frame=%s decode_active=%s "
            "request_id=%s generation=%s pending_preview=%s prefetch_count=%s "
            "elapsed_ms=%.1f",
            normalized_frame,
            self._has_any_active_video_decode(),
            preview_request.get("request_id"),
            preview_request.get("source_generation"),
            self._pending_preview_frame(),
            len(self._video_decode_prefetch_requests),
            _elapsed_ms(request_started),
        )
        return True

    def _pending_preview_frame(self) -> int:
        if self._video_decode_pending_request is None:
            return -1
        return self._safe_int(
            self._video_decode_pending_request.get("global_frame_index"),
            default=-1,
        )

    def _queue_preview_request(self, request: dict[str, object]) -> None:
        request = dict(request)
        request["update_preview"] = True
        request["purpose"] = "preview"
        request.setdefault("source_generation", self._current_source_generation())
        request_id = self._safe_int(request.get("request_id"), default=0)
        if request_id <= 0:
            request = self._prepare_video_request(
                request,
                update_preview=True,
                force_new_request_id=True,
            )
            request_id = self._safe_int(request.get("request_id"), default=0)
        self._latest_preview_request_id = request_id
        previous_pending = self._video_decode_pending_request
        if previous_pending is not None:
            previous_frame = self._safe_int(
                previous_pending.get("global_frame_index"),
                default=-1,
            )
            new_frame = self._safe_int(request.get("global_frame_index"), default=-1)
            if previous_frame >= 0 and previous_frame != new_frame:
                self._set_external_frame_state(
                    previous_frame,
                    "stale",
                    request=previous_pending,
                )
        self._video_decode_pending_request = request

    def _queue_prefetch_request(self, request: dict[str, object]) -> None:
        request = dict(request)
        request["update_preview"] = False
        request.setdefault("purpose", "thumbnail")
        request.setdefault("source_generation", self._current_source_generation())
        if self._safe_int(request.get("request_id"), default=0) <= 0:
            request = self._prepare_video_request(
                request,
                update_preview=False,
                force_new_request_id=True,
            )
        frame_index = self._safe_int(request.get("global_frame_index"), default=-1)
        if frame_index < 0:
            return
        self._video_decode_prefetch_requests[frame_index] = request
        self._video_decode_prefetch_requests.move_to_end(frame_index)
        while (
            len(self._video_decode_prefetch_requests)
            > self.MAX_VIDEO_PREFETCH_REQUESTS
        ):
            stale_frame, stale_request = self._video_decode_prefetch_requests.popitem(
                last=False
            )
            self._set_external_frame_state(
                stale_frame,
                "stale",
                request=stale_request,
            )

    def _discard_prefetch_requests(self, *, except_frame: int | None = None) -> None:
        if not self._video_decode_prefetch_requests:
            return
        keep_frame = None if except_frame is None else int(except_frame)
        kept_request: dict[str, object] | None = None
        for frame_index, request in list(self._video_decode_prefetch_requests.items()):
            if keep_frame is not None and int(frame_index) == keep_frame:
                kept_request = request
                continue
            self._set_external_frame_state(frame_index, "stale", request=request)
        self._video_decode_prefetch_requests.clear()
        if keep_frame is not None and kept_request is not None:
            self._video_decode_prefetch_requests[keep_frame] = kept_request

    def _interrupt_active_prefetch_for_preview(self, frame_index: int) -> None:
        if (
            self._video_prefetch_decode_active_job_id is None
            or self._video_prefetch_decode_active_frame_index == int(frame_index)
        ):
            return
        active_job_id = self._video_prefetch_decode_active_job_id
        active_frame = self._video_prefetch_decode_active_frame_index
        active_request = self._active_prefetch_video_request_for_state()
        self._video_decode_interrupted_job_ids.add(active_job_id)
        if active_frame is not None:
            self._set_external_frame_state(
                active_frame,
                "stale",
                request=active_request,
            )
        logger.debug(
            "Video prefetch decode interrupted by preview request: "
            "job_id=%s request_id=%s generation=%s active_frame=%s preview_frame=%s",
            active_job_id,
            active_request.get("request_id"),
            active_request.get("source_generation"),
            active_frame,
            frame_index,
        )

    def _ensure_video_decode_worker(self) -> bool:
        if self._closed:
            return False
        if (
            self._video_decode_thread is not None
            and self._video_decode_worker is not None
            and self._video_decode_thread.isRunning()
        ):
            return True
        if self._video_decode_thread is not None:
            logger.error(
                "Video decode worker thread was present but not running; recreating"
            )
            self._video_decode_thread = None
            self._video_decode_worker = None
        thread = QThread()
        worker = VideoFrameDecodeWorker()
        _hold_running_job(thread, worker)
        self.destroyed.connect(thread.requestInterruption)
        self.destroyed.connect(thread.quit)
        worker.moveToThread(thread)
        self._video_decode_requested.connect(worker.decode)
        worker.finished.connect(self._on_video_frame_decode_finished)
        thread.finished.connect(
            worker.close_session,
            Qt.ConnectionType.DirectConnection,
        )
        thread.finished.connect(worker.deleteLater)
        thread.finished.connect(thread.deleteLater)
        thread.finished.connect(self._on_video_decode_thread_finished)
        self._video_decode_thread = thread
        self._video_decode_worker = worker
        logger.debug("Video decode persistent worker starting")
        thread.start()
        return True

    def _ensure_video_prefetch_decode_worker(self) -> bool:
        if self._closed:
            return False
        if (
            self._video_prefetch_decode_thread is not None
            and self._video_prefetch_decode_worker is not None
            and self._video_prefetch_decode_thread.isRunning()
        ):
            return True
        if self._video_prefetch_decode_thread is not None:
            logger.error(
                "Video prefetch decode worker thread was present but not running; recreating"
            )
            self._video_prefetch_decode_thread = None
            self._video_prefetch_decode_worker = None
        thread = QThread()
        worker = VideoFrameDecodeWorker()
        _hold_running_job(thread, worker)
        self.destroyed.connect(thread.requestInterruption)
        self.destroyed.connect(thread.quit)
        worker.moveToThread(thread)
        self._video_prefetch_decode_requested.connect(worker.decode)
        worker.finished.connect(self._on_video_frame_decode_finished)
        thread.finished.connect(
            worker.close_session,
            Qt.ConnectionType.DirectConnection,
        )
        thread.finished.connect(worker.deleteLater)
        thread.finished.connect(thread.deleteLater)
        thread.finished.connect(self._on_video_prefetch_decode_thread_finished)
        self._video_prefetch_decode_thread = thread
        self._video_prefetch_decode_worker = worker
        logger.debug("Video prefetch decode persistent worker starting")
        thread.start()
        return True

    def _start_video_decode_request(
        self,
        request: dict[str, object],
        *,
        lane: str,
    ) -> None:
        ensure_worker = (
            self._ensure_video_decode_worker
            if lane == "preview"
            else self._ensure_video_prefetch_decode_worker
        )
        if not ensure_worker():
            return
        self._video_decode_job_id += 1
        job_id = self._video_decode_job_id
        backend = str(self._backend_provider() or "auto")
        decode_payload = {
            "job_id": job_id,
            "source_path": str(request.get("source_path") or ""),
            "global_frame_index": self._safe_int(
                request.get("global_frame_index"),
                default=0,
            ),
            "local_frame_index": self._safe_int(
                request.get("local_frame_index"),
                default=0,
            ),
            "backend": backend,
            "request_id": self._safe_int(request.get("request_id"), default=0),
            "source_generation": self._safe_int(
                request.get("source_generation"),
                default=self._current_source_generation(),
            ),
            "purpose": str(request.get("purpose") or ""),
        }
        active_frame = self._safe_int(
            request.get("global_frame_index"),
            default=-1,
        )
        if lane == "preview":
            self._video_decode_active_request = dict(request)
            self._video_decode_active_job_id = job_id
            self._video_decode_active_frame_index = active_frame
            self._video_decode_active_update_preview = bool(request.get("update_preview"))
        else:
            self._video_prefetch_decode_active_request = dict(request)
            self._video_prefetch_decode_active_job_id = job_id
            self._video_prefetch_decode_active_frame_index = active_frame
        if active_frame >= 0:
            self._set_external_frame_state(
                active_frame,
                "decoding",
                request=dict(request),
            )
        logger.debug(
            "Video frame decode scheduled: lane=%s job_id=%s request_id=%s "
            "generation=%s purpose=%s source=%s global_frame=%s local_frame=%s "
            "update_preview=%s",
            lane,
            job_id,
            request.get("request_id"),
            request.get("source_generation"),
            request.get("purpose"),
            _path_label(request.get("source_path")),
            request.get("global_frame_index"),
            request.get("local_frame_index"),
            bool(request.get("update_preview")),
        )
        if lane == "preview":
            self._video_decode_requested.emit(decode_payload)
        else:
            self._video_prefetch_decode_requested.emit(decode_payload)

    def _drop_stale_video_decode_requests_before_start(self) -> None:
        current_generation = self._current_source_generation()
        dropped_preview = 0
        dropped_prefetch = 0
        pending_request = self._video_decode_pending_request
        if pending_request is not None:
            pending_generation = self._safe_int(
                pending_request.get("source_generation"),
                default=current_generation,
            )
            pending_request_id = self._safe_int(
                pending_request.get("request_id"),
                default=0,
            )
            if (
                pending_generation != current_generation
                or (
                    pending_request_id > 0
                    and pending_request_id != self._latest_preview_request_id
                )
            ):
                pending_frame = self._safe_int(
                    pending_request.get("global_frame_index"),
                    default=-1,
                )
                if pending_frame >= 0:
                    self._set_external_frame_state(
                        pending_frame,
                        "stale",
                        request=pending_request,
                    )
                self._video_decode_pending_request = None
                dropped_preview = 1

        for frame_index, request in list(self._video_decode_prefetch_requests.items()):
            request_generation = self._safe_int(
                request.get("source_generation"),
                default=current_generation,
            )
            if request_generation == current_generation:
                continue
            self._video_decode_prefetch_requests.pop(frame_index, None)
            self._set_external_frame_state(frame_index, "stale", request=request)
            dropped_prefetch += 1

        if dropped_preview or dropped_prefetch:
            logger.debug(
                "Video decode queue pruned before start: generation=%s "
                "dropped_preview=%s dropped_prefetch=%s pending_preview=%s "
                "prefetch_count=%s latest_preview_request=%s",
                current_generation,
                dropped_preview,
                dropped_prefetch,
                self._pending_preview_frame(),
                len(self._video_decode_prefetch_requests),
                self._latest_preview_request_id,
            )

    def _start_next_video_decode(self) -> None:
        if self._closed:
            self._video_decode_pending_request = None
            self._video_decode_prefetch_requests.clear()
            return
        self._drop_stale_video_decode_requests_before_start()
        if (
            self._video_decode_active_job_id is None
            and self._video_decode_pending_request is not None
        ):
            preview_request = dict(self._video_decode_pending_request)
            preview_request["update_preview"] = True
            self._video_decode_pending_request = None
            self._start_video_decode_request(preview_request, lane="preview")

        if (
            self._video_prefetch_decode_active_job_id is not None
            or self._has_preview_decode_pressure()
        ):
            return

        prefetch_backpressure_remaining_ms = (
            self._video_prefetch_backpressure_remaining_ms()
        )
        if (
            self._video_decode_prefetch_requests
            and prefetch_backpressure_remaining_ms > 0
        ):
            logger.debug(
                "Video prefetch decode held by backpressure before start: "
                "remaining_ms=%s reason=%s queued_prefetch=%s",
                prefetch_backpressure_remaining_ms,
                self._video_prefetch_backpressure_reason,
                len(self._video_decode_prefetch_requests),
            )
            self._video_decode_start_timer.start(prefetch_backpressure_remaining_ms)
            return

        if self._video_decode_prefetch_requests:
            _frame_index, request = self._video_decode_prefetch_requests.popitem(
                last=False
            )
            request = dict(request)
            request["update_preview"] = bool(request.get("update_preview", False))
            self._start_video_decode_request(request, lane="prefetch")
            return
        if self._video_decode_pending_request is not None:
            request = dict(self._video_decode_pending_request)
            request["update_preview"] = True
            self._video_decode_pending_request = None
            self._start_video_decode_request(request, lane="preview")

    def _complete_video_decode_result(self, job_id: int) -> None:
        if job_id == self._video_decode_active_job_id:
            self._video_decode_active_request = None
            self._video_decode_active_job_id = None
            self._video_decode_active_frame_index = None
            self._video_decode_active_update_preview = False
            self._video_decode_completed_job_id = None
        elif job_id == self._video_prefetch_decode_active_job_id:
            self._video_prefetch_decode_active_request = None
            self._video_prefetch_decode_active_job_id = None
            self._video_prefetch_decode_active_frame_index = None
            self._video_prefetch_decode_completed_job_id = None
        else:
            return
        self._schedule_video_decode_start_if_pending()

    @Slot(object)
    def _on_video_frame_decode_finished(self, result: VideoFrameDecodeResult) -> None:
        if result.job_id == self._video_decode_active_job_id:
            active_request = dict(self._video_decode_active_request or {})
            lane = "preview"
        elif result.job_id == self._video_prefetch_decode_active_job_id:
            active_request = dict(self._video_prefetch_decode_active_request or {})
            lane = "prefetch"
        else:
            logger.info(
                "Stale video frame decode ignored: job_id=%s preview_active=%s "
                "prefetch_active=%s request_id=%s generation=%s purpose=%s",
                result.job_id,
                self._video_decode_active_job_id,
                self._video_prefetch_decode_active_job_id,
                result.request_id,
                result.source_generation,
                result.purpose,
            )
            self._set_external_frame_state(
                result.global_frame_index,
                "stale",
                request={
                    "request_id": result.request_id,
                    "source_generation": result.source_generation,
                    "purpose": result.purpose,
                    "global_frame_index": result.global_frame_index,
                    "local_frame_index": result.local_frame_index,
                    "source_path": result.source_path,
                },
            )
            return

        def result_is_current() -> bool:
            return (
                result.job_id in (
                    self._video_decode_active_job_id,
                    self._video_prefetch_decode_active_job_id,
                )
                and self._request_is_current(active_request)
            )

        if lane == "preview":
            self._video_decode_completed_job_id = result.job_id
        else:
            self._video_prefetch_decode_completed_job_id = result.job_id
        active_generation = self._safe_int(
            active_request.get("source_generation"),
            default=self._current_source_generation(),
        )
        result_generation = self._safe_int(
            result.source_generation,
            default=active_generation,
        )
        active_request_id = self._safe_int(
            active_request.get("request_id"),
            default=0,
        )
        result_request_id = self._safe_int(result.request_id, default=0)
        result_purpose = str(result.purpose or active_request.get("purpose") or "")
        if result_generation != self._current_source_generation():
            logger.info(
                "Video decode result ignored from stale source generation: "
                "lane=%s job_id=%s request_id=%s frame=%s result_generation=%s "
                "current_generation=%s purpose=%s",
                lane,
                result.job_id,
                result_request_id,
                result.global_frame_index,
                result_generation,
                self._current_source_generation(),
                result_purpose,
            )
            self._set_external_frame_state(
                result.global_frame_index,
                "stale",
                request={
                    **active_request,
                    "request_id": result_request_id,
                    "source_generation": result_generation,
                    "purpose": result_purpose,
                    "global_frame_index": result.global_frame_index,
                    "local_frame_index": result.local_frame_index,
                    "source_path": result.source_path,
                },
            )
            self._complete_video_decode_result(result.job_id)
            return
        if (
            result_purpose == "preview"
            and result_request_id > 0
            and result_request_id != self._latest_preview_request_id
        ):
            logger.info(
                "Stale preview video decode result ignored: lane=%s job_id=%s "
                "request_id=%s latest_preview_request_id=%s frame=%s",
                lane,
                result.job_id,
                result_request_id,
                self._latest_preview_request_id,
                result.global_frame_index,
            )
            self._set_external_frame_state(
                result.global_frame_index,
                "stale",
                request={
                    **active_request,
                    "request_id": result_request_id,
                    "source_generation": result_generation,
                    "purpose": result_purpose,
                    "global_frame_index": result.global_frame_index,
                    "local_frame_index": result.local_frame_index,
                    "source_path": result.source_path,
                },
            )
            self._complete_video_decode_result(result.job_id)
            return
        if active_request_id > 0 and result_request_id > 0 and result_request_id != active_request_id:
            logger.info(
                "Video decode result ignored for stale request id: lane=%s job_id=%s "
                "result_request_id=%s active_request_id=%s frame=%s",
                lane,
                result.job_id,
                result_request_id,
                active_request_id,
                result.global_frame_index,
            )
            self._set_external_frame_state(
                result.global_frame_index,
                "stale",
                request={
                    **active_request,
                    "request_id": result_request_id,
                    "source_generation": result_generation,
                    "purpose": result_purpose,
                    "global_frame_index": result.global_frame_index,
                    "local_frame_index": result.local_frame_index,
                    "source_path": result.source_path,
                },
            )
            self._complete_video_decode_result(result.job_id)
            return
        if result.job_id in self._video_decode_interrupted_job_ids:
            self._apply_video_prefetch_backpressure_from_result(
                result,
                lane=lane,
                request_id=result_request_id,
            )
            self._video_decode_interrupted_job_ids.discard(result.job_id)
            logger.debug(
                "Interrupted video prefetch result ignored: lane=%s job_id=%s "
                "request_id=%s frame=%s",
                lane,
                result.job_id,
                result_request_id,
                result.global_frame_index,
            )
            self._set_external_frame_state(
                result.global_frame_index,
                "stale",
                request=active_request,
            )
            self._complete_video_decode_result(result.job_id)
            return
        if not result.success:
            message = QCoreApplication.translate(
                "SourceController",
                "Не удалось декодировать кадр {frame}: {error}",
            ).format(
                frame=result.global_frame_index + 1,
                error=result.error_message,
            )
            logger.error("Failed to decode video frame %s: %s", result.global_frame_index + 1, result.error_message)
            self._set_external_frame_state(
                result.global_frame_index,
                "failed",
                request=active_request,
                error=message,
            )
            if (
                result_is_current()
                and result.global_frame_index == self.frame_manager.get_current_frame_number()
            ):
                self.error_occurred.emit(message)
            self._complete_video_decode_result(result.job_id)
            return
        if result.image is None or result.image.isNull():
            source = _path_label(result.source_path)
            message = (
                QCoreApplication.translate(
                    "CaptureMessages",
                    "Декодирование вернуло пустой кадр {value}: {path_label}",
                ).format(
                    value=result.global_frame_index + 1,
                    path_label=source,
                )
            )
            logger.error("Decoder returned an empty frame: frame=%s source=%s", result.global_frame_index + 1, source)
            self._set_external_frame_state(
                result.global_frame_index,
                "failed",
                request=active_request,
                error=message,
            )
            self._complete_video_decode_result(result.job_id)
            return
        self._apply_video_prefetch_backpressure_from_result(
            result,
            lane=lane,
            request_id=result_request_id,
        )
        current_frame = self.frame_manager.get_current_frame_number()
        should_update_preview = (
            bool(active_request.get("update_preview"))
            and result.global_frame_index == current_frame
        )
        image_cached = self.frame_manager.cache_external_frame_image(
            result.global_frame_index,
            result.image,
            source_generation=result_generation,
        )
        if not image_cached:
            logger.warning(
                "Video frame image cache insert failed: job_id=%s request_id=%s "
                "frame=%s generation=%s",
                result.job_id,
                result_request_id,
                result.global_frame_index,
                result_generation,
            )
        pixmap: QPixmap | None = None
        pixmap_cached = False
        if should_update_preview:
            pixmap = QPixmap.fromImage(result.image)
            if pixmap.isNull():
                source = _path_label(result.source_path)
                message = (
                    QCoreApplication.translate(
                        "CaptureMessages",
                        "Декодирование создало пустой pixmap кадра {value}: {path_label}",
                    ).format(
                        value=result.global_frame_index + 1,
                        path_label=source,
                    )
                )
                logger.error("Decoded pixmap is empty: frame=%s source=%s", result.global_frame_index + 1, source)
                self._set_external_frame_state(
                    result.global_frame_index,
                    "failed",
                    request=active_request,
                    error=message,
                )
                self._complete_video_decode_result(result.job_id)
                return
            pixmap_cached = self.frame_manager.cache_external_frame(
                result.global_frame_index,
                pixmap,
                source_generation=result_generation,
                preserve_image_cache=True,
            )
            if not pixmap_cached:
                logger.warning(
                    "Video frame pixmap cache insert failed: job_id=%s request_id=%s "
                    "frame=%s generation=%s",
                    result.job_id,
                    result_request_id,
                    result.global_frame_index,
                    result_generation,
                )
        if image_cached or pixmap_cached:
            self._set_external_frame_state(
                result.global_frame_index,
                "ready",
                request=active_request,
            )
            if not result_is_current():
                self._complete_video_decode_result(result.job_id)
                return
            self.external_frame_ready.emit(result.global_frame_index)
        # Frame-state and ready consumers can synchronously change source or
        # selection; only the still-current request may publish its preview.
        if not result_is_current():
            self._complete_video_decode_result(result.job_id)
            return
        current_frame = self.frame_manager.get_current_frame_number()
        should_update_preview = should_update_preview and result.global_frame_index == current_frame
        if should_update_preview:
            if pixmap is None:
                pixmap = self._promote_external_frame_image_cache(
                    result.global_frame_index,
                    source_generation=result_generation,
                )
            if pixmap is None or pixmap.isNull():
                source = _path_label(result.source_path)
                message = (
                    QCoreApplication.translate(
                        "CaptureMessages",
                        "Не удалось подготовить preview pixmap кадра {value}: {path_label}",
                    ).format(
                        value=result.global_frame_index + 1,
                        path_label=source,
                    )
                )
                logger.error("Cannot prepare preview pixmap: frame=%s source=%s", result.global_frame_index + 1, source)
                self._set_external_frame_state(
                    result.global_frame_index,
                    "failed",
                    request=active_request,
                    error=message,
                )
                self._complete_video_decode_result(result.job_id)
                return
            logger.debug(
                "Video frame decode ready for current preview: lane=%s job_id=%s "
                "request_id=%s frame=%s pixmap_cached=%s image_cached=%s",
                lane,
                result.job_id,
                result_request_id,
                result.global_frame_index,
                pixmap_cached,
                image_cached,
            )
            self.preview_updated.emit(pixmap)
        else:
            logger.debug(
                "Video frame decode cached without preview: lane=%s job_id=%s "
                "request_id=%s purpose=%s frame=%s current=%s update_preview=%s "
                "image_cached=%s",
                lane,
                result.job_id,
                result_request_id,
                result_purpose,
                result.global_frame_index,
                current_frame,
                bool(active_request.get("update_preview")),
                image_cached,
            )
        self._complete_video_decode_result(result.job_id)

    @Slot()
    def _on_video_decode_thread_finished(self) -> None:
        if self.sender() is not self._video_decode_thread:
            return
        self._video_decode_thread = None
        self._video_decode_worker = None
        self._video_decode_active_request = None
        self._video_decode_active_job_id = None
        self._video_decode_active_frame_index = None
        self._video_decode_active_update_preview = False
        self._video_decode_completed_job_id = None
        self._schedule_video_decode_start_if_pending()

    @Slot()
    def _on_video_prefetch_decode_thread_finished(self) -> None:
        if self.sender() is not self._video_prefetch_decode_thread:
            return
        self._video_prefetch_decode_thread = None
        self._video_prefetch_decode_worker = None
        self._video_prefetch_decode_active_request = None
        self._video_prefetch_decode_active_job_id = None
        self._video_prefetch_decode_active_frame_index = None
        self._video_prefetch_decode_completed_job_id = None
        if not self._has_preview_decode_pressure():
            self._schedule_video_decode_start_if_pending()

    def _cancel_video_frame_request(
        self,
        *,
        timeout_ms: int = 0,
        emit_state: bool = True,
    ) -> None:
        self._video_request_id += 1
        self._latest_preview_request_id = self._video_request_id
        pending_request = self._video_decode_pending_request
        self._video_decode_start_timer.stop()
        self._video_decode_interrupted_job_ids.clear()
        self._video_prefetch_backpressure_until = 0.0
        self._video_prefetch_backpressure_reason = ""
        if emit_state and pending_request is not None:
            pending_frame = self._safe_int(
                pending_request.get("global_frame_index"),
                default=-1,
            )
            if pending_frame >= 0:
                self._set_external_frame_state(
                    pending_frame,
                    "cancelled",
                    request=pending_request,
                )
        if emit_state:
            for prefetch_frame, prefetch_request in list(
                self._video_decode_prefetch_requests.items()
            ):
                self._set_external_frame_state(
                    prefetch_frame,
                    "cancelled",
                    request=prefetch_request,
                )
        if emit_state and self._video_decode_active_frame_index is not None:
            self._set_external_frame_state(
                self._video_decode_active_frame_index,
                "cancelled",
                request=self._active_video_request_for_state(),
            )
        if emit_state and self._video_prefetch_decode_active_frame_index is not None:
            self._set_external_frame_state(
                self._video_prefetch_decode_active_frame_index,
                "cancelled",
                request=self._active_prefetch_video_request_for_state(),
            )
        self._video_decode_pending_request = None
        self._video_decode_prefetch_requests.clear()
        active_job_id = self._video_decode_active_job_id
        prefetch_active_job_id = self._video_prefetch_decode_active_job_id
        self._video_decode_job_id += 1
        self._video_decode_active_request = None
        self._video_decode_active_job_id = None
        self._video_decode_active_frame_index = None
        self._video_decode_active_update_preview = False
        self._video_decode_completed_job_id = None
        self._video_prefetch_decode_active_request = None
        self._video_prefetch_decode_active_job_id = None
        self._video_prefetch_decode_active_frame_index = None
        self._video_prefetch_decode_completed_job_id = None
        if timeout_ms <= 0:
            return
        self._shutdown_video_decode_thread(
            label="preview",
            thread=self._video_decode_thread,
            worker=self._video_decode_worker,
            active_job_id=active_job_id,
            timeout_ms=timeout_ms,
        )
        self._video_decode_thread = None
        self._video_decode_worker = None
        self._shutdown_video_decode_thread(
            label="prefetch",
            thread=self._video_prefetch_decode_thread,
            worker=self._video_prefetch_decode_worker,
            active_job_id=prefetch_active_job_id,
            timeout_ms=timeout_ms,
        )
        self._video_prefetch_decode_thread = None
        self._video_prefetch_decode_worker = None

    def _shutdown_video_decode_thread(
        self,
        *,
        label: str,
        thread: QThread | None,
        worker: QObject | None,
        active_job_id: int | None,
        timeout_ms: int,
    ) -> None:
        if thread is None:
            return
        logger.info("Video %s decode worker shutdown requested", label)
        thread.requestInterruption()
        thread.quit()
        if thread.wait(max(0, int(timeout_ms))):
            return
        logger.error(
            "Video %s decode worker thread did not stop during cleanup: job_id=%s",
            label,
            active_job_id,
        )
        _detach_running_job(thread, worker)
