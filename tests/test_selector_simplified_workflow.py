from types import SimpleNamespace

import pytest
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QComboBox, QDockWidget, QLineEdit, QMainWindow, QScrollArea, QTabWidget, QWidget

from screen_selector.selector.application.authoring.cv_state import CanvasCVLifecycle, CanvasCVState
from screen_selector.selector.application.creation_tools import CreationIntent, learning_handoff_properties_for_creation_mode
from screen_selector.selector.domain.selection_subject import SelectionSubject
from screen_selector.selector.ui.shell.simplified_workflow import SimplifiedWorkflow
from screen_selector.shared.enums import InteractionMode
from screen_selector.cv.panel.constants import MODE_KEY_ROLE, get_current_algo_mode_key, UI_MODE_SINGLE_METHOD


@pytest.fixture
def workflow(qtbot):
    owner = QMainWindow()
    qtbot.addWidget(owner)
    calls = []
    values = {"general.simplified_mode": False}
    owner.settings_manager = SimpleNamespace(get_setting=lambda key, **_kwargs: values[key])
    owner.canvas_controller = SimpleNamespace(
        mode=InteractionMode.SELECT, image_source=None,
        selection_subject=SelectionSubject.none(), elements_cache={},
    )
    owner.capture_tabs = QTabWidget()
    owner.screen_capture_widget = QWidget()
    owner.cv_panel_scroll = QScrollArea()
    panel = QWidget()
    preview = QWidget(panel)
    panel.preview = preview
    panel.preview_popup_button = QWidget(panel)
    preview.show_large_preview = lambda: calls.append(("popup", preview))
    panel.current_selection_context_token = lambda: SimpleNamespace(
        element_id=owner.canvas_controller.selection_subject.id, stable_key="current"
    )
    owner.cv_panel_widget = panel
    owner.cv_panel_scroll.setWidget(panel)
    owner.cv_panel_scroll.ensureWidgetVisible = lambda target: calls.append(("preview", target))
    owner.capture_tabs.addTab(owner.screen_capture_widget, "capture")
    owner.capture_tabs.addTab(owner.cv_panel_scroll, "processing")
    owner.capture_dock = QDockWidget(owner)
    owner.capture_dock.setWidget(owner.capture_tabs)
    owner.addDockWidget(Qt.DockWidgetArea.BottomDockWidgetArea, owner.capture_dock)
    owner.tools_panel = SimpleNamespace(
        select_creation_intent=lambda intent: calls.append(("intent", intent)) or True,
        select_creation_shape=lambda shape: calls.append(("shape", shape)) or True,
    )
    states = {}
    owner.deferred_cv_binding = SimpleNamespace(
        state_for=lambda key: states.get(key), run=lambda key: calls.append(("run", key)),
    )
    widget = SimplifiedWorkflow(owner)
    owner.setCentralWidget(widget)
    owner.resize(420, 220)
    owner.show()
    return widget, owner, values, calls, states


def select(owner, key):
    owner.canvas_controller.elements_cache[key] = SimpleNamespace(id=key, properties={}, element_type="generic")
    owner.canvas_controller.selection_subject = SelectionSubject.element(key)


def test_next_action_uses_source_creation_configuration_and_result_owners(workflow, qtbot):
    widget, owner, values, calls, states = workflow
    assert not widget.refresh()
    values["general.simplified_mode"] = True
    assert widget.refresh()
    qtbot.mouseClick(widget.next_button, Qt.MouseButton.LeftButton)
    assert owner.capture_tabs.currentWidget() is owner.screen_capture_widget
    owner.canvas_controller.image_source = object()
    widget.refresh()
    qtbot.mouseClick(widget.next_button, Qt.MouseButton.LeftButton)
    assert calls == [("intent", CreationIntent.ELEMENT), ("shape", "rect")]
    select(owner, "roi")
    widget.refresh()
    assert owner.capture_tabs.currentWidget() is owner.cv_panel_scroll
    assert widget.next_button.text() == "Выбрать обработку"
    states["roi"] = CanvasCVState("roi", "current")
    widget.refresh()
    qtbot.mouseClick(widget.next_button, Qt.MouseButton.LeftButton)
    assert calls[-1] == ("run", "roi")
    states["roi"] = CanvasCVState("roi", "current", CanvasCVLifecycle.READY)
    widget.refresh()
    assert "Предпросмотр" in widget.route.toolTip()
    qtbot.mouseClick(widget.next_button, Qt.MouseButton.LeftButton)
    assert calls[-1] == ("popup", owner.cv_panel_widget.preview)
    states["roi"] = CanvasCVState("roi", "current", CanvasCVLifecycle.READY, result_saved=True)
    widget.refresh()
    assert "Результат сохранён" in widget.route.toolTip()
    widget.resize(320, widget.height())
    assert "Источник → Область → Обработка → Результат" in widget.route.toolTip()


def test_automatic_navigation_preserves_focus_and_restores_only_its_tab(workflow):
    widget, owner, values, _calls, _states = workflow
    values["general.simplified_mode"] = True
    owner.canvas_controller.image_source = object()
    widget.refresh()
    focus = QLineEdit(widget)
    focus.show()
    focus.setFocus()
    select(owner, "first")
    widget.refresh()
    assert owner.capture_tabs.currentWidget() is owner.cv_panel_scroll
    assert owner.focusWidget() is focus
    values["general.simplified_mode"] = False
    assert not widget.refresh()
    assert owner.capture_tabs.currentWidget() is owner.screen_capture_widget

    values["general.simplified_mode"] = True
    widget.refresh()
    select(owner, "second")
    widget.refresh()
    owner.capture_tabs.setCurrentWidget(owner.screen_capture_widget)
    owner.capture_tabs.setCurrentWidget(owner.cv_panel_scroll)
    values["general.simplified_mode"] = False
    widget.refresh()
    assert owner.capture_tabs.currentWidget() is owner.cv_panel_scroll


def test_stale_or_other_roi_completion_never_reveals_result_or_steals_view(workflow):
    widget, owner, values, _calls, states = workflow
    values["general.simplified_mode"] = True
    owner.canvas_controller.image_source = object()
    select(owner, "current-roi")
    widget.refresh()
    states["old-roi"] = CanvasCVState("old-roi", "old", CanvasCVLifecycle.READY, result_saved=True)
    widget.refresh()
    assert owner.capture_tabs.currentWidget() is owner.screen_capture_widget
    states["current-roi"] = CanvasCVState("current-roi", "old", CanvasCVLifecycle.READY, result_saved=True)
    widget.refresh()
    assert widget.next_button.text() == "Выбрать обработку"
    assert "сохранён" not in widget.route.toolTip()
    assert owner.capture_tabs.currentWidget() is owner.screen_capture_widget
    states["current-roi"] = CanvasCVState("current-roi", "current", CanvasCVLifecycle.STALE, result_saved=True)
    widget.refresh()
    assert widget.next_button.text() == "Рассчитать область"
    assert "сохранён" not in widget.route.toolTip()


def test_feature_and_container_targets_do_not_automatically_open_processing(workflow):
    widget, owner, values, _calls, _states = workflow
    values["general.simplified_mode"] = True
    owner.canvas_controller.image_source = object()
    widget.refresh()
    owner.canvas_controller.selection_subject = SelectionSubject.feature("feature")
    widget.refresh()
    select(owner, "container")
    owner.canvas_controller.elements_cache["container"].properties = {"entity_kind": "selection_area"}
    widget.refresh()
    select(owner, "dataset-roi")
    owner.canvas_controller.elements_cache["dataset-roi"].properties = learning_handoff_properties_for_creation_mode(InteractionMode.CREATE_DATASET_AREA)
    widget.refresh()
    assert owner.capture_tabs.currentWidget() is owner.screen_capture_widget


def test_quick_processing_choice_uses_existing_selector_and_omits_unavailable_methods(workflow, qtbot):
    widget, owner, values, calls, _states = workflow
    panel = owner.cv_panel_widget
    panel.mode_box = QComboBox(panel)
    for text, key in (("off", "no_processing"), ("single", UI_MODE_SINGLE_METHOD)):
        panel.mode_box.addItem(text)
        panel.mode_box.setItemData(panel.mode_box.count() - 1, key, MODE_KEY_ROLE)
    panel.single_method_box = QComboBox(panel)
    panel.single_method_box.addItem("Translated display name")
    panel.single_method_box.setItemData(0, "Edges", MODE_KEY_ROLE)
    panel._on_mode_changed = lambda: calls.append(("mode", get_current_algo_mode_key(panel)))
    custom_parameters = {"threshold1": 37, "threshold2": 91}
    panel.custom_parameters = custom_parameters
    values["general.simplified_mode"] = True
    owner.canvas_controller.image_source = object()
    select(owner, "roi")
    widget.refresh()
    assert widget.route.toolTip().startswith("Сейчас: Обработка")
    qtbot.mouseClick(widget.next_button, Qt.MouseButton.LeftButton)
    actions = widget.quick_menu.actions()
    assert [action.data() for action in actions] == ["Edges"]
    assert actions[0].text() == "Найти границы"
    actions[0].trigger()
    widget.quick_menu.close()
    assert calls == [("mode", "Edges")]
    assert panel.mode_box.currentData(MODE_KEY_ROLE) == UI_MODE_SINGLE_METHOD
    assert panel.custom_parameters is custom_parameters
    assert custom_parameters == {"threshold1": 37, "threshold2": 91}


@pytest.mark.parametrize("opt_out", ("configure", "tabs"))
def test_saved_current_result_preserves_settings_scroll_and_manual_navigation(workflow, qtbot, opt_out):
    widget, owner, values, calls, states = workflow
    values["general.simplified_mode"] = True
    owner.canvas_controller.image_source = object()
    widget.refresh()
    select(owner, "roi")
    widget.refresh()
    states["other-roi"] = CanvasCVState("other-roi", "old", CanvasCVLifecycle.READY, result_saved=True, result={"run_id": "late"})
    widget.refresh()
    assert calls == []
    states["roi"] = CanvasCVState("roi", "old", CanvasCVLifecycle.READY, result_saved=True, result={"run_id": "stale"})
    widget.refresh()
    assert calls == []
    states["roi"] = CanvasCVState("roi", "current", CanvasCVLifecycle.READY, result_saved=True, result={"run_id": "run-1"})
    widget.refresh()
    widget.refresh()
    assert calls == []
    if opt_out == "configure":
        owner.cv_panel_widget.algo_group = QWidget(owner.cv_panel_widget)
        qtbot.mouseClick(widget.configure_button, Qt.MouseButton.LeftButton)
        assert calls[-1] == ("preview", owner.cv_panel_widget.algo_group)
    else:
        owner.capture_tabs.setCurrentWidget(owner.screen_capture_widget)
        owner.canvas_controller.mode = InteractionMode.CREATE_FEATURE_REGION
        widget.refresh()
        owner.canvas_controller.mode = InteractionMode.SELECT
        widget.refresh()
        assert owner.capture_tabs.currentWidget() is owner.screen_capture_widget
        owner.capture_tabs.setCurrentWidget(owner.cv_panel_scroll)
    count = len(calls)
    states["roi"] = CanvasCVState("roi", "current", CanvasCVLifecycle.READY, result_saved=True, result={"run_id": "run-2"})
    widget.refresh()
    assert len(calls) == count


def test_saved_result_does_not_resize_dock_or_open_popup_automatically(workflow, monkeypatch):
    widget, owner, values, calls, states = workflow
    def unexpected_resize(*args):
        raise AssertionError("Saved result must preserve the user's dock layout")
    monkeypatch.setattr(owner, "resizeDocks", unexpected_resize)
    values["general.simplified_mode"] = True
    owner.canvas_controller.image_source = object()
    widget.refresh()
    select(owner, "roi")
    widget.refresh()
    states["roi"] = CanvasCVState("roi", "current", CanvasCVLifecycle.READY,
                                 result_saved=True, result={"run_id": "ready"})
    widget.refresh()
    assert calls == []
    values["general.simplified_mode"] = False
    widget.refresh()
