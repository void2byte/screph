"""Read-only Canvas Dataset annotations on the shared Capture timeline."""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Callable, Iterable, Mapping
from dataclasses import replace

from PySide6.QtCore import QCoreApplication

from screen_selector.capture.domain.temporal_identity import TimelineMappingService
from screen_selector.selector.application.authoring.frame_scope import parse_source_frame_ref
from screen_selector.cv.timeline.tracks import (
    TimelineTrackContext,
    TimelineTrackDescriptor,
    TimelineTrackItem,
    TimelineTrackRegistry,
    TimelineTrackSlice,
)
from screen_selector.selector.domain.dataset_annotations import dataset_annotation
from screen_selector.selector.domain.dataset_relations import dataset_binding


class DatasetTimelineTrack:
    """Project annotated Canvas elements into bounded, compact frame markers."""

    _descriptor = TimelineTrackDescriptor(
        track_id="selector.dataset_elements",
        title="Dataset annotations",
        order=35,
        height=30,
        render_mode="markers",
    )

    def __init__(
        self,
        elements: Callable[[], Iterable[object]],
        mapping_service: Callable[[], TimelineMappingService | None],
    ) -> None:
        self._elements = elements
        self._mapping_service = mapping_service

    @property
    def descriptor(self) -> TimelineTrackDescriptor:
        return replace(
            self._descriptor,
            title=QCoreApplication.translate(
                "DatasetTimelineTrack", "Элементы датасета"
            ),
        )

    def build_slice(self, context: TimelineTrackContext) -> TimelineTrackSlice:
        descriptor = self.descriptor
        mapping = self._mapping_service()
        if mapping is None or context.frame_count <= 0:
            return TimelineTrackSlice(descriptor)

        first = max(0, context.visible_start_frame)
        last = min(context.frame_count - 1, context.visible_end_frame)
        if last < first:
            return TimelineTrackSlice(descriptor)

        by_frame: dict[int, list[dict[str, object]]] = defaultdict(list)
        for element in self._elements():
            annotation = dataset_annotation(element)
            if annotation is None:
                continue
            properties = getattr(element, "properties", {})
            if not isinstance(properties, Mapping):
                continue
            original_ref = properties.get("geometry_source_frame_ref")
            source_ref = parse_source_frame_ref(original_ref)
            if source_ref is None:
                continue
            binding = dataset_binding(element)
            assert binding is not None  # Enforced by dataset_annotation().
            record = {
                "element_id": str(getattr(element, "id", "")),
                "dataset_id": annotation["dataset_id"],
                "dataset_name": binding["name"],
                "class_id": annotation["class_id"],
                "class_name": annotation["class_name"],
                "geometry_source_frame_ref": original_ref,
                "source_frame_ref": source_ref.to_dict(),
            }
            for placement in mapping.project_source_ref(source_ref):
                frame = placement.timeline_frame_index
                if first <= frame <= last:
                    by_frame[frame].append(record)

        items: list[TimelineTrackItem] = []
        for frame, records in sorted(by_frame.items()):
            records.sort(key=lambda record: str(record["element_id"]))
            details = "\n".join(
                QCoreApplication.translate(
                    "DatasetTimelineTrack",
                    "Датасет {dataset} ({dataset_id}), класс {class_name} "
                    "({class_id}), элемент {element_id}",
                ).format(
                    dataset=record["dataset_name"],
                    dataset_id=record["dataset_id"],
                    class_name=record["class_name"],
                    class_id=record["class_id"],
                    element_id=record["element_id"],
                )
                for record in records
            )
            items.append(
                TimelineTrackItem(
                    start_frame=frame,
                    end_frame=frame,
                    anchor_frame=frame,
                    color="#9562d9",
                    badge_color="#9562d9",
                    label=str(len(records)),
                    tooltip=details,
                    item_id=f"dataset:{frame}",
                    metadata={
                        "kind": "dataset_annotation",
                        "frame_index": frame,
                        "annotations": tuple(records),
                        "element_ids": tuple(record["element_id"] for record in records),
                    },
                )
            )
        return TimelineTrackSlice(
            descriptor=descriptor,
            items=tuple(items),
            summary=(
                QCoreApplication.translate(
                    "DatasetTimelineTrack", "Размеченных кадров: {count}"
                ).format(count=len(items))
                if items
                else ""
            ),
        )


class DatasetTimelinePlugin:
    """Register the single Dataset marker track without owning Canvas state."""

    plugin_id = "selector.dataset_timeline"

    def __init__(
        self,
        elements: Callable[[], Iterable[object]],
        mapping_service: Callable[[], TimelineMappingService | None],
    ) -> None:
        self.provider = DatasetTimelineTrack(elements, mapping_service)

    def register(self, track_registry: TimelineTrackRegistry) -> None:
        track_registry.register(self.provider)

    def unregister(self, track_registry: TimelineTrackRegistry) -> None:
        track_registry.unregister(self.provider.descriptor.track_id)


__all__ = ["DatasetTimelinePlugin", "DatasetTimelineTrack"]
