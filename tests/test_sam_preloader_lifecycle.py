"""Real Qt lifetime tests with a bounded synthetic native-load barrier."""
import gc
import threading
from types import SimpleNamespace

import pytest
from PySide6.QtCore import QCoreApplication, QEvent, QObject, QThread, QTimer, Qt
from PySide6.QtWidgets import QWidget, QPushButton
from shiboken6 import isValid

from screen_selector.cv.methods.core import model_preloader as module
from vision.sam.lifecycle import file_identity


class Settings:
    def __init__(self, root):
        self.values = {"sam.models_dir": str(root)}

    def get_setting(self, key, default=None, expected_type=None):
        return self.values.get(key, default)


class DelayedLoad:
    def __init__(self):
        self.entered = [threading.Event() for _ in range(5)]
        self.release = [threading.Event() for _ in range(5)]
        self.calls, self.active, self.max_active = 0, 0, 0
        self.fail = set()
        self.threads = []

    def __call__(self, request, cancelled):
        index = self.calls
        self.calls += 1
        self.active += 1
        self.max_active = max(self.max_active, self.active)
        self.threads.append(QThread.currentThread())
        self.entered[index].set()
        try:
            if not self.release[index].wait(5):
                raise RuntimeError("Synthetic load barrier timed out")
            if index in self.fail:
                raise RuntimeError("Synthetic native failure")
            return {"file_identity": list(file_identity(request.checkpoint)), "call": index}
        finally:
            self.active -= 1


@pytest.fixture
def setup(qtbot, qt_application, tmp_path, monkeypatch):
    for name in ("mobile_sam.pt", "FastSAM-s.pt", "efficient_sam_vits.pt"):
        (tmp_path / name).write_bytes(b"synthetic artifact; never deserialized")
    owner = QWidget()
    owner.show()
    settings = Settings(tmp_path)
    load = DelayedLoad()
    service = module.SAMPreloader(qt_application, load=load)
    notices, completed, settled, affinity = [], [], [], []
    from ui_common import notifications
    monkeypatch.setattr(notifications, "warning", lambda *_args: notices.append("failed"))
    monkeypatch.setattr(notifications, "information", lambda *_args: notices.append("succeeded"))
    service.completed.connect(lambda result: (completed.append(result), affinity.append(QThread.currentThread())))
    service.settled.connect(settled.append)
    data = SimpleNamespace(owner=owner, settings=settings, load=load, service=service,
                           notices=notices, completed=completed, settled=settled, affinity=affinity)
    try:
        yield data
    finally:
        if isValid(service):
            service.shutdown()
        for release in load.release:
            release.set()
        qtbot.waitUntil(lambda: not service.is_busy, timeout=7000)
        if isValid(service):
            service.deleteLater()
        if isValid(owner):
            owner.close()
            owner.deleteLater()
        QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)


def start(data, mode="SAM-Mobile", notify=False):
    return data.service.request(data.owner, mode, settings_manager=data.settings, notify_success=notify)


@pytest.mark.parametrize("old_fails", [False, True])
def test_late_result_keeps_replacement_and_thread_until_real_finished(setup, qtbot, monkeypatch, old_fails):
    data = setup
    if old_fails:
        data.load.fail.add(0)
    tail_entered, tail_release = threading.Event(), threading.Event()
    original = module._ModelLoadThread

    class ThreadWithNativeTail(original):
        def run(self):
            super().run()
            if self.request_id == 1:
                tail_entered.set()
                tail_release.wait(5)

    monkeypatch.setattr(module, "_ModelLoadThread", ThreadWithNativeTail)
    first = start(data)
    qtbot.waitUntil(data.load.entered[0].is_set)
    thread = data.service._active
    assert thread.parent() is None
    second = start(data, "SAM-Efficient")
    replacement = data.service.current_dialog
    data.load.release[0].set()
    try:
        qtbot.waitUntil(tail_entered.is_set)
        qtbot.wait(50)
        assert thread.result is not None and thread.isRunning()
        assert data.service._active is thread
        assert data.service.current_dialog is replacement and replacement.isVisible()
        assert not data.completed and data.load.calls == 1
    finally:
        tail_release.set()
    qtbot.waitUntil(data.load.entered[1].is_set)
    assert data.settled[0].request_id == first and data.settled[0].outcome == "discarded"
    data.load.release[1].set()
    qtbot.waitUntil(lambda: not data.service.is_busy)
    assert [result.request_id for result in data.completed] == [second]
    assert data.load.max_active == 1
    assert all(thread != QCoreApplication.instance().thread() for thread in data.load.threads)
    assert data.affinity == [QCoreApplication.instance().thread()]
    qtbot.waitUntil(lambda: not isValid(thread))


@pytest.mark.parametrize("ending", ["cancel", "close", "destroy"])
def test_cancel_or_owner_loss_retains_running_qthread_and_gui_responsiveness(setup, qtbot, ending):
    data = setup
    start(data)
    qtbot.waitUntil(data.load.entered[0].is_set)
    thread = data.service._active
    ticks = []
    heartbeat = QTimer(data.service)
    heartbeat.setInterval(5)
    heartbeat.timeout.connect(lambda: ticks.append(1))
    heartbeat.start()
    if ending == "cancel":
        button = data.service.current_dialog.findChild(QPushButton, "samModelPreloadCancel")
        qtbot.mouseClick(button, Qt.MouseButton.LeftButton)
    elif ending == "close":
        data.owner.close()
    else:
        data.owner.deleteLater()
        QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
        assert not isValid(data.owner)
    gc.collect()
    assert data.service._active is thread and isValid(thread) and thread.isRunning()
    qtbot.waitUntil(lambda: data.service.current_dialog is None)
    qtbot.waitUntil(lambda: len(ticks) >= 3)
    heartbeat.stop()
    assert data.service.is_busy
    data.load.release[0].set()
    qtbot.waitUntil(lambda: not data.service.is_busy)
    assert not data.completed and not data.notices
    assert data.settled[-1].outcome == "discarded"
    qtbot.waitUntil(lambda: not isValid(thread))


@pytest.mark.parametrize("ending", ["veto", "reopen"])
def test_rejected_close_or_reopened_window_preserves_active_preload(setup, qtbot, ending):
    data = setup

    class Window(QWidget):
        def closeEvent(self, event):
            if ending == "veto":
                event.ignore()
            else:
                super().closeEvent(event)

    window = Window()
    qtbot.addWidget(window)
    data.owner.setParent(window)
    window.show()
    data.owner.show()
    identity = start(data)
    qtbot.waitUntil(data.load.entered[0].is_set)
    ticket, thread = data.service._current, data.service._active
    assert window.close() is (ending != "veto")
    if ending == "reopen":
        window.show()
        data.owner.show()
    dispatched = []
    QTimer.singleShot(0, lambda: dispatched.append(True))
    qtbot.waitUntil(lambda: bool(dispatched))
    assert window.isVisible() and not ticket.cancelled.is_set()
    assert data.service._current is ticket and data.service._active is thread
    assert not data.service._closing
    assert not data.service._shutdown_barrier.forget(data.service)
    data.load.release[0].set()
    qtbot.waitUntil(lambda: not data.service.is_busy)
    assert [result.request_id for result in data.completed] == [identity]
    assert data.service._shutdown_barrier.forget(data.service)


def test_thread_start_failure_retires_and_releases_shutdown_ownership(setup, qtbot, monkeypatch):
    data = setup

    def fail_start(thread):
        assert not data.service._shutdown_barrier.forget(data.service)
        raise RuntimeError("Synthetic start failure")

    monkeypatch.setattr(module._ModelLoadThread, "start", fail_start)
    identity = start(data)
    qtbot.waitUntil(lambda: not data.service.is_busy)
    assert data.load.calls == 0
    assert len(data.completed) == 1 and data.completed[0].request_id == identity
    assert data.completed[0].outcome == "failed" and "Synthetic start failure" in data.completed[0].error
    assert data.service._shutdown_barrier.forget(data.service)


def test_deferred_delete_retains_preloader_until_native_thread_is_stopped(setup, qtbot):
    data = setup
    start(data)
    qtbot.waitUntil(data.load.entered[0].is_set)
    data.service.deleteLater()
    QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
    assert isValid(data.service) and data.service._delete_pending
    assert data.service._closing and data.service.is_busy
    assert not data.service._shutdown_barrier.forget(data.service)
    data.load.release[0].set()
    qtbot.waitUntil(lambda: not data.service.is_busy)
    assert not data.completed and data.settled[-1].outcome == "discarded"
    qtbot.waitUntil(lambda: not isValid(data.service))


def test_repeated_replacement_has_one_worker_and_only_latest_pending(setup, qtbot):
    data = setup
    start(data)
    qtbot.waitUntil(data.load.entered[0].is_set)
    for _ in range(20):
        last = start(data, "SAM-Efficient")
    QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
    assert data.load.calls == 1 and data.service._pending.request_id == last
    assert len(data.service.findChildren(module._Ticket)) == 2
    data.load.release[0].set()
    qtbot.waitUntil(data.load.entered[1].is_set)
    data.load.release[1].set()
    qtbot.waitUntil(lambda: not data.service.is_busy)
    assert [result.request_id for result in data.completed] == [last]
    assert data.load.max_active == 1


@pytest.mark.parametrize("fail", [False, True])
def test_success_and_failure_are_delivered_on_gui_after_thread_finish(setup, qtbot, fail):
    data = setup
    if fail:
        data.load.fail.add(0)
    identity = start(data, notify=True)
    qtbot.waitUntil(data.load.entered[0].is_set)
    data.load.release[0].set()
    qtbot.waitUntil(lambda: not data.service.is_busy)
    assert len(data.completed) == 1 and data.completed[0].request_id == identity
    assert data.completed[0].outcome == ("failed" if fail else "succeeded")
    assert data.notices == ["failed" if fail else "succeeded"]
    assert data.service.current_dialog is None and data.service._active is None
    assert data.affinity == [QCoreApplication.instance().thread()]


def test_settings_change_before_completion_rejects_frozen_result(setup, qtbot, tmp_path):
    data = setup
    start(data)
    qtbot.waitUntil(data.load.entered[0].is_set)
    data.settings.values["sam.mobile.checkpoint"] = str(tmp_path / "new.pt")
    data.load.release[0].set()
    qtbot.waitUntil(lambda: not data.service.is_busy)
    assert not data.completed and data.settled[-1].outcome == "discarded"


def test_application_quit_is_deferred_until_real_native_thread_returns(tmp_path):
    import json
    import os
    import subprocess
    import sys
    from pathlib import Path
    code = r"""
import json, threading
from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QApplication, QWidget
from screen_selector.cv.methods.core.model_preloader import SAMPreloader
from ui_common.application_shutdown import application_shutdown_barrier
app = QApplication([])
app.setQuitOnLastWindowClosed(False)
entered, release = threading.Event(), threading.Event()
def load(request, cancelled):
    entered.set()
    release.wait(5)
class Settings:
    def get_setting(self, key, default=None, expected_type=None):
        return default
owner = QWidget()
owner.show()
service = SAMPreloader(app, load=load)
service.request(owner, 'SAM-Mobile', settings_manager=Settings())
state = {'quit_requested': False, 'retained': False}
def tick():
    if entered.is_set() and not state['quit_requested']:
        state['quit_requested'] = True
        app.quit()
        state['retained'] = service.is_busy and application_shutdown_barrier().quitting
        QTimer.singleShot(75, release.set)
timer = QTimer()
timer.timeout.connect(tick)
timer.start(5)
QTimer.singleShot(3000, release.set)
QTimer.singleShot(4000, app.quit)
app.exec()
state['idle_after_exit'] = not service.is_busy
print('SAM_QUIT=' + json.dumps(state), flush=True)
assert all(state.values()), state
"""
    result = subprocess.run([sys.executable, "-X", "utf8", "-c", code],
                            cwd=Path(__file__).resolve().parents[1],
                            env={**os.environ, "QT_QPA_PLATFORM": "offscreen"},
                            capture_output=True, text=True, encoding="utf-8", timeout=45)
    (tmp_path / "sam-quit.log").write_text(result.stdout + result.stderr, encoding="utf-8")
    assert result.returncode == 0, result.stdout + result.stderr
    receipt = next(line[9:] for line in result.stdout.splitlines() if line.startswith("SAM_QUIT="))
    assert json.loads(receipt) == {"quit_requested": True, "retained": True, "idle_after_exit": True}


def test_rejected_application_quit_keeps_controller_reusable_after_dialog_close(tmp_path):
    import json
    import os
    import subprocess
    import sys
    from pathlib import Path
    code = r"""
import json, threading
from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QApplication, QWidget
from screen_selector.cv.methods.core.model_preloader import SAMPreloader
from ui_common.application_shutdown import application_shutdown_barrier
app = QApplication([])
app.setQuitOnLastWindowClosed(False)
class Owner(QWidget):
    allow_close = False
    def closeEvent(self, event):
        if self.allow_close:
            event.accept()
        else:
            event.ignore()
class Settings:
    def get_setting(self, key, default=None, expected_type=None):
        return default
owner = Owner(); owner.show()
entered, release = threading.Event(), threading.Event()
calls = []
def load(request, cancelled):
    calls.append(True)
    if len(calls) == 1:
        entered.set()
        release.wait(5)
service = SAMPreloader(app, load=load)
first = service.request(owner, 'SAM-Mobile', settings_manager=Settings())
first_ticket = service._current
results = []; service.completed.connect(results.append)
state = {'quit_requested':False,'dialog_cancelled':False,'controller_preserved':False,
         'replacement_accepted':False,'published_replacement':False,'released':False}
replacement = None
def after_veto():
    global replacement
    state['dialog_cancelled'] = first_ticket.cancelled.is_set() and service.current_dialog is None
    state['controller_preserved'] = (owner.isVisible() and service.is_busy and not service._closing
        and not application_shutdown_barrier().quitting)
    replacement = service.request(owner, 'SAM-Mobile', settings_manager=Settings())
    state['replacement_accepted'] = (replacement != first and service._pending is not None
        and service.current_dialog is not None and service.current_dialog.isVisible())
    release.set()
def tick():
    if entered.is_set() and not state['quit_requested']:
        state['quit_requested'] = True
        # An actually closed dialog cancels its own ticket even when a different
        # owning window subsequently rejects application Quit.
        service.current_dialog.close()
        app.quit()
        QTimer.singleShot(0, after_veto)
    elif release.is_set() and not service.is_busy:
        state['published_replacement'] = len(results) == 1 and results[0].request_id == replacement
        state['released'] = application_shutdown_barrier().snapshot()['resource_count'] == 0
        owner.allow_close = True
        owner.close()
        app.quit()
timer = QTimer(); timer.timeout.connect(tick); timer.start(10)
QTimer.singleShot(7000, release.set)
QTimer.singleShot(8000, lambda: app.exit(2))
state['exit'] = app.exec()
print('SAM_VETO=' + json.dumps(state), flush=True)
"""
    result = subprocess.run([sys.executable, '-X', 'utf8', '-u', '-c', code],
        cwd=Path(__file__).resolve().parents[1],
        env={**os.environ, 'QT_QPA_PLATFORM':'offscreen'},
        capture_output=True, text=True, encoding='utf-8', timeout=30)
    assert result.returncode == 0, result.stdout + result.stderr
    receipt = next(line[len('SAM_VETO='):] for line in result.stdout.splitlines()
                   if line.startswith('SAM_VETO='))
    assert json.loads(receipt) == {
        'quit_requested':True,'dialog_cancelled':True,'controller_preserved':True,
        'replacement_accepted':True,'published_replacement':True,'released':True,'exit':0}
    assert 'Destroyed while' not in result.stderr
