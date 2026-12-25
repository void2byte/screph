from __future__ import annotations

import json
import os
from pathlib import Path
import subprocess
import sys
import textwrap
import zipfile

import pytest

from utils.crash_diagnostics import (
    _JOURNAL_COMPACT_AT,
    BREADCRUMB_LIMIT,
    CrashDiagnostics,
    read_breadcrumbs,
)
from utils.crash_reporting import CrashReportManager, CrashReportSettings, _native_thread_policy


def test_breadcrumbs_are_bounded_ordered_and_allowlisted(tmp_path):
    recorder = CrashDiagnostics(tmp_path, all_threads=True)
    try:
        for index in range(BREADCRUMB_LIMIT + 3):
            assert recorder.breadcrumb("gui.mouse_press", {
                "receiver_class": "CanvasView", "x": index, "y": 21,
                "text": "private text", "password": "secret", "url": "https://private.example",
                "object_name": r"C:\private\project.json", "key": "TypedLetter",
                "arbitrary": object(),
            })
        events = read_breadcrumbs(tmp_path)
        assert len(events) == BREADCRUMB_LIMIT
        assert [event["sequence"] for event in events] == list(range(4, BREADCRUMB_LIMIT + 4))
        assert events[-1]["context"] == {"receiver_class": "CanvasView", "x": BREADCRUMB_LIMIT + 2, "y": 21}
        assert all(event["native_thread_id"] and event["captured_at"] for event in events)
        assert not recorder.breadcrumb("unrestricted.event", {})
    finally:
        recorder.close()


def test_breadcrumb_journal_appends_without_republication_and_stays_bounded(monkeypatch, tmp_path):
    published = []
    import utils.crash_diagnostics as module

    original = module.write_text_atomic
    monkeypatch.setattr(
        module, "write_text_atomic",
        lambda *args, **kwargs: published.append(1) or original(*args, **kwargs),
    )
    recorder = CrashDiagnostics(tmp_path, all_threads=True)
    try:
        for index in range(_JOURNAL_COMPACT_AT + 5):
            assert recorder.breadcrumb("gui.mouse_release", {"x": index})
        # First use and one compaction; every other event is one appended line.
        assert len(published) == 2
        lines = (tmp_path / "breadcrumbs.jsonl").read_text("utf-8").splitlines()
        assert len(lines) <= _JOURNAL_COMPACT_AT + 1
        assert json.loads(lines[0])["format"] == "screph.crash-breadcrumbs.v2"
        assert read_breadcrumbs(tmp_path)[-1]["context"] == {"x": _JOURNAL_COMPACT_AT + 4}
    finally:
        recorder.close()


def test_torn_journal_tail_keeps_earlier_events(tmp_path):
    recorder = CrashDiagnostics(tmp_path, all_threads=True)
    try:
        assert recorder.breadcrumb("gui.started")
        assert recorder.breadcrumb("gui.mouse_press", {"receiver_class": "CanvasView"})
    finally:
        recorder.close()
    with (tmp_path / "breadcrumbs.jsonl").open("a", encoding="utf-8") as stream:
        stream.write('{"sequence":3,"kind":"gui.mouse_rel')  # process died mid-append

    assert [event["kind"] for event in read_breadcrumbs(tmp_path)] == [
        "gui.started", "gui.mouse_press",
    ]


def test_failed_breadcrumb_append_preserves_evidence_and_republishes(tmp_path):
    recorder = CrashDiagnostics(tmp_path, all_threads=True)
    try:
        assert recorder.breadcrumb("gui.started")
        path = tmp_path / "breadcrumbs.jsonl"
        previous = path.read_bytes()

        class _FailingJournal:
            def write(self, _text):
                raise OSError("disk unavailable")

            def close(self):
                pass

        recorder._journal = _FailingJournal()
        assert not recorder.breadcrumb("gui.mouse_press", {"receiver_class": "CanvasView"})
        assert path.read_bytes() == previous
        assert recorder.breadcrumb("gui.mouse_release")
        assert [event["kind"] for event in read_breadcrumbs(tmp_path)] == [
            "gui.started", "gui.mouse_press", "gui.mouse_release",
        ]
        assert not list(tmp_path.glob("*.tmp"))
        assert recorder.snapshot({"qt_version": "6.6.3", "text": "private"})
        state = json.loads((tmp_path / "runtime_state.json").read_text("utf-8"))
        assert state["write_failures"] == 1
        assert state["gui"] == {"qt_version": "6.6.3"}
    finally:
        recorder.close()


def test_native_handler_failure_is_explicit_and_other_evidence_survives(monkeypatch, tmp_path):
    monkeypatch.setenv("SCREPH_CONFIG_DIR", str(tmp_path))
    def fail(**_kwargs):
        raise RuntimeError("handler unavailable")
    monkeypatch.setattr("utils.crash_reporting.faulthandler.enable", fail)
    manager = CrashReportManager(
        CrashReportSettings(session_log_enabled=False, detailed_enabled=True)
    )
    assert manager.start()
    try:
        session = json.loads(manager.session_json_path.read_text("utf-8"))
        assert session["native_handler"] == {
            "requested": True, "installed": False, "requested_all_threads": True,
            "all_threads": _native_thread_policy(True)[0],
            "thread_policy": _native_thread_policy(True)[1],
            "error": "RuntimeError: handler unavailable",
        }
        assert (manager.report_dir / "runtime_state.json").exists()
    finally:
        manager.shutdown()


def test_exception_bundle_includes_context_and_threads_and_rejects_late_writes(monkeypatch, tmp_path):
    monkeypatch.setenv("SCREPH_CONFIG_DIR", str(tmp_path))
    manager = CrashReportManager(CrashReportSettings(native_enabled=False, session_log_enabled=False))
    manager.start()
    try:
        manager.record_runtime_snapshot(gui_state={"active_window_class": "Selector", "qt_version": "6.6.3"})
        manager.record_handled_exception("test.operation", RuntimeError("probe"))
        target = manager.build_diagnostics_bundle(tmp_path / "bundle.zip")
        with zipfile.ZipFile(target) as archive:
            assert archive.testzip() is None
            state = json.loads(archive.read("current_session/runtime_state.json"))
            assert state["pid"] == os.getpid() and state["parent_pid"]
            assert state["threads"] and state["threads"][0]["ident_hex"].startswith("0x")
            assert state["gui"] == {"active_window_class": "Selector", "qt_version": "6.6.3"}
            assert state["gui_heartbeat_at"]
            assert b"test_exception_bundle_includes_context" in archive.read("current_session/threads.log")
            lines = archive.read("current_session/breadcrumbs.jsonl").decode("utf-8").splitlines()
            assert json.loads(lines[-1])["kind"] == "exception.handled"
    finally:
        manager.shutdown()
    previous = (manager.report_dir / "breadcrumbs.jsonl").read_bytes()
    assert not manager.record_breadcrumb("gui.mouse_press")
    assert not manager.record_runtime_snapshot()
    assert (manager.report_dir / "breadcrumbs.jsonl").read_bytes() == previous


@pytest.mark.parametrize("failure", ["abrupt_exit", "native_abort"])
def test_real_child_exit_keeps_pre_dispatch_gui_evidence(tmp_path, failure):
    """Crash an isolated Qt child only; no Screph workspace or desktop session."""
    code = textwrap.dedent('''
        import ctypes
        import os
        import threading
        if os.name == 'nt':
            ctypes.windll.kernel32.SetErrorMode(0x0001 | 0x0002 | 0x8000)
            ctypes.CDLL('ucrtbase')._set_abort_behavior(0, 3)
        from PySide6.QtCore import Qt
        from PySide6.QtTest import QTest
        from PySide6.QtWidgets import QApplication, QWidget
        from gui.crash_diagnostics import install_gui_crash_diagnostics
        from utils.crash_reporting import CrashReportManager, CrashReportSettings
        waiting = threading.Event()
        ready = threading.Event()
        def waiting_worker():
            ready.set()
            waiting.wait()
        threading.Thread(target=waiting_worker, name='crash-probe-worker', daemon=True).start()
        assert ready.wait(5)
        manager = CrashReportManager(CrashReportSettings(detailed_enabled=True))
        assert manager.start()
        app = QApplication([])
        recorder = install_gui_crash_diagnostics(app, manager)
        class CrashProbeCanvas(QWidget):
            def mousePressEvent(self, event):
                FAILURE
        canvas = CrashProbeCanvas()
        canvas.setObjectName('crashProbeCanvas')
        canvas.show()
        QTest.mousePress(canvas, Qt.MouseButton.LeftButton)
        raise AssertionError('Child did not terminate')
    ''').replace("FAILURE", "os.abort()" if failure == "native_abort" else "os._exit(23)")
    env = dict(os.environ, SCREPH_CONFIG_DIR=str(tmp_path), QT_QPA_PLATFORM="offscreen")
    result = subprocess.run(
        [sys.executable, "-c", code], cwd=Path(__file__).resolve().parents[1],
        env=env, capture_output=True, timeout=30,
        creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0,
    )
    assert result.returncode != 0, result.stderr.decode(errors="replace")
    reports = list((tmp_path / "logs" / "crash_reports").iterdir())
    assert len(reports) == 1, result.stderr.decode(errors="replace")
    report = reports[0]
    session = json.loads((report / "session.json").read_text("utf-8"))
    assert session["state"] == "running" and session["native_handler"]["installed"]
    events = read_breadcrumbs(report)
    assert events[-1]["kind"] == "gui.mouse_press"
    assert events[-1]["context"]["object_name"] == "crashProbeCanvas"
    state = json.loads((report / "runtime_state.json").read_text("utf-8"))
    assert "PySide6" in state["loaded_library_versions"]
    assert any(thread["name"] == "crash-probe-worker" for thread in state["threads"])
    if failure == "native_abort":
        native_stack = (report / "faulthandler.log").read_text("utf-8")
        assert "mousePressEvent" in native_stack
        assert ("waiting_worker" in native_stack) is _native_thread_policy(True)[0]
    else:
        assert result.returncode == 23
        assert (report / "faulthandler.log").stat().st_size == 0
