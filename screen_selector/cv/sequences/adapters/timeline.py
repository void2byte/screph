"""Adapter from the Sequence workspace state to the shared Advanced Timeline.

The adapter owns no durable result data and never queries the temporal store.
It receives the bounded ``SequenceWorkspaceSnapshot`` already produced by the
workspace application layer, publishes first-party presentation lanes through
the existing Timeline plugin/provider seam, and translates Timeline gestures
into typed workspace commands.
"""

from __future__ import annotations

from collections import OrderedDict
from typing import Callable, Mapping, Protocol

from PySide6.QtCore import QCoreApplication, QObject, Signal

from screen_selector.cv.timeline.tracks import (
    TimelineTrackContext,
    TimelineTrackDescriptor,
    TimelineTrackItem,
    TimelineTrackProvider,
    TimelineTrackRegistry,
    TimelineTrackSlice,
)

from ..contracts import (
    SequencePresentationStatus,
    SequenceSelection,
    SequenceWorkspaceSnapshot,
)
from screph_process.messages import translate


class SequenceTimelineCommandPort(Protocol):
    """Commands the adapter may send back to the Sequence workspace."""

    def select_timeline_frame(self, frame_index: int) -> object: ...

    def select_timeline_range(
        self,
        start_frame: int,
        end_frame: int,
        anchor_frame: int,
    ) -> object: ...

    def clear_timeline_range(self) -> object: ...

    def select_observation(self, observation_ref: str) -> object: ...

    def select_track(self, track_id: str) -> object: ...

    def select_entity(
        self,
        entity_ref: str,
        *,
        output_kind: str = "",
    ) -> object: ...

    def select_issue(
        self,
        issue_code: str,
        *,
        timeline_frame_index: int,
        sequence_number: int,
    ) -> object: ...


class SequenceTimelinePlugin:
    """Lifecycle wrapper for the adapter's first-party provider."""

    plugin_id = "sequence.workspace.timeline"

    def __init__(self, provider: TimelineTrackProvider) -> None:
        self._provider = provider

    def register(self, track_registry: TimelineTrackRegistry) -> None:
        track_registry.register(self._provider)

    def unregister(self, track_registry: TimelineTrackRegistry) -> None:
        track_registry.unregister(self._provider.descriptor.track_id)


class _SequenceTimelineProvider:
    """Build bounded range/sample/issue/entity lanes from one snapshot."""

    def __init__(self, owner: "SequenceTimelineAdapter") -> None:
        self._owner = owner

    @property
    def descriptor(self) -> TimelineTrackDescriptor:
        """Built on request, so that the title follows the selected language."""
        return TimelineTrackDescriptor(
            track_id="sequence.workspace",
            title=translate("CVMessages", "Последовательности"),
            order=24,
            height=40,
        )

    def build_slice(
        self,
        context: TimelineTrackContext,
    ) -> TimelineTrackSlice:
        # The registry recognizes ``build_slices`` for virtualized/grouped
        # lanes.  The single-slice fallback keeps the provider protocol valid
        # for hosts that do not yet expose that optional method.
        slices = self.build_slices(context)
        return slices[0] if slices else TimelineTrackSlice(self.descriptor)

    def build_slices(
        self,
        context: TimelineTrackContext,
    ) -> tuple[TimelineTrackSlice, ...]:
        snapshot = self._owner.snapshot
        if snapshot is None:
            return ()
        sequence_context = snapshot.context
        scope = sequence_context.scope
        if scope is None:
            return ()

        presentation = snapshot.presentation
        selection = snapshot.selection
        run_id = (
            str(presentation.run_id or "")
            if presentation is not None
            else str(snapshot.selected_run_id or "")
        )
        slices: list[TimelineTrackSlice] = [
            self._build_range_slice(
                scope.start_frame,
                scope.end_frame,
                scope.anchor_frame,
                run_id,
                presentation,
                selection,
            )
        ]
        if presentation is None:
            return tuple(item for item in slices if item.items)

        points = tuple(
            point
            for point in presentation.timeline_points
            if context.visible_start_frame
            <= point.timeline_frame_index
            <= context.visible_end_frame
        )
        sample_items = tuple(
            self._sample_item(point, run_id, selection)
            for point in points
        )
        if sample_items:
            slices.append(
                TimelineTrackSlice(
                    TimelineTrackDescriptor(
                        track_id="sequence.samples",
                        title="Samples",
                        order=25,
                        height=42,
                    ),
                    sample_items,
                    summary=(
                        f"{len(sample_items)} samples · "
                        f"run {run_id or '—'}"
                    ),
                )
            )

        issue_items = tuple(
            item
            for point in points
            for item in self._issue_items(point, run_id, selection)
        )
        if issue_items:
            slices.append(
                TimelineTrackSlice(
                    TimelineTrackDescriptor(
                        track_id="sequence.issues",
                        title="Issues",
                        order=26,
                        height=38,
                    ),
                    issue_items,
                    summary=f"{len(issue_items)} issues",
                )
            )

        entity_items: OrderedDict[str, list[TimelineTrackItem]] = OrderedDict()
        entity_span_counts: dict[str, int] = {}
        entity_observation_counts: dict[str, int] = {}
        entity_lifecycle_truncated: set[str] = set()
        for track in snapshot.tracks:
            entity_ref = str(track.track_id or "").strip()
            if not entity_ref:
                continue
            if track.lifecycle_truncated:
                entity_lifecycle_truncated.add(entity_ref)
            for span in track.state_spans:
                if (
                    span.end_frame < context.visible_start_frame
                    or span.start_frame > context.visible_end_frame
                ):
                    continue
                entity_items.setdefault(entity_ref, []).append(
                    self._entity_span_item(
                        track,
                        span,
                        run_id,
                        selection,
                        visible_start=context.visible_start_frame,
                        visible_end=context.visible_end_frame,
                    )
                )
                entity_span_counts[entity_ref] = (
                    entity_span_counts.get(entity_ref, 0) + 1
                )
        for sample in presentation.active_samples:
            frame = int(sample.timeline_frame_index)
            if not (
                context.visible_start_frame
                <= frame
                <= context.visible_end_frame
            ):
                continue
            for observation in sample.observations:
                entity_ref = str(observation.entity_ref or "").strip()
                if not entity_ref:
                    continue
                entity_items.setdefault(entity_ref, []).append(
                    self._entity_item(
                        frame,
                        sample.sequence_number,
                        observation,
                        run_id,
                        selection,
                    )
                )
                entity_observation_counts[entity_ref] = (
                    entity_observation_counts.get(entity_ref, 0) + 1
                )
        for entity_ref, items in entity_items.items():
            summary_parts = []
            span_count = entity_span_counts.get(entity_ref, 0)
            observation_count = entity_observation_counts.get(entity_ref, 0)
            if span_count:
                summary_parts.append(
                    f"{span_count} state "
                    f"{'span' if span_count == 1 else 'spans'}"
                )
            if observation_count:
                summary_parts.append(
                    f"{observation_count} "
                    f"{'observation' if observation_count == 1 else 'observations'}"
                )
            if entity_ref in entity_lifecycle_truncated:
                summary_parts.append("lifecycle truncated")
            slices.append(
                TimelineTrackSlice(
                    TimelineTrackDescriptor(
                        track_id=f"sequence.entity:{entity_ref}",
                        title=QCoreApplication.translate(
                            "CVMessages",
                            "Объект: {entity_ref}",
                        ).format(entity_ref=entity_ref),
                        order=27,
                        height=38,
                    ),
                    tuple(items),
                    summary=" · ".join(summary_parts),
                )
            )
        return tuple(item for item in slices if item.items)

    def _build_range_slice(
        self,
        start_frame: int,
        end_frame: int,
        anchor_frame: int,
        run_id: str,
        presentation,
        selection: SequenceSelection | None,
    ) -> TimelineTrackSlice:
        status = (
            presentation.status.value
            if presentation is not None
            else "no run"
        )
        color = {
            SequencePresentationStatus.READY.value: "#22c55e",
            SequencePresentationStatus.PARTIAL.value: "#f59e0b",
            SequencePresentationStatus.STALE.value: "#a855f7",
            SequencePresentationStatus.LOADING.value: "#38bdf8",
            SequencePresentationStatus.EMPTY.value: "#94a3b8",
            SequencePresentationStatus.UNAVAILABLE.value: "#f97316",
            SequencePresentationStatus.FAILED.value: "#ef4444",
        }.get(status, "#64748b")
        return TimelineTrackSlice(
            TimelineTrackDescriptor(
                track_id="sequence.range",
                title="Sequence range",
                order=24,
                height=40,
            ),
            (
                TimelineTrackItem(
                    start_frame=int(start_frame),
                    end_frame=int(end_frame),
                    color=color,
                    label=status,
                    tooltip=(
                        f"{status} · {start_frame}–{end_frame}"
                        + (f" · run {run_id}" if run_id else "")
                    ),
                    emphasis=bool(
                        selection is not None
                        and selection.timeline_frame_index == anchor_frame
                    ),
                    anchor_frame=int(anchor_frame),
                    metadata={
                        "sequence_selection_kind": "sample",
                        "run_id": run_id,
                        "timeline_frame_index": int(anchor_frame),
                        "sequence_number": -1,
                    },
                    item_id=f"sequence:range:{start_frame}:{end_frame}",
                ),
            ),
            summary=f"{status} · {start_frame}–{end_frame}",
        )

    @staticmethod
    def _sample_item(point, run_id: str, selection) -> TimelineTrackItem:
        frame = int(point.timeline_frame_index)
        issue_codes = tuple(point.issue_codes)
        color = "#ef4444" if issue_codes else (
            "#22c55e" if point.observation_count else "#94a3b8"
        )
        return TimelineTrackItem(
            start_frame=frame,
            end_frame=frame,
            color=color,
            label=str(point.observation_count),
            tooltip=(
                f"frame {frame} · seq {point.sequence_number} · "
                f"{point.observation_count} observations"
                + (
                    f" · issues: {', '.join(issue_codes)}"
                    if issue_codes
                    else ""
                )
            ),
            emphasis=bool(
                selection is not None
                and selection.timeline_frame_index == frame
                and not selection.observation_ref
                and not selection.entity_ref
                and not selection.issue_code
            ),
            anchor_frame=frame,
            metadata={
                "sequence_selection_kind": "sample",
                "run_id": run_id,
                "timeline_frame_index": frame,
                "sequence_number": int(point.sequence_number),
                "issue_codes": issue_codes,
            },
            item_id=f"{run_id}:sample:{point.sequence_number}",
        )

    @staticmethod
    def _issue_items(point, run_id: str, selection):
        frame = int(point.timeline_frame_index)
        for issue_code in tuple(point.issue_codes):
            yield TimelineTrackItem(
                start_frame=frame,
                end_frame=frame,
                color="#ef4444",
                label=str(issue_code),
                tooltip=f"{issue_code} · frame {frame}",
                emphasis=bool(
                    selection is not None
                    and selection.issue_code == str(issue_code)
                    and selection.timeline_frame_index == frame
                ),
                anchor_frame=frame,
                metadata={
                    "sequence_selection_kind": "issue",
                    "run_id": run_id,
                    "timeline_frame_index": frame,
                    "sequence_number": int(point.sequence_number),
                    "issue_code": str(issue_code),
                },
                item_id=(
                    f"{run_id}:issue:{point.sequence_number}:{issue_code}"
                ),
            )

    @staticmethod
    def _entity_item(
        frame: int,
        sequence_number: int,
        observation,
        run_id: str,
        selection,
    ) -> TimelineTrackItem:
        entity_ref = str(observation.entity_ref or "")
        state = str(observation.state or "observed")
        return TimelineTrackItem(
            start_frame=frame,
            end_frame=frame,
            color="#38bdf8" if state not in {"lost", "missing"} else "#f97316",
            label=state,
            tooltip=(
                f"{entity_ref} · {state} · frame {frame}"
                + (
                    f" · confidence {observation.confidence:.3f}"
                    if observation.confidence is not None
                    else ""
                )
            ),
            emphasis=bool(
                selection is not None
                and (
                    selection.observation_ref == observation.observation_ref
                    or (
                        selection.entity_ref == entity_ref
                        and selection.timeline_frame_index == frame
                    )
                )
            ),
            anchor_frame=frame,
            metadata={
                "sequence_selection_kind": "entity",
                "run_id": run_id,
                "timeline_frame_index": frame,
                "sequence_number": int(sequence_number),
                "observation_ref": observation.observation_ref,
                "entity_ref": entity_ref,
                "output_kind": observation.output_kind,
                "state": state,
            },
            item_id=f"{run_id}:observation:{observation.observation_ref}",
        )

    @staticmethod
    def _entity_span_item(
        track,
        span,
        run_id: str,
        selection,
        *,
        visible_start: int,
        visible_end: int,
    ) -> TimelineTrackItem:
        entity_ref = str(track.track_id or "")
        state = str(span.state or "unknown")
        start_frame = max(int(span.start_frame), int(visible_start))
        end_frame = min(int(span.end_frame), int(visible_end))
        selected_frame = (
            int(selection.timeline_frame_index)
            if selection is not None
            else -1
        )
        anchor_frame = (
            selected_frame
            if (
                selection is not None
                and selection.entity_ref == entity_ref
                and start_frame <= selected_frame <= end_frame
            )
            else start_frame
        )
        color = {
            "tracked": "#22c55e",
            "lost": "#f97316",
            "missing": "#ef4444",
            "occluded": "#f59e0b",
            "outside": "#94a3b8",
            "empty": "#64748b",
            "unknown": "#a78bfa",
        }.get(state, "#38bdf8")
        return TimelineTrackItem(
            start_frame=start_frame,
            end_frame=end_frame,
            color=color,
            label=state,
            tooltip=(
                f"{entity_ref} · {state} · frames "
                f"{span.start_frame}–{span.end_frame} · "
                f"seq {span.first_sequence}–{span.last_sequence} · "
                f"{span.observation_count} observations"
            ),
            emphasis=bool(
                selection is not None
                and selection.entity_ref == entity_ref
                and start_frame <= selected_frame <= end_frame
            ),
            anchor_frame=anchor_frame,
            metadata={
                "sequence_selection_kind": "entity",
                "sequence_entity_span": True,
                "run_id": run_id,
                "timeline_frame_index": anchor_frame,
                "sequence_number": int(span.first_sequence),
                "entity_ref": entity_ref,
                "output_kind": str(track.output_kind or ""),
                "state": state,
                "first_sequence": int(span.first_sequence),
                "last_sequence": int(span.last_sequence),
            },
            item_id=(
                f"{run_id}:entity:{entity_ref}:"
                f"{span.first_sequence}:{span.last_sequence}:{state}"
            ),
        )


class SequenceTimelineAdapter(QObject):
    """Bind a bounded workspace snapshot to a shared Timeline host."""

    selection_changed = Signal(object)
    navigation_requested = Signal(int)
    viewport_changed = Signal(int, int)
    diagnostic_changed = Signal(str)
    binding_changed = Signal(bool)

    def __init__(
        self,
        timeline_host: object,
        *,
        command_port: SequenceTimelineCommandPort | None = None,
        playhead_sink: Callable[[int], object] | None = None,
        frame_rate_provider: Callable[[], float] | None = None,
        project_runtime_state: bool = False,
        parent: QObject | None = None,
    ) -> None:
        super().__init__(parent)
        self._timeline_host = timeline_host
        self._command_port = command_port
        self._playhead_sink = playhead_sink
        self._frame_rate_provider = frame_rate_provider
        self._project_runtime_state = bool(project_runtime_state)
        self._snapshot: SequenceWorkspaceSnapshot | None = None
        self._provider = _SequenceTimelineProvider(self)
        self._plugin = SequenceTimelinePlugin(self._provider)
        self._connections: list[tuple[object, object]] = []
        self._bound = False
        self._last_navigation_frame: int | None = None
        self._last_emitted_navigation_frame: int | None = None

    @property
    def snapshot(self) -> SequenceWorkspaceSnapshot | None:
        return self._snapshot

    @property
    def bound(self) -> bool:
        return self._bound

    def set_command_port(
        self,
        command_port: SequenceTimelineCommandPort | None,
    ) -> None:
        self._command_port = command_port

    def bind(self) -> None:
        if self._bound:
            return
        registrar = getattr(
            self._timeline_host,
            "register_timeline_plugin",
            None,
        )
        if not callable(registrar):
            raise RuntimeError(
                "Timeline host does not expose the public plugin/provider seam."
            )
        registered = False
        try:
            registrar(self._plugin)
            registered = True
            self._connect("track_item_clicked", self._on_track_item_clicked)
            self._connect("go_to_frame_requested", self._on_go_to_frame)
            self._connect("viewport_changed", self._on_viewport_changed)
            self._connect(
                "interval_selection_committed",
                self._on_interval_selection_committed,
            )
            self._connect(
                "interval_selection_cleared",
                self._on_interval_selection_cleared,
            )
            self._bound = True
            self.binding_changed.emit(True)
            self._apply_snapshot_to_host()
        except Exception:
            self._disconnect_host_signals()
            if registered:
                unregistrar = getattr(
                    self._timeline_host,
                    "unregister_timeline_plugin",
                    None,
                )
                if callable(unregistrar):
                    try:
                        unregistrar(self._plugin.plugin_id)
                    except Exception:
                        pass
            was_bound = self._bound
            self._bound = False
            if was_bound:
                self.binding_changed.emit(False)
            raise

    def unbind(self) -> None:
        if not self._bound:
            return
        unregistrar = getattr(
            self._timeline_host,
            "unregister_timeline_plugin",
            None,
        )
        error: Exception | None = None
        try:
            if callable(unregistrar):
                unregistrar(self._plugin.plugin_id)
        except Exception as exc:
            error = exc
        self._disconnect_host_signals()
        self._bound = False
        self.binding_changed.emit(False)
        if error is not None:
            raise error

    def _disconnect_host_signals(self) -> None:
        for signal, slot in reversed(self._connections):
            try:
                signal.disconnect(slot)
            except (RuntimeError, TypeError):
                pass
        self._connections.clear()

    def cleanup(self) -> None:
        self.unbind()
        self._snapshot = None

    def apply_snapshot(
        self,
        snapshot: SequenceWorkspaceSnapshot | None,
    ) -> None:
        if snapshot is not None and not isinstance(
            snapshot,
            SequenceWorkspaceSnapshot,
        ):
            raise TypeError(
                "SequenceTimelineAdapter accepts a SequenceWorkspaceSnapshot."
            )
        if snapshot is self._snapshot:
            return
        selection_frame = (
            snapshot.selection.timeline_frame_index
            if snapshot is not None and snapshot.selection is not None
            else None
        )
        if (
            self._last_emitted_navigation_frame is not None
            and selection_frame != self._last_emitted_navigation_frame
        ):
            self._last_emitted_navigation_frame = None
        self._snapshot = snapshot
        self._apply_snapshot_to_host()

    def _connect(self, name: str, slot: object) -> None:
        signal = getattr(self._timeline_host, name, None)
        if hasattr(signal, "connect"):
            signal.connect(slot)
            self._connections.append((signal, slot))

    def _call_host(self, name: str, *args) -> object | None:
        method = getattr(self._timeline_host, name, None)
        if not callable(method):
            return None
        return method(*args)

    def _apply_snapshot_to_host(self) -> None:
        if not self._bound:
            return
        snapshot = self._snapshot
        if snapshot is None:
            if self._project_runtime_state:
                self._call_host("set_ready", False)
                self._call_host("set_status_message", "")
            self._refresh_host_tracks()
            return
        context = snapshot.context
        scope = context.scope
        if scope is None:
            if self._project_runtime_state:
                self._call_host("set_frame_count", 0)
                self._call_host("set_ready", False)
            self._refresh_host_tracks()
            return
        if not self._project_runtime_state:
            # Capture owns the shared Timeline runtime.  In this mode the
            # adapter contributes lanes and gesture translation only.
            self._refresh_host_tracks()
            return
        self._call_host("set_source_type", "sequence")
        self._call_host("set_frame_count", context.source_frame_count)
        if self._frame_rate_provider is not None:
            try:
                self._call_host(
                    "set_frame_rate",
                    max(0.0, float(self._frame_rate_provider())),
                )
            except Exception as exc:
                self.diagnostic_changed.emit(
                    QCoreApplication.translate(
                        "CVMessages",
                        "Не удалось получить frame rate: {exc}",
                    ).format(exc=exc)
                )
        self._call_host("set_visible_range", scope.start_frame, scope.end_frame)
        self._call_host("set_current_frame", scope.anchor_frame)
        presentation = snapshot.presentation
        status = getattr(getattr(presentation, "status", None), "value", "")
        message = str(getattr(presentation, "message", "") or "")
        if status in {
            SequencePresentationStatus.UNAVAILABLE.value,
            SequencePresentationStatus.FAILED.value,
        } and not message:
            message = f"Sequence presentation: {status}"
        self._call_host("set_status_message", message)
        self._call_host("set_ready", bool(context.source_ready))
        self._refresh_host_tracks()

    def _refresh_host_tracks(self) -> None:
        refresher = getattr(
            self._timeline_host,
            "refresh_timeline_tracks",
            None,
        )
        if callable(refresher):
            refresher()

    def _on_go_to_frame(self, frame_index: int) -> None:
        frame = int(frame_index)
        self._last_navigation_frame = frame
        try:
            result = self._dispatch_command(
                "select_timeline_frame",
                frame,
            )
            self._emit_navigation(frame)
            self.selection_changed.emit(self._selection_from_result(result))
        except Exception as exc:
            self.diagnostic_changed.emit(str(exc))

    def _on_track_item_clicked(
        self,
        track_id: str,
        payload: object,
    ) -> None:
        metadata = dict(payload) if isinstance(payload, Mapping) else {}
        kind = str(
            metadata.get("sequence_selection_kind")
            or metadata.get("kind")
            or ""
        )
        frame = self._optional_int(metadata.get("timeline_frame_index"))
        try:
            if frame is not None and frame != self._last_navigation_frame:
                self._emit_navigation(frame)
            if kind == "observation":
                observation_ref = str(
                    metadata.get("observation_ref") or ""
                ).strip()
                if not observation_ref:
                    raise ValueError("Timeline observation has no reference.")
                result = self._dispatch_command(
                    "select_observation",
                    observation_ref,
                )
            elif kind == "entity":
                entity_ref = str(
                    metadata.get("entity_ref") or track_id or ""
                ).strip()
                result = self._dispatch_command(
                    "select_entity",
                    entity_ref,
                    output_kind=str(metadata.get("output_kind") or ""),
                )
            elif kind == "issue":
                issue_code = str(
                    metadata.get("issue_code") or ""
                ).strip()
                sequence_number = self._optional_int(
                    metadata.get("sequence_number")
                )
                if (
                    not issue_code
                    or frame is None
                    or sequence_number is None
                ):
                    raise ValueError(
                        "Timeline issue has incomplete typed identity."
                    )
                result = self._dispatch_command(
                    "select_issue",
                    issue_code,
                    timeline_frame_index=frame,
                    sequence_number=sequence_number,
                )
            elif kind in {"sample", ""}:
                if frame is None:
                    raise ValueError("Timeline item has no frame anchor.")
                result = self._dispatch_command(
                    "select_timeline_frame",
                    frame,
                )
            else:
                raise ValueError(
                    f"Unsupported Sequence timeline selection kind: {kind!r}."
                )
            self.selection_changed.emit(self._selection_from_result(result))
        except Exception as exc:
            self.diagnostic_changed.emit(str(exc))
        finally:
            self._last_navigation_frame = None

    def _on_viewport_changed(
        self,
        start_frame: int,
        end_frame: int,
    ) -> None:
        self.viewport_changed.emit(int(start_frame), int(end_frame))

    def _on_interval_selection_committed(self, selection_snapshot: object) -> None:
        active = getattr(selection_snapshot, "active", None)
        interval = getattr(active, "interval", None)
        if interval is None:
            return
        start = int(getattr(interval, "normalized_start_frame"))
        end = int(getattr(interval, "normalized_end_frame"))
        scope = (
            self._snapshot.context.scope
            if self._snapshot is not None
            else None
        )
        anchor = min(
            max(start, scope.anchor_frame if scope is not None else start),
            end,
        )
        try:
            result = self._dispatch_command(
                "select_timeline_range",
                start,
                end,
                anchor,
            )
            self.selection_changed.emit(self._selection_from_result(result))
        except Exception as exc:
            self.diagnostic_changed.emit(str(exc))

    def _on_interval_selection_cleared(self) -> None:
        try:
            result = self._dispatch_command("clear_timeline_range")
            self.selection_changed.emit(self._selection_from_result(result))
        except Exception as exc:
            self.diagnostic_changed.emit(str(exc))

    def _emit_navigation(self, frame_index: int) -> None:
        frame = int(frame_index)
        if frame == self._last_emitted_navigation_frame:
            return
        self._last_emitted_navigation_frame = frame
        if self._playhead_sink is not None:
            self._playhead_sink(frame)
        self.navigation_requested.emit(frame)

    def _dispatch_command(self, name: str, *args, **kwargs) -> object:
        command = getattr(self._command_port, name, None)
        if not callable(command):
            raise RuntimeError(
                f"Sequence timeline command port has no {name}()."
            )
        result = command(*args, **kwargs)
        if isinstance(result, SequenceWorkspaceSnapshot):
            self.apply_snapshot(result)
        return result

    @staticmethod
    def _selection_from_result(result: object) -> SequenceSelection | None:
        selection = getattr(result, "selection", None)
        return selection if isinstance(selection, SequenceSelection) else None

    @staticmethod
    def _optional_int(value: object) -> int | None:
        if value is None:
            return None
        try:
            return int(value)
        except (TypeError, ValueError):
            return None


__all__ = [
    "SequenceTimelineAdapter",
    "SequenceTimelineCommandPort",
    "SequenceTimelinePlugin",
]
