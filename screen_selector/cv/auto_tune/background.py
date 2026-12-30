"""Bounded object-owned VLM jobs; Canvas navigation never transfers authority."""

from collections import deque
from dataclasses import replace
import json
import logging
from uuid import uuid4

from PySide6.QtCore import QObject, QTimer, Signal
from PySide6.QtWidgets import QLabel, QPushButton

from runtime.agent_hosts.general_stop import general_stop
from runtime.qt_jobs import QtJobController, JobStatus
from screen_selector.cv.async_ops.processing import CVApplyWorkerResult
from screen_selector.cv.panel.execution_context import CVExecutionOwnerRequest, CVExecutionContextToken
from screen_selector.cv.panel.roles import CVExecutionResourceClass
from screen_selector.selector.application.background_cv_target import validate_background_target
from screen_selector.selector.application.change_author import author_of_run, changing_as, screph_agent
from ui_common.application_shutdown import application_shutdown_barrier
from .background_capture import capture_background_input, editor_identity
from .background_contracts import BackgroundCVReceipt, BackgroundCVStatus, canonical_json
from .background_request import build_background_request
from .preview import AutoTunePreviewRequest, execute_auto_tune

logger = logging.getLogger(__name__)
_TERMINAL = {"completed", "failed", "cancelled", "stale"}


class BackgroundAutoTuneController(QObject):
    changed = Signal(object)
    completed = Signal(object)

    def __init__(self, panel, *, capture=capture_background_input, publish=None,
                 max_pending=12, max_parallel=4):
        super().__init__(panel)
        self.panel = panel
        self._capture = capture
        self._publish = publish
        self.max_pending = max_pending
        self.max_parallel = max_parallel
        self._inputs = {}
        self._states = {}
        self._queue = deque()
        self._jobs = {}
        self._goals = {}
        self._requests = {}
        self._results = {}
        self._saved_results = {}
        self._closed = False
        self._publishing = False
        self._project_epoch = 0
        self._epochs = {}
        self._timer = QTimer(self)
        self._timer.setInterval(150)
        self._timer.timeout.connect(self._guard_all)
        canvas = panel.mw.canvas_controller
        for name in ("elements_changed_signal", "element_geometry_edit_pending",
                     "element_geometry_committed", "source_image_changed"):
            signal = getattr(canvas, name, None)
            if signal is not None:
                signal.connect(self._guard_all)
        loaded = getattr(canvas, "project_data_loaded", None)
        if loaded is not None:
            loaded.connect(self._project_loaded)
        selection = getattr(canvas, "selection_subject_changed", None)
        if selection is not None:
            selection.connect(self._selection_changed)
        panel.method_params_editor.params_changed.connect(self._editor_changed)
        self.stop_button = QPushButton(self.tr("Остановить подбор CV"), panel)
        self.status_label = QLabel(panel)
        self.status_label.setObjectName("CVBackgroundTuneStatus")
        self.status_label.setWordWrap(True)
        self.status_label.hide()
        self.stop_button.setObjectName("CVBackgroundTuneStop")
        self.stop_button.setVisible(False)
        self.stop_button.clicked.connect(self.cancel_selected)
        # This action must remain reachable even when no operation is selected
        # and the method-specific AutoTune card is hidden.
        controls = getattr(panel, "processing_agent_controls", None)
        status_layout = controls.bar_layout if controls is not None else panel.layout()
        if status_layout is not None:
            status_layout.addWidget(self.status_label)
            status_layout.addWidget(self.stop_button)
        for name in ("single_method_box", "mode_box"):
            widget = getattr(panel, name, None)
            if widget is not None:
                widget.activated.connect(self._editor_changed)
        application_shutdown_barrier().watch_tasks(self, self.active_task_descriptions)

    @property
    def busy(self):
        return any(state.state not in _TERMINAL for state in self._states.values())

    @property
    def is_running(self):
        scheduler = getattr(self.panel.mw, "cv_execution_scheduler", None)
        return self.busy or bool(self._jobs) or bool(
            scheduler is not None and any(scheduler.owner_is_running("background-roi:" + key)
                                          for key in self._epochs))

    def active_task_descriptions(self):
        return [self.tr("Фоновый подбор CV будет отменён.")] if self.is_running else []

    def capture_target(self, *, allow_no_processing=False, require_vlm=False):
        if self._closed:
            raise ValueError("Background CV owner is closed")
        self._guard_all()
        if len(self._inputs) >= self.max_pending:
            raise ValueError("Background CV queue is full")
        automatic = getattr(self.panel, "automatic_compute", None)
        if automatic is not None:
            automatic.invalidate()
        jobs = getattr(self.panel.context_ports, "jobs", None)
        if jobs is not None:
            jobs.cancel("Explicit background ROI tuning owns this target")
        options = {}
        if allow_no_processing:
            options["allow_no_processing"] = True
        if require_vlm:
            options["require_vlm"] = True
        frozen = self._capture(self.panel, **options)
        # Publishing a previously unsaved source can schedule a fresh debounce.
        # This explicit tuning intent owns that ROI until its terminal outcome.
        if automatic is not None:
            automatic.invalidate()
        if jobs is not None:
            jobs.cancel("Background ROI source admission completed")
        return self.admit_frozen(frozen)

    def admit_frozen(self, frozen):
        """Admit an owner-captured ROI, including an inactive chat's target."""
        if self._closed:
            raise ValueError("Background CV owner is closed")
        self._guard_all()
        if len(self._inputs) >= self.max_pending:
            raise ValueError("Background CV queue is full")
        validate_background_target(self.panel.mw, frozen.target)
        size = sum(item.analysis_image.nbytes + item.request_image.nbytes
                   + item.input_snapshot.image.nbytes + item.canonical_image.sizeInBytes()
                   for item in (*self._inputs.values(), frozen))
        if size > 256 * 1024 * 1024:
            raise ValueError("Background CV queue exceeds its memory budget")
        # New explicit intent supersedes this same object, never another ROI.
        for request_id, previous in tuple(self._inputs.items()):
            if previous.target.element_uuid == frozen.target.element_uuid:
                self.cancel(request_id, "superseded")
        request_id = frozen.target.request_id
        self._inputs[request_id] = frozen
        self._epochs[request_id] = self._project_epoch
        self._states[request_id] = BackgroundCVStatus(request_id, frozen.target.element_id, "awaiting_description")
        self._timer.start()
        self._set_state(request_id, "awaiting_description")
        return request_id

    def submit_prepared(self, request_id, request):
        """Execute an exact CV-owner preview without invoking another model."""
        self._validate(request_id)
        if self._states[request_id].state != "awaiting_description":
            raise ValueError("CV request has already been submitted")
        frozen = self._inputs[request_id]
        if (request.owner_id != frozen.target.owner_id
                or request.context_revision != frozen.target.context.stable_key
                or request.image is not frozen.input_snapshot.image):
            raise ValueError("CV request is not from this frozen target")
        self._schedule_processing(request_id, request, initiator="agent")

    def _schedule_processing(self, request_id, request, *, recommendation_json="", initiator="user"):
        self._validate(request_id)
        frozen = self._inputs[request_id]
        # The model of Screph has chosen the parameters which it recommends.
        author = screph_agent() if recommendation_json else author_of_run(initiator)
        self._requests[request_id] = request
        scheduler = self.panel.mw.cv_execution_scheduler
        owner = CVExecutionOwnerRequest(
            job_id=request_id, owner_id=frozen.target.owner_id,
            resource_class=CVExecutionResourceClass.CPU,
            context_token=CVExecutionContextToken(frozen.target.owner_id,
                frozen.input_snapshot.source_revision, frozen.input_snapshot.context_revision, 1),
            cancellation_group=frozen.target.owner_id,
        )
        self._set_state(request_id, "processing", recommendation_json=recommendation_json)
        scheduler.runs.begin(self.panel, request, target=frozen.target, initiator=initiator)
        try:
            if not scheduler.submit(owner, request,
                    lambda result: self._job_finished(scheduler.runs, request_id, request, result, initiator, author),
                    current_revision=lambda key=request_id: self._revision(key)):
                raise ValueError("CV scheduler rejected the background request")
        except Exception as exc:
            scheduler.runs.fail(request, "launch_failed", exc)
            self._terminal(request_id, "failed", str(exc))
            raise

    def submit(self, request_id, *, user_goal="", delegate_algorithm=True):
        self._validate(request_id)
        if self._states[request_id].state != "awaiting_description":
            return False
        if not isinstance(user_goal, str) or len(user_goal) > 4000:
            raise ValueError("CV instructions exceed 4000 characters")
        self._goals[request_id] = (user_goal, bool(delegate_algorithm))
        self._queue.append(request_id)
        self._set_state(request_id, "queued")
        self._drain()
        return True

    def status(self, request_id):
        return self._states.get(request_id)

    def report_admission_error(self, element_id, error):
        request_id = uuid4().hex
        self._states[request_id] = BackgroundCVStatus(request_id, str(element_id), "awaiting_description")
        self._terminal(request_id, "failed", str(error))

    def state_for(self, element_id):
        return next((state for state in reversed(tuple(self._states.values()))
                     if state.element_id == str(element_id)), None)

    def cancel_selected(self):
        selected = str(getattr(self.panel.mw.canvas_controller.selection_subject, "id", ""))
        state = self.state_for(selected)
        if state is not None:
            self.cancel(state.request_id)

    def _validate(self, request_id):
        if self._closed or self._epochs.get(request_id) != self._project_epoch:
            raise ValueError("owner_or_project_closed")
        frozen = self._inputs.get(request_id)
        if frozen is None or self._states[request_id].state in _TERMINAL:
            raise ValueError("request_no_longer_active")
        return validate_background_target(self.panel.mw, frozen.target)

    def _revision(self, request_id):
        try:
            self._validate(request_id)
            return self._inputs[request_id].target.context.stable_key
        except ValueError:
            return "invalid"

    def _set_state(self, request_id, state, message="", **kwargs):
        old = self._states[request_id]
        status = replace(old, state=state, message=str(message), **kwargs)
        self._states[request_id] = status
        self.changed.emit(status)
        self._show_status(status)

    def _show_status(self, status):
        if self._closed:
            return
        subject = self.panel.mw.canvas_controller.selection_subject
        if str(getattr(subject, "id", "")) != status.element_id:
            return
        self.stop_button.setVisible(status.state not in _TERMINAL)
        messages = {
            "awaiting_description": self.tr("Ожидается описание задачи CV"),
            "queued": self.tr("Подбор CV в очереди"),
            "tuning": self.tr("ИИ настраивает обработку этой рамки…"),
            "processing": self.tr("Выполняется обработка исходной рамки…"),
            "completed": self.tr("Обработка рамки настроена и сохранена"),
            "cancelled": self.tr("Подбор CV отменён"),
            "stale": self.tr("Рамка или её обработка изменились; ответ не применён"),
            "failed": self.tr("Не удалось настроить обработку рамки"),
        }
        self.status_label.setText(messages.get(status.state, status.state))
        self.status_label.setToolTip(status.message)
        self.status_label.show()

    def retranslate_ui(self):
        self.stop_button.setText(self.tr("Остановить подбор CV"))
        selected = str(getattr(self.panel.mw.canvas_controller.selection_subject, "id", ""))
        state = self.state_for(selected)
        if state is not None:
            self._show_status(state)

    def _drain(self):
        if self._closed:
            return
        # Count draining workers too; cancel does not instantly release a slot.
        limit = min([self.max_parallel, *(item.parallel_limit for item in self._inputs.values())])
        while self._queue and len(self._jobs) < limit:
            request_id = self._queue.popleft()
            try:
                self._validate(request_id)
            except ValueError as exc:
                self._terminal(request_id, "stale", str(exc))
                continue
            frozen = self._inputs[request_id]
            goal, delegate = self._goals[request_id]
            job = QtJobController(self, current_context_revision=lambda key=request_id: self._revision(key))
            self._jobs[request_id] = job
            job.finished.connect(lambda result, key=request_id: self._tuned(key, result))
            job.idle.connect(lambda _request, key=request_id: self._retire_worker(key))
            request = AutoTunePreviewRequest(frozen.mode, json.loads(frozen.params_json), goal, delegate)

            def execute(_request, token, frozen=frozen, request=request):
                token.checkpoint()
                result = execute_auto_tune(
                    frozen.tuner, request, analysis_image=frozen.analysis_image,
                    request_image=frozen.request_image,
                    cancel_requested=lambda: token.is_cancelled,
                )
                token.checkpoint()
                if len(canonical_json(result.to_payload()).encode()) > 65536:
                    raise ValueError("CV recommendation exceeds 64 KiB")
                return result

            self._set_state(request_id, "tuning")
            try:
                job.start("background_roi_tuning", execute,
                          context_revision=frozen.target.context.stable_key,
                          timeout_seconds=max(1.0, float(frozen.config.llm.timeout) * 60))
            except Exception as exc:
                self._jobs.pop(request_id, None)
                job.deleteLater()
                self._terminal(request_id, "failed", str(exc))

    def _retire_worker(self, request_id):
        job = self._jobs.pop(request_id, None)
        if job is not None:
            job.deleteLater()
        self._drain()

    def _tuned(self, request_id, result):
        state = self._states.get(request_id)
        if self._closed or state is None or state.state in _TERMINAL:
            return
        try:
            self._validate(request_id)
            if result.status is not JobStatus.SUCCEEDED:
                raise ValueError(result.error.message if result.error else result.status.value)
            frozen = self._inputs[request_id]
            recommendation = result.value
            threshold = (max(0.1, float(frozen.config.llm.algorithm_selection_confidence_threshold))
                         if self._goals[request_id][1] else 0.1)
            if recommendation.confidence < threshold:
                raise ValueError("Recommendation confidence is below the configured threshold")
            request = build_background_request(frozen, recommendation)
            self._schedule_processing(request_id, request,
                recommendation_json=canonical_json(recommendation.to_payload()))
        except Exception as exc:
            self._terminal(request_id, "failed", str(exc))

    def _job_finished(self, runs, request_id, request, result, initiator, author):
        try:
            with changing_as(author):
                self._processed(request_id, result, initiator)
        finally:
            state = self._states.get(request_id)
            runs.finish(request, result, state.receipt if state is not None else None)

    def _processed(self, request_id, result, initiator="user"):
        state = self._states.get(request_id)
        if self._closed or state is None or state.state in _TERMINAL:
            return
        try:
            self._validate(request_id)
            if result.status is not JobStatus.SUCCEEDED or not isinstance(result.value, CVApplyWorkerResult):
                raise ValueError(result.error.message if result.error else result.status.value)
            frozen, request = self._inputs[request_id], self._requests[request_id]
            worker_result = result.value
            if worker_result.request is not request or worker_result.execution_recipe_hash != request.execution_recipe_hash:
                raise ValueError("CV result request identity differs")
            from screen_selector.cv.methods.core.types import is_problem_status
            if is_problem_status(worker_result.frame.normalized_status()):
                raise ValueError("CV processing did not produce a successful result")
            if initiator == "agent" and general_stop().active():
                self._terminal(request_id, "cancelled", "agents_stopped")
                return
            publisher = self._publish
            if publisher is None:
                from screen_selector.selector.application.background_cv_publication import publish_background_cv_result
                publisher = publish_background_cv_result
            self._publishing = True
            try:
                receipt = publisher(self.panel.mw, frozen=frozen, request=request,
                                    result=worker_result, validate_target=lambda: self._validate(request_id))
            finally:
                self._publishing = False
            if not isinstance(receipt, BackgroundCVReceipt) or (
                    receipt.request_id != request_id or receipt.element_uuid != frozen.target.element_uuid
                    or receipt.element_id != frozen.target.element_id
                    or receipt.execution_recipe_hash != request.execution_recipe_hash):
                raise ValueError("CV publisher returned an inconsistent receipt")
            if not receipt.accepted:
                self._terminal(request_id, "failed", receipt.reason, receipt=receipt)
                return
            from .background_saved import SavedBackgroundResult
            self._saved_results[request_id] = SavedBackgroundResult.capture(frozen.target, request, receipt)
            self._results[request_id] = (frozen.target, request, worker_result.frame)
            while len(self._results) > 4:
                self._results.pop(next(iter(self._results)))
            self._terminal(request_id, "completed", receipt=receipt)
            self.restore_selected()
        except Exception as exc:
            logger.info("Background CV publication declined: %s", exc)
            self._terminal(request_id, "failed", str(exc))

    def _terminal(self, request_id, state, message="", receipt=None):
        if request_id not in self._states or self._states[request_id].state in _TERMINAL:
            return
        frozen = self._inputs.get(request_id)
        if receipt is None and frozen is not None:
            receipt = BackgroundCVReceipt(request_id, frozen.target.element_id,
                                          frozen.target.element_uuid, False, message or state)
        self._set_state(request_id, state, message, receipt=receipt)
        self._inputs.pop(request_id, None)
        self._goals.pop(request_id, None)
        self._requests.pop(request_id, None)
        if receipt is not None:
            self.completed.emit(receipt)
        if not self.busy:
            self._timer.stop()
        while len(self._states) > 64:
            scheduler = getattr(self.panel.mw, "cv_execution_scheduler", None)
            oldest = next((key for key, value in self._states.items()
                           if value.state in _TERMINAL and key not in self._jobs
                           and not (scheduler is not None and scheduler.owner_is_running("background-roi:" + key))), None)
            if oldest is None:
                break
            self._states.pop(oldest)
            self._results.pop(oldest, None)
            self._saved_results.pop(oldest, None)
            self._epochs.pop(oldest, None)

    def cancel(self, request_id, reason="cancelled"):
        if request_id not in self._inputs:
            return False
        frozen = self._inputs[request_id]
        self._queue = deque(key for key in self._queue if key != request_id)
        job = self._jobs.get(request_id)
        if job is not None:
            job.cancel(reason)
        scheduler = getattr(self.panel.mw, "cv_execution_scheduler", None)
        if scheduler is not None:
            if reason == "superseded":
                scheduler.runs.supersede(self._requests.get(request_id), draining=True)
            scheduler.cancel_owner(frozen.target.owner_id, reason)
        self._terminal(request_id, "cancelled" if reason in {"cancelled", "closed", "superseded"} else "stale", reason)
        return True

    def _guard_all(self, *_args):
        if self._closed or self._publishing:
            return
        for request_id in tuple(self._inputs):
            try:
                self._validate(request_id)
            except ValueError as exc:
                self.cancel(request_id, str(exc))

    def _project_loaded(self, *_args):
        self._project_epoch += 1
        self._guard_all()
        self._results.clear()
        self._saved_results.clear()

    def _editor_changed(self, *_args):
        from screen_selector.cv.pipeline.authoring_scope import active_authoring_scope
        if active_authoring_scope(self.panel) is not None:
            return
        if self._publishing or getattr(self.panel, "_restoring_selection_analysis_state", False):
            return
        selected = str(getattr(self.panel.mw.canvas_controller.selection_subject, "id", ""))
        for request_id, frozen in tuple(self._inputs.items()):
            if frozen.target.element_id == selected and editor_identity(self.panel) != frozen.target.editor_before_json:
                self.cancel(request_id, "target_editor_changed")
        for key, (target, _request, _result) in tuple(self._results.items()):
            if target.element_id == selected:
                self._results.pop(key, None)
        for key, saved in tuple(self._saved_results.items()):
            if saved.target.element_id == selected:
                self._saved_results.pop(key, None)

    def _selection_changed(self, *_args):
        QTimer.singleShot(0, self, self.restore_selected)

    def restore_selected(self):
        if self._closed:
            return False
        from .background_projection import restore_background_result
        selected = str(getattr(self.panel.mw.canvas_controller.selection_subject, "id", ""))
        state = self.state_for(selected)
        self.stop_button.setVisible(state is not None and state.state not in _TERMINAL)
        self.status_label.setVisible(state is not None)
        if state is not None:
            cached = self._results.get(state.request_id)
            saved = self._saved_results.get(state.request_id)
            if cached is not None or saved is not None:
                self._publishing = True
                try:
                    if cached is not None:
                        restored = restore_background_result(self.panel, *cached)
                    else:
                        from .background_saved import restore_saved_background_result
                        restored = restore_saved_background_result(self.panel, saved)
                except (ValueError, RuntimeError, OSError) as exc:
                    logger.info("Saved background CV display unavailable: %s", exc)
                    restored = False
                finally:
                    self._publishing = False
                if restored:
                    self._show_status(state)
                    return True
            self._show_status(state)
        if state is None or state.state == "completed":
            from .background_saved import restore_element_saved_result
            self._publishing = True
            try:
                return restore_element_saved_result(self.panel)
            except (ValueError, RuntimeError, OSError) as exc:
                logger.info("Saved element CV display unavailable: %s", exc)
            finally:
                self._publishing = False
        return False

    def shutdown(self):
        if self._closed:
            return
        for request_id in tuple(self._inputs):
            self.cancel(request_id, "closed")
        self._closed = True
        self._timer.stop()
        # Keep cancellation completion connected until each worker drains.
        # QtJobController's registry retains threads even if the widget dies.
        # Calling shutdown here would suppress idle and lose the drain receipt.
        self._results.clear()
        self._saved_results.clear()
