from __future__ import annotations

from dataclasses import replace
from math import ceil

from PySide6.QtCore import QCoreApplication

from ..base import TimelineTrackProvider
from ..models import (
    TimelineTrackContext,
    TimelineTrackDescriptor,
    TimelineTrackItem,
    TimelineTrackSlice,
)


class FilmstripTrack(TimelineTrackProvider):
    def __init__(self, source: object | None = None) -> None:
        self._source = source
        self._descriptor = TimelineTrackDescriptor(
            track_id="builtin.filmstrip",
            title="Filmstrip",
            order=0,
            height=60,
            render_mode="filmstrip",
        )

    @property
    def descriptor(self) -> TimelineTrackDescriptor:
        compact_getter = getattr(self._source, "is_timeline_compact_mode", None)
        compact_mode = bool(compact_getter()) if callable(compact_getter) else False
        return replace(
            self._descriptor,
            title=QCoreApplication.translate('FilmstripTrack', "Миниатюры"),
            height=44 if compact_mode else self._descriptor.height,
        )

    def build_slice(self, context: TimelineTrackContext) -> TimelineTrackSlice:
        if context.frame_count <= 0:
            return TimelineTrackSlice(
                descriptor=self.descriptor,
                summary=QCoreApplication.translate('FilmstripTrack', "Нет кадров"),
            )
        thumbnail_getter = getattr(self._source, "peek_timeline_thumbnail", None)
        source_ready_getter = getattr(self._source, "has_timeline_thumbnail_source", None)
        visibility_getter = getattr(self._source, "has_timeline_filmstrip_enabled", None)
        if not callable(thumbnail_getter) or (
            callable(source_ready_getter) and not source_ready_getter()
        ) or (
            callable(visibility_getter) and not visibility_getter()
        ):
            return TimelineTrackSlice(
                descriptor=self.descriptor,
                summary=(
                    QCoreApplication.translate('FilmstripTrack', "Миниатюры скрыты")
                    if callable(visibility_getter) and not visibility_getter()
                    else QCoreApplication.translate('FilmstripTrack', "Миниатюры недоступны")
                ),
            )

        start_frame = max(0, min(context.visible_start_frame, context.frame_count - 1))
        end_frame = max(start_frame, min(context.visible_end_frame, context.frame_count - 1))
        visible_span = max(1, end_frame - start_frame + 1)
        thumbnail_height = max(24, self.descriptor.height - 28)
        thumbnail_width = self._resolve_thumbnail_width(context)
        tile_count = min(
            visible_span,
            self._resolve_tile_count(context, visible_span, thumbnail_width),
        )
        bucket_size = max(1, int(ceil(visible_span / max(1, tile_count))))

        items: list[TimelineTrackItem] = []
        for index in range(tile_count):
            item_start = min(end_frame, start_frame + index * bucket_size)
            item_end = min(end_frame, item_start + bucket_size - 1)
            if index == tile_count - 1:
                item_end = end_frame
            representative_frame = item_start + (max(0, item_end - item_start) // 2)
            thumbnail = self._get_thumbnail(
                thumbnail_getter,
                representative_frame,
                thumbnail_width=thumbnail_width,
                thumbnail_height=thumbnail_height,
            )
            thumbnail_state = self._thumbnail_state(representative_frame)
            annotation_label = self._frame_annotation_label(representative_frame)
            tooltip = QCoreApplication.translate('FilmstripTrack', "Кадр {frame}").format(frame=representative_frame + 1)
            if thumbnail_state == "loading":
                tooltip = QCoreApplication.translate('FilmstripTrack', "Кадр {frame} загружается").format(
                    frame=representative_frame + 1,
                )
            elif thumbnail_state == "failed":
                error = self._thumbnail_error(representative_frame)
                tooltip = error or QCoreApplication.translate('FilmstripTrack', "Кадр {frame} не удалось декодировать").format(
                    frame=representative_frame + 1,
                )
            items.append(
                TimelineTrackItem(
                    start_frame=item_start,
                    end_frame=item_end,
                    color=self._thumbnail_color(thumbnail, thumbnail_state),
                    label=f"F{representative_frame + 1}",
                    tooltip=tooltip,
                    emphasis=item_start <= context.current_frame <= item_end,
                    thumbnail_image=thumbnail,
                    anchor_frame=representative_frame,
                    visual_metadata={
                        "thumbnail_state": thumbnail_state,
                        "annotation_empty": bool(annotation_label)
                        and not self._frame_has_annotations(representative_frame),
                    },
                    annotation_label=annotation_label,
                )
            )

        return TimelineTrackSlice(
            descriptor=self.descriptor,
            items=tuple(items),
            summary=QCoreApplication.translate('FilmstripTrack', "Диапазон: {start}-{end} | Миниатюр: {count}").format(
                start=start_frame + 1,
                end=end_frame + 1,
                count=len(items),
            ),
        )

    def _get_thumbnail(
        self,
        thumbnail_getter,
        frame_index: int,
        *,
        thumbnail_width: int,
        thumbnail_height: int,
    ):
        return thumbnail_getter(
            frame_index,
            thumbnail_width=thumbnail_width,
            thumbnail_height=thumbnail_height,
        )

    def _resolve_tile_count(
        self,
        context: TimelineTrackContext,
        visible_span: int,
        thumbnail_width: int,
    ) -> int:
        viewport_width = max(320, int(context.viewport_width or 0))
        inter_tile_gap = 6
        tile_budget = max(24, int(thumbnail_width) + inter_tile_gap)
        viewport_capacity = max(1, (viewport_width + inter_tile_gap) // tile_budget)
        return max(1, min(visible_span, viewport_capacity))

    def _resolve_thumbnail_width(self, context: TimelineTrackContext) -> int:
        zoom_level = max(0.25, float(context.zoom_level))
        if zoom_level <= 0.75:
            return 64
        if zoom_level <= 1.5:
            return 80
        if zoom_level <= 2.5:
            return 96
        return 120

    def _thumbnail_state(self, frame_index: int) -> str:
        state_getter = getattr(self._source, "get_external_frame_state", None)
        if callable(state_getter):
            try:
                payload = state_getter(int(frame_index))
            except Exception:
                payload = {}
            if isinstance(payload, dict):
                state = str(payload.get("state") or "")
                if state in {"queued", "decoding"}:
                    return "loading"
                if state == "failed":
                    return "failed"
        loading_getter = getattr(self._source, "is_timeline_frame_loading", None)
        if callable(loading_getter):
            try:
                if loading_getter(int(frame_index)):
                    return "loading"
            except Exception:
                return "unknown"
        if self._thumbnail_error(frame_index):
            return "failed"
        return "unknown"

    def _thumbnail_error(self, frame_index: int) -> str:
        error_getter = getattr(self._source, "get_timeline_frame_error", None)
        if not callable(error_getter):
            return ""
        try:
            return str(error_getter(int(frame_index)) or "")
        except Exception:
            return ""

    def _frame_has_annotations(self, frame_index: int) -> bool:
        getter = getattr(self._source, "frame_has_annotations", None)
        if not callable(getter):
            return True
        try:
            return bool(getter(int(frame_index)))
        except Exception:
            return True

    def _frame_annotation_label(self, frame_index: int) -> str:
        getter = getattr(self._source, "get_frame_annotation_summary", None)
        if not callable(getter):
            return ""
        try:
            return str(getter(int(frame_index)) or "")
        except Exception:
            return ""

    @staticmethod
    def _thumbnail_color(thumbnail, state: str) -> str:
        if thumbnail is not None:
            return "#334155"
        if state == "loading":
            return "#1e3a8a"
        if state == "failed":
            return "#7f1d1d"
        return "#1f2937"
