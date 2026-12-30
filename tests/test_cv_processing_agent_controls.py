"""One standard chat entry; options never create a provider request."""

from PySide6.QtCore import QPoint, Qt
from PySide6.QtWidgets import QApplication

from screen_selector.cv.auto_tune import ui
from screen_selector.cv.auto_tune.new_region_workflow import RepeatedMessage, repeated_message
from test_cv_panel_layout_startup import _configured_layout_panel


def _open_panel(monkeypatch, qtbot):
    panel = _configured_layout_panel(monkeypatch)
    qtbot.addWidget(panel)
    panel.show()
    return panel, panel.processing_agent_controls


def test_primary_uses_standard_launcher_and_options_are_nonmodal(monkeypatch, qtbot):
    opened = []
    monkeypatch.setattr("gui.agent_composition.open_cv_agent_workspace", lambda panel, **_: opened.append(panel))
    panel, controls = _open_panel(monkeypatch, qtbot)
    assert controls.launcher.objectName() == "CVAgentOpen" and controls.launcher.text() == "Агент обработки"
    rows = [panel.layout().itemAt(index).widget() for index in range(panel.layout().count())]
    # Only the header of a plugin may stand above.
    assert next(row for row in rows if row and not row.objectName().startswith("extension_")) is controls.bar
    assert panel.auto_tune_btn.isHidden()
    assert panel.auto_tune_prompt_mode_btn.isHidden()
    panel.mw.settings_manager.set_setting("ai_agent.enabled", True)
    controls.refresh()
    assert controls.launcher.isEnabled()
    qtbot.mouseClick(controls.launcher, Qt.MouseButton.LeftButton)
    assert opened == [panel]
    qtbot.mouseClick(controls.options_button, Qt.MouseButton.LeftButton)
    assert controls.dialog.isVisible()
    assert QApplication.activeModalWidget() is None
    assert panel.delegate_algo_chk.isHidden()
    assert controls.dialog.isAncestorOf(panel.auto_apply_future_chk)
    assert controls.dialog.isAncestorOf(panel.auto_tune_new_regions_chk)
    assert not controls.repeat.isChecked()
    assert controls.ask.isChecked()
    assert opened == [panel]
    panel.hide()
    assert controls.dialog.isHidden()


def test_reason_why_the_chat_stays_closed_leaves_once_it_opens(monkeypatch, qtbot):
    from ai_agent.contracts import ActionStatus
    from ai_agent.ui import cv_integration, cv_workspace
    from screen_selector.cv.auto_tune import roi_chat
    panel, controls = _open_panel(monkeypatch, qtbot)
    panel.mw.settings_manager.set_setting("ai_agent.enabled", True)
    controls.refresh()
    agent_panel = cv_integration.install_cv_agent_panel(panel)
    usual_hint = controls.launcher.toolTip()

    def refuse(_panel):
        raise ValueError("Рамка не выбрана.")

    monkeypatch.setattr(roi_chat, "ROIChatTarget", refuse)
    assert cv_integration.open_cv_agent_workspace(panel) is None
    assert controls.quick_status.isVisible() and controls.quick_status.text() == "Рамка не выбрана."
    assert agent_panel.surface_state.status is ActionStatus.FAILED

    monkeypatch.setattr(roi_chat, "ROIChatTarget", lambda _panel: object())
    monkeypatch.setattr(cv_workspace, "open_roi_agent_workspace", lambda *_args, **_options: "window")
    assert cv_integration.open_cv_agent_workspace(panel) == "window"
    assert agent_panel.surface_state.status is not ActionStatus.FAILED
    assert "Рамка не выбрана." not in agent_panel.status_label.text()
    assert controls.launcher.toolTip() == usual_hint


def test_launcher_reprojects_committed_settings_on_cv_and_selector_refresh(monkeypatch, qtbot):
    from ai_agent.ui.selector_integration import apply_selector_agent_settings
    panel, controls = _open_panel(monkeypatch, qtbot)
    settings = panel.mw.settings_manager
    settings.set_setting("ai_agent.enabled", False)
    controls.refresh()
    assert not controls.launcher.isEnabled()
    assert "Включить" in controls.launcher.toolTip()
    settings.set_setting("ai_agent.enabled", True)
    controls.refresh()
    assert controls.launcher.isEnabled()
    assert "не отправляет" in controls.launcher.toolTip()
    settings.set_setting("ai_agent.enabled", False)
    panel.mw.cv_panel_widget = panel
    apply_selector_agent_settings(panel.mw)
    assert not controls.launcher.isEnabled()
    assert not controls.quick_button.isEnabled()
    assert "Агент Screph выключен" in controls.launcher.toolTip()
    settings.set_setting("ai_agent.enabled", True)
    apply_selector_agent_settings(panel.mw)
    assert controls.launcher.isEnabled()


def test_repeat_message_is_normalized_and_preserves_image_only(monkeypatch, qtbot):
    panel, controls = _open_panel(monkeypatch, qtbot)
    controls.open_options()
    controls.message.setPlainText("  Measure\n plate areas. ")
    qtbot.mouseClick(controls.repeat, Qt.MouseButton.LeftButton)
    assert repeated_message(panel) == RepeatedMessage(True, "Measure plate areas.")
    assert not controls.ask.isEnabled()
    controls.message.setPlainText("")
    assert repeated_message(panel) == RepeatedMessage(True, "")
    assert controls.repeat.isChecked()
    qtbot.mouseClick(controls.repeat, Qt.MouseButton.LeftButton)
    assert not repeated_message(panel).enabled
    assert controls.ask.isEnabled()
    qtbot.mouseClick(controls.ask, Qt.MouseButton.LeftButton)
    assert panel.mw.settings_manager.get_setting("cv.autotune.new_regions.ask_prompt") is False


def test_repeated_message_and_pinned_tuning_request_do_not_change_each_other(monkeypatch, qtbot):
    panel, controls = _open_panel(monkeypatch, qtbot)
    ui._set_auto_tune_prompt_text(panel, "Tune the threshold")
    ui._set_auto_tune_prompt_mode(panel, "pinned")
    controls.open_options()
    assert not controls.repeat.isChecked()
    assert controls.message.toPlainText() == ""
    controls.message.setPlainText("Measure plates")
    qtbot.mouseClick(controls.repeat, Qt.MouseButton.LeftButton)
    qtbot.mouseClick(controls.repeat, Qt.MouseButton.LeftButton)
    assert ui._snapshot_auto_tune_prompt(panel)[:2] == ("Tune the threshold", "pinned")
    ui._set_auto_tune_prompt_mode(panel, "off")
    assert controls.message.toPlainText() == "Measure plates"


def test_invalid_reusable_message_revokes_repeat_without_truncating(monkeypatch, qtbot):
    panel, controls = _open_panel(monkeypatch, qtbot)
    controls.open_options()
    controls.message.setPlainText("valid")
    controls.repeat.setChecked(True)
    controls.message.setPlainText("x" * 4001)
    assert controls.error.isVisible()
    assert not controls.repeat.isChecked()
    assert not controls.repeat.isEnabled()
    assert repeated_message(panel) == RepeatedMessage(False, "valid")
    assert controls.message.toPlainText() == "x" * 4001
    controls.dialog.close()
    controls.open_options()
    assert controls.message.toPlainText() == "x" * 4001
    controls.message.setPlainText("corrected")
    assert controls.repeat.isEnabled()
    assert controls.error.isHidden()
    assert repeated_message(panel).text == "corrected"


def test_quick_action_uses_public_owner_without_opening_chat_or_changing_permission(monkeypatch, qtbot):
    opened = []
    monkeypatch.setattr("gui.agent_composition.open_cv_agent_workspace",
                        lambda panel, **kwargs: opened.append((panel, kwargs)))
    panel, controls = _open_panel(monkeypatch, qtbot)
    settings = panel.mw.settings_manager
    settings.set_setting("ai_agent.enabled", True)
    settings.set_setting("codex_agent.permission_mode", "confirm")
    controls.refresh()
    assert not controls.include_project_context.isChecked()
    assert settings.get_setting("codex_agent.permission_mode") == "confirm"
    assert not opened
    qtbot.mouseClick(controls.quick_button, Qt.MouseButton.LeftButton)
    assert opened == [(panel, {"quick": True})]
    assert controls.dialog.isHidden()
    assert settings.get_setting("codex_agent.permission_mode") == "confirm"
    controls.set_quick_status("Waiting for the owned request", busy=True)
    controls.refresh()
    assert not controls.quick_button.isEnabled()
    assert controls.launcher.isEnabled()
    assert controls.quick_status.isVisible()
    controls.set_quick_status("Processing updated")
    assert controls.quick_button.isEnabled()
    settings.set_setting("ai_agent.enabled", False)
    controls.refresh()
    assert not controls.launcher.isEnabled() and not controls.quick_button.isEnabled()


def test_project_context_option_persists_without_request_and_refresh_does_not_write(monkeypatch, qtbot):
    panel, controls = _open_panel(monkeypatch, qtbot)
    settings = panel.mw.settings_manager
    controls.open_options()
    qtbot.mouseClick(controls.include_project_context, Qt.MouseButton.LeftButton,
                    pos=QPoint(8, controls.include_project_context.height() // 2))
    assert settings.get_setting("cv.agent.quick_project_context") is True
    writes = []
    original = settings.set_setting
    monkeypatch.setattr(settings, "set_setting", lambda key, value: (writes.append((key, value)), original(key, value))[1])
    controls.refresh()
    controls.retranslate_ui()
    assert controls.include_project_context.isChecked()
    assert not writes
