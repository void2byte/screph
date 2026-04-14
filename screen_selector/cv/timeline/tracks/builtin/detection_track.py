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


class DetectionTrack(TimelineTrackProvider):
    def __init__(self, metrics_source: object | None = None) -> None:
        self._metrics_source = metrics_source
        self._descriptor = TimelineTrackDescriptor(
            track_id="builtin.detections",
            title="Detections",
            order=30,
            height=48,
        )

    @property
    def descriptor(self) -> TimelineTrackDescriptor:
        return self._descriptor

    def build_slice(self, context: TimelineTrackContext) -> TimelineTrackSlice:
        if context.frame_count <= 0:
            return TimelineTrackSlice(
                descriptor=self._descriptor,
                summary="No detections",
            )

        start_frame = max(0, min(context.visible_start_frame, context.frame_count - 1))
        end_frame = max(start_frame, min(context.visible_end_frame, context.frame_count - 1))
        payload = self._resolve_detection_payload()
        detection_count, labels = self._extract_detection_summary(payload)
        items = self._build_items(
            context,
            start_frame,
            end_frame,
            detection_count,
            labels,
        )

        if not items:
            return TimelineTrackSlice(
                descriptor=self._descriptor,
                summary="Detections unavailable",
            )

        summary_parts = [f"Objects: {detection_count}"]
        if labels:
            summary_parts.append(", ".join(labels[:3]))
        return TimelineTrackSlice(
            descriptor=self._descriptor,
            items=tuple(items),
            summary=" | ".join(summary_parts),
        )

    def _resolve_detection_payload(self) -> Any:
        metrics = self._extract_metrics(self._metrics_source)
        if "detections" in metrics:
            return metrics.get("detections")
        return metrics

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

    def _extract_detection_summary(self, payload: Any) -> tuple[int, list[str]]:
        if isinstance(payload, Mapping):
            detection_count = self._normalize_int(payload.get("objects"))
            class_names = self._normalize_labels(payload.get("class_names"))
            if detection_count > 0 or class_names:
                return max(detection_count, len(class_names)), class_names

            labels = self._normalize_labels(payload.get("labels"))
            if labels:
                return len(labels), labels

            elements = payload.get("elements")
            if isinstance(elements, Sequence) and not isinstance(elements, (str, bytes)):
                element_labels = [
                    self._normalize_label(
                        item.get("label") or item.get("class_name") or item.get("name")
                    )
                    for item in elements
                    if isinstance(item, Mapping)
                ]
                element_labels = [label for label in element_labels if label]
                if element_labels:
                    return len(element_labels), element_labels

            classes = self._normalize_int(payload.get("classes"))
            if classes > 0:
                return classes, []

        if isinstance(payload, Sequence) and not isinstance(payload, (str, bytes)):
            labels = [
                self._normalize_label(
                    item.get("label") or item.get("class_name") or item.get("name")
                )
                for item in payload
                if isinstance(item, Mapping)
            ]
            labels = [label for label in labels if label]
            return max(len(payload), len(labels)), labels

        return 0, []

    def _build_items(
        self,
        context: TimelineTrackContext,
        start_frame: int,
        end_frame: int,
        detection_count: int,
        labels: list[str],
    ) -> list[TimelineTrackItem]:
        visible_span = max(1, end_frame - start_frame + 1)
        bucket_count = min(8, max(3, visible_span))
        bucket_size = max(1, visible_span // bucket_count)

        if detection_count <= 0 and not labels:
            labels = ["idle"]

        items: list[TimelineTrackItem] = []
        for index in range(bucket_count):
            item_start = min(end_frame, start_frame + index * bucket_size)
            item_end = min(end_frame, item_start + bucket_size - 1)
            if index == bucket_count - 1:
                item_end = end_frame

            label = labels[index % len(labels)] if labels else f"objects:{detection_count}"
            density = min(1.0, max(0.15, detection_count / max(1, bucket_count * 2)))
            color = self._density_color(density, label)
            items.append(
                TimelineTrackItem(
                    start_frame=item_start,
                    end_frame=item_end,
                    color=color,
                    label=label[:18],
                    tooltip=f"{label} | objects={detection_count}",
                    emphasis=item_start <= context.current_frame <= item_end,
                )
            )
        return items

    def _normalize_labels(self, raw_value: Any) -> list[str]:
        if not isinstance(raw_value, Sequence) or isinstance(raw_value, (str, bytes)):
            return []
        labels = [self._normalize_label(item) for item in raw_value]
        return [label for label in labels if label]

    def _normalize_label(self, raw_value: Any) -> str:
        if raw_value is None:
            return ""
        return str(raw_value).strip()

    def _normalize_int(self, raw_value: Any) -> int:
        try:
            return max(0, int(raw_value))
        except (TypeError, ValueError):
            return 0

    def _density_color(self, density: float, label: str) -> str:
        seed = sum(ord(char) for char in label)
        red = 70 + int(100 * density)
        green = 80 + seed % 90
        blue = 110 + (seed * 3) % 100
        return f"#{red:02x}{green:02x}{blue:02x}"
