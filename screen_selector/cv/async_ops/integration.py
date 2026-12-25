"""CVPanel integration for the shared background-job controller."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from PySide6.QtCore import QCoreApplication, QObject, Signal, Slot
from PySide6.QtWidgets import QVBoxLayout

from runtime.qt_jobs import JobResult, QtJobController
from ui_common.application_shutdown import application_shutdown_barrier
from screen_selector.cv.contracts import CVPanelLike

from .processing import CVApplyPublication, CVApplyRequest, execute_cv_apply_request
from .automatic_replacement import replaces_automatic_commit
from .progress_widget import ProcessingProgressWidget
from .run_journal import CVRunJournal, journaled_request


class CVApplyJobCoordinator(QObject):
    completed = Signal(object, object, object)
    work_completed = Signal(object, object)

    def __init__(self, panel: CVPanelLike) -> None:
        super().__init__(panel)
        self._panel = panel
        self.runs = CVRunJournal()
        context = getattr(panel, "execution_context", None)
        self._owner_id = str(getattr(context, "owner_id", "main-roi") or "main-roi")
        self._jobs = QtJobController(
            self,
            current_context_revision=self._current_context_revision,
        )
        self._jobs.finished.connect(self._on_finished)
        self._jobs.idle.connect(self._on_idle)
        self._callback: Callable[[JobResult], CVApplyPublication | None] | None = None
        self._active_request: CVApplyRequest | None = None
        self._pending: (
            tuple[
                CVApplyRequest,
                Callable[[JobResult], CVApplyPublication | None],
            ]
            | None
        ) = None
        application_shutdown_barrier().watch_tasks(self, self.active_task_descriptions)

    def active_task_descriptions(self) -> list[str]:
        requests = (self._active_request, self._pending[0] if self._pending else None)
        if self.is_running and any(request is not None and not request.live_preview
                                   for request in requests):
            return [self.tr("Обработка CV будет отменена; незавершённый результат не будет сохранён или применён.")]
        return []

    @property
    def is_running(self) -> bool:
        return self._jobs.is_running

    @property
    def active_request(self) -> CVApplyRequest | None:
        return self._active_request

    def submit(
        self,
        request: CVApplyRequest,
        callback: Callable[[JobResult], CVApplyPublication | None],
    ) -> bool:
        if request.owner_id != self._owner_id:
            raise ValueError("CV apply request owner does not match panel job owner")
        self.runs.begin(self._panel, request)
        if self._jobs.is_running:
            if request.automatic and not request.live_preview:
                previous = self._pending[0] if self._pending is not None else self._active_request
                if previous is not None and replaces_automatic_commit(request, previous):
                    if self._pending is not None:
                        from .original_target import release_request_guard
                        release_request_guard(self._panel, self._pending[0])
                        self.runs.supersede(self._pending[0])
                    self._pending = (request, callback)
                    self.runs.supersede(self._active_request, draining=True)
                    self._jobs.cancel("Superseded by newer automatic saved CV processing.")
                    return True
            pending_commit = bool(
                self._pending is not None and not self._pending[0].live_preview
            )
            if pending_commit:
                # The first committed snapshot wins. A preview can be dropped,
                # while another commit must observe normal backpressure.
                if request.live_preview:
                    self.runs.supersede(request)
                    return True
                self.runs.fail(request, "job_overlap", "Another CV run is active.")
                return False
            if request.live_preview:
                if self._pending is not None:
                    from .original_target import release_request_guard
                    release_request_guard(self._panel, self._pending[0])
                    self.runs.supersede(self._pending[0])
                self._pending = (request, callback)
                if (
                    self._active_request is not None
                    and self._active_request.live_preview
                ):
                    self.runs.supersede(self._active_request, draining=True)
                    self._jobs.cancel("Superseded by a newer live CV preview.")
                return True
            if (
                self._active_request is not None
                and self._active_request.live_preview
            ):
                # Apply owns an immutable ROI/params/context snapshot. Let it
                # replace only a disposable preview; committed work still
                # retains normal overlap backpressure.
                if self._pending is not None:
                    self.runs.supersede(self._pending[0])
                self._pending = (request, callback)
                self.runs.supersede(self._active_request, draining=True)
                self._jobs.cancel("Superseded by a committed CV apply.")
                return True
            self.runs.fail(request, "job_overlap", "Another CV run is active.")
            return False
        self._start(request, callback)
        return True

    def cancel(self, reason: str = "CV processing was cancelled by the user.") -> bool:
        if self._pending is not None:
            from .original_target import release_request_guard
            release_request_guard(self._panel, self._pending[0])
            self.runs.cancel(self._pending[0], reason)
        self._pending = None
        return self._jobs.cancel(reason)

    def _start(
        self,
        request: CVApplyRequest,
        callback: Callable[[JobResult], CVApplyPublication | None],
    ) -> None:
        self._active_request = request
        self._callback = callback
        self._set_controls_enabled(False)
        progress = getattr(self._panel, "_progress_widget", None)
        if progress is not None:
            from .work_request import processing_label
            progress.show_processing(
                processing_label(request),
                show_dialog=not request.live_preview,
            )
        run = journaled_request(request)
        try:
            self._jobs.start(
                f"cv_apply:{self._owner_id}",
                lambda job_request, token: execute_cv_apply_request(
                    job_request,
                    token,
                    request,
                ),
                context_revision=request.context_revision,
                timeout_seconds=300.0,
                job_id=run.run_id if run is not None else "",
            )
        except Exception as exc:
            self.runs.fail(request, "launch_failed", exc)
            from .original_target import release_request_guard
            release_request_guard(self._panel, request)
            self._active_request = None
            self._callback = None
            self._set_controls_enabled(True)
            if progress is not None:
                progress.hide_processing()
            raise

    def shutdown(self) -> None:
        from .original_target import release_request_guard
        if self._active_request is not None:
            release_request_guard(self._panel, self._active_request)
        if self._pending is not None:
            release_request_guard(self._panel, self._pending[0])
        self._pending = None
        self._callback = None
        self._active_request = None
        self.runs.close_owner()
        self._jobs.cancel("CV panel owner was closed.")

    def _current_context_revision(self) -> str:
        if self._active_request is not None:
            from .original_target import request_current_revision
            return request_current_revision(self._panel, self._active_request)
        getter = getattr(self._panel, "current_selection_context_token", None)
        token = getter() if callable(getter) else None
        return str(getattr(token, "stable_key", "") or "")

    def _set_controls_enabled(self, enabled: bool) -> None:
        for name in ("apply_btn", "apply_now_btn", "save_btn"):
            widget = getattr(self._panel, name, None)
            if widget is not None:
                # Disabling a focused button advances Qt's focus chain and can
                # scroll the panel to an unrelated control outside the viewport.
                if not enabled and widget.hasFocus():
                    widget.clearFocus()
                widget.setEnabled(bool(enabled))

    @Slot(object)
    def _on_finished(self, result: JobResult) -> None:
        callback = self._callback
        request = self._active_request
        self._callback = None
        self._active_request = None
        publication = None
        try:
            if callback is not None:
                publication = callback(result)
            self.runs.finish(request, result, publication)
        except Exception as exc:
            self.runs.finish(request, result, failure=exc)
            raise
        finally:
            from .work_request import CVPanelWorkRequest
            if isinstance(request, CVPanelWorkRequest):
                self.work_completed.emit(request, result)
            else:
                self.completed.emit(request, result, publication)

    @Slot(object)
    def _on_idle(self, _request: Any) -> None:
        # Completion callbacks may start the next job before the old idle signal.
        if self._jobs.is_running:
            return
        pending = self._pending
        self._pending = None
        if pending is not None:
            request, callback = pending
            self._start(request, callback)
            return
        self._set_controls_enabled(True)
        progress = getattr(self._panel, "_progress_widget", None)
        if progress is not None:
            progress.hide_processing()


def init_async_processing(panel: CVPanelLike) -> None:
    panel._progress_widget = ProcessingProgressWidget(panel)
    panel._cv_apply_jobs = CVApplyJobCoordinator(panel)
    panel._progress_widget.cancel_requested.connect(panel._cv_apply_jobs.cancel)


def add_progress_widget_to_layout(panel: CVPanelLike, layout: QVBoxLayout) -> None:
    if hasattr(panel, "_progress_widget"):
        layout.addWidget(panel._progress_widget)
