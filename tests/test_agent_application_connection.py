"""The connection of external agents to one running Screph, and the recorded command which uses it."""
import json
import subprocess
from threading import Event, Thread, get_ident
import time
from types import SimpleNamespace

import pytest
from PySide6.QtCore import QObject, Signal
from PySide6.QtWidgets import QApplication

from ai_agent.external.access import ACCESS_KEY
from ai_agent.external.activity import external_agent_activity
from ai_agent.external.agent_command import agent_command
from ai_agent.external.application_connection import ApplicationConnection
from ai_agent.external.client import ScrephClient
from ai_agent.external.connection import ConnectionError
from ai_agent.external.connection_dialog import ApplicationConnectionDialog
from tests.test_agent_external_client import PATIENCE, StdioClient


@pytest.fixture
def screph(tmp_path, monkeypatch):
    """A program without windows: only what the access needs of it."""
    monkeypatch.setenv("SCREPH_CONFIG_DIR", str(tmp_path / "Мои данные"))
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(tmp_path))
    application = QObject()
    application.app = QApplication.instance() or QApplication([])
    application.agent_control = application.settings_manager = None
    connection = ApplicationConnection(application)

    def until(condition):
        deadline = time.monotonic() + PATIENCE
        while not condition():
            assert time.monotonic() < deadline
            application.app.processEvents()
            time.sleep(0.005)

    def remote(callback):
        """What a program outside does, while this one goes on with its events."""
        answers = []

        def run():
            try:
                answers.append((callback(), None))
            except Exception as error:
                answers.append((None, error))
        Thread(target=run, daemon=True).start()
        until(lambda: answers)
        value, error = answers[0]
        if error is not None:
            raise error
        return value
    yield SimpleNamespace(application=application, connection=connection, until=until, remote=remote)
    connection.disable()
    until(lambda: connection.state == "disconnected")


def test_opened_again_the_access_is_another_instance(screph):
    connection, application = screph.connection, screph.application
    assert connection.state == "disconnected" and connection.instance_id == ""
    connection.enable()
    assert connection.state == "starting" and connection.instance_id == ""
    screph.until(lambda: connection.state == "available")
    first, descriptor = connection.instance_id, application.agent_control.descriptor

    def status(path):
        return json.loads(screph.remote(lambda: ScrephClient(path).tool("screph_app_status"))["content"][0]["text"])
    assert status(descriptor)["instance_id"] == first and status(descriptor)["ui_ready"]
    connection.enable()
    assert connection.instance_id == first
    connection.disable()
    assert connection.state == "stopping" and not descriptor.exists() and connection.instance_id == ""
    connection.enable()  # not before the former access is gone
    assert connection.state == "stopping"
    screph.until(lambda: connection.state == "disconnected")
    with pytest.raises(ConnectionError):
        ScrephClient(descriptor).tool("screph_app_status")
    connection.enable()
    screph.until(lambda: connection.state == "available")
    assert connection.instance_id not in ("", first)


def test_an_agent_with_the_recorded_command_is_shown_and_its_access_is_closed_and_opened(
        screph, tmp_path, monkeypatch):
    """Acceptance S14 without a real agent: open the window, press once, start the client."""
    monkeypatch.setattr("ai_agent.external.agent_command.CHECK_SECONDS", PATIENCE)
    from settings_modules.settings_manager import SettingsManager
    connection = screph.connection
    manager = screph.application.settings_manager = SettingsManager(str(tmp_path / "settings.json"))
    connection.enable()
    screph.until(lambda: connection.state == "available")
    settings = tmp_path / ".claude.json"
    settings.write_text("{}", encoding="utf-8")
    dialog = ApplicationConnectionDialog(connection, settings_manager=manager)
    dialog.show()
    screph.until(lambda: not dialog.jobs.is_running)
    calls = external_agent_activity().snapshot()["calls"]
    dialog.action_button.click()
    screph.until(lambda: not dialog.jobs.is_running)
    assert "Screph отвечает" in dialog.status_label.text()
    # The check is not an agent and not its work.
    assert not external_agent_activity().sessions() and external_agent_activity().snapshot()["calls"] == calls
    entry = json.loads(settings.read_text(encoding="utf-8"))["mcpServers"]["screph"]
    assert entry == agent_command(manager)

    process = subprocess.Popen([entry["command"], *entry["args"]], stdin=subprocess.PIPE, stdout=subprocess.PIPE)

    def ask(request_id, method, **params):
        process.stdin.write(json.dumps({"jsonrpc": "2.0", "id": request_id, "method": method, "params": params}).encode() + b"\n")
        process.stdin.flush()

        def answer():
            while True:
                message = json.loads(process.stdout.readline())
                if message.get("id") == request_id:
                    return message
        answer = screph.remote(answer)
        assert "result" in answer, answer
        return answer["result"]

    def tool(request_id, name, **arguments):
        return json.loads(ask(request_id, "tools/call", name=name, arguments=arguments)["content"][0]["text"])
    try:
        # The first words of Claude Code 2.1. It is on the line before it calls anything.
        ask(1, "server/discover", _meta={
            "io.modelcontextprotocol/protocolVersion": "2026-07-28", "io.modelcontextprotocol/clientCapabilities": {},
            "io.modelcontextprotocol/clientInfo": {"name": "claude-code", "version": "2.1.354"}})
        screph.until(lambda: "на связи с " in dialog.connected_label.text())
        assert dialog.connected_label.text().startswith("Claude Code на связи с ")
        ask(0, "initialize", protocolVersion="2025-06-18", capabilities={}, clientInfo={"name": "claude-code", "version": "1"})
        assert tool(2, "screph_app_status")["instance_id"] == connection.instance_id
        dialog.access_button.click()
        assert not manager.get_setting(ACCESS_KEY) and "закрыт" in dialog.access_label.text()
        assert tool(3, "screph_app_status")["instance_id"] == connection.instance_id
        assert tool(4, "screph_app_skills", operation="list")["error_code"] == "agent.connected_agents_disabled"
        assert "на связи с " in dialog.connected_label.text()
        dialog.access_button.click()
        assert manager.get_setting(ACCESS_KEY) and "открыт" in dialog.access_label.text()
        assert tool(5, "screph_app_skills", operation="list").get("error_code") != "agent.connected_agents_disabled"
    finally:
        process.stdin.close()
        screph.remote(lambda: process.wait(PATIENCE))
        process.stdout.close()
        dialog.close()


def test_settings_entry_reaches_application_without_changing_settings(qtbot, tmp_path):
    from gui.main_window import MainWindow
    from settings_modules.settings_manager import SettingsManager
    class Host(QObject):
        external_agent_connection_requested = Signal()
    host = Host()
    host.settings_manager = SettingsManager(str(tmp_path / "settings.json"))
    host.open_llm_settings = lambda: None
    page = MainWindow._create_agent_settings_tab(host)
    qtbot.addWidget(page)
    called = []
    host.external_agent_connection_requested.connect(lambda: called.append(True))
    writes = []
    page.settings_changed.connect(writes.append)
    page.retranslate_ui()
    page.external_connection_button.click()
    assert called == [True] and writes == []
    page.skills_tab.cleanup()


class SlowTransport:
    def __init__(self):
        self.entered, self.release, self.exited, self.threads = Event(), Event(), Event(), []

    def __call__(self, **_options):
        self.threads.append(get_ident())
        return self

    def __enter__(self):
        self.entered.set()
        assert self.release.wait(PATIENCE)
        return self

    def __exit__(self, *_):
        self.exited.set()


def test_a_slow_start_is_off_the_gui_thread_and_closing_waits_for_it(screph, monkeypatch):
    import ai_agent.external.bootstrap as module
    transport = SlowTransport()
    monkeypatch.setattr(module, "AuthenticatedLoopbackMcpServer", transport)
    connection = screph.connection
    connection.enable()
    screph.until(transport.entered.is_set)
    assert len(transport.threads) == 1 and transport.threads[0] != get_ident()
    control = screph.application.agent_control
    connection.disable()
    assert connection.state == "stopping" and not control.cleanup_complete
    transport.release.set()
    screph.until(lambda: connection.state == "disconnected")
    assert transport.exited.is_set() and not control.descriptor.exists() and not connection.error


def test_an_access_which_did_not_open_is_reported_and_can_be_tried_again(screph, monkeypatch):
    import ai_agent.external.bootstrap as module
    connection = screph.connection
    with monkeypatch.context() as broken:
        broken.setattr(module, "AuthenticatedLoopbackMcpServer", lambda **_: 1 / 0)
        connection.enable()
        screph.until(lambda: connection.state == "disconnected")
    assert connection.error
    connection.enable()
    screph.until(lambda: connection.state == "available")
    assert not connection.error


def test_stop_before_transport_worker_enters_never_opens_endpoint(screph, tmp_path):
    from ai_agent.external.bootstrap import ApplicationControl
    directory = tmp_path / "not-started"
    directory.mkdir()
    control = ApplicationControl(screph.application, directory, start_transport=False)
    control.close()
    control.start_transport()
    screph.until(lambda: control.cleanup_complete)
    assert control.server is None and not control.descriptor.exists()
