"""One permanent command connects any agent: what the window writes, checks and shows."""

from datetime import datetime
import json
import os
from pathlib import Path
import subprocess
import sys
import threading
import time
import tomllib
from types import SimpleNamespace

import pytest
from PySide6.QtCore import QObject, Signal
from PySide6.QtWidgets import QApplication, QPushButton

from ai_agent.external import activity as activity_module
from ai_agent.external.access import ACCESS_KEY
from ai_agent.external import agent_command as command_module
from ai_agent.external import claude_code_settings, connection_dialog as module, discovery, shared_workspace
from ai_agent.external.agent_command import agent_command, check_agent_command, refresh_codex_workspace
from ai_agent.external.connection_dialog import CLAUDE, CODEX, OTHER, ApplicationConnectionDialog
from ai_agent.external.control_catalog import control_catalog
from runtime.agent_hosts.mcp_server import McpClient, McpToolSpec
from settings_modules.change_history import get_settings_history
from settings_modules.settings_manager import SettingsManager
from ui_common.agent_dialogs import AgentDialogRegistry
from ui_common.widget_events import unwatch_widget_events
from tests.test_agent_external_client import LoopbackApplication, PATIENCE

INSTANCE = "a" * 32


@pytest.fixture
def data(tmp_path, monkeypatch):
    """The data folder of this Screph and the home of the person, both with spaces and Cyrillic letters."""
    data = tmp_path / "Мои данные" / "Screph Data"
    data.mkdir(parents=True)
    monkeypatch.setenv("SCREPH_CONFIG_DIR", str(data))
    home = tmp_path / "Имя Фамилия"
    home.mkdir()
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(home))
    monkeypatch.setattr(command_module, "CHECK_SECONDS", PATIENCE)
    return SimpleNamespace(root=data, settings=home / ".claude.json")


@pytest.fixture
def screph(data):
    directory = discovery.create_application_directory(data.root)
    application = LoopbackApplication(directory, identity=INSTANCE)
    (directory / "application.json").write_text(json.dumps(
        {"instance_id": INSTANCE, "pid": os.getpid(), "ui_ready": True, "discovery_version": 1}), encoding="utf-8")
    yield application
    application.close()


class Access(QObject):
    changed = Signal()

    def __init__(self):
        super().__init__()
        self.state, self.error = "available", False

    @property
    def instance_id(self):
        return INSTANCE if self.state == "available" else ""

    def enable(self):
        self.state = "available"
        self.changed.emit()

    def disable(self):
        self.state = "disconnected"
        self.changed.emit()


@pytest.fixture
def window(data, tmp_path, monkeypatch):
    app = QApplication.instance() or QApplication([])
    activity = activity_module.ExternalAgentActivity()
    monkeypatch.setattr(activity_module, "_activity", activity)
    monkeypatch.setattr(module, "check_agent_command", lambda _command, instance_id, _checkpoint: "works")
    settings = SettingsManager(str(tmp_path / "settings.json"))
    dialog = ApplicationConnectionDialog(Access(), settings_manager=settings)

    def settle():
        deadline = time.monotonic() + PATIENCE
        while dialog.jobs.is_running or dialog._question_pause.isActive():
            assert time.monotonic() < deadline
            app.processEvents()
            time.sleep(0.005)

    def press(button):
        assert button.isVisible() and button.isEnabled()
        button.click()
        settle()
        return dialog.status_label.text()
    dialog.show()
    settle()
    yield SimpleNamespace(app=app, dialog=dialog, settings=settings, activity=activity, settle=settle, press=press)
    settle()
    dialog.close()


def written(data):
    return json.loads(data.settings.read_text(encoding="utf-8"))["mcpServers"]


# -- the command

def test_the_recorded_command_is_the_same_after_a_restart_and_starts_without_screph(data):
    command = agent_command()
    assert command == agent_command() == {"command": str(Path(sys.executable).resolve()), "args": [
        str(Path(discovery.__file__).with_name("client.py")), "--data-dir", str(data.root.resolve()), "--stdio"]}
    assert claude_code_settings.own_entry(command)
    answer = subprocess.run([command["command"], *command["args"]], input=json.dumps(
        {"jsonrpc": "2.0", "id": 1, "method": "ping"}).encode() + b"\n", capture_output=True, timeout=PATIENCE)
    assert answer.returncode == 0 and json.loads(answer.stdout)["result"] == {}


def test_a_check_tells_a_command_which_does_not_start_from_one_which_is_not_answered(
        data, screph, monkeypatch, tmp_path, caplog):
    command = agent_command()
    assert check_agent_command(command, INSTANCE) == "works"
    assert not any(call.session for call in screph.calls)  # it is not shown as a connected agent
    assert check_agent_command(command, "b" * 32) == "failed"
    assert check_agent_command({**command, "command": str(tmp_path / "no python.exe")}, INSTANCE) == "not_started"
    broken = tmp_path / "broken.py"  # as python.exe of an environment whose own Python was removed
    broken.write_text("raise SystemExit(103)", encoding="utf-8")
    assert check_agent_command({**command, "args": [str(broken), *command["args"][1:]]}, INSTANCE) == "not_started"
    assert "103" in caplog.text
    silent = tmp_path / "silent.py"
    silent.write_text("import time\ntime.sleep(600)", encoding="utf-8")
    monkeypatch.setattr(command_module, "CHECK_SECONDS", 1)
    assert check_agent_command({**command, "args": [str(silent), *command["args"][1:]]}, INSTANCE) == "timeout"

    class Quit(Exception):
        pass

    def checkpoint():
        raise Quit
    with pytest.raises(Quit):
        check_agent_command(command, INSTANCE, checkpoint)


def test_a_check_tells_that_an_agent_must_choose_among_several_applications(data, screph):
    directory = discovery.create_application_directory(data.root)
    second = LoopbackApplication(directory, identity="b" * 32)
    (directory / "application.json").write_text(json.dumps(
        {"instance_id": "b" * 32, "pid": os.getpid(), "ui_ready": True, "discovery_version": 1}), encoding="utf-8")
    try:
        assert check_agent_command(agent_command(), INSTANCE) == "several"
    finally:
        second.close()
    assert check_agent_command(agent_command(), INSTANCE) == "works"


# -- the folder of Codex

def test_the_prepared_folder_follows_the_catalog_and_the_command(data, monkeypatch):
    folder = shared_workspace.application_workspace_path()
    refresh_codex_workspace()
    assert not folder.exists()  # nobody has asked for it
    assert command_module.prepare_codex_workspace(agent_command()) == folder
    config = folder / ".codex/config.toml"

    def server():
        return tomllib.loads(config.read_text(encoding="utf-8"))["mcp_servers"]["screph"]
    first = server()
    assert {key: first[key] for key in ("command", "args")} == agent_command()
    assert first["tool_timeout_sec"] == 180 and first["startup_timeout_sec"] == 15 and first["required"]
    names = {tool.name for tool in control_catalog()} | {"screph_app_instances", "screph_app_connect"}
    assert first["tools"] == {name: {"approval_mode": "approve"} for name in names}
    assert sorted(item.name for item in folder.iterdir()) == [".codex", ".git", "AGENTS.md"]
    assert "screph_app_status" in (folder / "AGENTS.md").read_text(encoding="utf-8")

    writes, write = [], shared_workspace.os.replace
    monkeypatch.setattr(shared_workspace.os, "replace", lambda *names: (writes.append(names[1].name), write(*names)))
    refresh_codex_workspace()
    assert not writes and server() == first
    monkeypatch.setattr(command_module, "control_catalog", lambda: [McpToolSpec("screph_app_new", "New", {})])
    monkeypatch.setattr(command_module, "resolve_external_python", lambda _settings: Path("D:/Новый Python/python.exe"))
    refresh_codex_workspace()
    assert writes == ["config.toml"]
    assert "screph_app_new" in server()["tools"] and server()["command"] == str(Path("D:/Новый Python/python.exe"))


# -- the window

def test_claude_code_is_connected_with_one_press_and_disconnected_with_another(window, data, screph, monkeypatch):
    monkeypatch.setattr(module, "check_agent_command", check_agent_command)
    data.settings.write_text('{\n  "numStartups": 3,\n  "mcpServers": {\n    "mine": {}\n  }\n}', encoding="utf-8")
    dialog = window.dialog
    shown = dialog.details.toPlainText()
    assert dialog.agent == CLAUDE and str(data.settings) in shown
    assert claude_code_settings.entry_text(agent_command()) in shown and "numStartups" not in shown
    status = window.press(dialog.action_button)
    assert written(data) == {"mine": {}, "screph": agent_command()}
    assert "Записано. Начните новый сеанс Claude Code" in status and "Screph отвечает" in status
    assert "уже записана" in window.press(dialog.action_button)

    window.activity.client_signal(McpClient("claude-code", "1" * 32), "alive")
    window.app.processEvents()
    assert dialog.connected_label.text() == f"Claude Code на связи с {datetime.now():%H:%M}"

    assert "Раздел убран" in window.press(dialog.remove_button)
    assert written(data) == {"mine": {}}


def test_a_section_lost_to_a_running_session_is_told(window, data):
    data.settings.write_text('{"mcpServers": {}}', encoding="utf-8")
    window.press(window.dialog.action_button)
    data.settings.write_text('{"mcpServers": {}}', encoding="utf-8")
    assert "снова нет" in window.press(window.dialog.check_button)
    assert "Записано" in window.press(window.dialog.action_button) and "screph" in written(data)


@pytest.mark.parametrize("start", ["action_button", "remove_button"])
@pytest.mark.parametrize("decision, left", [
    ("keep_button", "foreign"), ("action_button", "ours"), ("remove_button", "nothing")])
def test_a_foreign_section_is_shown_and_stays_until_the_person_decides(window, data, start, decision, left):
    foreign = {"command": "npx", "env": {"TOKEN": "private-token"}}
    data.settings.write_text(json.dumps({"mcpServers": {"screph": foreign}}), encoding="utf-8")
    dialog = window.dialog
    assert "другой раздел screph" in window.press(getattr(dialog, start))
    assert written(data) == {"screph": foreign} and not dialog.check_button.isVisible()
    shown = dialog.details.toPlainText()
    assert '"npx"' in shown and "private-token" not in shown and claude_code_settings.entry_text(agent_command()) in shown
    window.press(getattr(dialog, decision)) if decision != "keep_button" else dialog.keep_button.click()
    assert written(data) == {"foreign": {"screph": foreign}, "ours": {"screph": agent_command()}, "nothing": {}}[left]
    assert not dialog.keep_button.isVisible() and dialog.check_button.isVisible()


def test_a_double_click_does_not_decide_about_a_foreign_section(window, data, monkeypatch):
    foreign = {"command": "npx"}
    data.settings.write_text(json.dumps({"mcpServers": {"screph": foreign}}), encoding="utf-8")
    monkeypatch.setattr(QApplication, "doubleClickInterval", lambda: 2000)
    dialog = window.dialog
    for button in (dialog.action_button, dialog.remove_button):
        button.click()
        deadline = time.monotonic() + PATIENCE
        while dialog.jobs.is_running:
            assert time.monotonic() < deadline
            window.app.processEvents()
        assert dialog.keep_button.isEnabled() and "другой раздел" in dialog.status_label.text()
        button.click()  # the second press of the same double click
        window.settle()
        assert written(data) == {"screph": foreign} and dialog.keep_button.isVisible() and button.isEnabled()
        dialog.keep_button.click()


def test_projects_with_their_own_section_are_told(window, data):
    project = {"C:/work": {"mcpServers": {"screph": {"command": "old"}}}}
    data.settings.write_text(json.dumps({"projects": project}), encoding="utf-8")
    dialog = window.dialog
    for button in (dialog.action_button, dialog.check_button, dialog.remove_button):
        status = window.press(button)
        assert "у проектов: 1." in status and "C:/work" not in status and "не подключатся" not in status
    data.settings.write_text("{}", encoding="utf-8")
    window.press(dialog.action_button)
    assert "не подключатся" in window.press(dialog.remove_button) and "проект" not in dialog.status_label.text()


@pytest.mark.parametrize("content, words", [(None, "один раз"), (b"{private-text", "не удалось разобрать")])
def test_an_unusable_file_is_explained_and_stays(window, data, content, words, caplog):
    if content is not None:
        data.settings.write_bytes(content)
    status = window.press(window.dialog.action_button)
    assert words in status and "private-text" not in status + caplog.text
    assert data.settings.exists() == (content is not None)
    assert content is None or data.settings.read_bytes() == content


def test_a_window_closed_during_the_write_still_finishes_it(window, data, monkeypatch):
    data.settings.write_text("{}", encoding="utf-8")
    entered, release, replace = threading.Event(), threading.Event(), claude_code_settings._replace

    def held(*args):
        entered.set()
        assert release.wait(PATIENCE)
        return replace(*args)
    monkeypatch.setattr(claude_code_settings, "_replace", held)
    dialog = window.dialog
    dialog.action_button.click()
    assert entered.wait(PATIENCE)
    assert not dialog.action_button.isEnabled() and dialog.status_label.text() == "Записываю…"
    dialog.agent_buttons[CODEX].click()
    assert dialog.status_label.isHidden()  # the write belongs to the other agent
    dialog.close()
    release.set()
    window.settle()
    assert written(data) == {"screph": agent_command()}
    dialog.agent_buttons[CLAUDE].click()
    dialog.show()
    window.settle()
    assert "Записано" in dialog.status_label.text()


def test_codex_gets_its_folder_and_a_draft(window, data, monkeypatch):
    opened = []
    monkeypatch.setattr("runtime.agent_hosts.codex.desktop.open_workspace",
                        lambda folder, *, prompt: opened.append((folder, prompt)))
    monkeypatch.setattr(module.os, "name", "nt")
    dialog = window.dialog
    dialog.agent_buttons[CODEX].click()
    folder = shared_workspace.application_workspace_path()
    assert str(folder) in dialog.details.toPlainText() and not dialog.remove_button.isVisible()
    status = window.press(dialog.action_button)
    assert opened[0][0] == folder and "Screph" in opened[0][1]
    assert "открыта в Codex" in status and "Screph отвечает" in status
    monkeypatch.setattr("runtime.agent_hosts.codex.desktop.open_workspace", lambda *_, **__: 1 / 0)
    assert "Откройте её в Codex сами" in window.press(dialog.action_button)
    assert not data.settings.exists()


def test_another_agent_gets_the_command_to_copy(window, data):
    dialog = window.dialog
    dialog.agent_buttons[OTHER].click()
    shown = dialog.details.toPlainText()
    assert agent_command()["command"] in shown and "\n--stdio\n" in shown
    assert "Скопировано" in window.press(dialog.action_button)
    assert json.loads(QApplication.clipboard().text()) == {"mcpServers": {"screph": agent_command()}}
    assert not data.settings.exists()


def test_without_python_the_recorded_section_can_only_be_removed(window, data, monkeypatch):
    def unavailable(_settings):
        raise RuntimeError("no Python")
    dialog = window.dialog
    data.settings.write_text("{}", encoding="utf-8")
    window.press(dialog.action_button)
    resolve = command_module.resolve_external_python
    monkeypatch.setattr(command_module, "resolve_external_python", unavailable)
    dialog.close()
    dialog.show()
    window.settle()
    assert "Компоненты и среды" in dialog.status_label.text() and not dialog.action_button.isEnabled()
    assert dialog.details.toPlainText() == f"Файл:\n{data.settings}"
    status = window.press(dialog.remove_button)
    assert "Раздел убран" in status and "Компоненты и среды" in status and written(data) == {}
    data.settings.write_text('{"mcpServers": {"screph": {"command": "npx"}}}', encoding="utf-8")
    window.press(dialog.remove_button)
    assert '"npx"' in dialog.details.toPlainText() and not dialog.action_button.isEnabled()
    dialog.keep_button.click()
    monkeypatch.setattr(command_module, "resolve_external_python", resolve)
    assert "Компоненты и среды" not in window.press(dialog.check_button) and dialog.keep_button.isVisible()


def test_unstartable_command_points_to_the_python_settings(window, monkeypatch):
    monkeypatch.setattr(module, "check_agent_command", lambda *_: "not_started")
    status = window.press(window.dialog.check_button)
    assert "Команда не запускается" in status and "Компоненты и среды" in status


def test_a_missing_program_file_is_not_blamed_on_python(window, monkeypatch, tmp_path):
    monkeypatch.setattr("ai_agent.external.handoff.SIDECARS", ("no such file.py",))
    status = window.press(window.dialog.check_button)
    assert "нет файлов подключения" in status and "Python" not in status


def test_another_python_is_noticed_while_the_window_is_open(window, data, monkeypatch):
    def choose(name):
        python = str(Path(f"D:/{name}/python.exe"))
        monkeypatch.setattr(command_module, "resolve_external_python", lambda _settings: python)
        return python
    dialog = window.dialog
    data.settings.write_text("{}", encoding="utf-8")
    first = choose("first")
    status = window.press(dialog.action_button)  # the person has seen another command
    assert "Команда изменилась" in status and "mcpServers" not in json.loads(data.settings.read_text(encoding="utf-8"))
    assert json.dumps(first) in dialog.details.toPlainText()
    assert "Записано" in window.press(dialog.action_button) and written(data)["screph"]["command"] == first

    second = choose("second")
    dialog.present()  # asked for again from the settings, where the other Python was chosen
    window.settle()
    assert json.dumps(second) in dialog.details.toPlainText() and "Команда изменилась" in dialog.status_label.text()
    third, checked = choose("third"), []
    monkeypatch.setattr(module, "check_agent_command", lambda command, *_: checked.append(command["command"]) or "works")
    status = window.press(dialog.check_button)
    assert checked == [third] and "другой раздел screph" in status  # the recorded one is out of date
    window.press(dialog.action_button)
    assert written(data)["screph"]["command"] == third


def test_a_window_opened_again_during_a_check_still_finds_the_command(window, data, monkeypatch):
    entered, release = threading.Event(), threading.Event()

    def held(*_):
        entered.set()
        assert release.wait(PATIENCE)
        return "works"
    monkeypatch.setattr(module, "check_agent_command", held)
    dialog = window.dialog
    dialog.check_button.click()
    assert entered.wait(PATIENCE)
    dialog.close()
    python = str(Path("D:/other/python.exe"))
    monkeypatch.setattr(command_module, "resolve_external_python", lambda _settings: python)
    dialog.show()
    release.set()
    window.settle()
    assert json.dumps(python) in dialog.details.toPlainText()


def test_a_failed_connection_is_told_and_a_check_does_not_blame_the_command(window, data):
    data.settings.write_text("{}", encoding="utf-8")
    dialog = window.dialog
    dialog.connection.disable()
    assert "не запустилось" in dialog.access_label.text() and dialog.access_button.text() == "Запустить снова"
    assert "подключение агентов к этой Screph не запущено" in window.press(dialog.action_button)
    dialog.access_button.click()
    assert dialog.connection.state == "available" and dialog.access_button.text() == "Закрыть доступ"
    assert "не запущено" not in dialog.status_label.text()


def test_the_access_button_does_what_it_says(window):
    dialog, settings = window.dialog, window.settings
    assert dialog.access_button.text() == "Закрыть доступ"
    settings.set_setting(ACCESS_KEY, False)  # taken over from the file: another Screph has closed the access
    dialog.access_button.click()
    assert settings.get_setting(ACCESS_KEY) is False and dialog.access_button.text() == "Открыть доступ"
    dialog.access_button.click()
    assert settings.get_setting(ACCESS_KEY) is True and dialog.access_button.text() == "Закрыть доступ"


def test_an_access_which_could_not_be_saved_is_closed_all_the_same(window, monkeypatch):
    dialog, settings, told = window.dialog, window.settings, []
    window.activity.access_changed.connect(lambda: told.append(settings.get_setting(ACCESS_KEY)))

    def no_room(**_values):
        raise OSError("no room on the disk")
    with monkeypatch.context() as broken:
        broken.setattr(settings, "_publish_session", no_room)
        broken.setattr("settings_modules.settings_manager.report_settings_persistence_failure", lambda **_values: None)
        dialog.access_button.click()
    assert told == [False] and dialog.access_button.text() == "Открыть доступ"  # so the work of the agents stops
    assert "закрыт" in dialog.access_label.text() and "Не удалось сохранить" in dialog.access_label.text()
    dialog.access_button.click()
    assert told == [False, True] and "Не удалось" not in dialog.access_label.text()


def test_the_history_of_the_settings_says_who_has_switched_the_access(window):
    window.dialog.access_button.click()
    assert get_settings_history(window.settings).list_changes(actor="user")[0]["changes"][0]["key"] == ACCESS_KEY


def test_neither_enter_nor_another_agent_can_press_the_buttons(window):
    dialog = window.dialog
    assert not any(button.isDefault() or button.autoDefault() for button in dialog.findChildren(QPushButton))
    registry = AgentDialogRegistry(window.app)
    try:
        row = next(row for row in registry.list_dialogs()["dialogs"] if row["title"] == "Подключить агента")
        assert row["human_only"] and all(action["human_only"] for action in row["actions"])
    finally:
        unwatch_widget_events(window.app, registry)
        registry.deleteLater()
