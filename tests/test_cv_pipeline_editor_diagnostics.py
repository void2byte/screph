from types import SimpleNamespace

import pytest
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QLineEdit, QMenu, QWidget

from screen_selector.cv.pipeline.models import PipelineSpec, StepSpec
from screen_selector.cv.pipeline.persistence import PipelineArtifactHealth
from screen_selector.cv.pipeline.ui import editor_widget as editor_module
from screen_selector.cv.pipeline.ui.editor_widget import PipelineEditor
from screen_selector.cv.pipeline.method_graph_ui.workspace import CVMethodFlowWorkspace
from screen_selector.cv.pipeline.ui import editor_auto_tune
from screen_selector.cv.app_mode import AppMode


@pytest.mark.parametrize("health", [PipelineArtifactHealth.CURRENT, PipelineArtifactHealth.MISSING])
def test_initial_empty_draft_stays_empty_without_implicit_preset(monkeypatch, health):
    spec = PipelineSpec()
    state = SimpleNamespace(spec=spec, artifact_health=health)
    calls = []
    monkeypatch.setattr(editor_module, "load_pipeline_spec_with_report", lambda _panel: state)
    monkeypatch.setattr(editor_module.editor_presets, "reload_presets", lambda _editor: None)
    editor = SimpleNamespace(
        _panel=None,
        _load_pipeline_settings=lambda: None,
        import_spec=lambda _spec, **_kwargs: calls.append("import"),
        hydrate_spec=lambda _spec, **_kwargs: calls.append("hydrate"),
        _persist_pipeline_spec=lambda: calls.append("persist"),
        _update_presets_group_title=lambda: None,
    )

    PipelineEditor._load_initial(editor)

    assert spec.steps == []
    assert calls == ["hydrate"]


@pytest.fixture
def linear_editor(qtbot, monkeypatch):
    monkeypatch.setattr(PipelineEditor, "_load_initial", lambda _self: None)
    monkeypatch.setattr(PipelineEditor, "_schedule_pipeline_save", lambda _self: None)
    panel = QWidget()
    qtbot.addWidget(panel)
    editor = PipelineEditor(panel)
    qtbot.addWidget(editor)
    editor.hydrate_spec(PipelineSpec(steps=[
        StepSpec(id="first", type="canny", params={}),
        StepSpec(id="second", type="invert_mask", params={}),
    ]))
    editor.resize(800, 600)
    panel.resize(800, 600)
    panel.show()
    panel.activateWindow()
    editor.show()
    return editor


def test_delete_all_steps_stays_empty_on_mode_switch_and_reset(linear_editor, qtbot):
    editor = linear_editor
    assert not hasattr(editor, "remove_btn")
    editor.steps_list.setCurrentRow(0)
    editor.steps_list.setFocus()
    qtbot.waitUntil(editor.steps_list.hasFocus)
    qtbot.keyClick(editor.steps_list, Qt.Key.Key_Delete)
    assert [step.id for step in editor.get_spec().steps] == ["second"]
    qtbot.keyClick(editor.steps_list, Qt.Key.Key_Delete)
    assert editor.get_spec().steps == []
    workspace = SimpleNamespace(
        _quarantined_graph_artifact=None, variant_scope=None,
        _update_runtime_labels=lambda: None,
        _persist_method_flow_state=lambda: SimpleNamespace(durable=False))
    workspace._set_runtime_mode = lambda mode, **kwargs: CVMethodFlowWorkspace._set_runtime_mode(workspace, mode, **kwargs)
    for mode in ("pipeline_graph", "pipeline_linear", "pipeline_linear"):
        CVMethodFlowWorkspace.select_runtime_mode(workspace, mode)
        assert editor.get_spec().steps == []
    for mode in (AppMode.GENERAL, AppMode.GUI_AUTOMATION, AppMode.INDUSTRIAL):
        assert CVMethodFlowWorkspace._build_default_draft_for_mode(workspace, mode).steps == []


def test_delete_in_text_field_does_not_remove_pipeline_step(linear_editor, qtbot):
    editor = linear_editor
    field = QLineEdit(editor.steps_list)
    field.setText("abc")
    field.show()
    field.setFocus()
    qtbot.waitUntil(field.hasFocus)
    field.setCursorPosition(0)
    qtbot.keyClick(field, Qt.Key.Key_Delete)
    assert field.text() == "bc"
    assert len(editor.get_spec().steps) == 2


@pytest.mark.parametrize("in_experiment", [False, True])
def test_context_delete_removes_clicked_row_not_previous_selection(linear_editor, monkeypatch, in_experiment):
    editor = linear_editor
    if in_experiment:
        editor.authoring_scope = SimpleNamespace(active=True, authored=lambda: None,
            lab=SimpleNamespace(selected_run=lambda: None))
    editor.steps_list.setCurrentRow(0)
    position = editor.steps_list.visualItemRect(editor.steps_list.item(1)).center()
    class ChooseRemoveMenu(QMenu):
        def exec(self, _position):
            return next(action for action in self.actions() if action.text() == "Удалить шаг")
    monkeypatch.setattr(editor_auto_tune, "QMenu", ChooseRemoveMenu)
    editor_auto_tune.open_steps_context_menu(editor, position)
    assert [step.id for step in editor.get_spec().steps] == ["first"]


def test_toggling_producer_refreshes_consumer_diagnostics_without_rebuilding_cards(qtbot, monkeypatch):
    monkeypatch.setattr(PipelineEditor, "_load_initial", lambda _self: None)
    monkeypatch.setattr(PipelineEditor, "_schedule_pipeline_save", lambda _self: None)
    panel = QWidget()
    qtbot.addWidget(panel)
    editor = PipelineEditor(panel)
    qtbot.addWidget(editor)
    editor.hydrate_spec(PipelineSpec(steps=[
        StepSpec(id="edges", type="canny", params={}),
        StepSpec(id="invert", type="invert_mask", params={}),
    ]))
    producer_card = editor._step_cards["edges"]
    consumer_card = editor._step_cards["invert"]
    editor.show()
    assert not consumer_card._issue_text

    qtbot.mouseClick(producer_card.enabled_chk, Qt.MouseButton.LeftButton)

    assert not editor.get_spec().steps[0].enabled
    assert editor._step_cards["invert"] is consumer_card
    assert "mask" in consumer_card._issue_text
    assert not editor._step_compatibility["invert"].compatible

    qtbot.mouseClick(producer_card.enabled_chk, Qt.MouseButton.LeftButton)

    assert not consumer_card._issue_text
    assert editor._step_compatibility["invert"].compatible


def test_compact_pipeline_actions_survive_language_refresh(linear_editor):
    editor = linear_editor
    before = editor.get_spec()
    editor.retranslate_ui()
    editor.retranslate_ui()
    for name in (
        "save_preset_btn", "export_presets_btn", "import_presets_btn", "add_btn",
        "step_llm_btn", "show_step_results_btn", "stage_runtime_btn",
    ):
        button = getattr(editor, name)
        assert button.text() == ""
        assert button.accessibleName()
        assert button.accessibleDescription() == button.toolTip()
        assert not button.icon().isNull()
    assert editor.get_spec() == before
