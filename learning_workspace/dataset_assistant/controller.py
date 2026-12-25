"""One transient job owner; the coordinator remains the dataset/store authority."""

from hashlib import sha256
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
from uuid import uuid4

from PySide6.QtCore import QObject, QTimer, Slot
from PySide6.QtGui import QImage

from ai_agent.backends.contracts import API_KEY, CHATGPT_ACCOUNT
from ai_agent.conversations.coordination import LiveDialogue, conversation_coordinator
from ai_agent.dataset_tasks import (
    annotate_dataset_image,
    require_dataset_job_policy,
)
from ai_agent.settings_access import AIAgentSettingsAccess, agent_refusal, agent_refusal_text
from learning_data.assistant_annotation.apply import (
    apply_annotation_proposals,
    prepare_annotation_proposals,
)
from learning_data.assistant_annotation.generation import (
    GeneratedCandidate,
    prepare_generated_import,
    commit_generated_import,
)
from learning_data.assistant_annotation.plan import (
    require_plan_current,
)
from llm.core.image_generation import ImageGenerationRuntime
from llm.core.profiles import LLMProfileService
from llm.core.task_models import freeze_task_profile, discover_task_models
from runtime.agent_hosts.general_stop import CODE as ALL_STOPPED, general_stop
from runtime.qt_jobs import QtJobController, JobStatus
from project_core import ArtifactStore

from .dialog import DatasetAssistantDialog
from .images import dataset_review_pixels, generated_review_pixels
from .submissions import DatasetTaskSubmissions, _digest
from .timeline import capture_revision, prepare_timeline_annotation


def _generate_one(params, token):
    token.checkpoint()
    require_dataset_job_policy(params["profiles"], images=False)
    image = ImageGenerationRuntime(params["profiles"]).generate(
        params["selection"],
        params["profile"],
        prompt=params["prompt"],
        size=params["size"],
        cancelled=lambda: token.is_cancelled,
    )
    token.checkpoint()
    require_dataset_job_policy(params["profiles"], images=False)
    identity = uuid4().hex
    path = Path(params["directory"]) / f"{identity}.png"
    path.write_bytes(image.png)
    return GeneratedCandidate(
        identity,
        str(path),
        image.width,
        image.height,
        image.content_sha256,
        image.profile_id,
        image.model_id,
        image.request_id,
    )


def _prepare_import(root, selected, job_id, prompt_digest, token):
    for candidate in selected:
        token.checkpoint()
        generated_review_pixels(candidate)
    token.checkpoint()
    return prepare_generated_import(
        ArtifactStore(root), selected, job_id=job_id, prompt_sha256=prompt_digest
    )


class DatasetAssistantController(QObject):
    def __init__(self, workspace):
        super().__init__(workspace)
        self.workspace = workspace
        self.dialog = None
        self.jobs = QtJobController(
            self, current_context_revision=self._context_revision
        )
        self.jobs.finished.connect(self._finished)
        self.catalog_jobs = QtJobController(self)
        self.catalog_jobs.finished.connect(self._models_finished)
        self.preview_jobs = QtJobController(
            self, current_context_revision=lambda: self._preview_revision
        )
        self.preview_jobs.finished.connect(self._preview_finished)
        self.preview_jobs.idle.connect(self._cleanup_staging)
        self.jobs.idle.connect(self._cleanup_staging)
        self.guard = QTimer(self)
        self.guard.setInterval(150)
        self.guard.timeout.connect(self._guard)
        self._results = {}
        self._result_sources = {}
        self._plan = None
        self._operation = ""
        self._queue = []
        self._staging = None
        self._retired_staging = []
        self._closing = False
        self._stopped = False
        self._preview_id = ""
        self._preview_revision = ""
        self._models = ()
        self._origin = ""
        self._timeline_input = None
        self._timeline_request = None
        self._timeline_request_context = ""
        self._source_summary = {}
        self._job_id = ""
        self._job_outcome = "idle"
        self._accepted_count = 0
        self.submissions = DatasetTaskSubmissions(self)
        conversation_coordinator().add_assistant(self)

    @property
    def _job_outcome(self):
        return self._outcome

    @_job_outcome.setter
    def _job_outcome(self, outcome):
        self._outcome = outcome
        conversation_coordinator().dialogues_changed.emit()

    def live_dialogue(self):
        """The row of this work in the list of agents; None while the agent does nothing here."""
        state = {"preparing": "working", "running": "working", "reviewing": "decision"}.get(self._job_outcome)
        if state is None or self.dialog is None:
            return None
        return LiveDialogue(
            key="dataset_assistant", window=self.dialog, title=self.dialog.windowTitle(), show=self._show,
            payment=CHATGPT_ACCOUNT if self._profile.kind == "chatgpt" else API_KEY, state=state,
            detail=self.dialog.status.text() if state == "working" else "",
            stop=self.stop if state == "working" else None)

    def _show(self):
        self.dialog.show()
        self.dialog.raise_()
        self.dialog.activateWindow()

    def _context_revision(self):
        store = self.workspace.current_store
        return (
            f"{self.workspace.scope_root}|{store.draft_id}|{store.revision}"
            if store is not None
            else ""
        )

    @property
    def is_busy(self):
        # Between worker completion and the queued _next(), there is no active
        # QtJob yet, but the same task still owns its inputs and controls.
        return bool(
            self.jobs.is_running
            or self._results
            or self._job_outcome in {"preparing", "running"}
        )

    def _require_dataset(self):
        self.workspace._require_dataset_mutation()
        if (
            self.workspace.current_store is None
            or self.workspace._artifacts is None
            or self.workspace._training_data_locked()
        ):
            raise ValueError(self.tr("Откройте доступный для изменения датасет."))

    def _require_available(self, operation):
        self._require_dataset()
        settings = AIAgentSettingsAccess(self.workspace._settings_manager).load()
        if code := agent_refusal(settings):
            raise ValueError(agent_refusal_text(code))
        if operation == "annotation" and (
            not settings.allow_images
            or settings.context_payload_mode
            not in {"text_with_images", "selected_full_context"}
        ):
            raise ValueError(
                self.tr(
                    "Разрешите изображения и контекст с изображениями в настройках агента."
                )
            )

    def open(self, operation="annotation"):
        if self.dialog is None:
            self.dialog = DatasetAssistantDialog(self.workspace._main_window)
            self.dialog.start_requested.connect(self.start)
            self.dialog.stop_requested.connect(self.stop)
            self.dialog.apply_requested.connect(self.apply)
            self.dialog.preview_requested.connect(self.preview)
            self.dialog.refresh_models_requested.connect(self.refresh_models)
            self.dialog.closing.connect(self.close)
        self._show()
        if self.is_busy:
            return
        self.dialog.tabs.setCurrentIndex(0 if operation == "annotation" else 1)
        self._timeline_request = None
        self._timeline_request_context = ""
        self.dialog.set_timeline_selection(None)
        self._closing = False
        store = self.workspace.current_store
        if store is not None:
            self.dialog.bind_dataset(store)
        try:
            self._require_available(operation)
        except Exception as error:
            self.dialog.status.setText(str(error))
        if not self._models:
            self._load_models(refresh=False)

    @Slot()
    def open_timeline_selection(self):
        """Prepare the existing prompt UI for this exact Capture selection."""
        self.open("annotation")
        if self.is_busy:
            self.dialog.status.setText(
                self.tr("Завершите или закройте текущее задание ассистента датасета.")
            )
            return
        self._timeline_request = ((), None)
        self._timeline_request_context = self._context_revision()
        self.dialog.set_timeline_selection(())
        self.dialog.annotation_source.setCurrentIndex(
            self.dialog.annotation_source.findData("timeline")
        )
        try:
            capture = self.submissions.capture
            if (
                capture is None
                or capture.is_recording()
                or capture.has_pending_media_import()
            ):
                raise ValueError(
                    self.tr("Остановите запись и дождитесь загрузки кадров таймлайна.")
                )
            ranges = tuple(capture.get_selected_timeline_frame_ranges())
            if not ranges:
                raise ValueError(self.tr("Сначала выделите кадры на таймлайне."))
            # Freeze ordinals and source identity now; queue/stride validation
            # remains with submissions.prepare when the user sends the task.
            self._timeline_request = (ranges, capture_revision(capture))
            self._timeline_request_context = self._context_revision()
            self.dialog.set_timeline_selection(ranges)
            self.dialog.annotation_source.setCurrentIndex(
                self.dialog.annotation_source.findData("timeline")
            )
            self.dialog.annotation_prompt.setFocus()
            self._require_available("annotation")
            self.dialog.status.setText(
                self.tr("Выберите модель и классы, опишите задачу разметки и отправьте кадры.")
            )
        except Exception as error:
            self.dialog.status.setText(str(error))

    @Slot()
    def refresh_models(self):
        self._load_models(refresh=True)

    def _load_models(self, *, refresh):
        if self.catalog_jobs.is_running or self.jobs.is_running:
            return
        profiles = LLMProfileService(self.workspace._settings_manager)
        self.dialog.refresh.setEnabled(False)
        self.catalog_jobs.start(
            "dataset_assistant_models",
            lambda request, token: discover_task_models(
                profiles, refresh=refresh, checkpoint=token.checkpoint
            ),
        )

    @Slot(object)
    def _models_finished(self, result):
        if self.dialog is None:
            return
        self.dialog.refresh.setEnabled(not self.jobs.is_running)
        if result.ok:
            self._models = result.value.models
            self.dialog.set_models(self._models)
            if not self._models:
                self.dialog.status.setText(
                    self.tr(
                        "Нет доступных моделей. Настройте API-подключение или войдите в аккаунт Codex в разделе LLM."
                    )
                )
            elif result.value.failed_profiles:
                self.dialog.status.setText(
                    self.tr(
                        "Часть подключений не ответила. Доступные модели сохранены; список можно обновить повторно."
                    )
                )
        else:
            self.dialog.status.setText(
                self.tr(
                    "Не удалось обновить модели. Проверьте подключение в разделе LLM."
                )
            )

    @Slot(str)
    def start(self, operation):
        if self.is_busy:
            self.dialog.status.setText(
                self.tr("Завершите или закройте текущее задание ассистента датасета.")
            )
            return
        try:
            self.workspace._require_mode_action(
                "annotation.manual" if operation == "annotation" else "dataset.import.files",
                task_ref=self.workspace.training_panel.training_task_ref,
            )
            self._require_available(operation)
            selection = self.dialog.models[operation].currentData()
            if selection is None or selection not in self._models:
                raise ValueError(self.tr("Выберите доступную модель для этой задачи."))
            if operation == "annotation":
                source = str(self.dialog.annotation_source.currentData())
                arguments = {
                    "expected_revision": self.submissions.revision(),
                    "source": source,
                    "profile_id": selection.profile_id,
                    "model_id": selection.model_id,
                    "class_ids": self.dialog.selected_classes(),
                    "shape": self.dialog.shape.currentData(),
                    "instructions": self.dialog.annotation_prompt.toPlainText().strip(),
                }
                if source == "timeline":
                    capture = self.submissions.capture
                    if capture is None:
                        raise ValueError("Capture is unavailable")
                    if self._timeline_request is not None:
                        ranges, revision = self._timeline_request
                        if (
                            capture_revision(capture) != revision
                            or self._context_revision() != self._timeline_request_context
                        ):
                            raise ValueError(
                                self.tr(
                                    "Источник или датасет изменился. Заново выберите кадры и откройте разметку из таймлайна."
                                )
                            )
                    else:
                        ranges = capture.get_selected_timeline_frame_ranges() or (
                            (0, capture.get_frame_count() - 1),
                        )
                        revision = capture_revision(capture)
                    arguments.update(
                        ranges=ranges,
                        source_revision=_digest(revision),
                        stride=self.dialog.stride.value(),
                    )
                token, _ = self.submissions.prepare(arguments)
                self.submissions.apply(token, arguments)
                return
            profiles = LLMProfileService(self.workspace._settings_manager)
            profile = freeze_task_profile(profiles, selection, operation=operation)
            prompt = self.dialog.generation_prompt.toPlainText().strip()
            if not prompt or len(prompt) > 7500:
                raise ValueError(
                    self.tr("Введите описание дополнения длиной до 7500 символов.")
                )
            self._begin_job(
                operation,
                selection,
                profile,
                profiles,
                None,
                list(range(self.dialog.count.value())),
                prompt,
                "rect",
            )
            self._staging = TemporaryDirectory(prefix="screph-generated-dataset-")
            self._next()
        except Exception as error:
            self.dialog.status.setText(str(error))

    def _begin_job(
        self, operation, selection, profile, profiles, plan, queue, prompt, shape
    ):
        self._clear_results()
        self._operation, self._selection, self._profile, self._profiles = (
            operation,
            selection,
            profile,
            profiles,
        )
        self._plan, self._queue, self._prompt, self._shape = plan, queue, prompt, shape
        self._freeze_result_sources()
        self._size = self.dialog.generation_size_combo.currentText()
        self._origin = self._context_revision()
        store = self.workspace.current_store
        self._draft_id, self._revision = store.draft_id, store.revision
        self._job_id = plan.job_id if plan else uuid4().hex
        self._root = str(self.workspace._artifacts.root_dir)
        self._total = len(queue)
        self._accepted_count = 0
        self._job_outcome = "running"
        self._source_summary = {}
        self.dialog.show_source_summary({})
        self._stopped = self._closing = False
        self.dialog.set_busy(True)
        self.guard.start()

    def launch_annotation(self, submission):
        if self.is_busy:
            raise ValueError("Finish or close the current dataset agent task first")
        self.open("annotation")
        self.dialog.set_models(self._models)
        self.dialog.bind_task(submission)
        self._timeline_request = (
            (submission.timeline.ranges, submission.timeline.revision)
            if submission.timeline else None
        )
        self._timeline_request_context = submission.context
        self._begin_job(
            "annotation",
            submission.selection,
            submission.profile,
            LLMProfileService(self.workspace._settings_manager),
            submission.plan,
            list(submission.plan.samples),
            submission.prompt,
            submission.shape,
        )
        self._timeline_input = submission.timeline
        if submission.timeline is None:
            self._next()
        else:
            self._job_outcome = "preparing"
            self._total = submission.timeline.frame_count
            self.dialog.status.setText(
                self.tr("Подготавливаем снимки кадров таймлайна…")
            )
            service = self.submissions.capture.temporal_source_service
            database, root, plan = (
                str(self.workspace.current_store.database_path),
                self._root,
                submission.plan,
            )
            try:
                self.jobs.start(
                    "dataset_assistant_timeline",
                    lambda request, token: prepare_timeline_annotation(
                        service,
                        submission.timeline,
                        database=database,
                        plan=plan,
                        artifacts_root=root,
                        checkpoint=token.checkpoint,
                    ),
                    context_revision=self._origin,
                )
            except Exception:
                self.stop()
                self._job_outcome = "failed"
                raise

    def task_status(self, job_id):
        if not job_id or job_id != self._job_id:
            raise ValueError("This dataset agent job is unavailable")
        store = self.workspace.current_store
        if (
            store is None
            or store.draft_id != self._draft_id
            or str(self.workspace._artifacts.root_dir) != self._root
        ):
            raise ValueError("This dataset agent job belongs to another scope")
        stale = bool(
            self._origin and self._context_revision() != self._origin and self._results
        )
        try:
            self._require_timeline_current()
        except ValueError:
            stale = True
        return {
            "job_id": self._job_id,
            "state": "invalidated" if stale else self._job_outcome,
            "ready": len(self._results),
            "total": self._total,
            "accepted": self._accepted_count,
            "source": dict(self._source_summary),
            "requires_human_review": bool(self._results),
            "dataset_id": self._draft_id,
        }

    def _require_timeline_current(self):
        if self._timeline_input is not None:
            capture = self.submissions.capture
            if (
                capture is None
                or capture_revision(capture) != self._timeline_input.revision
            ):
                raise ValueError(
                    "Capture changed; prepare the timeline annotation again"
                )

    def _freeze_result_sources(self):
        """Keep review labels from the frozen plan; never read media on the GUI thread."""
        samples = () if self._plan is None else (
            self._plan.incoming_samples or self._plan.samples
        )
        self._result_sources = {
            item.sample_id: (item.original_name, item.width, item.height)
            for item in samples
        }

    def _next(self):
        if self._closing:
            return
        if self._stopped:
            self.dialog.set_busy(self.jobs.is_running)
            return
        if not self._queue:
            self._job_outcome = (
                "reviewing"
                if self._results
                else "failed" if self._source_summary.get("errors") else "completed"
            )
            self.guard.stop()
            self.dialog.set_busy(False)
            self.dialog.status.setText(
                self.tr(
                    "Готово: {done} из {total}. Просмотрите и отметьте результаты для применения. Метки после импорта требуют проверки."
                ).format(done=len(self._results), total=self._total)
            )
            return
        try:
            self._require_available(self._operation)
            self._require_timeline_current()
            if self._context_revision() != self._origin:
                raise ValueError(
                    self.tr("Датасет изменился. Подготовьте задачу заново.")
                )
            item = self._queue.pop(0)
            self.dialog.status.setText(
                self.tr("Обработка {index} из {total} · {model}").format(
                    index=self._total - len(self._queue),
                    total=self._total,
                    model=self._selection.label,
                )
            )
            if self._operation == "annotation":
                params = dict(
                    profile_service=self._profiles,
                    selection=self._selection,
                    profile=self._profile,
                    artifacts_root=self._root,
                    plan=self._plan,
                    sample=item,
                    shape=self._shape,
                    instructions=self._prompt,
                )
                execute = lambda request, token: annotate_dataset_image(
                    **params,
                    checkpoint=token.checkpoint,
                    cancelled=lambda: token.is_cancelled,
                )
            else:
                params = dict(
                    profiles=self._profiles,
                    selection=self._selection,
                    profile=self._profile,
                    directory=self._staging.name,
                    prompt=self._prompt,
                    size=self._size,
                )
                execute = lambda request, token: _generate_one(params, token)
            self.jobs.start(
                "dataset_assistant_" + self._operation,
                execute,
                context_revision=self._origin,
                timeout_seconds=210,
            )
        except Exception as error:
            self.stop()
            self.dialog.status.setText(str(error))

    @Slot(object)
    def _finished(self, result):
        if self._closing:
            self._clear_results()
            return
        if self._context_revision() != self._origin:
            self.invalidate()
            return
        if not result.ok:
            self.stop()
            self._job_outcome = (
                "cancelled" if result.status == JobStatus.CANCELLED else "failed"
            )
            self.dialog.status.setText(
                self.tr(
                    "Обработка остановлена. Готовых результатов: {count}. Причина: {reason}"
                ).format(
                    count=len(self._results),
                    reason=result.error.code.value if result.error else "failed",
                )
            )
            return
        try:
            self._require_timeline_current()
        except ValueError:
            self.invalidate()
            return
        if result.request.operation == "dataset_assistant_timeline":
            self._plan, self._source_summary = result.value
            self._freeze_result_sources()
            self._queue = list(self._plan.samples)
            self._total = len(self._queue)
            self.dialog.show_source_summary(self._source_summary)
            self._job_outcome = "running"
            QTimer.singleShot(0, self._next)
            return
        if result.request.operation == "dataset_assistant_import":
            try:
                self._require_available("generation")
                sample_ids = commit_generated_import(
                    self.workspace.current_store,
                    result.value,
                    draft_id=self._draft_id,
                    revision=self._revision,
                )
                self._applied(sample_ids)
            except Exception as error:
                self.stop()
                self.dialog.status.setText(str(error))
            return
        if result.request.operation == "dataset_assistant_annotation_apply":
            try:
                self._require_available("annotation")
                sample_ids, _ = apply_annotation_proposals(
                    self.workspace.current_store,
                    self.workspace._artifacts,
                    self._plan,
                    result.value,
                )
                self._applied(sample_ids)
            except Exception as error:
                self.stop()
                self.dialog.status.setText(str(error))
            return
        value = result.value
        if self._operation == "annotation":
            identity = value.sample_id
            applicable = bool(value.regions or value.label_id)
            labels = {c.class_id: c.name for c in self._plan.classes}
            description = (
                labels[value.label_id]
                if value.label_id
                else self.tr("Объектов: {count}").format(count=len(value.regions))
            )
            if not applicable:
                description = self.tr(
                    "Нет уверенного результата; изображение останется неразмеченным"
                )
        else:
            identity, applicable = value.candidate_id, True
            description = f"{value.width} × {value.height}"
        self._results[identity] = value
        text = f"{len(self._results)}. {description}"
        tooltip = ""
        if self._operation == "annotation":
            name, width, height = self._result_sources[identity]
            text = f"{len(self._results)}. {name} · {description}"
            tooltip = f"{name}\n{width} × {height}\n{identity}"
        self.dialog.add_result(
            identity, text, applicable=applicable, tooltip=tooltip
        )
        QTimer.singleShot(0, self._next)

    @Slot()
    def stop(self):
        self._stopped = True
        if self._job_outcome not in {
            "idle",
            "completed",
            "completed_with_errors",
            "failed",
            "invalidated",
        }:
            self._job_outcome = "cancelled"
        self.jobs.cancel()
        self.guard.stop()
        if self.dialog is not None:
            self.dialog.set_busy(self.jobs.is_running)

    def _guard(self):
        if general_stop().active():  # What is ready stays for the review; it cannot be applied before the lift.
            self.stop()
            self.dialog.status.setText(agent_refusal_text(ALL_STOPPED))
            return
        try:
            self._require_available(self._operation)
            self._require_timeline_current()
            if self._context_revision() != self._origin:
                raise ValueError("stale")
            if self._profiles.get_profile(self._profile.id) != self._profile:
                raise ValueError("model connection changed")
        except Exception:
            self.invalidate()

    def invalidate(self):
        self._closing = True
        self.stop()
        self._job_outcome = "invalidated"
        self.submissions.clear()
        self._preview_id = ""
        self.preview_jobs.cancel()
        if not self.jobs.is_running:
            self._clear_results()
        if self.dialog is not None:
            self.dialog.status.setText(
                self.tr("Датасет или разрешения изменились. Подготовьте задачу заново.")
            )

    @Slot(str)
    def preview(self, identity):
        self._preview_id = identity
        self._preview_revision = uuid4().hex
        if self.preview_jobs.is_running:
            self.preview_jobs.cancel()
            return
        value = self._results.get(identity)
        if value is None:
            return
        if self._operation == "annotation":
            sample = next(s for s in self._plan.samples if s.sample_id == identity)
            root = self._root
            execute = lambda request, token: dataset_review_pixels(root, sample)
        else:
            execute = lambda request, token: generated_review_pixels(value)
        self.preview_jobs.start(
            "dataset_assistant_preview",
            execute,
            context_revision=self._preview_revision,
        )

    @Slot(object)
    def _preview_finished(self, result):
        if self._closing or self.dialog is None:
            return
        if result.ok:
            pixels = result.value
            image = QImage(
                pixels.rgba,
                pixels.width,
                pixels.height,
                pixels.width * 4,
                QImage.Format.Format_RGBA8888,
            )
            value = self._results.get(self._preview_id)
            self.dialog.preview.show_image(image, getattr(value, "regions", ()))
            if self._operation == "annotation" and self._plan is not None:
                names = {c.class_id: c.name for c in self._plan.classes}
                text = "; ".join(
                    f"{i+1}. {names[r.class_id]}" for i, r in enumerate(value.regions)
                )
                self.dialog.preview_summary.setText(
                    text or names.get(value.label_id, "")
                )
            else:
                self.dialog.preview_summary.setText(self._selection.label)
        elif (
            self._preview_id
            and result.request.context_revision != self._preview_revision
        ):
            self.preview(self._preview_id)

    @Slot()
    def apply(self):
        if self.jobs.is_running or self._closing:
            return
        try:
            self._require_available(self._operation)
            self._require_timeline_current()
            if self._context_revision() != self._origin:
                raise ValueError(
                    self.tr("Датасет изменился. Подготовьте задачу заново.")
                )
            self._pending_apply_ids = self.dialog.selected_results()
            selected = tuple(self._results[key] for key in self._pending_apply_ids)
            if not selected:
                return
            store, artifacts = self.workspace.current_store, self.workspace._artifacts
            if self._operation == "annotation":
                require_plan_current(store, self._plan)
                root, plan, model, shape = (
                    str(artifacts.root_dir),
                    self._plan,
                    self._selection,
                    self._shape,
                )
                execute = lambda request, token: prepare_annotation_proposals(
                    ArtifactStore(root),
                    plan,
                    selected,
                    model=model,
                    shape=shape,
                    checkpoint=token.checkpoint,
                )
                operation = "dataset_assistant_annotation_apply"
            else:
                root, job_id = str(artifacts.root_dir), self._job_id
                digest = "sha256:" + sha256(self._prompt.encode()).hexdigest()
                execute = lambda request, token: _prepare_import(
                    root, selected, job_id, digest, token
                )
                operation = "dataset_assistant_import"
            self.dialog.set_busy(True)
            self._stopped = False
            self.guard.start()
            self.jobs.start(operation, execute, context_revision=self._origin)
        except Exception as error:
            self.dialog.status.setText(str(error))

    def _applied(self, sample_ids):
        self.guard.stop()
        self._accepted_count += len(sample_ids)
        for identity in self._pending_apply_ids:
            self._results.pop(identity, None)
        if self._results:
            self.dialog.remove_results(self._pending_apply_ids)
            self._revision = self.workspace.current_store.revision
            self._origin = self._context_revision()
            if self._plan is not None:
                self._plan = replace(
                    self._plan,
                    job_id=uuid4().hex,
                    revision=self._revision,
                    samples=tuple(
                        s for s in self._plan.samples if s.sample_id not in sample_ids
                    ),
                    incoming_samples=tuple(
                        s
                        for s in self._plan.incoming_samples
                        if s.sample_id not in sample_ids
                    ),
                )
            self.dialog.set_busy(False)
            self._job_outcome = "reviewing"
        else:
            self._job_outcome = (
                "completed_with_errors"
                if self._source_summary.get("errors")
                else "completed"
            )
            self._clear_results()
        self.workspace.dataset_panel.refresh_after_import()
        self.workspace._on_dataset_changed()
        if sample_ids:
            self.workspace._open_sample(sample_ids[0])
        self.dialog.status.setText(
            self.tr("В датасете обновлено изображений: {count}.").format(
                count=len(sample_ids)
            )
        )

    def _clear_results(self):
        self._results.clear()
        self._result_sources.clear()
        self._plan = None
        self._timeline_input = None
        self._queue.clear()
        self._preview_id = ""
        self._preview_revision = ""
        self.preview_jobs.cancel()
        if self.dialog is not None:
            self.dialog.results.clear()
            self.dialog.settings_toggle.setChecked(True)
            self.dialog.settings_toggle.hide()
            self.dialog.preview.scene().clear()
            self.dialog.preview_summary.clear()
            self.dialog.set_busy(False)
        if self._staging is not None:
            self._retired_staging.append(self._staging)
            self._staging = None
        self._cleanup_staging()

    def _cleanup_staging(self, *_):
        if self.jobs.is_running or self.preview_jobs.is_running:
            return
        for directory in self._retired_staging:
            directory.cleanup()
        self._retired_staging.clear()

    @Slot()
    def close(self):
        self._closing = True
        self._timeline_request = None
        self._timeline_request_context = ""
        self.stop()
        self.preview_jobs.cancel()
        if not self.jobs.is_running:
            self._clear_results()

    def shutdown(self):
        self.close()
        self.jobs.shutdown()
        self.catalog_jobs.shutdown()
        self.preview_jobs.shutdown()
        self._clear_results()
        if self.dialog is not None:
            self.dialog.close()
