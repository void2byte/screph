from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Any

from ..base import TimelineTrackProvider
from ..models import (
    TimelineTrackContext,
    TimelineTrackDescriptor,
    TimelineTrackItem,
    TimelineTrackSlice,
)


class ClassificationTrack(TimelineTrackProvider):
    def __init__(self, metrics_source: object | None = None) -> None:
        self._metrics_source = metrics_source
        self._descriptor = TimelineTrackDescriptor(
            track_id="builtin.classification",
            title="Classes",
            order=20,
            height=44,
        )

    @property
    def descriptor(self) -> TimelineTrackDescriptor:
        return self._descriptor

    def build_slice(self, context: TimelineTrackContext) -> TimelineTrackSlice:
        if context.frame_count <= 0:
            return TimelineTrackSlice(
                descriptor=self._descriptor,
                summary="No class data",
            )

        start_frame = max(0, min(context.visible_start_frame, context.frame_count - 1))
        end_frame = max(start_frame, min(context.visible_end_frame, context.frame_count - 1))
        labels = self._resolve_labels(start_frame, end_frame)
        if not labels:
            return TimelineTrackSlice(
                descriptor=self._descriptor,
                summary="Classes unavailable",
            )

        visible_span = max(1, end_frame - start_frame + 1)
        bucket_count = min(8, max(3, len(labels)))
        bucket_size = max(1, visible_span // bucket_count)
        items: list[TimelineTrackItem] = []

        for index, label in enumerate(labels[:bucket_count]):
            item_start = min(end_frame, start_frame + index * bucket_size)
            item_end = min(end_frame, item_start + bucket_size - 1)
            if index == min(bucket_count, len(labels)) - 1:
                item_end = end_frame
            normalized_label = str(label or "unknown").strip() or "unknown"
            items.append(
                TimelineTrackItem(
                    start_frame=item_start,
                    end_frame=item_end,
                    color=self._label_color(normalized_label),
                    label=normalized_label[:18],
                    tooltip=normalized_label,
                    emphasis=item_start <= context.current_frame <= item_end,
                )
            )

        unique_labels = []
        for label in labels:
            if label not in unique_labels:
                unique_labels.append(label)
        summary = ", ".join(unique_labels[:3])
        if len(unique_labels) > 3:
            summary += "..."

        return TimelineTrackSlice(
            descriptor=self._descriptor,
            items=tuple(items),
            summary=summary or "Classes",
        )

    def _resolve_labels(self, start_frame: int, end_frame: int) -> list[str]:
        metrics = self._extract_metrics(self._metrics_source)
        labels = self._extract_labels(metrics)
        if labels:
            return labels
        return self._build_fallback_labels(start_frame, end_frame)

    def _extract_metrics(self, source: object | None) -> dict[str, Any]:
        if source is None:
            return {}

        candidates = [
            getattr(source, "last_metrics", None),
            getattr(getattr(source, "_pipeline_frame", None), "metrics", None),
            getattr(source, "_full_image_metrics", None),
        ]
        for candidate in candidates:
            if isinstance(candidate, Mapping):
                return dict(candidate)
        return {}

    def _extract_labels(self, metrics: Mapping[str, Any]) -> list[str]:
        direct_keys = (
            "labels",
            "class_names",
            "classes",
            "ui_labels",
            "categories",
        )
        for key in direct_keys:
            raw_value = metrics.get(key)
            labels = self._normalize_labels(raw_value)
            if labels:
                return labels

        elements = metrics.get("elements")
        if isinstance(elements, Sequence) and not isinstance(elements, (str, bytes)):
            labels = [
                self._normalize_label(
                    item.get("label") or item.get("class") or item.get("name")
                )
                for item in elements
                if isinstance(item, Mapping)
            ]
            labels = [label for label in labels if label]
            if labels:
                return labels

        scalar_keys = ("ui_label", "ui_class", "label", "class_name")
        for key in scalar_keys:
            label = self._normalize_label(metrics.get(key))
            if label:
                return [label]
        return []

    def _normalize_labels(self, raw_value: Any) -> list[str]:
        if not isinstance(raw_value, Sequence) or isinstance(raw_value, (str, bytes)):
            return []
        labels = [self._normalize_label(item) for item in raw_value]
        return [label for label in labels if label]

    def _normalize_label(self, raw_value: Any) -> str:
        if raw_value is None:
            return ""
        text = str(raw_value).strip()
        return text

    def _build_fallback_labels(self, start_frame: int, end_frame: int) -> list[str]:
        visible_span = max(1, end_frame - start_frame + 1)
        bucket_count = min(8, max(3, visible_span))
        palette = ("foreground", "object", "candidate", "region")
        labels: list[str] = []
        for index in range(bucket_count):
            labels.append(palette[index % len(palette)])
        return labels

    def _label_color(self, label: str) -> str:
        seed = sum(ord(char) for char in label)
        red = 70 + seed % 100
        green = 90 + (seed * 3) % 100
        blue = 120 + (seed * 5) % 100
        return f"#{red:02x}{green:02x}{blue:02x}"
