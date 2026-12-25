from __future__ import annotations

import logging
from collections.abc import Mapping, Sequence
from dataclasses import replace

from PySide6.QtCore import QCoreApplication

from ..base import TimelineTrackProvider
from ..models import (
    TimelineTrackContext,
    TimelineTrackDescriptor,
    TimelineTrackItem,
    TimelineTrackSlice,
)

logger = logging.getLogger(__name__)


class FrameBoundSeriesTrack(TimelineTrackProvider):
    def __init__(self, source: object | None = None) -> None:
        self._source = source
        self._descriptor = TimelineTrackDescriptor(
            track_id="builtin.frame_bound_series",
            title="Frame captures",
            order=12,
            height=30,
            render_mode="markers",
        )

    @property
    def descriptor(self) -> TimelineTrackDescriptor:
        return replace(self._descriptor, title=QCoreApplication.translate('FrameBoundSeriesTrack', "Захваты рамки"))

    def build_slice(self, context: TimelineTrackContext) -> TimelineTrackSlice:
        area_id = self._active_area_id()
        if not area_id or context.frame_count <= 0:
            return TimelineTrackSlice(descriptor=self.descriptor)

        captures = self._captures(area_id)
        items: list[TimelineTrackItem] = []
        for capture in captures:
            frame_index = self._frame_index(capture)
            if frame_index is None or not (
                context.visible_start_frame
                <= frame_index
                <= context.visible_end_frame
            ):
                continue
            metadata = dict(capture)
            metadata.update(
                {
                    "kind": "frame_bound_series_capture",
                    "area_id": area_id,
                    "frame_index": frame_index,
                }
            )
            items.append(
                TimelineTrackItem(
                    start_frame=frame_index,
                    end_frame=frame_index,
                    anchor_frame=frame_index,
                    color="#e59f2a",
                    badge_color="#e59f2a",
                    label=str(frame_index + 1),
                    tooltip=QCoreApplication.translate('FrameBoundSeriesTrack', "Захват рамки на кадре {frame}").format(
                        frame=frame_index + 1
                    ),
                    emphasis=frame_index == context.current_frame,
                    metadata=metadata,
                )
            )

        items.sort(key=lambda item: item.start_frame)
        return TimelineTrackSlice(
            descriptor=self.descriptor,
            items=tuple(items),
            summary=(
                QCoreApplication.translate('FrameBoundSeriesTrack', "Захватов: {count}").format(count=len(items))
                if items
                else ""
            ),
        )

    def _active_area_id(self) -> str:
        getter = getattr(
            self._source,
            "get_active_frame_bound_series_area_id",
            None,
        )
        if not callable(getter):
            return ""
        try:
            return str(getter() or "").strip()
        except Exception:
            logger.exception("Failed to resolve active frame-bound series area")
            return ""

    def _captures(self, area_id: str) -> tuple[Mapping[str, object], ...]:
        getter = getattr(self._source, "get_frame_bound_series_captures", None)
        if not callable(getter):
            return ()
        try:
            captures = getter(area_id)
        except Exception:
            logger.exception(
                "Failed to resolve frame-bound captures for area_id=%s",
                area_id,
            )
            return ()
        if not isinstance(captures, Sequence) or isinstance(captures, (str, bytes)):
            logger.error(
                "Invalid frame-bound captures payload for area_id=%s: %r",
                area_id,
                type(captures).__name__,
            )
            return ()
        return tuple(capture for capture in captures if isinstance(capture, Mapping))

    @staticmethod
    def _frame_index(capture: Mapping[str, object]) -> int | None:
        try:
            frame_index = int(capture["frame_index"])
        except (KeyError, TypeError, ValueError):
            logger.error("Frame-bound capture has invalid frame_index: %r", capture)
            return None
        return frame_index if frame_index >= 0 else None
