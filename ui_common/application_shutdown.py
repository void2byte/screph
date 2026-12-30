"""Keep the Qt event loop alive until admitted shutdown resources are released.

Window close events get the first opportunity to veto application-wide Quit.
Resources owned by a window actually deleted during that dispatch still close
normally, even if another window later vetoes. Resource callbacks
must only enqueue work or inspect its state; this coordinator never waits for
native I/O. Domain owners retain responsibility for their cleanup proof.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Callable

from PySide6.QtCore import QCoreApplication, QEvent, QObject, QTimer, Qt, Signal, Slot
from PySide6.QtWidgets import QApplication, QMessageBox, QWidget
from shiboken6 import isValid

from utils.qt_threading import require_qt_gui_thread


@dataclass
class _Resource:
    request_stop: Callable[[], object]
    is_stopped: Callable[[], bool]
    closing: bool = False
    error_code: str = ""
    # Observers of the shutdown itself (the external MCP broker) are neither
    # stopped nor awaited here: their owner stops them as the last step of
    # the final teardown, so questions asked while closing stay answerable.
    stops_after_exit: bool = False


@dataclass
class _TaskWatch:
    describe_active: Callable[[], list[str]]
    window: object
    on_destroyed: Callable


class ApplicationShutdownBarrier(QObject):
    """One application-level Quit admission and asynchronous cleanup owner."""

    cleanup_blocked = Signal(object)
    shutdown_started = Signal()

    def __init__(self, app: QCoreApplication, *, exit_callback=None):
        self._require_gui_thread()
        super().__init__(app)
        self._resources: dict[object, _Resource] = {}
        self._task_watches: dict[QObject, _TaskWatch] = {}
        self._last_window_exit_enabled = False
        self._pending_close: QWidget | None = None
        self._confirming = False
        self._confirmation_notice: QMessageBox | None = None
        self._progress_notice = None
        self._progress_timer = QTimer(self)
        self._progress_timer.setSingleShot(True)
        self._progress_timer.setInterval(600)
        self._progress_timer.timeout.connect(self._show_progress)
        self._admitting = False
        self._quitting = False
        self._exit_posted = False
        self._exit_callback = exit_callback or QCoreApplication.exit
        self._timer = QTimer(self)
        self._timer.setInterval(20)
        self._timer.timeout.connect(self._poll)
        app.installEventFilter(self)
        app.aboutToQuit.connect(self._emergency_stop)

    @staticmethod
    def _require_gui_thread():
        if not require_qt_gui_thread("Application shutdown ownership"):
            raise RuntimeError("application_shutdown_gui_thread_required")

    @property
    def quitting(self) -> bool:
        return self._quitting

    @property
    def quit_admission_in_progress(self) -> bool:
        """Whether Qt is dispatching window closes for an application Quit."""
        return self._admitting

    def enable_last_window_exit(self) -> None:
        """Exit on the last user Close, while allowing temporary window hiding."""
        self._require_gui_thread()
        app = self.parent()
        if not isinstance(app, QApplication):
            raise RuntimeError("application_shutdown_widgets_required")
        # Qt's implicit lastWindowClosed Quit happens after closeEvent cleanup.
        # Admit it first instead, so cancelling keeps the window and tasks alive.
        app.setQuitOnLastWindowClosed(False)
        self._last_window_exit_enabled = True

    def watch_tasks(self, owner: QObject, describe_active, *, window=None) -> None:
        """Register an owner's meaningful work, including work in hidden windows.

        Descriptions explain what closing does to each active task. Ordinary
        idle services and inexpensive background probes are not active tasks.
        ``window`` may be a widget or a callable resolving its current window.
        """
        self._require_gui_thread()
        if not isinstance(owner, QObject) or not isValid(owner):
            raise ValueError("application_task_owner_required")
        if not callable(describe_active):
            raise ValueError("application_task_description_required")
        self.forget_tasks(owner)

        def destroyed(*_args):
            self._task_watches.pop(owner, None)

        self._task_watches[owner] = _TaskWatch(describe_active, window, destroyed)
        owner.destroyed.connect(destroyed)

    def forget_tasks(self, owner: QObject) -> None:
        self._require_gui_thread()
        entry = self._task_watches.pop(owner, None)
        if entry is not None and isValid(owner):
            owner.destroyed.disconnect(entry.on_destroyed)

    @staticmethod
    def _task_window(owner, entry):
        candidate = entry.window() if callable(entry.window) else entry.window
        if candidate is None:
            candidate = owner
            while isinstance(candidate, QObject) and isValid(candidate):
                if isinstance(candidate, QWidget):
                    return candidate.window()
                candidate = candidate.parent()
        return candidate if isinstance(candidate, QWidget) and isValid(candidate) else None

    def active_task_descriptions(self, window=None) -> list[str]:
        """Read owner snapshots on the GUI thread without stopping any work."""
        self._require_gui_thread()
        descriptions = []
        for owner, entry in tuple(self._task_watches.items()):
            if not isValid(owner):
                self._task_watches.pop(owner, None)
                continue
            try:
                if window is not None:
                    task_window = self._task_window(owner, entry)
                    if task_window is not window and not (
                        task_window is not None and window.isAncestorOf(task_window)
                    ):
                        continue
                for description in entry.describe_active():
                    if description and description not in descriptions:
                        descriptions.append(description)
            except Exception:
                # A failed status probe must not silently waive the warning.
                description = self.tr(
                    "Не удалось проверить состояние одной из фоновых задач. "
                    "Закрытие может прервать её работу."
                )
                if description not in descriptions:
                    descriptions.append(description)
        return descriptions

    def _confirm_tasks(self, window=None) -> bool:
        if window is not None and window.property("closeKeepsBackgroundTasks") is True:
            return True
        descriptions = self.active_task_descriptions(window)
        if not descriptions:
            return True
        self._confirming = True
        try:
            while descriptions:
                if not self._ask_task_confirmation(descriptions, window):
                    return False
                current = self.active_task_descriptions(window)
                if not any(item not in descriptions for item in current):
                    return True
                # The modal event loop can finish a download and start an
                # installation. Ask again only for newly relevant consequences.
                descriptions = current
            return True
        finally:
            self._confirming = False

    def _ask_task_confirmation(self, descriptions, window) -> bool:
        parent = window or QApplication.activeWindow()
        notice = QMessageBox(parent)
        notice.setObjectName("applicationShutdownTasks")
        notice.setIcon(QMessageBox.Icon.Warning)
        notice.setWindowTitle(self.tr("Выполняются задачи"))
        notice.setText(self.tr("Закрыть программу?") if window is None
                       else self.tr("Закрыть окно?"))
        notice.setInformativeText("\n\n".join(descriptions))
        stay = notice.addButton(self.tr("Остаться"), QMessageBox.ButtonRole.RejectRole)
        close = notice.addButton(self.tr("Закрыть"), QMessageBox.ButtonRole.AcceptRole)
        notice.setDefaultButton(stay)
        notice.setEscapeButton(stay)
        self._confirmation_notice = notice
        try:
            notice.exec()
            return notice.clickedButton() is close
        finally:
            self._confirmation_notice = None
            notice.deleteLater()

    @staticmethod
    def _is_user_window(widget) -> bool:
        return (
            isinstance(widget, QWidget) and isValid(widget) and widget.isWindow()
            and widget.isVisible()
            and widget.windowType() in (Qt.WindowType.Window, Qt.WindowType.Dialog,
                                        Qt.WindowType.Sheet, Qt.WindowType.Tool)
            and widget.testAttribute(Qt.WidgetAttribute.WA_QuitOnClose)
            and not widget.testAttribute(Qt.WidgetAttribute.WA_DontShowOnScreen)
        )

    def _is_last_window(self, window) -> bool:
        return not any(
            self._is_user_window(other) and other is not window
            and not window.isAncestorOf(other)
            for other in QApplication.topLevelWidgets()
        )

    def _close_last_window(self) -> None:
        if not isValid(self):
            return
        window, self._pending_close = self._pending_close, None
        if window is None or not self._is_user_window(window) or self._quitting:
            return
        if self._is_last_window(window):
            QCoreApplication.sendEvent(self.parent(), QEvent(QEvent.Type.Quit))
        else:
            # A new window appeared after the user's Close; close only its target.
            window.close()

    def retain(self, resource, *, request_stop, is_stopped, stops_after_exit=False) -> None:
        """Keep a resource until its owner forgets it or shutdown is proven.

        ``stops_after_exit`` resources do not block the exit: their owner stops
        them after the event loop, in its final teardown.
        """
        self._require_gui_thread()
        existing = self._resources.get(resource)
        if existing is not None:
            if existing.closing:
                raise RuntimeError("application_resource_closing")
            return
        if self._quitting:
            raise RuntimeError("application_shutdown_in_progress")
        if not callable(request_stop) or not callable(is_stopped):
            raise ValueError("application_shutdown_callbacks_required")
        self._resources[resource] = _Resource(request_stop, is_stopped, stops_after_exit=bool(stops_after_exit))

    def release(self, resource) -> None:
        """Request nonblocking cleanup and retain the resource until proven."""
        self._require_gui_thread()
        entry = self._resources.get(resource)
        if entry is None or entry.closing:
            return
        entry.closing = True  # Invalidate before any reentrant domain callback.
        try:
            entry.request_stop()
        except Exception:
            self._report_error(resource, entry, "application_stop_request_failed")
        if resource in self._resources:
            self._timer.start()

    def forget(self, resource) -> bool:
        """Release an idle domain owner only after its exact cleanup proof."""
        self._require_gui_thread()
        entry = self._resources.get(resource)
        if entry is None:
            return True
        if not self._is_stopped(resource, entry):
            return False
        del self._resources[resource]
        self._update_progress()
        return True

    def snapshot(self) -> dict:
        self._require_gui_thread()
        return {
            "quitting": self._quitting,
            "resource_count": len(self._resources),
            "closing_count": sum(entry.closing for entry in self._resources.values()),
            "error_codes": tuple(entry.error_code for entry in self._resources.values()
                                 if entry.error_code),
        }

    def _filter_window_close(self, watched, event):
        if self._confirming:
            # A queued Close can arrive in the warning's nested event loop.
            # No owner may start irreversible cleanup before the answer.
            if watched is self._confirmation_notice:
                return False
            event.ignore()
            return True
        if self._admitting:
            return False
        if (self._last_window_exit_enabled and self._is_user_window(watched)
                and self._is_last_window(watched)):
            event.ignore()
            already_pending = self._pending_close is not None
            self._pending_close = watched
            if not already_pending:
                QTimer.singleShot(0, self._close_last_window)
            return True
        if not self._confirm_tasks(watched):
            event.ignore()
            return True
        return False

    def eventFilter(self, watched, event):
        # Foreign wrappers can reach this filter. Only look up the native
        # parent for application events, never for every child of a window.
        if not isinstance(event, QEvent):
            return False
        if isinstance(watched, QWidget):
            if self._quitting or event.type() != QEvent.Type.Close or not watched.isWindow():
                return False
            return self._filter_window_close(watched, event)
        if (not isinstance(watched, QCoreApplication) or watched is not self.parent()
                or event.type() != QEvent.Type.Quit):
            return False
        if self._quitting or self._admitting or self._confirming:
            return True
        if not self._resources and not self._task_watches and not self._last_window_exit_enabled:
            return False
        self._admitting = True
        try:
            accepted = self._confirm_tasks() and self._windows_accept_quit()
        finally:
            self._admitting = False
        if not accepted:
            event.ignore()
            return True
        self._begin_shutdown()
        return True

    def _windows_accept_quit(self) -> bool:
        app = self.parent()
        if not isinstance(app, QApplication):
            return True
        # Use Qt's close dispatch, including modal windows and DeleteOnClose.
        # Any remaining visible window can veto application-wide shutdown.
        app.closeAllWindows()
        return not any(
            widget.isVisible() and widget.windowType() != Qt.WindowType.Desktop
            and not widget.testAttribute(Qt.WidgetAttribute.WA_DontShowOnScreen)
            for widget in app.topLevelWidgets()
        )

    def _begin_shutdown(self) -> None:
        if not self._quitting:
            self._quitting = True
            # UI entry points stop accepting actions only after close admission.
            # Native cleanup can still require several event-loop turns.
            self.shutdown_started.emit()
        for resource, entry in tuple(self._resources.items()):
            if not entry.stops_after_exit:
                self.release(resource)
        self._update_progress()
        if self._last_window_exit_enabled and self._blocking_resources():
            self._progress_timer.start()

    def _blocking_resources(self) -> list:
        return [resource for resource, entry in self._resources.items() if not entry.stops_after_exit]

    @Slot()
    def _show_progress(self) -> None:
        if self._quitting and self._blocking_resources() and self._progress_notice is None:
            from .shutdown_progress import ShutdownProgressDialog
            self._progress_notice = ShutdownProgressDialog()
            self._progress_notice.show()

    @Slot()
    def _poll(self) -> None:
        for resource, entry in tuple(self._resources.items()):
            if entry.closing and self._is_stopped(resource, entry):
                self._resources.pop(resource, None)
        self._update_progress()

    def _is_stopped(self, resource, entry) -> bool:
        try:
            return entry.is_stopped() is True
        except Exception:
            self._report_error(resource, entry, "application_cleanup_status_failed")
            return False

    def _report_error(self, resource, entry, code):
        if entry.error_code != code:
            entry.error_code = code
            self.cleanup_blocked.emit({"resource": resource, "error_code": code})

    def _update_progress(self) -> None:
        if not any(entry.closing for entry in self._resources.values()):
            self._timer.stop()
        if self._quitting and not self._blocking_resources() and not self._exit_posted:
            self._exit_posted = True
            QTimer.singleShot(0, self._finish_exit)

    @Slot()
    def _finish_exit(self) -> None:
        if isValid(self) and self._quitting and not self._blocking_resources():
            self._progress_timer.stop()
            if self._progress_notice is not None:
                self._progress_notice.hide()
                self._progress_notice.deleteLater()
                self._progress_notice = None
            # All windows already admitted the exit. Reposting Quit would ask
            # a second time after resources were irrevocably stopped.
            self._exit_callback()

    @Slot()
    def _emergency_stop(self) -> None:
        # QCoreApplication.exit or process teardown can bypass normal Quit.
        # In that path request best-effort stop, without claiming cleanup.
        self._exit_posted = True
        self._begin_shutdown()


def application_shutdown_barrier() -> ApplicationShutdownBarrier:
    """Get the app-owned barrier without acquiring any native resource."""
    ApplicationShutdownBarrier._require_gui_thread()
    app = QCoreApplication.instance()
    if app is None:
        raise RuntimeError("application_shutdown_application_required")
    barrier = getattr(app, "_application_shutdown_barrier", None)
    if barrier is None or not isValid(barrier):
        barrier = ApplicationShutdownBarrier(app)
        app._application_shutdown_barrier = barrier
    return barrier
