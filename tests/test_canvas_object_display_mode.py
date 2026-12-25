from screen_selector.selector.ui.canvas.interaction.frames.picking import choose_at_point
"""Display scope affects projection and interaction, never individual visibility."""

from copy import deepcopy
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from PySide6.QtCore import QPointF, Qt, QTranslator
from PySide6.QtGui import QColor, QImage, QPixmap
from PySide6.QtWidgets import QHBoxLayout, QLineEdit, QVBoxLayout, QWidget

from screen_selector.local_state_service import SelectorLocalStateService
from screen_selector.selector.application.capture_bridge import CaptureBridge
from screen_selector.selector.domain.canvas_object_display import (
    CanvasObjectDisplayMode,
)
from screen_selector.selector.domain.features import (
    FeatureKind,
    FeaturePoint,
    ImagePrimitiveFeature,
)
from screen_selector.selector.domain.graph import GraphManager
from screen_selector.selector.domain.image_coordinates import CanvasImageContext
from screen_selector.selector.domain.image_source import CanvasImageSource
from screen_selector.selector.domain.models import Edge, EdgeEndpoint, ScreenElement
from screen_selector.selector.domain.models import EdgeType
from screen_selector.selector.domain.dataset_relations import dataset_model_properties
from screen_selector.selector.domain.selection_subject import SelectionSubject
from screen_selector.selector.ui.canvas.controller import (CanvasController)
from screen_selector.selector.ui.canvas.widgets.canvas import (CanvasWidgetView)
from screen_selector.selector.ui.canvas.workspace.object_display_button import (
    CanvasObjectDisplayButton,
)


class _Settings:
    def get_setting(self, key, default=None, expected_type=None):
        value = "general" if key == "selector.app_mode" else default
        return expected_type(value) if expected_type is not None else value


@pytest.fixture
def canvas(qtbot, monkeypatch, tmp_path):
    monkeypatch.setenv("SCREPH_CONFIG_DIR", str(tmp_path))
    window = QWidget()
    qtbot.addWidget(window)
    layout = QVBoxLayout(window)
    controls = QWidget(window)
    QHBoxLayout(controls)
    layout.addWidget(controls)
    view = CanvasWidgetView(parent=window)
    layout.addWidget(view)
    graph = GraphManager()
    owner = SimpleNamespace(
        settings_manager=_Settings(),
        ui_manager=SimpleNamespace(auto_finalize_if_pending=lambda: None),
        mark_dirty=Mock(),
    )
    controller = CanvasController(
        view,
        graph,
        graph,
        graph.elements,
        owner,
        default_projects_dir=str(tmp_path / "projects"),
        parent=window,
    )
    controller.data_manager.trigger_auto_save = Mock()
    owner.canvas_controller = controller
    return SimpleNamespace(
        controller=controller, window=window, controls=controls, owner=owner
    )


def _source(key="a", *, mode="capture"):
    image = QImage(160, 100, QImage.Format.Format_RGBA8888)
    image.fill(QColor("#e5e9ed" if key == "a" else "#a6bed6"))
    context = CanvasImageContext.from_image_size(
        width=160,
        height=100,
        capture_context={
            "source_image_sha256": "sha256:" + key * 64,
            "source_mode": mode,
        },
    )
    return CanvasImageSource.from_qimage(image, context=context)


def _element(key, token, x=5, *, dataset=False):
    properties = {
        "geometry_source_revision": token,
        "geometry_source_size_px": {"w": 160, "h": 100},
    }
    if dataset:
        properties["learning_dataset"] = {
            "format": "screph.canvas-dataset-binding.v1",
            "dataset_id": "dataset:parts",
            "name": "Parts",
            "task_ref": "classification.single_label.v1",
        }
    return ScreenElement(x, 5, x + 15, 25, id=key, properties=properties)


@pytest.mark.parametrize("source_mode", ["capture", "learning"])
def test_scope_filters_frames_features_edges_and_hit_testing(canvas, source_mode):
    c = canvas.controller
    c.set_object_display_mode("all")
    c.set_image_source(_source(mode=source_mode))
    items = [
        _element("1", "a" * 64),
        _element("2", "b" * 64, 30),
        _element("3", "sha256:" + "a" * 64, 55, dataset=True),
        _element("4", "b" * 64, 80, dataset=True),
        _element("5", "a" * 64, 105),
        _element("6", "", 130),
    ]
    for item in items:
        c.graph_manager.add_element(item)
    for key in ("a", "b"):
        feature = ImagePrimitiveFeature(
            FeatureKind.PIXEL,
            id="feature-" + key,
            point=FeaturePoint(10, 40),
            properties={"geometry_source_revision": key * 64},
        )
        c.features_cache[feature.id] = feature
    for key, target in (("local", "3"), ("foreign", "2"), ("hidden", "5")):
        edge = Edge(
            EdgeEndpoint.element("1"), EdgeEndpoint.element(target), id="edge-" + key
        )
        c.edges_map[edge.id] = edge
    c.hidden_element_ids.add("5")
    c.hidden_edge_ids.add("edge-local")
    before = deepcopy([item.properties for item in items])

    assert set(c.visible_elements_map()) == {
        "1",
        "2",
        "3",
        "6",
    }
    assert c.dataset_object_display_mode == CanvasObjectDisplayMode.CURRENT_IMAGE
    assert choose_at_point(c, QPointF(35, 15)).id == "2"
    assert c.set_object_display_mode("current_image")
    assert set(c.visible_elements_map()) == {"1", "3"}
    assert set(c.primary_view.elements_to_draw) == {"1", "3"}
    assert set(c.visible_features_map()) == {"feature-a"}
    assert not c.is_feature_visible("feature-b")
    assert c.visible_edges_list() == []
    assert choose_at_point(c, QPointF(35, 15)) is None
    candidates = {candidate.subject.id for candidate in c._object_marquee_candidates()}
    assert candidates == {"1", "3", "feature-a"}

    c.set_image_source(_source("b", mode=source_mode))
    assert set(c.visible_elements_map()) == {"2", "4"}
    c.set_image_source(_source(mode=source_mode))
    assert set(c.visible_elements_map()) == {"1", "3"}
    c.set_object_display_mode("all")
    assert set(c.visible_elements_map()) == {
        "1",
        "2",
        "3",
        "6",
    }
    c.set_dataset_object_display_mode("all")
    assert set(c.visible_elements_map()) == {"1", "2", "3", "4", "6"}
    c.set_object_display_mode("current_image")
    assert set(c.visible_elements_map()) == {"1", "3", "4"}
    c.set_object_display_mode("all")
    c.set_dataset_object_display_mode("current_image")
    assert {edge.id for edge in c.visible_edges_list()} == {"edge-foreign"}
    assert c.hidden_element_ids == {"5"}
    assert c.hidden_edge_ids == {"edge-local"}
    assert before == [item.properties for item in items]
    canvas.owner.mark_dirty.assert_not_called()
    c.data_manager.trigger_auto_save.assert_not_called()


def test_dataset_scope_filters_pending_areas_owned_features_and_selection(canvas):
    c = canvas.controller
    c.set_object_display_mode("current_image")
    c.set_image_source(_source())
    for item in (
        _element("1", "a" * 64),
        _element("2", "b" * 64, 30, dataset=True),
        _element("3", "a" * 64, 55, dataset=True),
        _element("4", "b" * 64, 80, dataset=True),
    ):
        c.graph_manager.add_element(item)
    pending = _element("5", "a" * 64, 105)
    pending.properties["learning_handoff"] = {
        "format": "screph.learning-canvas-handoff.v1",
        "route": "dataset_direct",
    }
    c.graph_manager.add_element(pending)
    c.hidden_element_ids.add("4")
    feature = ImagePrimitiveFeature(
        FeatureKind.PIXEL,
        id="dataset-feature",
        point=FeaturePoint(35, 15),
        owner_element_id="2",
        properties={"geometry_source_revision": "b" * 64},
    )
    c.features_cache[feature.id] = feature
    edge = Edge(EdgeEndpoint.element("1"), EdgeEndpoint.element("2"), id="cross-source")
    c.edges_map[edge.id] = edge
    assert set(c.visible_elements_map()) == {"1", "3", "5"}
    assert not c.is_feature_visible(feature.id)
    assert not c.is_edge_visible(edge.id)

    c.set_dataset_object_display_mode("all")
    assert set(c.visible_elements_map()) == {"1", "2", "3", "5"}
    assert c.is_feature_visible(feature.id)
    assert c.is_edge_visible(edge.id)
    c.set_selection_subject(SelectionSubject.element("2"))
    c.set_selection_set(element_ids=["1", "2"], feature_ids=[feature.id], reason="test")
    c.hover_element_id = "2"
    c.hover_feature_id = feature.id
    c.set_dataset_object_display_mode("current_image")
    assert c.object_display_mode == CanvasObjectDisplayMode.CURRENT_IMAGE
    assert c.selection_subject == SelectionSubject.none()
    assert c.selection_set == (SelectionSubject.element("1"),)
    assert c.hover_element_id is None and c.hover_feature_id is None
    assert not c.is_edge_visible(edge.id)

    c.set_object_display_mode("all")
    assert c.is_element_visible("2")
    assert c.is_feature_visible(feature.id)
    c.set_image_source(_source("b"))
    assert set(c.visible_elements_map()) == {"1", "2"}
    assert c.is_feature_visible(feature.id)
    assert c.is_edge_visible(edge.id)
    assert c.hidden_element_ids == {"4"}


def test_scope_clears_invisible_selection_hover_and_pending_marquee(canvas):
    c = canvas.controller
    c.set_object_display_mode("all")
    c.set_image_source(_source())
    for key, token in (("1", "a"), ("2", "b")):
        c.graph_manager.add_element(_element(key, token * 64))
    c.set_selection_subject(SelectionSubject.element("2"))
    c.set_selection_set(element_ids=["1", "2"], reason="test")
    c.hover_element_id = "2"
    c.last_roi_element_id = "2"
    c.begin_object_marquee(QPointF(0, 0), Qt.KeyboardModifier.NoModifier)
    assert c.object_marquee_active
    c.set_object_display_mode("current_image")
    assert not c.object_marquee_active
    assert c.selection_subject == SelectionSubject.none()
    assert c.selection_set == (SelectionSubject.element("1"),)
    assert c.hover_element_id is None
    assert c.last_roi_element_id is None
    c.set_image_source(_source("b"))
    assert c.selection_set == ()
    c.set_base_image(None)
    assert c.visible_elements_map() == {}
    c.set_object_display_mode("all")
    assert set(c.visible_elements_map()) == {"1", "2"}


@pytest.mark.parametrize("explicit", [False, True])
def test_image_without_external_identity_has_stable_provenance(canvas, explicit):
    c = canvas.controller
    tokens = []
    for key in ("a", "b", "a"):
        image = _source(key).image
        if explicit:
            c.set_image_source(CanvasImageSource.from_qimage(image))
        else:
            c.set_base_image(QPixmap.fromImage(image))
        tokens.append(c.geometry_source_revision_token())
    assert tokens[0] == tokens[2]
    assert tokens[0] != tokens[1]


def test_captured_frames_refresh_source_identity_before_filtering(canvas):
    c = canvas.controller
    bridge = CaptureBridge(canvas.owner)
    bridge.on_screen_frame_captured(_source().to_pixmap())
    original = c.geometry_source_revision_token()
    c.graph_manager.add_element(_element("1", original))
    c.set_object_display_mode("current_image")
    bridge.on_screen_frame_captured(_source("b").to_pixmap())
    assert c.geometry_source_revision_token() != original
    assert c.visible_elements_map() == {}
    bridge.on_screen_frame_captured(_source().to_pixmap())
    assert set(c.visible_elements_map()) == {"1"}


def test_recording_preview_prepares_identity_off_gui_and_publishes_once(
    canvas, qtbot, monkeypatch
):
    from screen_selector.capture.domain.frame_manager import FrameManager
    from screen_selector.selector.persistence import data_manager as data_manager_module
    from screen_selector.selector.persistence.source_material_identity import (
        image_identity, normalize_source_preview_image,
    )

    frames = FrameManager(canvas.window)
    frames.add_frame(_source().to_pixmap())
    c = canvas.controller
    canvas.owner.screen_capture_widget = SimpleNamespace(
        is_recording=lambda: True,
        get_frame=Mock(side_effect=AssertionError("live frame must not be fetched twice")),
        get_current_frame_metadata=lambda: {"capture_origin": {"x": 32, "y": -10}},
        controller=SimpleNamespace(model=SimpleNamespace(frame_manager=frames)),
    )
    bridge = CaptureBridge(canvas.owner)
    # No fallback hashing or lookup of a newer timeline frame in the GUI.
    gui_identity = Mock(side_effect=AssertionError("identity calculation on GUI thread"))
    monkeypatch.setattr(data_manager_module, "image_identity", gui_identity)
    published = []
    c.source_image_changed.connect(published.append)
    pixmap = _source().to_pixmap()
    bridge.on_screen_frame_selected(0)
    bridge.on_screen_frame_captured(pixmap)
    original_timeline_revision = frames.timeline_revision
    frames.add_frame(_source("b").to_pixmap())
    frames.set_current_frame(1)
    assert not published
    qtbot.waitUntil(lambda: len(published) == 1)
    # The preparer identifies exactly the normalized pixels it publishes.
    assert published[0].context.source_image_sha256 == image_identity(
        normalize_source_preview_image(pixmap.toImage()))
    assert c.data_manager.get_current_capture_context()["capture_origin"] == {"x": 32, "y": -10}
    assert c.image_source.image == pixmap.toImage().convertToFormat(QImage.Format_RGBA8888)
    gui_identity.assert_not_called()
    token = c.build_selection_context_token()
    assert token.frame_index == 0
    assert token.timeline_revision == original_timeline_revision
    assert token.frame_ref.endswith(":0")
    bridge._preview_preparer.close()


@pytest.mark.parametrize("cold_cache", [False, True])
def test_timeline_selection_moves_cursor_while_canvas_loads_only_latest_frame(
    canvas, qtbot, monkeypatch, cold_cache,
):
    from threading import Event, get_ident
    from PySide6.QtCore import QPoint, QTimer
    from screen_selector.capture.domain.frame_manager import FrameManager
    from screen_selector.cv.timeline.widget import CVAdvancedTimelineWidget
    from screen_selector.selector.application import capture_preview

    frames = FrameManager(canvas.window)
    for key in ("a", "b", "a"):
        frames.add_frame(_source(key).to_pixmap())
    frames.flush_storage()
    if cold_cache:
        monkeypatch.setattr(frames._frame_store._budget, "bytes", lambda *_a, **_kw: 0)
        frames._frame_store.maintain()
    canvas.owner.screen_capture_widget = SimpleNamespace(
        is_recording=lambda: False,
        get_frame=Mock(side_effect=AssertionError("GUI must not synchronously fetch a stored frame")),
        get_current_frame_metadata=lambda: {},
        controller=SimpleNamespace(model=SimpleNamespace(frame_manager=frames)),
    )
    bridge = CaptureBridge(canvas.owner)
    overlays = []
    monkeypatch.setattr(bridge, "_apply_action_cv_overlay_for_frame", overlays.append)
    timeline = CVAdvancedTimelineWidget(frame_source=frames)
    qtbot.addWidget(timeline)
    timeline.set_frame_count(3)
    timeline.go_to_frame_requested.connect(frames.set_current_frame)
    frames.current_frame_changed.connect(bridge.on_screen_frame_selected)
    timeline.resize(600, 180)
    timeline.show()
    canvas.window.show()
    entered, release = Event(), Event()
    gui_thread = get_ident()
    digest = capture_preview.image_identity

    def slow_digest(image):
        assert get_ident() != gui_thread
        entered.set()
        assert release.wait(5)
        return digest(image)

    monkeypatch.setattr(capture_preview, "image_identity", slow_digest)
    publications = []
    canvas.controller.source_image_changed.connect(publications.append)

    def select(index):
        strip = timeline.timeline_canvas
        qtbot.mouseClick(strip, Qt.MouseButton.LeftButton, pos=QPoint(
            round(strip._x_from_frame(index)), round(strip._timeline_rect().center().y()),
        ))

    try:
        select(1)
        qtbot.waitUntil(entered.is_set)
        assert timeline._state.current_frame == 1
        assert timeline.frame_badge.frame_spin.value() == 2
        assert timeline.frame_badge.total_label.text() == "/ 3"
        assert bridge._frame_loading_overlay.isVisible()
        assert bridge._loading_frame == 1
        assert not publications
        ticks = []
        QTimer.singleShot(0, lambda: ticks.append(1))
        qtbot.waitUntil(lambda: bool(ticks))
        select(2)
        assert timeline._state.current_frame == 2
        assert bridge._loading_frame == 2
        release.set()
        qtbot.waitUntil(lambda: len(publications) == 1)
        assert overlays == [2]
        assert canvas.controller.build_selection_context_token().frame_index == 2
        assert canvas.controller.image_source.image == frames.get_frame(2).toImage().convertToFormat(QImage.Format_RGBA8888)
        assert not bridge._frame_loading_overlay.isVisible()
    finally:
        release.set()
        if bridge._preview_preparer is not None:
            bridge._preview_preparer.close()
            qtbot.waitUntil(lambda: bridge._preview_preparer._running is None)
        timeline.cleanup()


@pytest.mark.parametrize("cancel", ["clear", "new_source"])
def test_selected_frame_loading_cannot_cover_or_replace_new_canvas_source(
    canvas, qtbot, monkeypatch, cancel,
):
    from threading import Event
    from screen_selector.capture.domain.frame_manager import FrameManager
    from screen_selector.selector.application import capture_preview

    frames = FrameManager(canvas.window)
    frames.add_frame(_source().to_pixmap())
    canvas.owner.screen_capture_widget = SimpleNamespace(
        is_recording=lambda: False, get_frame=frames.get_frame,
        get_current_frame_metadata=lambda: {},
        controller=SimpleNamespace(model=SimpleNamespace(frame_manager=frames)),
    )
    bridge = CaptureBridge(canvas.owner)
    entered, release = Event(), Event()

    def digest(image):
        entered.set()
        assert release.wait(5)
        return "prepared"

    monkeypatch.setattr(capture_preview, "image_identity", digest)
    publications = []
    canvas.controller.source_image_changed.connect(publications.append)
    try:
        bridge.on_screen_frame_selected(0)
        qtbot.waitUntil(entered.is_set)
        if cancel == "clear":
            frames.clear_frames()
        else:
            canvas.controller.set_image_source(_source("b"))
        assert bridge._loading_frame is None
        assert bridge._frame_loading_overlay.isHidden()
        count = len(publications)
        release.set()
        qtbot.waitUntil(lambda: bridge._preview_preparer._running is None)
        assert len(publications) == count
    finally:
        release.set()
        bridge._preview_preparer.close()
        qtbot.waitUntil(lambda: bridge._preview_preparer._running is None)


def test_toolbar_and_single_key_are_scoped_to_selector_and_persist(
    canvas, qtbot, tmp_path
):
    state = SelectorLocalStateService(str(tmp_path / "layout.json"))
    button = CanvasObjectDisplayButton(
        canvas.controller,
        shortcut_host=canvas.window,
        parent=canvas.controls,
        local_state=state,
    )
    canvas.controls.layout().addWidget(button)
    editor = QLineEdit(canvas.window)
    canvas.window.layout().addWidget(editor)
    canvas.window.show()
    canvas.window.activateWindow()
    editor.setFocus()
    qtbot.waitUntil(editor.hasFocus)
    qtbot.keyClick(editor, Qt.Key.Key_F6)
    assert (
        canvas.controller.object_display_mode == CanvasObjectDisplayMode.SELECTED_IMAGES
    )
    assert button.scope_actions[CanvasObjectDisplayMode.SELECTED_IMAGES].isChecked()
    assert "F6" in button.toolTip()
    assert (
        state.load_canvas_object_display_mode() == CanvasObjectDisplayMode.SELECTED_IMAGES
    )
    assert not button.dataset_display_action.isChecked()
    qtbot.keyClick(editor, Qt.Key.Key_F6, Qt.KeyboardModifier.ShiftModifier)
    assert canvas.controller.dataset_object_display_mode == CanvasObjectDisplayMode.ALL
    assert button.dataset_display_action.isChecked()
    assert (
        canvas.controller.object_display_mode == CanvasObjectDisplayMode.SELECTED_IMAGES
    )
    assert (
        state.load_canvas_dataset_object_display_mode() == CanvasObjectDisplayMode.ALL
    )

    other_window = QLineEdit()
    qtbot.addWidget(other_window)
    other_window.show()
    other_window.activateWindow()
    other_window.setFocus()
    qtbot.waitUntil(other_window.hasFocus)
    qtbot.keyClick(other_window, Qt.Key.Key_F6)
    qtbot.keyClick(other_window, Qt.Key.Key_F6, Qt.KeyboardModifier.ShiftModifier)
    assert (
        canvas.controller.object_display_mode == CanvasObjectDisplayMode.SELECTED_IMAGES
    )
    assert canvas.controller.dataset_object_display_mode == CanvasObjectDisplayMode.ALL

    canvas.window.activateWindow()
    editor.setFocus()
    qtbot.waitUntil(editor.hasFocus)
    qtbot.mouseClick(button, Qt.MouseButton.LeftButton)
    assert canvas.controller.object_display_mode == CanvasObjectDisplayMode.ALL
    assert button.scope_actions[CanvasObjectDisplayMode.ALL].isChecked()
    assert state.load_canvas_object_display_mode() == CanvasObjectDisplayMode.ALL
    assert canvas.controller.dataset_object_display_mode == CanvasObjectDisplayMode.ALL
    menu = button.menu()
    menu.popup(button.mapToGlobal(button.rect().bottomLeft()))
    qtbot.waitUntil(menu.isVisible)
    qtbot.mouseClick(
        menu,
        Qt.MouseButton.LeftButton,
        pos=menu.actionGeometry(button.dataset_display_action).center(),
    )
    assert not button.dataset_display_action.isChecked()
    assert (
        canvas.controller.dataset_object_display_mode
        == CanvasObjectDisplayMode.CURRENT_IMAGE
    )
    assert canvas.controller.object_display_mode == CanvasObjectDisplayMode.ALL
    assert (
        state.load_canvas_dataset_object_display_mode()
        == CanvasObjectDisplayMode.CURRENT_IMAGE
    )
    assert button.defaultAction() is button.display_action
    editor.setFocus()
    qtbot.mouseClick(button, Qt.MouseButton.LeftButton)
    assert canvas.controller.object_display_mode == CanvasObjectDisplayMode.CURRENT_IMAGE
    assert canvas.controller.dataset_object_display_mode == CanvasObjectDisplayMode.CURRENT_IMAGE


def test_toolbar_restores_local_mode_without_project_mutation(canvas, tmp_path):
    state = SelectorLocalStateService(str(tmp_path / "remembered-layout.json"))
    state.save_canvas_object_display_mode("current_image")
    state.save_canvas_dataset_object_display_mode("all")
    button = CanvasObjectDisplayButton(
        canvas.controller,
        shortcut_host=canvas.window,
        parent=canvas.controls,
        local_state=SelectorLocalStateService(state.store_path),
    )
    assert button.scope_actions[CanvasObjectDisplayMode.CURRENT_IMAGE].isChecked()
    assert button.dataset_display_action.isChecked()
    assert canvas.controller.dataset_object_display_mode == CanvasObjectDisplayMode.ALL
    assert (
        canvas.controller.object_display_mode == CanvasObjectDisplayMode.CURRENT_IMAGE
    )
    canvas.owner.mark_dirty.assert_not_called()
    canvas.controller.data_manager.trigger_auto_save.assert_not_called()
    with pytest.raises(ValueError):
        state.save_canvas_object_display_mode("invalid")
    with pytest.raises(ValueError):
        state.save_canvas_dataset_object_display_mode("invalid")
    assert (
        state.load_canvas_dataset_object_display_mode() == CanvasObjectDisplayMode.ALL
    )
    assert (
        state.load_canvas_object_display_mode() == CanvasObjectDisplayMode.CURRENT_IMAGE
    )


def test_f6_button_and_shift_f6_apply_dataset_exceptions(canvas, qtbot, tmp_path):
    c = canvas.controller
    c.set_image_source(_source())
    for item in (
        _element("1", "a" * 64),
        _element("2", "b" * 64, 30),
        _element("3", "a" * 64, 55, dataset=True),
        _element("4", "b" * 64, 80, dataset=True),
        _element("5", "b" * 64, 105, dataset=True),
        _element("6", "b" * 64, 130, dataset=True),
    ):
        c.graph_manager.add_element(item)
    for target in ("4", "6"):
        source, destination = EdgeEndpoint.element("1"), EdgeEndpoint.element(target)
        c.edges_map[target] = Edge(
            source,
            destination,
            id=target,
            edge_type=EdgeType.DATASET_MODEL,
            properties=dataset_model_properties(source, destination, c.elements_cache),
        )
    c.hidden_element_ids.add("6")
    c.hidden_edge_ids.add("4")
    button = CanvasObjectDisplayButton(
        c,
        shortcut_host=canvas.window,
        parent=canvas.controls,
        local_state=SelectorLocalStateService(str(tmp_path / "linked-layout.json")),
    )
    canvas.controls.layout().addWidget(button)
    editor = QLineEdit(canvas.window)
    canvas.window.layout().addWidget(editor)
    c.set_object_display_mode("current_image")
    c.update_view()
    canvas.window.show()
    canvas.window.activateWindow()
    editor.setFocus()
    qtbot.waitUntil(editor.hasFocus)
    assert set(c.primary_view.elements_to_draw) == {"1", "3"}

    qtbot.keyClick(editor, Qt.Key.Key_F6)
    assert set(c.primary_view.elements_to_draw) == {"3"}
    qtbot.keyClick(editor, Qt.Key.Key_F6)
    shown_by_f6 = set(c.primary_view.elements_to_draw)
    assert shown_by_f6 == {"1", "2", "3", "4"}
    assert c.dataset_object_display_mode == CanvasObjectDisplayMode.CURRENT_IMAGE
    qtbot.mouseClick(button, Qt.MouseButton.LeftButton)
    assert set(c.primary_view.elements_to_draw) == {"1", "3"}
    qtbot.mouseClick(button, Qt.MouseButton.LeftButton)
    assert set(c.primary_view.elements_to_draw) == {"3"}
    qtbot.mouseClick(button, Qt.MouseButton.LeftButton)
    assert set(c.primary_view.elements_to_draw) == shown_by_f6
    assert c.dataset_object_display_mode == CanvasObjectDisplayMode.CURRENT_IMAGE

    editor.setFocus()
    qtbot.keyClick(editor, Qt.Key.Key_F6, Qt.KeyboardModifier.ShiftModifier)
    assert set(c.primary_view.elements_to_draw) == {"1", "2", "3", "4", "5"}
    qtbot.keyClick(editor, Qt.Key.Key_F6)
    assert set(c.primary_view.elements_to_draw) == {"1", "3", "4", "5"}
    qtbot.keyClick(editor, Qt.Key.Key_F6, Qt.KeyboardModifier.ShiftModifier)
    assert set(c.primary_view.elements_to_draw) == {"1", "3"}

    qtbot.keyClick(editor, Qt.Key.Key_F6)
    qtbot.keyClick(editor, Qt.Key.Key_F6)
    del c.edges_map["4"]
    c.update_view()
    assert set(c.primary_view.elements_to_draw) == {"1", "2", "3"}
    feature = ImagePrimitiveFeature(
        FeatureKind.PIXEL, id="other-object", point=FeaturePoint(10, 40)
    )
    c.features_cache[feature.id] = feature
    c.edges_map["feature-link"] = Edge(
        EdgeEndpoint.element("5"),
        EdgeEndpoint.feature(feature.id),
        id="feature-link",
    )
    c.update_view()
    assert set(c.primary_view.elements_to_draw) == {"1", "2", "3", "5"}
    assert c.hidden_element_ids == {"6"}


def test_toolbar_retranslates_in_place(canvas, qtbot, qapp, tmp_path):
    from PySide6.QtCore import QCoreApplication, QEvent

    class Translator(QTranslator):
        def isEmpty(self):
            return False

        def translate(self, context, source, disambiguation=None, n=-1):
            return "translated:" + source if context == "CanvasObjectDisplayButton" else source

    button = CanvasObjectDisplayButton(
        canvas.controller, shortcut_host=canvas.window, parent=canvas.controls,
        local_state=SelectorLocalStateService(str(tmp_path / "translated-layout.json")),
    )
    translator = Translator()
    qapp.installTranslator(translator)
    try:
        QCoreApplication.sendEvent(button, QEvent(QEvent.Type.LanguageChange))
        assert button.accessibleName() == "translated:Отображение элементов"
        assert button.scope_actions[CanvasObjectDisplayMode.SELECTED_IMAGES].text() == (
            "translated:Элементы выбранных изображений")
        assert "F6" in button.toolTip()
        assert "Shift+F6" in button.toolTip()
        assert not button.dataset_display_action.isChecked()
        assert canvas.controller.object_display_mode == CanvasObjectDisplayMode.CURRENT_IMAGE
    finally:
        qapp.removeTranslator(translator)
