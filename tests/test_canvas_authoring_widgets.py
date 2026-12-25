from ui_common import notifications

from types import SimpleNamespace

from PySide6.QtCore import QPointF, Qt
from PySide6.QtGui import QImage, QPainter
from PySide6.QtWidgets import QMainWindow

from screen_selector.selector.domain.dataset_relations import (
    DATASET_BINDING_FORMAT,
    dataset_model_properties,
)
from screen_selector.selector.domain.models import EdgeEndpoint, EdgeType
from screen_selector.selector.ui.canvas.dataset_nodes import project_dataset_nodes
from screen_selector.selector.ui.canvas.rendering.edge_layout import (EdgeLayoutEngine)
from screen_selector.selector.ui.canvas.rendering.element_renderer_view import (ElementRendererView)
from screen_selector.selector.ui.canvas.rendering.edge_renderer_view import (EdgeRendererView)
from screen_selector.selector.ui.canvas.workspace.authoring_status_bar import (
    CanvasAuthoringStatusBar,
    HeaderMessages,
)
from screen_selector.selector.ui.shell.main_window_setup import _show_canvas_command_issue
from screen_selector.selector.ui.canvas.interaction.visibility import (set_filter)
from screen_selector.shared.enums import InteractionMode
from test_selector_canvas_selection_area_multi_selection import (
    _make_controller,
    _add_element,
    _mouse_press,
)


class _Window(QMainWindow):
    """Its messages stand in the header, as in the Selector."""

    def statusBar(self):
        if not hasattr(self, "_messages"):
            self._messages = HeaderMessages(self)
        return self._messages


def test_dataset_link_keeps_visible_selectable_node_without_any_frame(qtbot):
    canvas, view, frame, _feature = _make_controller()
    qtbot.addWidget(view)
    canvas.set_object_display_mode("all")
    parent = _add_element(canvas, "2", (80, 20, 120, 60))
    frame.properties["learning_dataset"] = {
        "format": DATASET_BINDING_FORMAT,
        "dataset_id": "dataset-a",
        "task_ref": "detection.axis_aligned_boxes.v1",
        "name": "Buttons",
    }
    service = canvas._relation_service()
    source, target = EdgeEndpoint.element(parent.id), EdgeEndpoint.element(frame.id)
    edge = service.create_edge(
        source,
        target,
        edge_type=EdgeType.DATASET_MODEL,
        properties=dataset_model_properties(source, target, canvas.elements_cache),
    )
    assert edge is not None and edge.target.kind == "dataset_model"
    canvas.graph_manager.remove_element(frame.id)
    assert edge in canvas.visible_edges_list()
    projected = project_dataset_nodes([edge], canvas.visible_elements_map(), {})
    node = projected["dataset:dataset-a"]
    assert not node.properties["canvas_dataset_anchor"]
    renderer = ElementRendererView()
    image = QImage(480, 200, QImage.Format.Format_ARGB32)
    image.fill(Qt.GlobalColor.white)
    painter = QPainter(image)
    renderer.draw_elements(painter, projected)
    painter.end()
    assert renderer.dataset_node_at(QPointF(node.x1 + 4, node.y1 + 4)) == edge.id
    layout = EdgeLayoutEngine().compute(
        [edge], projected, {}, EdgeRendererView().style, 1.0
    )
    assert edge.id in layout.edge_paths


def test_outline_plain_click_cannot_fall_back_to_filled_hit_test(qtbot):
    canvas, view, frame, _feature = _make_controller()
    qtbot.addWidget(view)
    canvas.select_region_outlines = True
    canvas.mode = InteractionMode.SELECT
    canvas.handle_mouse_press(_mouse_press(25, 25, Qt.KeyboardModifier.NoModifier))
    assert canvas.selection_subject.id != frame.id
    assert canvas.object_marquee_active


def test_filters_and_intent_bar_do_not_change_user_focus(qtbot):
    canvas, view, frame, feature = _make_controller()
    canvas.set_object_display_mode("all")
    window = _Window()
    qtbot.addWidget(window)
    window.canvas_controller = canvas
    window.setCentralWidget(view)
    bar = CanvasAuthoringStatusBar(window)
    window.addToolBar(bar)
    window.resize(540, 280)
    window.show()
    view.setFocus()
    previous = window.focusWidget()
    canvas.mode = InteractionMode.CREATE
    bar.refresh()
    assert bar.label.toolTip()
    assert window.focusWidget() is previous
    set_filter(canvas, role="feature")
    assert frame.id not in canvas.visible_elements_map()
    assert feature.id in canvas.visible_features_map()
    set_filter(canvas, role="")
    assert frame.id in canvas.visible_elements_map()


def test_authoring_bar_explains_empty_source_selection_and_creation(qtbot):
    from screen_selector.selector.domain.selection_subject import SelectionSubject
    from screen_selector.selector.application.mode_status_hints import mode_status_message

    canvas, view, _frame, _feature = _make_controller()
    window = _Window()
    qtbot.addWidget(window)
    window.canvas_controller = canvas
    window.setCentralWidget(view)
    bar = CanvasAuthoringStatusBar(window)
    window.addToolBar(bar)
    canvas.set_selection_subject(SelectionSubject.none())
    canvas.mode = InteractionMode.SELECT
    canvas.image_source = None
    bar.refresh()
    assert "Откройте изображение" in bar.label.toolTip()
    canvas.image_source = object()
    bar.refresh()
    assert "Создать" in bar.label.toolTip()
    canvas.mode = InteractionMode.CREATE
    bar.refresh()
    assert bar.label.toolTip().startswith(mode_status_message("create"))


def test_authoring_bar_prioritizes_receipt_warning_over_long_gesture(qtbot, monkeypatch):
    from screen_selector.selector.domain.selection_subject import SelectionSubject

    canvas, view, frame, _feature = _make_controller()
    window = _Window()
    qtbot.addWidget(window)
    window.canvas_controller = canvas
    window.setCentralWidget(view)
    bar = CanvasAuthoringStatusBar(window)
    window.addToolBar(bar)
    canvas.set_selection_subject(SelectionSubject.element(frame.id))
    canvas.mode = InteractionMode.CREATE
    monkeypatch.setattr(
        canvas.frame_status.receipts,
        "get",
        lambda subject: SimpleNamespace(state="frame_changed"),
    )
    window.resize(320, 240)
    window.show()
    bar.refresh()
    assert bar.label.toolTip().startswith("Рамка изменена · разметка не обновлена")
    assert bar.label.text().startswith("Рамка")


def test_canvas_command_issue_stays_in_work_context_until_dismissed(qtbot):
    canvas, view, _frame, _feature = _make_controller()
    window = _Window()
    qtbot.addWidget(window)
    window.canvas_controller = canvas
    window.setCentralWidget(view)
    bar = CanvasAuthoringStatusBar(window)
    window.canvas_authoring_status = bar
    window.addToolBar(bar)
    window.resize(1536, 320)
    window.show()
    qtbot.waitUntil(lambda: bar.label.width() >= bar.label.minimumWidth())
    # The status takes the free width of its row and shows the whole hint
    # there; the commands after it stay at the right edge.
    assert bar.label.sizeHint().width() <= (
        bar.label.fontMetrics().averageCharWidth() * bar.label.MAX_HINT_CHARS
    )
    qtbot.waitUntil(lambda: bar.label.text() == bar.label.toolTip())
    assert bar.label.width() > bar.width() // 2
    assert not bar.dismiss_issue_action.isVisible()
    assert bar.label.geometry().right() < bar.cv_button.geometry().left()
    _show_canvas_command_issue(
        window, SimpleNamespace(code="source_missing", message="Выберите источник")
    )
    qtbot.waitUntil(lambda: bar.dismiss_issue_button.isVisible())
    assert bar.dismiss_issue_action.isVisible()
    assert bar.messages.geometry().right() < bar.dismiss_issue_button.geometry().left()
    assert bar.dismiss_issue_button.geometry().right() < bar.cv_button.geometry().left()
    assert bar.dismiss_issue_button.isVisible()
    assert bar.label.toolTip().startswith("⚠ Выберите источник")
    assert window.statusBar().currentMessage() == "Выберите источник"
    bar.refresh()
    assert bar.label.toolTip().startswith("⚠ Выберите источник")
    bar.dismiss_issue_button.click()
    assert not bar.dismiss_issue_action.isVisible()
    qtbot.waitUntil(lambda: not bar.dismiss_issue_button.isVisible())
    assert not bar.dismiss_issue_button.isVisible()
    assert bar.label.geometry().right() < bar.cv_button.geometry().left()
    assert not bar.label.toolTip().startswith("⚠ Выберите источник")
    assert not window.statusBar().currentMessage()


def test_create_and_repoint_dataset_link_before_first_sample(qtbot, monkeypatch):
    from screen_selector.selector.ui.canvas import dataset_relation_actions as actions
    from screen_selector.selector.ui.dataset_area_relation_warning import (
        relation_for_dataset_choice,
        DatasetRelationChoice,
    )
    from screen_selector.selector.domain.selection_subject import SelectionSubject

    canvas, view, frame, _feature = _make_controller()
    qtbot.addWidget(view)
    canvas.main_window_logic.canvas_controller = canvas
    from screen_selector.selector.application.undo.project_undo_service import (
        ProjectUndoService,
    )

    canvas.main_window_logic.project_undo_service = ProjectUndoService(
        project_generation=0
    )
    canvas.main_window_logic.learning_workspace = SimpleNamespace(
        _dataset_choices=(
            SimpleNamespace(
                draft_id="dataset-a",
                name="Buttons",
                task_ref="detection.axis_aligned_boxes.v1",
            ),
            SimpleNamespace(
                draft_id="dataset-b",
                name="Icons",
                task_ref="detection.axis_aligned_boxes.v1",
            ),
        )
    )
    monkeypatch.setattr(
        actions.QInputDialog, "getItem", lambda *args: (args[3][0], True)
    )
    assert actions.create_dataset_relation(canvas, SelectionSubject.element(frame.id))
    edge = next(iter(canvas.graph_manager.edge_objects.values()))
    assert edge.target == EdgeEndpoint.dataset_model("dataset-a")
    endpoint = EdgeEndpoint.dataset_model("dataset-b")
    edge_type, properties = relation_for_dataset_choice(
        DatasetRelationChoice.IMAGE,
        edge.source,
        endpoint,
        edge.edge_type,
        canvas.elements_cache,
        edge.properties,
        dataset_bindings=actions.dataset_bindings(canvas.main_window_logic),
    )
    updated = canvas._relation_service().repoint_edge_endpoint(
        edge.id, "target", endpoint, edge_type=edge_type, properties=properties
    )
    assert updated.target == endpoint
    assert (
        updated.properties["dataset_model"]["endpoints"]["target"]["dataset_id"]
        == "dataset-b"
    )
    assert "learning_dataset" not in frame.properties


def test_source_and_cv_tooltip_uses_extractable_translation(qtbot):
    canvas, view, frame, _feature = _make_controller()
    qtbot.addWidget(view)
    view.elements_to_draw = canvas.elements_cache
    view.authoring_annotations = {
        frame.id: {"foreign": True, "cv_label": "Ready", "saved": True, "applied": True}
    }
    tooltip = view._tooltip_presenter._authoring_tooltip_at(view, QPointF(25, 25))
    assert "CV" in tooltip and "Ready" in tooltip


def test_source_navigation_checks_image_content_before_switch(
    qtbot, tmp_path, monkeypatch
):
    from screen_selector.selector.ui.canvas.adapters import (source_navigation as navigation)
    from screen_selector.selector.domain.image_source import CanvasImageSource
    from screen_selector.selector.domain.image_coordinates import CanvasImageContext

    canvas, view, frame, _feature = _make_controller()
    qtbot.addWidget(view)
    expected = QImage(100, 100, QImage.Format.Format_RGBA8888)
    expected.fill(Qt.GlobalColor.white)
    current = expected.copy()
    current.fill(Qt.GlobalColor.black)
    digest = canvas.data_manager.build_capture_context(base_image=expected)[
        "source_image_hash"
    ]
    path = tmp_path / "source.png"
    assert expected.save(str(path))
    canvas.set_image_source(
        CanvasImageSource(image=current, context=CanvasImageContext())
    )
    frame.properties.update(
        geometry_source_revision=digest,
        geometry_source_sha256=digest,
        geometry_source_ref=str(path),
    )
    assert navigation.open_object_source(canvas, frame)
    assert canvas.image_source.context.source_image_sha256 == digest
    canvas.set_image_source(
        CanvasImageSource(image=current, context=CanvasImageContext())
    )
    assert current.save(str(path))
    notices = []
    monkeypatch.setattr(
        notifications, "warning", lambda *args: notices.append(args)
    )
    assert not navigation.open_object_source(canvas, frame)
    assert notices and canvas.image_source.context.source_image_sha256 != digest


def test_logical_dataset_inspector_distinguishes_model_delivery_states(monkeypatch):
    from screen_selector.selector.ui.info_panel.dataset_model_status import (
        dataset_model_status,
    )
    from training_experiments import dataset_model_resolution

    owner = SimpleNamespace(learning_workspace=None)
    binding = {"dataset_id": "a", "task_ref": "detection.axis_aligned_boxes.v1"}
    labels = set()
    for state in (
        "awaiting_training",
        "no_matching_active_model",
        "model_not_enabled",
        "model_selected",
    ):
        monkeypatch.setattr(
            dataset_model_resolution,
            "resolve_dataset_model",
            lambda **kwargs: {"status": state, "model_id": "m-1"},
        )
        labels.add(dataset_model_status(owner, binding))
    assert len(labels) == 4


def test_authoring_bar_retranslates_without_changing_focus_or_selection(qtbot):
    from pathlib import Path
    from PySide6.QtCore import QTranslator
    from PySide6.QtWidgets import QApplication
    from screen_selector.selector.domain.selection_subject import SelectionSubject

    canvas, view, frame, _feature = _make_controller()
    window = _Window()
    qtbot.addWidget(window)
    window.canvas_controller = canvas
    window.setCentralWidget(view)
    bar = CanvasAuthoringStatusBar(window)
    window.addToolBar(bar)
    canvas.set_selection_subject(SelectionSubject.element(frame.id))
    window.show()
    view.setFocus()
    original_focus = window.focusWidget()
    application = QApplication.instance()
    for locale, expected in (("en_US", "CV computations"), ("zh_CN", "CV 计算"), ("ru_RU", "Расчёты CV")):
        translator = QTranslator()
        assert translator.load(str(Path(__file__).parents[1] / "i18n" / f"{locale}_auto.qm"))
        application.installTranslator(translator)
        try:
            qtbot.waitUntil(lambda: bar.cv_button.text() == expected)
            assert window.focusWidget() is original_focus
            assert canvas.selection_subject == SelectionSubject.element(frame.id)
        finally:
            application.removeTranslator(translator)
