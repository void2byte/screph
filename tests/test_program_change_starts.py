"""Starts with received changes: which start is watched, what is blamed and what stays whole."""

from __future__ import annotations

import json
from pathlib import Path
import sys
from types import ModuleType, SimpleNamespace

import pytest

import main
from runtime.startup import session
from gui.program_changes.review import received_changes
from runtime.program_changes import startup
from runtime.program_changes.places import copy_dir
from runtime.program_changes.store import ChangeStore
from tests.program_change_support import DeveloperKey, payload, program_copy, replacing, requested

VIEW = {"window": "selector", "target": "widget", "path": "a/b", "operation": "hide", "value": None}


@pytest.fixture
def key():
    return DeveloperKey()


@pytest.fixture
def store(tmp_path, key):
    root = program_copy(tmp_path / "copy", {"demo/__init__.py": "", "demo/a.py": "V = 1\n", "demo/b.py": "V = 1\n"})
    return ChangeStore(root, folder=copy_dir(root, tmp_path / "config" / "changes"), trust=key.trust)


@pytest.fixture
def start(tmp_path, store, key, monkeypatch):
    """A new start in this process. One that did not finish has left its file, as a crash does."""
    def activate(*arguments, environ=None):
        if startup._start is not None:
            startup._start._stream.close()
        monkeypatch.setattr(sys, "meta_path", [item for item in sys.meta_path
                                               if type(item).__name__ != "ChangedModules"])
        monkeypatch.setattr(startup, "_current", None)
        monkeypatch.setattr(startup, "_start", None)
        environ = {} if environ is None else environ
        environ["SCREPH_CONFIG_DIR"] = str(tmp_path / "config")
        return startup.activate(["main.py", *arguments], root=store.root, environ=environ, trust=key.trust)

    yield activate
    if startup._start is not None:
        startup._start._stream.close()


def enabled(store, key, number=1, name="demo/a.py", **parts):
    data = key.sign(payload(requested(store, number=number), number=number, change_id=str(number) * 32,
                            modules=replacing(store, {name: "V = 2\n"}), **parts))
    return store.enable(store.receive(data)[0].id)


def no_space(*_arguments, **_options):
    raise OSError(28, "No space left on device")


# --- The whole change or nothing -------------------------------------------------------------------


def test_a_file_that_another_program_holds_stops_only_its_own_change(store, key, start):
    first, second = enabled(store, key, view=[VIEW]), enabled(store, key, 2, "demo/b.py")
    path = store.folder / "packages" / f"{second.package}.json"
    data = path.read_bytes()
    path.unlink()
    path.mkdir()  # it cannot be opened, as if an antivirus held it
    result = start()
    assert list(result.applied) == [first.id] and result.packages == (first.package,)
    assert result.refused == {second.id: ("package_unreadable", "")}
    assert startup._start is not None
    shown = received_changes(store, frozenset(result.applied), result.refused)
    assert [(item.running, item.problem) for item in shown] == [(True, None), (False, ("package_unreadable", ""))]

    path.rmdir()
    path.write_bytes(data)
    shown = received_changes(store, frozenset(result.applied), result.refused)
    assert shown[1].refused is None  # the next start takes it


def test_an_error_in_the_middle_leaves_nothing_in_force(store, key, start, monkeypatch):
    enabled(store, key, view=[VIEW])
    second = enabled(store, key, 2, "demo/b.py")
    read = ChangeStore.package

    def package(self, name):
        if name == second.package:
            raise PermissionError(13, "Permission denied")
        return read(self, name)

    monkeypatch.setattr(ChangeStore, "package", package)
    environ = {}
    result = start(environ=environ)
    assert (result.applied, result.packages, result.view_records()) == ({}, (), ())
    assert result.problem == "PermissionError" and environ[startup.PINNED] == "off"


# --- Failed starts -----------------------------------------------------------------------------------


def test_a_failure_that_could_not_be_saved_is_not_forgotten(store, key, start, monkeypatch):
    record = enabled(store, key)
    assert start().packages
    with monkeypatch.context() as patch:
        patch.setattr(ChangeStore, "_save", no_space)
        assert not start().packages  # the original program
    result = start()
    assert not result.packages and result.turned_off == (record.id,)
    assert list((store.folder / "starts").iterdir()) == []


@pytest.mark.parametrize("content", [b"", b"\0" * 68, b'["ab'], ids=["empty", "zeros", "cut"])
def test_a_start_whose_file_was_cut_short_counts_as_failed(store, key, start, content):
    record = enabled(store, key)
    (store.folder / "starts").mkdir()
    (store.folder / "starts" / "power-failure.json").write_bytes(content)
    result = start()
    assert not result.packages and result.turned_off == (record.id,)


def test_a_start_that_cannot_be_watched_runs_the_original_program(store, key, start, monkeypatch):
    record = enabled(store, key)
    with monkeypatch.context() as patch:
        patch.setattr(startup, "_lock", no_space)
        result = start()
    assert not result.applied and not result.packages
    assert result.refused == {record.id: ("storage_failed", "")}
    assert list((store.folder / "starts").iterdir()) == []
    assert start().packages  # nothing has failed, so nothing is blamed


# --- Which processes are the program itself ------------------------------------------------------------


def test_the_language_server_runs_with_the_set_of_the_program(store, key, start):
    record, environ = enabled(store, key), {}
    assert not start("--without-changes", environ=environ).packages
    assert not start("--codegen-python-lsp", environ=environ).packages
    environ = {}
    assert start(environ=environ).packages == (record.package,)
    store.disable(record.id)
    assert start("--codegen-python-lsp", environ=environ).packages == (record.package,)
    assert startup._start is None  # a child is not a trial of the change


@pytest.mark.parametrize("argument", ["--without-change", "--without", "--config-di=x"])
def test_a_shortened_option_is_not_taken_for_the_full_one(monkeypatch, argument):
    monkeypatch.setattr(sys, "argv", ["main.py", argument])
    arguments, unknown = main.parse_arguments()
    assert unknown == [argument] and not arguments.without_changes and arguments.config_dir is None


@pytest.fixture
def program(monkeypatch):
    """The real main() with a small stand-in for the window. It records what is said about the start."""
    events = []

    class Application:
        def __init__(self, *_arguments, **_options):
            events.append("application")

        def handle_oauth_callback(self, _uri):
            return SimpleNamespace(exit_code=0)

        def run(self):
            events.append("window")
            return 0

    window = ModuleType("gui.app")
    window.Application = Application
    monkeypatch.setitem(sys.modules, "gui.app", window)
    for name in ("setup_environment_mode", "register_exception_logger", "initialize_crash_reporting",
                 "shutdown_crash_reporting"):
        monkeypatch.setattr(session, name, lambda *_arguments, **_options: None)
    monkeypatch.setattr(session, "configure_startup_logging", lambda _arguments: (None, None))
    monkeypatch.setattr(session, "get_default_dev_server_supervisor", lambda: None)
    monkeypatch.setattr(main.program_changes, "finish_start",
                        lambda *, confirm=True: events.append(("finished", confirm)))

    def run(*arguments):
        monkeypatch.setattr(sys, "argv", ["main.py", "--mode", "prod", *arguments])
        assert main.main() == 0
        return events

    return run


def test_a_sign_in_process_says_nothing_about_the_changes(program):
    assert program("--oauth-callback", "screph://oauth/callback")[:2] == [("finished", False), "application"]


def test_the_trial_is_counted_from_the_working_window(program, monkeypatch):
    from PySide6.QtCore import QTimer

    timers = []
    monkeypatch.setattr(QTimer, "singleShot", lambda delay, action: timers.append((delay, action)))
    assert program() == ["application", "window", ("finished", True)]
    (delay, begin), = timers
    assert delay == 0  # runs with the event loop, however long the window was being built
    begin()
    assert timers[1] == (10_000, main.program_changes.finish_start)
