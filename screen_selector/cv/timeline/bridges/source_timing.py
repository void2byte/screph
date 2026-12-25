from __future__ import annotations

from math import isfinite

from screen_selector.capture.domain.media_timing import TimelineTimeMap


def source_frame_manager(owner: object | None):
    manager = getattr(owner, "frame_manager", None)
    if manager is None:
        manager = getattr(getattr(owner, "model", None), "frame_manager", None)
    if manager is None and callable(getattr(owner, "get_timeline_time_map", None)):
        manager = owner
    return manager


def source_time_map(owner: object | None) -> TimelineTimeMap | None:
    getter = getattr(source_frame_manager(owner), "get_timeline_time_map", None)
    timing = getter() if callable(getter) else None
    if timing is not None and not isinstance(timing, TimelineTimeMap):
        raise TypeError("Capture returned an invalid timeline time map")
    return timing


def source_timestamp_ms(owner: object | None, frame_index: int) -> int | None:
    timing = source_time_map(owner)
    if timing is None or not 0 <= frame_index < timing.frame_count:
        return None
    timestamp_ns = timing.frame_timing(frame_index).timeline_timestamp_ns
    return round(timestamp_ns / 1_000_000) if timestamp_ns is not None else None


def source_timing_snapshot(owner: object | None) -> dict:
    """Explicit update also clears the previous external map on source change."""
    return dict(time_map=source_time_map(owner), time_map_updated=True)

def media_timeline_frame_rate(owner: object | None) -> float | None:
    """Project uniform video timing; None leaves live-capture timing unchanged.

    A scalar FPS cannot describe image collections or mixed-rate media. Return
    zero for those sources so the UI shows unknown time rather than capture FPS.
    This is nominal frame timing, not a variable-frame-rate PTS calculation.
    """
    manager = source_frame_manager(owner)
    getter = getattr(manager, "get_timeline_media_source_specs", None)
    specs = tuple(getter()) if callable(getter) else ()
    if not specs:
        return None
    rates = []
    for spec in specs:
        if spec.kind != "video_file":
            return 0.0
        try:
            fps = float(spec.fps)
        except (TypeError, ValueError):
            return 0.0
        if not isfinite(fps) or fps <= 0:
            return 0.0
        rates.append(fps)
    return rates[0] if all(rate == rates[0] for rate in rates) else 0.0
