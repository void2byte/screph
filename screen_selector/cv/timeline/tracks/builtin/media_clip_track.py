from __future__ import annotations

from dataclasses import replace
from pathlib import Path
from typing import Any, Mapping

from PySide6.QtCore import QCoreApplication

from ...clip_colors import clip_color
from ..base import TimelineTrackProvider
from ..models import (
    TimelineTrackContext,
    TimelineTrackDescriptor,
    TimelineTrackItem,
    TimelineTrackSlice,
)


class MediaClipTrack(TimelineTrackProvider):
    """Timeline clip instances built from imported files and folders."""

    def __init__(self, source: object | None = None) -> None:
        self._source = source
        self._descriptor = TimelineTrackDescriptor(
            track_id="builtin.media_clips",
            title="Clips",
            order=2,
            height=44,
        )

    @property
    def descriptor(self) -> TimelineTrackDescriptor:
        return replace(
            self._descriptor,
            title=QCoreApplication.translate('MediaClipTrack', "Клипы"),
        )

    def build_slice(self, context: TimelineTrackContext) -> TimelineTrackSlice:
        if context.frame_count <= 0:
            return TimelineTrackSlice(
                descriptor=self.descriptor,
                summary=QCoreApplication.translate('MediaClipTrack', "Нет клипов"),
            )

        clips = self._clips()
        if not clips:
            return TimelineTrackSlice(
                descriptor=self.descriptor,
                summary=QCoreApplication.translate('MediaClipTrack', "Клипы недоступны"),
            )

        start_frame = max(0, min(context.visible_start_frame, context.frame_count - 1))
        end_frame = max(start_frame, min(context.visible_end_frame, context.frame_count - 1))
        items: list[TimelineTrackItem] = []
        # Translated once per slice: every refresh visits each clip.
        tooltip_template = self._tooltip_template()
        kind_labels = self._source_kind_labels()
        for order, clip in enumerate(clips):
            clip_start = self._safe_int(clip.get("start_frame"), default=0)
            clip_end = self._safe_int(clip.get("end_frame"), default=clip_start)
            if clip_end < start_frame or clip_start > end_frame:
                continue

            source_path = str(clip.get("source_path") or "")
            source_kind = str(clip.get("source_kind") or "")
            label = str(clip.get("label") or Path(source_path).name or source_path)
            visible_item_start = max(start_frame, clip_start)
            visible_item_end = min(end_frame, clip_end)
            metadata = dict(clip)
            metadata["kind"] = "media_clip"
            metadata["source_path"] = source_path
            metadata["source_kind"] = source_kind

            items.append(
                TimelineTrackItem(
                    start_frame=visible_item_start,
                    end_frame=visible_item_end,
                    color=clip_color(order),
                    label=label,
                    tooltip=self._clip_tooltip(
                        label, source_kind, clip,
                        template=tooltip_template, kind_labels=kind_labels,
                    ),
                    emphasis=clip_start <= context.current_frame <= clip_end,
                    anchor_frame=visible_item_start,
                    badge_color="#f8fafc" if source_kind == "video_file" else "",
                    metadata=metadata,
                )
            )

        return TimelineTrackSlice(
            descriptor=self.descriptor,
            items=tuple(items),
            summary=QCoreApplication.translate('MediaClipTrack', "Клипов: {count}").format(count=len(clips)),
        )

    def _clips(self) -> tuple[dict[str, Any], ...]:
        source = self._resolve_clip_source()
        if source is None:
            return ()
        getter = getattr(source, "get_timeline_media_clips", None)
        if not callable(getter):
            return ()
        try:
            raw_clips = getter()
        except Exception:
            return ()
        normalized: list[dict[str, Any]] = []
        for clip in raw_clips or ():
            if isinstance(clip, Mapping):
                normalized.append(dict(clip))
        normalized.sort(key=lambda clip: self._safe_int(clip.get("start_frame"), default=0))
        return tuple(normalized)

    def _resolve_clip_source(self) -> object | None:
        candidates = [
            self._source,
            getattr(self._source, "timeline_frame_source", None),
            getattr(self._source, "frame_source", None),
            getattr(self._source, "model", None),
        ]
        for candidate in candidates:
            if callable(getattr(candidate, "get_timeline_media_clips", None)):
                return candidate
        return None

    def _clip_tooltip(
        self,
        label: str,
        source_kind: str,
        clip: dict[str, Any],
        *,
        template: str | None = None,
        kind_labels: dict[str, str] | None = None,
    ) -> str:
        frame_count = self._safe_int(clip.get("frame_count"), default=0)
        start_frame = self._safe_int(clip.get("start_frame"), default=0) + 1
        end_frame = self._safe_int(clip.get("end_frame"), default=start_frame - 1) + 1
        if kind_labels is None:
            kind_labels = self._source_kind_labels()
        kind = str(source_kind or "")
        text = (template or self._tooltip_template()).format(
            label=label,
            kind=kind_labels[kind] if kind in kind_labels else kind_labels[""],
            start=start_frame,
            end=end_frame,
            count=frame_count,
        )
        description = str(clip.get("description") or "")
        return f"{text}\n{description}" if description else text

    def _tooltip_template(self) -> str:
        return QCoreApplication.translate('MediaClipTrack', "{label} · {kind} · кадры {start}-{end} · {count}")

    def _source_kind_labels(self) -> dict[str, str]:
        """Current-language labels; the empty key is the unknown-source label."""
        return {
            "image_folder": QCoreApplication.translate('MediaClipTrack', "папка"),
            "image_file": QCoreApplication.translate('MediaClipTrack', "изображение"),
            "video_file": QCoreApplication.translate('MediaClipTrack', "видео"),
            "": QCoreApplication.translate('MediaClipTrack', "источник"),
        }

    def _source_kind_label(self, source_kind: str) -> str:
        labels = self._source_kind_labels()
        kind = str(source_kind or "")
        return labels[kind] if kind in labels else labels[""]

    def _safe_int(self, value: object, *, default: int = 0) -> int:
        try:
            return int(value)
        except (TypeError, ValueError):
            return default
