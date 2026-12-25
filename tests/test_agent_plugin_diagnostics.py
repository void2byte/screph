"""External diagnostics use the real live-host projection, never raw errors."""
from dataclasses import replace
import json

import pytest
from PySide6.QtWidgets import QWidget
from shiboken6 import isValid

from ai_agent.external.client import ScrephClient
from ai_agent.external.session import ExternalAgentSession
from application_plugins.api import PluginContribution, PluginHandle
from application_plugins.qt_host import QtPluginHost
from tests.test_ai_agent_element_commands import commands
from tests.test_agent_external_session import isolated_external_environment, remote, payload, drain


@pytest.mark.parametrize("stage", ["install", "cleanup"])
def test_external_plugin_failure_is_safe_and_disappears_after_drain(commands, tmp_path, qtbot, stage):
    parent = QWidget()
    qtbot.addWidget(parent)
    state = {"busy": True, "cleanup_error": True}
    secret = "C:/private/secret-document.txt bearer=not-a-real-token"
    def cleanup():
        if state["cleanup_error"]:
            raise RuntimeError(secret)
    def slot(widget, _title):
        widget.setParent(parent)
        return cleanup
    def install(port):
        handle = PluginHandle(transition_blocker=lambda: "busy" if state["busy"] else None)
        port.own_lifecycle(handle)
        if stage == "install":
            raise ValueError(secret)
        port.add_widget(QWidget(), slot="panel")
        return handle
    host = QtPluginHost(parent, host_kind="workspace", workspace_kind="capture",
        widget_slots={"panel": slot}, action_slots={}, services={},
        contributions=[PluginContribution("external.diagnostic", "Diagnostic fixture", install)])
    if stage == "cleanup":
        state["busy"] = False
        host.shutdown()
    session = ExternalAgentSession(commands.runtime, status_provider=lambda: {})
    context = replace(commands.context, competence="application")
    request = replace(commands.request, invocation_context={"surface": "selector", "competence": "application"})
    session.begin_turn(request, context)
    session.open(tmp_path / "external")
    try:
        qtbot.waitUntil(lambda: session.bundle is not None, timeout=30000)
        client = ScrephClient(session.bundle.connection_path)
        catalog = payload(remote(qtbot, client.catalog))["tools"]
        assert "plugins.runtime_diagnostics" in {item["name"] for item in catalog}
        result = payload(remote(qtbot, lambda: client.call("plugins.runtime_diagnostics", {})))
        assert result["status"] == "applied"
        rows = [row for row in result["output"]["records"] if row["instance_id"] == host.instance_id]
        assert len(rows) == 1 and rows[0]["stage"] == stage
        assert rows[0]["error_code"] == "plugin_" + stage + "_failed"
        serialized = json.dumps(result)
        assert "secret-document" not in serialized and "not-a-real-token" not in serialized
        assert set(rows[0]) == {"plugin_id", "host_kind", "workspace_kind", "instance_id", "stage", "error_type", "error_code"}
        assert result["output"]["complete_health_report"] is False
        state["busy"] = state["cleanup_error"] = False
        if stage == "cleanup":
            # Failed cleanup is deliberately retained as unknown by this host;
            # only destruction retires it. Do not fake a successful drain.
            parent.deleteLater()
            qtbot.waitUntil(lambda: not isValid(host))
        else:
            host.shutdown()
            qtbot.waitUntil(lambda: host._drained)
        result = payload(remote(qtbot, lambda: client.call("plugins.runtime_diagnostics", {})))
        assert not any(row["instance_id"] == host.instance_id for row in result["output"]["records"])
    finally:
        state["busy"] = state["cleanup_error"] = False
        if isValid(host):
            host.shutdown()
        drain(qtbot, session)
