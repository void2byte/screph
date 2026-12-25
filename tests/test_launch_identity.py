"""Window titles name who started a Screph process, the agent working now, start and PID."""

from datetime import datetime

import pytest

import utils.launch_identity as identity_module
from ai_agent.external import activity as activity_module
from utils.launch_identity import (
    LAUNCHER_MCP_AGENT,
    LAUNCHER_TEST_LAB,
    LAUNCHER_USER,
    LaunchIdentity,
    agent_label,
    launch_identity,
    record_launch,
)
from ui_common.launch_title import launch_title_details, window_title

STARTED = datetime(2026, 11, 30, 14, 32, 5)


@pytest.fixture(autouse=True)
def fresh_identity(monkeypatch):
    monkeypatch.setattr(
        identity_module, "_identity", LaunchIdentity(started_at=STARTED, pid=4321)
    )
    monkeypatch.setattr(activity_module, "_activity", None)
    yield
    monkeypatch.setattr(activity_module, "_activity", None)


def test_user_launch_title_names_user_start_and_process():
    record_launch(LAUNCHER_USER, agent_name="ignored for the user")
    assert launch_identity().agent_name == ""
    assert launch_title_details() == "запустил: пользователь · старт 30.11 14:32 · PID 4321"
    assert window_title("Screph Selector — Общий") == (
        "Screph Selector — Общий · запустил: пользователь · старт 30.11 14:32 · PID 4321"
    )


def test_agent_working_in_a_user_instance_is_named_separately():
    record_launch(LAUNCHER_USER)
    assert launch_title_details(current_agent="codex") == (
        "запустил: пользователь · работает: агент MCP «codex» · старт 30.11 14:32 · PID 4321"
    )


def test_agent_started_instance_names_the_current_agent_not_the_first():
    record_launch(LAUNCHER_MCP_AGENT)
    assert launch_title_details().startswith("запустил: агент MCP ·")
    assert launch_title_details(current_agent="second", last_agent="second").startswith(
        "запустил: агент MCP «second» · старт"
    )
    # An idle agent keeps naming the instance it started.
    assert launch_title_details(last_agent="second").startswith("запустил: агент MCP «second» ·")


def test_chat_name_given_at_launch_stays_the_initiator():
    record_launch(LAUNCHER_MCP_AGENT, agent_name="Помощник 3")
    assert launch_title_details(current_agent="Помощник 3").startswith(
        "запустил: агент MCP «Помощник 3» · старт"
    )
    assert "работает: агент MCP «claude-code»" in launch_title_details(current_agent="claude-code")


def test_test_lab_launch_and_invalid_launcher():
    record_launch(LAUNCHER_TEST_LAB)
    assert "Application Test Lab" in launch_title_details()
    with pytest.raises(ValueError):
        record_launch("someone")


def test_agent_label_is_one_bounded_printable_line():
    assert agent_label("  Агент\tцеха\n 2 ") == "Агент цеха 2"
    assert agent_label("x" * 100) == "x" * 64
    assert agent_label(None) == ""


def test_a_new_current_agent_refreshes_titles_and_keeps_history(qtbot):
    from ai_agent.external.activity import external_agent_activity
    from ai_agent.external.window_titles import process_window_title
    from runtime.agent_hosts.mcp_server import McpClient

    record_launch(LAUNCHER_MCP_AGENT)
    activity = external_agent_activity()
    with qtbot.waitSignal(activity.changed, timeout=1000):
        activity.record_call("screph_app_status", McpClient("first-chat"))
    with qtbot.waitSignal(activity.changed, timeout=1000):
        activity.record_call("screph_app_status", McpClient("second-chat"))
    activity.record_call("screph_app_status", McpClient("second-chat"))
    snapshot = activity.snapshot()
    assert snapshot["current_client"] == "second-chat"
    assert [(r.name, r.requests) for r in snapshot["client_history"]] == [
        ("second-chat", 2), ("first-chat", 1)]
    assert "агент MCP «second-chat»" in process_window_title("Screph")
