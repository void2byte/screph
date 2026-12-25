from __future__ import annotations

import pytest

from PySide6.QtCore import QCoreApplication, QEvent, Qt
from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QApplication, QLabel

from screen_selector.selector.ui.dialogs.save_settings_dialog import SaveSettingsDialog
from screen_selector.selector.ui.dialogs.save_settings_tooltips import TOOLTIP_WIDTH
from screen_selector.selector.application.save_profile_service import (
    get_default_save_profile,
)


@pytest.fixture(autouse=True)
def _dispose_save_settings_dialogs(qapp):
    yield
    for widget in QApplication.topLevelWidgets():
        if isinstance(widget, SaveSettingsDialog):
            widget.close()
            widget.deleteLater()
    QCoreApplication.sendPostedEvents(
        None,
        QEvent.Type.DeferredDelete,
    )
    qapp.processEvents()


def _dialog() -> SaveSettingsDialog:
    return SaveSettingsDialog(
        {
            "project_target_by_mode": get_default_save_profile().project_target_by_mode,
            "code_tool_mode": "codex_vscode",
            "open_code_tool_after_save": True,
            "save_scope": "ask_each_time",
        },
        project_name="demo_project",
    )


def test_ros_settings_shortcut_preserves_generic_target_and_passes_explicit_owner(monkeypatch, qtbot):
    from types import SimpleNamespace
    from ros_integration.ui import launcher

    owner = SimpleNamespace(canvas_controller=object(), settings_manager=object())
    calls = []
    monkeypatch.setattr(launcher, "open_project_dialog",
                        lambda window, *, parent: calls.append((window, parent)))
    dialog = SaveSettingsDialog(program_mode="general", project_owner=owner)
    qtbot.addWidget(dialog)
    dialog.target_combo.setCurrentIndex(dialog.target_combo.findData("internal"))
    before = dialog._build_profile_from_controls()
    assert dialog.ros_settings_button.isEnabled()
    dialog.ros_settings_button.click()
    assert calls == [(owner, dialog)]
    assert dialog._build_profile_from_controls() == before
    dialog.retranslate_ui()
    assert dialog.ros_settings_button.text() == "Настройки ROS…"
    unbound = SaveSettingsDialog(program_mode="general")
    qtbot.addWidget(unbound)
    assert not unbound.ros_settings_button.isEnabled()
    warnings = []
    from screen_selector.selector.ui.dialogs import save_settings_dialog as module
    monkeypatch.setattr(module.notifications, "warning", lambda *args: warnings.append(args))
    def busy(*_args, **_kwargs):
        raise ValueError("ROS cleanup is still running")
    monkeypatch.setattr(launcher, "open_project_dialog", busy)
    dialog.ros_settings_button.click()
    assert warnings == [(dialog, "Настройки ROS", "ROS cleanup is still running")]


def test_apply_settings_without_saving_rebuilds_the_existing_result(monkeypatch, qtbot):
    from types import SimpleNamespace
    from PySide6.QtWidgets import QWidget
    from screen_selector.selector.actions import MainWindowActionHandler
    from screen_selector.selector.application import project_save_flow_service

    window = QWidget()
    qtbot.addWidget(window)
    window.canvas_controller = SimpleNamespace(current_project_name="project")
    applied = []
    rebuilt = []
    profile = get_default_save_profile()
    handler = SimpleNamespace(
        main_window_ref=window,
        get_configured_save_profile=lambda: profile,
        _current_program_mode=lambda: "general",
        set_save_profile=applied.append,
    )
    monkeypatch.setattr(
        project_save_flow_service, "rebuild_existing_result_project",
        lambda owner, result: rebuilt.append((owner, result)),
    )

    def click_apply():
        dialog = window.findChild(SaveSettingsDialog)
        assert dialog is not None
        qtbot.mouseClick(dialog.apply_button, Qt.MouseButton.LeftButton)

    QTimer.singleShot(0, click_apply)
    MainWindowActionHandler.open_save_settings(handler)

    assert len(applied) == 1
    assert rebuilt == [(handler, applied[0])]


def test_save_settings_dialog_assigns_tooltips_to_main_controls():
    dialog = _dialog()

    controls = [
        dialog.ros_settings_button,
        dialog.target_combo,
        dialog.code_tool_combo,
        dialog.open_code_tool_checkbox,
        dialog.auto_start_code_agent_checkbox,
        dialog.scope_combo,
        dialog.feature_output_mode_combo,
        dialog.feature_coordinate_space_combo,
        dialog.feature_include_assets_checkbox,
        dialog.feature_include_summary_checkbox,
        dialog.preview_label,
        dialog.apply_button,
        dialog.apply_and_save_button,
        dialog.cancel_button,
        dialog.feature_group,
    ]

    for control in controls:
        assert control.toolTip()
        assert f"width:{TOOLTIP_WIDTH}px" in control.toolTip()

    assert "project.json" in dialog.target_combo.toolTip()
    assert "Agent Handoff v2" in dialog.code_tool_combo.toolTip()
    assert ".for_ai_agent.json" not in dialog.code_tool_combo.toolTip()
    assert "канонического project.json" in dialog.feature_output_mode_combo.toolTip()
    assert "projection/export" in dialog.feature_group.toolTip()


def test_code_opening_and_agent_start_are_independent_profile_choices():
    dialog = SaveSettingsDialog()
    assert not dialog.open_code_tool_checkbox.isChecked()
    assert dialog.auto_start_code_agent_checkbox.isChecked()
    dialog.auto_start_code_agent_checkbox.setChecked(False)
    profile = dialog._build_profile_from_controls()
    assert not profile.open_code_tool_after_save and not profile.auto_start_code_agent
    dialog.open_code_tool_checkbox.setChecked(True)
    profile = dialog._build_profile_from_controls()
    assert profile.open_code_tool_after_save and not profile.auto_start_code_agent
    dialog.retranslate_ui()
    assert dialog.auto_start_code_agent_checkbox.isEnabled()
    assert "Запускать агента" in dialog.auto_start_code_agent_checkbox.text()


def test_save_settings_dialog_assigns_tooltips_to_labels_and_combo_items():
    dialog = _dialog()

    row_labels = {
        str(label.text() or "").replace("&", "").strip(): label
        for label in dialog.findChildren(QLabel)
    }
    for text in (
        "Среда проекта",
        "Где открывать код",
        "После сохранения",
        "Как сохранять проект",
        "Форматы цвета",
    ):
        assert row_labels[text].toolTip()

    codex_index = dialog.code_tool_combo.findData("codex_vscode")
    subproject_index = dialog.scope_combo.findData("subproject")

    assert codex_index >= 0
    assert subproject_index >= 0
    assert dialog.code_tool_combo.itemData(
        codex_index,
        Qt.ItemDataRole.ToolTipRole,
    )
    assert dialog.scope_combo.itemData(
        subproject_index,
        Qt.ItemDataRole.ToolTipRole,
    )
    assert "workspace будет корнем" in dialog.code_tool_combo.itemData(
        codex_index,
        Qt.ItemDataRole.ToolTipRole,
    )
    assert "корня" in dialog.scope_combo.itemData(
        subproject_index,
        Qt.ItemDataRole.ToolTipRole,
    )


def test_save_settings_dialog_assigns_tooltips_to_color_checkboxes():
    dialog = _dialog()

    for checkbox in dialog.feature_color_format_checkboxes.values():
        assert checkbox.toolTip()


def test_save_settings_dialog_round_trips_experimental_agent_document_profile():
    dialog = _dialog()

    assert not dialog.agent_documents_enabled_checkbox.isChecked()
    assert not dialog.agent_contents_group.isEnabled()
    assert dialog.tabs.indexOf(dialog.agent_documents_scroll) >= 0

    dialog.agent_documents_enabled_checkbox.setChecked(True)
    dialog.agent_documents_handoff_checkbox.setChecked(True)
    dialog.agent_documents_detail_combo.setCurrentIndex(
        dialog.agent_documents_detail_combo.findData("audit")
    )
    dialog.agent_include_capture_checkbox.setChecked(True)
    dialog.agent_include_ui_state_checkbox.setChecked(True)
    dialog.agent_max_entities_spin.setValue(750)
    dialog.agent_max_text_spin.setValue(8192)

    profile = dialog.result_profile().result_project.agent_documents
    assert profile.enabled is True
    assert profile.use_for_agent_handoff is True
    assert profile.detail_level == "audit"
    assert profile.include_capture_context is True
    assert profile.include_ui_state is True
    assert profile.max_entities_per_section == 750
    assert profile.max_text_chars == 8192
    assert dialog.agent_documents_enabled_checkbox.toolTip()
    assert "agent_context.json" in dialog.agent_documents_enabled_checkbox.toolTip()


def test_save_settings_dialog_round_trips_project_python_environment_profile():
    dialog = _dialog()

    assert dialog.python_environment_enabled_checkbox.isChecked()
    assert dialog.python_environment_page.parent() is dialog.agent_documents_page
    dialog.python_environment_manager_combo.setCurrentIndex(
        dialog.python_environment_manager_combo.findData("uv")
    )
    dialog.python_environment_ml_dependencies_checkbox.setChecked(True)
    dialog.python_environment_allow_network_checkbox.setChecked(False)
    dialog.python_environment_timeout_spin.setValue(1200)
    dialog.python_environment_python_version_edit.setText("3.13.5")
    dialog.python_environment_missing_action_combo.setCurrentIndex(
        dialog.python_environment_missing_action_combo.findData("install")
    )
    dialog.python_environment_dependency_version_edits["PyAutoGUI"].setText(
        "0.9.55"
    )

    profile = dialog.result_profile().result_project.python_environment
    assert profile.enabled is True
    assert profile.manager == "uv"
    assert profile.include_ml_dependencies is True
    assert profile.allow_network is False
    assert profile.setup_timeout_seconds == 1200
    assert profile.python_version == "3.13.5"
    assert profile.missing_component_action == "install"
    assert profile.dependency_versions["PyAutoGUI"] == "0.9.55"
    assert dialog.python_environment_manager_combo.toolTip()
    assert "централизован" in dialog.python_environment_manager_combo.toolTip()
    assert dialog.python_environment_python_version_edit.toolTip()
    assert dialog.python_environment_versions_group.toolTip()

    dialog.python_environment_enabled_checkbox.setChecked(False)
    assert not dialog.python_environment_dependencies_group.isEnabled()
