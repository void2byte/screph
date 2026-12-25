"""Owner-backed F4 capture, stale guards and focus isolation without media reads."""

import json
from types import SimpleNamespace

import pytest
from PySide6.QtCore import QPointF
from PySide6.QtWidgets import QLineEdit, QMainWindow, QMenu, QVBoxLayout, QWidget

from feedback.domain_policy import validate_domain_metadata
from ui_common.context_picker.composite import CompositeProvider, mark_writes_about_work


def window_for(qtbot, child):
    window = QMainWindow()
    qtbot.addWidget(window)
    window.canvas_controller = SimpleNamespace(data_manager=SimpleNamespace(current_project_id="project-1"),
                                               _project_generation=1)
    window.setCentralWidget(child)
    window.resize(1100, 800)
    window.show()
    return window


def learning_workspace_for(window, panel, **panels):
    panel._artifacts = object()
    workspace = SimpleNamespace(_canvas_controller=window.canvas_controller,
                                _scope_identity="project-1", _artifacts=panel._artifacts,
                                _store=panel._store, **panels)
    workspace._project_scope_identity = lambda: window.canvas_controller.data_manager.current_project_id
    window.learning_workspace = workspace
    return workspace


def checked(candidate):
    observation = candidate.snapshot()
    payload = json.loads(observation.properties_json)
    validate_domain_metadata(observation.to_dict(), payload)
    return observation, payload


def test_graph_owner_projection_does_not_clone_params_and_rejects_stale_revision(qtbot, monkeypatch):
    from screen_selector.cv.pipeline.method_graph_ui.host_widget import AdvancedCVMethodFlowHost
    from screen_selector.cv.context_feedback.provider import CVAuthoringContextProvider
    from screen_selector.cv.pipeline.spec_identity import CVSpecRevision

    host = AdvancedCVMethodFlowHost()
    window = window_for(qtbot, host)
    window.cv_panel_widget = SimpleNamespace(pipeline_editor=SimpleNamespace(graph_host=host, linear_editor=None))
    provider = CVAuthoringContextProvider(window)
    node = host._committed_graph_spec.nodes[0]
    host.graph_view.view.centerOn(host.graph_view._node_items[node.id])
    qtbot.wait(20)
    monkeypatch.setattr(host, "get_graph_spec", lambda: pytest.fail("Full spec cloning is forbidden"))
    candidate = provider._candidate("graph", host, ("step", node.id, "", ""), "surface", "graph")
    frozen, payload = checked(candidate)
    assert payload["entity_id"] == node.id
    assert "params" not in frozen.properties_json and "title" not in frozen.properties_json
    node_item = host.graph_view._node_items[node.id]
    if node.outputs:
        port_key = node.outputs[0].key
        local = host.graph_view.view.mapFromScene(node_item.mapToScene(node_item.port_anchor(port_key, is_output=True)))
        assert host.graph_view.subject_at_position(local) == ("port", node.id, "output", port_key)
        port_candidate = provider.targets_at(host.graph_view.view.viewport().mapToGlobal(local),
                                             "surface", host.graph_view.view.viewport())[0]
        assert checked(port_candidate)[1]["port"]["key"] == port_key
    old = host._committed_graph_spec.revision
    host._committed_graph_spec.revision = CVSpecRevision(semantic=old.semantic + 1, layout=old.layout)
    with pytest.raises(ValueError, match="changed"):
        candidate.snapshot()
    assert json.loads(frozen.properties_json) == payload
    provider.remember_focus(host.result_previews)
    with pytest.raises(ValueError, match="exact run identity"):
        provider.current_targets("surface")


def test_capture_frame_uses_native_placement_without_decoding_and_rejects_reorder(qtbot, tmp_path, monkeypatch):
    from screen_selector.capture.application.temporal_source_service import CaptureTemporalSourceService
    from screen_selector.capture.domain.external_sources import MediaSourceSpec, SOURCE_KIND_IMAGE_FOLDER
    from screen_selector.capture.domain.frame_manager import FrameManager
    from screen_selector.capture.context_feedback.provider import CaptureContextProvider
    from screen_selector.cv.timeline.timeline_canvas import TimelineCanvas

    paths = tuple(str(tmp_path / f"private-{i}.png") for i in range(3))
    spec = MediaSourceSpec(kind=SOURCE_KIND_IMAGE_FOLDER, path=str(tmp_path), frame_count=3,
                           resolved_frame_paths=paths)
    manager = FrameManager()
    assert manager.set_external_media_sources([spec], 16, False, .8)
    service = CaptureTemporalSourceService(manager)
    capture, host = QWidget(), QWidget()
    strip = TimelineCanvas(host)
    host.timeline_canvas = strip
    layout = QVBoxLayout(capture)
    layout.addWidget(host)
    QVBoxLayout(host).addWidget(strip)
    strip.set_frame_count(3)
    capture.get_timeline_presentation_host = lambda: host
    capture.temporal_source_service = service
    capture.get_selected_timeline_frame_ranges = lambda: [(1, 1)]
    capture.get_current_frame_number = lambda: 1
    window = window_for(qtbot, capture)
    window.screen_capture_widget = capture
    monkeypatch.setattr(service, "create_reader", lambda *args: pytest.fail("No media reader"))
    provider = CaptureContextProvider(window)
    qtbot.wait(20)
    candidate = provider.current_targets("surface")[0]
    frozen, payload = checked(candidate)
    assert payload["frame"]["asset_id"] == spec.asset_id
    assert payload["frame"]["source_frame_ordinal"] == 1
    assert "private-" not in frozen.properties_json
    center = strip.frame_marker_rect(1).center()
    assert strip.frame_at_position(QPointF(center)) == 1
    manager.restore_timeline_identity(manager.timeline_id, manager.timeline_revision + 1)
    with pytest.raises(ValueError, match="changed"):
        candidate.snapshot()


def test_learning_real_model_captures_displayed_revision_without_database_or_image_reads(qtbot, tmp_path, monkeypatch):
    from learning_data import ClassificationDraftStore, ImageSampleImport, MediaSourceKind
    from project_core import ArtifactRecord
    from learning_workspace.classification_panel import ClassificationDatasetPanel
    from learning_workspace.context_feedback.provider import LearningContextProvider

    store = ClassificationDraftStore.create(tmp_path / "draft.sqlite3", draft_id="dataset:fixture", name="Private name")
    artifact = ArtifactRecord(artifact_ref="private/secret.png", content_sha256="sha256:" + "a" * 64,
                              size_bytes=100, media_type="image/png", file_ext="png",
                              created_at="2026-09-26T12:00:00Z", producer="test")
    store.add_samples((ImageSampleImport(sample_id="sample:fixture", artifact=artifact, width=30, height=20,
                       original_name="private.png", source_kind=MediaSourceKind.FOLDER, source_ref="C:/private"),),
                       expected_revision=store.revision)
    panel = ClassificationDatasetPanel()
    panel.bind(store, None)
    window = window_for(qtbot, panel)
    learning_workspace_for(window, panel, classification_panel=panel)
    provider = LearningContextProvider(window)
    qtbot.wait(20)
    monkeypatch.setattr(store, "_draft_row", lambda: pytest.fail("No SQLite hover/capture read"))
    monkeypatch.setattr(store, "get_sample", lambda *_: pytest.fail("No SQLite sample read"))
    index = panel.model.index(0, 0)
    candidate = provider._candidate("classification", panel, "surface", "sample:fixture", index, "sample")
    frozen, payload = checked(candidate)
    assert payload["revision_scope"] == "displayed"
    assert payload["sample"]["sample_id"] == "sample:fixture"
    assert "private" not in frozen.properties_json
    panel._feedback_display_revision = (store, "dataset:fixture", payload["draft_revision"] + 1)
    with pytest.raises(ValueError, match="changed"):
        candidate.snapshot()
    window.canvas_controller.data_manager.current_project_id = "new-project-after-failed-load"
    with pytest.raises(ValueError, match="scope has changed"):
        provider._candidate("classification", panel, "surface", "sample:fixture", index, "sample")
    store.close()


def test_composite_routes_only_last_work_focus_and_menu_does_not_replace_it(qtbot):
    root = QWidget()
    first, second, unrelated, chat = QLineEdit(root), QLineEdit(root), QLineEdit(root), QWidget(root)
    field = QLineEdit(chat)
    mark_writes_about_work(chat)
    layout = QVBoxLayout(root)
    for widget in (first, second, unrelated, chat):
        layout.addWidget(widget)
    window = window_for(qtbot, root)

    class Owner:
        def __init__(self, widget, name):
            self.widget, self.name = widget, name
        def owns_widget(self, widget):
            return widget is self.widget
        def remember_focus(self, widget):
            assert widget is self.widget
        def current_targets(self, surface):
            return (self.name,)

    composite = CompositeProvider(window, (Owner(first, "first"), Owner(second, "second")))
    composite._focus_changed(None, first)
    assert composite.current_targets("surface") == ("first",)
    composite._focus_changed(first, QMenu(window))
    assert composite.current_targets("surface") == ("first",)
    composite._focus_changed(None, second)
    assert composite.current_targets("surface") == ("second",)
    composite._focus_changed(second, field)
    assert composite.current_targets("surface") == ("second",)
    composite._focus_changed(second, unrelated)
    assert composite.current_targets("surface") == ()
