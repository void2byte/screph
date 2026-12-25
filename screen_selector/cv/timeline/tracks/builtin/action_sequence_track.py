from __future__ import annotations

from collections import defaultdict
from collections.abc import Iterable
from copy import deepcopy
from dataclasses import replace
from html import escape
from typing import Any

from PySide6.QtCore import QCoreApplication

from ..base import TimelineTrackProvider
from ..models import (
    TimelineTrackContext,
    TimelineTrackDescriptor,
    TimelineTrackItem,
    TimelineTrackSlice,
)


class ActionSequenceTrack(TimelineTrackProvider):
    """Semantic action/phase track for action-driven capture sessions."""

    _PHASE_COLORS = {
        "session_start": "#38bdf8",
        "session_stop": "#f97316",
        "before": "#64748b",
        "action": "#22c55e",
        "after": "#a855f7",
        "state_change": "#eab308",
        "release": "#14b8a6",
    }

    _PHASE_LABELS = {
        "session_start": "start",
        "session_stop": "stop",
        "before": "before",
        "action": "action",
        "after": "after",
        "state_change": "state",
        "release": "release",
    }

    _ACTION_CV_COLORS = {
        "muted": "#64748b",
        "neutral": "#475569",
        "info": "#38bdf8",
        "warning": "#f59e0b",
        "accent": "#a855f7",
        "success": "#22c55e",
        "danger": "#ef4444",
    }

    def __init__(self, source: object | None = None) -> None:
        self._source = source
        self._descriptor = TimelineTrackDescriptor(
            track_id="builtin.action_sequence",
            title="Actions",
            order=5,
            height=54,
        )

    @property
    def descriptor(self) -> TimelineTrackDescriptor:
        return replace(
            self._descriptor,
            title=QCoreApplication.translate("ActionSequenceTrack", "Действия"),
        )

    def build_slice(self, context: TimelineTrackContext) -> TimelineTrackSlice:
        if not self._timeline_setting("show_action_track", True):
            return TimelineTrackSlice(
                descriptor=self.descriptor,
                summary=QCoreApplication.translate(
                    "ActionSequenceTrack",
                    "Дорожка действий скрыта",
                ),
            )
        if context.frame_count <= 0:
            return TimelineTrackSlice(
                descriptor=self.descriptor,
                summary=QCoreApplication.translate(
                    "ActionSequenceTrack",
                    "Нет action-кадров",
                ),
            )

        records = self._visible_records(self._records())
        if not records:
            return TimelineTrackSlice(
                descriptor=self.descriptor,
                summary=QCoreApplication.translate(
                    "ActionSequenceTrack",
                    "Action-кадры недоступны",
                ),
            )

        start_frame = max(0, min(context.visible_start_frame, context.frame_count - 1))
        end_frame = max(start_frame, min(context.visible_end_frame, context.frame_count - 1))
        action_cv_statuses = self._action_cv_statuses()
        items = self._build_group_items(
            context,
            records,
            start_frame,
            end_frame,
            action_cv_statuses,
        )
        items.extend(
            self._build_phase_items(
                context,
                records,
                start_frame,
                end_frame,
                action_cv_statuses,
            )
        )

        if not items:
            return TimelineTrackSlice(
                descriptor=self.descriptor,
                summary=QCoreApplication.translate(
                    "ActionSequenceTrack",
                    "Action-кадры вне видимого диапазона",
                ),
            )

        action_count = len(
            {
                self._value(record, "action_id")
                for record in records
                if self._value(record, "action_id")
            }
        )
        physical_frame_count = len(
            {
                self._frame_index(record)
                for record in records
                if self._value(record, "action_id")
                and self._physical_capture(record)
                and self._frame_index(record) >= 0
            }
        )
        return TimelineTrackSlice(
            descriptor=self.descriptor,
            items=tuple(items),
            summary=QCoreApplication.translate(
                "ActionSequenceTrack",
                "Действий: {actions} | кадров: {frames}",
            ).format(
                actions=action_count,
                frames=physical_frame_count,
            ),
        )

    def _build_group_items(
        self,
        context: TimelineTrackContext,
        records: tuple[object, ...],
        start_frame: int,
        end_frame: int,
        action_cv_statuses: dict[str, dict[str, Any]],
    ) -> list[TimelineTrackItem]:
        grouped: dict[str, list[object]] = defaultdict(list)
        for record in records:
            action_id = self._value(record, "action_id")
            if action_id:
                grouped[action_id].append(record)

        items: list[TimelineTrackItem] = []
        for action_id, action_records in sorted(grouped.items()):
            frames = [
                self._frame_index(record)
                for record in action_records
                if self._frame_index(record) >= 0
            ]
            if not frames:
                continue
            group_start = min(frames)
            group_end = max(frames)
            if group_end < start_frame or group_start > end_frame:
                continue
            label = self._compact_action_label(action_id)
            action_cv_status = action_cv_statuses.get(action_id, {})
            candidate_frame_index = self._candidate_phase_frame_index(
                action_records,
                action_cv_status,
            )
            anchor_frame = (
                candidate_frame_index
                if candidate_frame_index is not None
                else group_start
            )
            items.append(
                TimelineTrackItem(
                    start_frame=max(start_frame, group_start),
                    end_frame=min(end_frame, group_end),
                    color=self._group_color(action_cv_status),
                    label=label,
                    tooltip=self._action_tooltip(
                        action_id,
                        action_records,
                        action_cv_status,
                    ),
                    emphasis=group_start <= context.current_frame <= group_end,
                    anchor_frame=anchor_frame,
                    icon_name=self._group_icon_name(action_records),
                    badge_color=self._action_cv_badge_color(action_cv_status),
                    metadata=self._action_metadata(
                        action_id,
                        "group",
                        action_cv_status,
                        frame_index=anchor_frame,
                        start_frame=group_start,
                        end_frame=group_end,
                        candidate_frame_index=candidate_frame_index,
                    ),
                )
            )
        return items

    def _build_phase_items(
        self,
        context: TimelineTrackContext,
        records: tuple[object, ...],
        start_frame: int,
        end_frame: int,
        action_cv_statuses: dict[str, dict[str, Any]],
    ) -> list[TimelineTrackItem]:
        items: list[TimelineTrackItem] = []
        for record in records:
            frame_index = self._frame_index(record)
            if frame_index < start_frame or frame_index > end_frame:
                continue
            phase = self._value(record, "phase") or "action"
            action_id = self._value(record, "action_id")
            action_cv_status = action_cv_statuses.get(action_id, {})
            items.append(
                TimelineTrackItem(
                    start_frame=frame_index,
                    end_frame=frame_index,
                    color=self._phase_color(phase, record),
                    label=self._phase_label(phase),
                    tooltip=self._phase_tooltip(record, action_cv_status),
                    emphasis=frame_index == context.current_frame,
                    anchor_frame=frame_index,
                    icon_name=self._event_icon_name(record),
                    badge_color=self._action_cv_badge_color(action_cv_status),
                    metadata=self._action_metadata(
                        action_id,
                        phase,
                        action_cv_status,
                        frame_index=frame_index,
                        start_frame=frame_index,
                        end_frame=frame_index,
                        uia=self._value(record, "uia", None),
                    ),
                    visual_metadata=self._phase_visual_metadata(record),
                )
            )
        return items

    def _records(self) -> tuple[object, ...]:
        source = self._resolve_record_source()
        if source is None:
            return ()
        getter = getattr(source, "get_action_frame_records", None)
        if not callable(getter):
            return ()
        try:
            records = getter()
        except TypeError:
            records = getter(None)
        return tuple(records or ())

    def _visible_records(self, records: tuple[object, ...]) -> tuple[object, ...]:
        if self._timeline_setting("show_derived_before", True):
            return records
        return tuple(
            record
            for record in records
            if not (
                self._value(record, "phase") == "before"
                and not self._physical_capture(record)
            )
        )

    def _resolve_record_source(self) -> object | None:
        candidates = [
            self._source,
            getattr(self._source, "timeline_frame_source", None),
            getattr(self._source, "frame_source", None),
            getattr(self._source, "model", None),
        ]
        for candidate in candidates:
            if callable(getattr(candidate, "get_action_frame_records", None)):
                return candidate
        return None

    def _action_tooltip(
        self,
        action_id: str,
        records: Iterable[object],
        action_cv_status: dict[str, Any] | None = None,
    ) -> str:
        phases = [
            self._phase_label(self._value(record, "phase"))
            for record in records
            if self._value(record, "phase")
        ]
        tooltip = QCoreApplication.translate(
            "ActionSequenceTrack",
            "{action}: {phases}",
        ).format(
            action=action_id,
            phases=", ".join(phases),
        )
        tooltip = self._append_uia_tooltip(
            tooltip,
            self._first_uia_observation(records),
        )
        return self._append_action_cv_tooltip(tooltip, action_cv_status)

    def _phase_tooltip(
        self,
        record: object,
        action_cv_status: dict[str, Any] | None = None,
    ) -> str:
        action_id = self._value(record, "action_id") or self._value(record, "phase")
        phase = self._phase_label(self._value(record, "phase"))
        event_type = self._value(record, "event_type")
        frame_number = self._frame_index(record) + 1
        tooltip = QCoreApplication.translate(
            "ActionSequenceTrack",
            "{action} · {phase} · кадр {frame}",
        ).format(
            action=action_id,
            phase=phase,
            frame=frame_number,
        )
        if event_type and event_type != self._value(record, "phase"):
            tooltip = f"{tooltip} · {event_type}"
        if not self._physical_capture(record):
            reused = QCoreApplication.translate(
                "ActionSequenceTrack",
                "переиспользован предыдущий after",
            )
            tooltip = f"{tooltip} · {reused}"
        warning = self._quality_warning(record)
        if warning and self._timeline_setting("show_quality_warnings", True):
            tooltip = f"{tooltip} · {warning}"
        tooltip = self._append_uia_tooltip(
            tooltip,
            self._value(record, "uia", None),
        )
        return self._append_action_cv_tooltip(tooltip, action_cv_status)

    def _first_uia_observation(
        self,
        records: Iterable[object],
    ) -> dict[str, Any] | None:
        for record in records:
            observation = self._value(record, "uia", None)
            if isinstance(observation, dict):
                return observation
        return None

    def _append_uia_tooltip(self, tooltip: str, observation: Any) -> str:
        if not isinstance(observation, dict):
            return tooltip
        status_value = str(observation.get("status") or "unavailable").strip()
        suffix = QCoreApplication.translate(
            "ActionSequenceTrack",
            "UIA: {status}",
        ).format(status=escape(status_value, quote=True))
        if status_value.lower() == "ok":
            target = observation.get("target")
            if isinstance(target, dict):
                details = []
                for key in ("control_type", "automation_id", "name"):
                    value = str(target.get(key) or "").strip()
                    if value:
                        details.append(
                            f"{escape(key, quote=True)}={escape(value, quote=True)}"
                        )
                if details:
                    suffix = f"{suffix} ({', '.join(details)})"
        else:
            reason = str(observation.get("reason") or "").strip()
            if reason:
                suffix = f"{suffix}: {escape(reason, quote=True)}"
        return f"{tooltip} · {suffix}"

    def _phase_color(self, phase: str, record: object) -> str:
        if (
            self._timeline_setting("show_quality_warnings", True)
            and self._quality_warning(record)
        ):
            return "#f59e0b"
        if not self._physical_capture(record):
            return "#94a3b8"
        return self._PHASE_COLORS.get(phase, "#38bdf8")

    def _phase_label(self, phase: str) -> str:
        return self._PHASE_LABELS.get(str(phase or ""), str(phase or "action"))

    def _compact_action_label(self, action_id: str) -> str:
        if action_id.startswith("act_"):
            return f"A{action_id[4:].lstrip('0') or '0'}"
        return action_id

    def _action_cv_statuses(self) -> dict[str, dict[str, Any]]:
        source = self._resolve_action_cv_status_source()
        if source is None:
            return {}
        getter = getattr(source, "get_action_cv_timeline_statuses", None)
        if not callable(getter):
            return {}
        try:
            statuses = getter()
        except Exception:
            return {}
        if not isinstance(statuses, dict):
            return {}
        return {
            str(action_id): dict(status)
            for action_id, status in statuses.items()
            if action_id and isinstance(status, dict)
        }

    def _resolve_action_cv_status_source(self) -> object | None:
        candidates = [
            self._source,
            getattr(self._source, "timeline_frame_source", None),
            getattr(self._source, "frame_source", None),
            getattr(self._source, "model", None),
        ]
        for candidate in candidates:
            if callable(getattr(candidate, "get_action_cv_timeline_statuses", None)):
                return candidate
        return None

    def _action_cv_badge_color(self, action_cv_status: dict[str, Any] | None) -> str:
        if not action_cv_status:
            return ""
        color_token = str(action_cv_status.get("color_token") or "").strip()
        return self._ACTION_CV_COLORS.get(color_token, "")

    def _candidate_phase_frame_index(
        self,
        records: Iterable[object],
        action_cv_status: dict[str, Any] | None,
    ) -> int | None:
        """Return the recorded target frame only when the candidate identifies it.

        A group marker may represent several phases.  Do not place a candidate
        overlay on the group's first frame unless that is the candidate's
        recorded frame: a stale or incomplete status projection must remain
        reviewable without claiming a target on another frame.
        """
        if not action_cv_status:
            return None
        metadata = action_cv_status.get("metadata", {})
        if not isinstance(metadata, dict):
            return None
        candidate_phase = str(
            metadata.get("primary_candidate_frame_phase") or ""
        ).strip()
        if not candidate_phase:
            return None

        candidate_frame = self._optional_frame_index(
            metadata.get("primary_candidate_frame_index")
        )
        phase_records = [
            record
            for record in records
            if self._frame_index(record) >= 0
            and str(self._value(record, "phase") or "") == candidate_phase
        ]
        if candidate_frame is not None:
            if any(self._frame_index(record) == candidate_frame for record in phase_records):
                return candidate_frame
            return None
        unique_frames = {self._frame_index(record) for record in phase_records}
        return next(iter(unique_frames)) if len(unique_frames) == 1 else None

    def _optional_frame_index(self, value: Any) -> int | None:
        try:
            frame_index = int(value)
        except (TypeError, ValueError):
            return None
        return frame_index if frame_index >= 0 else None

    def _group_color(self, action_cv_status: dict[str, Any] | None) -> str:
        color = self._action_cv_badge_color(action_cv_status)
        return color or "#334155"

    def _append_action_cv_tooltip(
        self,
        tooltip: str,
        action_cv_status: dict[str, Any] | None,
    ) -> str:
        if not action_cv_status:
            return tooltip
        label = str(action_cv_status.get("label") or "").strip()
        candidates = self._safe_int(action_cv_status.get("candidates_total"))
        if not label:
            return tooltip
        suffix = QCoreApplication.translate(
            "ActionSequenceTrack",
            "CV: {status} · candidates={candidates}",
        ).format(status=label, candidates=candidates)
        return f"{tooltip} · {suffix}"

    def _action_metadata(
        self,
        action_id: str,
        phase: str,
        action_cv_status: dict[str, Any] | None,
        *,
        frame_index: int | None = None,
        start_frame: int | None = None,
        end_frame: int | None = None,
        candidate_frame_index: int | None = None,
        uia: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "kind": "action_sequence",
            "action_id": str(action_id or ""),
            "phase": str(phase or ""),
        }
        if start_frame is not None:
            payload["start_frame"] = int(start_frame)
        if end_frame is not None:
            payload["end_frame"] = int(end_frame)
        if action_cv_status:
            payload.update(
                {
                    "kind": "action_cv",
                    "status": str(action_cv_status.get("status") or ""),
                    "label": str(action_cv_status.get("label") or ""),
                    "color_token": str(action_cv_status.get("color_token") or ""),
                    "candidate_id": str(
                        action_cv_status.get("primary_candidate_id") or ""
                    ),
                    "candidates_total": self._safe_int(
                        action_cv_status.get("candidates_total")
                    ),
                    "processed": self._safe_int(
                        action_cv_status.get("candidates_total")
                    )
                    > 0,
                }
            )
            if frame_index is not None:
                payload["frame_index"] = int(frame_index)
            metadata = action_cv_status.get("metadata", {})
            if isinstance(metadata, dict):
                candidate_phase = str(
                    metadata.get("primary_candidate_frame_phase") or ""
                ).strip()
                bbox = self._candidate_bbox(metadata.get("primary_candidate_bbox"))
                if candidate_phase:
                    payload["candidate_frame_phase"] = candidate_phase
                    payload["candidate_on_current_phase"] = (
                        candidate_phase == str(phase or "")
                    )
                if candidate_frame_index is not None:
                    payload["candidate_frame_index"] = int(candidate_frame_index)
                    payload["candidate_on_target_frame"] = (
                        frame_index == candidate_frame_index
                    )
                if bbox:
                    # A group does not itself name a phase.  Attach bbox data
                    # only when its anchor is the explicitly resolved target
                    # frame; otherwise callers can still open review without
                    # drawing the candidate on the group's first frame.
                    if phase != "group" or candidate_frame_index is not None:
                        payload["primary_candidate_bbox"] = bbox
        if isinstance(uia, dict):
            payload["uia"] = deepcopy(uia)
        return payload

    def _candidate_bbox(self, value: Any) -> dict[str, Any]:
        to_dict = getattr(value, "to_dict", None)
        if callable(to_dict):
            try:
                value = to_dict()
            except Exception:
                return {}
        if not isinstance(value, dict):
            return {}
        try:
            x = int(round(float(value.get("x", value.get("left", 0)) or 0)))
            y = int(round(float(value.get("y", value.get("top", 0)) or 0)))
            width = (
                int(round(float(value.get("width") or 0)))
                if value.get("width") is not None
                else int(round(float(value.get("w") or 0)))
            )
            height = (
                int(round(float(value.get("height") or 0)))
                if value.get("height") is not None
                else int(round(float(value.get("h") or 0)))
            )
        except (TypeError, ValueError):
            return {}
        if width <= 0 or height <= 0:
            return {}
        return {
            "x": max(0, x),
            "y": max(0, y),
            "width": max(1, width),
            "height": max(1, height),
            "space": str(value.get("space") or "capture_frame_px"),
        }

    def _phase_visual_metadata(
        self,
        record: object,
    ) -> dict[str, Any]:
        return {
            "frame_index": self._frame_index(record),
            "event_type": str(self._value(record, "event_type") or ""),
            "physical_capture": self._physical_capture(record),
        }

    def _safe_int(self, value: Any) -> int:
        try:
            return int(value or 0)
        except (TypeError, ValueError):
            return 0

    def _group_icon_name(self, records: Iterable[object]) -> str:
        fallback = "action"
        for record in records:
            icon_name = self._event_icon_name(record)
            if icon_name != fallback:
                return icon_name
        return fallback

    def _event_icon_name(self, record: object) -> str:
        phase = str(self._value(record, "phase") or "").strip().lower()
        event_type = str(
            self._value(record, "event_type") or phase or "action"
        ).strip().lower()

        if event_type == "session_start" or phase == "session_start":
            return "session_start"
        if event_type == "session_stop" or phase == "session_stop":
            return "session_stop"
        if event_type == "text_input":
            return "text_input"
        if event_type == "key_click":
            return "key_click"
        if "key" in event_type:
            return "keyboard"
        if event_type == "mouse_click":
            return "mouse_click"
        if event_type == "mouse_move":
            return "pointer_move"
        if "scroll" in event_type or "wheel" in event_type:
            return "scroll"
        if "mouse" in event_type or "button" in event_type:
            return "mouse"
        if phase == "state_change":
            return "state"
        if phase == "release":
            return "release"
        return "action"

    def _frame_index(self, record: object) -> int:
        try:
            return int(self._value(record, "frame_index"))
        except (TypeError, ValueError):
            return -1

    def _physical_capture(self, record: object) -> bool:
        raw_value = self._value(record, "physical_capture", True)
        return bool(raw_value)

    def _quality_warning(self, record: object) -> str:
        fallback_reason = str(self._value(record, "before_fallback_reason", "") or "")
        if fallback_reason:
            if fallback_reason == "ring_buffer_stale":
                return QCoreApplication.translate(
                    "ActionSequenceTrack",
                    "before устарел",
                )
            return fallback_reason
        disk_status = str(self._value(record, "disk_save_status", "") or "")
        if disk_status.startswith("dropped") or disk_status.startswith("failed"):
            return disk_status
        return ""

    def _timeline_setting(self, name: str, default: bool) -> bool:
        settings = getattr(self._source, "_settings", None)
        return bool(getattr(settings, name, default))

    def _value(self, record: object, key: str, default: Any = "") -> Any:
        if isinstance(record, dict):
            return record.get(key, default)
        return getattr(record, key, default)
