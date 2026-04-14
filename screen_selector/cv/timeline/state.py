from __future__ import annotations

from dataclasses import dataclass, fields, replace
from typing import Any, Mapping


@dataclass(slots=True)
class TimelineBackendSnapshot:
    source_type: str | None = None
    frame_count: int | None = None
    frame_rate: float | None = None
    current_frame: int | None = None
    current_timestamp_ms: int | None = None
    playback_state: str | None = None
    playback_speed: float | None = None
    loop_enabled: bool | None = None
    has_external_source: bool | None = None
    status_message: str | None = None


@dataclass(slots=True)
class TimelineRuntimeState:
    implementation: str = "advanced"
    ready: bool = False
    source_type: str = "screen"
    frame_count: int = 0
    frame_rate: float = 0.0
    total_duration_ms: int = 0
    current_frame: int = 0
    current_timestamp_ms: int = 0
    playback_state: str = "stopped"
    playback_speed: float = 1.0
    loop_enabled: bool = False
    zoom_level: float = 1.0
    visible_start_frame: int = 0
    visible_end_frame: int = 0
    hovered_frame: int = -1
    hovered_timestamp_ms: int = -1
    has_external_source: bool = False
    can_play: bool = False
    can_scrub: bool = False
    can_zoom: bool = True
    status_message: str = ""


def _coerce_int(value: Any, default: int = 0) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


def _coerce_float(value: Any, default: float = 0.0) -> float:
    try:
        return float(value)
    except (TypeError, ValueError):
        return default


def _coerce_bool(value: Any, default: bool = False) -> bool:
    if isinstance(value, bool):
        return value
    if value is None:
        return default
    if isinstance(value, str):
        normalized = value.strip().lower()
        if normalized in {"1", "true", "yes", "on"}:
            return True
        if normalized in {"0", "false", "no", "off"}:
            return False
    return bool(value)


def coerce_backend_snapshot(payload: object) -> TimelineBackendSnapshot:
    if isinstance(payload, TimelineBackendSnapshot):
        return payload
    if isinstance(payload, Mapping):
        normalized: dict[str, Any] = {}
        for field in fields(TimelineBackendSnapshot):
            if field.name in payload:
                normalized[field.name] = payload[field.name]
        return TimelineBackendSnapshot(
            source_type=(
                str(normalized.get("source_type"))
                if normalized.get("source_type") is not None
                else None
            ),
            frame_count=(
                _coerce_int(normalized.get("frame_count"))
                if normalized.get("frame_count") is not None
                else None
            ),
            frame_rate=(
                _coerce_float(normalized.get("frame_rate"))
                if normalized.get("frame_rate") is not None
                else None
            ),
            current_frame=(
                _coerce_int(normalized.get("current_frame"))
                if normalized.get("current_frame") is not None
                else None
            ),
            current_timestamp_ms=(
                _coerce_int(normalized.get("current_timestamp_ms"))
                if normalized.get("current_timestamp_ms") is not None
                else None
            ),
            playback_state=(
                str(normalized.get("playback_state"))
                if normalized.get("playback_state") is not None
                else None
            ),
            playback_speed=(
                _coerce_float(normalized.get("playback_speed"))
                if normalized.get("playback_speed") is not None
                else None
            ),
            loop_enabled=(
                _coerce_bool(normalized.get("loop_enabled"))
                if normalized.get("loop_enabled") is not None
                else None
            ),
            has_external_source=(
                _coerce_bool(normalized.get("has_external_source"))
                if normalized.get("has_external_source") is not None
                else None
            ),
            status_message=(
                str(normalized.get("status_message"))
                if normalized.get("status_message") is not None
                else None
            ),
        )
    return TimelineBackendSnapshot()


def frame_to_timestamp_ms(frame_index: int, frame_rate: float) -> int:
    if frame_rate <= 0:
        return max(0, int(frame_index))
    return max(0, int(round((max(0, int(frame_index)) * 1000.0) / frame_rate)))


def visible_window_size(frame_count: int, zoom_level: float) -> int:
    if frame_count <= 0:
        return 0
    normalized_zoom = max(0.25, float(zoom_level))
    return max(1, min(frame_count, int(round(frame_count / normalized_zoom))))


def centered_visible_range(
    frame_count: int,
    current_frame: int,
    zoom_level: float,
) -> tuple[int, int]:
    if frame_count <= 0:
        return 0, 0
    window_size = visible_window_size(frame_count, zoom_level)
    half_window = window_size // 2
    start_frame = max(0, int(current_frame) - half_window)
    end_frame = min(frame_count - 1, start_frame + window_size - 1)
    start_frame = max(0, end_frame - window_size + 1)
    return start_frame, end_frame


def merge_runtime_state(
    state: TimelineRuntimeState,
    snapshot: TimelineBackendSnapshot,
) -> TimelineRuntimeState:
    merged = replace(state)
    if snapshot.source_type is not None:
        merged.source_type = snapshot.source_type
    if snapshot.frame_count is not None:
        merged.frame_count = max(0, snapshot.frame_count)
        merged.can_play = merged.frame_count > 0
        merged.can_scrub = merged.frame_count > 0
    if snapshot.frame_rate is not None:
        merged.frame_rate = max(0.0, snapshot.frame_rate)
    if snapshot.current_frame is not None:
        upper_bound = max(0, merged.frame_count - 1)
        merged.current_frame = max(0, min(snapshot.current_frame, upper_bound))
    if snapshot.current_timestamp_ms is not None:
        merged.current_timestamp_ms = max(0, snapshot.current_timestamp_ms)
    elif snapshot.current_frame is not None:
        merged.current_timestamp_ms = frame_to_timestamp_ms(
            merged.current_frame,
            merged.frame_rate,
        )
    if snapshot.playback_state is not None:
        merged.playback_state = snapshot.playback_state
    if snapshot.playback_speed is not None:
        merged.playback_speed = max(0.01, snapshot.playback_speed)
    if snapshot.loop_enabled is not None:
        merged.loop_enabled = snapshot.loop_enabled
    if snapshot.has_external_source is not None:
        merged.has_external_source = snapshot.has_external_source
    if snapshot.status_message is not None:
        merged.status_message = snapshot.status_message
    if merged.frame_count <= 0:
        merged.current_frame = 0
        merged.current_timestamp_ms = 0
        merged.total_duration_ms = 0
        merged.visible_start_frame = 0
        merged.visible_end_frame = 0
    else:
        merged.total_duration_ms = frame_to_timestamp_ms(
            max(0, merged.frame_count - 1),
            merged.frame_rate,
        )
        if merged.visible_end_frame <= merged.visible_start_frame:
            (
                merged.visible_start_frame,
                merged.visible_end_frame,
            ) = centered_visible_range(
                merged.frame_count,
                merged.current_frame,
                merged.zoom_level,
            )
        merged.visible_end_frame = min(merged.visible_end_frame, merged.frame_count - 1)
        merged.visible_start_frame = max(
            0,
            min(merged.visible_start_frame, merged.visible_end_frame),
        )
    return merged
