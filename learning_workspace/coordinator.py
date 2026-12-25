"""Compose the concrete Learning workflow around Screph's existing Canvas."""

from __future__ import annotations

from ui_common import notifications

import logging
from collections.abc import Callable, Mapping, Sequence
from pathlib import Path

from PySide6.QtCore import QCoreApplication, QObject, Qt, Signal, Slot
from PySide6.QtWidgets import QApplication, QDialog, QWidget

from learning_data import (
    CLASSIFICATION_TASK_REF,
    DETECTION_TASK_REF,
    INSTANCE_SEGMENTATION_TASK_REF,
    ClassificationDraftStore,
    DetectionDraftStore,
    SegmentationDraftStore,
    SegmentationProposalDecisionKind,
    SegmentationProposalSet,
)
from project_core import ArtifactStore
from runtime.dependencies import RuntimeDependencyService
from runtime.qt_jobs import JobResult, QtJobController
from ui_common.application_shutdown import application_shutdown_barrier
from screen_selector.selector.application.undo import QUndoStackHistoryAdapter
from training_experiments import (
    FinalEvaluationResult,
    FrozenFinalEvaluation,
    ModelPromotionRequest,
    PromotedModel,
)
from training_experiments.model_application import ModelApplicationProfileValues
from training_experiments.result_publication import TrainingRunResult
from training_experiments.training_model_assets import TrainingModelAsset

from .canvas_adapter import LearningCanvasAdapter
from .canvas_dataset_receipts import CanvasDatasetReceiptAdapter, FrozenDatasetIntent, geometry_digest
from .capture_import import CaptureImportPlan
from .classification_panel import ClassificationDatasetPanel
from .dataset_choice import DatasetChoice
from .dataset_wizard import DatasetSourceChoice, LearningDatasetWizard
from .demo_training_suite import DemoTrainingSuiteRunner
from .detection_canvas import DetectionCanvasController
from .detection_panel import DetectionDatasetPanel
from .display_mode import LearningDisplayMode, learning_display_mode
from .folder_import import ImageImportPlan
from .inference_canvas import (
    InferenceCanvasController,
    SegmentationProposalCanvasController,
)
from .model_application_dialog import ModelApplicationProfileDialog
from .model_catalog_refresh import ModelCatalogRefresh
from .ml_process_jobs import MlProcessOperation
from .segmentation_canvas import SegmentationCanvasController
from .segmentation_panel import SegmentationDatasetPanel
from .selector_import import CvResultDatasetRepresentation
from .training_controller import ImageTrainingController, TrainingEnvironmentProbeResult
from .training_environment_dialog import TrainingEnvironmentDialog
from .training_panel import (
    ImageTrainingPanel,
    ModelPromotionDialog,
    TrainingLaunchRequest,
)
from .training_preview_canvas import TrainingPreviewCanvasController
from . import program_mode_projection
from .workflows import (
    annotation_io,
    annotation_tools,
    canvas_handoff,
    dataset_target,
    datasets,
    evaluation,
    history,
    inference,
    job_results,
    layout,
    mask_propagation,
    mask_propagation_jobs,
    media_import,
    model_assets,
    model_delivery,
    presentation,
    project_scope,
    prompt_segmentation,
    segmentation_proposal_jobs,
    segmentation_review,
    signal_wiring,
    training,
    training_preview,
)
from .workflows.presentation import _DISPLAY_MODE_SETTING

logger = logging.getLogger(__name__)


class LearningWorkspaceCoordinator(QObject):
    """Own the Learning tab and context; MainWindow keeps one central Canvas."""

    _runtime_dependency_snapshot_received = Signal(object)
    pretrained_weights_download_progress = Signal(str, str, int, int)
    segmentation_proposal_progress = Signal(int, int, int)
    prompt_model_download_progress = Signal(int, int)
    mask_propagation_model_download_progress = Signal(int, int)
    mask_propagation_progress = Signal(int, int, int, str)
    project_map_lineage_changed = Signal()

    def __init__(
        self,
        main_window,
        *,
        workspace_root: str | Path | None = None,
        runtime_dependencies_opener: Callable[[str], object] | None = None,
        parent=None,
    ) -> None:
        super().__init__(parent or main_window)
        self._main_window = main_window
        self._settings_manager = getattr(main_window, "settings_manager", None)
        stored_display_mode = (
            self._settings_manager.get_setting(
                _DISPLAY_MODE_SETTING,
                LearningDisplayMode.SIMPLE.value,
                expected_type=str,
            )
            if self._settings_manager is not None
            else LearningDisplayMode.SIMPLE.value
        )
        self._display_mode = learning_display_mode(stored_display_mode)
        self._learning_viewport_initialized = False
        # (dock height before the automatic request, height the request gave)
        self._learning_viewport_grant: tuple[int, int] | None = None
        self._canvas_controller = main_window.canvas_controller
        self._canvas_workspace = main_window.canvas_workspace
        if main_window.centralWidget() is not self._canvas_workspace:
            raise RuntimeError(
                "Learning requires the existing Canvas as central widget"
            )

        self._workspace_root_override = (
            Path(workspace_root).resolve(strict=False)
            if workspace_root is not None
            else None
        )
        self._runtime_dependencies_opener = runtime_dependencies_opener
        self._runtime_dependency_service = RuntimeDependencyService(
            settings_manager=getattr(main_window, "settings_manager", None),
        )
        self._runtime_dependency_snapshot_received.connect(
            self._on_runtime_dependency_snapshot,
            Qt.ConnectionType.QueuedConnection,
        )
        self._runtime_dependency_subscription = None
        self._training_environment_dialog: TrainingEnvironmentDialog | None = None
        self._ml_runtime_status = "unknown"
        self._sam2_runtime_enabled = False
        self._scope_identity = ""
        self._scope_root: Path | None = None
        self._project_map_run_signature = ()
        self._project_map_model_signature = ()
        self._artifacts: ArtifactStore | None = None
        self._store: (
            ClassificationDraftStore
            | DetectionDraftStore
            | SegmentationDraftStore
            | None
        ) = None
        self._current_database_path = ""
        self._dataset_choices: tuple[DatasetChoice, ...] = ()
        # Receipt work owns durable, independent SQLite handles.  The active
        # UI handle is intentionally closed on every dataset switch.
        self._receipt_stores: dict[str, ClassificationDraftStore | DetectionDraftStore | SegmentationDraftStore] = {}
        self._handoff_classes: dict[str, str] = {}
        self.canvas_dataset_receipts = CanvasDatasetReceiptAdapter(
            resolve_store=self._resolve_receipt_store,
            write_properties=self._write_canvas_receipt_properties,
            open_sample=self._open_receipt_sample,
            can_mutate=self._dataset_mutation_available,
            parent=self,
        )
        self.canvas_dataset_receipts.annotation_open_requested.connect(
            self._select_receipt_annotation
        )
        # Public Canvas-menu port.  Selector owns the menu and project undo;
        # Learning owns the target, receipt, and annotation commands.
        main_window.canvas_dataset_receipts = self.canvas_dataset_receipts
        self._canvas_controller.frame_status.bind_receipts(self.canvas_dataset_receipts)
        self._warned_invalid_dataset_paths: set[str] = set()
        self._active = False
        self._deactivating = False
        self._selecting_learning_tab = False
        self._sample_preview_dialogs: set[QDialog] = set()
        self._model_application_dialogs: dict[str, ModelApplicationProfileDialog] = {}
        self._model_application_authorities: dict[str, model_delivery.ModelApplicationAuthority] = {}
        self._history_adapter: QUndoStackHistoryAdapter | None = None
        self._job_kind = ""
        self._pending_import_context = None
        self._pending_capture_import_context = None
        self._pending_import_plan: ImageImportPlan | None = None
        self._pending_capture_import_plan: CaptureImportPlan | None = None
        self._pending_promotion_candidate: TrainingRunResult | None = None
        self._pending_export_model: PromotedModel | None = None
        self._model_delivery_attempt = None
        self._model_delivery_dispatch_attempt = None
        self._model_delivery_attempts: dict[str, model_delivery.ModelDeliveryAttempt] = {}
        self._model_delivery_receipts: list[tuple[object, object]] = []
        self._job_terminal_revision = 0
        self._pending_final_evaluation: FrozenFinalEvaluation | None = None
        self._pending_final_evaluation_candidate: TrainingRunResult | None = None
        self._current_final_evaluation: FinalEvaluationResult | None = None
        self._training_controller: ImageTrainingController | None = None
        self._inference_result: dict[str, object] | None = None
        self._inference_index = -1
        self._inference_return_sample_id = ""
        self._pending_segmentation_proposal_sample_ids: tuple[str, ...] = ()
        self._pending_segmentation_proposal_revision = -1
        self._pending_segmentation_proposal_model: PromotedModel | None = None
        self._pending_segmentation_proposal_scope = ""
        self._segmentation_proposal_processed_count = 0
        self._segmentation_proposal_total_count = 0
        self._segmentation_proposal_created_count = 0
        self._segmentation_proposal_sample_id = ""
        self._segmentation_proposal_set: SegmentationProposalSet | None = None
        self._segmentation_proposals: dict[str, dict[str, object]] = {}
        self._pending_prompt_segmentation: dict[str, object] | None = None
        self._pending_mask_propagation: dict[str, object] | None = None
        self._mask_propagation_processed_count = 0
        self._mask_propagation_total_count = 0
        self._mask_propagation_created_count = 0
        self._preprocessing_preview_result: dict[str, object] | None = None
        self._pending_preprocessing_preview: tuple[dict[str, object], int] | None = None
        self._preprocessing_preview_index = -1
        self._preprocessing_preview_return_sample_id = ""
        self._training_preview_canvas: TrainingPreviewCanvasController | None = None
        self._handled_cv_handoff_runs: set[tuple[str, str]] = set()

        self.canvas_adapter = LearningCanvasAdapter(
            self._canvas_controller,
            parent=self,
        )
        self.detection_canvas = DetectionCanvasController(
            self._canvas_controller,
            self._canvas_workspace,
            parent=self,
        )
        self.segmentation_canvas = SegmentationCanvasController(
            self._canvas_controller,
            self._canvas_workspace,
            parent=self,
        )
        self.inference_canvas = InferenceCanvasController(
            self._canvas_controller,
            self._canvas_workspace,
            parent=self,
        )
        self.segmentation_proposal_canvas = SegmentationProposalCanvasController(
            self._canvas_controller,
            self._canvas_workspace,
            parent=self,
        )
        self.classification_panel = ClassificationDatasetPanel(parent=main_window)
        self.detection_panel = DetectionDatasetPanel(
            self.detection_canvas,
            parent=main_window,
        )
        self.segmentation_panel = SegmentationDatasetPanel(
            self.segmentation_canvas,
            parent=main_window,
        )
        self.dataset_panel = self.classification_panel
        self.training_panel = ImageTrainingPanel(
            settings_manager=getattr(main_window, "settings_manager", None),
            parent=main_window,
        )
        for owner in (self.classification_panel, self.detection_canvas, self.segmentation_canvas):
            owner.set_mutation_guard(self._dataset_mutation_available)
        self._model_catalog_binding_generation = 0
        self._model_catalog_refresh = ModelCatalogRefresh(self, model_delivery.catalog_context)
        self._model_catalog_refresh.result_ready.connect(
            self._on_model_catalog_ready, Qt.ConnectionType.QueuedConnection)
        self.training_panel.model_catalog_status.refresh_requested.connect(self._refresh_promoted_models)
        self._job_controller = QtJobController(
            self,
            current_context_revision=self._job_context_revision,
        )
        self._job_controller.finished.connect(self._on_job_finished)
        self._job_controller.cleanup_blocked.connect(self._on_job_cleanup_blocked)
        self.pretrained_weights_download_progress.connect(
            self.training_panel.set_pretrained_weights_download_progress,
            Qt.ConnectionType.QueuedConnection,
        )
        self.segmentation_proposal_progress.connect(
            self._on_segmentation_proposal_progress,
            Qt.ConnectionType.QueuedConnection,
        )
        self.prompt_model_download_progress.connect(
            self.segmentation_panel.set_prompt_model_download_progress,
            Qt.ConnectionType.QueuedConnection,
        )
        self.mask_propagation_model_download_progress.connect(
            self.segmentation_panel.set_mask_propagation_model_download_progress,
            Qt.ConnectionType.QueuedConnection,
        )
        self.mask_propagation_progress.connect(
            self._on_mask_propagation_progress,
            Qt.ConnectionType.QueuedConnection,
        )

        self._build_learning_tab()
        self._build_context_toolbar()
        dataset_target.build_target_bar(self)
        self._build_actions()
        from .dataset_assistant.controller import DatasetAssistantController
        self.dataset_assistant = DatasetAssistantController(self)
        self.annotate_dataset_action = self.workspace_toolbar.addAction(
            self.tr("Разметить с ИИ…"), lambda: self.dataset_assistant.open("annotation"))
        self.annotate_dataset_action.setObjectName("learningAnnotateDatasetAction")
        self._ui_translations.bind(self.annotate_dataset_action, "text", "Разметить с ИИ…")
        self.generate_dataset_action = self.workspace_toolbar.addAction(
            self.tr("Сгенерировать изображения…"), lambda: self.dataset_assistant.open("generation"))
        self.generate_dataset_action.setObjectName("learningGenerateDatasetAction")
        self._ui_translations.bind(self.generate_dataset_action, "text", "Сгенерировать изображения…")
        self._set_display_mode(self._display_mode, persist=False)
        self._connect_signals()
        self.demo_training_suite = DemoTrainingSuiteRunner(
            panel=self.training_panel,
            controller_provider=lambda: self._training_controller,
            prepare_dataset=self._prepare_bundled_demo_dataset,
            parent=self,
        )
        self.demo_training_suite.running_changed.connect(
            self._on_demo_training_suite_running_changed
        )
        self.demo_training_suite.status_changed.connect(
            self._on_demo_training_suite_status_changed
        )
        self.demo_training_suite.failed.connect(
            lambda message: logger.error("Learning demo suite failed: %s", message)
        )
        self._runtime_dependency_subscription = (
            self._runtime_dependency_service.subscription_hub.subscribe(
                self._runtime_dependency_snapshot_received.emit
            )
        )
        self._load_training_runtime_status()
        self._update_context_label()
        initial_mode = getattr(self._canvas_controller, "mode", None)
        if initial_mode is not None:
            self._on_dataset_target_mode_changed(initial_mode)
        self._shutdown_barrier = application_shutdown_barrier()
        self._shutdown_barrier.watch_tasks(
            self, self.describe_shutdown_tasks, window=main_window,
        )
        self.refresh_program_mode_context()

        from .plugin_host import install_learning_plugins
        install_learning_plugins(self)

    def refresh_program_mode_context(self, *, program_mode=None, projection_revision=None) -> None:
        program_mode_projection.refresh(
            self, program_mode=program_mode, projection_revision=projection_revision,
        )

    def validate_program_mode_projection(self, program_mode: str) -> None:
        program_mode_projection.training_mode_policy(program_mode)

    def program_mode_transition_blocker(self) -> str | None:
        return program_mode_projection.transition_blocker(self)

    def _current_program_mode(self) -> str:
        return program_mode_projection.current_program_mode(self)

    def _require_mode_action(self, action_id: str, *, task_ref: str = "") -> None:
        program_mode_projection.require_action(self, action_id, task_ref=task_ref)

    def _dataset_mutation_context(self) -> tuple:
        store = self._store
        return (store, store.revision if store is not None else None,
                self._current_program_mode(), getattr(self, "_program_mode_projection_revision", None))

    def _require_dataset_mutation(self, action_id: str = "annotation.manual", *, store=None, context=None) -> None:
        """Check live projection at the application boundary, including reentry."""
        if self._training_data_locked():
            raise ValueError(self.tr("Training data is locked"))
        target = self._store if store is None else store
        task_ref = target.summary().task_ref if target is not None and action_id != "dataset.create" else ""
        self._require_mode_action(action_id, task_ref=task_ref)
        if context is not None and context != self._dataset_mutation_context():
            raise ValueError(self.tr("Learning mutation context changed while the operation was open"))

    def _dataset_mutation_available(self) -> bool:
        try:
            self._require_dataset_mutation()
        except ValueError:
            return False
        return True

    def _mode_action_available(self, action_id: str, *, task_ref: str = "") -> bool:
        try:
            self._require_mode_action(action_id, task_ref=task_ref)
        except ValueError as error:
            self._show_operation_failure(str(error))
            return False
        return True

    @property
    def active(self) -> bool:
        return self._active

    @property
    def current_store(
        self,
    ) -> ClassificationDraftStore | DetectionDraftStore | SegmentationDraftStore | None:
        return self._store

    @property
    def scope_root(self) -> Path | None:
        return self._scope_root

    @property
    def display_mode(self) -> LearningDisplayMode:
        return self._display_mode

    def _on_display_mode_changed(self, index: int) -> None:
        return presentation.on_display_mode_changed(self, index)

    def _set_display_mode(
        self,
        mode: LearningDisplayMode | str,
        *,
        persist: bool = True,
    ) -> None:
        return presentation.set_display_mode(self, mode, persist=persist)

    def _focus_dataset_next_step(self) -> None:
        return presentation.focus_dataset_next_step(self)

    def project_operation_blocker(
        self,
        operation: str,
        project_path: str,
    ) -> str | None:
        """Return a GUI blocker while a detached attempt owns this project scope."""

        return project_scope.project_operation_blocker(self, operation, project_path)

    def activate(self, *, open_canvas_sample: bool = True) -> None:
        self._select_learning_tab()
        if self._active:
            return
        if self._main_window.centralWidget() is not self._canvas_workspace:
            raise RuntimeError(
                "The central Canvas was replaced before Learning activation"
            )
        self._ensure_project_scope(open_canvas_sample=open_canvas_sample)
        self.canvas_adapter.activate()
        if not self._training_data_locked() and isinstance(
            self._store, DetectionDraftStore
        ):
            self.detection_canvas.activate()
        elif not self._training_data_locked() and isinstance(
            self._store, SegmentationDraftStore
        ):
            self.segmentation_canvas.activate()
        self._active = True
        self._sync_canvas_annotation_actions()
        self._activate_learning_history(reason="learning-activated")
        if open_canvas_sample:
            self._open_latest_dataset_sample_if_available()
        self._refresh_mask_propagation_context()
        self._update_context_label()

        pending = self._pending_preprocessing_preview
        if pending is not None:
            self._pending_preprocessing_preview = None
            payload, index = pending
            self._on_preprocessing_preview_ready(payload)
            if index > 0 and self._preprocessing_preview_result is not None:
                self._show_preprocessing_preview(index)

    def deactivate(self) -> None:
        if not self._active or self._deactivating:
            return
        self._deactivating = True
        self._active = False
        try:
            if self._job_kind in {
                "inference-preview",
                "final-evaluation",
                "segmentation-proposals",
                "prompt-segmentation",
                "mask-propagation",
            }:
                self._job_controller.cancel(
                    "Learning operation closed with its workspace"
                )
            self._clear_segmentation_proposals()
            self._close_inference_preview(restore_sample=False)
            if self._preprocessing_preview_result is not None:
                self._pending_preprocessing_preview = (
                    self._preprocessing_preview_result,
                    self._preprocessing_preview_index,
                )
            self._close_preprocessing_preview(restore_sample=False)
            self._pending_final_evaluation = None
            self._pending_final_evaluation_candidate = None
            self.detection_canvas.deactivate()
            self.segmentation_canvas.deactivate()
            self.canvas_adapter.deactivate()
            self._sync_canvas_annotation_actions()
            registry = getattr(self._main_window, "undo_context_registry", None)
            if registry is not None:
                registry.activate_project(reason="learning-deactivated")
            if self._main_window.centralWidget() is not self._canvas_workspace:
                raise RuntimeError("Learning must never replace the central Canvas")
        finally:
            self._deactivating = False

    def sync_project_context(self) -> None:
        """Rebind datasets after Selector loaded a different project."""

        model_delivery.revoke_stale_model_application_dialogs(self)
        identity = self._project_scope_identity()
        if identity == self._scope_identity:
            self._refresh_promoted_models()  # Same project can be reopened with a new generation.
            return
        self._model_catalog_refresh.invalidate()
        self._pending_preprocessing_preview = None
        self._close_inference_preview(restore_sample=False)
        self._close_preprocessing_preview(restore_sample=False)
        self._clear_segmentation_proposals()
        self._handled_cv_handoff_runs.clear()
        self._handoff_classes.clear()
        if self._active:
            self.canvas_adapter.rebase_selector_source()
        self._dispose_training_controller()
        self._clear_canvas_dataset_receipt_state()
        self._close_store()
        self._scope_identity = ""
        self._scope_root = None
        self._artifacts = None
        self._project_map_run_signature = ()
        self._project_map_model_signature = ()
        self._ensure_project_scope()
        self._update_context_label()
        self.project_map_lineage_changed.emit()

    def project_map_scope(self):
        """Capture the current project identity and paths without opening a draft."""
        return project_scope.project_map_scope(self)

    @Slot(object)
    def _on_project_map_run_history(self, summaries) -> None:
        signature = tuple(sorted((row.run_id, row.state, row.attempt_number) for row in summaries))
        if signature != self._project_map_run_signature:
            self._project_map_run_signature = signature
            self.project_map_lineage_changed.emit()

    def describe_shutdown_tasks(self) -> list[str]:
        messages = []
        controller = self._training_controller
        if controller is not None:
            messages.extend(controller.describe_shutdown_tasks())
        if self._job_controller.is_running:
            kind = self._job_kind
            if kind in {"import-plan", "capture-import-plan", "import-materialize", "capture-import-materialize"}:
                label = self.tr("Импорт датасета")
            elif kind in {"export-model", "detection-format-export", "segmentation-format-export", "project-snapshot"}:
                label = self.tr("Экспорт модели, разметки или снимка проекта")
            elif kind == "promote-model":
                label = self.tr("Публикация модели")
            elif kind in {"pretrained-weights-install", "prompt-model-install", "mask-propagation-model-install"}:
                label = self.tr("Подготовка весов модели")
            elif kind == "final-evaluation":
                label = self.tr("Итоговая оценка модели")
            else:
                label = self.tr("Проверка модели или обработка разметки")
            messages.append(self.tr(
                "{operation}: будет запрошена остановка; уже начатая запись "
                "может завершиться перед выходом."
            ).format(operation=label))
        if self.dataset_assistant.is_busy:
            messages.append(self.tr(
                "Задача ИИ для датасета будет остановлена. "
                "Непринятые результаты будут потеряны."
            ))
        if self.demo_training_suite.is_running and not messages:
            messages.append(self.tr("Серия учебных запусков обучения будет остановлена."))
        return messages

    def shutdown(self) -> None:
        host = getattr(self, "workspace_plugin_host", None)
        if host is not None and not host._drained:
            host.shutdown(self.shutdown)
            return
        self._shutdown_barrier.forget_tasks(self)
        agent_window = getattr(self.learning_page, "model_training_agent_workspace", None)
        if agent_window is not None:
            agent_window.close()
        self._model_catalog_refresh.close()
        self.dataset_assistant.shutdown()
        if self._active:
            self.deactivate()
        for dialog in tuple(self._sample_preview_dialogs):
            dialog.close()
        self._sample_preview_dialogs.clear()
        for dialog in tuple(self._model_application_dialogs.values()):
            dialog.force_close()
        self._model_application_dialogs.clear()
        self._model_application_authorities.clear()
        training_environment_dialog = self._training_environment_dialog
        self._training_environment_dialog = None
        if training_environment_dialog is not None:
            training_environment_dialog.shutdown()
        self._close_inference_preview(restore_sample=False)
        self._close_preprocessing_preview(restore_sample=False)
        self._job_controller.shutdown()
        self._dispose_training_controller()
        subscription = self._runtime_dependency_subscription
        self._runtime_dependency_subscription = None
        if subscription is not None:
            subscription.unsubscribe()
        application = QApplication.instance()
        if application is not None:
            try:
                application.focusChanged.disconnect(self._on_focus_changed)
            except (RuntimeError, TypeError):
                pass
        self._unregister_history()
        self._clear_canvas_dataset_receipt_state()
        self._close_store()

    def _build_learning_tab(self) -> None:
        return layout.build_learning_tab(self)

    def _build_context_toolbar(self) -> None:
        return layout.build_context_toolbar(self)

    def _build_actions(self) -> None:
        return layout.build_actions(self)

    def _open_model_training_agent(self):
        from .model_training_agent import open_workspace

        return open_workspace(self)

    def _set_project_snapshot_enabled(self, enabled: bool) -> None:
        return layout.set_project_snapshot_enabled(self, enabled)

    def _open_bundled_demo_dataset(self) -> bool:
        if not self._mode_action_available("dataset.demo.open"):
            return False
        return datasets.open_bundled_demo_dataset(self)

    def _prepare_bundled_demo_dataset(self) -> bool:
        if not self._mode_action_available("dataset.demo.open"):
            return False
        return datasets.prepare_bundled_demo_dataset(self)

    def _start_demo_training_suite(self) -> None:
        if not self._mode_action_available("training.demo_suite.run"):
            return
        return datasets.start_demo_training_suite(self)

    def _on_demo_training_suite_running_changed(self, running: bool) -> None:
        return datasets.on_demo_training_suite_running_changed(self, running)

    def _on_demo_training_suite_status_changed(self, message: str) -> None:
        return datasets.on_demo_training_suite_status_changed(self, message)

    def _build_canvas_annotation_actions(self) -> None:
        return annotation_tools.build_canvas_annotation_actions(self)

    def _arm_detection_tool(self, tool: str) -> None:
        return annotation_tools.arm_detection_tool(self, tool)

    def _arm_segmentation_tool(self, tool: str) -> None:
        return annotation_tools.arm_segmentation_tool(self, tool)

    def _clear_selector_tool_display(self) -> None:
        return annotation_tools.clear_selector_tool_display(self)

    def _training_data_locked(self) -> bool:
        return annotation_tools.training_data_locked(self)

    def _sync_canvas_annotation_actions(self, *, program_mode=None) -> None:
        annotation_tools.sync_canvas_annotation_actions(self)
        program_mode_projection.project_actions(self, program_mode=program_mode)

    @Slot()
    def _ensure_learning_viewport(self) -> None:
        """Give the first Learning visit usable space without locking the dock."""

        return presentation.ensure_learning_viewport(self)

    def _select_learning_tab(self) -> None:
        return presentation.select_learning_tab(self)

    @Slot(int)
    def _on_capture_tab_changed(self, index: int) -> None:
        return presentation.on_capture_tab_changed(self, index)

    def _connect_signals(self) -> None:
        return signal_wiring.connect_signals(self)

    def _project_scope_identity(self) -> str:
        return project_scope.project_scope_identity(self)

    def _ensure_project_scope(self, *, open_canvas_sample: bool = True) -> None:
        return project_scope.ensure_project_scope(
            self, open_canvas_sample=open_canvas_sample
        )

    def _claim_invalid_dataset_warning(self, database: Path) -> bool:
        return project_scope.claim_invalid_dataset_warning(self, database)

    def _show_invalid_dataset_status(self, message: str) -> None:
        return project_scope.show_invalid_dataset_status(self, message)

    def _discover_datasets(self) -> tuple[DatasetChoice, ...]:
        return project_scope.discover_datasets(self)

    def _refresh_dataset_choices(
        self,
        *,
        preferred_path: str = "",
        open_canvas_sample: bool = True,
    ) -> None:
        return project_scope.refresh_dataset_choices(
            self, preferred_path=preferred_path, open_canvas_sample=open_canvas_sample
        )

    def _create_dataset(
        self,
        *,
        fixed_source: DatasetSourceChoice | None = None,
        defer_canvas_area_import: bool = False,
    ) -> bool:
        return datasets.create_dataset(
            self,
            fixed_source=fixed_source,
            defer_canvas_area_import=defer_canvas_area_import,
        )

    def _connect_voice_input_requests(
        self,
        owner: (
            LearningDatasetWizard | ModelPromotionDialog | ModelApplicationProfileDialog
        ),
    ) -> None:
        """Bridge a Learning text surface to Selector's shared voice host."""

        return datasets.connect_voice_input_requests(self, owner)

    def _open_dataset(
        self,
        database_path: str,
        *,
        open_canvas_sample: bool = True,
    ) -> None:
        return datasets.open_dataset(
            self, database_path, open_canvas_sample=open_canvas_sample
        )

    def _bind_store(
        self,
        store: (
            ClassificationDraftStore
            | DetectionDraftStore
            | SegmentationDraftStore
            | None
        ),
    ) -> None:
        return datasets.bind_store(self, store)

    def _close_store(self) -> None:
        return datasets.close_store(self)

    def _open_latest_dataset_sample_if_available(self) -> None:
        return datasets.open_latest_dataset_sample_if_available(self)

    def _verified_sample_source_provenance(self, sample) -> dict[str, object] | None:
        return datasets.verified_sample_source_provenance(self, sample)

    def _sample_is_safe_for_learning_canvas(self, sample) -> bool:
        """Allow only sources whose immutable origin and geometry are valid."""

        return datasets.sample_is_safe_for_learning_canvas(self, sample)

    def _sample_is_preferred_for_automatic_canvas_open(self, sample) -> bool:
        """Keep automatic tab entry on a full image, never on a derived ROI output."""

        return datasets.sample_is_preferred_for_automatic_canvas_open(self, sample)

    def _open_sample(self, sample_id: str) -> None:
        return datasets.open_sample(self, sample_id)

    def _preview_sample(self, sample_id: str) -> None:
        return datasets.preview_sample(self, sample_id)

    def _on_sample_opened(self, _sample_id: str, _sample: object) -> None:
        return datasets.on_sample_opened(self, _sample_id, _sample)

    def _on_dataset_changed(self) -> None:
        return datasets.on_dataset_changed(self)

    def _on_selector_element_created(self, element_id: str) -> None:
        return canvas_handoff.on_selector_element_created(self, element_id)

    def _resolve_receipt_store(self, dataset_id: str):
        """Open one verified, coordinator-owned handle per receipt dataset.

        The active UI handle is deliberately excluded: dataset switching closes
        it, while a frozen Canvas operation must retain its exact destination.
        """
        dataset_id = str(dataset_id or "").strip()
        choice = next(
            (item for item in self._dataset_choices if item.draft_id == dataset_id),
            None,
        )
        if choice is None:
            return None
        store = self._receipt_stores.get(dataset_id)
        if store is not None:
            try:
                if store.draft_id == dataset_id and store.summary().task_ref == choice.task_ref:
                    return store
            except Exception:
                pass
            self._receipt_stores.pop(dataset_id, None)
            try:
                store.close()
            except Exception:
                pass
        store_type = {
            CLASSIFICATION_TASK_REF: ClassificationDraftStore,
            DETECTION_TASK_REF: DetectionDraftStore,
            INSTANCE_SEGMENTATION_TASK_REF: SegmentationDraftStore,
        }.get(choice.task_ref)
        if store_type is None:
            return None
        try:
            store = store_type.open(choice.database_path)
            if store.draft_id != dataset_id or store.summary().task_ref != choice.task_ref:
                store.close()
                return None
        except Exception:
            logger.exception("Learning receipt dataset open failed: %s", dataset_id)
            return None
        self._receipt_stores[dataset_id] = store
        return store

    def _clear_canvas_dataset_receipt_state(self) -> None:
        """Close project-scoped receipt handles and invalidate delayed callbacks."""

        self.canvas_dataset_receipts.clear_frozen_state()
        stores = tuple(self._receipt_stores.values())
        self._receipt_stores.clear()
        for store in stores:
            try:
                store.close()
            except Exception:
                logger.exception("Learning receipt dataset close failed")

    def _write_canvas_receipt_properties(self, element_id: str, properties: Mapping[str, object]) -> None:
        from copy import deepcopy
        element = self._main_window.selection_manager.get_element_by_id(element_id)
        if element is None:
            raise RuntimeError("Canvas frame no longer exists")
        updated = deepcopy(element)
        updated.properties = dict(properties)
        self._canvas_controller.update_element(updated)

    def _open_receipt_sample(self, store, sample_id: str) -> None:
        if store is None:
            raise RuntimeError("Frozen Learning dataset is unavailable")
        choice = next(
            (item for item in self._dataset_choices if item.draft_id == store.draft_id),
            None,
        )
        if choice is None:
            raise RuntimeError("Frozen Learning dataset is unavailable")
        if self._store is None or self._store.draft_id != store.draft_id:
            self._open_dataset(choice.database_path, open_canvas_sample=False)
        if self._store is None or self._store.draft_id != store.draft_id:
            raise RuntimeError("Frozen Learning dataset could not be opened")
        self._open_sample(sample_id)

    def _select_receipt_annotation(self, dataset_id: str, annotation_id: str) -> None:
        if not annotation_id or self._store is None or self._store.draft_id != dataset_id:
            return
        if isinstance(self._store, DetectionDraftStore):
            self.detection_canvas.select_object(annotation_id)
        elif isinstance(self._store, SegmentationDraftStore):
            self.segmentation_canvas.select_instance(annotation_id)

    def _freeze_canvas_dataset_intent(self, element_id: str, source, class_id: str) -> FrozenDatasetIntent:
        element = self._main_window.selection_manager.get_element_by_id(element_id)
        if element is None or self._store is None:
            raise RuntimeError("Canvas frame or Learning dataset is unavailable")
        context = getattr(source, "context", None)
        geometry = getattr(element, "geometry_v1", None)
        geometry_payload = geometry.to_payload() if geometry is not None else None
        selection_context = self._frozen_canvas_selection_context(
            element_id, element, geometry_payload, source
        )
        receipt_store = self._resolve_receipt_store(self._store.draft_id)
        if receipt_store is None:
            raise RuntimeError("Frozen Learning dataset is unavailable")
        return self.canvas_dataset_receipts.freeze(
            element_id,
            store=receipt_store,
            class_id=class_id,
            source_ref=str(getattr(source, "source_ref", "") or getattr(context, "source_image_ref", "")),
            source_digest=str(getattr(context, "source_image_sha256", "")),
            geometry=geometry_payload,
            selection_context=selection_context,
        )

    def _frozen_canvas_selection_context(self, element_id: str, element, geometry, source) -> dict[str, object]:
        builder = getattr(self._canvas_controller, "build_selection_context_token", None)
        token = builder(element_id) if callable(builder) else None
        serializer = getattr(token, "to_dict", None)
        context = dict(serializer()) if callable(serializer) else {}
        image_context = getattr(source, "context", None)
        context.update(
            {
                "element_id": str(element_id),
                "element_uuid": str(getattr(element, "uuid_val", "") or ""),
                "project_ref": str(context.get("project_ref") or self._scope_identity),
                "source_digest": str(getattr(image_context, "source_image_sha256", "") or ""),
                "geometry_digest": geometry_digest(geometry),
            }
        )
        return context

    def import_frame(self, element_id: str, *, route: str = "dataset_direct") -> bool:
        """Explicitly copy an existing Canvas frame into the current Learning target.

        UI text should describe this as an import copy: it does not turn Canvas
        geometry into Learning ground truth and it does not synchronize edits.
        """
        if route not in {"dataset_direct", "roi_result_to_dataset"}:
            raise ValueError("Unsupported Canvas-to-Learning route")
        element = self._main_window.selection_manager.get_element_by_id(element_id)
        source = self._canvas_controller.image_source
        if element is None or source is None or not self._ensure_dataset_for_quick_handoff():
            return False
        class_id = self._resolve_quick_handoff_class(
            prompt=QCoreApplication.translate(
                "LearningWorkspaceCoordinator", "К какому классу относится выделенная область?"
            )
        )
        if class_id is None:
            return False
        self._freeze_canvas_dataset_intent(element_id, source, class_id)
        if route == "dataset_direct":
            self._run_direct_selector_handoff(element_id, source)
        return True

    def reassign_pending_target(self, element_id: str) -> bool:
        """Explicitly replace a pending frame's frozen target with the current target."""
        return self.import_frame(element_id, route="roi_result_to_dataset")

    def _run_direct_selector_handoff(self, element_id: str, source, *, expected_intent_id: str | None = None) -> None:
        return canvas_handoff.run_direct_selector_handoff(self, element_id, source, expected_intent_id=expected_intent_id)

    def _open_roi_dataset_handoff(self) -> None:
        return canvas_handoff.open_roi_dataset_handoff(self)

    def _on_cv_result_persisted(self, payload: object) -> None:
        return canvas_handoff.on_cv_result_persisted(self, payload)

    def _run_cv_result_handoff(self, metadata: dict[str, object]) -> None:
        return canvas_handoff.run_cv_result_handoff(self, metadata)

    @staticmethod
    def _cv_result_representation(store) -> CvResultDatasetRepresentation:
        return canvas_handoff.cv_result_representation(store)

    def _ensure_dataset_for_quick_handoff(self) -> bool:
        return canvas_handoff.ensure_dataset_for_quick_handoff(self)

    def _choose_quick_handoff_class(self, *, prompt: str) -> str | None:
        return canvas_handoff.choose_quick_handoff_class(self, prompt=prompt)

    def _resolve_quick_handoff_class(self, *, prompt: str) -> str | None:
        return dataset_target.resolve_class(self, prompt=prompt)

    def _set_handoff_class(self, class_id: str) -> None:
        dataset_target.set_handoff_class(self, class_id)

    def _select_handoff_dataset(self, path: str) -> None:
        dataset_target.select_handoff_dataset(self, path)

    def _edit_handoff_class(self) -> None:
        dataset_target.edit_handoff_class(self)

    def _create_handoff_dataset(self) -> None:
        dataset_target.create_handoff_dataset(self)

    def _sync_dataset_target(self) -> None:
        dataset_target.sync_target(self)

    def _on_dataset_target_mode_changed(self, mode: str) -> None:
        dataset_target.on_selector_mode_changed(self, mode)

    def _import_canvas_geometry(
        self,
        geometry,
        *,
        source_override=None,
        open_sample: bool = True,
        initial_class_id: str | None = None,
        selector_element_id: str = "",
        frozen_intent: FrozenDatasetIntent | None = None,
    ) -> None:
        return canvas_handoff.import_canvas_geometry(
            self,
            geometry,
            source_override=source_override,
            open_sample=open_sample,
            initial_class_id=initial_class_id,
            selector_element_id=selector_element_id,
            frozen_intent=frozen_intent,
        )

    def _record_selector_dataset_binding(
        self, element_id: str, store, *, class_id: str | None = None
    ) -> None:
        return canvas_handoff.record_selector_dataset_binding(
            self, element_id, store, class_id=class_id
        )

    def _finish_canvas_sample_import(
        self,
        materialized,
        status_text: str,
        *,
        open_sample: bool = True,
    ) -> None:
        return canvas_handoff.finish_canvas_sample_import(
            self, materialized, status_text, open_sample=open_sample
        )

    def _import_current_canvas_source(self) -> None:
        if not self._mode_action_available("dataset.import.canvas", task_ref=self.training_panel.training_task_ref):
            return
        return canvas_handoff.import_current_canvas_source(self)

    def _choose_import_folder(self) -> None:
        if not self._mode_action_available("dataset.import.folder", task_ref=self.training_panel.training_task_ref):
            return
        return media_import.choose_import_folder(self)

    def _choose_import_files(self) -> None:
        if not self._mode_action_available("dataset.import.files", task_ref=self.training_panel.training_task_ref):
            return
        return media_import.choose_import_files(self)

    def _choose_capture_timeline_frames(self) -> None:
        if not self._mode_action_available("dataset.import.capture_timeline", task_ref=self.training_panel.training_task_ref):
            return
        return media_import.choose_capture_timeline_frames(self)

    def _confirm_capture_import(self, plan: CaptureImportPlan) -> bool:
        return media_import.confirm_capture_import(self, plan)

    def _start_capture_materialization(self, plan: CaptureImportPlan) -> None:
        return media_import.start_capture_materialization(self, plan)

    def _choose_detection_annotation_import(self) -> None:
        return annotation_io.choose_detection_annotation_import(self)

    def _choose_detection_annotation_export(self) -> None:
        return annotation_io.choose_detection_annotation_export(self)

    @staticmethod
    def _export_detection_annotations_job(
        format_name,
        database,
        artifact_root,
        destination,
        token,
    ):
        return annotation_io.export_detection_annotations_job(
            format_name, database, artifact_root, destination, token
        )

    def _choose_segmentation_annotation_import(self) -> None:
        return annotation_io.choose_segmentation_annotation_import(self)

    def _choose_segmentation_annotation_export(self) -> None:
        return annotation_io.choose_segmentation_annotation_export(self)

    @staticmethod
    def _export_segmentation_annotations_job(database, destination, token):
        return annotation_io.export_segmentation_annotations_job(
            database, destination, token
        )

    def _add_class(self) -> None:
        return datasets.add_class(self)

    @staticmethod
    def _plan_import_job(folder, database, draft_id, classes, token):
        return media_import.plan_import_job(folder, database, draft_id, classes, token)

    @staticmethod
    def _plan_file_import_job(files, database, draft_id, classes, token):
        return media_import.plan_file_import_job(
            files, database, draft_id, classes, token
        )

    def _confirm_import(self, plan: ImageImportPlan) -> bool:
        return media_import.confirm_import(self, plan)

    def _start_materialization(self, plan: ImageImportPlan) -> None:
        return media_import.start_materialization(self, plan)

    @staticmethod
    def _materialize_import_job(
        plan,
        artifact_root,
        dataset_token,
        assign_initial_classes,
        token,
    ):
        return media_import.materialize_import_job(
            plan, artifact_root, dataset_token, assign_initial_classes, token
        )

    def _on_job_finished(self, result: JobResult) -> None:
        return job_results.on_job_finished(self, result)

    @Slot(object, str)
    def _on_job_cleanup_blocked(self, request, code: str) -> None:
        if request is not self._job_controller.active_request:
            return
        logger.error("Learning process cleanup pending operation=%s code=%s", request.operation, code)
        message = QCoreApplication.translate(
            "LearningWorkspaceCoordinator",
            "Завершение ML-процесса не подтверждено. Ресурсы сохранены; повторите завершение в уведомлении.",
        )
        if self._job_kind == "final-evaluation":
            self.training_panel.set_final_evaluation_busy(message)
        elif self._job_kind == "inference-preview":
            self.training_panel.set_inference_busy(message)
        elif self._job_kind == "prompt-segmentation":
            self.segmentation_panel.set_prompt_inference_busy(True, message)
        elif self._job_kind == "segmentation-proposals":
            self.segmentation_panel.set_proposal_busy(True, message)
        elif self._job_kind == "mask-propagation":
            self.segmentation_panel.set_mask_propagation_busy(True, message)
        self._main_window.statusBar().showMessage(message)

    def _start_pretrained_weights_install(
        self,
        task_ref: str,
        architecture: str,
    ) -> None:
        return model_assets.start_pretrained_weights_install(
            self, task_ref, architecture
        )

    def _install_pretrained_weights_job(
        self,
        asset: TrainingModelAsset,
        torch_hub_dir: Path,
        token,
    ) -> dict[str, str]:
        return model_assets.install_pretrained_weights_job(
            self, asset, torch_hub_dir, token
        )

    def _cancel_pretrained_weights_install(self) -> None:
        return model_assets.cancel_pretrained_weights_install(self)

    def _finish_pretrained_weights_install(self, result: JobResult) -> None:
        return model_assets.finish_pretrained_weights_install(self, result)

    def _refresh_prompt_model_status(self) -> str:
        return model_assets.refresh_prompt_model_status(self)

    def _start_prompt_model_install(self) -> None:
        return model_assets.start_prompt_model_install(self)

    def _install_prompt_model_job(self, token) -> dict[str, str]:
        return model_assets.install_prompt_model_job(self, token)

    def _cancel_prompt_model_install(self) -> None:
        return model_assets.cancel_prompt_model_install(self)

    def _finish_prompt_model_install(self, result: JobResult) -> None:
        return model_assets.finish_prompt_model_install(self, result)

    def _on_mask_propagation_provider_changed(
        self,
        _provider_ref: str = "",
    ) -> None:
        return model_assets.on_mask_propagation_provider_changed(self, _provider_ref)

    def _refresh_mask_propagation_provider_status(self) -> str:
        return model_assets.refresh_mask_propagation_provider_status(self)

    def _start_mask_propagation_model_install(self) -> None:
        return model_assets.start_mask_propagation_model_install(self)

    def _install_mask_propagation_model_job(self, token) -> dict[str, str]:
        return model_assets.install_mask_propagation_model_job(self, token)

    def _cancel_mask_propagation_model_install(self) -> None:
        return model_assets.cancel_mask_propagation_model_install(self)

    def _finish_mask_propagation_model_install(self, result: JobResult) -> None:
        return model_assets.finish_mask_propagation_model_install(self, result)

    def _job_context_revision(self) -> str:
        return history.job_context_revision(self)

    def _register_history(self) -> None:
        return history.register_history(self)

    def _unregister_history(self) -> None:
        return history.unregister_history(self)

    def _activate_learning_history(self, *, reason: str) -> None:
        return history.activate_learning_history(self, reason=reason)

    def _on_focus_changed(self, _old, current) -> None:
        return history.on_focus_changed(self, _old, current)

    def _on_document_tool_handler_changed(self, handler: object | None) -> None:
        return history.on_document_tool_handler_changed(self, handler)

    def _on_selector_tool_selected(self, _mode: str) -> None:
        return history.on_selector_tool_selected(self, _mode)

    def _on_learning_canvas_tool_changed(self, _tool: str) -> None:
        return history.on_learning_canvas_tool_changed(self, _tool)

    def _on_document_gesture_started(self, recipient: object | None) -> None:
        return history.on_document_gesture_started(self, recipient)

    @staticmethod
    def _is_descendant(widget: QWidget, root: QWidget) -> bool:
        return history.is_descendant(widget, root)

    def _update_context_label(self) -> None:
        return presentation.update_context_label(self)

    def _start_training(self, request: TrainingLaunchRequest) -> None:
        return training.start_training(self, request)

    def _load_training_runtime_status(self) -> None:
        return training.load_training_runtime_status(self)

    def _on_runtime_dependency_snapshot(self, snapshot) -> None:
        return training.on_runtime_dependency_snapshot(self, snapshot)

    def _request_training_environment_probe(
        self,
        task_ref: str = "",
        architecture: str = "",
    ) -> None:
        return training.request_training_environment_probe(self, task_ref, architecture)

    def _on_environment_probe_ready(
        self,
        result: TrainingEnvironmentProbeResult,
    ) -> None:
        return training.on_environment_probe_ready(self, result)

    def _on_environment_probe_failed(
        self,
        request_id: str,
        task_ref: str,
        architecture: str,
        message: str,
    ) -> None:
        return training.on_environment_probe_failed(
            self, request_id, task_ref, architecture, message
        )

    def _open_training_runtime_dependencies(self, component_id: str) -> bool:
        return training.open_training_runtime_dependencies(self, component_id)

    def _on_training_environment_ready(self) -> None:
        return training.on_training_environment_ready(self)

    def _create_training_controller(self) -> None:
        return training.create_training_controller(self)

    def _dispose_training_controller(self) -> None:
        return training.dispose_training_controller(self)

    def _cancel_training(self) -> None:
        return training.cancel_training(self)

    def _export_run_snapshot(self, summary: object) -> None:
        return training.export_run_snapshot(self, summary)

    def _exact_runtime_project_identity(self) -> tuple[str, str]:
        return training.exact_runtime_project_identity(self)

    def _open_training_run_runtime(self, summary: object) -> None:
        return training.open_training_run_runtime(self, summary)

    def _compare_training_runs(self, summaries: object) -> None:
        return training.compare_training_runs(self, summaries)

    def _on_training_running_changed(self, running: bool) -> None:
        return training.on_training_running_changed(self, running)

    def _on_training_phase_changed(self, _phase: str, message: str) -> None:
        return training.on_training_phase_changed(self, _phase, message)

    def _on_preprocessing_preview_ready(self, payload: object) -> None:
        return training_preview.on_preprocessing_preview_ready(self, payload)

    def _show_preprocessing_preview(self, index: int) -> None:
        return training_preview.show_preprocessing_preview(self, index)

    def _ensure_training_preview_canvas(self) -> TrainingPreviewCanvasController:
        return training_preview.ensure_training_preview_canvas(self)

    def _show_previous_preprocessing_preview(self) -> None:
        return training_preview.show_previous_preprocessing_preview(self)

    def _show_next_preprocessing_preview(self) -> None:
        return training_preview.show_next_preprocessing_preview(self)

    def _refresh_preprocessing_preview(self) -> None:
        return training_preview.refresh_preprocessing_preview(self)

    def _continue_training(self) -> None:
        return training_preview.continue_training(self)

    def _resume_training(self) -> None:
        return training_preview.resume_training(self)

    def _on_training_resume_available(self, run: object) -> None:
        return training_preview.on_training_resume_available(self, run)

    def _close_preprocessing_preview(self, *, restore_sample: bool = True) -> None:
        return training_preview.close_preprocessing_preview(
            self, restore_sample=restore_sample
        )

    def _on_training_progress_changed(self, fraction: float, payload: object) -> None:
        return training.on_training_progress_changed(self, fraction, payload)

    def _on_training_completed(self, result: TrainingRunResult) -> None:
        return training.on_training_completed(self, result)

    def _refresh_final_evaluation(self, candidate: TrainingRunResult) -> None:
        return evaluation.refresh_final_evaluation(self, candidate)

    def _request_final_evaluation(self, candidate: object) -> None:
        return evaluation.request_final_evaluation(self, candidate)

    @staticmethod
    def _final_evaluation_job(
        command: tuple[str, ...],
        frozen: FrozenFinalEvaluation,
        artifact_root: str,
        token,
        operation: MlProcessOperation,
    ) -> FinalEvaluationResult:
        return evaluation.final_evaluation_job(command, frozen, artifact_root, token, operation)

    def _open_evaluation_error_sample(self, sample_id: str) -> None:
        return evaluation.open_evaluation_error_sample(self, sample_id)

    def _create_correction_draft(self, request: object) -> None:
        return evaluation.create_correction_draft(self, request)

    def _sync_correction_navigation(self) -> None:
        return evaluation.sync_correction_navigation(self)

    def _navigate_correction(self, offset: int) -> None:
        return evaluation.navigate_correction(self, offset)

    def _request_prompt_segmentation(self) -> None:
        return prompt_segmentation.request_prompt_segmentation(self)

    def _publish_prompt_model_manifest(
        self,
        artifacts: ArtifactStore,
    ) -> tuple[str, str]:
        return prompt_segmentation.publish_prompt_model_manifest(self, artifacts)

    def _publish_prompt_segmentation_result(self, payload: object) -> None:
        return prompt_segmentation.publish_prompt_segmentation_result(self, payload)

    def _on_mask_propagation_instances_changed(
        self,
        _sample_id: str,
        _instances: object,
    ) -> None:
        return mask_propagation.on_mask_propagation_instances_changed(
            self, _sample_id, _instances
        )

    def _refresh_mask_propagation_context(self, *_args: object) -> None:
        return mask_propagation.refresh_mask_propagation_context(self, *_args)

    def _publish_mask_propagation_model_manifest(
        self,
        artifacts: ArtifactStore,
        provider_ref: str,
    ) -> tuple[str, str]:
        return mask_propagation.publish_mask_propagation_model_manifest(
            self, artifacts, provider_ref
        )

    def _request_mask_propagation(self) -> None:
        return mask_propagation.request_mask_propagation(self)

    def _cancel_mask_propagation(self) -> None:
        return mask_propagation.cancel_mask_propagation(self)

    @staticmethod
    def _sam2_mask_propagation_batch_job(
        command: Sequence[str],
        batch_spec: Mapping[str, object],
        token,
        progress: Callable[[int, int, int, str], object],
        operation: MlProcessOperation,
    ) -> dict[str, object]:
        return mask_propagation_jobs.sam2_mask_propagation_batch_job(
            command, batch_spec, token, progress, operation
        )

    @staticmethod
    def _publish_sam2_propagation_result(
        batch_spec: Mapping[str, object],
        payload: object,
        output_dir: Path,
        progress: Callable[[int, int, int, str], object],
        token,
    ) -> dict[str, object]:
        return mask_propagation_jobs.publish_sam2_propagation_result(
            batch_spec, payload, output_dir, progress, token
        )

    @staticmethod
    def _mask_propagation_batch_job(
        batch_spec: Mapping[str, object],
        token,
        progress: Callable[[int, int, int, str], object],
    ) -> dict[str, object]:
        return mask_propagation_jobs.mask_propagation_batch_job(
            batch_spec, token, progress
        )

    def _on_mask_propagation_progress(
        self,
        processed: int,
        total: int,
        proposal_count: int,
        message: str,
    ) -> None:
        return mask_propagation.on_mask_propagation_progress(
            self, processed, total, proposal_count, message
        )

    def _enter_mask_propagation_result(self, payload: object) -> None:
        return mask_propagation.enter_mask_propagation_result(self, payload)

    def _request_segmentation_proposals(self) -> None:
        return segmentation_proposal_jobs.request_segmentation_proposals(self)

    def _cancel_segmentation_proposals(self) -> None:
        return segmentation_proposal_jobs.cancel_segmentation_proposals(self)

    @staticmethod
    def _segmentation_proposal_batch_job(
        command: Sequence[str],
        batch_spec: Mapping[str, object],
        token,
        progress: Callable[[int, int, int], object],
        operation: MlProcessOperation,
    ) -> dict[str, object]:
        return segmentation_proposal_jobs.segmentation_proposal_batch_job(
            command, batch_spec, token, progress, operation
        )

    @staticmethod
    def _publish_segmentation_proposal_chunk(
        artifacts: ArtifactStore,
        *,
        batch_spec: Mapping[str, object],
        samples: Sequence[Mapping[str, object]],
        payload: Mapping[str, object],
        chunk_index: int,
    ) -> tuple[dict[str, object], ...]:
        return segmentation_proposal_jobs.publish_segmentation_proposal_chunk(
            artifacts,
            batch_spec=batch_spec,
            samples=samples,
            payload=payload,
            chunk_index=chunk_index,
        )

    def _on_segmentation_proposal_progress(
        self,
        processed: int,
        total: int,
        proposal_count: int,
    ) -> None:
        return segmentation_proposal_jobs.on_segmentation_proposal_progress(
            self, processed, total, proposal_count
        )

    def _enter_segmentation_proposals(self, payload: object) -> None:
        return segmentation_review.enter_segmentation_proposals(self, payload)

    def _render_segmentation_proposals(self) -> None:
        return segmentation_review.render_segmentation_proposals(self)

    def _refresh_segmentation_proposal_queue(self) -> None:
        return segmentation_review.refresh_segmentation_proposal_queue(self)

    def _on_segmentation_proposal_history_visibility_changed(
        self,
        _visible: bool,
    ) -> None:
        return segmentation_review.on_segmentation_proposal_history_visibility_changed(
            self, _visible
        )

    def _open_queued_segmentation_proposals(self, manifest_ref: str) -> None:
        return segmentation_review.open_queued_segmentation_proposals(
            self, manifest_ref
        )

    def _decide_segmentation_proposals(
        self,
        decision: SegmentationProposalDecisionKind,
    ) -> None:
        return segmentation_review.decide_segmentation_proposals(self, decision)

    def _correct_segmentation_proposal_decisions(self) -> None:
        return segmentation_review._correct_segmentation_proposal_decisions(self)

    def _accept_segmentation_proposal_masks(
        self,
        selected: tuple[dict[str, object], ...],
    ) -> int:
        return segmentation_review.accept_segmentation_proposal_masks(self, selected)

    def _remove_segmentation_proposal_masks(
        self,
        selected: tuple[dict[str, object], ...],
    ) -> int:
        return segmentation_review.remove_segmentation_proposal_masks(self, selected)

    def _refresh_segmentation_proposal_panel(self) -> None:
        return segmentation_review.refresh_segmentation_proposal_panel(self)

    def _clear_segmentation_proposals(
        self,
        *,
        reset_pending: bool = True,
    ) -> None:
        return segmentation_review.clear_segmentation_proposals(
            self, reset_pending=reset_pending
        )

    def _open_image_model_runtime(self, model: object) -> None:
        return inference.open_image_model_runtime(self, model)

    def _request_inference_preview(self, model: PromotedModel) -> None:
        return inference.request_inference_preview(self, model)

    @staticmethod
    def _inference_preview_job(command, spec, token, operation: MlProcessOperation) -> dict[str, object]:
        return inference.inference_preview_job(command, spec, token, operation)

    def _enter_inference_preview(self, payload: object) -> None:
        return inference.enter_inference_preview(self, payload)

    def _show_inference_result(self, index: int, *, open_image: bool) -> None:
        return inference.show_inference_result(self, index, open_image=open_image)

    def _show_previous_inference_result(self) -> None:
        return inference.show_previous_inference_result(self)

    def _show_next_inference_result(self) -> None:
        return inference.show_next_inference_result(self)

    def _rerender_inference_result(self, _threshold: float) -> None:
        return inference.rerender_inference_result(self, _threshold)

    def _close_inference_preview(self, *, restore_sample: bool = True) -> None:
        return inference.close_inference_preview(self, restore_sample=restore_sample)

    def _on_training_failed(self, message: str) -> None:
        return model_delivery.on_training_failed(self, message)

    def _on_training_cancelled(self) -> None:
        return model_delivery.on_training_cancelled(self)

    def _request_model_promotion(self, candidate: TrainingRunResult) -> None:
        return model_delivery.request_model_promotion(self, candidate)

    @staticmethod
    def _promotion_job(request: ModelPromotionRequest, token):
        return model_delivery.promotion_job(request, token)

    def _request_model_export(self, model: PromotedModel) -> None:
        return model_delivery.request_model_export(self, model)

    def _request_make_model_active(self, model: PromotedModel) -> None:
        return model_delivery.request_make_model_active(self, model)

    def _request_model_application_profile(self, model: PromotedModel) -> None:
        return model_delivery.request_model_application_profile(self, model)

    def _forget_model_application_dialog(
        self,
        model_id: str,
        dialog: ModelApplicationProfileDialog,
    ) -> None:
        return model_delivery.forget_model_application_dialog(self, model_id, dialog)

    def _save_model_application_profile(
        self,
        dialog: ModelApplicationProfileDialog,
        model: PromotedModel,
        edited_values: ModelApplicationProfileValues,
        authority: model_delivery.ModelApplicationAuthority,
    ) -> None:
        return model_delivery.save_model_application_profile(
            self, dialog, model, edited_values, authority
        )

    @staticmethod
    def _export_job(model, artifact_root, destination, token):
        return model_delivery.export_job(model, artifact_root, destination, token)

    def _request_project_snapshot(self) -> None:
        return model_delivery.request_project_snapshot(self)

    @staticmethod
    def _project_snapshot_job(project_path, scope_root, destination, token):
        return model_delivery.project_snapshot_job(
            project_path, scope_root, destination, token
        )

    def _set_model_job_busy(self, busy: bool) -> None:
        return model_delivery.set_model_job_busy(self, busy)

    @Slot(object)
    def _on_model_catalog_ready(self, result) -> None:
        model_delivery.apply_model_catalog(self, result)
        if result.stale or not self._model_catalog_refresh.matches(result.request):
            return
        signature = (
            tuple(sorted((task, model.model_id, model.manifest_digest, model.is_active)
                         for task, catalog in result.catalogs for model in catalog.models)),
            tuple(sorted((version.dataset_id, version.version_id, version.version_digest)
                         for version in result.dataset_versions)),
        )
        if result.activated_model_id or signature != self._project_map_model_signature:
            self._project_map_model_signature = signature
            self.project_map_lineage_changed.emit()

    def _refresh_promoted_models(
        self,
        *,
        preferred_model_id: str | None = None,
    ) -> None:
        return model_delivery.refresh_promoted_models(
            self, preferred_model_id=preferred_model_id
        )

    def _show_operation_failure(self, message: str) -> None:
        text = str(message or "Unknown Learning error")
        self.dataset_panel.status_label.setText(text)
        self._main_window.statusBar().showMessage(text, 8000)
        notifications.warning(
            self._main_window,
            QCoreApplication.translate(
                "LearningWorkspaceCoordinator",
                "Операция Learning не выполнена",
            ),
            text,
        )


__all__ = ["LearningWorkspaceCoordinator"]
