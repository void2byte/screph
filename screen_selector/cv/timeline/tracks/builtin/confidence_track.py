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


class ConfidenceTrack(TimelineTrackProvider):
    def __init__(self, metrics_source: object | None = None) -> None:
        self._metrics_source = metrics_source
        self._descriptor = TimelineTrackDescriptor(
            track_id="builtin.confidence",
            title="Confidence",
            order=10,
            height=44,
        )

    @property
    def descriptor(self) -> TimelineTrackDescriptor:
        return self._descriptor

    def build_slice(self, context: TimelineTrackContext) -> TimelineTrackSlice:
        if context.frame_count <= 0:
            return TimelineTrackSlice(
                descriptor=self._descriptor,
                summary="No confidence data",
            )

        start_frame = max(0, min(context.visible_start_frame, context.frame_count - 1))
        end_frame = max(start_frame, min(context.visible_end_frame, context.frame_count - 1))
        values = self._resolve_confidences(context, start_frame, end_frame)
        if not values:
            return TimelineTrackSlice(
                descriptor=self._descriptor,
                summary="Confidence unavailable",
            )

        visible_span = max(1, end_frame - start_frame + 1)
        bucket_count = min(10, max(4, len(values)))
        bucket_size = max(1, visible_span // bucket_count)
        items: list[TimelineTrackItem] = []
        avg_confidence = sum(values) / max(1, len(values))

        for index, value in enumerate(values[:bucket_count]):
            item_start = min(end_frame, start_frame + index * bucket_size)
            item_end = min(end_frame, item_start + bucket_size - 1)
            if index == min(bucket_count, len(values)) - 1:
                item_end = end_frame
            intensity = max(0.0, min(float(value), 1.0))
            blue = int(120 + 110 * intensity)
            red = int(70 + 120 * (1.0 - intensity))
            color = f"#{red:02x}64{blue:02x}"
            items.append(
                TimelineTrackItem(
                    start_frame=item_start,
                    end_frame=item_end,
                    color=color,
                    label=f"{int(round(intensity * 100))}%",
                    tooltip=f"confidence={intensity:.2f}",
                    emphasis=intensity >= 0.75,
                )
            )

        return TimelineTrackSlice(
            descriptor=self._descriptor,
            items=tuple(items),
            summary=f"Avg: {avg_confidence:.2f}",
        )

    def _resolve_confidences(
        self,
        context: TimelineTrackContext,
        start_frame: int,
        end_frame: int,
    ) -> list[float]:
        metrics = self._extract_metrics(self._metrics_source)
        values = self._extract_confidence_values(metrics)
        if values:
            return values
        return self._build_fallback_values(context, start_frame, end_frame)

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

    def _extract_confidence_values(self, metrics: Mapping[str, Any]) -> list[float]:
        direct_keys = (
            "confidences",
            "confidence_scores",
            "scores",
            "ui_confidences",
        )
        for key in direct_keys:
            raw_value = metrics.get(key)
            values = self._normalize_sequence(raw_value)
            if values:
                return values

        elements = metrics.get("elements")
        if isinstance(elements, Sequence) and not isinstance(elements, (str, bytes)):
            values = [
                self._normalize_scalar(item.get("confidence"))
                for item in elements
                if isinstance(item, Mapping) and item.get("confidence") is not None
            ]
            values = [value for value in values if value is not None]
            if values:
                return values

        scalar_keys = ("confidence", "avg_conf", "ui_confidence", "score")
        for key in scalar_keys:
            normalized = self._normalize_scalar(metrics.get(key))
            if normalized is not None:
                return [normalized]
        return []

    def _normalize_sequence(self, raw_value: Any) -> list[float]:
        if not isinstance(raw_value, Sequence) or isinstance(raw_value, (str, bytes)):
            return []
        values = [
            self._normalize_scalar(item)
            for item in raw_value
        ]
        return [value for value in values if value is not None]

    def _normalize_scalar(self, raw_value: Any) -> float | None:
        try:
            value = float(raw_value)
        except (TypeError, ValueError):
            return None
        if value > 1.0:
            value /= 100.0
        return max(0.0, min(value, 1.0))

    def _build_fallback_values(
        self,
        context: TimelineTrackContext,
        start_frame: int,
        end_frame: int,
    ) -> list[float]:
        visible_span = max(1, end_frame - start_frame + 1)
        bucket_count = min(10, max(4, visible_span))
        center_frame = context.current_frame
        denominator = max(1, visible_span - 1)
        values: list[float] = []
        for index in range(bucket_count):
            relative = index / denominator if bucket_count > 1 else 0.0
            frame_index = min(end_frame, start_frame + int(round(relative * (visible_span - 1))))
            distance = abs(frame_index - center_frame) / max(1, visible_span)
            zoom_gain = min(0.25, max(0.0, (context.zoom_level - 1.0) * 0.08))
            value = max(0.15, min(0.95, 0.82 - distance + zoom_gain))
            values.append(value)
        return values
