"""Data model for the screen capture widget."""

import logging
from collections.abc import Callable
from typing import Optional, Dict, Any, List
import numpy as np
from PySide6.QtCore import QObject, Signal
from PySide6.QtGui import QImage, QPixmap

from screen_selector.shared.frame_bound_delete_policy import (
    FRAME_BOUND_DELETE_POLICY_DELETE,
)
from screen_selector.shared.frame_range_remap import (
    normalize_frame_delete_ranges,
    remap_frame_index_after_delete,
)

# Imports of MVC components
from .domain.action_frame_index import ActionFrameIndex
from .domain.capture_settings import CaptureSettings
from .domain.frame_manager import FrameManager
from .domain.statistics_manager import StatisticsManager

logger = logging.getLogger(__name__)

_ACTION_CV_COLOR_TOKENS = {
    "muted": "#64748b",
    "neutral": "#475569",
    "info": "#38bdf8",
    "warning": "#f59e0b",
    "accent": "#a855f7",
    "success": "#22c55e",
    "danger": "#ef4444",
}


class ScreenCaptureModel(QObject):
    """Data model for screen capture."""

    # Data change signals
    frame_added = Signal(int)  # frame_index
    frames_cleared = Signal()
    frame_count_changed = Signal(int)  # frame_count
    current_frame_changed = Signal(int)  # frame_index
    timeline_revision_changed = Signal(object)
    fps_changed = Signal(int)  # fps
    capture_mode_changed = Signal(str, str)  # old_mode, new_mode
    recording_strategy_changed = Signal(str)
    statistics_updated = Signal(dict)  # stats_dict
    memory_updated = Signal(float, bool)  # memory_mb, is_warning
    action_cv_status_projection_changed = Signal(object)
    external_frame_requested = Signal(int)
    external_thumbnail_frame_requested = Signal(int)
    external_frame_state_changed = Signal(object)
    external_frame_ready = Signal(int)

    def __init__(self, parent=None, *, settings_manager=None):
        super().__init__(parent)

        # Initialize data models
        self.frame_manager = FrameManager(self)
        self.action_frame_index = ActionFrameIndex()
        self._action_cv_status_projection: dict[str, Any] = {}
        self._external_frame_states: dict[int, dict[str, Any]] = {}
        self._external_thumbnail_frame_requester: Callable[[int], bool] | None = None
        self.statistics_manager = StatisticsManager()
        self.capture_settings = CaptureSettings(settings_manager=settings_manager)
        self._last_capture_mode = self.capture_settings.current_mode

        # Connect internal signals
        self._connect_internal_signals()

        # Initialize state
        self._init_state()

        logger.info("ScreenCaptureModel initialized")

    def _connect_internal_signals(self):
        """Connects the models' internal signals."""
        # Signals from FrameManager
        self.frame_manager.frame_added.connect(self.frame_added.emit)
        self.frame_manager.frames_cleared.connect(self.frames_cleared.emit)
        self.frame_manager.frame_count_changed.connect(self.frame_count_changed.emit)
        self.frame_manager.current_frame_changed.connect(
            self.current_frame_changed.emit
        )
        self.frame_manager.timeline_revision_changed.connect(
            self.timeline_revision_changed.emit
        )
        self.frame_manager.frames_cleared.connect(self._clear_external_frame_states)
        self.frame_manager.frames_cleared.connect(self.action_frame_index.clear)
        self.frame_manager.frames_cleared.connect(self.clear_action_cv_status_projection)

        # Signals from StatisticsManager
        self.statistics_manager.stats_updated.connect(self.statistics_updated.emit)
        self.statistics_manager.memory_updated.connect(self.memory_updated.emit)

        # Signals from CaptureSettings
        self.capture_settings.fps_changed.connect(self.fps_changed.emit)
        self.capture_settings.fps_changed.connect(self.statistics_manager.set_target_fps)
        self.capture_settings.mode_changed.connect(self._on_capture_mode_changed)
        self.capture_settings.recording_strategy_changed.connect(
            self.recording_strategy_changed.emit
        )

    def _on_capture_mode_changed(self, new_mode: str):
        old_mode = self._last_capture_mode
        self._last_capture_mode = new_mode
        self.capture_mode_changed.emit(old_mode, new_mode)

    def _init_state(self):
        """Initializes the initial state."""
        self.statistics_manager.set_target_fps(self.capture_settings.fps)
        # Start statistics monitoring
        self.statistics_manager.start_monitoring()

    # Frame handling methods
    def get_frame_count(self) -> int:
        """Returns the number of frames."""
        return self.frame_manager.get_frame_count()

    def get_frame(self, index: int) -> Optional[QPixmap]:
        """Returns a frame by index."""
        return self.frame_manager.get_frame(index)

    def get_current_frame(self) -> Optional[QPixmap]:
        """Returns the current frame."""
        return self.frame_manager.get_current_frame()

    def get_frame_array(
        self, index: int, color_format: str = "bgr"
    ) -> Optional[np.ndarray]:
        return self.frame_manager.get_frame_array(index, color_format)

    def get_current_frame_array(
        self, color_format: str = "bgr"
    ) -> Optional[np.ndarray]:
        return self.frame_manager.get_current_frame_array(color_format)

    def get_frames_array(
        self,
        start: int = 0,
        end: Optional[int] = None,
        step: int = 1,
        color_format: str = "bgr",
    ) -> List[np.ndarray]:
        return self.frame_manager.get_frames_array(start, end, step, color_format)

    def get_current_frame_number(self) -> int:
        """Returns the current frame number."""
        return self.frame_manager.get_current_frame_number()

    def get_timeline_media_clips(self) -> list[dict[str, object]]:
        return self.frame_manager.get_timeline_media_clips()

    def get_timeline_media_source_specs(self):
        return self.frame_manager.get_timeline_media_source_specs()

    def get_timeline_time_map(self):
        return self.frame_manager.get_timeline_time_map()

    @property
    def timeline_history_service(self):
        return self.parent().timeline_edit_history.service

    def capture_edit_state(self) -> dict:
        from copy import deepcopy
        return {"frames": self.frame_manager.capture_session_state(),
                "actions": deepcopy(self.action_frame_index.records()),
                "external_states": deepcopy(self._external_frame_states)}

    def restore_edit_state(self, state: dict) -> None:
        from copy import deepcopy
        self.frame_manager.restore_session_state(state["frames"])
        self.action_frame_index.restore_records(state["actions"])
        self._external_frame_states = deepcopy(state["external_states"])

    def reorder_media_clip(self, clip_id: str, target_index: int) -> tuple:
        from .domain.timeline_session_state import remap_reordered_frame
        segments = self.frame_manager.reorder_media_clip(clip_id, target_index)
        if segments:
            self.action_frame_index.remap_reordered_frames(segments)
            self._external_frame_states = {
                remap_reordered_frame(index, segments):
                    dict(value, frame_index=remap_reordered_frame(index, segments))
                for index, value in self._external_frame_states.items()
            }
        return segments

    def insert_media_clip(self, spec, target_index: int) -> tuple:
        """Insert a clip and move frame-bound records of the following frames."""
        from .domain.timeline_session_state import remap_reordered_frame
        segments = self.frame_manager.insert_media_clip(spec, target_index)
        if segments:
            self.action_frame_index.remap_reordered_frames(segments)
            self._external_frame_states = {
                remap_reordered_frame(index, segments):
                    dict(value, frame_index=remap_reordered_frame(index, segments))
                for index, value in self._external_frame_states.items()
            }
        return segments

    def replace_media_clip_source(self, clip_id: str, spec):
        """Replace a clip's content; cached decode state of its frames is dropped."""
        clip = self.frame_manager.replace_media_clip_source(clip_id, spec)
        for index in range(clip.start_frame, clip.end_frame + 1):
            self._external_frame_states.pop(index, None)
        return clip

    def has_video_external_source(self) -> bool:
        return self.frame_manager.has_video_external_source()

    def is_video_frame(self, index: int) -> bool:
        """Whether this frame comes from a video clip; a timeline may mix clips of several kinds."""
        return self.frame_manager.video_frame_request_for_index(index) is not None

    def is_uncached_video_frame(self, index: int) -> bool:
        return self.frame_manager.is_uncached_video_frame(index)

    def get_cached_external_frame(self, index: int) -> Optional[QPixmap]:
        return self.frame_manager.get_cached_external_frame(index)

    def get_cached_external_frame_image(self, index: int) -> Optional[QImage]:
        return self.frame_manager.get_cached_external_frame_image(index)

    def request_external_frame(self, index: int) -> bool:
        self.external_frame_requested.emit(max(0, int(index)))
        return True

    def request_timeline_thumbnail_frame(self, index: int) -> bool:
        normalized_index = max(0, int(index))
        requester = self._external_thumbnail_frame_requester
        if requester is None:
            logger.error(
                "Timeline thumbnail request rejected: requester is not configured; frame=%s",
                normalized_index,
            )
            return False
        try:
            return bool(requester(normalized_index))
        except Exception:
            logger.exception(
                "Timeline thumbnail request failed: frame=%s",
                normalized_index,
            )
            return False

    def set_timeline_thumbnail_frame_requester(
        self,
        requester: Callable[[int], bool] | None,
    ) -> None:
        self._external_thumbnail_frame_requester = requester

    def set_external_frame_state(self, payload: object) -> None:
        if not isinstance(payload, dict):
            return
        try:
            frame_index = max(0, int(payload.get("frame_index") or 0))
        except (TypeError, ValueError):
            return
        normalized = dict(payload)
        normalized["frame_index"] = frame_index
        normalized["state"] = str(normalized.get("state") or "unknown")
        normalized["error"] = str(normalized.get("error") or "")
        self._external_frame_states[frame_index] = normalized
        self.external_frame_state_changed.emit(dict(normalized))

    def _clear_external_frame_states(self) -> None:
        self._external_frame_states.clear()

    def get_external_frame_state(self, index: int) -> dict[str, Any]:
        normalized_index = max(0, int(index))
        return dict(
            self._external_frame_states.get(
                normalized_index,
                {
                    "frame_index": normalized_index,
                    "state": "unknown",
                    "error": "",
                },
            )
        )

    def is_timeline_frame_loading(self, index: int) -> bool:
        state = str(self.get_external_frame_state(index).get("state") or "")
        return state in {"queued", "decoding"}

    def get_timeline_frame_error(self, index: int) -> str:
        state = self.get_external_frame_state(index)
        if str(state.get("state") or "") != "failed":
            return ""
        return str(state.get("error") or "")

    def clear_frames(self):
        """Clears all frames."""
        self._external_frame_states.clear()
        self.frame_manager.clear_frames()

    def count_frame_bound_data_in_ranges(self, ranges) -> dict[str, int]:
        normalized_ranges = normalize_frame_delete_ranges(ranges)
        if not normalized_ranges:
            return {"action_records": 0}
        counter = getattr(self.action_frame_index, "count_records_in_frame_ranges", None)
        action_records = counter(normalized_ranges) if callable(counter) else 0
        return {"action_records": int(action_records or 0)}

    def delete_frame_ranges(
        self,
        ranges,
        *,
        bound_data_policy: str = FRAME_BOUND_DELETE_POLICY_DELETE,
        whole_clips=(),
    ) -> int:
        normalized_ranges = normalize_frame_delete_ranges(ranges)
        deleted = self.frame_manager.delete_frame_ranges(ranges, whole_clips=whole_clips)
        if deleted:
            self.action_frame_index.remap_deleted_frame_ranges(
                normalized_ranges,
                bound_data_policy=bound_data_policy,
            )
            self._remap_external_frame_states_after_delete(normalized_ranges)
        return deleted

    def _remap_external_frame_states_after_delete(self, ranges) -> None:
        if not self._external_frame_states:
            return
        remapped: dict[int, dict[str, Any]] = {}
        for frame_index, state in self._external_frame_states.items():
            remapped_frame = remap_frame_index_after_delete(frame_index, ranges)
            if remapped_frame is None:
                continue
            normalized_state = dict(state)
            normalized_state["frame_index"] = remapped_frame
            remapped[remapped_frame] = normalized_state
        self._external_frame_states = remapped

    def add_frame(self, frame: QPixmap, metadata: dict | None = None) -> int:
        """Adds a frame."""
        return self.frame_manager.add_frame(frame, metadata=metadata)

    def get_current_frame_metadata(self) -> dict:
        return self.frame_manager.get_current_frame_metadata()

    def set_current_frame(self, index: int):
        """Sets the current frame."""
        self.frame_manager.set_current_frame(index)

    def get_action_frame_records(self, frame_index: int | None = None):
        if frame_index is None:
            return self.action_frame_index.records()
        return self.action_frame_index.records_for_frame(frame_index)

    def set_action_cv_status_projection(self, projection: object | None) -> None:
        self._action_cv_status_projection = self._normalize_action_cv_projection(
            projection
        )
        self.action_cv_status_projection_changed.emit(self._action_cv_status_projection)

    def clear_action_cv_status_projection(self) -> None:
        self.set_action_cv_status_projection(None)

    def get_action_cv_status_projection(self) -> dict[str, Any]:
        return dict(self._action_cv_status_projection)

    def get_action_cv_timeline_statuses(self) -> dict[str, dict[str, Any]]:
        projection = self._action_cv_status_projection
        items = projection.get("items", ()) if isinstance(projection, dict) else ()
        statuses: dict[str, dict[str, Any]] = {}
        for item in items or ():
            normalized = self._normalize_action_cv_projection_item(item)
            action_id = str(normalized.get("action_id") or "").strip()
            if action_id:
                statuses[action_id] = normalized
        return statuses

    def get_action_cv_frame_highlights(self) -> dict[int, dict[str, Any]]:
        statuses = self.get_action_cv_timeline_statuses()
        if not statuses:
            return {}
        highlights: dict[int, dict[str, Any]] = {}
        for record in self.action_frame_index.records():
            frame_index = int(getattr(record, "frame_index", -1))
            if frame_index < 0:
                continue
            action_id = str(getattr(record, "action_id", "") or "").strip()
            if not action_id:
                continue
            status = statuses.get(action_id)
            if not status or not self._action_cv_status_has_candidate(status):
                continue
            overlay = self._action_cv_overlay_payload(
                action_id=action_id,
                frame_index=frame_index,
                phase=str(getattr(record, "phase", "") or ""),
                status=status,
            )
            if not overlay:
                continue
            existing = highlights.get(frame_index)
            if (
                existing is None
                or self._action_cv_overlay_priority(overlay)
                < self._action_cv_overlay_priority(existing)
            ):
                highlights[frame_index] = overlay
        return highlights

    def get_action_cv_overlay_for_frame(self, frame_index: int) -> dict[str, Any]:
        highlights = self.get_action_cv_frame_highlights()
        return dict(highlights.get(int(frame_index), {}) or {})

    def _action_cv_status_has_candidate(self, status: dict[str, Any]) -> bool:
        if self._action_cv_status_bbox(status):
            return True
        try:
            return int(status.get("candidates_total") or 0) > 0
        except (TypeError, ValueError):
            return False

    def _action_cv_overlay_payload(
        self,
        *,
        action_id: str,
        frame_index: int,
        phase: str,
        status: dict[str, Any],
    ) -> dict[str, Any]:
        bbox = self._action_cv_status_bbox(status)
        if not bbox:
            return {}
        metadata = status.get("metadata", {})
        metadata = metadata if isinstance(metadata, dict) else {}
        color_token = str(status.get("color_token") or "").strip()
        candidate_phase = str(
            metadata.get("primary_candidate_frame_phase") or ""
        ).strip()
        if candidate_phase and candidate_phase != str(phase or ""):
            return {}
        candidate_frame = metadata.get("primary_candidate_frame_index")
        if candidate_frame is not None:
            try:
                if int(candidate_frame) != frame_index:
                    return {}
            except (TypeError, ValueError):
                return {}
        return {
            "kind": "action_cv",
            "action_id": str(action_id or ""),
            "frame_index": int(frame_index),
            "phase": str(phase or ""),
            "status": str(status.get("status") or ""),
            "label": str(status.get("label") or ""),
            "color_token": color_token,
            "color": _ACTION_CV_COLOR_TOKENS.get(color_token, "#38bdf8"),
            "candidate_id": str(status.get("primary_candidate_id") or ""),
            "candidates_total": self._safe_int(status.get("candidates_total")),
            "candidate_frame_phase": candidate_phase,
            "candidate_on_current_phase": (
                not candidate_phase or candidate_phase == str(phase or "")
            ),
            "primary_candidate_bbox": bbox,
        }

    def _action_cv_overlay_priority(self, overlay: dict[str, Any]) -> int:
        if overlay.get("candidate_on_current_phase"):
            return 0
        return 1

    def _action_cv_status_bbox(self, status: dict[str, Any]) -> dict[str, int]:
        metadata = status.get("metadata", {})
        metadata = metadata if isinstance(metadata, dict) else {}
        raw = metadata.get("primary_candidate_bbox") or status.get("primary_candidate_bbox")
        return self._normalize_action_cv_bbox(raw)

    def _normalize_action_cv_bbox(self, raw: object) -> dict[str, int]:
        to_dict = getattr(raw, "to_dict", None)
        if callable(to_dict):
            try:
                raw = to_dict()
            except Exception:
                return {}
        if not isinstance(raw, dict):
            return {}
        try:
            x = int(round(float(raw.get("x", raw.get("left", 0)) or 0)))
            y = int(round(float(raw.get("y", raw.get("top", 0)) or 0)))
            if raw.get("width") is not None:
                width = int(round(float(raw.get("width") or 0)))
            elif raw.get("w") is not None:
                width = int(round(float(raw.get("w") or 0)))
            else:
                width = int(round(float(raw.get("right") or raw.get("x2") or 0))) - x
            if raw.get("height") is not None:
                height = int(round(float(raw.get("height") or 0)))
            elif raw.get("h") is not None:
                height = int(round(float(raw.get("h") or 0)))
            else:
                height = int(round(float(raw.get("bottom") or raw.get("y2") or 0))) - y
        except (TypeError, ValueError):
            return {}
        if width <= 0 or height <= 0:
            return {}
        return {
            "x": max(0, x),
            "y": max(0, y),
            "width": max(1, width),
            "height": max(1, height),
            "space": str(raw.get("space") or "capture_frame_px"),
        }

    def _safe_int(self, value: Any) -> int:
        try:
            return int(value or 0)
        except (TypeError, ValueError):
            return 0

    def _normalize_action_cv_projection(self, projection: object | None) -> dict[str, Any]:
        if projection is None:
            return {}
        to_dict = getattr(projection, "to_dict", None)
        if callable(to_dict):
            try:
                projection = to_dict()
            except Exception:
                return {}
        if not isinstance(projection, dict):
            return {}
        normalized = dict(projection)
        items = []
        for item in normalized.get("items", ()) or ():
            item_payload = self._normalize_action_cv_projection_item(item)
            if item_payload:
                items.append(item_payload)
        normalized["items"] = items
        return normalized

    def _normalize_action_cv_projection_item(self, item: object) -> dict[str, Any]:
        to_dict = getattr(item, "to_dict", None)
        if callable(to_dict):
            try:
                item = to_dict()
            except Exception:
                return {}
        if not isinstance(item, dict):
            return {}
        return dict(item)

    # Settings handling methods
    def get_fps(self) -> int:
        """Returns the FPS."""
        return self.capture_settings.fps

    def set_fps(self, fps: int):
        """Sets the FPS."""
        self.capture_settings.set_fps(fps)

    def get_capture_mode(self) -> str:
        """Returns the capture mode."""
        return self.capture_settings.current_mode

    def set_capture_mode(self, mode: str) -> bool:
        """Sets the capture mode."""
        return self.capture_settings.set_mode(mode)

    def get_recording_strategy(self) -> str:
        """Returns the recording strategy."""
        return self.capture_settings.recording_strategy

    def set_recording_strategy(self, strategy: str) -> bool:
        """Sets the recording strategy."""
        return self.capture_settings.set_recording_strategy(strategy)

    # Statistics handling methods
    def get_statistics(self) -> Dict[str, Any]:
        """Returns the current statistics."""
        return self.statistics_manager.get_current_stats()

    def get_recording_duration(self) -> float:
        """Returns the recording duration."""
        return self.frame_manager.get_recording_duration()

    def start_recording_session(self):
        """Starts a recording session for statistics."""
        self.statistics_manager.start_recording_session()

    def end_recording_session(self):
        """Ends the recording session for statistics."""
        self.statistics_manager.end_recording_session()

    def pause_recording_session(self):
        """Pauses the recording session."""
        if hasattr(self.statistics_manager, "pause_recording"):
            self.statistics_manager.pause_recording()

    def resume_recording_session(self):
        """Resumes the recording session."""
        if hasattr(self.statistics_manager, "resume_recording"):
            self.statistics_manager.resume_recording()

    def update_frame_stats(self, frame: QPixmap):
        """Updates the frame statistics."""
        self.statistics_manager.add_frame(frame)

    # Cleanup methods
    def cleanup(self, *, preserve_frames=False):
        """Releases the model's resources."""
        try:
            self.statistics_manager.stop_monitoring()
            if not preserve_frames:
                self.frame_manager.clear_frames()
                self.frame_manager.cleanup_storage()
            logger.info("ScreenCaptureModel cleaned up")
        except Exception as e:
            logger.error(f"Error while cleaning up ScreenCaptureModel: {e}")

