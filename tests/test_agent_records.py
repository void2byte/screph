"""The record about Screph in the personal skills of agents: who gets it, whose it is, when it is offered."""

import json
from pathlib import Path
import re
import subprocess
import sys

import pytest
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication, QWidget

from ai_agent.external import agent_records, agent_records_dialog as dialog_module, client
from ai_agent.external.agent_records import (
    ABSENT, CURRENT, FOREIGN, OTHER, OUTDATED, find_records, remove_record, write_record)
from ai_agent.external.agent_records_dialog import OFFER_KEY, AgentRecordsStartup, open_agent_records
from ai_agent.settings_agents import ADD_KEY, ConnectedAgentsGroup
from settings_modules.settings_manager import SettingsManager

SKILL = Path("skills", "screph", "SKILL.md")


@pytest.fixture
def home(tmp_path, monkeypatch):
    """The person's home with Claude Code and Codex, and a data folder; both with spaces and Cyrillic letters."""
    home = tmp_path / "Имя Фамилия"
    for folder in (".claude", ".codex/skills"):
        (home / folder).mkdir(parents=True)
    data = tmp_path / "Мои данные"
    data.mkdir()
    monkeypatch.setenv("SCREPH_CONFIG_DIR", str(data))
    for variable in ("CLAUDE_CONFIG_DIR", "CODEX_HOME", "KIMI_CODE_HOME"):
        monkeypatch.delenv(variable, raising=False)
    monkeypatch.setattr(Path, "home", classmethod(lambda _cls: home))
    return home


@pytest.fixture
def settings(tmp_path):
    return SettingsManager(str(tmp_path / "settings.json"))


@pytest.fixture
def window(qtbot, home):
    widget = QWidget()
    qtbot.addWidget(widget)
    return widget


def states(view):
    return {record.agent: record.state for record in view.records}


def add_all(view):
    for record in view.records:
        assert write_record(record, view.text)


def test_the_record_is_short_and_its_command_reaches_screph(home):
    view = find_records()
    assert states(view) == {"Claude Code": ABSENT, "Codex": ABSENT}  # and nothing of the agents which are not here
    head, body = view.text.split("---\n")[1:]
    assert head.startswith("name: screph\n") and len(head) < 200 and len(view.text) < 1500
    # The guide and the program are where the record says.
    guide = Path(re.search("first: `(.+)`", body)[1])
    assert guide.is_file() and "screph_app_instructions" in guide.read_text(encoding="utf-8")
    start = re.findall('"([^"]+)"', body.split("repeat:")[1])
    assert len(start) == 2 and all(Path(item).is_file() for item in start)
    python, script, data = re.findall('"([^"]+)"', body.split("status")[0])
    answer = subprocess.run([python, script, "--data-dir", data, "--discover"], capture_output=True, timeout=60)
    assert json.loads(answer.stdout) == {"instances": []}


def test_a_record_is_written_kept_up_to_date_and_removed(home):
    add_all(find_records())
    view = find_records()
    assert set(states(view).values()) == {CURRENT}
    path = home / ".claude" / SKILL
    path.write_text(view.text.replace("repeat", "try again"), encoding="utf-8")
    assert states(find_records())["Claude Code"] == OUTDATED
    for record in find_records().records:
        assert remove_record(record, view.text)
    assert not path.parent.exists() and (home / ".codex/skills").is_dir()


def test_another_copy_of_screph_keeps_its_record_while_it_is_there(home, tmp_path, monkeypatch):
    add_all(find_records())
    second = tmp_path / "second data"
    second.mkdir()
    monkeypatch.setenv("SCREPH_CONFIG_DIR", str(second))
    assert set(states(find_records()).values()) == {OTHER}
    (tmp_path / "Мои данные").rmdir()
    assert set(states(find_records()).values()) == {OUTDATED}


def test_a_skill_of_the_same_name_which_screph_has_not_written_stays(home):
    path = home / ".claude" / SKILL
    path.parent.mkdir(parents=True)
    path.write_text("---\nname: screph\n---\nmine", encoding="utf-8")
    (home / ".codex" / SKILL.parent).mkdir()
    (home / ".codex" / SKILL.parent / "notes.txt").write_text("mine", encoding="utf-8")
    view = find_records()
    assert set(states(view).values()) == {FOREIGN}
    for record in view.records:
        assert not write_record(record, view.text) and not remove_record(record, view.text)
    assert path.read_text(encoding="utf-8").endswith("mine")


def test_the_window_shows_the_text_and_writes_only_to_the_chosen_agents(qtbot, window, home, settings):
    dialog = open_agent_records(window, settings)
    qtbot.waitUntil(lambda: dialog.view is not None and not dialog.jobs.is_running)
    assert dialog.text.toPlainText() == dialog.view.text
    assert str(dialog.view.agents_file) in dialog.phrase.text() and dialog.view.agents_file.name == "AGENTS.md"
    dialog.copy_button.click()
    assert QApplication.clipboard().text() == dialog.phrase.text()
    dialog.agents.topLevelItem(1).setCheckState(0, Qt.CheckState.Unchecked)
    dialog.add_button.click()
    qtbot.waitUntil(lambda: not dialog.jobs.is_running)
    assert (home / ".claude" / SKILL).is_file() and not (home / ".codex" / SKILL).exists()
    dialog.silent_checkbox.click()
    assert settings.get_setting(OFFER_KEY) is False
    dialog.remove_button.click()
    qtbot.waitUntil(lambda: not dialog.jobs.is_running)
    assert not (home / ".claude" / SKILL).exists()
    assert open_agent_records(window, settings) is dialog and dialog.silent_checkbox.isChecked()
    qtbot.waitUntil(lambda: not dialog.jobs.is_running)


@pytest.mark.parametrize("add, offer, shown, written", [
    (False, True, True, False), (False, False, False, False), (True, True, False, True)])
def test_the_start_offers_adds_or_keeps_silent(qtbot, window, home, settings, monkeypatch, add, offer, shown, written):
    opened = []
    monkeypatch.setattr(dialog_module, "open_agent_records", lambda *arguments: opened.append(arguments))
    settings.set_setting(ADD_KEY, add)
    settings.set_setting(OFFER_KEY, offer)
    startup = AgentRecordsStartup(window, settings)
    assert not startup.start()  # a copy with a data folder of its own asks nobody
    assert startup.start(environ={})
    qtbot.waitUntil(lambda: not startup.jobs.is_running)
    assert bool(opened) == shown and (home / ".codex" / SKILL).exists() == written


def test_the_start_corrects_an_old_record_without_a_question(qtbot, window, home, settings, monkeypatch):
    monkeypatch.setattr(dialog_module, "open_agent_records", lambda *_: pytest.fail("nothing is left to offer"))
    add_all(find_records())
    path = home / ".claude" / SKILL
    text = path.read_text(encoding="utf-8")
    path.write_text(text.replace("repeat", "try again"), encoding="utf-8")
    startup = AgentRecordsStartup(window, settings)
    startup.start(environ={})
    qtbot.waitUntil(lambda: not startup.jobs.is_running)
    assert path.read_text(encoding="utf-8") == text


def test_the_settings_switch_both_ways_and_open_the_search(qtbot, window, home, settings):
    group = ConnectedAgentsGroup(settings, window)
    assert group.offer_records_checkbox.isChecked() and not group.add_records_checkbox.isChecked()
    group.add_records_checkbox.click()
    assert settings.get_setting(ADD_KEY) is True and not group.offer_records_checkbox.isEnabled()
    group.records_button.click()
    dialog = window.findChild(dialog_module.AgentRecordsDialog)
    qtbot.waitUntil(lambda: not dialog.jobs.is_running)
    assert dialog.agents.topLevelItemCount() == 2


def test_a_terminal_gets_pictures_as_files_and_sends_json_without_quoting(tmp_path, monkeypatch, capsys):
    import io

    sent = []

    class Answer:
        def __init__(self, _descriptor):
            pass

        def tool(self, name, arguments):
            sent.append((name, arguments))
            return {"content": [{"type": "text", "text": "ok"},
                                {"type": "image", "mimeType": "image/png", "data": "iVBORw=="}]}
    monkeypatch.setattr(client, "ScrephClient", Answer)
    monkeypatch.setattr(sys, "stdin", type("In", (), {"buffer": io.BytesIO('\ufeff{"a": "ы"}'.encode())}))
    folder = tmp_path / "кадры"
    assert client.main(["--connection", "x", "tool", "screph_app_view", "--arguments", "-", "--images", str(folder)]) == 0
    assert sent == [("screph_app_view", {"a": "ы"})]
    picture = json.loads(capsys.readouterr().out)["content"][1]
    assert "data" not in picture and Path(picture["file"]).read_bytes() == b"\x89PNG"
    (tmp_path / "file").write_text("", encoding="utf-8")
    monkeypatch.setattr(sys, "stdin", type("In", (), {"buffer": io.BytesIO(b"{}")}))
    assert client.main(["--connection", "x", "tool", "t", "--arguments", "-", "--images", str(tmp_path / "file")]) == 3
