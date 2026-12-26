"""Signal objects of background jobs die in the GUI thread, not in the worker.

Each job is held for a moment inside ``run()`` after its last signal, so the GUI
thread handles the result first and the worker drops the last reference. Before
the jobs moved to ``ui_common.worker_result`` every case here destroyed its
object in the worker thread.
"""

import importlib
import threading
import time
from types import SimpleNamespace

import pytest
from PySide6.QtCore import QCoreApplication, QEvent, Qt, QThreadPool
from PySide6.QtGui import QImage
from PySide6.QtWidgets import QLabel, QMainWindow, QPushButton, QWidget

from ui_common.worker_result import WorkerResult

INPUT_LIBRARY = "automation_runtime.manager_gui.gui_automation.InputEmulationLibrary."


@pytest.fixture
def deaths(monkeypatch, qtbot):
    """Watch a carrier class and delay the exit of its job; check on teardown."""
    created, threads = [], []

    def watch(carrier, job):
        make, run = carrier.__init__, job.run

        def watched(self, *args, **kwargs):
            make(self, *args, **kwargs)
            created.append(True)
            self.destroyed.connect(lambda *_: threads.append(threading.get_ident()),
                                   Qt.ConnectionType.DirectConnection)

        def delayed(self):
            run(self)
            time.sleep(0.03)

        monkeypatch.setattr(carrier, "__init__", watched)
        monkeypatch.setattr(job, "run", delayed)

    yield watch
    qtbot.waitUntil(lambda: created and len(threads) == len(created), timeout=5000)
    assert set(threads) == {threading.get_ident()}


def _image():
    image = QImage(16, 16, QImage.Format.Format_RGB32)
    image.fill(0)
    return image


def test_timeline_thumbnails(qtbot, deaths):
    from screen_selector.cv.timeline import stored_thumbnail_loader as module

    deaths(WorkerResult, module._Decode)
    loader, ready = module.StoredThumbnailLoader(), []
    loader.ready.connect(lambda key, image, error: ready.append((key, image.width(), error)))
    for key in range(3):
        assert loader.submit(key, _image())
        qtbot.waitUntil(lambda: len(ready) == key + 1)
    assert ready == [(key, 16, None) for key in range(3)]


def test_capture_preview(qtbot, deaths):
    from screen_selector.selector.application import capture_preview as module

    deaths(WorkerResult, module._Prepare)
    preparer, ready = module.CapturePreviewPreparer(), []
    preparer.ready.connect(lambda result: ready.append(result.metadata["n"]))
    for n in range(3):
        preparer.submit(_image(), {"n": n})
        qtbot.waitUntil(lambda: len(ready) == n + 1)
    assert ready == [0, 1, 2]


def test_data_privacy_jobs_report_success_and_failure(qtbot, deaths):
    from data_privacy_center.ui import window as module

    deaths(WorkerResult, module._CallableJob)

    class Window(module.DataPrivacyCenterWindow):
        def __init__(self):  # The job contract only: no registry or data survey.
            QMainWindow.__init__(self)
            self._thread_pool, self._jobs, self._closing = QThreadPool.globalInstance(), {}, False

    window, label, button = Window(), QLabel(), QPushButton()
    for widget in (window, label, button):
        qtbot.addWidget(widget)
    values = []
    button.setEnabled(False)
    # The success callback still sees its own job, as the cleanup receipt needs.
    window._start_job("data", lambda: 7, lambda value: values.append((value, "data" in window._jobs)),
                      label, button)
    qtbot.waitUntil(lambda: not window._jobs)
    assert values == [(7, True)] and button.isEnabled()

    def fail():
        raise ValueError("private detail")

    button.setEnabled(False)
    window._start_job("data", fail, values.append, label, button)
    qtbot.waitUntil(lambda: not window._jobs)
    assert len(values) == 1 and button.isEnabled()
    assert "ValueError" in label.text() and "private detail" not in label.text()


def test_agent_skills_browser_releases_cancelled_jobs_too(qtbot, deaths):
    from settings_modules.skills_browser_ports import skills_browser_ports
    from ui_common import agent_skills_view as module

    deaths(WorkerResult, module._Job)
    release, calls = threading.Event(), []

    def list_skills(force_reload=False):
        calls.append(True)
        assert release.wait(5)
        return {"skills": [], "errors": []}

    browser = module.SkillsBrowser(SimpleNamespace(list_skills=list_skills), ports=skills_browser_ports())
    qtbot.addWidget(browser)
    assert not browser._jobs and not calls
    browser.show()
    qtbot.waitUntil(lambda: bool(calls))
    changed = []
    browser.catalog_changed.connect(lambda: changed.append(True))
    browser.set_service(browser._service)  # Replaces the running catalog job.
    release.set()
    qtbot.waitUntil(lambda: not browser._jobs)
    assert changed == [True]


def test_research_finishes_after_its_service_is_deleted(qtbot, deaths):
    from ai_agent.research import service as module

    deaths(WorkerResult, module._Worker)
    started, release = threading.Event(), threading.Event()

    class Transport:
        def search(self, _argument, _cancelled):
            started.set()
            assert release.wait(5)
            return {}

    service = module.PublicResearchService(revision_provider=lambda: 1, transport=Transport())
    service.start("search", "lens")
    qtbot.waitUntil(started.is_set)
    service.deleteLater()
    del service
    QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
    release.set()


@pytest.mark.parametrize("cancel", (False, True))
def test_cv_batch_delivers_every_signal(qtbot, deaths, monkeypatch, cancel):
    from screen_selector.cv.tools import batch as module

    deaths(module.BatchSignals, module.BatchProcessingTask)
    entered, release = threading.Event(), threading.Event()

    def source(*_args, **_kwargs):
        if threading.current_thread() is threading.main_thread():
            return object()
        entered.set()
        assert release.wait(5)
        return object() if cancel else None

    monkeypatch.setattr(module, "real_source_pixmap", source)
    panel = QWidget()
    qtbot.addWidget(panel)
    panel.mw = SimpleNamespace(selection_manager=SimpleNamespace(elements={"one": object()}))
    module.apply_batch_with_progress(panel)
    dialog = panel._batch_progress_dialog
    qtbot.waitUntil(entered.is_set)
    if cancel:
        dialog.close()
        release.set()
        qtbot.waitUntil(lambda: panel._batch_progress_dialog is None)
    else:
        release.set()
        qtbot.waitUntil(dialog.close_btn.isEnabled)
        dialog.close()


def test_microphone_capture_delivers_its_stop(qtbot, deaths, monkeypatch):
    from voice_control.microphone import qt_audio_capture, qt_audio_runnable as module

    deaths(module.AudioCaptureSignals, module.AudioCaptureRunnable)
    stream = SimpleNamespace(start_stream=lambda: None, stop_stream=lambda: None, close=lambda: None)
    monkeypatch.setattr(module.pyaudio, "PyAudio", lambda: SimpleNamespace(
        get_device_count=lambda: 0, get_default_input_device_info=lambda: {"index": 0},
        open=lambda **_: stream, terminate=lambda: None))
    capture, events = qt_audio_capture.QtAudioCapture(), []
    capture.recording_started.connect(lambda: events.append("started"))
    capture.recording_stopped.connect(lambda: events.append("stopped"))
    assert capture.start_recording()
    qtbot.waitUntil(lambda: events == ["started"])
    assert capture.stop_recording()
    qtbot.waitUntil(lambda: events == ["started", "stopped"])


@pytest.mark.parametrize("name", ("test_window.input_emulation_lab", "windows_native.diagnostic_common"))
def test_input_laboratory_actions(qtbot, deaths, name):
    module = importlib.import_module(INPUT_LIBRARY + name)
    deaths(module.WorkerSignals, module.ActionWorker)
    workers, events = {}, []

    def fail():
        raise ValueError("refused")

    for action, operation in (("ok", lambda: 7), ("bad", fail)):
        worker = module.ActionWorker(action, operation)
        worker.signals.result.connect(lambda name, value: events.append((name, value)))
        worker.signals.failed.connect(lambda name, error, _trace: events.append((name, error)))
        worker.signals.finished.connect(lambda name: workers.pop(name))
        workers[action] = worker
        QThreadPool.globalInstance().start(worker)
        del worker
        qtbot.waitUntil(lambda: not workers)
    assert events == [("ok", 7), ("bad", "refused")]
