"""Received changes of this copy: loading from the chat, review, switching and the report to the developer.

One controller serves the chat and the updates page. Signatures, file hashes and the store are
handled outside the interface thread, one operation after another.
"""

from __future__ import annotations

from collections import deque
from collections.abc import Callable
from dataclasses import replace
from functools import partial
import logging

from PySide6.QtCore import QObject, Qt, Signal
from PySide6.QtWidgets import QApplication, QWidget
from shiboken6 import isValid

from runtime.program_changes import startup
from runtime.program_changes.documents import ChangeRefused
from runtime.program_changes.store import OFF_PERSON, OFF_START_FAILED, OFF_WITHDRAWN, ChangeStore
from runtime.qt_jobs import QtJobController

from .review import (ChangeReview, ReceivedChange, offered_review, received_changes, received_review,
                     stored_review)
from .review_dialog import ChangeReviewDialog
from .texts import refusal_text, start_notices

logger = logging.getLogger(__name__)

_REPORT_ATTEMPTS = 3

Refusal = tuple[str, str]


def _attempt(work: Callable[[], object]) -> tuple[object, Refusal | None]:
    """An expected refusal is a result, not a failed background job."""
    try:
        return work(), None
    except ChangeRefused as error:
        return None, (error.code, error.detail)
    except OSError:
        logger.warning("The received changes are not accessible", exc_info=True)
        return None, ("storage_failed", "")


class ProgramChangesController(QObject):
    changed = Signal()

    def __init__(self, parent: QObject | None = None, *, store: ChangeStore | None = None,
                 activation: startup.Activation | None = None) -> None:
        super().__init__(parent)
        self._store = store or ChangeStore(startup.ROOT)
        self._activation = activation or startup.current()
        self._jobs = QtJobController(self)
        self._jobs.finished.connect(self._job_finished)
        self._queue: deque[tuple[Callable, Callable]] = deque()
        self._done: Callable | None = None
        self._refresh_queued = self._closed = False
        self._received: tuple[ReceivedChange, ...] = ()
        self._list_refusal: Refusal | None = None
        self._messages: dict[str, str] = {}
        self._switching: set[str] = set()
        self._session = None
        self._open_request: Callable[[str, QWidget | None], None] | None = None
        self._dialog: ChangeReviewDialog | None = None
        self._review_key: object = None  # what the window shows; a late answer about another one is ignored
        self._loading: dict[int, object] = {}  # request number -> the review that waits for the file
        self._reports: dict[str, str] = {}  # request hash -> action that the developer does not know yet
        self._sent: dict[int, tuple[str, str, int]] = {}  # number -> request hash, action, state version
        self._attempts: dict[tuple[str, str], int] = {}
        self._compared: set[str] = set()
        self._withdrawn: set[str] = set()  # tried since the last news of the site

    # --- State for the interface ----------------------------------------------------------------

    @property
    def anything_received(self) -> bool:
        return self._store.state_path.is_file()

    @property
    def received(self) -> tuple[ReceivedChange, ...]:
        """What is on this computer together with what the open conversation says about it."""
        if self._session is None or not self._session.recipient_scope:
            return self._received
        requests_by_digest = {item["document_sha256"]: item for item in self._requests()}
        from auth.chat.request_contract import MAX_REQUESTS  # A window without an account has this controller too.

        complete = len(requests_by_digest) < MAX_REQUESTS  # the site leaves out the oldest finished ones
        result = []
        for item in self._received:
            request = requests_by_digest.get(item.record.request_sha256)
            result.append(replace(
                item, elsewhere=request is None and complete,
                shipped_in=request["released_version"] if request and request["status"] == "shipped" else ""))
        return tuple(result)

    @property
    def notices(self) -> tuple[str, ...]:
        return start_notices(self.received, self._activation.turned_off)

    @property
    def list_problem(self) -> str:
        return refusal_text(*self._list_refusal) if self._list_refusal else ""

    @property
    def can_reset(self) -> bool:
        return self._list_refusal is not None and self._list_refusal[0] not in ("state_busy", "storage_failed")

    @property
    def switched_off(self) -> bool:
        return self._activation.switched_off

    @property
    def can_open_requests(self) -> bool:
        return self._open_request is not None

    def is_busy(self, change_id: str) -> bool:
        return change_id in self._switching

    def message(self, change_id: str) -> str:
        return self._messages.get(change_id, "")

    def set_request_opener(self, opener: Callable[[str, QWidget | None], None] | None) -> None:
        self._open_request = opener
        self.changed.emit()

    def open_request(self, request_sha256: str, window: QWidget | None = None) -> None:
        if self._open_request is not None:
            self._open_request(request_sha256, window)

    def refresh(self) -> None:
        if self._refresh_queued or self._closed:
            return
        if not self.anything_received:
            if self._received or self._list_refusal:
                self._received, self._list_refusal = (), None
                self.changed.emit()
            return
        self._refresh_queued = True
        self._run(partial(received_changes, self._store, frozenset(self._activation.applied),
                          dict(self._activation.refused)), self._refreshed)

    def _refreshed(self, received, refusal: Refusal | None) -> None:
        self._refresh_queued = False
        self._received, self._list_refusal = received or (), refusal
        self._withdraw_and_report()
        self._update_dialog()
        self.changed.emit()

    def reset(self) -> None:
        """Only for a damaged list: it is set aside, the program goes on without changes."""
        self._run(self._store.reset, lambda _value, refusal: self._after_reset(refusal))

    def _after_reset(self, refusal: Refusal | None) -> None:
        if refusal:
            self._list_refusal = refusal
        self.refresh()
        self.changed.emit()

    # --- One operation at a time ----------------------------------------------------------------

    def _run(self, work: Callable[[], object], done: Callable[[object, Refusal | None], None]) -> None:
        if not self._closed:
            self._queue.append((work, done))
            self._next()

    def _next(self) -> None:
        if self._done is None and self._queue and not self._closed:
            work, self._done = self._queue.popleft()
            self._jobs.start("program_changes", lambda _request, _token: _attempt(work))

    def _job_finished(self, result) -> None:
        done, self._done = self._done, None
        value, refusal = result.value if result.ok else (None, ("unexpected", ""))
        if done is not None and not self._closed:
            done(value, refusal)
        self._next()

    # --- The chat -------------------------------------------------------------------------------

    def attach(self, session) -> None:
        if session is self._session:
            return
        self.detach()
        self._session = session
        for signal, slot, kind in self._connections():
            signal.connect(slot, kind)
        self.refresh()

    def _connections(self):
        # An answer about a request comes as two signals in a row. The queued one sees both.
        queued, direct = Qt.ConnectionType.QueuedConnection, Qt.ConnectionType.AutoConnection
        return ((self._session.requests_changed, self._requests_changed, queued),
                (self._session.change_fetched, self._fetched, direct),
                (self._session.request_failed, self._request_failed, direct))

    def detach(self) -> None:
        if self._session is None:
            return
        if isValid(self._session):
            for signal, slot, _kind in self._connections():
                signal.disconnect(slot)
        self._session = None
        self._loading.clear()
        self._sent.clear()

    def _requests(self) -> list[dict]:
        return self._session.requests() if self._session is not None else []

    def _requests_changed(self) -> None:
        requests = self._requests()
        for number in self._loading.keys() - {item["number"] for item in requests}:
            self._loading_failed(number, "change_not_offered")  # another account or server
        for request in requests:
            sent = self._sent.get(request["number"])
            if sent is not None and sent[2] != request["state_version"]:
                del self._sent[request["number"]]
        self._withdrawn.clear()
        self._withdraw_and_report()
        if self._received:
            self._update_dialog()
            self.changed.emit()

    # --- Review ---------------------------------------------------------------------------------

    def review(self, number: int, parent: QWidget | None = None) -> None:
        """Show the change that the site offers for this request, loading it if it is not here yet."""
        key = self._open_dialog(("request", number), parent)
        request = next((item for item in self._requests() if item["number"] == number), None)
        if request is None or request["change"] is None:
            self._dialog.show_message(refusal_text("change_not_offered"))
            return
        self._run(partial(offered_review, self._store, request["change"]["sha256"]),
                  partial(self._stored_review_ready, key, number))

    def review_received(self, change_id: str, parent: QWidget | None = None) -> None:
        key = self._open_dialog(("change", change_id), parent)
        self._run(lambda: stored_review(self._store, self._store.record(change_id)), partial(self._show_review, key))

    def _open_dialog(self, subject: tuple, parent: QWidget | None) -> object:
        if not self._dialog_open:
            self._dialog = ChangeReviewDialog(parent)
            self._dialog.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose, True)
            self._dialog.switch_requested.connect(self.set_enabled)
            self._dialog.finished.connect(self._dialog_closed)
        else:
            self._dialog.show_loading()
        self._review_key = (*subject, object())
        self._dialog.show()
        self._dialog.raise_()
        self._dialog.activateWindow()
        return self._review_key

    @property
    def _dialog_open(self) -> bool:
        return self._dialog is not None and isValid(self._dialog)

    def _dialog_closed(self) -> None:
        self._dialog = self._review_key = None

    def _stored_review_ready(self, key, number: int, review: ChangeReview | None, refusal: Refusal | None) -> None:
        if review is not None or refusal is not None:
            self._show_review(key, review, refusal)
        elif key is self._review_key and self._session is not None:
            already = number in self._loading
            self._loading[number] = key
            if not already:
                self._session.fetch_change(number)

    def _fetched(self, number: int, data: bytes) -> None:
        key = self._loading.pop(number, None)
        request = next((item for item in self._requests() if item["number"] == number), None)
        if key is None or request is None:
            return
        self._run(partial(received_review, self._store, bytes(data), number, request["document_sha256"]),
                  partial(self._loaded_review_ready, key))

    def _loaded_review_ready(self, key, review: ChangeReview | None, refusal: Refusal | None) -> None:
        self._show_review(key, review, refusal)
        self.refresh()

    def _show_review(self, key, review: ChangeReview | None, refusal: Refusal | None) -> None:
        if key is not self._review_key or not self._dialog_open:
            return
        if review is None:
            self._dialog.show_message(refusal_text(*refusal))
            return
        self._dialog.show_review(review)
        self._update_dialog()

    def _update_dialog(self) -> None:
        change_id = self._dialog.change_id if self._dialog_open else ""
        item = next((item for item in self.received if item.record.id == change_id), None)
        if item is not None:
            self._dialog.show_state(item, switched_off=self.switched_off, busy=self.is_busy(change_id),
                                    message=self.message(change_id))

    # --- Switching ------------------------------------------------------------------------------

    def set_enabled(self, change_id: str, on: bool) -> None:
        """Takes effect at the next start; the running program stays as it is."""
        self._switch(change_id, on, OFF_PERSON)

    def _switch(self, change_id: str, on: bool, reason: str) -> None:
        if change_id in self._switching:
            return
        self._switching.add(change_id)
        self._messages.pop(change_id, None)
        self._run((lambda: self._store.enable(change_id)) if on else
                  (lambda: self._store.disable(change_id, reason)), partial(self._switched, change_id, on, reason))
        self._update_dialog()
        self.changed.emit()

    def _switched(self, change_id: str, on: bool, reason: str, record, refusal: Refusal | None) -> None:
        self._switching.discard(change_id)
        if refusal is not None:
            self._messages[change_id] = refusal_text(*refusal)
        else:
            self._received = tuple(replace(item, record=record) if item.record.id == change_id else item
                                   for item in self._received)
            if reason == OFF_PERSON:
                action = "installed" if on else "reverted"
                self._attempts.pop((record.request_sha256, action), None)
                self._reports[record.request_sha256] = action
        self.refresh()
        self._update_dialog()
        self.changed.emit()

    def _withdraw_and_report(self) -> None:
        requests_by_digest = {item["document_sha256"]: item for item in self._requests()}
        for item in self._received:
            record, request = item.record, requests_by_digest.get(item.record.request_sha256)
            if request is None:
                continue
            offered = request["change"]
            if offered is None:
                if record.off_reason != OFF_WITHDRAWN and record.id not in self._withdrawn:
                    self._withdrawn.add(record.id)
                    self._switch(record.id, False, OFF_WITHDRAWN)
            elif offered["sha256"] == record.package and record.request_sha256 not in self._compared:
                # What was switched without the chat, or by a failed start, is reported once here.
                self._compared.add(record.request_sha256)
                if record.enabled and request["feedback"] == "reverted":
                    self._reports.setdefault(record.request_sha256, "installed")
                elif (record.off_reason in (OFF_PERSON, OFF_START_FAILED)
                      and request["feedback"] not in ("reverted", "not_it")):
                    self._reports.setdefault(record.request_sha256, "reverted")
        for sha256 in tuple(self._reports.keys() & requests_by_digest.keys()):
            request, action = requests_by_digest[sha256], self._reports.pop(sha256)
            self._sent[request["number"]] = (sha256, action, request["state_version"])
            self._session.act_on_request(request["number"], action)

    def _loading_failed(self, number: int, code: str) -> None:
        if self._loading.pop(number) is self._review_key and self._dialog_open:
            self._dialog.show_message(refusal_text(code))

    def _request_failed(self, number: int, code: str) -> None:
        if number in self._loading:
            self._loading_failed(number, code)
            return
        sent = self._sent.pop(number, None)
        if sent is None:
            return
        sha256, action, _version = sent
        attempts = self._attempts[sha256, action] = self._attempts.get((sha256, action), 0) + 1
        if code in ("state_changed", "operation_in_progress") and attempts < _REPORT_ATTEMPTS:
            self._reports.setdefault(sha256, action)  # goes out with the new state of the request
            return
        logger.warning("The developer is not told about request %s: %s", number, code)
        for item in self._received:
            if item.record.request_sha256 == sha256:
                self._messages[item.record.id] = self.tr("Сообщить об этом разработчику не удалось.")
        self._update_dialog()
        self.changed.emit()

    def cleanup(self) -> None:
        if self._closed:
            return
        self._closed = True
        self.detach()
        self._queue.clear()
        self._open_request = None
        if self._dialog_open:
            self._dialog.close()
        self._jobs.shutdown()


def program_changes_controller() -> ProgramChangesController:
    """The controller of this process. Creating it reads nothing; the updates page needs it without a chat."""
    app = QApplication.instance()
    if not isinstance(app, QApplication):
        raise RuntimeError("Received changes require QApplication")
    controller = getattr(app, "_program_changes", None)
    if controller is None or not isValid(controller) or controller._closed:
        controller = app._program_changes = ProgramChangesController(app)
    return controller
