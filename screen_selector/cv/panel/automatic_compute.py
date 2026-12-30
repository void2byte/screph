"""One owner for automatic CV admission, debounce and deferred run intent."""

from __future__ import annotations

from dataclasses import dataclass
import logging

from PySide6.QtCore import QObject, QTimer, Signal

from screen_selector.cv.execution_cost import (
    CostEstimate,
    CostObservations,
    estimate_cost,
    request_cost_inputs,
)
from screen_selector.cv.panel.settings_access import _settings_manager_for_panel
from ui_common.interaction_policy import is_simplified_mode

logger = logging.getLogger(__name__)


@dataclass(frozen=True, slots=True)
class PendingCVCompute:
    element_id: str
    context_key: str
    input_key: str
    pane_id: str
    force_save: bool
    reason: str
    binding_recipe_hash: str


class CVAutomaticCompute(QObject):
    revision_changed = Signal()
    pending_changed = Signal(object)
    deferred = Signal(object)
    authored_apply = Signal(object)
    submitted = Signal(object)
    completed = Signal(object, str, bool)

    def __init__(self, panel):
        super().__init__(panel)
        self.panel = panel
        self.observations = CostObservations()
        self.pending: PendingCVCompute | None = None
        self._queued_context = ""
        self._force_save = False
        self._simplified_request = False
        self._closed = False
        self.revision = 0
        self.timer = QTimer(self)
        self.timer.setSingleShot(True)
        self.timer.setInterval(150)
        self.timer.timeout.connect(self._run)

    @property
    def enabled(self) -> bool:
        checkbox = getattr(self.panel, "auto_compute_cost_chk", None)
        return bool(checkbox is not None and checkbox.isChecked())

    def _context(self):
        return self.panel.current_selection_context_token()

    def _input_key(self) -> str:
        router = getattr(self.panel, "roi_source_router", None)
        descriptor = getattr(router, "descriptor", None)
        token = getattr(descriptor, "token", None)
        return str(getattr(token, "stable_key", "") or "")

    def request(self, *, force_save: bool = False) -> None:
        trials = getattr(self.panel, "frame_trials", None)
        if self._closed or (trials is not None and (trials.viewing or trials.is_running)):
            return
        context = self._context().stable_key
        self.revision += 1
        self._force_save = bool(
            force_save or (self._queued_context == context and self._force_save)
        )
        self._queued_context = context
        self._simplified_request = is_simplified_mode(_settings_manager_for_panel(self.panel))
        self.clear_pending()
        self.timer.start()
        self.revision_changed.emit()

    def _run(self) -> None:
        from screen_selector.cv.panel.params import run_auto_recalculate_result

        context, force_save = self._queued_context, self._force_save
        if self._simplified_request and not is_simplified_mode(_settings_manager_for_panel(self.panel)):
            checkbox = getattr(self.panel, "auto_apply_future_chk", None)
            force_save = bool(checkbox and checkbox.isChecked())
        self._queued_context, self._force_save = "", False
        self._simplified_request = False
        if not self._closed and context == self._context().stable_key:
            run_auto_recalculate_result(self.panel, force_save=force_save)

    def invalidate(self, *_args) -> None:
        self.revision += 1
        self.timer.stop()
        self._queued_context, self._force_save = "", False
        self._simplified_request = False
        self.clear_pending()
        self.revision_changed.emit()

    def clear_pending(self) -> None:
        if self.pending is not None:
            self.pending = None
            self.pending_changed.emit(None)

    def admit(self, request, *, automatic: bool) -> bool:
        trials = getattr(self.panel, "frame_trials", None)
        if trials is not None and (trials.is_running or (automatic and trials.viewing)):
            return False
        self.clear_pending()
        # Admission owns execution only. Input refresh and preserved editor
        # drafts can reach this path without authorizing a durable assignment.
        if (
            not automatic
            or not self.enabled
            or is_simplified_mode(_settings_manager_for_panel(self.panel))
        ):
            return True
        try:
            steps, graph, key = request_cost_inputs(request)
            height, width = request.image.shape[:2]
            estimate = self.observations.adjust(
                key,
                width * height,
                estimate_cost(steps, width, height, graph=graph),
            )
        except (ValueError, TypeError, KeyError, RuntimeError):
            logger.exception(
                "Could not estimate automatic CV work; explicit run required"
            )
            estimate = CostEstimate(0, 0, "unknown")
        if estimate.automatic:
            return True
        context = self._context()
        from screen_selector.cv.deferred_binding import (
            binding_from_request, binding_recipe_hash, reads_processed_view,
        )
        # No pixels/results are retained while the user writes an annotation.
        self.pending = PendingCVCompute(
            element_id=context.element_id,
            context_key=request.context_revision,
            input_key=self._input_key(),
            pane_id=request.roi_input_token().get("pane_id", "primary"),
            force_save=request.force_save,
            reason=estimate.reason,
            # A processed view is not what the object's own processing reads.
            binding_recipe_hash=("" if reads_processed_view(request)
                                 else binding_recipe_hash(binding_from_request(request))),
        )
        self.deferred.emit(request)
        self.pending_changed.emit(self.pending)
        logger.info(
            "CV automatic run deferred reason=%s estimate_ms=%.1f bytes=%d",
            estimate.reason,
            estimate.milliseconds,
            estimate.working_bytes,
        )
        return False

    def pending_is_current(self) -> bool:
        pending = self.pending
        return bool(
            pending is not None
            and not self._closed
            and pending.context_key == self._context().stable_key
            and pending.input_key == self._input_key()
        )

    def run_pending(self) -> bool:
        # A repeated click after dispatch owns no pending work. It must not
        # invalidate the revision of the worker started by the first click.
        if self.pending is None:
            return False
        if not self.pending_is_current():
            self.invalidate()
            return False
        force_save = self.pending.force_save
        self.invalidate()
        # Capture fresh immutable pixels and configuration through the normal
        # dispatcher. Its worker still owns all stale-result and overlap checks.
        self.panel.apply(force_save=force_save, show_warning_dialogs=True)
        return True

    def record(self, request, duration_ms: float) -> None:
        try:
            _steps, _graph, key = request_cost_inputs(request)
            height, width = request.image.shape[:2]
            self.observations.record(key, width * height, duration_ms)
        except (ValueError, TypeError, KeyError, RuntimeError):
            logger.debug("CV cost observation unavailable", exc_info=True)

    def notify_submitted(self, request) -> None:
        self.submitted.emit(request)

    def notify_completed(self, request, outcome: str, saved: bool) -> None:
        self.completed.emit(request, str(outcome), bool(saved))

    def accepts_result(self, request) -> bool:
        return (
            request.automatic_revision < 0
            or request.automatic_revision == self.revision
        )

    def shutdown(self) -> None:
        self._closed = True
        self.invalidate()
