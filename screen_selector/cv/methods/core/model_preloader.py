"""SAM preload UI: one running thread, one replaceable pending request."""
from __future__ import annotations

import logging
import threading
import weakref
from dataclasses import dataclass

from PySide6.QtCore import QCoreApplication, QEvent, QObject, QThread, QTimer, Signal, Slot, Qt
from PySide6.QtWidgets import QLabel, QPushButton, QProgressDialog
from shiboken6 import isValid

from ui_common.application_shutdown import application_shutdown_barrier
from utils.qt_threading import require_qt_gui_thread
from vision.sam.lifecycle import snapshot_sam_request, request_still_current, file_identity

logger = logging.getLogger(__name__)
_SAM_BACKEND_MAP = {"SAM-Mobile": "mobile_sam", "SAM-Fast": "fast_sam", "SAM-Efficient": "efficient_sam"}


def _snapshot_request(panel, mode_key, settings_manager=None):
    name = _SAM_BACKEND_MAP[mode_key]
    ports = getattr(panel, "context_ports", None)
    if settings_manager is None and ports is not None:
        from screen_selector.cv.async_ops.processing import FrozenSettingsSnapshot
        from vision.sam.lifecycle import sam_settings_owner_key
        manager = FrozenSettingsSnapshot(ports.settings.worker_snapshot())
        return snapshot_sam_request(name, settings_manager=manager,
                                    owner_key=sam_settings_owner_key(ports.settings.parameter_store))
    manager = settings_manager
    if manager is None:
        manager = getattr(getattr(panel, "mw", None), "settings_manager", None)
    return snapshot_sam_request(name, settings_manager=manager)


def _load(request, cancelled):
    from vision.sam.sam_inference import preload_sam_request
    return preload_sam_request(request, cancelled)


@dataclass(frozen=True)
class PreloadResult:
    request_id: int
    outcome: str
    provenance: dict | None = None
    error: str = ""


class _ModelLoadThread(QThread):
    result_ready = Signal(object)

    def __init__(self, ticket, load):
        super().__init__()  # Never a child of a disposable panel/dialog.
        self.request_id = ticket.request_id
        self.snapshot = ticket.snapshot
        self.cancelled = ticket.cancelled
        self.load = load
        self.result = None

    def run(self):
        try:
            if self.cancelled.is_set():
                result = PreloadResult(self.request_id, "cancelled")
            else:
                value = self.load(self.snapshot, self.cancelled.is_set)
                result = PreloadResult(self.request_id, "succeeded", provenance=value)
        except Exception as exc:
            result = PreloadResult(self.request_id, "failed", error=str(exc))
        self.result = result
        self.result_ready.emit(result)  # Not QThread.finished; native teardown may follow.


class _ProgressDialog(QProgressDialog):
    def __init__(self, mode_key, parent):
        super().__init__(parent)
        self.mode_key, self.waiting = mode_key, False
        self.setObjectName("samModelPreloadProgress")
        self.setRange(0, 0)
        self.setMinimumDuration(0)
        self.setWindowModality(Qt.WindowModality.WindowModal)
        self.setAutoClose(False)
        self.setAutoReset(False)
        cancel_button = QPushButton(self)
        cancel_button.setObjectName("samModelPreloadCancel")
        self.setCancelButton(cancel_button)
        label = QLabel(self)
        label.setWordWrap(True)
        label.setTextFormat(Qt.TextFormat.PlainText)
        self.setLabel(label)
        self.retranslate_ui()

    def retranslate_ui(self):
        self.setWindowTitle(QCoreApplication.translate("SamModelPreloader", "Загрузка модели"))
        self.setCancelButtonText(QCoreApplication.translate("SamModelPreloader", "Отмена"))
        text = (QCoreApplication.translate("SamModelPreloader",
                "Ожидание завершения предыдущей загрузки перед запуском {}.") if self.waiting else
                QCoreApplication.translate("SamModelPreloader", "Загрузка модели {}…"))
        detail = QCoreApplication.translate("SamModelPreloader",
            "Отмена запрещает публикацию результата. Уже начатая загрузка может завершиться позднее; "
            "новая загрузка начнётся только после освобождения потока.")
        self.setLabelText(text.format(self.mode_key) + "\n\n" + detail)
        self.setAccessibleDescription(detail)

    def changeEvent(self, event):
        if event.type() == QEvent.Type.LanguageChange:
            self.retranslate_ui()
        super().changeEvent(event)


class _Ticket(QObject):
    revoked = Signal(object)

    def __init__(self, request_id, snapshot, panel, mode_key, notify_success, controller, settings_manager):
        super().__init__(controller)
        self.request_id, self.snapshot = request_id, snapshot
        self.settings_manager = settings_manager
        self.owner = weakref.ref(panel)
        self.mode_key, self.notify_success = mode_key, notify_success
        self.cancelled = threading.Event()
        self.dialog = _ProgressDialog(mode_key, panel)
        self.dialog.canceled.connect(self.cancel)
        panel.destroyed.connect(self.cancel)
        panel.installEventFilter(self)
        if panel.window() is not panel:
            panel.window().installEventFilter(self)
        self.revoked.connect(controller._revoked)

    @Slot()
    def cancel(self):
        if not self.cancelled.is_set():
            self.cancelled.set()
            self.revoked.emit(self)

    def eventFilter(self, watched, event):
        # Some borrowed PySide wrappers are unrelated model item types.
        if not isinstance(watched, QObject) or not isinstance(event, QEvent):
            return False
        if event.type() == QEvent.Type.Close:
            owner = self.owner()
            if owner is not None and isValid(owner) and owner.window().isVisible():
                # Close filters run before a QWidget can veto. Observe accepted
                # close after dispatch, and allow a close/reopen before this tick.
                QTimer.singleShot(0, self, self._cancel_if_owner_closed)
        return False

    @Slot()
    def _cancel_if_owner_closed(self):
        if not isValid(self) or self.cancelled.is_set():
            return
        owner = self.owner()
        if owner is None or not isValid(owner) or not owner.window().isVisible():
            self.cancel()

    def close_dialog(self):
        if self.dialog is not None and isValid(self.dialog):
            self.dialog.hide()
            self.dialog.deleteLater()
        self.dialog = None

    def dispose(self):
        self.close_dialog()
        self.deleteLater()


class SAMPreloader(QObject):
    """Application-owned lifetime; load port is injectable only in local composition."""
    completed = Signal(object)
    settled = Signal(object)
    idle = Signal()

    def __init__(self, application, *, load=None):
        super().__init__(application)
        self._load = load or _load
        self._current = self._pending = self._active_ticket = self._active = None
        self._sequence = 0
        self._closing = self._delete_pending = False
        self._shutdown_barrier = application_shutdown_barrier()
        self._join_timer = QTimer(self)
        self._join_timer.setInterval(10)
        self._join_timer.timeout.connect(self._retire_finished)
        application.aboutToQuit.connect(self.shutdown)

    @property
    def is_busy(self):
        return self._active is not None or self._pending is not None

    @property
    def current_dialog(self):
        return self._current.dialog if self._current is not None else None

    def request(self, panel, mode_key, *, settings_manager=None, notify_success=False):
        if not require_qt_gui_thread("SAM preload request", logger):
            raise RuntimeError("SAM preload UI requires the GUI thread")
        if self._closing:
            raise RuntimeError("SAM preloader is shutting down")
        snapshot = _snapshot_request(panel, mode_key, settings_manager)
        self._retain()
        if self._current is not None:
            self._current.cancel()
        self._sequence += 1
        ticket = _Ticket(self._sequence, snapshot, panel, mode_key, notify_success, self, settings_manager)
        self._current = ticket
        if self._active is not None:
            self._pending = ticket
            ticket.dialog.waiting = True
            ticket.dialog.retranslate_ui()
        else:
            self._start(ticket)
        ticket.dialog.show()
        return ticket.request_id

    def _retain(self):
        self._shutdown_barrier.retain(self, request_stop=self.shutdown,
                                      is_stopped=lambda: not self.is_busy)

    def _start(self, ticket):
        self._retain()
        thread = _ModelLoadThread(ticket, self._load)
        thread.finished.connect(self._on_thread_finished, Qt.ConnectionType.QueuedConnection)
        self._active, self._active_ticket = thread, ticket
        if ticket.dialog is not None:
            ticket.dialog.waiting = False
            ticket.dialog.retranslate_ui()
        try:
            thread.start()
        except Exception as error:
            thread.result = PreloadResult(ticket.request_id, "failed", error=str(error))
            self._join_timer.start()

    @Slot(object)
    def _revoked(self, ticket):
        ticket.close_dialog()
        if self._current is ticket:
            self._current = None
        if self._pending is ticket:
            self._pending = None
            ticket.dispose()
        if self._active_ticket is ticket:
            self._active.requestInterruption()
        if not self.is_busy:
            self._shutdown_barrier.forget(self)

    def cancel_for(self, panel):
        for ticket in (self._current, self._pending, self._active_ticket):
            if ticket is not None and ticket.owner() is panel:
                ticket.cancel()

    @Slot()
    def _on_thread_finished(self):
        if self.sender() is self._active:
            self._retire_finished()

    @Slot()
    def _retire_finished(self):
        thread, ticket = self._active, self._active_ticket
        if thread is None:
            return
        # finished can precede TLS destructors. Zero-time wait observes, never blocks GUI.
        if not thread.wait(0):
            self._join_timer.start()
            return
        self._join_timer.stop()
        result = thread.result or PreloadResult(ticket.request_id, "failed", error="No load result")
        owner = ticket.owner()
        accepted = (self._current is ticket and not ticket.cancelled.is_set()
                    and owner is not None and isValid(owner) and not self._closing)
        if accepted:
            try:
                if ticket.settings_manager is not None or getattr(owner, "context_ports", None) is None:
                    accepted = request_still_current(ticket.snapshot)
                else:
                    current = _snapshot_request(owner, ticket.mode_key)
                    accepted = current.configuration_key == ticket.snapshot.configuration_key
                if accepted and result.provenance is not None:
                    accepted = (list(file_identity(ticket.snapshot.checkpoint))
                                == result.provenance.get("file_identity"))
            except Exception:
                accepted = False
        self._active = self._active_ticket = None
        if self._current is ticket:
            self._current = None
        ticket.close_dialog()
        if accepted:
            try:
                self._present_result(owner, ticket, result)
            except Exception:
                logger.exception("Could not present SAM load result")
            self.completed.emit(result)
        else:
            result = PreloadResult(ticket.request_id, "discarded", error=result.error)
        ticket.dispose()
        thread.deleteLater()
        if self._pending is not None and self._active is None:
            pending, self._pending = self._pending, None
            if not self._closing and self._current is pending and not pending.cancelled.is_set():
                self._start(pending)
            else:
                pending.dispose()
        self.settled.emit(result)
        if not self.is_busy:
            self._shutdown_barrier.forget(self)
            self.idle.emit()
            if self._delete_pending:
                self.deleteLater()

    def _present_result(self, owner, ticket, result):
        from ui_common import notifications
        if result.outcome == "failed":
            notifications.warning(owner,
                QCoreApplication.translate("SamModelPreloader", "Ошибка загрузки модели"),
                QCoreApplication.translate("SamModelPreloader", "Не удалось загрузить модель {}:\n{}").format(
                    ticket.mode_key, result.error))
        elif result.outcome == "succeeded" and ticket.notify_success:
            notifications.information(owner,
                QCoreApplication.translate("SamModelPreloader", "Загрузка модели"),
                QCoreApplication.translate("SamModelPreloader", "Модель загружена и готова"))

    @Slot()
    def shutdown(self):
        self._closing = True
        for ticket in (self._current, self._pending, self._active_ticket):
            if ticket is not None and isValid(ticket):
                ticket.cancel()
        if not self.is_busy:
            self._shutdown_barrier.forget(self)

    def event(self, event):
        if event.type() == QEvent.Type.DeferredDelete and self.is_busy:
            self._delete_pending = True
            self.shutdown()
            return True
        return super().event(event)


_controller = None


def is_sam_mode(mode_key: str) -> bool:
    return mode_key in _SAM_BACKEND_MAP


def preload_model(panel, mode_key: str, *, settings_manager=None, notify_success=False):
    global _controller
    if not is_sam_mode(mode_key):
        cancel_preload(panel)
        return None
    if not require_qt_gui_thread("SAM preload dialog", logger):
        return None
    app = QCoreApplication.instance()
    if _controller is None or not isValid(_controller):
        _controller = SAMPreloader(app)
    return _controller.request(panel, mode_key, settings_manager=settings_manager,
                               notify_success=notify_success)


def cancel_preload(panel):
    if _controller is not None and isValid(_controller):
        _controller.cancel_for(panel)


def has_active_preload() -> bool:
    return _controller is not None and isValid(_controller) and _controller.is_busy
