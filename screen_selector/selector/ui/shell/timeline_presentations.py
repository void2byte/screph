"""Tab-specific views of the one Capture-owned timeline and frame selection."""
from __future__ import annotations

from collections import defaultdict
from collections.abc import Callable, Iterable, Mapping
from dataclasses import replace

from PySide6.QtCore import QCoreApplication, QObject, QTimer
from shiboken6 import isValid

from screen_selector.capture.domain.temporal_identity import (
    SourceFrameRef,
    TimelineMappingService,
)
from screen_selector.selector.application.dataset_area_policy import is_dataset_area
from screen_selector.selector.application.authoring.frame_scope import (
    markup_frame_indices, parse_source_frame_ref,
)

from .dataset_timeline import DatasetTimelinePlugin
from .timeline_dataset_actions import TimelineDatasetActions

DATASET_TRACK = "selector.dataset_elements"


class TimelinePresentationAdapter:
    def includes_provider(self, track_id: str) -> bool:
        return True

    def project_slice(self, track_slice):
        return track_slice

    def empty_state_text(self) -> str:
        return QCoreApplication.translate(
            "SelectorTimelinePresentations", "На видимом участке нет отметок."
        )


class DatasetTimelinePresentationAdapter(TimelinePresentationAdapter):
    def includes_provider(self, track_id: str) -> bool:
        return track_id == DATASET_TRACK

    def empty_state_text(self) -> str:
        return QCoreApplication.translate(
            "SelectorTimelinePresentations",
            "Здесь отмечаются кадры с элементами, добавленными в датасет и назначенными классу.",
        )


class ProcessingTimelinePresentationAdapter(TimelinePresentationAdapter):
    def __init__(self, elements):
        self._elements = elements

    def includes_provider(self, track_id: str) -> bool:
        return track_id != DATASET_TRACK

    def empty_state_text(self) -> str:
        return QCoreApplication.translate(
            "SelectorTimelinePresentations",
            "Дорожки появятся после анализа кадров. Элементы датасетов скрыты в этой вкладке.",
        )

    def project_slice(self, track_slice):
        # A frame-bound area can itself belong to a dataset. Its capture lane
        # must follow that area's purpose, not just the lane's generic name.
        if track_slice.descriptor.track_id != "builtin.frame_bound_series":
            return track_slice
        elements = self._elements()
        items = tuple(
            item for item in track_slice.items
            if not is_dataset_area(elements.get(str(item.metadata.get("area_id", ""))))
        )
        return replace(track_slice, items=items) if items else None


class FrameAnnotationSource:
    """Provide a compact annotation label for filmstrip frame previews.

    The source maps Canvas elements with known ``geometry_source_frame_ref``
    properties onto timeline frame ordinals and returns a human-readable summary.
    """

    def __init__(
        self,
        elements: Callable[[], Mapping],
        mapping_service: Callable[[], TimelineMappingService | None],
        features: Callable[[], Mapping] | None = None,
    ) -> None:
        self._elements = elements
        self._mapping_service = mapping_service
        self._features = features or (lambda: {})
        self._cache: dict[int, str] | None = None
        self._cache_generation: int | None = None

    def invalidate(self) -> None:
        self._cache = None
        self._cache_generation = None

    def _build_cache(self) -> dict[int, str]:
        mapping = self._mapping_service()
        if mapping is None:
            return {}
        result: dict[int, list[str]] = defaultdict(list)
        elements = self._elements()
        if not isinstance(elements, Mapping):
            return {}
        for element in (*elements.values(), *self._features().values()):
            properties = getattr(element, "properties", {})
            if not isinstance(properties, Mapping):
                continue
            original_ref = properties.get("geometry_source_frame_ref")
            source_ref = parse_source_frame_ref(original_ref)
            if source_ref is None:
                continue
            name = str(getattr(element, "name", "") or "").strip()
            element_type = str(properties.get("type", "") or "").strip()
            label = name or element_type or str(getattr(element, "id", ""))
            for placement in mapping.project_source_ref(source_ref):
                result[placement.timeline_frame_index].append(label)
        return {
            frame: ", ".join(sorted(set(labels[:3])))
            + ("…" if len(labels) > 3 else "")
            for frame, labels in result.items()
        }

    def _frame_labels(self) -> dict[int, str]:
        elements = self._elements()
        generation = id(elements)
        if self._cache is None or self._cache_generation != generation:
            self._cache = self._build_cache()
            self._cache_generation = generation
        return self._cache

    def frame_has_annotations(self, frame_index: int) -> bool:
        """State for presentation emphasis, independent of the translated label."""
        return int(frame_index) in self._frame_labels()

    def frame_annotation_summary(self, frame_index: int) -> str:
        summary = self._frame_labels().get(int(frame_index))
        if summary:
            return summary
        return QCoreApplication.translate(
            "FrameAnnotationSource", "нет разметки"
        )


class SelectorTimelinePresentations(QObject):
    """Compose presentation adapters; Capture remains the only timeline owner."""

    def __init__(self, main_window):
        super().__init__(main_window)
        self._window = main_window
        self._capture = main_window.screen_capture_widget
        self._graph = main_window.info_panel_controller.view.element_graph
        self._frame_manager = self._capture.controller.model.frame_manager
        self._source_epoch = 0
        # Whether the current document/source already had timeline frames:
        # the first frames of an unmarked document open on all frames.
        self._had_frames = False
        self._host = None
        self._dataset_actions = TimelineDatasetActions(main_window)
        self._connections = []
        self._general = TimelinePresentationAdapter()
        self._processing = ProcessingTimelinePresentationAdapter(self._elements)
        self._dataset = DatasetTimelinePresentationAdapter()
        self._dataset_plugin = DatasetTimelinePlugin(
            elements=lambda: self._elements().values(),
            mapping_service=self._mapping_service,
        )
        self._annotation_source = FrameAnnotationSource(
            elements=self._elements,
            mapping_service=self._mapping_service,
            features=self._features,
        )
        self._refresh_timer = QTimer(self)
        self._refresh_timer.setSingleShot(True)
        self._refresh_timer.timeout.connect(self._refresh_tracks)
        self._connect(main_window.capture_tabs.currentChanged, self.sync_tab)
        self._connect(self._capture.timeline_presentation_host_changed, self.bind)
        canvas = main_window.canvas_controller
        self._connect(canvas.elements_changed_signal, self.schedule_refresh)
        self._connect(canvas.features_changed_signal, self.schedule_refresh)
        self._connect(canvas.project_data_loaded, self._project_loaded)
        self._connect(self._graph.graph_view.scope_changed, self.schedule_refresh)
        self._connect(self._frame_manager.timeline_revision_changed, self.schedule_refresh)
        self._connect(self._frame_manager.frames_cleared, self._source_reset)
        self.bind(self._capture.get_timeline_presentation_host())

    def _connect(self, signal, callback):
        signal.connect(callback)
        self._connections.append((signal, callback))

    def _elements(self):
        return self._window.canvas_controller.graph_manager.elements

    def _features(self):
        return self._window.canvas_controller.features_cache

    def _project_loaded(self, *_args):
        self._graph.graph_view.reset_scope()
        self._source_reset()

    def _source_reset(self, *_args):
        self._source_epoch += 1
        self._had_frames = False
        if self._host is not None:
            self._host.set_frame_scope(
                None if self._graph.graph_view.show_all else (),
                source_token=(self._source_epoch,),
            )
        self.schedule_refresh()

    def _mapping_service(self):
        return self._capture.controller.model.frame_manager.timeline_mapping_service()

    def bind(self, host):
        if host is self._host:
            return
        previous, self._host = self._host, host
        self._dataset_actions.bind(host)
        if previous is not None and isValid(previous):
            previous.show_all_frames_requested.disconnect(self._graph.set_show_all)
            previous.clear_frame_scope()
            previous.frame_selection.set_window_shortcuts_enabled(False)
            previous.unregister_timeline_plugin(self._dataset_plugin.plugin_id)
            previous.set_track_presentation(None)
            setter = getattr(previous, "set_frame_annotation_source", None)
            if callable(setter):
                setter(None)
        if host is not None:
            host.show_all_frames_requested.connect(self._graph.set_show_all)
            host.frame_selection.set_window_shortcuts_enabled(True)
            host.register_timeline_plugin(self._dataset_plugin)
            setter = getattr(host, "set_frame_annotation_source", None)
            if callable(setter):
                setter(self._annotation_source)
            self.sync_tab()
            self._sync_frame_scope()

    def sync_tab(self, *_args):
        if self._host is None:
            return
        page = self._window.capture_tabs.currentWidget()
        if page is getattr(self._window, "learning_workspace_tab", None):
            adapter = self._dataset
        elif page is self._window.cv_panel_scroll:
            adapter = self._processing
        else:
            adapter = self._general
        self._host.set_track_presentation(adapter)
        self._host.cv_frame_trials_available = page is self._window.cv_panel_scroll

    def schedule_refresh(self, *_args):
        self._annotation_source.invalidate()
        self._refresh_timer.start(0)

    def _refresh_tracks(self):
        if self._host is not None:
            if not self._sync_frame_scope():
                self._host.refresh_timeline_tracks()

    def _open_unmarked_document_on_all_frames(self, mapping) -> None:
        """Show every frame when a document's timeline gets frames but has no markup.

        "Project markup" lists frames that carry Canvas objects or features.
        Without any, a freshly imported source appeared as an empty strip and
        frame navigation was disabled. The scope switches once, when the
        frames arrive; it is the explicit "Whole project" state of the toolbar,
        and the user can turn the markup filter back on.
        """
        graph = self._graph.graph_view
        if graph.show_all or graph.remembered_branch_root_id is not None:
            return
        if markup_frame_indices(self._elements(), self._features(), None, mapping):
            return
        graph.set_show_all(True)

    def _sync_frame_scope(self):
        graph = self._graph.graph_view
        mapping = self._mapping_service()
        # The bound timeline's projection carries the canonical frame count.
        has_frames = self._host.frame_projection.frame_count > 0
        if has_frames and not self._had_frames:
            self._open_unmarked_document_on_all_frames(mapping)
        self._had_frames = has_frames
        root_id = graph.remembered_branch_root_id
        if graph.show_all:
            frames = None
        else:
            frames = markup_frame_indices(self._elements(), self._features(), root_id, mapping)
        subject = self._elements().get(root_id) or self._features().get(root_id)
        label = str(getattr(subject, "name", "") or root_id or "")
        return self._host.set_frame_scope(
            frames, label=label,
            source_token=(id(self._frame_manager), self._source_epoch,
                          self._frame_manager.external_source_generation,
                          mapping.timeline_id, mapping.timeline_revision),
        )

    def cleanup(self):
        self._refresh_timer.stop()
        self.bind(None)
        for signal, callback in self._connections:
            try:
                signal.disconnect(callback)
            except (RuntimeError, TypeError):
                pass
        self._connections.clear()
