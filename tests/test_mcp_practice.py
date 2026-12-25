"""MCP practice scheme: entry points, single window, film launch and catalog route."""
import re
from types import SimpleNamespace

import pytest

from ai_agent.ui import mcp_practice
from settings_modules.settings_manager import SettingsManager


@pytest.fixture
def manager(tmp_path):
    return SettingsManager(str(tmp_path / "settings.json"))


@pytest.fixture
def text_only_dialogs(monkeypatch):
    """pytest-qt creates QApplication before QtWebEngine: use the text fallback."""
    monkeypatch.setattr(mcp_practice.McpPracticeDialog, "_webengine_ready", staticmethod(lambda: False))
    opened = []
    yield opened
    dialog = mcp_practice.current_mcp_practice()
    if dialog is not None:
        dialog.close()


def test_settings_and_connection_dialog_open_the_same_scheme(qtbot, manager, monkeypatch):
    from ai_agent.external.connection_dialog import ApplicationConnectionDialog
    from ai_agent.settings_tab import AIAgentSettingsTab

    calls = []
    monkeypatch.setattr(mcp_practice, "open_mcp_practice", lambda parent, settings: calls.append(settings))
    tab = AIAgentSettingsTab(manager)
    qtbot.addWidget(tab)
    assert tab.mcp_practice_button.objectName() == "agentMcpPracticeButton"
    tab.mcp_practice_button.click()
    connection = SimpleNamespace(changed=SimpleNamespace(connect=lambda _slot: None), state="available", error=False)
    dialog = ApplicationConnectionDialog(connection, settings_manager=manager)
    qtbot.addWidget(dialog)
    dialog.practice_button.click()
    assert calls == [manager, manager]


def test_window_is_single_and_falls_back_to_text(qtbot, manager, text_only_dialogs):
    first = mcp_practice.open_mcp_practice(None, manager)
    second = mcp_practice.open_mcp_practice(None, manager)
    assert first is second and first.isVisible()
    assert first.view is None and first.fallback.isVisible()
    assert "connection.json" in first.fallback.text()
    first.close()
    assert mcp_practice.current_mcp_practice() is None


def test_film_button_starts_the_shared_demonstration(qtbot, manager, text_only_dialogs, monkeypatch):
    from application_test_lab import context_help

    starts = []
    monkeypatch.setattr(context_help, "_missing_assets", lambda: ())
    monkeypatch.setattr(context_help, "_shared_player",
                        lambda: SimpleNamespace(start=lambda ids, settings: starts.append((ids, settings))))
    dialog = mcp_practice.open_mcp_practice(None, manager)
    dialog.film_button.click()
    assert starts == [(("demo.mcp-practice",), manager)]


def test_page_is_offline_and_matches_the_film_scenes():
    from application_test_lab.mcp_practice_demo.content import PAGE_SCENES, SCENES

    page = mcp_practice.PAGE.read_text(encoding="utf-8")
    assert "default-src 'none'" in page
    assert not re.search(r"(?:src|href)\s*=\s*[\"']https?:", page)
    assert tuple(re.findall(r"\{ id: '([a-z]+)'", page)) == PAGE_SCENES
    program = ("connection", "agent_connected", "task", "canvas_actions", "display_modes", "receipts", "open_scheme")
    assert tuple(scene.surface for scene in SCENES) == (*program, *PAGE_SCENES)
    # Screph surfaces are shown in the program, never drawn on the scheme.
    for imitation in ("Полная визуализация", "Ошибка автосохранения", "'MCP', '', 'middle'"):
        assert imitation not in page
    assert not re.search(r"бот|bot", page, re.IGNORECASE)
    for name in ("setStep", "getStep", "setLocale", "setTheme", "targetRect", "filmReady"):
        assert name in page
    url = mcp_practice.page_url("en", "dark", 3)
    assert url.isLocalFile() and url.query() == "lang=en&theme=dark&step=3"


def test_film_route_is_registered_with_all_speech(qapp, tmp_path):
    from application_test_lab.demonstrations import DEMONSTRATIONS, demo_plan
    from application_test_lab.help_topics import get_topic
    from application_test_lab.mcp_practice_demo.content import INTRO_SPEECH, SCENARIO_ID, SCENES
    from application_test_lab.mcp_practice_demo.execution import McpPracticeDemoExecution
    from application_test_lab.narration import normalized_text
    from application_test_lab.narration_catalog import source_texts
    from application_test_lab.registry import create_execution

    assert sum(item.scenario_id == SCENARIO_ID for item in DEMONSTRATIONS) == 1
    assert get_topic("mcp").scenario_ids == (SCENARIO_ID,)
    texts = set(source_texts((SCENARIO_ID,), include_launch_notice=False).values())
    assert all(normalized_text(text) in texts for text in (INTRO_SPEECH, *(s.speech_text for s in SCENES)))
    parameters = demo_plan([SCENARIO_ID], {}).parameters[SCENARIO_ID]
    assert parameters["narration_enabled"] is True and parameters["show_hints"] is False
    execution = create_execution(SCENARIO_ID, SimpleNamespace(workspace_root=tmp_path), parameters=parameters)
    assert isinstance(execution, McpPracticeDemoExecution)
    # The companion robot cannot see QtWebEngine content and would cover the scheme text.
    assert execution.owns_demonstration_character is True
    execution.deleteLater()
