"""Shutdown must persist the newest revision without another GUI event turn."""

from threading import Event
from time import monotonic

import pytest
from PySide6.QtWidgets import QApplication
from PySide6.QtCore import QObject
from shiboken6 import delete

from feedback.draft import FeedbackDraft
from feedback.store import FeedbackStore
from gui.feedback.persistence import DraftPersistence


class BlockingStore(FeedbackStore):
    def __init__(self, path):
        super().__init__(path)
        self.entered = Event()
        self.release = Event()
        self.writes = []

    def save(self, draft):
        if not self.writes:
            self.entered.set()
            if not self.release.wait(5):
                raise OSError("Test write was not released")
        super().save(draft)
        self.writes.append(draft.text)


def test_close_drains_earlier_write_and_saves_latest_without_gui_callbacks(qapp, tmp_path):
    store = BlockingStore(tmp_path / "draft.json")
    persistence = DraftPersistence(store)
    draft = FeedbackDraft("first")
    try:
        persistence.save(draft)
        assert store.entered.wait(2)
        draft.set_text("intermediate")
        persistence.save(draft)
        draft.set_text("latest")
        persistence.save(draft)
        store.release.set()
        assert persistence.close()
        assert store.load().text == "latest"
        assert store.writes == ["first", "latest"]
        QApplication.processEvents()  # Already queued completion must be ignored.
        assert store.writes == ["first", "latest"]
        assert persistence.close()
        with pytest.raises(RuntimeError, match="closing"):
            persistence.save(draft)
    finally:
        store.release.set()
        persistence.close()


def test_timeout_never_starts_competing_write_and_can_retry(qapp, tmp_path):
    store = BlockingStore(tmp_path / "draft.json")
    persistence = DraftPersistence(store)
    draft = FeedbackDraft("first")
    try:
        persistence.save(draft)
        assert store.entered.wait(2)
        draft.set_text("latest")
        persistence.save(draft)
        assert not persistence.close(timeout_ms=0)
        assert store.writes == []
        store.release.set()
        assert persistence.close()
        assert store.writes == ["first", "latest"]
        assert store.load().text == "latest"
    finally:
        store.release.set()
        persistence.close()


def test_close_reports_disk_failure_and_preserves_retry_payload(qapp, tmp_path, monkeypatch):
    store = FeedbackStore(tmp_path / "draft.json")
    persistence = DraftPersistence(store)
    original_save = store.save

    def fail(_draft):
        raise OSError("Disk unavailable")

    monkeypatch.setattr(store, "save", fail)
    persistence.save(FeedbackDraft("retain me"))
    assert not persistence.close()
    monkeypatch.setattr(store, "save", original_save)
    assert persistence.close()
    assert store.load().text == "retain me"


def test_normal_coalesced_completion_still_saves_latest(qtbot, tmp_path):
    store = BlockingStore(tmp_path / "draft.json")
    persistence = DraftPersistence(store)
    draft = FeedbackDraft("first")
    try:
        persistence.save(draft)
        assert store.entered.wait(2)
        draft.set_text("last")
        persistence.save(draft)
        store.release.set()
        qtbot.waitUntil(lambda: not persistence.busy)
        assert store.load().text == "last"
        assert persistence.close()
        assert store.writes == ["first", "last"]
    finally:
        store.release.set()
        persistence.close()


@pytest.mark.parametrize("explicit_close", [False, True])
def test_parent_destruction_is_bounded_and_drains_queued_clear_without_callbacks(qapp, tmp_path, explicit_close):
    store = BlockingStore(tmp_path / "draft.json")
    parent = QObject()
    persistence = DraftPersistence(store, parent)
    results = []
    persistence.saved.connect(results.append)
    state = persistence._state
    draft = FeedbackDraft("private draft")
    try:
        persistence.save(draft)
        assert store.entered.wait(2)
        draft.set_text("superseded")
        persistence.save(draft)
        draft.clear()
        persistence.save(draft)
        if explicit_close:
            assert not persistence.close(timeout_ms=0)
        started = monotonic()
        delete(parent)
        assert monotonic() - started < 0.5
        assert not state.done.is_set()
        store.release.set()
        assert state.done.wait(2)
        assert store.writes == ["private draft", ""]
        assert store.load().text == ""
        QApplication.processEvents()
        assert results == []
    finally:
        store.release.set()
        assert state.done.wait(2)


def test_pending_latest_cannot_override_another_store_cas(qapp, tmp_path):
    store = BlockingStore(tmp_path / "draft.json")
    persistence = DraftPersistence(store)
    try:
        draft = FeedbackDraft("stale")
        persistence.save(draft)
        assert store.entered.wait(2)
        draft.set_text("stale latest")
        persistence.save(draft)
        other = FeedbackStore(store.path)
        other.save(FeedbackDraft("external winner"))
        store.release.set()
        assert not persistence.close()
        assert store.writes == []
        assert other.load().text == "external winner"
    finally:
        store.release.set()
        persistence.close()


def test_thread_start_failure_releases_busy_and_retains_latest_for_retry(qapp, tmp_path, monkeypatch):
    from gui.feedback import persistence as module

    class FailedThread:
        def __init__(self, **kwargs):
            pass

        def start(self):
            raise RuntimeError("No worker available")

    store = FeedbackStore(tmp_path / "draft.json")
    persistence = DraftPersistence(store)
    results = []
    persistence.saved.connect(results.append)
    with monkeypatch.context() as patch:
        patch.setattr(module, "Thread", FailedThread)
        persistence.save(FeedbackDraft("retain latest"))
        assert not persistence.busy
        QApplication.processEvents()
        assert results == [False]
        assert not persistence.close(timeout_ms=0)
    assert persistence.close()
    assert store.load().text == "retain latest"
