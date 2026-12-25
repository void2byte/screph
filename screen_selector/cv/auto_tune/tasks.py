"""Panel-owned transient AutoTune jobs. UI and agent share this boundary."""

from dataclasses import replace
from copy import deepcopy
import json
import time
from uuid import uuid4

from PySide6.QtCore import QObject, QTimer, Signal, Slot

from llm.core.adapters.cv import CVLiteLLMClient
from runtime.qt_jobs import QtJobController, JobStatus
from ui_common.application_shutdown import application_shutdown_barrier
from vision.auto_tune.base import AutoTuner
from screen_selector.cv.async_ops.processing import CVApplyPublication
from screen_selector.cv.methods.core.types import is_problem_status
from .preview import execute_auto_tune
from .task_inputs import digest, freeze_input, settings_for, task_context
from .result_apply import prepare_result_patch, apply_result_patch


class AutoTuneTasks(QObject):
    changed = Signal()
    progress = Signal(str)

    def __init__(self, panel):
        super().__init__(panel)
        self.panel = panel
        self.jobs = QtJobController(self)
        self.jobs.finished.connect(self._finished)
        self.progress.connect(self._show_progress)
        self.guard = QTimer(self)
        self.guard.setInterval(150)
        self.guard.timeout.connect(self._guard)
        self._prepared = None
        self._prepared_apply = None
        self._input = None
        self._result = None
        self._job_id = ""
        self._revision = ""
        self._state = "idle"
        self._error = ""
        self._processing = None
        self._processing_summary = {}
        self._authorize = lambda: None
        self._closed = False
        coordinator = getattr(getattr(panel, "context_ports", None), "jobs", None)
        self._can_track_processing = callable(
            getattr(getattr(coordinator, "completed", None), "connect", None)
        )
        if self._can_track_processing:
            coordinator.completed.connect(self._processing_finished)
        application_shutdown_barrier().watch_tasks(self, self.active_task_descriptions)

    def active_task_descriptions(self) -> list[str]:
        if self.jobs.is_running:
            return [self.tr("Подбор параметров CV будет отменён; незавершённая рекомендация не будет применена.")]
        return []

    @property
    def busy(self):
        return self.jobs.is_running or self._processing is not None

    def _require_idle(self):
        from screen_selector.program_mode_runtime import program_mode_projection_error
        projection_error = program_mode_projection_error(self.panel)
        if projection_error:
            raise ValueError(projection_error)
        dispatcher = getattr(self.panel, "_auto_tune_request_dispatcher", None)
        processing = getattr(getattr(self.panel, "context_ports", None), "jobs", None)
        if (
            self._closed
            or self.busy
            or (processing and processing.is_running)
            or (dispatcher and (dispatcher.active_count or dispatcher.queued_count))
        ):
            raise ValueError("Wait for the current ROI task or cancel it first")

    def describe(self):
        revision, mode, params, config, route = task_context(self.panel)
        dispatcher = getattr(self.panel, "_auto_tune_request_dispatcher", None)
        return {
            "revision": revision,
            "mode": mode,
            "params": params,
            "engine": config.mode.value,
            "profile_id": route[0].id if route else "",
            "model_id": route[1] if route else "",
            "model_label": route[0].label if route else "",
            "includes_full_image_context": bool(config.llm.include_full_image_context),
            "busy": self.busy,
            "job_id": self._job_id,
            "panel_queue_busy": bool(
                dispatcher and (dispatcher.active_count or dispatcher.queued_count)
            ),
            "operations": ["parameters", "method_and_parameters"],
        }

    def prepare(self, arguments, *, authorize=lambda: None):
        self._require_idle()
        authorize()
        frozen = freeze_input(self.panel, **arguments)
        token = uuid4().hex
        self._prepared = (token, digest(arguments), time.monotonic(), frozen, authorize)
        return token, {
            **self.describe(),
            "operation": arguments["operation"],
            "analysis_shape": list(frozen.analysis_image.shape),
            "request_shape": list(frozen.request_image.shape),
            "sends_image": frozen.route is not None,
            "applies_parameters": False,
        }

    def discard(self, token):
        if self._prepared and self._prepared[0] == token:
            self._prepared = None
        if self._prepared_apply and self._prepared_apply[0] == token:
            self._prepared_apply = None

    def start(self, token, arguments):
        prepared, self._prepared = self._prepared, None
        if (
            not prepared
            or prepared[0] != token
            or prepared[1] != digest(arguments)
            or time.monotonic() - prepared[2] > 300
        ):
            raise ValueError("CV task preview expired or its arguments changed")
        self._require_idle()
        _, _, _, frozen, authorize = prepared
        authorize()
        if task_context(self.panel)[0] != frozen.revision:
            raise ValueError("ROI or CV configuration changed after preview")
        self._authorize, self._input = authorize, frozen
        self._minimum_confidence = (
            max(0.1, float(frozen.config.llm.algorithm_selection_confidence_threshold))
            if frozen.request.delegate_algorithm
            else 0.1
        )
        self._revision, self._job_id = frozen.revision, uuid4().hex
        self._state, self._result, self._error = "running", None, ""
        self._processing_summary = {}
        self._prepared_apply = None
        settings = settings_for(self.panel)
        progress = self.progress.emit

        def execute(request, token):
            token.checkpoint()
            authorize()

            def cancelled():
                if token.is_cancelled:
                    return True
                try:
                    authorize()
                except Exception:
                    return True
                return False

            provider = (
                CVLiteLLMClient(
                    frozen.config.llm,
                    settings_manager=settings,
                    frozen_route=frozen.route,
                )
                if frozen.route
                else None
            )
            tuner = AutoTuner(
                frozen.config, settings_manager=settings, provider=provider
            )
            result = execute_auto_tune(
                tuner,
                frozen.request,
                analysis_image=frozen.analysis_image,
                request_image=frozen.request_image,
                progress_callback=progress,
                cancel_requested=cancelled,
            )
            token.checkpoint()
            authorize()
            result = replace(
                result,
                image_context={
                    **result.image_context,
                    "context_image_available": bool(frozen.context_shape),
                    "context_shape": list(frozen.context_shape),
                },
            )
            encoded = json.dumps(result.to_payload(), allow_nan=False)
            if len(encoded.encode()) > 65536:
                raise ValueError("CV recommendation exceeds the result limit")
            return result

        try:
            self.jobs.start("cv_auto_tune", execute)
            self.guard.start()
            self._show_progress(
                self.tr("Подбор CV запущен. Результат появится здесь и в агенте.")
            )
        except Exception:
            self._state, self._input = "failed", None
            raise
        self.changed.emit()
        return self.status(self._job_id)

    def status(self, job_id):
        if not job_id or job_id != self._job_id:
            raise ValueError("CV task is unavailable in this panel")
        if self._state in {"running", "reviewing", "processing"}:
            self._guard()
        return {
            "job_id": self._job_id,
            "state": self._state,
            "error": self._error,
            "result": self._result.to_payload() if self._result is not None else None,
            "processing": dict(self._processing_summary),
            "requires_review": self._state == "reviewing",
        }

    def prepare_apply(self, arguments):
        if arguments["run_processing"] and not self._can_track_processing:
            raise ValueError("This CV owner does not expose processing completion")
        self.status(arguments["job_id"])
        if self._state != "reviewing" or self._result is None:
            raise ValueError("No current CV recommendation is ready for review")
        self._require_idle()
        if not self._minimum_confidence <= self._result.confidence <= 1:
            raise ValueError(
                "The recommendation is below the configured confidence threshold"
            )
        patch = prepare_result_patch(self.panel, self._result)
        token = uuid4().hex
        self._prepared_apply = (token, digest(arguments), self._revision, patch)
        return token, {
            **deepcopy(patch),
            "run_processing": arguments["run_processing"],
            "job_id": self._job_id,
        }

    def apply(self, token, arguments):
        prepared, self._prepared_apply = self._prepared_apply, None
        if not prepared or prepared[0] != token or prepared[1] != digest(arguments):
            raise ValueError("CV result preview expired or its arguments changed")
        self._require_idle()
        self._authorize()
        if task_context(self.panel)[0] != prepared[2] or self._state != "reviewing":
            raise ValueError("ROI or CV parameters changed after result preview")
        receipt = apply_result_patch(self.panel, prepared[3])
        self._state = "applied"
        self._revision = task_context(self.panel)[0]
        self._processing_summary = {"parameters_verified": receipt["verified"]}
        if arguments["run_processing"]:
            coordinator = self.panel.context_ports.jobs
            self.panel.apply(force_save=True, show_warning_dialogs=False, initiator="agent")
            self._processing = coordinator.active_request
            if self._processing is not None:
                self._state = "processing"
                self._processing_summary["execution_recipe_hash"] = (
                    self._processing.execution_recipe_hash
                )
                self.guard.start()
            else:
                self._processing_summary["state"] = "not_started"
        self.changed.emit()
        return self.status(self._job_id)

    @Slot(object, object, object)
    def _processing_finished(self, request, result, publication):
        if request is not self._processing:
            return
        self._processing = None
        self.guard.stop()
        if self._state != "processing":
            return
        frame = getattr(result.value, "frame", None)
        accepted = (
            isinstance(publication, CVApplyPublication)
            and publication.accepted
            and publication.execution_recipe_hash == request.execution_recipe_hash
        )
        reason = getattr(publication, "reason", "publication_unconfirmed")
        if (
            accepted
            and result.ok
            and frame is not None
            and not is_problem_status(frame.status)
        ):
            self._state = "completed"
        elif result.status == JobStatus.STALE or reason in {
            "geometry_editing",
            "superseded",
            "source_changed",
        }:
            self._state = "invalidated"
        elif result.status == JobStatus.CANCELLED:
            self._state = "cancelled"
        else:
            self._state = "failed"
        try:
            self._authorize()
            if task_context(self.panel)[0] != self._revision:
                self._state = "invalidated"
        except Exception:
            self._state = "invalidated"
        self._processing_summary.update(
            state=self._state,
            publication_accepted=accepted,
            publication_reason=reason,
            issue_codes=[str(i.code) for i in getattr(frame, "issues", ())][:32],
        )
        self.changed.emit()

    @Slot(object)
    def _finished(self, result):
        self.guard.stop()
        self._input = None
        if self._closed or self._state != "running":
            return
        try:
            self._authorize()
            if task_context(self.panel)[0] != self._revision:
                raise ValueError("ROI or CV configuration changed while tuning")
            if not result.ok:
                self._state = (
                    "cancelled" if result.status == JobStatus.CANCELLED else "failed"
                )
                self._error = str(result.error.code.value if result.error else "failed")
            else:
                self._result = result.value
                self._state = "reviewing"
                self.panel.update_llm_debug(
                    response_info=json.dumps(
                        result.value.to_payload(), ensure_ascii=False, indent=2
                    ),
                    append=True,
                )
                self._show_progress(
                    self.tr("Рекомендация CV готова. Просмотрите её перед применением.")
                )
        except Exception as error:
            self._state, self._error, self._result = "invalidated", str(error), None
        if self._error:
            self._show_progress(
                self.tr("Задание CV остановлено: {reason}").format(reason=self._error)
            )
        self.changed.emit()

    def _guard(self):
        if self._state not in {"running", "reviewing", "processing"}:
            return
        try:
            self._authorize()
            if self._closed or task_context(self.panel)[0] != self._revision:
                raise ValueError("CV source or configuration changed")
        except Exception as error:
            self.cancel(self._job_id)
            self._state, self._error, self._result = "invalidated", str(error), None

    def cancel(self, job_id):
        if job_id != self._job_id:
            raise ValueError("CV task is unavailable in this panel")
        self.jobs.cancel()
        if self._processing is not None:
            coordinator = self.panel.context_ports.jobs
            if coordinator.active_request is self._processing:
                coordinator.cancel()
            self._processing = None
        self.guard.stop()
        if self._state in {"running", "reviewing", "processing"}:
            self._state = "cancelled"
        self._result = self._prepared = self._prepared_apply = None
        self.changed.emit()

    @Slot(str)
    def _show_progress(self, text):
        if not self._closed:
            self.panel.metrics_label.setText(str(text))

    def shutdown(self):
        if self._closed:
            return
        self._closed = True
        self.cancel(self._job_id)
        self.jobs.shutdown()
