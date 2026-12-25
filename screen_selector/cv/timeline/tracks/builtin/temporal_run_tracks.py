from __future__ import annotations

from dataclasses import replace

from PySide6.QtCore import QCoreApplication

from ..base import TimelineTrackProvider
from ..models import (
    TimelineTrackContext,
    TimelineTrackDescriptor,
    TimelineTrackItem,
    TimelineTrackSlice,
)


def _run_binding(source: object):
    panel = getattr(source, "timeline_metrics_source", None)
    query = getattr(panel, "temporal_run_query_service", None)
    run_id = str(getattr(panel, "active_temporal_run_id", "") or "")
    frame_manager = getattr(getattr(panel, "_capture_model", None), "frame_manager", None)
    if query is None or not run_id or frame_manager is None:
        return None
    return query, run_id, frame_manager.timeline_mapping_service()


def _project(binding, context, *, downsample: bool = False):
    query, run_id, mapping = binding
    return query.reproject_to_timeline(
        run_id,
        mapping_service=mapping,
        start_frame=context.visible_start_frame,
        end_frame=context.visible_end_frame,
        require_indexed=True,
        max_points=(
            max(64, int(context.viewport_width or 0) // 2)
            if downsample and int(context.viewport_width or 0) > 0
            else None
        ),
    )


class TemporalCoverageTrack(TimelineTrackProvider):
    def __init__(self, source: object) -> None:
        self._source = source
        self._descriptor = TimelineTrackDescriptor(
            track_id="builtin.temporal_coverage",
            title="Video CV coverage",
            order=35,
            height=32,
        )

    @property
    def descriptor(self):
        return replace(
            self._descriptor,
            title=QCoreApplication.translate("TemporalCoverageTrack", "Покрытие Video CV"),
        )

    def build_slice(self, context: TimelineTrackContext) -> TimelineTrackSlice:
        binding = _run_binding(self._source)
        if binding is None:
            return TimelineTrackSlice(
                self.descriptor,
                summary=QCoreApplication.translate(
                    "TemporalCoverageTrack", "Не анализировалось"
                ),
            )
        query, run_id, _mapping = binding
        try:
            projections = _project(binding, context, downsample=True)
            record = query.get_run(run_id)
        except Exception as exc:
            return TimelineTrackSlice(
                self.descriptor,
                summary=QCoreApplication.translate(
                    "TemporalCoverageTrack", "Результат устарел: {error}"
                ).format(error=exc),
            )
        items = []
        for projection in projections:
            if projection.issue_codes:
                color, label = "#c94f4f", "error"
            elif projection.observations and not all(item.empty for item in projection.observations):
                color, label = "#4f9f65", "ok"
            else:
                color, label = "#777777", "empty"
            items.append(
                TimelineTrackItem(
                    projection.timeline_frame_index,
                    projection.timeline_frame_index,
                    color,
                    label=label,
                    tooltip=", ".join(projection.issue_codes) or label,
                    emphasis=projection.timeline_frame_index == context.current_frame,
                    anchor_frame=projection.timeline_frame_index,
                    metadata={"run_id": run_id, "sequence": projection.sequence_number},
                    item_id=f"{run_id}:coverage:{projection.sequence_number}",
                )
            )
        return TimelineTrackSlice(
            self.descriptor,
            tuple(items),
            QCoreApplication.translate(
                "TemporalCoverageTrack", "{status}: {visited}/{requested}"
            ).format(
                status=(f"{record.status.value}/stale" if record.stale else record.status.value),
                visited=record.coverage.visited_count,
                requested=record.coverage.requested_count,
            ),
        )


class MotionMetricTrack(TimelineTrackProvider):
    def __init__(self, source: object) -> None:
        self._source = source
        self._descriptor = TimelineTrackDescriptor(
            track_id="builtin.temporal_motion",
            title="Motion",
            order=36,
            height=34,
        )

    @property
    def descriptor(self):
        return replace(
            self._descriptor,
            title=QCoreApplication.translate("MotionMetricTrack", "Движение"),
        )

    def build_slice(self, context: TimelineTrackContext) -> TimelineTrackSlice:
        binding = _run_binding(self._source)
        if binding is None:
            return TimelineTrackSlice(
                self.descriptor,
                summary=QCoreApplication.translate("MotionMetricTrack", "Нет данных"),
            )
        query, run_id, _mapping = binding
        try:
            projections = _project(binding, context, downsample=True)
        except Exception as exc:
            return TimelineTrackSlice(self.descriptor, summary=str(exc))
        items = []
        ratios = []
        for projection in projections:
            motion = next(
                (
                    item
                    for item in projection.observations
                    if item.output_kind == "motion_regions"
                ),
                None,
            )
            if motion is None:
                continue
            ratio = max(0.0, min(1.0, float(motion.payload.get("motion_ratio", 0.0))))
            ratios.append(ratio)
            intensity = int(80 + ratio * 175)
            items.append(
                TimelineTrackItem(
                    projection.timeline_frame_index,
                    projection.timeline_frame_index,
                    f"#{intensity:02x}7840",
                    label=f"{ratio * 100:.0f}%",
                    tooltip=QCoreApplication.translate(
                        "MotionMetricTrack", "Движение: {value:.1%}"
                    ).format(value=ratio),
                    emphasis=projection.timeline_frame_index == context.current_frame,
                    anchor_frame=projection.timeline_frame_index,
                    metadata={"run_id": run_id, "motion_ratio": ratio},
                    item_id=f"{run_id}:motion:{projection.sequence_number}",
                )
            )
        summary = (
            QCoreApplication.translate("MotionMetricTrack", "Среднее: {value:.1%}").format(
                value=sum(ratios) / len(ratios)
            )
            if ratios
            else QCoreApplication.translate("MotionMetricTrack", "Нет движения")
        )
        return TimelineTrackSlice(self.descriptor, tuple(items), summary)


class ObjectTrackTimelineTrack(TimelineTrackProvider):
    def __init__(self, source: object) -> None:
        self._source = source
        self._descriptor = TimelineTrackDescriptor(
            track_id="builtin.temporal_objects",
            title="Object tracks",
            order=37,
            height=36,
        )

    @property
    def descriptor(self):
        return replace(
            self._descriptor,
            title=QCoreApplication.translate("ObjectTrackTimelineTrack", "Треки объектов"),
        )

    def build_slice(self, context: TimelineTrackContext) -> TimelineTrackSlice:
        binding = _run_binding(self._source)
        if binding is None:
            return TimelineTrackSlice(
                self.descriptor,
                summary=QCoreApplication.translate(
                    "ObjectTrackTimelineTrack", "Нет треков"
                ),
            )
        query, run_id, _mapping = binding
        try:
            projections = _project(binding, context)
        except Exception as exc:
            return TimelineTrackSlice(self.descriptor, summary=str(exc))
        items = []
        track_ids = set()
        for projection in projections:
            for observation in projection.observations:
                if observation.output_kind != "track_observation":
                    continue
                track_id = str(observation.payload.get("track_id") or "track")
                state = str(observation.payload.get("state") or "unknown")
                track_ids.add(track_id)
                items.append(
                    TimelineTrackItem(
                        projection.timeline_frame_index,
                        projection.timeline_frame_index,
                        "#38bdf8" if state == "tracked" else "#ef4444",
                        label=track_id if state == "tracked" else "lost",
                        tooltip=f"{track_id}: {state}",
                        emphasis=bool(observation.payload.get("keyframe")),
                        anchor_frame=projection.timeline_frame_index,
                        metadata={
                            "run_id": run_id,
                            "track_id": track_id,
                            "state": state,
                            "keyframe": bool(observation.payload.get("keyframe")),
                        },
                        item_id=f"{run_id}:track:{track_id}:{projection.sequence_number}",
                        edit_capabilities=("keyframe", "state", "trim", "split", "retrack"),
                    )
                )
        return TimelineTrackSlice(
            self.descriptor,
            tuple(items),
            QCoreApplication.translate(
                "ObjectTrackTimelineTrack", "Треков: {count}"
            ).format(count=len(track_ids)),
        )

    def build_slices(self, context: TimelineTrackContext) -> tuple[TimelineTrackSlice, ...]:
        """Build one virtualized visible-range row per logical identity."""
        aggregate = self.build_slice(context)
        if not aggregate.items:
            return (aggregate,)
        panel = getattr(self._source, "timeline_metrics_source", None)
        filter_text = str(getattr(panel, "temporal_track_filter_text", "") or "").strip().lower()
        selected = str(getattr(panel, "selected_temporal_track_id", "") or "")
        grouped: dict[str, list[TimelineTrackItem]] = {}
        for item in aggregate.items:
            track_id = str(item.metadata.get("track_id") or "track")
            searchable = " ".join(
                (
                    track_id,
                    str(item.metadata.get("label") or ""),
                    str(item.metadata.get("state") or ""),
                )
            ).lower()
            if filter_text and filter_text not in searchable:
                continue
            grouped.setdefault(track_id, []).append(item)
        ordered_ids = sorted(grouped, key=lambda value: (value != selected, value.lower()))
        return tuple(
            TimelineTrackSlice(
                TimelineTrackDescriptor(
                    track_id=f"builtin.temporal_objects:{track_id}",
                    title=QCoreApplication.translate(
                        "ObjectTrackTimelineTrack", "Объект: {track_id}"
                    ).format(track_id=track_id),
                    order=self.descriptor.order,
                    height=self.descriptor.height,
                ),
                tuple(grouped[track_id]),
                QCoreApplication.translate(
                    "ObjectTrackTimelineTrack", "Наблюдений в видимом диапазоне: {count}"
                ).format(count=len(grouped[track_id])),
            )
            for track_id in ordered_ids
        )


class OpticalFlowMetricTrack(TimelineTrackProvider):
    def __init__(self, source: object) -> None:
        self._source = source
        self._descriptor = TimelineTrackDescriptor(
            track_id="builtin.temporal_optical_flow",
            title="Optical flow",
            order=38,
            height=34,
        )

    @property
    def descriptor(self):
        return replace(
            self._descriptor,
            title=QCoreApplication.translate("OpticalFlowMetricTrack", "Оптический поток"),
        )

    def build_slice(self, context: TimelineTrackContext) -> TimelineTrackSlice:
        binding = _run_binding(self._source)
        if binding is None:
            return TimelineTrackSlice(self.descriptor, summary="")
        query, run_id, _mapping = binding
        try:
            projections = _project(binding, context, downsample=True)
        except Exception as exc:
            return TimelineTrackSlice(self.descriptor, summary=str(exc))
        items = []
        values = []
        for projection in projections:
            observation = next(
                (
                    item
                    for item in projection.observations
                    if item.output_kind == "optical_flow_metric"
                ),
                None,
            )
            if observation is None:
                continue
            value = max(0.0, float(observation.payload.get("mean_magnitude", 0.0)))
            values.append(value)
            intensity = min(255, 70 + int(value * 40))
            items.append(
                TimelineTrackItem(
                    projection.timeline_frame_index,
                    projection.timeline_frame_index,
                    f"#4f{intensity:02x}d8",
                    label=f"{value:.2f}",
                    tooltip=QCoreApplication.translate(
                        "OpticalFlowMetricTrack", "Средний поток: {value:.3f}"
                    ).format(value=value),
                    anchor_frame=projection.timeline_frame_index,
                    item_id=f"{run_id}:flow:{projection.sequence_number}",
                )
            )
        summary = (
            QCoreApplication.translate(
                "OpticalFlowMetricTrack", "Средний поток: {value:.3f}"
            ).format(value=sum(values) / len(values))
            if values
            else QCoreApplication.translate("OpticalFlowMetricTrack", "Нет данных")
        )
        return TimelineTrackSlice(self.descriptor, tuple(items), summary)


class TemporalEventTrack(TimelineTrackProvider):
    def __init__(self, source: object) -> None:
        self._source = source
        self._descriptor = TimelineTrackDescriptor(
            track_id="builtin.temporal_events",
            title="Events",
            order=39,
            height=36,
        )

    @property
    def descriptor(self):
        return replace(
            self._descriptor,
            title=QCoreApplication.translate("TemporalEventTrack", "События"),
        )

    def build_slice(self, context: TimelineTrackContext) -> TimelineTrackSlice:
        binding = _run_binding(self._source)
        if binding is None:
            return TimelineTrackSlice(self.descriptor, summary="")
        query, run_id, mapping = binding
        try:
            project_events = getattr(query, "project_event_intervals", None)
            if not callable(project_events):
                return TimelineTrackSlice(
                    self.descriptor,
                    summary=QCoreApplication.translate(
                        "TemporalEventTrack",
                        "Typed event projection недоступна",
                    ),
                )
            intervals, issues = project_events(
                run_id,
                mapping_service=mapping,
                start_frame=context.visible_start_frame,
                end_frame=context.visible_end_frame,
                require_indexed=True,
            )
        except Exception as exc:
            return TimelineTrackSlice(self.descriptor, summary=str(exc))
        items = [
            TimelineTrackItem(
                interval.start_frame,
                interval.end_frame,
                "#22c55e",
                label=interval.event_type,
                tooltip=(
                    f"{interval.event_id}: "
                    f"{interval.start_frame}–{interval.end_frame}"
                ),
                emphasis=True,
                anchor_frame=interval.start_frame,
                metadata={
                    "event_id": interval.event_id,
                    "event_type": interval.event_type,
                    "terminal_state": interval.terminal_state,
                    "observation_count": interval.observation_count,
                    "clipped_before": interval.clipped_before,
                    "clipped_after": interval.clipped_after,
                },
                item_id=f"{run_id}:event:{interval.event_id}",
                edit_capabilities=("trim", "create_from_selection"),
            )
            for interval in intervals
        ]
        summary = QCoreApplication.translate(
            "TemporalEventTrack",
            "Событий: {count}",
        ).format(count=len(items))
        if issues:
            summary += " · " + ", ".join(issues)
        return TimelineTrackSlice(
            self.descriptor,
            tuple(items),
            summary,
        )


class SceneBoundaryTrack(TimelineTrackProvider):
    def __init__(self, source: object) -> None:
        self._source = source
        self._descriptor = TimelineTrackDescriptor(
            track_id="builtin.temporal_scene_boundaries",
            title="Scene boundaries",
            order=40,
            height=30,
        )

    @property
    def descriptor(self):
        return replace(
            self._descriptor,
            title=QCoreApplication.translate("SceneBoundaryTrack", "Границы сцен"),
        )

    def build_slice(self, context: TimelineTrackContext) -> TimelineTrackSlice:
        binding = _run_binding(self._source)
        if binding is None:
            return TimelineTrackSlice(self.descriptor, summary="")
        query, run_id, _mapping = binding
        try:
            projections = _project(binding, context)
        except Exception as exc:
            return TimelineTrackSlice(self.descriptor, summary=str(exc))
        items = []
        for projection in projections:
            boundary = next(
                (
                    item for item in projection.observations
                    if item.output_kind == "scene_boundary" and bool(item.payload.get("boundary"))
                ),
                None,
            )
            if boundary is None:
                continue
            score = float(boundary.payload.get("score", 0.0))
            items.append(
                TimelineTrackItem(
                    projection.timeline_frame_index,
                    projection.timeline_frame_index,
                    "#a855f7",
                    label="cut",
                    tooltip=QCoreApplication.translate(
                        "SceneBoundaryTrack", "Смена сцены: {score:.3f}"
                    ).format(score=score),
                    emphasis=True,
                    anchor_frame=projection.timeline_frame_index,
                    metadata={"run_id": run_id, "reset_boundary": True, "score": score},
                    item_id=f"{run_id}:scene:{projection.sequence_number}",
                )
            )
        return TimelineTrackSlice(
            self.descriptor, tuple(items),
            QCoreApplication.translate("SceneBoundaryTrack", "Границ: {count}").format(count=len(items)),
        )


class TemporalRuntimeDiagnosticsTrack(TimelineTrackProvider):
    def __init__(self, source: object) -> None:
        self._source = source
        self._descriptor = TimelineTrackDescriptor(
            track_id="builtin.temporal_runtime_diagnostics",
            title="Runtime diagnostics", order=41, height=34,
        )

    @property
    def descriptor(self):
        return replace(
            self._descriptor,
            title=QCoreApplication.translate("TemporalRuntimeDiagnosticsTrack", "Диагностика выполнения"),
        )

    def build_slice(self, context: TimelineTrackContext) -> TimelineTrackSlice:
        binding = _run_binding(self._source)
        if binding is None:
            return TimelineTrackSlice(self.descriptor, summary="")
        query, run_id, _mapping = binding
        try:
            projections = _project(binding, context, downsample=True)
        except Exception as exc:
            return TimelineTrackSlice(self.descriptor, summary=str(exc))
        items = []
        latencies = []
        for projection in projections:
            values = [
                float(item.payload["node_latency_ms"])
                for item in projection.observations
                if item.payload.get("node_latency_ms") is not None
            ]
            latency = max(values) if values else 0.0
            if latency:
                latencies.append(latency)
            if not projection.issue_codes and not values:
                continue
            items.append(
                TimelineTrackItem(
                    projection.timeline_frame_index, projection.timeline_frame_index,
                    "#ef4444" if projection.issue_codes else "#64748b",
                    label="error" if projection.issue_codes else f"{latency:.1f} ms",
                    tooltip=", ".join(projection.issue_codes) or f"max node latency: {latency:.3f} ms",
                    emphasis=bool(projection.issue_codes),
                    anchor_frame=projection.timeline_frame_index,
                    metadata={"run_id": run_id, "issue_codes": projection.issue_codes, "latency_ms": latency},
                    item_id=f"{run_id}:runtime:{projection.sequence_number}",
                )
            )
        summary = QCoreApplication.translate(
            "TemporalRuntimeDiagnosticsTrack", "Средняя задержка: {value:.2f} ms"
        ).format(value=sum(latencies) / len(latencies)) if latencies else ""
        return TimelineTrackSlice(self.descriptor, tuple(items), summary)


class AcceptedTemporalMarkupTrack(TimelineTrackProvider):
    def __init__(self, source: object) -> None:
        self._source = source
        self._descriptor = TimelineTrackDescriptor(
            track_id="builtin.temporal_accepted_markup",
            title="Accepted temporal markup", order=42, height=38,
        )

    @property
    def descriptor(self):
        return replace(
            self._descriptor,
            title=QCoreApplication.translate(
                "AcceptedTemporalMarkupTrack", "Принятые temporal-треки"
            ),
        )

    def build_slice(self, context: TimelineTrackContext) -> TimelineTrackSlice:
        panel = getattr(self._source, "timeline_metrics_source", None)
        model = getattr(panel, "_capture_model", None)
        canvas = getattr(getattr(panel, "mw", None), "canvas_controller", None)
        project_path = str(getattr(canvas, "current_project_file_path", "") or "")
        if model is None or not project_path:
            return TimelineTrackSlice(self.descriptor, summary="")
        try:
            provider = getattr(
                getattr(panel, "mw", None),
                "temporal_markup_service_provider",
                None,
            )
            if not callable(provider):
                raise RuntimeError(
                    "Selector temporal markup project owner is unavailable."
                )
            snapshot = provider().snapshot()
            mapping = model.frame_manager.timeline_mapping_service()
        except Exception as exc:
            return TimelineTrackSlice(self.descriptor, summary=str(exc))
        items = []
        for track in snapshot.tracks:
            for observation in track.observations:
                for placement in mapping.project_source_ref(observation.source_frame_ref):
                    frame = int(placement.timeline_frame_index)
                    if frame < context.visible_start_frame or frame > context.visible_end_frame:
                        continue
                    state = observation.state
                    items.append(
                        TimelineTrackItem(
                            frame,
                            frame,
                            "#38bdf8" if state == "tracked" else "#f59e0b",
                            label=track.track_id if state == "tracked" else state,
                            tooltip=QCoreApplication.translate(
                                "AcceptedTemporalMarkupTrack", "{track_id}: {state}; источник {source}"
                            ).format(
                                track_id=track.track_id,
                                state=state,
                                source=observation.source,
                            ),
                            emphasis=observation.keyframe,
                            anchor_frame=frame,
                            metadata={
                                "track_id": track.track_id,
                                "state": state,
                                "keyframe": observation.keyframe,
                                "source": observation.source,
                                "accepted_markup": True,
                            },
                            item_id=(
                                f"accepted:{track.track_id}:"
                                f"{observation.source_frame_ref.asset_id}:"
                                f"{observation.source_frame_ref.asset_revision_id}:"
                                f"{observation.source_frame_ref.source_frame_ordinal}:"
                                f"{observation.source_frame_ref.pts_ns}"
                            ),
                            edit_capabilities=("keyframe", "state", "trim", "split", "retrack", "merge", "reassign"),
                        )
                    )
        return TimelineTrackSlice(
            self.descriptor,
            tuple(items),
            QCoreApplication.translate(
                "AcceptedTemporalMarkupTrack", "Треков: {count}; ревизия {revision}"
            ).format(count=len(snapshot.tracks), revision=snapshot.revision),
        )


__all__ = [
    "MotionMetricTrack",
    "ObjectTrackTimelineTrack",
    "OpticalFlowMetricTrack",
    "TemporalEventTrack",
    "TemporalCoverageTrack",
    "SceneBoundaryTrack",
    "TemporalRuntimeDiagnosticsTrack",
    "AcceptedTemporalMarkupTrack",
]
