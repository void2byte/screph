"""Datasets.

The workspace argument owns state, widgets and QObject lifetime.
"""

from __future__ import annotations

from typing import TYPE_CHECKING
from uuid import uuid4

from PySide6.QtCore import QCoreApplication, QSignalBlocker
from PySide6.QtWidgets import QDialog, QInputDialog

from learning_data import (
    CLASSIFICATION_TASK_REF,
    DETECTION_TASK_REF,
    INSTANCE_SEGMENTATION_TASK_REF,
    ClassificationDraftStore,
    DetectionDraftStore,
    ImageClassDefinition,
    MediaSourceKind,
    SegmentationDraftStore,
    inspect_dataset_draft,
    verified_source_provenance_entry,
)
from screen_selector.selector.domain.selection_subject import SelectionSubjectKind

from ..dataset_wizard import DatasetSourceChoice, LearningDatasetWizard
from ..demo_dataset import install_flowers_demo
from ..model_application_dialog import ModelApplicationProfileDialog
from ..sample_preview_dialog import DatasetSamplePreviewDialog
from ..selector_import import CvResultDatasetRepresentation
from ..training_panel import ModelPromotionDialog

if TYPE_CHECKING:
    from ..coordinator import LearningWorkspaceCoordinator

import logging

logger = logging.getLogger("learning_workspace.coordinator")


def open_bundled_demo_dataset(workspace: LearningWorkspaceCoordinator) -> bool:
    try:
        if not workspace._prepare_bundled_demo_dataset():
            return False
        workspace.dataset_panel.status_label.setText(
            QCoreApplication.translate(
                "LearningWorkspaceCoordinator",
                "Учебный Flowers mini открыт как обычный редактируемый draft. Метки можно менять перед ручным или автоматическим обучением.",
            )
        )
        return True
    except Exception as error:
        logger.exception("Bundled Learning demo dataset could not be opened")
        workspace._show_operation_failure(str(error))
        return False


def prepare_bundled_demo_dataset(workspace: LearningWorkspaceCoordinator) -> bool:
    if workspace._training_data_locked():
        return False
    workspace.activate(open_canvas_sample=False)
    if workspace._scope_root is None or workspace._artifacts is None:
        raise RuntimeError("Learning workspace is unavailable")
    result = install_flowers_demo(
        workspace._scope_root,
        artifacts=workspace._artifacts,
    )
    workspace._refresh_dataset_choices(
        preferred_path=str(result.database_path),
        open_canvas_sample=True,
    )
    if workspace._current_database_path != str(result.database_path):
        raise RuntimeError("Flowers mini demo draft was not selected")
    message = QCoreApplication.translate(
        "LearningWorkspaceCoordinator",
        "Учебный Flowers mini: {samples} изображений, {classes} класса{created}.",
    ).format(
        samples=result.sample_count,
        classes=result.class_count,
        created=(
            QCoreApplication.translate(
                "LearningWorkspaceCoordinator",
                " · создана редактируемая копия",
            )
            if result.created
            else ""
        ),
    )
    workspace._main_window.statusBar().showMessage(message, 10000)
    return True


def start_demo_training_suite(workspace: LearningWorkspaceCoordinator) -> None:
    if workspace.demo_training_suite.is_running:
        return
    if not workspace._open_bundled_demo_dataset():
        return
    if not workspace.training_panel.runtime_dependencies_ready:
        workspace.training_panel.workspace_tabs.setCurrentWidget(
            workspace.training_panel.setup_scroll
        )
        message = QCoreApplication.translate(
            "LearningWorkspaceCoordinator",
            "Учебный датасет готов. Для запуска отдельно нужна среда обучения "
            "с PyTorch и TorchVision. Открыто специальное окно подготовки среды. "
            "После установки вернитесь сюда: повторно открывать датасет или "
            "нажимать F8 не нужно.",
        )
        workspace.training_panel.set_status_message(message)
        workspace._main_window.statusBar().showMessage(message, 15000)
        workspace._open_training_runtime_dependencies("ml.runtime")
        return
    workspace.demo_training_suite.start()


def on_demo_training_suite_running_changed(
    workspace: LearningWorkspaceCoordinator, running: bool
) -> None:
    workspace._sync_canvas_annotation_actions()


def on_demo_training_suite_status_changed(
    workspace: LearningWorkspaceCoordinator, message: str
) -> None:
    workspace.training_panel.set_status_message(str(message))
    workspace._main_window.statusBar().showMessage(str(message), 15000)


def create_dataset(
    workspace: LearningWorkspaceCoordinator,
    *,
    fixed_source: DatasetSourceChoice | None = None,
    defer_canvas_area_import: bool = False,
) -> bool:
    if workspace._training_data_locked():
        return False
    try:
        workspace._require_mode_action("dataset.create")
        open_canvas_sample = fixed_source is None
        if not workspace._active and fixed_source is None:
            workspace.activate(open_canvas_sample=open_canvas_sample)
        workspace._ensure_project_scope(open_canvas_sample=open_canvas_sample)
        capture = getattr(workspace._main_window, "screen_capture_widget", None)
        capture_frame_count = (
            int(capture.get_frame_count() or 0) if capture is not None else 0
        )
        capture_available = bool(
            capture is not None
            and capture_frame_count > 0
            and not bool(capture.is_recording())
        )
        wizard = LearningDatasetWizard(
            capture_available=capture_available,
            capture_frame_count=capture_frame_count,
            canvas_area_available=(
                fixed_source is DatasetSourceChoice.CANVAS_AREA
                or (
                    workspace._canvas_controller.image_source is not None
                    and workspace._canvas_controller.selection_subject.kind
                    in {
                        SelectionSubjectKind.ELEMENT,
                        SelectionSubjectKind.FEATURE,
                    }
                )
            ),
            fixed_source=fixed_source,
            program_mode=workspace._current_program_mode(),
            parent=workspace._main_window,
        )
        workspace._connect_voice_input_requests(wizard)
        mutation_context = workspace._dataset_mutation_context()
        if wizard.exec() != QDialog.DialogCode.Accepted:
            return False
        values = wizard.values()
        workspace._require_dataset_mutation("dataset.create", context=mutation_context)
        database, _, _, _ = create_empty_dataset(
            workspace,
            name=values.name,
            description=values.description,
            task_ref=values.task_ref,
            class_names=values.class_names,
            open_canvas_sample=False,
        )
        workspace._refresh_dataset_choices(
            preferred_path=database,
            open_canvas_sample=open_canvas_sample,
        )
        workspace.dataset_panel.status_label.setText(
            QCoreApplication.translate(
                "LearningWorkspaceCoordinator",
                "Датасет создан. Добавьте выбранные данные, затем начните разметку на Canvas.",
            )
        )
        if values.source is DatasetSourceChoice.CANVAS_AREA:
            if not defer_canvas_area_import:
                workspace._import_current_canvas_source()
        elif values.source is DatasetSourceChoice.FILES:
            workspace._choose_import_files()
        elif values.source is DatasetSourceChoice.FOLDER:
            workspace._choose_import_folder()
        elif values.source is DatasetSourceChoice.CAPTURE_TIMELINE:
            workspace._choose_capture_timeline_frames()
        elif isinstance(workspace._store, DetectionDraftStore):
            workspace._choose_detection_annotation_import()
        elif isinstance(workspace._store, SegmentationDraftStore):
            workspace._choose_segmentation_annotation_import()
        return True
    except Exception as error:
        logger.exception("Learning dataset creation failed")
        workspace._show_operation_failure(str(error))
        return False


def create_empty_dataset(
    workspace: LearningWorkspaceCoordinator,
    *,
    name: str,
    description: str = "",
    task_ref: str,
    class_names=(),
    open_canvas_sample: bool = False,
):
    """Create one empty draft through the canonical Learning store owners."""
    workspace._require_mode_action("dataset.create", task_ref=task_ref)
    if workspace._training_data_locked():
        raise ValueError("Training data is locked")
    if workspace._scope_root is None or workspace._artifacts is None:
        raise RuntimeError("Learning workspace is unavailable")
    store_type = {
        CLASSIFICATION_TASK_REF: ClassificationDraftStore,
        DETECTION_TASK_REF: DetectionDraftStore,
        INSTANCE_SEGMENTATION_TASK_REF: SegmentationDraftStore,
    }.get(task_ref)
    if store_type is None:
        raise ValueError(f"Unsupported image-learning task: {task_ref}")
    token = uuid4().hex
    database = workspace._scope_root / "datasets" / token / "draft.sqlite3"
    with store_type.create(
        database,
        draft_id=f"dataset:{token}",
        name=name,
        description=description,
    ) as store:
        if class_names:
            store.add_classes(
                tuple(
                    ImageClassDefinition(
                        class_id=f"class:{uuid4().hex}",
                        name=class_name,
                        color=_LEARNING_COLORS[index % len(_LEARNING_COLORS)],
                    )
                    for index, class_name in enumerate(class_names)
                ),
                expected_revision=store.revision,
            )
        classes = tuple(store.list_classes())
        result = (str(database.resolve(strict=True)), store.draft_id, store.revision, classes)
    if open_canvas_sample:
        workspace._refresh_dataset_choices(
            preferred_path=result[0], open_canvas_sample=True
        )
    return result[0], result[1], result[2], result[3]


def connect_voice_input_requests(
    workspace: LearningWorkspaceCoordinator,
    owner: LearningDatasetWizard | ModelPromotionDialog | ModelApplicationProfileDialog,
) -> None:
    """Bridge a Learning text surface to Selector's shared voice host."""

    owner.voice_input_requested.connect(
        workspace._main_window.ui_manager.start_text_dictation_for_editor
    )


def open_dataset(
    workspace: LearningWorkspaceCoordinator,
    database_path: str,
    *,
    open_canvas_sample: bool = True,
) -> None:
    if workspace._training_data_locked():
        return
    normalized = str(database_path or "").strip()
    if not normalized or normalized == workspace._current_database_path:
        return
    try:
        identity = inspect_dataset_draft(normalized)
        store_type = {
            CLASSIFICATION_TASK_REF: ClassificationDraftStore,
            DETECTION_TASK_REF: DetectionDraftStore,
            INSTANCE_SEGMENTATION_TASK_REF: SegmentationDraftStore,
        }.get(identity.task_ref)
        if store_type is None:
            raise ValueError(f"Unsupported image-learning task: {identity.task_ref}")
        store = store_type.open(normalized)
    except Exception as error:
        logger.exception("Learning dataset open failed: %s", normalized)
        workspace._sync_dataset_target()
        workspace._show_operation_failure(str(error))
        return
    workspace._close_store()
    workspace._store = store
    workspace._current_database_path = str(store.database_path)
    workspace._bind_store(store)
    for panel in (
        workspace.classification_panel,
        workspace.detection_panel,
        workspace.segmentation_panel,
    ):
        with QSignalBlocker(panel.dataset_combo):
            panel.dataset_combo.setCurrentIndex(
                panel.dataset_combo.findData(workspace._current_database_path)
            )
    if open_canvas_sample:
        workspace._open_latest_dataset_sample_if_available()


def bind_store(
    workspace: LearningWorkspaceCoordinator,
    store: (
        ClassificationDraftStore | DetectionDraftStore | SegmentationDraftStore | None
    ),
) -> None:
    if isinstance(store, DetectionDraftStore):
        workspace.segmentation_canvas.deactivate()
        workspace.segmentation_canvas.bind(None)
        workspace.segmentation_panel.bind(None, None)
        workspace.dataset_panel = workspace.detection_panel
        workspace.dataset_stack.setCurrentWidget(workspace.detection_panel)
        workspace.classification_panel.bind(None, None)
        workspace.detection_canvas.bind(store)
        workspace.detection_panel.bind(store, workspace._artifacts)
        workspace.training_panel.bind(store, workspace._artifacts)
        workspace._refresh_promoted_models()
        if workspace._active:
            workspace.detection_canvas.activate()
    elif isinstance(store, SegmentationDraftStore):
        workspace.detection_canvas.deactivate()
        workspace.detection_canvas.bind(None)
        workspace.detection_panel.bind(None, None)
        workspace.classification_panel.bind(None, None)
        workspace.dataset_panel = workspace.segmentation_panel
        workspace.dataset_stack.setCurrentWidget(workspace.segmentation_panel)
        workspace.segmentation_canvas.bind(store)
        workspace.segmentation_panel.bind(store, workspace._artifacts)
        workspace.training_panel.bind(store, workspace._artifacts)
        workspace._refresh_promoted_models()
        workspace._refresh_segmentation_proposal_queue()
        workspace._refresh_prompt_model_status()
        workspace._refresh_mask_propagation_provider_status()
        workspace._refresh_mask_propagation_context()
        if workspace._active:
            workspace.segmentation_canvas.activate()
    else:
        workspace.detection_canvas.deactivate()
        workspace.detection_canvas.bind(None)
        workspace.detection_panel.bind(None, None)
        workspace.segmentation_canvas.deactivate()
        workspace.segmentation_canvas.bind(None)
        workspace.segmentation_panel.bind(None, None)
        workspace.dataset_panel = workspace.classification_panel
        workspace.dataset_stack.setCurrentWidget(workspace.classification_panel)
        workspace.classification_panel.bind(store, workspace._artifacts)
        workspace.training_panel.bind(store, workspace._artifacts)
        workspace._refresh_promoted_models()
    if store is not None and workspace._artifacts is not None:
        workspace.canvas_adapter.bind(store, workspace._artifacts)
    workspace._register_history()
    workspace._sync_dataset_target()
    workspace._sync_canvas_annotation_actions()
    workspace._sync_correction_navigation()
    workspace._update_context_label()
    workspace.refresh_program_mode_context()


def close_store(workspace: LearningWorkspaceCoordinator) -> None:
    workspace._model_catalog_binding_generation += 1
    workspace._model_catalog_refresh.invalidate()
    workspace.training_panel.model_catalog_status.set_state("idle")
    if hasattr(workspace, "dataset_assistant"):
        workspace.dataset_assistant.invalidate()
    workspace._close_inference_preview(restore_sample=False)
    workspace._close_preprocessing_preview(restore_sample=False)
    workspace._clear_segmentation_proposals()
    workspace._unregister_history()
    workspace.detection_canvas.deactivate()
    workspace.detection_canvas.bind(None)
    workspace.segmentation_canvas.deactivate()
    workspace.segmentation_canvas.bind(None)
    workspace.classification_panel.bind(None, None)
    workspace.detection_panel.bind(None, None)
    workspace.segmentation_panel.bind(None, None)
    workspace.training_panel.bind(None, None)
    store = workspace._store
    workspace._store = None
    workspace._current_database_path = ""
    if store is not None:
        store.close()


def open_latest_dataset_sample_if_available(
    workspace: LearningWorkspaceCoordinator,
) -> None:
    if not workspace._active or workspace._store is None:
        return
    if workspace.canvas_adapter.current_sample_id:
        return
    latest = None
    latest_annotated = None
    after_ordinal = -1
    while True:
        page = workspace._store.list_samples(
            after_ordinal=after_ordinal,
            limit=200,
        )
        if not page:
            break
        for sample in page:
            if bool(getattr(sample.state, "excluded", False)):
                continue
            if not workspace._sample_is_preferred_for_automatic_canvas_open(sample):
                continue
            latest = sample
            state = sample.state
            disposition = getattr(state, "disposition", None)
            disposition_value = str(getattr(disposition, "value", disposition) or "")
            if getattr(state, "label_id", None) is not None or disposition_value in {
                "annotated",
                "empty",
            }:
                latest_annotated = sample
        after_ordinal = page[-1].ordinal
    sample = latest_annotated or latest
    if sample is None:
        return
    index = workspace.dataset_panel.model.ensure_sample_loaded(sample.sample_id)
    if index.isValid():
        workspace.dataset_panel.sample_view.setCurrentIndex(index)
        workspace.dataset_panel.sample_view.scrollTo(index)
    workspace._open_sample(sample.sample_id)


def verified_sample_source_provenance(
    workspace: LearningWorkspaceCoordinator, sample
) -> dict[str, object] | None:
    if sample.source_kind is not MediaSourceKind.SELECTOR:
        return {}
    artifacts = workspace._artifacts
    if artifacts is None:
        return None
    try:
        return verified_source_provenance_entry(
            artifacts,
            sample_id=sample.sample_id,
            source_kind=sample.source_kind,
            source_ref=sample.source_ref,
            width=sample.width,
            height=sample.height,
        )
    except Exception:
        return None


def sample_is_safe_for_learning_canvas(
    workspace: LearningWorkspaceCoordinator, sample
) -> bool:
    """Allow only sources whose immutable origin and geometry are valid."""

    return workspace._verified_sample_source_provenance(sample) is not None


def sample_is_preferred_for_automatic_canvas_open(
    workspace: LearningWorkspaceCoordinator, sample
) -> bool:
    """Keep automatic tab entry on a full image, never on a derived ROI output."""

    source = workspace._verified_sample_source_provenance(sample)
    if source is None:
        return False
    if sample.source_kind is not MediaSourceKind.SELECTOR:
        return True
    route = str(source.get("source_evidence_route") or "")
    if route == "canvas_source":
        return True
    return (
        route == "roi_result_to_dataset"
        and source.get("source_evidence_representation")
        == CvResultDatasetRepresentation.CANONICAL_SOURCE_WITH_MASK.value
    )


def open_sample(workspace: LearningWorkspaceCoordinator, sample_id: str) -> None:
    if not workspace._active:
        return
    store = workspace._store
    if store is None:
        return
    try:
        sample = store.get_sample(sample_id)
    except Exception as error:
        logger.exception("Learning sample lookup failed: %s", sample_id)
        workspace._show_operation_failure(str(error))
        return
    if not workspace._sample_is_safe_for_learning_canvas(sample):
        workspace.dataset_panel.status_label.setText(
            QCoreApplication.translate(
                "LearningWorkspaceCoordinator",
                "Образец исключён: его происхождение или геометрия не подтверждены. "
                "Исходное изображение Canvas оставлено без изменений.",
            )
        )
        return
    if (
        sample_id not in workspace._pending_segmentation_proposal_sample_ids
        and sample_id != workspace._segmentation_proposal_sample_id
    ):
        workspace._clear_segmentation_proposals(reset_pending=False)
    try:
        workspace.canvas_adapter.open_sample(sample_id)
        if isinstance(workspace._store, DetectionDraftStore):
            workspace.detection_canvas.open_sample(sample_id)
            workspace.detection_panel.sample_opened(sample_id)
            workspace._register_history()
        elif isinstance(workspace._store, SegmentationDraftStore):
            workspace.segmentation_canvas.open_sample(sample_id)
            workspace.segmentation_panel.sample_opened(sample_id)
            workspace._refresh_mask_propagation_context()
            workspace._register_history()
    except Exception as error:
        logger.exception("Learning sample open failed: %s", sample_id)
        workspace._show_operation_failure(str(error))


def preview_sample(workspace: LearningWorkspaceCoordinator, sample_id: str) -> None:
    store = workspace._store
    artifacts = workspace._artifacts
    if store is None or artifacts is None:
        return
    try:
        dialog = DatasetSamplePreviewDialog(
            store,
            artifacts,
            sample_id,
            parent=workspace._main_window,
        )
    except Exception as error:
        logger.exception("Learning sample preview failed: %s", sample_id)
        workspace._show_operation_failure(str(error))
        return
    workspace._sample_preview_dialogs.add(dialog)
    dialog.destroyed.connect(
        lambda *_args, dialog=dialog: workspace._sample_preview_dialogs.discard(dialog)
    )
    dialog.show()
    dialog.raise_()
    dialog.activateWindow()


def on_sample_opened(
    workspace: LearningWorkspaceCoordinator, _sample_id: str, _sample: object
) -> None:
    workspace._sync_correction_navigation()
    workspace._update_context_label()


def on_dataset_changed(workspace: LearningWorkspaceCoordinator) -> None:
    workspace._canvas_controller.frame_status.invalidate()
    workspace._sync_dataset_target()
    workspace.training_panel.refresh_readiness()
    workspace.refresh_program_mode_context()
    workspace._refresh_mask_propagation_context()
    workspace._sync_correction_navigation()
    workspace._update_context_label()


def add_class(workspace: LearningWorkspaceCoordinator) -> None:
    if workspace._store is None or not workspace._dataset_mutation_available():
        return
    store = workspace._store
    mutation_context = workspace._dataset_mutation_context()
    name, accepted = QInputDialog.getText(
        workspace._main_window,
        QCoreApplication.translate(
            "LearningWorkspaceCoordinator",
            "Новый класс",
        ),
        QCoreApplication.translate(
            "LearningWorkspaceCoordinator",
            "Название класса:",
        ),
    )
    name = str(name).strip()
    if not accepted or not name:
        return
    try:
        workspace._require_dataset_mutation(context=mutation_context)
        color = _LEARNING_COLORS[len(store.list_classes()) % len(_LEARNING_COLORS)]
        class_id = f"class:{uuid4().hex}"
        store.add_classes(
            (
                ImageClassDefinition(
                    class_id=class_id,
                    name=name,
                    color=color,
                ),
            ),
            expected_revision=store.revision,
        )
        workspace.dataset_panel.refresh_after_import()
        workspace.training_panel.refresh_readiness()
        workspace._set_handoff_class(class_id)
    except Exception as error:
        logger.exception("Learning class creation failed")
        workspace._show_operation_failure(str(error))


_LEARNING_COLORS = (
    "#2563eb",
    "#dc2626",
    "#16a34a",
    "#9333ea",
    "#ea580c",
    "#0891b2",
    "#c026d3",
    "#4f46e5",
)
