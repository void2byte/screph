"""One timeline, tab-specific marks, and stable Capture selection."""
from types import SimpleNamespace

from PySide6.QtCore import QObject, Signal
from PySide6.QtWidgets import QTabWidget, QVBoxLayout, QWidget

from screen_selector.capture.domain.temporal_identity import TimelineMappingService
from screen_selector.cv.timeline.selection.models import (
    TimelineInterval, TimelineIntervalSelection, TimelineSelectionSnapshot,
)
from screen_selector.cv.timeline.tracks import (
    TimelineTrackDescriptor, TimelineTrackItem, TimelineTrackSlice,
)
from screen_selector.cv.timeline.widget import CVAdvancedTimelineWidget
from screen_selector.selector.ui.shell.timeline_presentations import SelectorTimelinePresentations
from screen_selector.selector.ui.info_panel.views.element_graph_widget import ElementGraphWidget


class Canvas(QObject):
    elements_changed_signal = Signal()
    features_changed_signal = Signal()
    project_data_loaded = Signal()


class FrameManager(QObject):
    timeline_revision_changed = Signal(object)
    frames_cleared = Signal()

    def __init__(self, mapping, parent=None):
        super().__init__(parent)
        self.mapping = mapping
        self.external_source_generation = 0

    def timeline_mapping_service(self):
        return self.mapping


class Capture(QObject):
    timeline_presentation_host_changed = Signal(object)

    def get_timeline_presentation_host(self):
        return self.host


class Track:
    def __init__(self, track_id, items):
        self.descriptor = TimelineTrackDescriptor(track_id, track_id)
        self.items = items
        self.calls = 0

    def build_slice(self, context):
        self.calls += 1
        return TimelineTrackSlice(self.descriptor, self.items)


def dataset_element():
    return SimpleNamespace(id="dataset-area", properties={
        "geometry_source_frame_ref": "asset@rev:2",
        "learning_dataset": {
            "format": "screph.canvas-dataset-binding.v1",
            "dataset_id": "dataset", "task_ref": "detection.axis_aligned_boxes.v1",
            "name": "Animals",
        },
        "learning_annotation": {
            "format": "screph.canvas-dataset-annotation.v1",
            "dataset_id": "dataset", "class_id": "cat", "class_name": "Cat",
        },
    })


def test_tab_projection_preserves_frames_selection_and_rebinds(qtbot, tmp_path, monkeypatch):
    monkeypatch.setenv("SCREPH_DISABLE_PROJECT_WEB_GRAPH", "1")
    monkeypatch.setattr(
        "screen_selector.cv.timeline.selection.persistence.timeline_selection_state_path",
        lambda: tmp_path / "selection.json",
    )
    window = QWidget()
    qtbot.addWidget(window)
    layout = QVBoxLayout(window)
    timeline = CVAdvancedTimelineWidget(parent=window)
    layout.addWidget(timeline)
    tabs = window.capture_tabs = QTabWidget(window)
    layout.addWidget(tabs)
    pages = [QWidget(tabs) for _ in range(4)]
    for page, label in zip(pages, ("Capture", "Processing", "Dataset", "Inspector")):
        tabs.addTab(page, label)
    window.cv_panel_scroll = pages[1]
    window.learning_workspace_tab = pages[2]
    canvas = window.canvas_controller = Canvas(window)
    elements = {"dataset-area": dataset_element(), "ordinary": SimpleNamespace(properties={})}
    canvas.graph_manager = SimpleNamespace(elements=elements)
    canvas.features_cache = {}
    graph = ElementGraphWidget(window)
    graph.update_graph(elements, None)
    graph.set_show_all(True)  # This test isolates tab/provider presentation.
    window.info_panel_controller = SimpleNamespace(view=SimpleNamespace(element_graph=graph))
    mapping = TimelineMappingService(timeline_id="t", timeline_revision=1, clips=({
        "clip_id": "clip", "asset_id": "asset", "asset_revision_id": "rev",
        "start_frame": 0, "end_frame": 11, "source_start_frame": 0, "frame_count": 12,
    },))
    capture = window.screen_capture_widget = Capture(window)
    capture.host = timeline
    capture.controller = SimpleNamespace(model=SimpleNamespace(
        frame_manager=FrameManager(mapping, window)
    ))
    timeline.set_frame_count(12)
    timeline.set_current_frame(7)
    selection = TimelineIntervalSelection(TimelineInterval(3, 8), selection_id="selected")
    snapshot = TimelineSelectionSnapshot((selection,), selection)
    timeline.apply_interval_selection_snapshot(snapshot)
    cv = Track("cv.result", (TimelineTrackItem(4, 4, "#008800"),))
    areas = Track("builtin.frame_bound_series", (
        TimelineTrackItem(2, 2, "#008800", metadata={"area_id": "dataset-area"}),
        TimelineTrackItem(5, 5, "#008800", metadata={"area_id": "ordinary"}),
    ))
    timeline._plugin_host.register_track_provider(cv)
    timeline._plugin_host.register_track_provider(areas)
    binder = SelectorTimelinePresentations(window)
    replacement = None

    def slices():
        return {part.descriptor.track_id: part for part in timeline._build_track_slices()[0]}

    try:
        assert "selector.dataset_elements" in slices()
        tabs.setCurrentWidget(pages[1])
        processing = slices()
        assert "selector.dataset_elements" not in processing
        assert "cv.result" in processing
        assert [item.start_frame for item in processing["builtin.frame_bound_series"].items] == [5]
        calls = cv.calls
        tabs.setCurrentWidget(pages[2])
        dataset = slices()
        assert list(dataset) == ["selector.dataset_elements"]
        assert [item.start_frame for item in dataset["selector.dataset_elements"].items] == [2]
        assert cv.calls == calls  # Inactive CV providers are not even queried.
        for page in pages:
            tabs.setCurrentWidget(page)
            assert timeline._state.frame_count == 12
            assert timeline._state.current_frame == 7
            assert timeline.get_interval_selection_snapshot() == snapshot
            assert capture.get_timeline_presentation_host() is timeline
        tabs.setCurrentWidget(pages[2])
        elements.pop("dataset-area")
        canvas.elements_changed_signal.emit()
        qtbot.waitUntil(lambda: not timeline.track_layer._track_slices)
        elements["dataset-area"] = dataset_element()
        canvas.project_data_loaded.emit()
        qtbot.waitUntil(lambda: bool(timeline.track_layer._track_slices))

        # Implementation replacement comes only from Capture; adapters rebind.
        replacement = CVAdvancedTimelineWidget(parent=window)
        replacement.set_frame_count(12)
        capture.host = replacement
        capture.timeline_presentation_host_changed.emit(replacement)
        assert list(part.descriptor.track_id for part in replacement._build_track_slices()[0]) == [
            "selector.dataset_elements"
        ]
        assert "selector.dataset_elements" not in slices()
    finally:
        binder.cleanup()
        timeline.cleanup()
        if replacement is not None:
            replacement.cleanup()


def test_borrowed_metrics_source_disconnects_on_rebind_and_cleanup(qtbot, monkeypatch):
    class Metrics(QObject):
        result_ready = Signal(object)

    widget = CVAdvancedTimelineWidget()
    qtbot.addWidget(widget)
    widget.set_frame_count(10)
    widget.set_current_frame(4)
    first, second = Metrics(), Metrics()
    received = []
    monkeypatch.setattr(widget, "_on_metrics_payload_ready", received.append)
    widget.set_timeline_metrics_source(first)
    first.result_ready.emit("first")
    widget.set_timeline_metrics_source(second)
    first.result_ready.emit("stale")
    second.result_ready.emit("second")
    assert received == ["first", "second"]
    assert widget._state.current_frame == 4
    assert widget._state.frame_count == 10
    widget.cleanup()
    second.result_ready.emit("after close")
    assert received == ["first", "second"]
