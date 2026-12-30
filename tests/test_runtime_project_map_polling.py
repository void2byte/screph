"""Live journal polls must follow the selected map and release their SQLite handle."""

from contextlib import closing
import sqlite3
from threading import Event, current_thread

import pytest
from shiboken6 import isValid

from runtime.program.history import ActivityReader, HistoryView, RunHistory
from runtime.workbench.ui.project_map import ProjectMapWindow


def _journal(directory, run):
    path = directory / f"{run}.db"
    with RunHistory(path, run_id=run, versions={"io": 1}) as history:
        history.append(run, "session", "begin")
        history.append(run, "session", "decision", status="skipped")
    return path


def test_map_refreshes_changed_status_without_a_new_event(qtbot, tmp_path):
    path = _journal(tmp_path, "run")
    window = ProjectMapWindow()
    qtbot.addWidget(window)
    window.show()
    window.open_history(path)
    qtbot.waitUntil(lambda: window.activity is not None)
    previous = window.steps.topLevelItem(0).text(1)
    with closing(sqlite3.connect(path)) as db, db:
        db.execute("UPDATE events SET data=? WHERE seq=2", ('{"status":"completed"}',))
    qtbot.waitUntil(lambda: window.steps.topLevelItem(0).text(1) != previous)
    assert window.activity.page["seq"] == 2
    assert window.activity.result["status"] == "completed"


@pytest.fixture
def pending_map(qtbot, tmp_path, monkeypatch):
    """Keep the first page in flight until the GUI has switched sources or gone away."""
    path = _journal(tmp_path, "first")
    view = HistoryView.open(path)
    entered, release, expired = Event(), Event(), Event()
    opened, closed = [], []
    connect, read = sqlite3.connect, ActivityReader.read

    class TrackedConnection(sqlite3.Connection):
        def close(self):
            super().close()
            closed.append(current_thread())

    def track(filename, **kwargs):
        if filename == path.as_uri() + "?mode=ro":
            kwargs["factory"] = TrackedConnection
            opened.append(current_thread())
        return connect(filename, **kwargs)

    def hold_first_page(reader, **selection):
        page = read(reader, **selection)
        if not entered.is_set():
            entered.set()
            if not release.wait(10):
                expired.set()
        return page

    def finish_poll():
        assert not expired.is_set(), "the GUI waited for the pending poll"
        assert not closed
        release.set()
        qtbot.waitUntil(lambda: bool(closed))
        assert closed == [worker]

    monkeypatch.setattr(sqlite3, "connect", track)
    monkeypatch.setattr(ActivityReader, "read", hold_first_page)
    window = ProjectMapWindow(source=view)
    window.show()
    try:
        qtbot.waitUntil(entered.is_set)
        worker, = opened
        assert worker is not current_thread() and not closed
        yield window, finish_poll
    finally:
        release.set()
        if isValid(window) and window.isVisible():
            window.close()


def test_switching_journals_discards_the_late_page(qtbot, tmp_path, pending_map):
    window, finish_poll = pending_map
    rendered = []
    window.steps.model().rowsInserted.connect(lambda *_: rendered.append(window.activity.step_id))
    window.open_history(_journal(tmp_path, "second"))
    finish_poll()
    qtbot.waitUntil(lambda: window.activity is not None)
    assert window.activity.step_id == "second"
    assert rendered == ["second"]


@pytest.mark.parametrize("shutdown", ["close", "delete"])
def test_map_shutdown_releases_the_reader_on_its_worker(qtbot, pending_map, shutdown):
    window, finish_poll = pending_map
    if shutdown == "close":
        assert window.close()
        assert not window.isVisible()
    else:
        window.deleteLater()
        qtbot.waitUntil(lambda: not isValid(window))
    finish_poll()
