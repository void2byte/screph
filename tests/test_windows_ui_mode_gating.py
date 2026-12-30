from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

import pytest
from PySide6.QtCore import QObject, Signal
from PySide6.QtWidgets import QApplication

from screen_selector.capture.application.action_sequence_capture_controller import (
    ActionSequenceCaptureController,
)
from screen_selector.capture.domain.capture_settings import CaptureSettings
from screen_selector.capture.domain.frame_manager import FrameManager
from screen_selector.capture.domain.statistics_manager import StatisticsManager
from screen_selector.capture.settings.capture_strategy_settings import (
    AutomationContextSettingsWidget,
)
from screen_selector.selector.application.selector_mode import (
    SelectorCapability,
    SelectorMode,
    selector_mode_profile,
)
from screen_selector.selector.ui.tools.panel import ToolsPanel


class _Settings:
    def __init__(self, mode: SelectorMode) -> None:
        self.values = {"selector.app_mode": mode.value}

    def get_setting(self, key, default=None, expected_type=None):
        value = self.values.get(key, default)
        return expected_type(value) if expected_type is not None else value

    def set_setting(self, key, value):
        self.values[key] = value
        return True


class _Observer(QObject):
    observation_ready = Signal(str, object)

    def __init__(self) -> None:
        super().__init__()
        self.closed = 0

    def close(self) -> None:
        self.closed += 1

    def start(self) -> None:
        pass


@pytest.fixture(scope="module")
def qapp():
    return QApplication.instance() or QApplication([])


def test_windows_ui_capability_is_limited_to_general_and_gui_automation():
    for mode in SelectorMode:
        assert selector_mode_profile(mode).allows(
            SelectorCapability.WINDOWS_UI_AUTOMATION
        ) is (mode in {SelectorMode.GENERAL, SelectorMode.GUI_AUTOMATION})


def test_windows_ui_controls_are_hidden_outside_enabled_modes(qapp):
    general = _Settings(SelectorMode.GENERAL)
    industrial = _Settings(SelectorMode.INDUSTRIAL)

    general_widget = AutomationContextSettingsWidget(settings_manager=general)
    industrial_widget = AutomationContextSettingsWidget(settings_manager=industrial)
    assert general_widget.refresh_windows_ui_mode_gate() is True
    assert general_widget.capture_windows_ui_checkbox.isHidden() is False
    assert industrial_widget.refresh_windows_ui_mode_gate() is False
    assert industrial_widget.capture_windows_ui_checkbox.isHidden() is True

    general_panel = ToolsPanel(settings_manager=general)
    industrial_panel = ToolsPanel(settings_manager=industrial)
    try:
        assert general_panel.recording_codegen_btn.isHidden() is False
        assert general_panel.recording_codegen_btn.isEnabled() is True
        assert industrial_panel.recording_codegen_btn.isHidden() is True
        assert industrial_panel.recording_codegen_btn.isEnabled() is False
    finally:
        general_panel.deleteLater()
        industrial_panel.deleteLater()


def test_mode_guard_closes_windows_ui_helper_without_stopping_recording(qapp):
    settings_manager = _Settings(SelectorMode.GENERAL)
    capture_settings = CaptureSettings(settings_manager=settings_manager)
    observer = _Observer()
    controller = ActionSequenceCaptureController(
        FrameManager(),
        StatisticsManager(),
        capture_settings,
        windows_ui_observer=observer,
    )
    try:
        controller._recording_state = "recording"
        controller._capture_windows_ui = True
        settings_manager.values["selector.app_mode"] = SelectorMode.INDUSTRIAL.value

        controller._refresh_windows_ui_mode_guard()

        assert controller.recording_state == "recording"
        assert controller._capture_windows_ui is False
        assert observer.closed == 1
    finally:
        controller.cleanup()


def test_recording_codegen_is_blocked_when_mode_changes_to_industrial(monkeypatch):
    from screen_selector.selector.application import recording_codegen_service

    settings_manager = _Settings(SelectorMode.INDUSTRIAL)
    handler = SimpleNamespace(
        main_window_ref=SimpleNamespace(settings_manager=settings_manager)
    )
    reports = []
    monkeypatch.setattr(
        recording_codegen_service,
        "_report",
        lambda *args: reports.append(args),
    )

    recording_codegen_service.choose_recording_for_codegen(handler)

    assert reports[0][2] == "windows_ui_automation_mode_disabled"


def test_recorded_automation_context_blocks_codegen_before_backend_dispatch(
    monkeypatch,
    tmp_path,
):
    from screen_selector.selector.application import code_tool_service

    settings_manager = _Settings(SelectorMode.INDUSTRIAL)
    handler = SimpleNamespace(
        main_window_ref=SimpleNamespace(settings_manager=settings_manager)
    )
    resource = SimpleNamespace(semantic_role="recorded_automation_context")
    monkeypatch.setattr(
        code_tool_service,
        "_resolve_backend",
        lambda _handler, *, selection=None: pytest.fail("blocked recording context must not resolve a backend"),
    )

    result = code_tool_service.send_code_context(
        handler,
        str(tmp_path),
        str(tmp_path / "project.json"),
        explicit_request=True,
        delivery_resources=(resource,),
    )

    assert result.code == "windows_ui_automation_mode_disabled"


def test_deferred_vscode_attempt_does_not_send_recorded_context_after_mode_change(
    monkeypatch,
    tmp_path,
):
    from screen_selector.selector.application import code_tool_service

    handler = SimpleNamespace(main_window_ref=None)
    dispatched = []
    published = []
    monkeypatch.setattr(
        code_tool_service,
        "_publish_dispatch_result",
        lambda _handler, result: published.append(result)
        or setattr(_handler, "_last_code_tool_dispatch_result", result),
    )

    result = code_tool_service._schedule_codex_generation(
        handler=handler,
        sender=lambda **_kwargs: dispatched.append(True),
        workspace=Path(tmp_path),
        project_json=None,
        guide=None,
        mode_guard=lambda: False,
    )

    assert dispatched == []
    assert result.code == "windows_ui_automation_mode_disabled"
    assert published[-1].code == "windows_ui_automation_mode_disabled"
