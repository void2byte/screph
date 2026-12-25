"""Execution-owned live window binding for a saved project.

Saved hints never identify a native window. The startup picker confirms a live
claim in this process; every later coordinate read resolves that same claim.
This synchronous facade is for generated programs/worker threads, not Qt slots.
"""
from __future__ import annotations

from contextlib import contextmanager
from pathlib import Path
import threading
import time

from screph_capture.window_capture_session import WindowCaptureSession
from screph_capture.window_contracts import WindowInfo
from screph_capture.window_target import WindowHint, WindowReference
from screph_process.messages import translate


class ProjectWindowBindingError(ValueError):
    """A program has no usable confirmed live window."""


class ProjectWindowCleanupError(ProjectWindowBindingError):
    """The previous window owner is retained until cleanup is proved."""


_RETAINED: set[ProjectWindowBinding] = set()
_RETAINED_LOCK = threading.Lock()
_APPLICATION = None


def _assert_program_thread() -> None:
    # A standalone program can keep a QApplication after its startup dialog.
    # Its normal execution is outside a Qt event loop. Active GUI callbacks
    # must use WindowCaptureSession's asynchronous tickets directly instead.
    import sys
    qt = sys.modules.get("PySide6.QtCore")
    if qt is None:
        return
    app = qt.QCoreApplication.instance()
    thread = qt.QThread.currentThread()
    if app is not None and thread is app.thread() and thread.loopLevel() > 0:
        raise ProjectWindowBindingError(translate(
            "AutomationMessages",
            "Синхронная привязка окна недоступна из обработчика Qt.",
        ))


def _clean(session: WindowCaptureSession) -> bool:
    state = session.snapshot()
    return state.get("cleanup_complete") is True and state.get("thread_alive") is False


def _release_completed() -> None:
    with _RETAINED_LOCK:
        for binding in tuple(_RETAINED):
            if _clean(binding.session):
                _RETAINED.discard(binding)


class ProjectWindowBinding:
    """One explicitly selected claim; never recreates or auto-matches it."""

    def __init__(self, hint: WindowHint, *, session: WindowCaptureSession | None = None,
                 project_identity: tuple[Path, str] | None = None):
        if not isinstance(hint, WindowHint):
            raise ValueError("A project window binding requires a typed saved hint")
        _release_completed()
        with _RETAINED_LOCK:
            if _RETAINED:
                raise ProjectWindowCleanupError(translate(
                    "AutomationMessages",
                    "Предыдущая привязка окна ещё не освобождена.",
                ))
        if session is None:
            from screph_capture.window_provider_factory import create_window_capture_session
            session = create_window_capture_session()
        self.hint = hint
        self.session = session
        self._project_identity = project_identity
        self._reference: WindowReference | None = None
        self._revision: int | None = None
        self._closed = False
        self._operation_lock = threading.RLock()

    def _wait(self, ticket):
        _assert_program_thread()
        while True:
            result = ticket.poll()
            if result is not None:
                if not result.ok:
                    raise ProjectWindowBindingError(
                        translate(
                            "AutomationMessages",
                            "Выбранное окно недоступно; выберите окно заново "
                            "({error_code}).",
                        ).format(error_code=result.error_code)
                    )
                return result.value
            remaining = ticket.deadline - time.monotonic()
            if remaining <= 0:
                self.session.request_close()
                raise ProjectWindowBindingError(translate(
                    "AutomationMessages",
                    "Истекло время ответа выбранного окна.",
                ))
            threading.Event().wait(min(0.01, remaining))

    def accept_selection(self, window: WindowInfo) -> None:
        """Adopt only the selection already confirmed by this session's picker."""
        if not isinstance(window, WindowInfo):
            raise ValueError("A live typed window is required")
        with self._operation_lock:
            state = self.session.snapshot()
            if (self._closed or state["state"] != "active"
                    or state["selected_reference"] != window.reference
                    or state["authority"] != window.reference.authority):
                raise ProjectWindowBindingError(translate(
                    "AutomationMessages",
                    "Выбор окна устарел; выберите окно заново.",
                ))
            self._reference = window.reference
            self._revision = state["selection_revision"]

    def current_window(self, *, timeout: float = 2.5) -> WindowInfo:
        """Resolve live physical geometry; a dead/rebound claim never uses cache."""
        _assert_program_thread()
        with self._operation_lock:
            self._check_selection()
            window = self._wait(self.session.resolve(self._reference, timeout=timeout))
            self._check_selection()
            if (not isinstance(window, WindowInfo) or window.reference != self._reference
                    or not window.mapped or window.minimized):
                raise ProjectWindowBindingError(translate(
                    "AutomationMessages",
                    "Выбранное окно сейчас недоступно.",
                ))
            return window

    def validate_document(self, document) -> None:
        if (self._project_identity is not None
                and self._project_identity != (document.path, document.sha256)):
            raise ProjectWindowBindingError(translate(
                "AutomationMessages",
                "Проект изменился после выбора окна; запустите программу заново.",
            ))

    def _check_selection(self) -> None:
        state = self.session.snapshot()
        if (self._closed or self._reference is None or state["state"] != "active"
                or state["selected_reference"] != self._reference
                or state["selection_revision"] != self._revision
                or state["authority"] != self._reference.authority):
            raise ProjectWindowBindingError(translate(
                "AutomationMessages",
                "Нет действующей привязки окна; выберите окно заново.",
            ))

    def close(self, *, timeout: float = 3.0) -> bool:
        """Request bounded cleanup and retain this owner on incomplete proof."""
        if not isinstance(timeout, (int, float)) or isinstance(timeout, bool) or not 0 < timeout <= 30:
            raise ValueError("Invalid project window cleanup timeout")
        with self._operation_lock:
            self._closed = True
            self._reference = None
            self._revision = None
            with _RETAINED_LOCK:
                _RETAINED.add(self)
            self.session.request_close()
        _assert_program_thread()
        deadline = time.monotonic() + timeout
        while not _clean(self.session):
            state = self.session.snapshot()
            if state.get("thread_alive") is False or time.monotonic() >= deadline:
                return False
            threading.Event().wait(min(0.01, max(0.0, deadline - time.monotonic())))
        with _RETAINED_LOCK:
            _RETAINED.discard(self)
        return True

    def retry_cleanup(self, *, timeout: float = 3.0) -> bool:
        """Explicit retry of the same retained owner; no replacement provider."""
        if not self._closed:
            raise ProjectWindowCleanupError(translate(
                "AutomationMessages",
                "Сначала закройте привязку окна.",
            ))
        self.session.retry_cleanup(timeout=timeout)
        return self.close(timeout=timeout)


def retry_project_window_cleanup(*, timeout: float = 3.0) -> bool:
    """Retry retained program owners before a later explicit startup attempt."""
    _assert_program_thread()
    _release_completed()
    with _RETAINED_LOCK:
        bindings = tuple(_RETAINED)
    return all([binding.retry_cleanup(timeout=timeout) for binding in bindings])


def _select_window_interactively(binding: ProjectWindowBinding) -> WindowInfo:
    global _APPLICATION
    _assert_program_thread()
    from PySide6.QtCore import QCoreApplication, QThread
    from PySide6.QtWidgets import QApplication, QDialog
    from screen_selector.capture.ui.window_binding_dialog import WindowBindingDialog

    app = QCoreApplication.instance()
    if app is None:
        if threading.current_thread() is not threading.main_thread():
            raise ProjectWindowBindingError(translate(
                "AutomationMessages",
                "Для выбора окна требуется главный поток QApplication.",
            ))
        _APPLICATION = app = QApplication(["Screph project window"])
    if not isinstance(app, QApplication) or QThread.currentThread() is not app.thread():
        raise ProjectWindowBindingError(translate(
            "AutomationMessages",
            "Для выбора окна требуется главный поток QApplication.",
        ))
    dialog = WindowBindingDialog(binding.session, hint=binding.hint)
    try:
        if dialog.exec() != QDialog.DialogCode.Accepted or dialog.selected_window is None:
            raise ProjectWindowBindingError(translate(
                "AutomationMessages",
                "Выбор окна отменён; программа не запущена.",
            ))
        return dialog.selected_window
    finally:
        dialog.deleteLater()


@contextmanager
def open_project_window_binding(json_path: str | Path):
    """Confirm a fresh window at program startup; non-window projects need none."""
    from .projects import (
        _require_project_json_path, _project_source_coordinate_context, _source_bounding_box,
        project_window_hint,
    )
    from .project_validation import load_and_validate_gui_project

    path = _require_project_json_path(json_path)
    document, _report = load_and_validate_gui_project(path)
    source_projection = _project_source_coordinate_context(document.payload)
    for element in document.payload["gui_elements"]:
        _source_bounding_box(element["bounding_box"], source_projection)
    hint = project_window_hint(document.payload)
    if hint is None:
        yield None
        return
    binding = ProjectWindowBinding(hint, project_identity=(document.path, document.sha256))
    try:
        binding.accept_selection(_select_window_interactively(binding))
        yield binding
    finally:
        if not binding.close():
            raise ProjectWindowCleanupError(
                translate(
                    "AutomationMessages",
                    "Не удалось освободить источник окна. Он удерживается; новая привязка "
                    "запрещена.",
                )
            )
