import os
from types import SimpleNamespace

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest

from PySide6.QtCore import QEvent, QPointF, Qt
from PySide6.QtGui import QKeyEvent, QMouseEvent, QPixmap
from PySide6.QtWidgets import QApplication

from screen_selector.selector.domain.features import (
    FeatureGeometry,
    FeatureKind,
    ImagePrimitiveFeature,
)
from screen_selector.selector.domain.graph import GraphManager
from screen_selector.selector.domain.models import Edge, EdgeEndpoint, EdgeType, ScreenElement
from screen_selector.selector.domain.selection_area import mark_as_selection_area
from screen_selector.selector.domain.selection_subject import SelectionSubject
from screen_selector.selector.application.undo.project_undo_service import (
    ProjectUndoService,
)
from screen_selector.selector.ui.canvas.controller import (CanvasController)
from screen_selector.selector.ui.canvas.widgets.canvas import (CanvasWidgetView)
from screen_selector.selector.ui.context_menu import popup_context_menu
from screen_selector.shared.enums import InteractionMode


_APP = QApplication.instance() or QApplication([])


class _UiManager:
    def auto_finalize_if_pending(self):
        return None

    def update_magnifier_position(self, *_args, **_kwargs):
        return None

    def update_magnifier_pixmap(self, *_args, **_kwargs):
        return None


class _SettingsManager:
    def get_setting(self, key, default=None, expected_type=None):
        value = "general" if str(key) == "selector.app_mode" else default
        return expected_type(value) if expected_type is not None else value


class _MainWindowLogic:
    def __init__(self):
        self.settings_manager = _SettingsManager()
        self.ui_manager = _UiManager()
        self.status_messages = []

    def update_status_bar(self, message):
        self.status_messages.append(str(message))


def _mouse_press(
    x: float,
    y: float,
    modifiers=Qt.KeyboardModifier.ControlModifier,
) -> QMouseEvent:
    point = QPointF(float(x), float(y))
    return QMouseEvent(
        QEvent.Type.MouseButtonPress,
        point,
        point,
        point,
        Qt.MouseButton.LeftButton,
        Qt.MouseButton.LeftButton,
        modifiers,
    )


def _mouse_move(x: float, y: float) -> QMouseEvent:
    point = QPointF(float(x), float(y))
    return QMouseEvent(
        QEvent.Type.MouseMove,
        point,
        point,
        point,
        Qt.MouseButton.NoButton,
        Qt.MouseButton.NoButton,
        Qt.KeyboardModifier.NoModifier,
    )


def _mouse_drag_move(x: float, y: float, modifiers=Qt.KeyboardModifier.NoModifier) -> QMouseEvent:
    point = QPointF(float(x), float(y))
    return QMouseEvent(
        QEvent.Type.MouseMove,
        point,
        point,
        point,
        Qt.MouseButton.NoButton,
        Qt.MouseButton.LeftButton,
        modifiers,
    )


def _mouse_release(x: float, y: float) -> QMouseEvent:
    point = QPointF(float(x), float(y))
    return QMouseEvent(
        QEvent.Type.MouseButtonRelease,
        point,
        point,
        point,
        Qt.MouseButton.LeftButton,
        Qt.MouseButton.NoButton,
        Qt.KeyboardModifier.NoModifier,
    )


def _right_mouse_press(x: float, y: float) -> QMouseEvent:
    point = QPointF(float(x), float(y))
    return QMouseEvent(
        QEvent.Type.MouseButtonPress,
        point,
        point,
        point,
        Qt.MouseButton.RightButton,
        Qt.MouseButton.RightButton,
        Qt.KeyboardModifier.NoModifier,
    )


def _make_controller():
    graph = GraphManager()
    element = ScreenElement(
        10,
        10,
        40,
        40,
        id="1",
        uuid_val="u1",
    )
    graph.add_element(element)
    view = CanvasWidgetView()
    controller = CanvasController(
        view=view,
        graph_manager=graph,
        selection_manager=graph,
        elements_cache=graph.elements,
        main_window_logic=_MainWindowLogic(),
        parent=view,
    )
    # No image is loaded here, so the default "current image" scope shows
    # nothing. These fixtures exercise interaction, not the display scope.
    controller.set_object_display_mode("all")
    source_token = controller.geometry_source_revision_token()
    element.properties["geometry_source_revision"] = source_token
    feature = ImagePrimitiveFeature(
        id="feat_1",
        kind=FeatureKind.REGION,
        geometry=FeatureGeometry(
            type="rect",
            bbox={"x": 60, "y": 60, "w": 20, "h": 20},
            source_revision=source_token,
        ),
    )
    controller.features_map[feature.id] = feature
    return controller, view, element, feature


def _add_element(
    controller: CanvasController,
    element_id: str,
    bounds: tuple[int, int, int, int],
) -> ScreenElement:
    element = ScreenElement(
        *bounds,
        id=element_id,
        uuid_val=f"u{element_id}",
    )
    element.properties["geometry_source_revision"] = (
        controller.geometry_source_revision_token()
    )
    controller.graph_manager.add_element(element)
    return element


@pytest.mark.parametrize("dataset_is_source", (False, True))
def test_dataset_relation_has_identity_without_image_hierarchy_and_round_trips(monkeypatch, dataset_is_source):
    from screen_selector.selector.domain.dataset_relations import DATASET_BINDING_KEY, DATASET_BINDING_FORMAT
    from screen_selector.selector.persistence.serializers import edge_to_dict, edge_from_dict
    from screen_selector.selector.ui.dataset_area_relation_warning import DatasetRelationChoice

    controller, _view, sample, _feature = _make_controller()
    other = _add_element(controller, "2", (80, 80, 120, 120))
    sample.properties[DATASET_BINDING_KEY] = {
        "format": DATASET_BINDING_FORMAT, "dataset_id": "dataset:images",
        "task_ref": "classification.single_label.v1", "name": "Images",
    }
    history = ProjectUndoService(project_generation=0)
    controller.main_window_logic.project_undo_service = history
    monkeypatch.setattr(
        "screen_selector.selector.ui.canvas.actions.relations.choose_dataset_area_relation",
        lambda **_kwargs: DatasetRelationChoice.DATASET,
    )
    source, target = (sample, other) if dataset_is_source else (other, sample)
    edge = controller.create_subject_relation(
        SelectionSubject.element(source.id), SelectionSubject.element(target.id),
        edge_type=EdgeType.HIERARCHY,
    )
    assert edge.edge_type == EdgeType.DATASET_MODEL
    assert sample.parent_id is None and other.parent_id is None
    assert history.stack.count() == 1
    role = "source" if dataset_is_source else "target"
    assert edge.properties["dataset_model"]["endpoints"][role]["dataset_id"] == "dataset:images"
    assert edge_from_dict(edge_to_dict(edge)).properties == edge.properties
    assert history.undo().ok
    assert not controller.edges_map
    assert history.redo().ok
    assert controller.edges_map[edge.id].edge_type == EdgeType.DATASET_MODEL


def test_dataset_bulk_parent_choice_is_atomic_and_cancel_has_no_history(monkeypatch):
    from screen_selector.selector.domain.dataset_relations import DATASET_BINDING_KEY, DATASET_BINDING_FORMAT
    from screen_selector.selector.ui.dataset_area_relation_warning import DatasetRelationChoice

    controller, _view, sample, _feature = _make_controller()
    sample.properties[DATASET_BINDING_KEY] = {
        "format": DATASET_BINDING_FORMAT, "dataset_id": "dataset:images",
        "task_ref": "classification.single_label.v1", "name": "Images",
    }
    normal = _add_element(controller, "2", (50, 10, 70, 40))
    parent = _add_element(controller, "3", (0, 0, 140, 140))
    history = ProjectUndoService(project_generation=0)
    controller.main_window_logic.project_undo_service = history
    controller.set_selection_set(element_ids=[sample.id, normal.id])
    monkeypatch.setattr(controller, "choose_dataset_area_relation", lambda *_args: None)
    assert not controller.set_selection_set_parent(parent.id)
    assert history.stack.count() == 0 and not controller.edges_map
    monkeypatch.setattr(controller, "choose_dataset_area_relation", lambda *_args: DatasetRelationChoice.DATASET)
    assert controller.set_selection_set_parent(parent.id)
    assert sample.parent_id is None
    assert normal.parent_id == parent.id
    assert {edge.edge_type for edge in controller.edges_map.values()} == {EdgeType.HIERARCHY, EdgeType.DATASET_MODEL}
    assert history.stack.count() == 1
    assert history.undo().ok
    assert not controller.edges_map


def test_successful_learning_import_records_undoable_dataset_identity():
    from types import SimpleNamespace
    from learning_workspace.coordinator import LearningWorkspaceCoordinator

    controller, _view, sample, _feature = _make_controller()
    history = ProjectUndoService(project_generation=0)
    controller.main_window_logic.project_undo_service = history
    owner = SimpleNamespace(
        _main_window=SimpleNamespace(selection_manager=controller.graph_manager),
        _canvas_controller=controller,
    )
    store = SimpleNamespace(
        summary=lambda: SimpleNamespace(
            draft_id="dataset:imported", name="Imported", task_ref="classification.single_label.v1"),
        list_classes=lambda: (SimpleNamespace(class_id="class:bolt", name="Bolt"),),
    )
    LearningWorkspaceCoordinator._record_selector_dataset_binding(
        owner, sample.id, store, class_id="class:bolt"
    )
    assert controller.elements_cache[sample.id].properties["learning_dataset"]["dataset_id"] == "dataset:imported"
    assert controller.elements_cache[sample.id].properties["learning_annotation"]["class_id"] == "class:bolt"
    assert history.undo().ok
    assert "learning_dataset" not in controller.elements_cache[sample.id].properties
    assert "learning_annotation" not in controller.elements_cache[sample.id].properties
    assert history.redo().ok
    assert controller.elements_cache[sample.id].properties["learning_annotation"]["class_name"] == "Bolt"


def test_canvas_ctrl_click_toggles_selection_set_subjects():
    controller, view, element, feature = _make_controller()
    selection_set_emitted = []
    controller.selection_set_changed.connect(selection_set_emitted.append)

    controller.handle_mouse_press(_mouse_press(15, 15))
    _APP.processEvents()

    assert controller.selection_set_payload() == {
        "element_ids": [element.id],
        "feature_ids": [],
    }
    assert selection_set_emitted[-1] == {
        "element_ids": [element.id],
        "feature_ids": [],
    }
    assert controller.selection_set == (SelectionSubject.element(element.id),)
    assert controller.selection_set_anchor == SelectionSubject.element(element.id)
    assert view.multi_selected_element_ids == {element.id}
    assert controller.selection_subject == SelectionSubject.none()

    controller.handle_mouse_press(_mouse_press(65, 65))
    _APP.processEvents()

    assert controller.selection_set_payload() == {
        "element_ids": [element.id],
        "feature_ids": [feature.id],
    }
    assert view.multi_selected_feature_ids == {feature.id}
    assert controller.selected_feature_id is None

    controller.handle_mouse_press(_mouse_press(15, 15))
    _APP.processEvents()

    assert controller.selection_set_payload() == {
        "element_ids": [],
        "feature_ids": [feature.id],
    }
    assert view.multi_selected_element_ids == set()


def test_canvas_shift_click_adds_without_toggling_existing_selection_set_subject():
    controller, view, element, feature = _make_controller()

    controller.handle_mouse_press(_mouse_press(15, 15))
    controller.handle_mouse_release(_mouse_release(15, 15))
    controller.handle_mouse_press(
        _mouse_press(65, 65, modifiers=Qt.KeyboardModifier.ShiftModifier)
    )
    controller.handle_mouse_release(_mouse_release(65, 65))
    _APP.processEvents()

    assert controller.selection_set == (
        SelectionSubject.element(element.id),
        SelectionSubject.feature(feature.id),
    )
    assert view.multi_selected_element_ids == {element.id}
    assert view.multi_selected_feature_ids == {feature.id}

    controller.handle_mouse_press(
        _mouse_press(15, 15, modifiers=Qt.KeyboardModifier.ShiftModifier)
    )
    controller.handle_mouse_release(_mouse_release(15, 15))
    assert controller.selection_set == (
        SelectionSubject.element(element.id),
        SelectionSubject.feature(feature.id),
    )


@pytest.mark.parametrize("modifier", (Qt.KeyboardModifier.ControlModifier, Qt.KeyboardModifier.ShiftModifier))
def test_a_set_begins_with_the_object_of_the_last_plain_click(modifier):
    controller, *_ = _make_controller()
    first = _add_element(controller, "A", (10, 10, 30, 30))
    second = _add_element(controller, "B", (60, 60, 80, 80))
    subjects = [SelectionSubject.element(item.id) for item in (first, second)]

    controller.handle_mouse_press(_mouse_press(15, 15, modifiers=Qt.KeyboardModifier.NoModifier))
    controller.handle_mouse_release(_mouse_release(15, 15))
    controller.handle_mouse_press(_mouse_press(65, 65, modifiers=modifier))
    controller.handle_mouse_release(_mouse_release(65, 65))
    assert list(controller.selection_set) == subjects and controller.selection_set_anchor == subjects[1]

    controller.handle_mouse_press(_mouse_press(65, 65, modifiers=Qt.KeyboardModifier.ControlModifier))
    assert list(controller.selection_set) == subjects[:1]


def test_canvas_regular_click_keeps_single_select_behavior():
    controller, _view, element, feature = _make_controller()

    controller.handle_mouse_press(
        _mouse_press(
            15,
            15,
            modifiers=Qt.KeyboardModifier.NoModifier,
        )
    )
    _APP.processEvents()

    assert controller.selection_subject == SelectionSubject.element(element.id)
    assert controller.selection_set_payload() == {
        "element_ids": [],
        "feature_ids": [],
    }

    controller.handle_mouse_press(
        _mouse_press(
            65,
            65,
            modifiers=Qt.KeyboardModifier.NoModifier,
        )
    )
    _APP.processEvents()

    assert controller.selected_feature_id == feature.id
    assert controller.selection_set_payload() == {
        "element_ids": [],
        "feature_ids": [],
    }


def test_canvas_plain_click_collapses_existing_blue_set_to_red_active_subject():
    controller, _view, element, feature = _make_controller()
    controller.set_selection_set(
        subjects=[
            SelectionSubject.element(element.id),
            SelectionSubject.feature(feature.id),
        ],
        reason="test",
    )

    controller.handle_mouse_press(
        _mouse_press(15, 15, modifiers=Qt.KeyboardModifier.NoModifier)
    )
    _APP.processEvents()

    assert controller.selection_subject == SelectionSubject.element(element.id)
    assert controller.selection_set == ()


def test_move_selected_frame_moves_entire_set_and_ignores_unselected_overlaps():
    controller, _view, first, feature = _make_controller()
    undo_service = ProjectUndoService(project_generation=0)
    controller.main_window_logic.project_undo_service = undo_service
    second = _add_element(controller, "2", (60, 60, 80, 80))
    second.geometry_type = "polygon"
    second.geometry_data = [(60, 60), (80, 60), (80, 80), (60, 80)]
    overlap = _add_element(controller, "3", (62, 62, 75, 75))
    controller.set_selection_set(
        element_ids=[first.id, second.id],
        reason="test_group_move",
    )
    controller.mode = InteractionMode.MOVE

    controller.handle_mouse_press(
        _mouse_press(65, 65, modifiers=Qt.KeyboardModifier.NoModifier)
    )

    assert controller.selection_subject == SelectionSubject.none()
    assert controller.selection_set == (
        SelectionSubject.element(first.id),
        SelectionSubject.element(second.id),
    )

    controller.handle_mouse_move(_mouse_drag_move(75, 75))
    controller.handle_mouse_release(_mouse_release(75, 75))

    assert (first.x1, first.y1, first.x2, first.y2) == (20, 20, 50, 50)
    assert (second.x1, second.y1, second.x2, second.y2) == (70, 70, 90, 90)
    assert second.geometry_data == [
        [70.0, 70.0],
        [90.0, 70.0],
        [90.0, 90.0],
        [70.0, 90.0],
    ]
    assert (overlap.x1, overlap.y1, overlap.x2, overlap.y2) == (62, 62, 75, 75)
    assert feature.geometry is not None
    assert feature.geometry.bbox == {"x": 60, "y": 60, "w": 20, "h": 20}
    assert controller._geometry_edit_manager.session is None
    assert first.geometry_revision == 1
    assert second.geometry_revision == 1
    assert overlap.geometry_revision == 0
    assert undo_service.stack.count() == 1

    assert undo_service.undo().ok
    first, second = controller.elements_cache[first.id], controller.elements_cache[second.id]
    assert (first.x1, first.y1, first.x2, first.y2) == (10, 10, 40, 40)
    assert (second.x1, second.y1, second.x2, second.y2) == (60, 60, 80, 80)
    assert first.geometry_revision == 0
    assert second.geometry_revision == 0

    assert undo_service.redo().ok
    first, second = controller.elements_cache[first.id], controller.elements_cache[second.id]
    assert (first.x1, first.y1, first.x2, first.y2) == (20, 20, 50, 50)
    assert (second.x1, second.y1, second.x2, second.y2) == (70, 70, 90, 90)


def test_move_unselected_frame_collapses_previous_set_and_moves_only_that_frame():
    controller, _view, first, _feature = _make_controller()
    from screen_selector.selector.application.undo.project_undo_service import ProjectUndoService
    controller.main_window_logic.project_undo_service = ProjectUndoService(project_generation=0)
    second = _add_element(controller, "2", (50, 10, 80, 40))
    target = _add_element(controller, "3", (90, 90, 120, 120))
    controller.set_selection_set(
        element_ids=[first.id, second.id],
        reason="test_group_move",
    )
    controller.mode = InteractionMode.MOVE

    controller.handle_mouse_press(
        _mouse_press(95, 95, modifiers=Qt.KeyboardModifier.NoModifier)
    )

    assert controller.selection_set == ()
    assert controller.selection_subject == SelectionSubject.element(target.id)
    assert tuple(controller._selection_translation.elements) == (target.id,)

    controller.handle_mouse_move(_mouse_drag_move(105, 105))
    controller.handle_mouse_release(_mouse_release(105, 105))

    assert (first.x1, first.y1, first.x2, first.y2) == (10, 10, 40, 40)
    assert (second.x1, second.y1, second.x2, second.y2) == (50, 10, 80, 40)
    assert (target.x1, target.y1, target.x2, target.y2) == (100, 100, 130, 130)
    assert target.geometry_revision == 1
    assert controller._geometry_edit_manager.session is None


def test_group_move_is_blocked_atomically_when_one_selected_frame_is_locked():
    controller, _view, first, _feature = _make_controller()
    second = _add_element(controller, "2", (50, 10, 80, 40))
    controller.set_selection_set(
        element_ids=[first.id, second.id],
        reason="test_group_move",
    )
    controller.locked_canvas_objects.add(
        (SelectionSubject.element(second.id).kind, second.id)
    )
    controller.mode = InteractionMode.MOVE

    controller.handle_mouse_press(
        _mouse_press(15, 15, modifiers=Qt.KeyboardModifier.NoModifier)
    )
    controller.handle_mouse_move(_mouse_drag_move(25, 25))
    controller.handle_mouse_release(_mouse_release(25, 25))

    assert controller._selection_translation is None
    assert (first.x1, first.y1, first.x2, first.y2) == (10, 10, 40, 40)
    assert (second.x1, second.y1, second.x2, second.y2) == (50, 10, 80, 40)
    assert controller.selection_set == (
        SelectionSubject.element(first.id),
        SelectionSubject.element(second.id),
    )


def test_canvas_object_marquee_previews_then_commits_selection_set_once():
    controller, view, element, feature = _make_controller()
    element.properties["geometry_source_revision"] = "persisted-image-sha256"
    emitted = []
    controller.selection_set_changed.connect(emitted.append)

    controller.handle_mouse_press(
        _mouse_press(0, 0, modifiers=Qt.KeyboardModifier.NoModifier)
    )
    controller.handle_mouse_move(_mouse_drag_move(70, 70))

    assert emitted == []
    assert view.object_marquee_overlay["enabled"] is True
    assert "mode" not in view.object_marquee_overlay
    assert view.object_marquee_overlay["count"] == 1
    assert view.object_marquee_overlay["element_count"] == 1
    assert view.object_marquee_overlay["feature_count"] == 0
    assert view.object_marquee_overlay["source_count"] == 2
    assert view.object_marquee_overlay["candidate_count"] == 2
    assert view.object_marquee_overlay["exact_count"] == 2
    marquee_samples = tuple(
        sample
        for sample in controller.render_metrics.samples
        if sample.stage == "object_marquee_preview"
    )
    assert marquee_samples[-1].item_count == 2
    assert marquee_samples[-1].candidate_count == 2
    assert marquee_samples[-1].evaluated_count == 2

    controller.handle_mouse_release(_mouse_release(70, 70))
    _APP.processEvents()

    assert emitted == [{"element_ids": [element.id], "feature_ids": []}]
    assert controller.selection_set == (SelectionSubject.element(element.id),)
    assert view.object_marquee_overlay == {}


def test_canvas_marquee_excludes_partially_intersected_objects():
    controller, view, element, feature = _make_controller()

    controller.handle_mouse_press(
        _mouse_press(90, 90, modifiers=Qt.KeyboardModifier.NoModifier)
    )
    controller.handle_mouse_move(_mouse_drag_move(30, 30))

    assert view.object_marquee_overlay["count"] == 1

    controller.handle_mouse_release(_mouse_release(30, 30))

    assert controller.selection_set == (SelectionSubject.feature(feature.id),)


def test_canvas_marquee_rejects_stale_context_before_selection_commit():
    controller, view, _element, _feature = _make_controller()

    controller.handle_mouse_press(
        _mouse_press(0, 0, modifiers=Qt.KeyboardModifier.NoModifier)
    )
    controller.handle_mouse_move(_mouse_drag_move(90, 90))
    assert view.object_marquee_overlay["count"] == 2

    controller._context_revision += 1
    controller.handle_mouse_release(_mouse_release(90, 90))

    assert controller.selection_set == ()
    assert view.object_marquee_overlay == {}
    assert "отменено" in controller.main_window_logic.status_messages[-1]


@pytest.mark.parametrize("in_set", (True, False))
def test_canvas_marquee_add_preserves_mixed_selection_order(in_set):
    controller, _view, element, feature = _make_controller()
    if in_set:
        controller.set_selection_set(subjects=[SelectionSubject.feature(feature.id)], reason="test")
    else:  # selected by a plain click
        controller.set_selection_subject(SelectionSubject.feature(feature.id))

    controller.handle_mouse_press(
        _mouse_press(0, 0, modifiers=Qt.KeyboardModifier.ShiftModifier)
    )
    controller.handle_mouse_move(_mouse_drag_move(50, 50))
    controller.handle_mouse_release(_mouse_release(50, 50))

    assert controller.selection_set == (
        SelectionSubject.feature(feature.id),
        SelectionSubject.element(element.id),
    )


def test_canvas_marquee_excludes_hidden_but_allows_locked_inspection():
    controller, _view, element, feature = _make_controller()
    controller.hidden_element_ids.add(element.id)
    controller.locked_canvas_objects.add(
        (SelectionSubject.feature(feature.id).kind, feature.id)
    )

    controller.handle_mouse_press(
        _mouse_press(0, 0, modifiers=Qt.KeyboardModifier.NoModifier)
    )
    controller.handle_mouse_move(_mouse_drag_move(90, 90))
    controller.handle_mouse_release(_mouse_release(90, 90))

    assert controller.selection_set == (SelectionSubject.feature(feature.id),)


def test_canvas_marquee_escape_cancels_preview_without_commit():
    controller, view, element, feature = _make_controller()
    previous = (SelectionSubject.feature(feature.id), SelectionSubject.element(element.id))
    controller.set_selection_set(subjects=previous, anchor=previous[0], reason="test")
    emitted = []
    controller.selection_set_changed.connect(emitted.append)
    controller.handle_mouse_press(
        _mouse_press(0, 0, modifiers=Qt.KeyboardModifier.NoModifier)
    )
    controller.handle_mouse_move(_mouse_drag_move(90, 90))
    event = QKeyEvent(
        QEvent.Type.KeyPress,
        Qt.Key.Key_Escape,
        Qt.KeyboardModifier.NoModifier,
    )

    assert controller.handle_object_marquee_key_event(event)
    assert controller.selection_set == previous
    assert controller.selection_set_anchor == previous[0]
    assert emitted == []
    assert view.object_marquee_overlay == {}


def test_selection_set_lock_is_one_mixed_kind_undo_command():
    controller, _view, element, feature = _make_controller()
    service = ProjectUndoService(project_generation=0)
    controller.main_window_logic.project_undo_service = service
    controller.set_selection_set(
        element_ids=[element.id],
        feature_ids=[feature.id],
        reason="test",
    )

    assert controller.set_selection_set_locked(True)
    assert controller.locked_canvas_objects == {
        (SelectionSubject.element(element.id).kind, element.id),
        (SelectionSubject.feature(feature.id).kind, feature.id),
    }
    assert service.stack.count() == 1

    assert service.undo().ok
    assert controller.locked_canvas_objects == set()
    assert controller.selection_set == (
        SelectionSubject.element(element.id),
        SelectionSubject.feature(feature.id),
    )


def test_selection_set_visibility_is_one_undo_and_selection_stays_transient():
    controller, _view, element, feature = _make_controller()
    service = ProjectUndoService(project_generation=0)
    controller.main_window_logic.project_undo_service = service
    controller.set_selection_set(
        element_ids=[element.id],
        feature_ids=[feature.id],
        reason="test",
    )

    assert controller.set_selection_set_visibility(False)
    assert controller.hidden_element_ids == {element.id}
    assert controller.hidden_feature_ids == {feature.id}
    assert controller.selection_set == ()
    assert service.stack.count() == 1

    assert service.undo().ok
    assert controller.hidden_element_ids == set()
    assert controller.hidden_feature_ids == set()
    assert controller.selection_set == ()


def test_mixed_selection_set_delete_is_one_atomic_undo_command():
    controller, _view, element, feature = _make_controller()
    service = ProjectUndoService(project_generation=0)
    controller.main_window_logic.project_undo_service = service
    controller.set_selection_set(
        element_ids=[element.id],
        feature_ids=[feature.id],
        reason="test",
    )

    assert controller.delete_selection_set()
    assert element.id not in controller.elements_cache
    assert feature.id not in controller.features_cache
    assert controller.selection_set == ()
    assert service.stack.count() == 1

    assert service.undo().ok
    assert element.id in controller.elements_cache
    assert feature.id in controller.features_cache
    assert controller.selection_set == ()


def test_mixed_selection_set_delete_rolls_back_every_subject_on_failure(monkeypatch):
    controller, _view, element, feature = _make_controller()
    service = ProjectUndoService(project_generation=0)
    controller.main_window_logic.project_undo_service = service
    controller.set_selection_set(
        element_ids=[element.id],
        feature_ids=[feature.id],
        reason="test",
    )
    monkeypatch.setattr(
        controller,
        "_remove_element_without_history",
        lambda _element_id: (_ for _ in ()).throw(RuntimeError("injected failure")),
    )

    with pytest.raises(RuntimeError, match="injected failure"):
        controller.delete_selection_set()

    assert element.id in controller.elements_cache
    assert feature.id in controller.features_cache
    assert controller.selection_set == (
        SelectionSubject.element(element.id),
        SelectionSubject.feature(feature.id),
    )
    assert service.stack.count() == 0


def test_selection_set_delete_preflight_rejects_locked_subject_without_mutation():
    controller, _view, element, feature = _make_controller()
    service = ProjectUndoService(project_generation=0)
    controller.main_window_logic.project_undo_service = service
    controller.set_selection_set(
        element_ids=[element.id],
        feature_ids=[feature.id],
        reason="test",
    )
    controller.locked_canvas_objects.add(
        (SelectionSubject.feature(feature.id).kind, feature.id)
    )

    state = controller.selection_set_action_state()

    assert state["delete_conflict_count"] == 1
    assert not controller.delete_selection_set()
    assert element.id in controller.elements_cache
    assert feature.id in controller.features_cache
    assert service.stack.count() == 0


def test_element_selection_set_parent_is_one_atomic_undo_command():
    controller, _view, first, _feature = _make_controller()
    second = ScreenElement(45, 10, 55, 20, id="2", uuid_val="u2")
    parent = ScreenElement(0, 0, 100, 100, id="3", uuid_val="u3", name="Parent")
    controller.graph_manager.add_element(second)
    controller.graph_manager.add_element(parent)
    service = ProjectUndoService(project_generation=0)
    controller.main_window_logic.project_undo_service = service
    controller.set_selection_set(
        element_ids=[first.id, second.id],
        reason="test",
    )

    assert (parent.id, "Parent [3]") in controller.selection_set_parent_candidates()
    assert controller.set_selection_set_parent(parent.id)
    assert controller.elements_cache[first.id].parent_id == parent.id
    assert controller.elements_cache[second.id].parent_id == parent.id
    assert set(controller.elements_cache[parent.id].children_ids) == {
        first.id,
        second.id,
    }
    assert service.stack.count() == 1

    assert service.undo().ok
    assert controller.elements_cache[first.id].parent_id is None
    assert controller.elements_cache[second.id].parent_id is None
    assert controller.elements_cache[parent.id].children_ids == []


def test_selection_set_parent_preflight_rejects_cycle():
    controller, _view, parent, _feature = _make_controller()
    child = ScreenElement(
        15,
        15,
        25,
        25,
        id="2",
        uuid_val="u2",
        parent_id=parent.id,
    )
    controller.graph_manager.add_element(child)
    parent.children_ids = [child.id]
    controller.set_selection_set(element_ids=[parent.id], reason="test")

    assert child.id not in {
        parent_id for parent_id, _label in controller.selection_set_parent_candidates()
    }
    assert not controller.set_selection_set_parent(child.id)
    assert controller.elements_cache[parent.id].parent_id is None


def test_mixed_selection_set_creates_structural_area_as_one_undo_command():
    controller, _view, element, feature = _make_controller()
    service = ProjectUndoService(project_generation=0)
    controller.main_window_logic.project_undo_service = service
    controller.set_selection_set(
        element_ids=[element.id],
        feature_ids=[feature.id],
        reason="test",
    )

    area = controller.create_structural_area_from_selection_set(padding=4)

    assert area is not None
    assert area.properties["semantic_role"] == "structural_container"
    assert controller.elements_cache[element.id].parent_id == area.id
    assert controller.features_cache[feature.id].owner_element_id == area.id
    assert controller.selection_set == ()
    assert service.stack.count() == 1

    assert service.undo().ok
    assert area.id not in controller.elements_cache
    assert controller.elements_cache[element.id].parent_id is None
    assert controller.features_cache[feature.id].owner_element_id == ""


def test_structural_area_creation_rolls_back_partial_attach_failure(monkeypatch):
    controller, _view, element, feature = _make_controller()
    service = ProjectUndoService(project_generation=0)
    controller.main_window_logic.project_undo_service = service
    controller.set_selection_set(
        element_ids=[element.id],
        feature_ids=[feature.id],
        reason="test",
    )
    original_attach = controller.selection_area_service.attach_to_area

    def attach_or_fail(*, subject_kind, **kwargs):
        if subject_kind == "feature":
            return False
        return original_attach(subject_kind=subject_kind, **kwargs)

    monkeypatch.setattr(
        controller.selection_area_service,
        "attach_to_area",
        attach_or_fail,
    )

    with pytest.raises(RuntimeError, match="Failed to attach feature"):
        controller.create_structural_area_from_selection_set(padding=4)

    assert set(controller.elements_cache) == {element.id}
    assert controller.elements_cache[element.id].parent_id is None
    assert controller.features_cache[feature.id].owner_element_id == ""
    assert controller.selection_set == (
        SelectionSubject.element(element.id),
        SelectionSubject.feature(feature.id),
    )
    assert service.stack.count() == 0


def test_mixed_selection_set_mutation_requires_project_gateway():
    controller, _view, element, feature = _make_controller()
    controller.set_selection_set(
        element_ids=[element.id],
        feature_ids=[feature.id],
        reason="test",
    )

    assert not controller.set_selection_set_locked(True)
    assert not controller.set_selection_set_visibility(False)
    assert controller.locked_canvas_objects == set()
    assert controller.hidden_element_ids == set()
    assert controller.hidden_feature_ids == set()


def test_canvas_resize_mode_updates_cursor_on_hover():
    controller, view, element, _feature = _make_controller()
    controller.mode = InteractionMode.RESIZE
    controller.set_selection_subject(SelectionSubject.element(element.id))

    controller.handle_mouse_move(_mouse_move(25, 6))
    _APP.processEvents()

    assert view.cursor().shape() == Qt.CursorShape.SizeVerCursor


def test_canvas_right_click_routes_to_element_menu_in_pixel_mode():
    controller, _view, element, _feature = _make_controller()
    controller.mode = InteractionMode.PICK_PIXEL
    element_menu_calls = []
    controller.subject_menu = SimpleNamespace(
        show_menu=lambda key, selected, pos: element_menu_calls.append((key, selected))
    )

    controller.handle_mouse_press(_right_mouse_press(15, 15))

    assert element_menu_calls == [(element.id, [element.id])]
    assert controller.graph_manager.get_element_by_id(element.id) is element
    assert controller.selection_subject == SelectionSubject.element(element.id)


def test_canvas_right_click_uses_unified_menu_for_regular_image_in_pixel_mode():
    controller, _view, element, _feature = _make_controller()
    element.element_type = "image"
    controller.mode = InteractionMode.PICK_PIXEL
    controller.feature_controller.show_context_menu = lambda _event, _pos: False
    controller.element_controller.show_context_menu = (
        lambda _event, _pos, _mode: False
    )
    menu_calls = []
    controller.subject_menu = SimpleNamespace(show_menu=lambda element_id, selected_ids, pos: menu_calls.append((element_id, tuple(selected_ids), pos)))

    controller.handle_mouse_press(_right_mouse_press(15, 15))

    assert len(menu_calls) == 1
    assert menu_calls[0][0] == element.id
    assert menu_calls[0][1] == (element.id,)
    assert controller.selection_subject == SelectionSubject.element(element.id)


def test_canvas_selection_area_uses_unified_menu_without_capture_actions():
    controller, _view, element, _feature = _make_controller()
    mark_as_selection_area(element)
    controller.mode = InteractionMode.PICK_PIXEL
    menu_calls = []
    controller.subject_menu = SimpleNamespace(show_menu=lambda element_id, selected_ids, pos: menu_calls.append((element_id, tuple(selected_ids), pos)))

    controller.handle_mouse_press(_right_mouse_press(15, 15))

    assert len(menu_calls) == 1
    assert menu_calls[0][0] == element.id
    assert menu_calls[0][1] == (element.id,)
    assert controller.selection_subject == SelectionSubject.element(element.id)


def test_canvas_right_click_prefers_feature_menu_in_pixel_mode():
    controller, _view, _element, feature = _make_controller()
    controller.mode = InteractionMode.PICK_PIXEL
    feature_menu_calls = []
    controller.subject_menu = SimpleNamespace(
        show_menu=lambda key, selected, pos: feature_menu_calls.append((key, selected))
    )

    controller.handle_mouse_press(_right_mouse_press(65, 65))

    assert feature_menu_calls == [(feature.id, [feature.id])]
    assert controller.features_map[feature.id] is feature


def test_canvas_right_click_selects_edge_before_edge_menu():
    controller, _view, element, feature = _make_controller()
    edge_id = "edge-1"
    controller.set_selection_subject(SelectionSubject.element(element.id))
    controller.edges_map[edge_id] = Edge(
        id=edge_id,
        source=EdgeEndpoint.element(element.id),
        target=EdgeEndpoint.feature(feature.id),
        edge_type=EdgeType.ASSOCIATION,
    )
    edge_menu_calls = []

    class _EdgeRenderer:
        @staticmethod
        def get_marker_at_pos(_pos, *, scale_factor):
            return {"type": "mid", "edge_id": edge_id}

        @staticmethod
        def get_edge_at_pos(_pos, _width):
            return None

    controller.view.edge_renderer = _EdgeRenderer()
    controller.edge_controller.show_edge_context_menu = (
        lambda eid, _pos: edge_menu_calls.append(eid)
    )

    controller.handle_mouse_press(_right_mouse_press(15, 15))

    assert edge_menu_calls == [edge_id]
    assert controller.selection_subject == SelectionSubject.edge(edge_id)


def test_canvas_right_click_on_empty_image_opens_markup_tool_palette():
    controller, view, _element, _feature = _make_controller()
    view.set_base_pixmap(QPixmap(100, 100))
    palette_calls = []

    class _ToolsPanel:
        @staticmethod
        def show_canvas_tool_palette(global_pos, *, parent=None):
            palette_calls.append((global_pos, parent))

    controller.main_window_logic.tools_panel = _ToolsPanel()
    controller.handle_mouse_press(_right_mouse_press(90, 90))

    assert len(palette_calls) == 1
    assert palette_calls[0][0] == QPointF(90, 90)
    assert palette_calls[0][1] is view


def test_canvas_tool_palette_stays_hidden_outside_image_and_over_objects():
    controller, view, _element, _feature = _make_controller()
    view.set_base_pixmap(QPixmap(100, 100))
    palette_calls = []

    class _ToolsPanel:
        @staticmethod
        def show_canvas_tool_palette(global_pos, *, parent=None):
            palette_calls.append((global_pos, parent))

    controller.main_window_logic.tools_panel = _ToolsPanel()
    controller.feature_controller.show_context_menu = lambda *_args: False
    controller.element_controller.show_context_menu = lambda *_args: False

    controller.handle_mouse_press(_right_mouse_press(120, 90))
    controller.handle_mouse_press(_right_mouse_press(15, 15))

    assert palette_calls == []


def test_context_menu_popup_is_non_blocking_and_self_deleting():
    calls = []

    class _Menu:
        def setAttribute(self, attribute, enabled):
            calls.append(("attribute", attribute, enabled))

        def popup(self, position):
            calls.append(("popup", position))

    position = QPointF(20, 30)
    popup_context_menu(_Menu(), position)

    assert calls[0] == (
        "attribute",
        Qt.WidgetAttribute.WA_DeleteOnClose,
        True,
    )
    assert calls[1] == ("popup", position.toPoint())


def test_context_menu_popup_keeps_qmenu_alive_until_hidden():
    callbacks = []

    class _Signal:
        @staticmethod
        def connect(callback):
            callbacks.append(callback)

    class _Parent:
        pass

    class _Menu:
        aboutToHide = _Signal()

        def __init__(self, parent):
            self._parent = parent

        def parent(self):
            return self._parent

        def setAttribute(self, _attribute, _enabled):
            return None

        def popup(self, _position):
            return None

    parent = _Parent()
    menu = _Menu(parent)

    popup_context_menu(menu, QPointF(20, 30))

    assert parent._active_context_menus == [menu]
    callbacks[0]()
    assert parent._active_context_menus == []
