from copy import deepcopy
from time import monotonic

import pytest
from PySide6.QtCore import QCoreApplication, QPoint, Qt, QTimer, QTranslator
from PySide6.QtGui import QCursor
from PySide6.QtWidgets import QAbstractItemView, QApplication, QComboBox, QLineEdit, QMessageBox, QTabBar, QVBoxLayout

from screen_selector.cv.methods.core.params_editor import MethodParamsEditor
from screen_selector.cv.panel.constants import (
    MODE_KEY_ROLE, UI_MODE_SINGLE_METHOD, UI_MODE_PIPELINE_LINEAR,
    UI_MODE_PIPELINE_GRAPH, get_current_algo_ui_mode, populate_algo_mode_box,
    populate_single_method_box, set_current_algo_ui_mode,
)
from screen_selector.cv.panel.method_catalog import available_single_method_entries
from screen_selector.cv.panel.method_picker import MethodPicker
from screen_selector.cv.panel.method_selection import MethodSelectionController
from screen_selector.cv.panel.method_replacement import MethodReplacementDialog
from screen_selector.cv.panel.settings_access import CONFIRM_METHOD_REPLACEMENT_KEY
from screen_selector.cv.pipeline.method_graph_ui.catalog import build_graph_node
from screen_selector.cv.pipeline.method_graph_ui.models import new_graph_edge, serialize_graph_spec
from screen_selector.cv.pipeline.method_graph_ui.workspace import CVMethodFlowWorkspace
from screen_selector.cv.pipeline.models import PipelineSpec, new_step, serialize_pipeline_spec
from test_cv_draft_relationship import _WorkspacePanel


@pytest.fixture
def panel(qtbot):
    panel = _WorkspacePanel()
    qtbot.addWidget(panel)
    panel.mode_box = QComboBox(panel)
    populate_algo_mode_box(panel, panel.mode_box)
    panel.mode_box.hide()
    panel.single_method_box = MethodPicker(panel)
    populate_single_method_box(panel, panel.single_method_box,
                               method_entries=available_single_method_entries(panel))
    panel.method_params_editor = MethodParamsEditor(panel, panel, include_auto_tune=False)
    panel.pipeline_editor = CVMethodFlowWorkspace(panel)
    panel.processing_view_tabs = QTabBar(panel)
    panel.processing_view_tabs.addTab("Chain")
    panel.processing_view_tabs.addTab("Graph")
    panel.other_field = QLineEdit(panel)
    layout = QVBoxLayout(panel)
    layout.addWidget(panel.single_method_box)
    layout.addWidget(panel.processing_view_tabs)
    layout.addWidget(panel.other_field)
    layout.addWidget(panel.method_params_editor)
    layout.addWidget(panel.pipeline_editor)

    def mode_changed(*_):
        mode = get_current_algo_ui_mode(panel)
        single = mode == UI_MODE_SINGLE_METHOD
        panel.method_params_editor.setVisible(single)
        panel.pipeline_editor.setVisible(mode in (UI_MODE_PIPELINE_LINEAR, UI_MODE_PIPELINE_GRAPH))
        panel.pipeline_editor.linear_group.setVisible(mode == UI_MODE_PIPELINE_LINEAR)
        panel.pipeline_editor.graph_group.setVisible(mode == UI_MODE_PIPELINE_GRAPH)
        if single:
            panel.method_params_editor.set_mode(str(panel.single_method_box.currentData(MODE_KEY_ROLE)))
        elif mode in (UI_MODE_PIPELINE_LINEAR, UI_MODE_PIPELINE_GRAPH):
            panel.pipeline_editor.select_runtime_mode(mode)
        if hasattr(panel, "method_selection"):
            panel.method_selection.sync()

    panel._on_mode_changed = mode_changed
    panel.mode_box.currentIndexChanged.connect(mode_changed)
    panel.single_method_box.currentIndexChanged.connect(mode_changed)
    panel.method_selection = MethodSelectionController(panel)
    panel.resize(1100, 900)
    mode_changed()
    panel.show()
    panel.activateWindow()
    unanswered_dialogs = []
    active_dialog = None
    opened_at = 0.0

    def close_unanswered_dialog():
        nonlocal active_dialog, opened_at
        dialog = QApplication.activeModalWidget()
        if dialog is not active_dialog:
            active_dialog, opened_at = dialog, monotonic()
        if isinstance(dialog, QMessageBox) and monotonic() - opened_at > 5:
            unanswered_dialogs.append(dialog.windowTitle())
            dialog.reject()

    watchdog = QTimer(panel)
    watchdog.timeout.connect(close_unanswered_dialog)
    watchdog.start(50)
    yield panel
    watchdog.stop()
    panel.single_method_box.hidePopup()
    panel.pipeline_editor.close()
    panel.close()
    assert not unanswered_dialogs, f"Unanswered test dialogs were closed automatically: {unanswered_dialogs}"


def _open_picker(qtbot, panel):
    picker = panel.single_method_box
    if not picker.view().isVisible():
        qtbot.mouseClick(picker, Qt.MouseButton.LeftButton)
    qtbot.waitUntil(picker.view().isVisible)
    return picker


def _click_method(qtbot, panel, key="Edges", *, add=False):
    picker = _open_picker(qtbot, panel)
    row = picker.findData(key, MODE_KEY_ROLE)
    assert row >= 0
    index = picker.model().index(row, 0)
    picker.view().doItemsLayout()
    picker.view().scrollTo(index, QAbstractItemView.ScrollHint.PositionAtCenter)
    rect = picker.view().visualRect(index)
    point = picker.itemDelegate().add_rect(rect).center() if add else QPoint(rect.left() + 20, rect.center().y())
    assert picker.view().indexAt(point) == index
    assert picker.view().viewport().rect().contains(point), (point, picker.view().viewport().rect(), picker.view().verticalScrollBar().value(), picker.view().verticalScrollBar().maximum())
    qtbot.mouseClick(picker.view().viewport(), Qt.MouseButton.LeftButton, pos=point)


def test_single_selection_and_repeated_add_preserve_params_and_popup(panel, qtbot):
    _click_method(qtbot, panel)
    assert get_current_algo_ui_mode(panel) == UI_MODE_SINGLE_METHOD
    assert not panel.single_method_box.view().isVisible()
    panel.method_params_editor.update_params({"threshold1": 37, "threshold2": 91})
    _click_method(qtbot, panel, add=True)
    spec = panel.pipeline_editor.get_spec()
    assert get_current_algo_ui_mode(panel) == UI_MODE_PIPELINE_LINEAR
    assert len(spec.steps) == 2
    assert spec.steps[0].params["threshold1"] == 37
    assert spec.steps[0].params["threshold2"] == 91
    assert panel.single_method_box.view().isVisible()
    _click_method(qtbot, panel, add=True)
    assert len(panel.pipeline_editor.get_spec().steps) == 3
    assert panel.single_method_box.view().isVisible()
    # With no selected block, a normal choice starts single processing.
    panel.pipeline_editor.linear_editor.steps_list.clearSelection()
    _click_method(qtbot, panel)
    assert get_current_algo_ui_mode(panel) == UI_MODE_SINGLE_METHOD
    assert panel.method_params_editor.get_params()["threshold1"] == 37


def test_add_after_active_card_then_append_after_focus_moves(panel, qtbot):
    _click_method(qtbot, panel)
    _click_method(qtbot, panel, add=True)
    _click_method(qtbot, panel, add=True)
    panel.single_method_box.hidePopup()
    editor = panel.pipeline_editor.linear_editor
    before = [step.id for step in editor.get_spec().steps]
    card = editor.step_presentation_widget(before[0])
    qtbot.mouseClick(card, Qt.MouseButton.LeftButton, pos=QPoint(5, 5))
    _click_method(qtbot, panel, add=True)
    after = [step.id for step in editor.get_spec().steps]
    assert after[0] == before[0]
    assert after[2:] == before[1:]
    _click_method(qtbot, panel, add=True)
    repeated = [step.id for step in editor.get_spec().steps]
    assert repeated[:2] == after[:2]
    assert repeated[3:] == after[2:]
    panel.single_method_box.hidePopup()
    qtbot.mouseClick(panel.other_field, Qt.MouseButton.LeftButton)
    _click_method(qtbot, panel, add=True)
    assert [step.id for step in editor.get_spec().steps][:-1] == repeated


def test_popup_closes_when_pointer_leaves_and_supports_keyboard_add(panel, qtbot):
    if QApplication.platformName() != "offscreen":
        pytest.skip("moves the system cursor")
    _click_method(qtbot, panel)
    picker = _open_picker(qtbot, panel)
    row = picker.findData("Edges", MODE_KEY_ROLE)
    index = picker.model().index(row, 0)
    picker.view().setCurrentIndex(index)
    qtbot.keyClick(picker.view(), Qt.Key.Key_Plus)
    assert len(panel.pipeline_editor.get_spec().steps) == 2
    assert picker.view().isVisible()
    qtbot.mouseMove(picker.view().viewport(), picker.view().visualRect(index).center())
    popup = picker.view().window()
    outside = popup.frameGeometry().bottomRight() + QPoint(50, 50)
    QCursor.setPos(outside)
    qtbot.mouseMove(picker.view().viewport(), picker.view().viewport().mapFromGlobal(outside))
    qtbot.waitUntil(lambda: not picker.view().isVisible())


def _click_tab(qtbot, panel, index):
    qtbot.mouseClick(panel.processing_view_tabs, Qt.MouseButton.LeftButton,
                     pos=panel.processing_view_tabs.tabRect(index).center())


def test_graph_tabs_preserve_edits_and_lock_non_linear_graph(panel, qtbot):
    _click_method(qtbot, panel)
    _click_method(qtbot, panel, add=True)
    panel.single_method_box.hidePopup()
    ids = [step.id for step in panel.pipeline_editor.get_spec().steps]
    _click_tab(qtbot, panel, 1)
    assert get_current_algo_ui_mode(panel) == UI_MODE_PIPELINE_GRAPH
    host = panel.pipeline_editor.graph_host

    def edit_graph(graph):
        node = next(node for node in graph.nodes if node.id == ids[0])
        node.params["threshold1"] = 61
        node.position = (410.0, 280.0)

    host.mutate_graph_spec(edit_graph)
    authored_graph = serialize_graph_spec(host.get_graph_spec())
    assert panel.processing_view_tabs.isTabEnabled(0)
    _click_tab(qtbot, panel, 0)
    assert get_current_algo_ui_mode(panel) == UI_MODE_PIPELINE_LINEAR
    assert panel.pipeline_editor.get_spec().steps[0].params["threshold1"] == 61
    assert [step.id for step in panel.pipeline_editor.get_spec().steps] == ids
    _click_tab(qtbot, panel, 1)
    assert serialize_graph_spec(host.get_graph_spec()) == authored_graph
    host.mutate_graph_spec(lambda graph: graph.nodes.append(build_graph_node("canny", node_id="unconnected")))
    assert not panel.processing_view_tabs.isTabEnabled(0)
    assert panel.processing_view_tabs.currentIndex() == 1
    host.mutate_graph_spec(lambda graph: setattr(graph, "nodes", [node for node in graph.nodes if node.id != "unconnected"]))
    assert panel.processing_view_tabs.isTabEnabled(0)
    _click_tab(qtbot, panel, 0)
    assert get_current_algo_ui_mode(panel) == UI_MODE_PIPELINE_LINEAR
    # A later linear edit updates the graph while preserving authored layout.
    panel.pipeline_editor.linear_editor._on_step_param_changed(ids[0], "threshold1", 62)
    preserved = next(node for node in host.get_graph_spec().nodes if node.id == ids[0])
    assert preserved.position == (410.0, 280.0)
    assert preserved.params["threshold1"] == 62


def test_deleting_to_single_keeps_remaining_parameters(panel, qtbot):
    _click_method(qtbot, panel)
    panel.method_params_editor.update_params({"threshold1": 39})
    _click_method(qtbot, panel, add=True)
    panel.single_method_box.hidePopup()
    editor = panel.pipeline_editor.linear_editor
    editor.steps_list.setCurrentRow(1)
    editor.steps_list.setFocus()
    qtbot.keyClick(editor.steps_list, Qt.Key.Key_Delete)
    assert get_current_algo_ui_mode(panel) == UI_MODE_SINGLE_METHOD
    assert panel.method_params_editor.get_params()["threshold1"] == 39


@pytest.mark.parametrize("step_type, parameter, value", [
    ("canny", "threshold1", 63),
    ("python_code", "timeout_seconds", 7),
])
def test_reviewed_single_step_chain_keeps_its_execution_mode(panel, step_type, parameter, value):
    from ai_agent.adapters.cv import _apply_pipeline_editor_transition

    workspace = panel.pipeline_editor
    set_current_algo_ui_mode(panel, UI_MODE_PIPELINE_LINEAR)
    assert get_current_algo_ui_mode(panel) == UI_MODE_PIPELINE_LINEAR
    draft = PipelineSpec(steps=[new_step(step_type)])
    _apply_pipeline_editor_transition(
        workspace, draft, panel=panel,
        previous_payload=serialize_pipeline_spec(workspace.get_spec()),
        silent=False, mutation_operation="cv.create_pipeline_draft",
    )
    assert get_current_algo_ui_mode(panel) == UI_MODE_PIPELINE_LINEAR
    assert workspace.get_spec().steps[0].id == draft.steps[0].id
    assert not panel._restoring_selection_analysis_state

    published = deepcopy(workspace.get_spec())
    published.steps[0].params[parameter] = value
    _apply_pipeline_editor_transition(
        workspace, published, panel=panel,
        previous_payload=serialize_pipeline_spec(workspace.get_spec()),
        silent=False,
    )
    assert get_current_algo_ui_mode(panel) == UI_MODE_PIPELINE_LINEAR
    assert workspace.get_spec().steps[0].params[parameter] == value
    assert panel.pipeline_editor.isVisible()
    assert not panel.method_params_editor.isVisible()


@pytest.mark.parametrize("initial_mode", [UI_MODE_PIPELINE_GRAPH, UI_MODE_SINGLE_METHOD, "no_processing"])
def test_new_reviewed_chain_becomes_assignment_target(panel, initial_mode):
    from ai_agent.adapters.cv import _apply_pipeline_editor_transition

    workspace = panel.pipeline_editor
    workspace.start_method_chain(PipelineSpec(steps=[new_step("canny")]))
    set_current_algo_ui_mode(panel, UI_MODE_PIPELINE_GRAPH)
    workspace.graph_host.mutate_graph_spec(
        lambda graph: next(n for n in graph.nodes if n.node_type == "canny").params.update(threshold1=91))
    prior_graph = serialize_graph_spec(workspace.get_graph_spec())
    set_current_algo_ui_mode(panel, initial_mode)
    draft = PipelineSpec(steps=[new_step("hsv_mask")])
    _apply_pipeline_editor_transition(
        workspace, draft, panel=panel,
        previous_payload=serialize_pipeline_spec(workspace.get_spec()),
        silent=False, mutation_operation="cv.create_pipeline_draft")

    assert get_current_algo_ui_mode(panel) == UI_MODE_PIPELINE_LINEAR
    assert workspace.get_runtime_mode_key() == UI_MODE_PIPELINE_LINEAR
    assert [s.type for s in workspace.get_spec().steps] == ["hsv_mask"]
    assert workspace.get_spec().spec_id == draft.spec_id
    assert serialize_graph_spec(workspace.get_graph_spec()) == prior_graph
    assert panel.processing_view_tabs.currentIndex() == 0
    assert not panel._restoring_selection_analysis_state


def test_new_reviewed_graph_becomes_assignment_target(panel):
    from ai_agent.adapters.cv import _apply_graph_editor_transition
    from screen_selector.cv.pipeline.method_graph_ui.adapters import pipeline_spec_to_graph_spec

    workspace = panel.pipeline_editor
    workspace.start_method_chain(PipelineSpec(steps=[new_step("canny")]))
    set_current_algo_ui_mode(panel, UI_MODE_PIPELINE_LINEAR)
    prior_chain = serialize_pipeline_spec(workspace.get_spec())
    graph = pipeline_spec_to_graph_spec(PipelineSpec(steps=[new_step("hsv_mask")]))
    _apply_graph_editor_transition(
        workspace, graph, previous_payload=serialize_graph_spec(workspace.get_graph_spec()),
        mutation_operation="cv.create_graph_draft")

    assert get_current_algo_ui_mode(panel) == UI_MODE_PIPELINE_GRAPH
    assert workspace.get_runtime_mode_key() == UI_MODE_PIPELINE_GRAPH
    assert workspace.get_graph_spec().spec_id == graph.spec_id
    assert serialize_pipeline_spec(workspace.get_spec()) == prior_chain
    assert panel.processing_view_tabs.currentIndex() == 1


def test_graph_tab_can_start_from_single_and_no_processing_remains_available(panel, qtbot):
    _click_method(qtbot, panel)
    panel.method_params_editor.update_params({"threshold1": 47})
    _click_tab(qtbot, panel, 1)
    assert get_current_algo_ui_mode(panel) == UI_MODE_PIPELINE_GRAPH
    node = next(node for node in panel.pipeline_editor.get_graph_spec().nodes if node.node_type == "canny")
    assert node.params["threshold1"] == 47
    _click_tab(qtbot, panel, 0)
    assert get_current_algo_ui_mode(panel) == UI_MODE_SINGLE_METHOD
    _click_method(qtbot, panel, "no_processing")
    assert get_current_algo_ui_mode(panel) == "no_processing"


def test_branched_graph_unlocks_linear_tab_after_simplification(panel, qtbot):
    from cv_fixtures.pipeline_graph_corpus import _branched_merge_case

    _click_method(qtbot, panel)
    _click_tab(qtbot, panel, 1)
    host = panel.pipeline_editor.graph_host
    host.import_graph_spec(_branched_merge_case().graph_spec)
    assert not panel.processing_view_tabs.isTabEnabled(0)
    _click_tab(qtbot, panel, 0)
    assert get_current_algo_ui_mode(panel) == UI_MODE_PIPELINE_GRAPH

    def simplify(graph):
        removed = {"gamma-b", "merge"}
        graph.nodes = [node for node in graph.nodes if node.id not in removed]
        graph.edges = [edge for edge in graph.edges if edge.source_node_id not in removed and edge.target_node_id not in removed]
        graph.edges.append(new_graph_edge("gamma-a", "image", "result", "image"))
        graph.edges.append(new_graph_edge("gamma-a", "preview", "result", "preview"))

    host.mutate_graph_spec(simplify)
    assert panel.processing_view_tabs.isTabEnabled(0)
    _click_tab(qtbot, panel, 0)
    assert get_current_algo_ui_mode(panel) != UI_MODE_PIPELINE_GRAPH
    assert [step.type for step in panel.pipeline_editor.get_spec().steps] == ["preprocess_gamma"]


def test_picker_translation_and_unsupported_add_preserve_draft(panel, qtbot):
    _click_method(qtbot, panel, "Depth")
    assert not panel.processing_view_tabs.isTabEnabled(1)
    before = panel.pipeline_editor.get_spec()
    _click_method(qtbot, panel, "Depth", add=True)
    assert get_current_algo_ui_mode(panel) == UI_MODE_SINGLE_METHOD
    assert panel.pipeline_editor.get_spec() == before
    assert panel.single_method_box.view().isVisible()
    qtbot.keyClick(panel.single_method_box.view(), Qt.Key.Key_Escape)
    assert not panel.single_method_box.view().isVisible()

    class Translator(QTranslator):
        def translate(self, context, text, disambiguation=None, n=-1):
            return {"Цепочка": "Chain", "Граф": "Graph",
                    "Выбрать операцию или добавить шаг": "Choose operation or add step"}.get(text, "")

    translator = Translator()
    QCoreApplication.installTranslator(translator)
    try:
        panel.method_selection.retranslate_ui()
        assert panel.processing_view_tabs.tabText(0) == "Chain"
        assert panel.single_method_box.accessibleName() == "Choose operation or add step"
        assert panel.pipeline_editor.get_spec() == before
    finally:
        QCoreApplication.removeTranslator(translator)


def test_disabled_step_survives_graph_parameter_edit_and_return(panel, qtbot):
    _click_method(qtbot, panel)
    _click_method(qtbot, panel, add=True)
    panel.single_method_box.hidePopup()
    editor = panel.pipeline_editor.linear_editor
    first = editor.get_spec().steps[0].id
    editor._on_step_enabled_changed(first, False)
    _click_tab(qtbot, panel, 1)
    host = panel.pipeline_editor.graph_host

    def change_disabled(graph):
        next(node for node in graph.nodes if node.id == first).params["threshold1"] = 64

    host.mutate_graph_spec(change_disabled)
    assert panel.processing_view_tabs.isTabEnabled(0)
    _click_tab(qtbot, panel, 0)
    assert editor.get_spec().steps[0].enabled is False
    assert editor.get_spec().steps[0].params["threshold1"] == 64


def _chain_for_replacement(panel, qtbot):
    _click_method(qtbot, panel)
    _click_method(qtbot, panel, add=True)
    panel.single_method_box.hidePopup()
    return panel.pipeline_editor.linear_editor


def _choose_with_confirmation(panel, qtbot, key="Contours", *, accept=True, dont_ask=False, inspect=None, keyboard=False):
    picker = _open_picker(qtbot, panel)
    seen = []
    answered = []

    def respond():
        dialog = QApplication.activeModalWidget()
        if dialog is None:
            return
        if dialog in answered:
            return
        answered.append(dialog)
        if not isinstance(dialog, MethodReplacementDialog):
            dialog.reject()
            pytest.fail("Unexpected modal dialog during method selection")
        try:
            seen.append(dialog.text())
            dialog.dont_ask.setChecked(dont_ask)
            if inspect is not None:
                inspect(dialog)
        finally:
            (dialog.replace_button if accept else dialog.cancel_button).click()

    timer = QTimer(panel)
    timer.timeout.connect(respond)
    timer.start(0)
    try:
        if keyboard:
            picker.view().setCurrentIndex(picker.model().index(picker.findData(key, MODE_KEY_ROLE), 0))
            qtbot.keyClick(picker.view(), Qt.Key.Key_Return)
        else:
            _click_method(qtbot, panel, key)
    finally:
        timer.stop()
        timer.deleteLater()
    assert len(seen) == 1
    return seen[0]


@pytest.mark.parametrize("keyboard", [False, True])
def test_cancel_replacement_keeps_block_selection_settings_and_mode(panel, qtbot, keyboard):
    editor = _chain_for_replacement(panel, qtbot)
    before = editor.get_spec()
    selected = editor._get_selected_step().id
    picker_index = panel.single_method_box.currentIndex()
    published = []
    panel.single_method_box.currentIndexChanged.connect(published.append)
    _choose_with_confirmation(panel, qtbot, accept=False, dont_ask=True, keyboard=keyboard)
    assert editor.get_spec() == before
    assert editor._get_selected_step().id == selected
    assert get_current_algo_ui_mode(panel) == UI_MODE_PIPELINE_LINEAR
    assert panel.single_method_box.currentIndex() == picker_index
    assert published == []
    assert CONFIRM_METHOD_REPLACEMENT_KEY not in panel.mw.settings_manager.values


def test_replacement_keeps_slot_and_other_steps_and_remembers_confirmation(panel, qtbot, monkeypatch):
    from screen_selector.cv.methods.core.registry import get_method

    editor = _chain_for_replacement(panel, qtbot)
    selected = editor._get_selected_step().id
    editor._on_step_param_changed(selected, "threshold1", 73)
    editor._on_step_enabled_changed(selected, False)
    editor._select_step_id(selected)
    before = editor.get_spec()
    _choose_with_confirmation(panel, qtbot, dont_ask=True)
    after = editor.get_spec()
    assert after.spec_id == before.spec_id
    assert [step.id for step in after.steps] == [step.id for step in before.steps]
    assert after.steps[0] == before.steps[0]
    assert after.steps[1].type == get_method("Contours").step_type
    assert after.steps[1].enabled is False
    assert after.steps[1].params["threshold1"] == get_method("Contours").get_default_params(panel)["threshold1"]
    assert editor._get_selected_step().id == selected
    assert get_current_algo_ui_mode(panel) == UI_MODE_PIPELINE_LINEAR
    assert panel.mw.settings_manager.values[CONFIRM_METHOD_REPLACEMENT_KEY] is False

    def unexpected_dialog(_dialog):
        pytest.fail("Confirmation preference was ignored")

    monkeypatch.setattr(MethodReplacementDialog, "exec", unexpected_dialog)
    _click_method(qtbot, panel, "Edges")
    assert editor.get_spec().steps[1].type == "canny"
    assert len(editor.get_spec().steps) == 2
    _click_method(qtbot, panel, "Contours", add=True)
    assert len(editor.get_spec().steps) == 3
    assert panel.single_method_box.view().isVisible()


def test_replacement_rejects_draft_changed_during_confirmation(panel, qtbot, monkeypatch):
    editor = _chain_for_replacement(panel, qtbot)
    selected = editor._get_selected_step().id
    warnings = []
    monkeypatch.setattr("screen_selector.cv.panel.method_selection.notifications.warning",
                        lambda *args: warnings.append(args))

    def edit_while_open(_dialog):
        editor._on_step_param_changed(selected, "threshold1", 73)

    _choose_with_confirmation(panel, qtbot, dont_ask=True, inspect=edit_while_open)
    assert warnings
    target = next(step for step in editor.get_spec().steps if step.id == selected)
    assert target.type == "canny"
    assert target.params["threshold1"] == 73
    assert CONFIRM_METHOD_REPLACEMENT_KEY not in panel.mw.settings_manager.values


def test_graph_replacement_preserves_compatible_links_and_warns_about_removed_links(panel, qtbot):
    from cv_fixtures.pipeline_graph_corpus import _branched_merge_case

    _click_method(qtbot, panel)
    _click_tab(qtbot, panel, 1)
    host = panel.pipeline_editor.graph_host
    host.import_graph_spec(_branched_merge_case().graph_spec)
    host.graph_view.select_node("gamma-a")
    before = host.get_graph_spec()
    original = next(node for node in before.nodes if node.id == "gamma-a")
    _choose_with_confirmation(panel, qtbot, "Edges")
    after = host.get_graph_spec()
    replaced = next(node for node in after.nodes if node.id == original.id)
    assert replaced.node_type == "canny"
    assert replaced.position == original.position
    assert after.spec_id == before.spec_id
    assert after.edges == before.edges
    assert host.graph_view.get_selected_node_id() == original.id
    assert get_current_algo_ui_mode(panel) == UI_MODE_PIPELINE_GRAPH
    assert not panel.processing_view_tabs.isTabEnabled(0)

    def check_warning(dialog):
        assert dialog._removed_links > 0
        assert str(dialog._removed_links) in dialog.informativeText()

    _choose_with_confirmation(panel, qtbot, "Contours", inspect=check_warning)
    updated = host.get_graph_spec()
    replaced = next(node for node in updated.nodes if node.id == original.id)
    assert len(updated.edges) < len(after.edges)
    assert all(edge.source_node_id != replaced.id or edge.source_port_key in {port.key for port in replaced.outputs}
               for edge in updated.edges)
