"""One owner-aware scheduler shared by presentation CV panels."""

from __future__ import annotations

from collections import deque
from dataclasses import dataclass
import uuid
import time
from typing import Callable

from PySide6.QtCore import QCoreApplication, QObject, Signal, Slot

from runtime.qt_jobs import JobResult, QtJobController, JobRequest, JobStatus, JobError, JobErrorCode
from screen_selector.cv.panel.execution_context import CVExecutionOwnerRequest
from screen_selector.cv.panel.roles import CVExecutionResourceClass

from .processing import CVApplyRequest, execute_cv_apply_request
from .automatic_replacement import replaces_automatic_commit
from .run_journal import CVRunJournal, journaled_request


@dataclass(slots=True)
class _ScheduledApply:
    owner: CVExecutionOwnerRequest
    request: CVApplyRequest
    callback: Callable[[JobResult], None]
    current_revision: Callable[[], str]


class _ResourceLane(QObject):
    def __init__(self, scheduler: "CVExecutionScheduler", resource_class) -> None:
        super().__init__(scheduler)
        self.scheduler = scheduler
        self.resource_class = CVExecutionResourceClass(resource_class)
        self.queue: deque[_ScheduledApply] = deque()
        self.active: _ScheduledApply | None = None
        self.jobs = QtJobController(
            self,
            current_context_revision=self._current_context_revision,
        )
        self.jobs.finished.connect(self._on_finished)
        self.jobs.idle.connect(self._on_idle)

    def _current_context_revision(self) -> str:
        return self.active.current_revision() if self.active is not None else ""

    def contains_owner(self, owner_id: str) -> bool:
        return bool(
            (self.active is not None and self.active.owner.owner_id == owner_id)
            or any(item.owner.owner_id == owner_id for item in self.queue)
        )

    def enqueue(self, item: _ScheduledApply) -> None:
        self.queue.append(item)
        if self.active is None and not self.jobs.is_running:
            self._start_next()

    def supersede_live_preview(self, item: _ScheduledApply) -> bool:
        owner_id = item.owner.owner_id
        if any(
            queued.owner.owner_id == owner_id
            and not queued.request.live_preview
            for queued in self.queue
        ):
            # A committed snapshot must not be displaced by parameter-change
            # previews arriving while cancellation is still being delivered.
            self.scheduler.runs.supersede(item.request)
            return True
        self._drop_queued(owner_id)
        if self.active is not None and self.active.owner.owner_id == owner_id:
            if not self.active.request.live_preview:
                return False
            self.queue.appendleft(item)
            self.scheduler.runs.supersede(self.active.request, draining=True)
            self.jobs.cancel("Superseded by a newer live CV preview.")
            return True
        self.queue.append(item)
        if self.active is None and not self.jobs.is_running:
            self._start_next()
        return True

    def _drop_queued(self, owner_id: str) -> None:
        kept: deque[_ScheduledApply] = deque()
        for queued in self.queue:
            if queued.owner.owner_id != owner_id:
                kept.append(queued)
            else:
                self.scheduler.runs.supersede(queued.request)
        self.queue = kept

    def supersede_live_preview_with_commit(self, item: _ScheduledApply) -> bool:
        """Replace only disposable work for this owner with a committed apply."""

        owner_id = item.owner.owner_id
        owner_items = [queued for queued in self.queue if queued.owner.owner_id == owner_id]
        active = self.active if self.active is not None and self.active.owner.owner_id == owner_id else None
        previous = owner_items[-1] if owner_items else active
        if previous is not None and replaces_automatic_commit(item.request, previous.request):
            # Keep other owners' place in the lane; this owner retains only its
            # newest immutable request while the obsolete worker drains.
            replacement: deque[_ScheduledApply] = deque()
            replaced = False
            for queued in self.queue:
                if queued.owner.owner_id != owner_id:
                    replacement.append(queued)
                elif not replaced:
                    replacement.append(item)
                    replaced = True
            if not replaced:
                replacement.appendleft(item)
            self.queue = replacement
            for queued in owner_items:
                self.scheduler.runs.supersede(queued.request)
            if active is not None:
                self.scheduler.runs.supersede(active.request, draining=True)
                self.jobs.cancel("Superseded by newer automatic saved CV processing.")
            return True
        if any(
            queued.owner.owner_id == owner_id
            and not queued.request.live_preview
            for queued in self.queue
        ):
            return False
        if self.active is not None and self.active.owner.owner_id == owner_id:
            if not self.active.request.live_preview:
                return False
            self._drop_queued(owner_id)
            self.queue.appendleft(item)
            self.scheduler.runs.supersede(self.active.request, draining=True)
            self.jobs.cancel("Superseded by a committed CV apply.")
            return True

        owner_items = [
            queued for queued in self.queue if queued.owner.owner_id == owner_id
        ]
        if not owner_items:
            return False

        replaced = False
        replacement: deque[_ScheduledApply] = deque()
        for queued in self.queue:
            if queued.owner.owner_id != owner_id:
                replacement.append(queued)
            elif not replaced:
                replacement.append(item)
                replaced = True
        self.queue = replacement
        for queued in owner_items:
            self.scheduler.runs.supersede(queued.request)
        return True

    def has_queued_owner(self, owner_id: str) -> bool:
        return any(item.owner.owner_id == owner_id for item in self.queue)

    def cancel_owner(self, owner_id: str, reason: str) -> bool:
        removed = False
        if self.queue:
            cancelled = [item for item in self.queue if item.owner.owner_id == owner_id]
            kept = deque(item for item in self.queue if item.owner.owner_id != owner_id)
            removed = len(kept) != len(self.queue)
            self.queue = kept
            for item in cancelled:
                item.callback(JobResult(
                    request=JobRequest(item.owner.job_id, "cv_apply", 0,
                                       item.request.context_revision, time.monotonic(), None),
                    status=JobStatus.CANCELLED,
                    error=JobError(JobErrorCode.CANCELLED, reason),
                ))
        if self.active is not None and self.active.owner.owner_id == owner_id:
            removed = self.jobs.cancel(reason) or removed
        return removed

    def _start_next(self) -> None:
        if self.active is not None or self.jobs.is_running or not self.queue:
            return
        # Validate on the GUI thread at actual dispatch, not only after execution.
        # A queued object-bound request may have lost its source/target authority.
        while self.queue:
            item = self.queue[0]
            if item.current_revision() == item.request.context_revision:
                break
            self.queue.popleft()
            rejected = JobResult(
                request=JobRequest(item.owner.job_id, "cv_apply", 0,
                                   item.request.context_revision, time.monotonic(), None),
                status=JobStatus.STALE,
                error=JobError(JobErrorCode.STALE_RESULT, "CV target changed before dispatch"),
            )
            item.callback(rejected)
            self.scheduler.job_finished.emit(item.owner, rejected)
            self.scheduler.owner_running_changed.emit(item.owner.owner_id, False)
        if not self.queue:
            return
        self.active = self.queue.popleft()
        item = self.active
        self.scheduler.owner_running_changed.emit(item.owner.owner_id, True)
        self.scheduler.job_started.emit(item.owner)
        try:
            self.jobs.start(
                f"cv_apply:{self.resource_class.value}:{item.owner.owner_id}",
                lambda job_request, token: execute_cv_apply_request(
                    job_request,
                    token,
                    item.request,
                ),
                context_revision=item.request.context_revision,
                timeout_seconds=300.0,
                job_id=item.owner.job_id,
            )
        except Exception as exc:
            # No worker means no idle signal: the lane has to be freed here.
            self.active = None
            self.scheduler.runs.fail(item.request, "launch_failed", exc)
            self.scheduler.owner_running_changed.emit(item.owner.owner_id, False)
            raise

    @Slot(object)
    def _on_finished(self, result: JobResult) -> None:
        item = self.active
        if item is not None:
            item.callback(result)
            self.scheduler.job_finished.emit(item.owner, result)

    @Slot(object)
    def _on_idle(self, _request) -> None:
        completed_owner_id = (
            self.active.owner.owner_id if self.active is not None else ""
        )
        self.active = None
        self._start_next()
        if (
            completed_owner_id
            and not self.scheduler.owner_is_running(completed_owner_id)
        ):
            self.scheduler.owner_running_changed.emit(completed_owner_id, False)


class CVExecutionScheduler(QObject):
    """Serialize work per resource class while preserving panel ownership."""

    job_started = Signal(object)
    job_finished = Signal(object, object)
    owner_running_changed = Signal(str, bool)

    def __init__(self, parent: QObject | None = None) -> None:
        super().__init__(parent)
        # One journal for all panels of the window: it outlives a closed panel.
        self.runs = CVRunJournal()
        self._lanes = {
            resource_class: _ResourceLane(self, resource_class)
            for resource_class in CVExecutionResourceClass
        }

    def submit(
        self,
        owner: CVExecutionOwnerRequest,
        request: CVApplyRequest,
        callback: Callable[[JobResult], None],
        *,
        current_revision: Callable[[], str],
    ) -> bool:
        if request.owner_id != owner.owner_id:
            raise ValueError("CV request owner does not match scheduler owner")
        lane = self._lanes[owner.resource_class]
        if lane.contains_owner(owner.owner_id):
            if request.live_preview:
                return lane.supersede_live_preview(
                    _ScheduledApply(owner, request, callback, current_revision)
                )
            return lane.supersede_live_preview_with_commit(
                _ScheduledApply(owner, request, callback, current_revision)
            )
        lane.enqueue(_ScheduledApply(owner, request, callback, current_revision))
        return True

    def cancel_owner(
        self,
        owner_id: str,
        reason: str = "CV presentation processing was cancelled.",
    ) -> bool:
        return any(
            lane.cancel_owner(str(owner_id or ""), reason)
            for lane in self._lanes.values()
        )

    def shutdown(self) -> None:
        for lane in self._lanes.values():
            for owner_id in {item.owner.owner_id for item in lane.queue}:
                lane.cancel_owner(owner_id, "CV scheduler was closed.")
            lane.jobs.shutdown()
        self.runs.close_owner()

    def has_queued_owner(self, owner_id: str) -> bool:
        return any(
            lane.has_queued_owner(str(owner_id or ""))
            for lane in self._lanes.values()
        )

    def owner_is_running(self, owner_id: str) -> bool:
        normalized = str(owner_id or "")
        return any(lane.contains_owner(normalized) for lane in self._lanes.values())


class CVPanelScheduledJobPort(QObject):
    """Panel-scoped facade over the shared scheduler; it owns no worker lane."""

    completed = Signal(object, object, object)
    work_completed = Signal(object, object)

    def __init__(
        self,
        scheduler: CVExecutionScheduler,
        *,
        owner_id: str,
        resource_class: CVExecutionResourceClass = CVExecutionResourceClass.CPU,
        on_submit: Callable[[CVApplyRequest], None] | None = None,
        on_finished: Callable[[JobResult], None] | None = None,
        manage_panel_controls: bool = True,
    ) -> None:
        super().__init__(scheduler)
        self.scheduler = scheduler
        self.owner_id = str(owner_id or "")
        self.resource_class = CVExecutionResourceClass(resource_class)
        self.on_submit = on_submit
        self.on_finished = on_finished
        self.manage_panel_controls = bool(manage_panel_controls)
        self.panel = None
        self._closed = False

    @property
    def runs(self) -> CVRunJournal:
        return self.scheduler.runs

    def bind_panel(self, panel) -> None:
        self.setParent(panel)
        self.panel = panel

    @property
    def active_request(self) -> CVApplyRequest | None:
        if self._closed:
            return None
        for lane in self.scheduler._lanes.values():
            # A committed request queued behind a cancelled preview is the
            # owner's current submission, even before a worker lane is free.
            for item in reversed(lane.queue):
                if item.owner.owner_id == self.owner_id:
                    return item.request
            if lane.active is not None and lane.active.owner.owner_id == self.owner_id:
                return lane.active.request
        return None

    @property
    def is_running(self) -> bool:
        return any(
            lane.contains_owner(self.owner_id)
            for lane in self.scheduler._lanes.values()
        )

    def submit(self, request: CVApplyRequest, callback) -> bool:
        if self._closed or self.panel is None:
            return False
        context = self.panel.execution_context
        run = journaled_request(request)
        owner = CVExecutionOwnerRequest(
            job_id=run.run_id if run is not None else uuid.uuid4().hex,
            owner_id=self.owner_id,
            resource_class=self.resource_class,
            context_token=context.context_token,
            cancellation_group=self.owner_id,
        )
        self.runs.begin(self.panel, request)
        try:
            accepted = self.scheduler.submit(
                owner,
                request,
                lambda result: self._finish(request, result, callback),
                current_revision=lambda: self._request_revision(request),
            )
        except Exception as exc:
            self.runs.fail(request, "launch_failed", exc)
            raise
        if not accepted:
            self.runs.fail(request, "job_overlap", "Another CV run is active.")
        else:
            from .work_request import CVPanelWorkRequest
            if self.on_submit is not None and not isinstance(request, CVPanelWorkRequest):
                self.on_submit(request)
            if self.manage_panel_controls:
                self._set_controls_enabled(False)
            if self.manage_panel_controls:
                progress = getattr(self.panel, "_progress_widget", None)
                if progress is not None:
                    from .work_request import processing_label
                    progress.show_processing(
                        processing_label(request, scheduled=True),
                        show_dialog=not request.live_preview,
                    )
        return accepted

    def cancel(self, reason: str = "") -> bool:
        cancelled = self.scheduler.cancel_owner(self.owner_id, reason or "CV processing cancelled.")
        # A queued request is removed without a worker callback. Restore this
        # panel now; another owner's active request keeps its own controls.
        if not self.is_running and self.manage_panel_controls:
            self._set_controls_enabled(True)
            progress = getattr(self.panel, "_progress_widget", None)
            if progress is not None:
                progress.hide_processing()
        return cancelled

    def shutdown(self) -> None:
        if self._closed:
            return
        self._closed = True
        from .original_target import release_request_guard
        # Retain original lane values after closing this panel facade.
        for lane in self.scheduler._lanes.values():
            if lane.active is not None and lane.active.owner.owner_id == self.owner_id:
                release_request_guard(self.panel, lane.active.request)
        self.runs.close_owner(self.owner_id)
        self.scheduler.cancel_owner(self.owner_id, "CV panel owner was closed.")
        self.panel = None

    def _current_context_revision(self) -> str:
        getter = getattr(self.panel, "current_selection_context_token", None)
        token = getter() if callable(getter) else None
        return str(getattr(token, "stable_key", "") or "")

    def _request_revision(self, request):
        from .original_target import request_current_revision
        return request_current_revision(self.panel, request) if not self._closed else ""

    def _finish(self, request: CVApplyRequest, result: JobResult, callback) -> None:
        if self._closed:
            from .original_target import release_request_guard
            release_request_guard(self.panel, request)
            return
        publication = None
        try:
            from .work_request import CVPanelWorkRequest
            if self.on_finished is not None and not isinstance(request, CVPanelWorkRequest):
                self.on_finished(result)
            publication = callback(result)
            self.runs.finish(request, result, publication)
        except Exception as exc:
            self.runs.finish(request, result, failure=exc)
            raise
        finally:
            if isinstance(request, CVPanelWorkRequest):
                self.work_completed.emit(request, result)
            else:
                self.completed.emit(request, result, publication)
            if not self.scheduler.has_queued_owner(self.owner_id):
                if self.manage_panel_controls:
                    self._set_controls_enabled(True)
                if self.manage_panel_controls:
                    progress = getattr(self.panel, "_progress_widget", None)
                    if progress is not None:
                        progress.hide_processing()

    def _set_controls_enabled(self, enabled: bool) -> None:
        if self.panel is None:
            return
        router = getattr(self.panel, "roi_source_router", None)
        descriptor = getattr(router, "descriptor", None)
        if enabled and descriptor is not None:
            enabled = bool(getattr(descriptor, "available", False))
        for name in ("apply_btn", "apply_now_btn", "save_btn"):
            widget = getattr(self.panel, name, None)
            if widget is not None:
                # Disabling a focused button advances Qt's focus chain and can
                # scroll the panel to an unrelated control outside the viewport.
                if not enabled and widget.hasFocus():
                    widget.clearFocus()
                widget.setEnabled(bool(enabled))
