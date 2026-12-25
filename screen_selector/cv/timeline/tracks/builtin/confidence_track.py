from __future__ import annotations

from dataclasses import replace
from collections.abc import Mapping, Sequence
from typing import Any

from PySide6.QtCore import QCoreApplication

from ..base import TimelineTrackProvider
from ..models import (
    TimelineTrackContext,
    TimelineTrackDescriptor,
    TimelineTrackItem,
    TimelineTrackSlice,
)
from ._metrics_support import (
    build_bucket_ranges,
    build_result_item_binding,
    resolve_timeline_metrics_history,
    resolve_timeline_metrics_source,
    select_bucket_records,
)


class ConfidenceTrack(TimelineTrackProvider):
    def __init__(self, metrics_source: object | None = None) -> None:
        self._metrics_source = metrics_source
        self._descriptor = TimelineTrackDescriptor(
            track_id="builtin.confidence",
            title="Confidence",
            order=10,
            height=34,
        )

    @property
    def descriptor(self) -> TimelineTrackDescriptor:
        return replace(self._descriptor, title=QCoreApplication.translate('ConfidenceTrack', "Уверенность"))

    def build_slice(self, context: TimelineTrackContext) -> TimelineTrackSlice:
        if context.frame_count <= 0:
            return TimelineTrackSlice(
                descriptor=self.descriptor,
                summary=QCoreApplication.translate('ConfidenceTrack', "Нет данных по уверенности"),
            )

        start_frame = max(0, min(context.visible_start_frame, context.frame_count - 1))
        end_frame = max(start_frame, min(context.visible_end_frame, context.frame_count - 1))
        history = resolve_timeline_metrics_history(self._metrics_source)
        if history is not None:
            records = history.get_records_in_range(start_frame, end_frame)
            return self._build_history_slice(context, start_frame, end_frame, records)
        values = self._resolve_confidences()
        if not values:
            return TimelineTrackSlice(
                descriptor=self.descriptor,
                summary=QCoreApplication.translate('ConfidenceTrack', "Данные по уверенности недоступны"),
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
                    tooltip=QCoreApplication.translate('ConfidenceTrack', "уверенность={value:.2f}").format(value=intensity),
                    emphasis=intensity >= 0.75,
                )
            )

        return TimelineTrackSlice(
            descriptor=self.descriptor,
            items=tuple(items),
            summary=QCoreApplication.translate('ConfidenceTrack', "Среднее: {value:.2f}").format(value=avg_confidence),
        )

    def _build_history_slice(
        self,
        context: TimelineTrackContext,
        start_frame: int,
        end_frame: int,
        records: tuple[object, ...],
    ) -> TimelineTrackSlice:
        items: list[TimelineTrackItem] = []
        aggregated_values: list[float] = []
        for bucket_start, bucket_end in build_bucket_ranges(
            start_frame,
            end_frame,
            max_buckets=10,
        ):
            bucket_records = select_bucket_records(records, bucket_start, bucket_end)
            bucket_values: list[float] = []
            contributing_records = []
            for record in bucket_records:
                values = self._extract_confidence_values(record.metrics)
                if values:
                    bucket_values.extend(values)
                    contributing_records.append(record)
            if not bucket_values:
                continue
            confidence = sum(bucket_values) / len(bucket_values)
            aggregated_values.append(confidence)
            anchor_frame, item_id, metadata = build_result_item_binding(
                tuple(contributing_records),
                result_kind="confidence",
                start_frame=bucket_start,
                end_frame=bucket_end,
            )
            blue = int(120 + 110 * confidence)
            red = int(70 + 120 * (1.0 - confidence))
            color = f"#{red:02x}64{blue:02x}"
            items.append(
                TimelineTrackItem(
                    start_frame=bucket_start,
                    end_frame=bucket_end,
                    color=color,
                    label=f"{int(round(confidence * 100))}%",
                    tooltip=QCoreApplication.translate('ConfidenceTrack', "уверенность={value:.2f}").format(value=confidence),
                    emphasis=bucket_start <= context.current_frame <= bucket_end,
                    anchor_frame=anchor_frame,
                    item_id=item_id,
                    metadata=metadata,
                )
            )
        if not items:
            return TimelineTrackSlice(
                descriptor=self.descriptor,
                summary=QCoreApplication.translate('ConfidenceTrack', "Данные по уверенности недоступны"),
            )
        average = sum(aggregated_values) / len(aggregated_values)
        return TimelineTrackSlice(
            descriptor=self.descriptor,
            items=tuple(items),
            summary=QCoreApplication.translate('ConfidenceTrack', "Среднее: {value:.2f}").format(value=average),
        )

    def _resolve_confidences(self) -> list[float]:
        metrics = self._extract_metrics(self._metrics_source)
        values = self._extract_confidence_values(metrics)
        if values:
            return values
        return []

    def _extract_metrics(self, source: object | None) -> dict[str, Any]:
        source = resolve_timeline_metrics_source(source)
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
