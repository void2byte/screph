"""Autosave completion must survive worker deletion and application shutdown."""

import gc
import os
from pathlib import Path
import subprocess
import sys
import textwrap
from threading import Event
from types import SimpleNamespace

import pytest
from PySide6.QtCore import QThread, QThreadPool

from screen_selector.selector.persistence.data_manager import DataManager


@pytest.mark.parametrize("first_save_fails", [False, True], ids=["success", "error"])
@pytest.mark.parametrize("close_before_completion", [False, True], ids=["rerun", "closed"])
def test_autosave_delivers_completion_and_rerun_on_gui_thread(
    qtbot, tmp_path, monkeypatch, first_save_fails, close_before_completion,
):
    gui_thread = QThread.currentThread()
    captures = []
    writes = []
    completions = []
    release_first = Event()

    class ObservedManager(DataManager):
        def _on_autosave_finished(self, ok, path):
            completions.append(QThread.currentThread())
            super()._on_autosave_finished(ok, path)

        def _on_autosave_error(self, message):
            completions.append(QThread.currentThread())
            super()._on_autosave_error(message)

    manager = ObservedManager(
        SimpleNamespace(elements_map={}, graph_manager=None),
        auto_save_base_dir=str(tmp_path / "autosave"),
    )

    def capture():
        captures.append(QThread.currentThread())
        return len(captures)

    def save(snapshot, _path, **_kwargs):
        writes.append((snapshot, QThread.currentThread()))
        if snapshot == 1:
            if not release_first.wait(3):
                raise TimeoutError("Test did not release the first worker")
            if first_save_fails:
                raise OSError("Simulated write failure")
        return True

    monkeypatch.setattr(manager, "capture_auto_save_snapshot", capture)
    monkeypatch.setattr(manager, "save_annotations_from_snapshot", save)
    pool = QThreadPool.globalInstance()
    try:
        manager.trigger_auto_save()
        manager.trigger_auto_save()
        assert manager._autosave_rerun_requested
        if close_before_completion:
            manager.stop_auto_save()
    finally:
        release_first.set()
        # Deliberately finish/delete the QRunnable before dispatching Qt events.
        assert pool.waitForDone(4000)
    gc.collect()
    expected_count = 1 if close_before_completion else 2
    expected_completions = 0 if close_before_completion else 2
    qtbot.waitUntil(
        lambda: len(completions) == expected_completions and not manager._autosave_running,
        timeout=4000,
    )
    assert captures == [gui_thread] * expected_count
    assert completions == [gui_thread] * expected_completions
    assert [item[0] for item in writes] == list(range(1, expected_count + 1))
    assert all(thread != gui_thread for _, thread in writes)
    assert not manager._autosave_rerun_requested
    assert manager._autosave_completion is None
    assert pool.waitForDone(1000)


def test_superseded_completion_releases_worker_slot_without_publishing_old_result(qtbot, tmp_path, monkeypatch):
    from unittest.mock import Mock
    manager = DataManager(SimpleNamespace(elements_map={}, graph_manager=None),
                          auto_save_base_dir=str(tmp_path / "autosave"))
    monkeypatch.setattr(manager, "capture_auto_save_snapshot", lambda: "snapshot")
    writes = []
    monkeypatch.setattr(manager, "save_annotations_from_snapshot",
        lambda *args, **kwargs: writes.append(args[0]) or True)
    finished = Mock(wraps=manager._on_autosave_finished)
    monkeypatch.setattr(manager, "_on_autosave_finished", finished)
    manager.trigger_auto_save()
    assert QThreadPool.globalInstance().waitForDone(4000)
    manager._autosave_generation += 1  # A lifecycle save supersedes the worker.
    qtbot.waitUntil(lambda: manager._autosave_completion is None)
    finished.assert_not_called()
    assert not manager._autosave_running
    manager.trigger_auto_save()
    qtbot.waitUntil(lambda: finished.call_count == 1)
    assert writes == ["snapshot", "snapshot"]
    manager.stop_auto_save()


@pytest.mark.parametrize("write_fails", [False, True], ids=["success", "error"])
def test_worker_finishes_after_application_exit_without_calling_deleted_qobjects(tmp_path, write_fails):
    output = tmp_path / "worker-finished.txt"
    source = textwrap.dedent('''
        import sys
        import time
        from pathlib import Path
        from threading import Event
        from types import SimpleNamespace
        from PySide6.QtCore import QTimer
        from PySide6.QtWidgets import QApplication
        from screen_selector.selector.persistence.data_manager import DataManager

        app = QApplication([])
        output = Path(sys.argv[1])
        started = Event()
        manager = DataManager(SimpleNamespace(elements_map={}, graph_manager=None),
                              auto_save_base_dir=str(output.parent / "autosave"))
        manager.capture_auto_save_snapshot = lambda: "latest confirmed bytes"

        def save(snapshot, path, **kwargs):
            started.set()
            time.sleep(0.5)
            output.write_text(snapshot, encoding="utf-8")
            if sys.argv[2] == "fail":
                raise OSError("Expected write failure")
            return True

        manager.save_annotations_from_snapshot = save
        manager.trigger_auto_save()
        assert started.wait(5)
        QTimer.singleShot(0, app.quit)
        app.exec()
        manager.stop_auto_save()
    ''')
    env = dict(os.environ, QT_QPA_PLATFORM="offscreen", PYTHONIOENCODING="utf-8")
    result = subprocess.run(
        [sys.executable, "-c", source, str(output), "fail" if write_fails else "ok"],
        cwd=Path(__file__).resolve().parents[1], env=env,
        capture_output=True, text=True, encoding="utf-8", timeout=30,
    )
    assert result.returncode == 0, result.stderr
    assert output.read_text(encoding="utf-8") == "latest confirmed bytes"
    assert "Internal C++ object" not in result.stderr
    assert "Error calling Python override" not in result.stderr
    if write_fails:
        assert "Expected write failure" in result.stderr
