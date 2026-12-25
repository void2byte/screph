"""Demonstrations and films show every Agent action to the end (full display) and restore the user's mode."""
from types import SimpleNamespace

import pytest
from PySide6.QtWidgets import QWidget

from application_test_lab.demonstrations import AGENT_FILM_IDS, shows_agent_actions_in_full
from application_test_lab.journeys.base import LiveJourneyExecution

KEY = "ai_agent.action_display_mode"


class Settings:
    def __init__(self, mode="optimized"):
        self.values = {KEY: mode}

    def get_setting(self, key, default=None):
        return self.values.get(key, default)

    def set_setting(self, key, value):
        self.values[key] = value
        return True


def _execution(qtbot, tmp_path, scenario_id, *, read_only=False, journey=None):
    selector = QWidget()
    qtbot.addWidget(selector)
    selector.canvas_controller = SimpleNamespace()
    selector.cv_panel_widget = SimpleNamespace()
    selector.settings_manager = Settings()
    selector.ui_manager = SimpleNamespace(is_magnifier_visible=lambda: False,
                                          toggle_magnifier=lambda *_args, **_options: None)
    context = SimpleNamespace(workspace_root=tmp_path, ensure_selector=lambda: selector)
    execution = LiveJourneyExecution(context, scenario_id=scenario_id, parameters={},
                                     journey=journey or (lambda _ex: iter(())), read_only=read_only,
                                     manage_canvas=False)
    return execution, selector.settings_manager


@pytest.mark.parametrize("scenario_id", ["demo.mcp-practice", "agent.annotation-demo.external",
                                         "experimental.shotcut-mcp-workflow", "experimental.valve-agent-demo"])
def test_shown_runs_use_full_display_and_restore_the_user_mode(qtbot, tmp_path, scenario_id):
    execution, settings = _execution(qtbot, tmp_path, scenario_id)
    execution.start()
    try:
        assert settings.values[KEY] == "full"
    finally:
        execution.timer.stop()
        execution.cleanup.close()
    assert settings.values[KEY] == "optimized"
    assert all(item["passed"] for item in execution.audit.verify())


@pytest.mark.parametrize("scenario_id, read_only", [("selector.canvas-live", False),
                                                    ("demo.setup-models-accounts", True)])
def test_tests_and_read_only_demonstrations_keep_the_user_mode(qtbot, tmp_path, scenario_id, read_only):
    execution, settings = _execution(qtbot, tmp_path, scenario_id, read_only=read_only)
    execution.start()
    try:
        assert settings.values[KEY] == "optimized"
    finally:
        execution.timer.stop()
        execution.cleanup.close()


def test_route_showing_the_switch_still_restores_the_original_mode(qtbot, tmp_path):
    execution, settings = _execution(qtbot, tmp_path, "demo.mcp-practice")
    settings.values[KEY] = "quiet"
    execution.start()
    try:
        # MCP practice starts its story from the default mode and switches to full on camera.
        execution.preserve_setting(KEY, "optimized")
        assert settings.values[KEY] == "optimized"
    finally:
        execution.timer.stop()
        execution.cleanup.close()
    assert settings.values[KEY] == "quiet"


def test_film_ids_are_known_scenarios():
    assert shows_agent_actions_in_full("demo.program-overview")
    assert not shows_agent_actions_in_full("selector.canvas-live")
    assert all(identity.startswith("experimental.") for identity in AGENT_FILM_IDS)
