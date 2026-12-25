"""Quit admission, separate resource lifetimes, and exact asynchronous proof."""
from __future__ import annotations

import json
import os
import subprocess
import sys
import textwrap

import pytest
from PySide6.QtCore import QCoreApplication, QEvent, QObject, QTimer, Qt
from PySide6.QtGui import QStandardItem
from PySide6.QtWidgets import QDialog, QMessageBox, QWidget
from shiboken6 import delete

from ui_common.application_shutdown import ApplicationShutdownBarrier


class Resource:
    def __init__(self):
        self.stop_calls = 0
        self.complete = False

    def stop(self):
        self.stop_calls += 1

    def is_stopped(self):
        return self.complete


@pytest.fixture
def barrier(qapp):
    exits = []
    instance = ApplicationShutdownBarrier(qapp, exit_callback=lambda: exits.append(True))
    old_policy = qapp.quitOnLastWindowClosed()
    qapp.setQuitOnLastWindowClosed(False)
    yield instance, exits
    qapp.removeEventFilter(instance)
    instance._timer.stop()
    delete(instance)
    qapp.setQuitOnLastWindowClosed(old_policy)


def retain(barrier, resource):
    barrier.retain(resource, request_stop=resource.stop, is_stopped=resource.is_stopped)


def test_veto_keeps_application_resources_and_allows_retry(barrier, qapp, qtbot):
    barrier, exits = barrier
    resource = Resource()
    retain(barrier, resource)
    admitted = []
    barrier.shutdown_started.connect(lambda: admitted.append(True))

    class Window(QWidget):
        allow_close = False
        close_requests = 0

        def closeEvent(self, event):
            self.close_requests += 1
            # Reentrant Quit must not start cleanup during close dispatch.
            QCoreApplication.sendEvent(qapp, QEvent(QEvent.Type.Quit))
            event.setAccepted(self.allow_close)

    window = Window()
    qtbot.addWidget(window)
    window.show()
    try:
        QCoreApplication.sendEvent(qapp, QEvent(QEvent.Type.Quit))
        assert window.isVisible() and window.close_requests == 1
        assert not barrier.quitting and resource.stop_calls == 0 and not exits and not admitted
        another = Resource()
        retain(barrier, another)
        window.allow_close = True
        QCoreApplication.sendEvent(qapp, QEvent(QEvent.Type.Quit))
        assert not window.isVisible() and window.close_requests == 2
        assert barrier.quitting and resource.stop_calls == another.stop_calls == 1
        assert admitted == [True]
        QCoreApplication.sendEvent(qapp, QEvent(QEvent.Type.Quit))
        assert resource.stop_calls == 1
        assert admitted == [True]
        resource.complete = True
        barrier._poll()
        assert not exits and barrier.snapshot()["resource_count"] == 1
        another.complete = True
        qtbot.waitUntil(lambda: exits == [True])
    finally:
        window.allow_close = True


def test_closed_window_resource_releases_even_if_another_window_vetoes(barrier, qapp, qtbot):
    barrier, exits = barrier
    local, application = Resource(), Resource()
    retain(barrier, local)
    retain(barrier, application)

    class ClosedWindow(QWidget):
        def closeEvent(self, event):
            barrier.release(local)
            event.accept()

    closed = ClosedWindow()

    class VetoWindow(QWidget):
        def closeEvent(self, event):
            if closed.isVisible():
                closed.close()
            event.ignore()

    veto = VetoWindow()
    qtbot.addWidget(closed)
    qtbot.addWidget(veto)
    closed.show()
    veto.show()
    QCoreApplication.sendEvent(qapp, QEvent(QEvent.Type.Quit))
    assert not closed.isVisible() and veto.isVisible()
    assert local.stop_calls == 1 and application.stop_calls == 0
    assert not barrier.quitting and not exits
    local.complete = True
    barrier._poll()
    assert barrier.snapshot()["resource_count"] == 1


def test_cleanup_requires_exact_true_and_retains_failed_observation(barrier):
    barrier, exits = barrier
    resource = Resource()
    retain(barrier, resource)
    barrier.release(resource)
    assert barrier.forget(resource) is False
    resource.complete = 1
    barrier._poll()
    assert barrier.snapshot()["resource_count"] == 1
    resource.complete = True
    barrier._poll()
    assert barrier.snapshot()["resource_count"] == 0 and not exits

    def broken():
        raise RuntimeError("private native details")

    barrier.retain(resource, request_stop=resource.stop, is_stopped=broken)
    barrier.release(resource)
    reports = []
    barrier.cleanup_blocked.connect(reports.append)
    barrier._poll()
    barrier._poll()
    assert len(reports) == 1
    assert reports[0]["error_code"] == "application_cleanup_status_failed"
    assert barrier.snapshot()["resource_count"] == 1
    assert "private" not in repr(barrier.snapshot())


def test_foreign_wrappers_are_never_dereferenced(barrier, qapp):
    barrier, _exits = barrier

    class ForeignItem(QStandardItem):
        def type(self):
            raise AssertionError("Foreign wrapper must not be dereferenced")

    assert barrier.eventFilter(qapp, ForeignItem()) is False
    assert barrier.eventFilter(ForeignItem(), QEvent(QEvent.Type.Quit)) is False


def test_last_window_close_waits_for_cleanup_but_another_window_keeps_app_alive(barrier, qtbot):
    barrier, exits = barrier
    first, last = QWidget(), QWidget()
    qtbot.addWidget(first)
    qtbot.addWidget(last)
    first.show()
    last.show()
    resource = Resource()
    retain(barrier, resource)
    barrier.enable_last_window_exit()
    assert first.close()
    assert last.isVisible() and not barrier.quitting and not resource.stop_calls
    # The original Close is deferred so global task and save vetoes run first.
    assert not last.close()
    qtbot.waitUntil(lambda: barrier.quitting)
    assert not last.isVisible() and resource.stop_calls == 1 and not exits
    resource.complete = True
    qtbot.waitUntil(lambda: exits == [True])


def test_hiding_or_minimizing_windows_does_not_request_exit(barrier, qtbot):
    barrier, exits = barrier
    window = QWidget()
    qtbot.addWidget(window)
    barrier.enable_last_window_exit()
    window.show()
    window.showMinimized()
    window.hide()
    qtbot.wait(20)
    assert not barrier.quitting and not exits
    window.showNormal()
    window.close()
    qtbot.waitUntil(lambda: exits == [True])


def test_parented_auxiliary_window_keeps_app_alive(barrier, qtbot):
    barrier, exits = barrier
    hidden_owner, settings = QWidget(), QWidget()
    auxiliary = QDialog(hidden_owner)
    for window in (hidden_owner, settings, auxiliary):
        qtbot.addWidget(window)
    settings.show()
    auxiliary.show()
    barrier.enable_last_window_exit()
    assert settings.close()
    assert auxiliary.isVisible() and not barrier.quitting
    auxiliary.close()
    qtbot.waitUntil(lambda: exits == [True])


def test_last_window_warning_includes_hidden_tasks_and_cancel_preserves_all(barrier, qapp, qtbot, monkeypatch):
    barrier, exits = barrier
    window, hidden = QWidget(), QWidget()
    qtbot.addWidget(window)
    qtbot.addWidget(hidden)
    task_owner = QObject(hidden)
    resource = Resource()
    retain(barrier, resource)
    barrier.watch_tasks(task_owner, lambda: ["Export will be cancelled"])
    replies, prompts = [False, True], []

    def answer(descriptions, scope):
        prompts.append((descriptions, scope))
        # Nested app Quit while the warning is open must not start cancellation.
        QCoreApplication.sendEvent(qapp, QEvent(QEvent.Type.Quit))
        assert not window.close()
        assert window.isVisible()
        assert resource.stop_calls == 0
        return replies.pop(0)

    monkeypatch.setattr(barrier, "_ask_task_confirmation", answer)
    window.show()
    barrier.enable_last_window_exit()
    window.close()
    qtbot.waitUntil(lambda: len(prompts) == 1)
    assert window.isVisible() and not resource.stop_calls and not barrier.quitting
    window.close()
    qtbot.waitUntil(lambda: barrier.quitting)
    assert prompts == [(["Export will be cancelled"], None)] * 2
    assert resource.stop_calls == 1 and not exits
    resource.complete = True
    qtbot.waitUntil(lambda: exits == [True])


def test_local_close_warns_only_for_its_owners_and_destroy_forgets_watch(barrier, qtbot, monkeypatch):
    barrier, _exits = barrier
    window, other = QWidget(), QWidget()
    qtbot.addWidget(window)
    qtbot.addWidget(other)
    child, unrelated = QObject(window), QObject(other)
    prompts = []
    barrier.watch_tasks(child, lambda: ["Running export"])
    barrier.watch_tasks(unrelated, lambda: ["Running training"])
    monkeypatch.setattr(barrier, "_ask_task_confirmation",
                        lambda descriptions, scope: prompts.append((descriptions, scope)) or False)
    window.show()
    other.show()
    assert not window.close()
    assert prompts == [(["Running export"], window)]
    delete(child)
    assert barrier.active_task_descriptions() == ["Running training"]
    assert window.close()
    barrier.forget_tasks(unrelated)


def test_last_close_preserves_owner_save_veto_and_can_retry_without_resources(barrier, qtbot):
    barrier, exits = barrier

    class Window(QWidget):
        allow = False
        calls = 0

        def closeEvent(self, event):
            self.calls += 1
            event.setAccepted(self.allow)

    window = Window()
    qtbot.addWidget(window)
    window.show()
    barrier.enable_last_window_exit()
    window.close()
    qtbot.waitUntil(lambda: window.calls == 1)
    assert window.isVisible() and not barrier.quitting and not exits
    window.allow = True
    window.close()
    qtbot.waitUntil(lambda: exits == [True])
    assert window.calls == 2


def test_window_appearing_after_last_close_keeps_app_alive(barrier, qtbot):
    barrier, exits = barrier
    window, newcomer = QWidget(), QWidget()
    qtbot.addWidget(window)
    qtbot.addWidget(newcomer)
    window.show()
    barrier.enable_last_window_exit()
    window.close()
    newcomer.show()
    qtbot.waitUntil(lambda: not window.isVisible())
    assert not barrier.quitting and not exits and newcomer.isVisible()
    newcomer.close()
    qtbot.waitUntil(lambda: exits == [True])


def test_popup_and_cleanup_notice_do_not_count_as_working_windows(barrier, qtbot):
    barrier, exits = barrier
    window, overlay = QWidget(), QWidget(None, Qt.WindowType.Tool)
    qtbot.addWidget(window)
    qtbot.addWidget(overlay)
    window.show()
    overlay.show()
    assert not overlay.testAttribute(Qt.WidgetAttribute.WA_QuitOnClose)
    barrier.enable_last_window_exit()
    window.close()
    qtbot.waitUntil(lambda: exits == [True])


def test_repeated_close_then_last_new_window_close_is_not_lost(barrier, qtbot):
    barrier, exits = barrier
    first, last = QWidget(), QWidget()
    qtbot.addWidget(first)
    qtbot.addWidget(last)
    first.show()
    barrier.enable_last_window_exit()
    first.close()
    last.show()
    assert first.close()
    last.close()
    qtbot.waitUntil(lambda: exits == [True])
    assert not last.isVisible()


def test_failed_task_snapshot_requires_confirmation(barrier, qtbot, monkeypatch):
    barrier, _exits = barrier
    window = QWidget()
    qtbot.addWidget(window)

    def failed_status():
        raise RuntimeError("status unavailable")

    barrier.watch_tasks(window, failed_status)
    prompts = []
    monkeypatch.setattr(barrier, "_ask_task_confirmation",
                        lambda descriptions, scope: prompts.append(descriptions) or False)
    window.show()
    assert not window.close()
    assert prompts and "Не удалось проверить" in prompts[0][0]
    barrier.forget_tasks(window)


def test_new_consequence_during_confirmation_is_presented_before_close(barrier, qapp, qtbot, monkeypatch):
    barrier, exits = barrier
    window = QWidget()
    qtbot.addWidget(window)
    window.show()
    tasks = ["Download will be cancelled"]
    barrier.watch_tasks(window, lambda: tasks[:])
    prompts = []

    def answer(descriptions, scope):
        prompts.append(descriptions)
        if len(prompts) == 1:
            tasks[:] = ["Installation must finish"]
            return True
        return False

    monkeypatch.setattr(barrier, "_ask_task_confirmation", answer)
    QCoreApplication.sendEvent(qapp, QEvent(QEvent.Type.Quit))
    assert prompts == [["Download will be cancelled"], ["Installation must finish"]]
    assert window.isVisible() and not barrier.quitting and not exits
    barrier.forget_tasks(window)


def test_settings_hide_keeps_tasks_but_final_close_warns_for_hidden_settings(barrier, qtbot, monkeypatch):
    barrier, _exits = barrier
    settings, selector = QWidget(), QWidget()
    qtbot.addWidget(settings)
    qtbot.addWidget(selector)
    settings.setProperty("closeKeepsBackgroundTasks", True)
    barrier.watch_tasks(settings, lambda: ["Runtime installation will finish before exit"])
    prompts = []
    monkeypatch.setattr(barrier, "_ask_task_confirmation",
                        lambda descriptions, scope: prompts.append(descriptions) or False)
    settings.show()
    selector.show()
    barrier.enable_last_window_exit()
    assert settings.close()
    assert not prompts
    selector.close()
    qtbot.waitUntil(lambda: len(prompts) == 1)
    assert selector.isVisible() and not barrier.quitting
    barrier.forget_tasks(settings)


def test_actual_warning_defaults_to_stay_and_blocks_nested_owner_close(barrier, qapp, qtbot):
    barrier, exits = barrier
    window = QWidget()
    qtbot.addWidget(window)
    window.show()
    barrier.watch_tasks(window, lambda: ["Active export"])
    observed = []

    def dismiss():
        notice = qapp.activeModalWidget()
        assert isinstance(notice, QMessageBox)
        assert notice.objectName() == "applicationShutdownTasks"
        observed.append(notice.defaultButton().text())
        assert not window.close()
        notice.defaultButton().click()

    QTimer.singleShot(0, dismiss)
    QCoreApplication.sendEvent(qapp, QEvent(QEvent.Type.Quit))
    assert observed == ["Остаться"]
    assert window.isVisible() and not barrier.quitting and not exits
    barrier.forget_tasks(window)


def test_long_cleanup_has_visible_progress_and_finishes_automatically(barrier, qtbot):
    barrier, exits = barrier
    window = QWidget()
    qtbot.addWidget(window)
    window.show()
    resource = Resource()
    retain(barrier, resource)
    barrier.enable_last_window_exit()
    barrier._progress_timer.setInterval(1)
    window.close()
    qtbot.waitUntil(lambda: barrier._progress_notice is not None)
    notice = barrier._progress_notice
    assert notice.isVisible() and not exits
    assert not notice.close()
    resource.complete = True
    qtbot.waitUntil(lambda: exits == [True])
    assert barrier._progress_notice is None


def test_shutdown_observer_neither_stops_nor_blocks_the_exit(barrier, qtbot):
    # The external MCP broker observes the shutdown: its owner closes it after
    # the event loop, so an agent can answer what other owners ask meanwhile.
    barrier, exits = barrier
    window = QWidget()
    qtbot.addWidget(window)
    window.show()
    worker, observer = Resource(), Resource()
    retain(barrier, worker)
    barrier.retain(observer, request_stop=observer.stop, is_stopped=observer.is_stopped,
                   stops_after_exit=True)
    barrier.enable_last_window_exit()
    window.close()
    qtbot.waitUntil(lambda: worker.stop_calls == 1)
    qtbot.wait(50)
    assert not exits
    worker.complete = True
    qtbot.waitUntil(lambda: exits == [True])
    assert observer.stop_calls == 0


def test_real_qt_veto_then_combined_window_and_hotkey_cleanup():
    script = textwrap.dedent('''
        import json
        from PySide6.QtCore import QObject, QTimer
        from PySide6.QtWidgets import QApplication, QWidget
        from screen_selector.capture.application.window_capture_registry import WindowCaptureRegistry
        from ui_common.application_shutdown import application_shutdown_barrier

        app = QApplication([])
        app.setQuitOnLastWindowClosed(False)
        trace = []
        class Session:
            alive = True
            complete = False
            def snapshot(self):
                return {"thread_alive": self.alive, "cleanup_complete": self.complete}
            def request_close(self):
                trace.append("capture_stop")
                QTimer.singleShot(20, lambda: setattr(self, "complete", True))
                QTimer.singleShot(60, self.exited)
            def exited(self):
                self.alive = False
                trace.append("capture_exited")
        class Hotkeys:
            complete = False
            def stop(self):
                trace.append("hotkeys_stop")
                QTimer.singleShot(100, self.exited)
            def exited(self):
                self.complete = True
                trace.append("hotkeys_exited")
        class Window(QWidget):
            allow = False
            def closeEvent(self, event):
                event.setAccepted(self.allow)

        owner = QObject()
        session, hotkeys = Session(), Hotkeys()
        registry = WindowCaptureRegistry(app)
        registry.retain(session, owner=owner)
        barrier = application_shutdown_barrier()
        barrier.retain(hotkeys, request_stop=hotkeys.stop, is_stopped=lambda: hotkeys.complete)
        window = Window()
        window.show()
        def retry():
            assert window.isVisible() and not trace
            assert not registry.quitting and not barrier.quitting
            trace.append("veto_preserved")
            window.allow = True
            app.quit()
        QTimer.singleShot(0, app.quit)
        QTimer.singleShot(30, retry)
        watchdog = QTimer()
        watchdog.setSingleShot(True)
        watchdog.timeout.connect(lambda: app.exit(71))
        watchdog.start(3000)
        result = app.exec()
        watchdog.stop()
        assert result == 0
        assert registry.snapshot()["session_count"] == barrier.snapshot()["resource_count"] == 0
        trace.append("loop_exited")
        print(json.dumps(trace))
    ''')
    result = subprocess.run(
        [sys.executable, "-c", script], capture_output=True, text=True,
        env={**os.environ, "QT_QPA_PLATFORM": "offscreen"}, timeout=8,
    )
    assert result.returncode == 0, result.stderr
    assert json.loads(result.stdout) == [
        "veto_preserved", "capture_stop", "hotkeys_stop", "capture_exited",
        "hotkeys_exited", "loop_exited",
    ]
