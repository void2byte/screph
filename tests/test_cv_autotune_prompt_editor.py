"""The native typed prompt editor shares the dictation draft, without recording."""

import pytest
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QDialogButtonBox, QPlainTextEdit, QVBoxLayout, QWidget

from screen_selector.cv.auto_tune import ui


@pytest.fixture
def prompt_panel(qtbot, monkeypatch):
    panel = QWidget()
    qtbot.addWidget(panel)
    monkeypatch.setattr(ui, "_auto_tune_prompt_controls_enabled", lambda _panel: True)
    monkeypatch.setattr(ui, "_sync_panel_auto_tune_model_combo", lambda _panel: None)
    monkeypatch.setattr(ui, "refresh_panel_auto_tune_ui", ui._update_auto_tune_prompt_controls)
    monkeypatch.setattr(ui, "start_auto_tune_prompt_dictation", lambda *_: pytest.fail("unexpected dictation"))
    monkeypatch.setattr(ui, "get_auto_tuner", lambda *_: pytest.fail("unexpected model request"))
    ui.setup_auto_tune_toolbar(panel)
    QVBoxLayout(panel).addWidget(panel.auto_tune_prompt_edit_btn)
    panel.show()
    return panel


def _open_editor(qtbot, panel):
    button = panel.auto_tune_prompt_edit_btn
    assert button.objectName() == "CVAutoTunePromptEdit"
    assert button.accessibleName() and button.toolTip()
    qtbot.mouseClick(button, Qt.MouseButton.LeftButton)
    dialog = panel._auto_tune_prompt_dialog
    assert dialog.objectName() == "CVAutoTunePromptDialog"
    assert dialog.findChild(QPlainTextEdit) is not None
    assert ui.edit_auto_tune_prompt(panel) is dialog
    return dialog


def _finish(qtbot, dialog, button):
    qtbot.mouseClick(dialog.findChild(QDialogButtonBox).button(button), Qt.MouseButton.LeftButton)


@pytest.mark.parametrize("initial_mode, expected_mode", [("off", "once"), ("pinned", "pinned")])
def test_typed_prompt_accepts_normalized_text_without_recording(qtbot, prompt_panel, initial_mode, expected_mode):
    panel = prompt_panel
    ui._set_auto_tune_prompt_mode(panel, initial_mode)
    dialog = _open_editor(qtbot, panel)
    assert dialog.textValue() == ""
    dialog.setTextValue("  Find washers\n and exclude   plates.  ")
    _finish(qtbot, dialog, QDialogButtonBox.StandardButton.Ok)

    assert ui._active_auto_tune_prompt(panel) == "Find washers and exclude plates."
    assert ui._auto_tune_prompt_mode(panel) == expected_mode
    assert ui._auto_tune_prompt_revision(panel) == 1
    assert panel._auto_tune_prompt_dialog is None
    assert panel._auto_tune_prompt_voice_widget is None


def test_typed_prompt_cancel_preserves_existing_draft(qtbot, prompt_panel):
    panel = prompt_panel
    ui._apply_captured_auto_tune_prompt(panel, "existing task")
    snapshot = ui._snapshot_auto_tune_prompt(panel)
    dialog = _open_editor(qtbot, panel)
    assert dialog.textValue() == "existing task"
    dialog.setTextValue("discard me")
    _finish(qtbot, dialog, QDialogButtonBox.StandardButton.Cancel)
    assert ui._snapshot_auto_tune_prompt(panel) == snapshot
    assert panel._auto_tune_prompt_dialog is None


def test_pipeline_menu_shows_and_edits_the_pinned_request(qtbot, prompt_panel):
    from tests.test_cv_mode_selectors import _build_pipeline_vlm_button_editor
    editor = _build_pipeline_vlm_button_editor()
    qtbot.addWidget(editor.pipeline_vlm_btn)
    editor._panel = prompt_panel
    ui._set_auto_tune_prompt_text(prompt_panel, "Find washers")
    ui._set_auto_tune_prompt_mode(prompt_panel, "pinned")
    editor._refresh_pipeline_vlm_prompt_controls()
    next(action for action in editor.pipeline_vlm_prompt_menu.actions()
         if "изменить" in action.text()).trigger()
    dialog = prompt_panel._auto_tune_prompt_dialog
    assert dialog.textValue() == "Find washers"
    dialog.setTextValue("Find plates")
    _finish(qtbot, dialog, QDialogButtonBox.StandardButton.Ok)
    assert ui._snapshot_auto_tune_prompt(prompt_panel)[:2] == ("Find plates", "pinned")
    assert "Find plates" in editor.pipeline_vlm_btn.toolTip()


def test_typed_prompt_empty_acceptance_clears_task(qtbot, prompt_panel):
    panel = prompt_panel
    ui._apply_captured_auto_tune_prompt(panel, "existing task")
    dialog = _open_editor(qtbot, panel)
    dialog.setTextValue(" \n ")
    _finish(qtbot, dialog, QDialogButtonBox.StandardButton.Ok)
    assert ui._auto_tune_prompt_text(panel) == ""
    assert ui._auto_tune_prompt_mode(panel) == "off"
    assert ui._active_auto_tune_prompt(panel) is None
