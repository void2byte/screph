"""The entry named screph is the only thing which Screph changes in the settings of Claude Code."""

import json
import os
import subprocess
import threading

import pytest

from ai_agent.external import claude_code_settings as module
from ai_agent.external.claude_code_settings import (
    SettingsOutcome, entry_text, find_entry, remove_entry, settings_path, write_entry,
)

ENTRY = {"command": "C:/Python/python.exe",
         "args": ["D:/Программы/Screph/ai_agent/external/client.py", "--data-dir", "D:/Мои данные/Screph", "--stdio"]}
EARLIER = {"type": "stdio", "command": "C:/old/python.exe", "env": {},
           "args": ["C:\\old\\Screph\\ai_agent\\external\\client.py", "--data-dir", "C:\\old\\ScrephData", "--stdio"]}
FOREIGN = {"command": "npx", "args": ["screph-of-somebody-else"], "env": {"TOKEN": "private-token"}}
REST = {"numStartups": 3, "oauthAccount": {"emailAddress": "private-address"}, "cost": 1e-7, "big": 12345678901234567890,
        "projects": {"C:/проект": {"history": ["строка\nс «кавычками»", "\ud83d"]}}, "tipsHistory": {}, "list": []}


@pytest.fixture
def settings(tmp_path):
    path = tmp_path / "Имя Фамилия" / ".claude.json"
    path.parent.mkdir()

    def write(**values):
        path.write_text(json.dumps({**REST, **values}, indent=2), encoding="utf-8")
        return path
    return write


def read(path):
    return json.loads(path.read_text(encoding="utf-8"))


def alone(path):
    """Neither a copy nor the lock stays beside the file."""
    return [item.name for item in path.parent.iterdir()] == [path.name]


@pytest.mark.parametrize("servers", [None, {}, {"mine": {"type": "http", "url": "http://localhost/"}, "другой": {}}])
def test_the_entry_appears_beside_the_others_and_nothing_else_changes(settings, servers):
    path = settings() if servers is None else settings(mcpServers=servers)
    assert write_entry(path, ENTRY) == SettingsOutcome("written")
    assert read(path) == {**REST, "mcpServers": {**(servers or {}), "screph": ENTRY}}
    assert '"D:/Мои данные/Screph"' in path.read_text(encoding="utf-8") and alone(path)
    before = path.read_bytes()
    assert write_entry(path, ENTRY) == find_entry(path, ENTRY) == SettingsOutcome("same")
    assert path.read_bytes() == before
    assert remove_entry(path) == SettingsOutcome("removed")
    assert read(path) == {**REST, "mcpServers": servers or {}} and alone(path)
    assert remove_entry(path) == find_entry(path, ENTRY) == SettingsOutcome("absent")


def test_defaults_added_by_claude_code_are_the_same_entry(settings):
    path = settings(mcpServers={"screph": {"type": "stdio", **ENTRY, "env": {}}})
    assert find_entry(path, ENTRY).status == "same"


@pytest.mark.parametrize("found", [EARLIER, FOREIGN, {**ENTRY, "env": {"A": "1"}}, "text"])
def test_a_different_entry_waits_for_the_person_who_saw_exactly_it(settings, found):
    path = settings(mcpServers={"screph": found, "mine": {}})
    before = path.read_bytes()
    assert write_entry(path, ENTRY) == SettingsOutcome("differs", found)
    assert write_entry(path, ENTRY, replacing={"command": "seen before"}).status == "differs"
    assert path.read_bytes() == before
    assert write_entry(path, ENTRY, replacing=found) == SettingsOutcome("written")
    assert read(path)["mcpServers"] == {"screph": ENTRY, "mine": {}}


def test_only_an_entry_of_screph_is_removed_without_a_question(settings):
    assert remove_entry(settings(mcpServers={"screph": EARLIER})).status == "removed"
    path = settings(mcpServers={"screph": FOREIGN})
    before = path.read_bytes()
    assert remove_entry(path) == SettingsOutcome("differs", FOREIGN)
    assert path.read_bytes() == before
    assert remove_entry(path, approved=FOREIGN).status == "removed"
    assert read(path) == {**REST, "mcpServers": {}}


def test_values_which_can_be_keys_are_not_shown():
    text = entry_text(FOREIGN)
    assert "private-token" not in text and '"TOKEN": "…"' in text and "screph-of-somebody-else" in text


@pytest.mark.parametrize("content", [
    b"", b"{private-address", b"[]", b'{"mcpServers": []}', b"\xff\xfe{}", b"[" * 100_000, b'{"a": NaN}'],
    ids=["empty", "broken", "list", "servers_list", "utf16", "deep", "not_a_number"])
def test_a_file_which_is_not_understood_is_left_alone(settings, content, caplog):
    path = settings()
    path.write_bytes(content)
    assert write_entry(path, ENTRY) == SettingsOutcome("unreadable")
    assert path.read_bytes() == content and alone(path) and not caplog.records


def test_a_missing_file_is_not_created(tmp_path):
    path = tmp_path / ".claude.json"
    for outcome in (write_entry(path, ENTRY), remove_entry(path), find_entry(path, ENTRY)):
        assert outcome == SettingsOutcome("missing")
    assert not list(tmp_path.iterdir())


@pytest.mark.parametrize("real", [True, False])
def test_a_link_instead_of_the_file_is_refused(settings, tmp_path, monkeypatch, real):
    path = settings()
    link = tmp_path / ".claude.json"
    if real:
        try:
            link.symlink_to(path)
        except OSError:
            pytest.skip("links need a right which this account does not have")
    else:
        link = path
        monkeypatch.setattr(type(path), "is_symlink", lambda item: item == link)
    before = path.read_bytes()
    assert write_entry(link, ENTRY) == remove_entry(link) == SettingsOutcome("link")
    assert link.is_symlink() and path.read_bytes() == before


def test_a_file_changed_meanwhile_is_read_again(settings, monkeypatch):
    path = settings(mcpServers={})
    locked, changes = module._locked, iter([{"mine": {}}, {"mine": {}, "second": {}}])

    def meanwhile(*args):
        servers = next(changes, None)
        if servers is not None:
            settings(mcpServers=servers)
        return locked(*args)
    monkeypatch.setattr(module, "_locked", meanwhile)
    assert write_entry(path, ENTRY).status == "written"
    assert read(path)["mcpServers"] == {"mine": {}, "second": {}, "screph": ENTRY} and alone(path)
    changes = iter({"number": {"n": number}} for number in range(1000))
    assert remove_entry(path).status == "absent"  # the other writer has dropped the entry
    monkeypatch.setattr(module, "_locked", lambda *args: (
        settings(mcpServers={"screph": ENTRY, **next(changes)}), locked(*args))[1])
    settings(mcpServers={"screph": ENTRY})
    assert remove_entry(path) == SettingsOutcome("busy")
    assert read(path)["mcpServers"]["screph"] == ENTRY and alone(path)


def test_the_lock_of_claude_code_is_respected_and_an_abandoned_one_is_taken_over(settings, monkeypatch):
    path = settings()
    lock = path.with_name(".claude.json.lock")
    lock.mkdir()
    before = path.read_bytes()
    monkeypatch.setattr(module, "LOCK_WAIT_SECONDS", 0.3)
    assert write_entry(path, ENTRY) == SettingsOutcome("busy")
    assert path.read_bytes() == before and lock.exists()
    monkeypatch.setattr(module, "LOCK_WAIT_SECONDS", 60)
    released = threading.Timer(0.3, lock.rmdir)
    released.start()
    assert write_entry(path, ENTRY).status == "written" and alone(path)
    lock.mkdir()
    os.utime(lock, (1, 1))
    assert remove_entry(path).status == "removed" and alone(path)


def test_cancelling_leaves_the_file_as_it_was(settings):
    path = settings()
    path.with_name(".claude.json.lock").mkdir()
    before = path.read_bytes()

    class Closed(Exception):
        pass

    def checkpoint():
        raise Closed
    with pytest.raises(Closed):
        write_entry(path, ENTRY, checkpoint=checkpoint)
    path.with_name(".claude.json.lock").rmdir()
    assert path.read_bytes() == before and alone(path)


def test_a_file_which_cannot_be_replaced_is_reported(settings, monkeypatch):
    path = settings()
    before = path.read_bytes()
    monkeypatch.setattr(module.time, "sleep", lambda _seconds: None)
    monkeypatch.setattr(module.os, "replace", lambda *_: (_ for _ in ()).throw(PermissionError()))
    assert write_entry(path, ENTRY) == SettingsOutcome("denied")
    assert path.read_bytes() == before and alone(path)


@pytest.mark.skipif(os.name != "nt", reason="Windows tells a refused file from a used name only by the attempt")
def test_a_folder_which_takes_no_new_files_is_an_answer_and_not_an_endless_search(settings):
    path = settings()
    before, outcomes = path.read_bytes(), []

    def rule(*arguments):
        subprocess.run(["icacls", str(path.parent), *arguments], check=True, capture_output=True,
                       creationflags=subprocess.CREATE_NO_WINDOW)
    rule("/deny", f"{os.environ['USERNAME']}:(WD)")
    try:
        writer = threading.Thread(target=lambda: outcomes.append(write_entry(path, ENTRY)), daemon=True)
        writer.start()
        writer.join(30)
        assert outcomes == [SettingsOutcome("denied")]
    finally:
        rule("/remove:d", os.environ["USERNAME"])
    assert path.read_bytes() == before and alone(path)


def test_while_the_lock_is_awaited_no_second_file_holds_the_account(settings, monkeypatch):
    path, beside = settings(), []
    locked = module._locked

    def waiting(*args):
        beside.extend(item.read_bytes() for item in path.parent.iterdir() if item != path)
        return locked(*args)
    monkeypatch.setattr(module, "_locked", waiting)
    assert write_entry(path, ENTRY).status == "written"
    assert beside == [b""] and alone(path)


def test_projects_with_their_own_entry_are_counted(settings):
    projects = {"C:/one": {"mcpServers": {"screph": FOREIGN}}, "C:/two": {"mcpServers": {"screph": ENTRY, "mine": {}}},
                "C:/other": {"mcpServers": {"mine": {}}}, "C:/none": {}, "C:/odd": [], "C:/odder": {"mcpServers": None}}
    path = settings(projects=projects)
    assert write_entry(path, ENTRY) == SettingsOutcome("written", projects=2)
    assert find_entry(path, ENTRY) == SettingsOutcome("same", projects=2)
    assert remove_entry(path) == SettingsOutcome("removed", projects=2)
    assert read(path) == {**REST, "projects": projects, "mcpServers": {}}


def test_access_rights_stay(settings):
    path = settings()
    if os.name != "nt":
        path.chmod(0o640)
        assert write_entry(path, ENTRY).status == "written"
        assert path.stat().st_mode & 0o777 == 0o640
        return
    import win32security as security

    def rights():
        part = security.DACL_SECURITY_INFORMATION
        return security.ConvertSecurityDescriptorToStringSecurityDescriptor(
            security.GetFileSecurity(str(path), part), 1, part)

    def grant(*arguments):
        subprocess.run(["icacls", str(path), *arguments], check=True, capture_output=True,
                       creationflags=subprocess.CREATE_NO_WINDOW)
        return rights()
    inherited = grant("/reset")  # as in a home folder: the rights of the folder
    assert write_entry(path, ENTRY).status == "written" and rights() == inherited
    closed = grant("/inheritance:r", "/grant:r", f"{os.environ['USERNAME']}:F")
    assert closed != inherited
    assert remove_entry(path).status == "removed" and rights() == closed


def test_the_file_is_the_one_claude_code_reads(tmp_path):
    home, other = tmp_path / "home", tmp_path / "other"
    assert settings_path({}, home) == home / ".claude.json"
    assert settings_path({"CLAUDE_CONFIG_DIR": str(other)}, home) == other / ".claude.json"
    (home / ".claude").mkdir(parents=True)
    (home / ".claude/.config.json").touch()
    assert settings_path({}, home) == home / ".claude/.config.json"
    assert settings_path({"CLAUDE_CONFIG_DIR": str(other)}, home) == other / ".claude.json"
