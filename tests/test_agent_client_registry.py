"""Which agents are connected to this program, which work with it now and which are gone."""

import pytest
from PySide6.QtCore import QCoreApplication

from ai_agent.external import activity as module
from ai_agent.external.activity import CONNECTED_SECONDS, MAX_CLIENTS, RECENT_CALL_SECONDS, ExternalAgentActivity
from runtime.agent_hosts.mcp_server import McpClient

FIRST, SECOND = McpClient("claude-code", "1" * 32), McpClient("claude-code", "2" * 32)


@pytest.fixture
def activity(monkeypatch):
    app = QCoreApplication.instance() or QCoreApplication([])
    registry = ExternalAgentActivity()
    registry.clock = 1000.0
    monkeypatch.setattr(module.time, "monotonic", lambda: registry.clock)
    registry.told = []
    registry.changed.connect(lambda: registry.told.append(registry.clock))
    yield registry
    del registry, app


def test_a_signal_of_one_process_is_not_a_call_of_another(activity):
    activity.record_call("screph_app_status", FIRST)
    activity.client_signal(SECOND, "alive")
    first, second = activity.sessions()
    assert (first.session, first.requests, first.working) == (FIRST.session, 1, True)
    assert (second.session, second.requests, second.last_call, second.working) == (SECOND.session, 0, None, False)
    activity.clock += RECENT_CALL_SECONDS + 1
    activity.client_signal(SECOND, "alive")
    snapshot = activity.snapshot()
    assert not snapshot["in_use"] and snapshot["clients"] == () and snapshot["calls"] == 1
    assert snapshot["last_client"] == "claude-code"


def test_a_connection_ends_with_a_goodbye_or_with_silence(activity):
    activity.client_signal(FIRST, "alive")
    activity.client_signal(SECOND, "alive")
    assert activity.connected(FIRST.session) and len(activity.told) == 2
    activity.client_signal(FIRST, "bye")
    assert not activity.connected(FIRST.session) and len(activity.told) == 3
    activity.clock += CONNECTED_SECONDS + 1
    assert not activity.connected(SECOND.session)
    activity._watch_connections()  # its timer
    activity._watch_connections()
    assert len(activity.told) == 4 and not activity._silence.isActive()
    activity.client_signal(SECOND, "alive")
    assert activity.connected(SECOND.session) and len(activity.told) == 5


def test_only_the_wrapper_makes_a_connection(activity):
    activity.record_call("screph_app_status", McpClient("codex-cli"))
    activity.record_call("screph_app_view", McpClient())  # a single command
    (record,) = activity.snapshot()["client_history"]
    assert record.name == "codex-cli" and record.working and not record.connected
    assert activity.sessions() == () and not activity.connected("")


def test_a_nameless_status_request_is_not_the_work_of_an_agent(activity):
    activity.record_call("screph_app_status", McpClient())
    assert not activity.snapshot()["in_use"] and activity.snapshot()["calls"] == 0 and not activity.told
    activity.record_call("screph_app_view", McpClient())
    assert activity.snapshot()["in_use"] and activity.snapshot()["last_tool"] == "screph_app_view"


def test_closed_connections_are_forgotten_first(activity):
    activity.client_signal(FIRST, "alive")
    for number in range(MAX_CLIENTS + 5):
        activity.clock += 1
        activity.client_signal(McpClient("codex", f"{number:032x}"), "bye")
    assert len(activity.sessions()) == MAX_CLIENTS and activity.connected(FIRST.session)
