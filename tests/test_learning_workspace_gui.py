from __future__ import annotations

from training_execution_fixtures import admit_execution, completion_permit

from ui_common import notifications

from dataclasses import replace
import hashlib
import json
from pathlib import Path
import sqlite3
import sys
from threading import Thread
from types import SimpleNamespace

import numpy as np
import pytest
from PySide6.QtCore import (
    QItemSelectionModel,
    QObject,
    QPoint,
    QPointF,
    QThread,
    QTimer,
    Qt,
    Signal,
)
from PySide6.QtGui import QAction, QColor, QCursor, QImage
from PySide6.QtWidgets import (
    QApplication,
    QCheckBox,
    QDialog,
    QDialogButtonBox,
    QDockWidget,
    QFileDialog,
    QInputDialog,
    QLabel,
    QLineEdit,
    QMainWindow,
    QMessageBox,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QSplitter,
    QTableWidget,
    QTabWidget,
    QWidget,
)

from learning_data import (
    BinaryInstanceMask,
    ClassificationDraftStore,
    ClassificationVersionRequest,
    DetectionDraftStore,
    SegmentationDraftStore,
    MediaSourceKind,
    ImageClassDefinition,
    ImageSampleImport,
    NewDetectionObject,
    NewSegmentationInstance,
    SegmentationProposalDecisionKind,
    SegmentationSourceKind,
    binary_mask_to_coco_rle,
    encode_instance_mask_transport,
    encode_source_evidence_link,
    freeze_classification_version,
    list_segmentation_proposal_sets,
)
from learning_workspace.classification_panel import ClassificationDatasetPanel
from learning_workspace.capture_import_dialog import CaptureImportSelection
from learning_workspace.capture_import import CAPTURE_DATASET_IMPORT_FORMAT
from learning_workspace.coordinator import LearningWorkspaceCoordinator
from learning_workspace.detection_panel import DetectionDatasetPanel
from learning_workspace.display_mode import LearningDisplayMode
from learning_workspace.dataset_wizard import (
    DatasetSourceChoice,
    LearningDatasetWizardResult,
)
from learning_workspace.inference_canvas import (
    INFERENCE_OVERLAY_ID,
    SEGMENTATION_PROPOSAL_OVERLAY_ID,
)
from learning_workspace.model_application_dialog import (
    ModelApplicationProfileDialog,
)
from learning_workspace.segmentation_canvas import PROMPT_POSITIVE_TOOL
from learning_workspace.segmentation_panel import SegmentationDatasetPanel
from learning_workspace.training_panel import ImageTrainingPanel, ModelPromotionDialog
from learning_workspace.training_environment_dialog import (
    TrainingEnvironmentDialog,
    source_tree_ml_runtime_pack_path,
)
from learning_workspace.training_controller import (
    ImageTrainingController,
    InterruptedTrainingRun,
    TrainingEnvironmentProbeResult,
    TrainingRunSummary,
)
from project_core import ArtifactStore, FrozenProjectSnapshotBundle
from runtime.qt_jobs import JobCancelled, JobRequest, JobResult, JobStatus
from learning_workspace.ml_process_jobs import MlProcessOperation
from runtime.dependencies.state_store import (
    RuntimeDependencyComponentState,
    RuntimeDependencySnapshot,
)
from runtime.dependencies.installer import RuntimeDependencyInstallResult
from screen_selector.selector.domain.selection_subject import SelectionSubjectKind
from screen_selector.capture.application.temporal_source_service import (
    CaptureTemporalSourceService,
)
from screen_selector.capture.domain.temporal_identity import TimelineMappingService
from screen_selector.selector.application.canvas.interaction.document_interaction import (CanvasDocumentPointerEvent, CanvasPointerPhase)
from screen_selector.selector.domain.models import ScreenElement
from screen_selector.selector.domain.geometry import GeometryV1
from screen_selector.selector.domain.image_coordinates import CanvasImageContext
from screen_selector.selector.domain.image_source import CanvasImageSource
from training_experiments import (
    FinalEvaluationResult,
    PromotedModel,
    RunMetricComparison,
    TrainingRunComparison,
)
from training_experiments.candidate_runtime import CANDIDATE_FORMAT
from training_experiments.model_application import (
    ModelApplicationProfile,
    ModelApplicationProfileValues,
)
from training_experiments.result_publication import TrainingRunResult
from training_experiments.prompt_segmentation import (
    MOBILE_SAM_ASSET,
    PROMPT_SEGMENTATION_RESULT_FORMAT,
)
from training_experiments.mask_propagation import (
    MASK_PROPAGATION_MODEL_ID,
    MASK_PROPAGATION_PROVIDER_REF,
    MaskPropagationStepResult,
)
from training_experiments.run_control import WindowsProcessBirth, ProcessIdentity, RunControlStore
from training_experiments.torchvision_weights import (
    CLASSIFICATION_TASK_REF,
    TorchVisionWeightAsset,
    weight_checkpoint_path,
)
from visual_authoring import GeometryBounds
from ui_common.voice_input import VoiceInputRow

_APP = QApplication.instance() or QApplication([])


@pytest.fixture(autouse=True)
def _reject_unexpected_modal_messages(monkeypatch):
    """Fail at the cause instead of waiting for a person to close a dialog."""

    def reject_message(_parent, title, text, *_args, **_kwargs):
        pytest.fail(f"Unexpected modal message: {title}: {text}")

    for method in ("warning", "critical", "information", "question"):
        monkeypatch.setattr(QMessageBox, method, staticmethod(reject_message))
    for method in ("warning", "critical", "information"):
        monkeypatch.setattr(notifications, method, reject_message)


class _VoiceInputOwnerStub(QObject):
    voice_input_requested = Signal(object)


def _mark_training_environment_ready(
    panel: ImageTrainingPanel,
    *,
    cuda_available: bool = False,
    weights_status: str = "valid",
) -> None:
    panel.set_runtime_dependency_status(
        "valid",
        "ML dependencies installed",
        repair_available=True,
    )
    panel.set_environment_probe_busy("test-probe", panel.training_task_ref, panel.training_architecture)
    assert panel.set_environment_probe_result(
        TrainingEnvironmentProbeResult(
            request_id="test-probe",
            task_ref=panel.training_task_ref,
            architecture=panel.training_architecture,
            backend_ref="backend:torchvision",
            backend_version="0.21.0",
            python_version="3.12.10",
            torch_version="2.6.0",
            torchvision_version="0.21.0",
            cuda_available=cuda_available,
            cuda_device_name="Test CUDA" if cuda_available else None,
            pretrained_weights_status=weights_status,
            pretrained_weights_filename="weights-test.pth",
            pretrained_weights_digest=(
                "sha256:" + "a" * 64 if weights_status == "valid" else None
            ),
        )
    )


def _missing_ml_runtime_snapshot() -> RuntimeDependencySnapshot:
    return RuntimeDependencySnapshot(
        components=(
            RuntimeDependencyComponentState(
                id="ml.runtime",
                title="ML dependencies",
                group="ml",
                feature_gate="ml_analysis",
                selected_source="local",
                effective_source="local",
                status="missing",
                local_status="missing",
                global_status="missing",
                local_path=(
                    r"C:\ScrephData\deps\venvs\ml-py312\Scripts\python.exe"
                ),
                estimated_local_size_mb=6500,
                enabled=True,
            ),
        )
    )


class _CanvasController(QObject):
    selection_subject_changed = Signal(object)
    selection_set_changed = Signal(object)
    elements_changed_signal = Signal()
    features_changed_signal = Signal()
    edges_changed_signal = Signal()
    project_data_loaded = Signal()
    document_tool_handler_changed = Signal(object)
    document_gesture_started = Signal(object)

    def __init__(self) -> None:
        super().__init__()
        self.image_source = None
        self.current_project_file_path = None
        self.document_tool_handler = None
        self.projection_hub = _ProjectionHub()
        self.frame_status = SimpleNamespace(
            bind_receipts=lambda receipts: setattr(self, "dataset_receipts", receipts),
            invalidate=lambda: None,
        )

    def set_image_source(self, source) -> None:
        self.image_source = source

    def set_base_image(self, pixmap) -> None:
        assert pixmap is None
        self.image_source = None

    def set_document_tool_handler(self, handler) -> None:
        previous = self.document_tool_handler
        if previous is handler:
            return
        if previous is not None:
            previous.cancel_canvas_interaction("document_tool_changed")
        self.document_tool_handler = handler
        self.document_tool_handler_changed.emit(handler)


class _ProjectionHub:
    source_revision = 0
    context_revision = 0

    def __init__(self) -> None:
        self.published = {}

    def register_overlay_definition(self, _definition) -> None:
        pass

    def publish_named_overlay(self, overlay_id, payload, **_kwargs) -> bool:
        self.published[overlay_id] = payload
        return True


class _CanvasView:
    def register_view_aid(self, _definition, *, initial_payload) -> None:
        assert initial_payload == {}


class _CanvasPane:
    canvas_view = _CanvasView()


class _CanvasWorkspace(QWidget):
    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self._pane = _CanvasPane()

    def panes(self):
        return (self._pane,)

    def register_pane_initializer(self, _owner, initializer) -> None:
        initializer(self._pane)


class _ToolsPanelStub(QObject):
    mode_changed = Signal(str)

    def set_current_mode_display(self, _text: str) -> None:
        pass


def _succeeded_job(captured) -> JobResult:
    """The receipt that the job controller hands over for a captured start."""
    return JobResult(
        request=JobRequest(
            job_id="job:test",
            operation=captured["operation"],
            generation=1,
            context_revision=str(captured["context_revision"] or ""),
            created_monotonic=0.0,
            deadline_monotonic=None,
        ),
        status=JobStatus.SUCCEEDED,
        value=captured["result"],
    )


def _main_window() -> QMainWindow:
    window = QMainWindow()
    window.program_mode_transition_service = SimpleNamespace(publish_current_state=lambda: SimpleNamespace(effective_mode="general"))
    window.ui_manager = SimpleNamespace(
        start_text_dictation_for_editor=lambda _editor: True
    )
    window.canvas_workspace = _CanvasWorkspace(window)
    window.canvas_controller = _CanvasController()
    window.setCentralWidget(window.canvas_workspace)
    window._selector_view_menu = window.menuBar().addMenu("View")
    for name, area in (
        ("tools_dock", Qt.DockWidgetArea.LeftDockWidgetArea),
        ("info_dock", Qt.DockWidgetArea.RightDockWidgetArea),
        ("capture_dock", Qt.DockWidgetArea.BottomDockWidgetArea),
    ):
        dock = QDockWidget(name, window)
        dock.setObjectName(name)
        dock.setWidget(QWidget(dock))
        window.addDockWidget(area, dock)
        setattr(window, name, dock)
    window.capture_tabs = QTabWidget(window.capture_dock)
    window.capture_tabs.addTab(QWidget(window.capture_tabs), "Захват")
    window.capture_dock.setWidget(window.capture_tabs)
    return window


def test_learning_mode_projection_preserves_draft_parameters_and_blocks_new_task(qtbot, tmp_path):
    from learning_workspace.workflows.datasets import create_empty_dataset
    window = _main_window()
    qtbot.addWidget(window)
    coordinator = LearningWorkspaceCoordinator(window, workspace_root=tmp_path)
    coordinator.activate()
    try:
        database, _, _, _ = create_empty_dataset(
            coordinator, name="Mode-neutral draft", task_ref="classification.single_label.v1",
            class_names=("Cat",),
        )
        coordinator._open_dataset(database, open_canvas_sample=False)
        store = coordinator.current_store
        panel = coordinator.training_panel
        panel.epochs_spin.setValue(9)
        panel.model_selector.select_architecture("resnet18")
        draft_identity = (store.draft_id, store.revision)
        coordinator.refresh_program_mode_context(program_mode="uav", projection_revision=9)
        assert panel.training_architecture == "resnet18"
        assert panel.epochs_spin.value() == 9
        assert (store.draft_id, store.revision) == draft_identity
        assert not panel.start_button.isEnabled()
        assert "mission_classification_contract_missing" in panel.readiness_label.text()
        assert not coordinator.classification_panel.add_class_button.isEnabled()
        assert coordinator.classification_panel.sample_view.isEnabled()
        assert not coordinator.demo_dataset_action.isEnabled()
        coordinator.refresh_program_mode_context(program_mode="general", projection_revision=10)
        assert panel.training_architecture == "resnet18"
        assert panel.epochs_spin.value() == 9
        assert coordinator.classification_panel.add_class_button.isEnabled()
        assert coordinator.demo_dataset_action.isEnabled()
        assert "general_learning_demo_only" not in coordinator.demo_dataset_action.toolTip()
        coordinator.detection_canvas._draft = object()
        assert coordinator.program_mode_transition_blocker() == "learning_annotation_gesture_active"
        coordinator.detection_canvas._draft = None
    finally:
        coordinator.detection_canvas._draft = None
        coordinator.shutdown()


def test_learning_actions_remain_projected_after_tab_activation_and_each_task_bind(qtbot, tmp_path, monkeypatch):
    from dataclasses import replace
    from PySide6.QtTest import QTest
    from learning_workspace.workflows.datasets import create_empty_dataset

    # This regression inspects real widgets and owner state without probing ML.
    monkeypatch.setattr(LearningWorkspaceCoordinator, "_request_training_environment_probe", lambda *args, **kwargs: None)
    window = _main_window()
    qtbot.addWidget(window)
    coordinator = LearningWorkspaceCoordinator(window, workspace_root=tmp_path)
    coordinator.activate(open_canvas_sample=False)
    databases = {}
    tasks = ("classification.single_label.v1", "detection.axis_aligned_boxes.v1", "segmentation.instance_masks.v1")
    for task in tasks:
        databases[task], _, _, _ = create_empty_dataset(coordinator, name=task, task_ref=task, class_names=("Object",))
    coordinator._refresh_dataset_choices(preferred_path=databases[tasks[0]], open_canvas_sample=False)
    snapshot = _missing_ml_runtime_snapshot()
    coordinator._on_runtime_dependency_snapshot(snapshot)
    window.resize(1600, 1000)
    window.show()
    qtbot.waitExposed(window)

    def assert_actions(mode, task):
        task_allowed = not (mode == "uav" and task == tasks[0])
        assert coordinator.new_dataset_action.isEnabled()
        assert coordinator.demo_dataset_action.isEnabled() == (mode == "general")
        # Qt makes hidden QActions unavailable; SIMPLE intentionally hides F8
        # and toolbar imports while retaining their visible menu counterparts.
        assert coordinator.demo_training_suite_action.isEnabled() == (mode == "general" and coordinator.demo_training_suite_action.isVisible())
        for action in (coordinator.import_files_action, coordinator.import_folder_action,
                       coordinator.capture_import_action, coordinator.add_data_files_menu_action,
                       coordinator.add_data_folder_menu_action, coordinator.add_data_capture_menu_action):
            assert action.isEnabled() == (task_allowed and action.isVisible())
        assert not coordinator.selector_import_action.isEnabled()
        assert not coordinator.add_data_canvas_menu_action.isEnabled()
        assert coordinator.training_environment_menu_action.isEnabled() == task_allowed
        if task == tasks[0]:
            assert coordinator.classification_panel.add_class_button.isEnabled() == task_allowed

    try:
        learning_index = window.capture_tabs.indexOf(coordinator.learning_page)
        for mode in ("general", "gui_automation", "industrial", "uav", "general"):
            coordinator.refresh_program_mode_context(program_mode=mode)
            for task, database in databases.items():
                combo = coordinator.dataset_panel.dataset_combo
                combo.setCurrentIndex(combo.findData(database))
                qtbot.waitUntil(lambda: coordinator.training_panel.training_task_ref == task)
                assert_actions(mode, task)
                QTest.mouseClick(window.capture_tabs.tabBar(), Qt.MouseButton.LeftButton,
                                 pos=window.capture_tabs.tabBar().tabRect(0).center())
                assert not coordinator.active
                QTest.mouseClick(window.capture_tabs.tabBar(), Qt.MouseButton.LeftButton,
                                 pos=window.capture_tabs.tabBar().tabRect(learning_index).center())
                assert coordinator.active
                assert_actions(mode, task)
                for display_mode in (LearningDisplayMode.ADVANCED, LearningDisplayMode.SIMPLE):
                    coordinator.display_mode_combo.setCurrentIndex(coordinator.display_mode_combo.findData(display_mode.value))
                    assert_actions(mode, task)
                coordinator._sync_canvas_annotation_actions()
                assert_actions(mode, task)
                coordinator._on_runtime_dependency_snapshot(replace(snapshot, components=(replace(snapshot.components[0], status="valid"),)))
                assert not coordinator.training_environment_menu_action.isEnabled()
                assert coordinator.demo_dataset_action.isEnabled() == (mode == "general")
                coordinator._on_runtime_dependency_snapshot(snapshot)
                assert_actions(mode, task)
        monkeypatch.setattr(coordinator, "_training_data_locked", lambda: True)
        coordinator._sync_canvas_annotation_actions()
        for action in (coordinator.new_dataset_action, coordinator.demo_dataset_action,
                       coordinator.demo_training_suite_action, coordinator.import_files_action,
                       coordinator.training_environment_menu_action):
            assert not action.isEnabled()
    finally:
        coordinator.shutdown()


def _image_sample(
    tmp_path: Path,
    artifacts: ArtifactStore,
    *,
    index: int,
    label_id: str | None = None,
    source_kind: MediaSourceKind = MediaSourceKind.FILE,
    source_ref: str | None = None,
) -> ImageSampleImport:
    source = tmp_path / f"source-{index}.png"
    image = QImage(12, 8, QImage.Format.Format_RGB32)
    image.fill(QColor("#336699" if index % 2 else "#993366"))
    image.setPixelColor(0, 0, QColor.fromRgb(index, index * 2, index * 3))
    assert image.save(str(source), "PNG")
    record = artifacts.write_file(
        f"datasets/test/media/{index}.png",
        source.resolve(strict=True),
        media_type="image/png",
        file_ext="png",
        producer="test.learning_workspace",
    )
    return ImageSampleImport(
        sample_id=f"sample:{index}",
        artifact=record,
        width=12,
        height=8,
        original_name=source.name,
        source_kind=source_kind,
        source_ref=source_ref or f"file:test:{index}",
        initial_class_id=label_id,
    )


def _derived_roi_sample(
    tmp_path: Path,
    artifacts: ArtifactStore,
    *,
    index: int,
    label_id: str | None = None,
) -> ImageSampleImport:
    entry_id = f"entry:derived-{index}"
    split_group_id = f"source:scene-{index}"
    evidence = artifacts.write_json(
        f"datasets/test/imports/selector/derived-{index}/manifest.json",
        {
            "format": "screph.selector-dataset-import.v1",
            "entry": {
                "entry_id": entry_id,
                "split_group_id": split_group_id,
                "width": 12,
                "height": 8,
            },
            "provenance": {
                "route": "roi_result_to_dataset",
                "representation": "derived_output",
            },
        },
        producer="test.learning_workspace",
    )
    return _image_sample(
        tmp_path,
        artifacts,
        index=index,
        label_id=label_id,
        source_kind=MediaSourceKind.SELECTOR,
        source_ref=encode_source_evidence_link(
            evidence.artifact_ref,
            evidence.content_sha256,
            entry_id,
            split_group_id,
        ),
    )


def test_learning_workspace_keeps_the_one_central_canvas(qtbot, tmp_path: Path) -> None:
    window = _main_window()
    qtbot.addWidget(window)
    window.show()
    coordinator = LearningWorkspaceCoordinator(window, workspace_root=tmp_path)
    central = window.centralWidget()

    coordinator.activate()

    assert window.centralWidget() is central is window.canvas_workspace
    assert window.canvas_controller.document_tool_handler is None
    assert window.capture_dock.isVisible()
    assert window.capture_tabs.currentWidget() is coordinator.learning_page
    assert window.capture_tabs.tabText(
        window.capture_tabs.indexOf(coordinator.learning_page)
    ) == "Датасеты и обучение"
    assert isinstance(coordinator.learning_splitter, QSplitter)
    assert coordinator.learning_splitter.widget(0).isAncestorOf(coordinator.dataset_scroll)
    assert coordinator.learning_splitter.widget(1).isAncestorOf(coordinator.training_panel)
    assert isinstance(coordinator.dataset_scroll, QScrollArea)
    assert coordinator.dataset_scroll.minimumWidth() > max(
        coordinator.classification_panel.minimumWidth(),
        coordinator.detection_panel.minimumWidth(),
        coordinator.segmentation_panel.minimumWidth(),
    )
    assert coordinator.training_panel.minimumWidth() >= 400
    assert coordinator.training_panel.workspace_tabs.count() == 3
    for scroll in (
        coordinator.training_panel.setup_scroll,
        coordinator.training_panel.results_scroll,
        coordinator.training_panel.model_scroll,
    ):
        assert scroll.horizontalScrollBarPolicy() == (
            Qt.ScrollBarPolicy.ScrollBarAlwaysOff
        )
    assert (
        coordinator.segmentation_panel.findChild(
            QScrollArea,
            "learningSegmentationPanelScroll",
        )
        is None
    )
    assert window.findChild(QDockWidget, "learning_dataset_dock") is None
    assert window.findChild(QDockWidget, "learning_training_dock") is None

    classification = coordinator.classification_panel
    assert coordinator.dataset_stack.currentWidget() is classification
    assert coordinator.dataset_stack.sizeHint().height() == (
        classification.sizeHint().height()
    )
    assert classification.summary_label.height() <= (
        classification.summary_label.sizeHint().height()
    )

    coordinator.deactivate()

    assert window.centralWidget() is central
    assert window.canvas_controller.document_tool_handler is None
    coordinator.shutdown()


def test_learning_first_visit_allocates_space_without_resetting_user_resize(
    qtbot, tmp_path: Path,
) -> None:
    window = _main_window()
    qtbot.addWidget(window)
    window.resize(1200, 900)
    # The real shell deliberately ignores the height hints of Capture tabs.
    window.capture_tabs.setSizePolicy(
        QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Ignored
    )
    window.show()
    coordinator = LearningWorkspaceCoordinator(window, workspace_root=tmp_path)
    window.resizeDocks([window.capture_dock], [180], Qt.Orientation.Vertical)
    QApplication.processEvents()
    original_height = window.capture_dock.height()
    coordinator.activate(open_canvas_sample=False)
    qtbot.waitUntil(lambda: window.capture_dock.height() > original_height)
    assert window.centralWidget() is window.canvas_workspace
    assert coordinator.training_panel.setup_scroll.viewport().height() >= 240

    window.resizeDocks([window.capture_dock], [250], Qt.Orientation.Vertical)
    QApplication.processEvents()
    user_height = window.capture_dock.height()
    window.capture_tabs.setCurrentIndex(0)
    coordinator.activate(open_canvas_sample=False)
    QApplication.processEvents()
    assert window.capture_dock.height() == user_height
    coordinator.shutdown()


@pytest.mark.parametrize("mode", (LearningDisplayMode.SIMPLE, LearningDisplayMode.ADVANCED))
def test_training_run_controls_remain_reachable_across_pages(qtbot, mode) -> None:
    panel = ImageTrainingPanel()
    qtbot.addWidget(panel)
    panel.set_display_mode(mode)
    panel.resize(panel.minimumWidth(), 600)
    panel.show()
    panel.set_running(True)
    panel.set_progress(0.4, "Эпоха 2 из 5")
    cancelled = []
    panel.cancel_requested.connect(lambda: cancelled.append(True))
    for scroll in (panel.setup_scroll, panel.results_scroll, panel.model_scroll):
        panel.workspace_tabs.setCurrentWidget(scroll)
        QApplication.processEvents()
        scroll.verticalScrollBar().setValue(scroll.verticalScrollBar().maximum())
        QApplication.processEvents()
        assert panel.progress_bar.isVisible()
        assert panel.progress_bar.value() == 400
        assert panel.cancel_button.isVisible()
        assert panel.cancel_button.isEnabled()
        assert not panel.start_button.isVisible()
        button_rect = panel.cancel_button.rect().translated(
            panel.cancel_button.mapTo(panel, QPoint(0, 0))
        )
        assert panel.rect().contains(button_rect)
        assert button_rect.top() > panel.workspace_tabs.geometry().bottom()
        qtbot.mouseClick(panel.cancel_button, Qt.MouseButton.LeftButton)
    assert len(cancelled) == 3

    panel.show_failure("Тестовая ошибка")
    assert panel.phase_label.isVisible()
    assert "Тестовая ошибка" in panel.phase_label.text()
    assert not panel.cancel_button.isVisible()
    assert not panel.progress_bar.isVisible()
    panel.set_status_message("")
    assert panel.run_status_widget.isHidden()
    panel.workspace_tabs.setCurrentWidget(panel.setup_scroll)
    assert panel.start_button.isVisible() == (mode is LearningDisplayMode.ADVANCED)


def test_learning_display_modes_reveal_only_the_relevant_controls(
    qtbot,
    tmp_path: Path,
) -> None:
    window = _main_window()
    qtbot.addWidget(window)
    window.show()
    coordinator = LearningWorkspaceCoordinator(window, workspace_root=tmp_path)
    coordinator.activate(open_canvas_sample=False)
    panel = coordinator.training_panel

    assert coordinator.display_mode is LearningDisplayMode.SIMPLE
    assert coordinator.display_mode_combo.currentData() == "simple"
    assert coordinator.add_data_toolbar_action.isVisible()
    assert coordinator.import_files_action.isVisible() is False
    assert not panel.simple_settings_group.isHidden()
    assert panel.advanced_settings_group.isHidden()
    assert not panel.results_empty_widget.isHidden()
    assert panel.history_group.isHidden()
    assert not panel.model_empty_widget.isHidden()
    assert panel.candidate_group.isHidden()
    assert coordinator.classification_panel.import_files_button.isHidden()

    coordinator.display_mode_combo.setCurrentIndex(
        coordinator.display_mode_combo.findData("advanced")
    )

    assert coordinator.display_mode is LearningDisplayMode.ADVANCED
    assert not coordinator.add_data_toolbar_action.isVisible()
    assert coordinator.import_files_action.isVisible()
    assert panel.simple_settings_group.isHidden()
    assert not panel.advanced_settings_group.isHidden()
    assert not panel.execution_group.isHidden()
    assert panel.results_empty_widget.isHidden()
    assert not panel.history_group.isHidden()
    assert panel.model_empty_widget.isHidden()
    assert not panel.candidate_group.isHidden()
    assert not coordinator.classification_panel.import_files_button.isHidden()

    coordinator.shutdown()


def test_simple_training_presets_drive_the_same_launch_controls(qtbot) -> None:
    panel = ImageTrainingPanel()
    qtbot.addWidget(panel)

    assert panel.display_mode is LearningDisplayMode.SIMPLE
    assert panel.simple_preset_combo.currentData() == "balanced"
    assert panel.simple_preset_combo.accessibleName() == "Набор параметров обучения"
    assert panel.launch_summary_group.title() == "Конфигурация обучения"
    assert panel.epochs_spin.value() == 10
    assert panel.augmentation_checkbox.isChecked()

    panel.simple_preset_combo.setCurrentIndex(
        panel.simple_preset_combo.findData("quick")
    )

    assert panel.epochs_spin.value() == 2
    assert not panel.augmentation_checkbox.isChecked()
    assert "2 эпох" in panel.simple_launch_summary_label.text()

    panel.set_display_mode(LearningDisplayMode.ADVANCED)
    panel.epochs_spin.setValue(7)

    assert panel.simple_preset_combo.currentData() == "custom"
    assert "Эпох: 7" in panel.launch_summary_label.text()


def test_simple_mode_skips_final_evaluation_and_offers_promotion(
    qtbot,
    monkeypatch,
) -> None:
    panel = ImageTrainingPanel()
    qtbot.addWidget(panel)
    candidate = SimpleNamespace(
        run_id="run:simple-promotion",
        version_diff_summary=(),
    )
    promotion_requests: list[object] = []
    final_evaluation_requests: list[object] = []
    panel.promotion_requested.connect(promotion_requests.append)
    panel.final_evaluation_requested.connect(final_evaluation_requests.append)
    panel.set_candidate(candidate)
    monkeypatch.setattr(
        panel,
        "_completed_training_matches_current_inputs",
        lambda: True,
    )
    panel.set_final_evaluation_readiness(
        available=True,
        message="Locked test отделён: 2 изображения.",
    )

    assert panel.display_mode is LearningDisplayMode.SIMPLE
    assert panel.final_evaluation_group.isHidden()
    assert panel.next_step_title_label.text() == "Обучение завершено"
    assert panel.next_step_button.text() == "Выпустить модель…"
    panel.next_step_button.click()

    assert promotion_requests == [candidate]
    assert final_evaluation_requests == []

    panel.set_display_mode(LearningDisplayMode.ADVANCED)

    assert not panel.final_evaluation_group.isHidden()
    assert panel.next_step_title_label.text() == (
        "Кандидат готов к финальной проверке"
    )
    assert panel.next_step_button.text() == "Выполнить финальную проверку"
    panel.next_step_button.click()

    assert final_evaluation_requests == [candidate]


def test_learning_display_mode_is_restored_and_persisted(qtbot, tmp_path: Path) -> None:
    class Settings:
        def __init__(self) -> None:
            self.values = {"learning.workspace.display_mode": "advanced"}

        def get_setting(self, key, default=None, *, expected_type=None):
            value = self.values.get(key, default)
            assert expected_type is None or isinstance(value, expected_type)
            return value

        def set_setting(self, key, value) -> bool:
            self.values[key] = value
            return True

    window = _main_window()
    window.settings_manager = Settings()
    qtbot.addWidget(window)
    coordinator = LearningWorkspaceCoordinator(window, workspace_root=tmp_path)

    assert coordinator.display_mode is LearningDisplayMode.ADVANCED
    coordinator.display_mode_combo.setCurrentIndex(
        coordinator.display_mode_combo.findData("simple")
    )

    assert coordinator.display_mode is LearningDisplayMode.SIMPLE
    assert window.settings_manager.values["learning.workspace.display_mode"] == "simple"
    coordinator.shutdown()


def test_learning_discovery_warns_once_for_legacy_draft_without_traceback(
    qtbot,
    tmp_path: Path,
    caplog,
) -> None:
    database = tmp_path / "datasets" / "legacy" / "draft.sqlite3"
    database.parent.mkdir(parents=True)
    ClassificationDraftStore.create(
        database,
        draft_id="dataset:legacy-classification",
        name="Старый датасет",
    ).close()
    with sqlite3.connect(database) as connection:
        connection.execute("ALTER TABLE draft DROP COLUMN description")
        connection.execute("PRAGMA user_version = 3")

    window = _main_window()
    qtbot.addWidget(window)
    window.show()
    coordinator = LearningWorkspaceCoordinator(window, workspace_root=tmp_path)

    with caplog.at_level("WARNING", logger="learning_workspace.coordinator"):
        coordinator.activate(open_canvas_sample=False)
        coordinator._refresh_dataset_choices(open_canvas_sample=False)
        coordinator._refresh_dataset_choices(open_canvas_sample=False)

    warnings = [
        record
        for record in caplog.records
        if record.message.startswith("Unsupported Learning draft ignored:")
    ]
    assert len(warnings) == 1
    assert warnings[0].exc_info is None
    assert "Старый датасет" in window.statusBar().currentMessage()
    assert "схема 3" in window.statusBar().currentMessage()
    assert coordinator.current_store is None

    coordinator.shutdown()


def test_detection_dataset_panel_keeps_controls_compact_in_tall_stack(
    qtbot,
    tmp_path: Path,
) -> None:
    window = _main_window()
    qtbot.addWidget(window)
    window.resize(1264, 1000)
    window.show()
    coordinator = LearningWorkspaceCoordinator(window, workspace_root=tmp_path)
    coordinator.activate(open_canvas_sample=False)
    panel = coordinator.detection_panel

    coordinator.dataset_stack.setCurrentWidget(panel)
    coordinator._set_display_mode(LearningDisplayMode.ADVANCED, persist=False)
    QApplication.processEvents()

    title = panel.findChild(QLabel, "learningDetectionTitle")
    assert title is not None
    assert title.height() <= title.sizeHint().height()
    assert panel.dataset_combo.y() - (title.y() + title.height()) <= (
        panel.layout().spacing() + 1
    )
    assert panel.summary_label.y() - (
        panel.dataset_combo.y() + panel.dataset_combo.height()
    ) <= (
        panel.layout().spacing() + 1
    )
    assert panel.import_files_button.y() - (
        panel.summary_label.y() + panel.summary_label.height()
    ) <= (panel.layout().spacing() + 1)
    assert panel.sample_view.y() - (
        panel.import_annotations_button.y()
        + panel.import_annotations_button.height()
    ) <= (panel.layout().spacing() + 1)
    geometry_editor = panel.findChild(QWidget, "learningDetectionGeometryEditor")
    assert geometry_editor is not None
    assert geometry_editor.height() <= geometry_editor.sizeHint().height()
    assert coordinator.dataset_scroll.verticalScrollBar().maximum() > 0

    coordinator.shutdown()


def test_switching_task_keeps_all_dataset_selectors_on_the_open_draft(
    qtbot, tmp_path: Path,
) -> None:
    databases = []
    for index, store_type in enumerate(
        (ClassificationDraftStore, DetectionDraftStore, SegmentationDraftStore)
    ):
        database = tmp_path / "datasets" / str(index) / "draft.sqlite3"
        with store_type.create(database, draft_id=f"dataset:switch-{index}", name=f"Task {index}"):
            pass
        databases.append(str(database.resolve()))
    window = _main_window()
    qtbot.addWidget(window)
    coordinator = LearningWorkspaceCoordinator(window, workspace_root=tmp_path)
    coordinator.activate()
    try:
        for database in (*databases, databases[0]):
            combo = coordinator.dataset_panel.dataset_combo
            combo.setCurrentIndex(combo.findData(database))
            assert str(coordinator.current_store.database_path) == database
            for panel in (coordinator.classification_panel, coordinator.detection_panel, coordinator.segmentation_panel):
                assert panel.dataset_combo.currentData() == database
    finally:
        coordinator.shutdown()


def test_learning_demo_explains_the_next_steps_and_button_requirements(
    qtbot,
    tmp_path: Path,
    monkeypatch,
) -> None:
    missing_runtime = _missing_ml_runtime_snapshot()
    monkeypatch.setattr(
        "learning_workspace.coordinator.RuntimeDependencyService.load_snapshot",
        lambda _service: missing_runtime,
    )
    window = _main_window()
    qtbot.addWidget(window)
    window.show()
    coordinator = LearningWorkspaceCoordinator(window, workspace_root=tmp_path)

    coordinator.demo_dataset_action.trigger()
    panel = coordinator.classification_panel

    assert coordinator.current_store is not None
    assert coordinator.current_store.draft_id == "dataset:demo-flowers-mini"
    assert panel.demo_guide_widget.isVisibleTo(coordinator.learning_page)
    assert "обязательный шаг" in panel.demo_guide_label.text().lower()
    assert coordinator.display_mode is LearningDisplayMode.SIMPLE
    assert "датасет готов" in (
        coordinator.training_panel.next_step_title_label.text().lower()
    )
    assert coordinator.training_panel.next_step_button.text() == "Начать обучение"
    panel.sample_view.clearSelection()
    QApplication.processEvents()
    assert not panel.approve_button.isEnabled()
    assert "выберите" in panel.approve_button.toolTip().lower()

    first = panel.model.index(0, 0)
    panel.sample_view.selectionModel().select(
        first,
        QItemSelectionModel.SelectionFlag.ClearAndSelect,
    )
    QApplication.processEvents()

    assert panel.approve_button.isEnabled()
    assert "правильность" in panel.approve_button.toolTip().lower()
    assert coordinator.training_panel.start_button.isEnabled()
    start_tooltip = coordinator.training_panel.start_button.toolTip().lower()
    assert "начать обучение" in start_tooltip
    assert "pytorch" in start_tooltip
    for button in coordinator.learning_page.findChildren(QPushButton):
        # No action stretches. A text button ends at its content. The shared
        # compact icon sets a fixed width, unless the panel sizes it afterwards.
        allowed = {QSizePolicy.Policy.Maximum}
        if button.property("compactIconGlyph") is not None:
            allowed.add(QSizePolicy.Policy.Fixed)
        assert button.sizePolicy().horizontalPolicy() in allowed, button.objectName()

    panel.demo_help_button.click()
    QApplication.processEvents()
    help_dialog = window.findChild(QDialog, "learningQuickHelpDialog_demo")
    assert help_dialog is not None
    assert help_dialog.isVisible()

    coordinator.shutdown()


def test_learning_training_buttons_have_contextual_help_and_f8_fails_fast(
    qtbot,
    tmp_path: Path,
    monkeypatch,
) -> None:
    missing_runtime = _missing_ml_runtime_snapshot()
    monkeypatch.setattr(
        "learning_workspace.coordinator.RuntimeDependencyService.load_snapshot",
        lambda _service: missing_runtime,
    )
    monkeypatch.setattr(
        "learning_workspace.coordinator.RuntimeDependencyService.refresh_status",
        lambda _service, **_kwargs: missing_runtime,
    )
    window = _main_window()
    qtbot.addWidget(window)
    window.show()
    dependency_requests: list[str] = []
    coordinator = LearningWorkspaceCoordinator(
        window,
        workspace_root=tmp_path,
        runtime_dependencies_opener=dependency_requests.append,
    )
    panel = coordinator.training_panel

    for button in (
        panel.start_button,
        panel.cancel_button,
        panel.resume_button,
        panel.training_continue_button,
        panel.run_comparison_button,
        panel.final_evaluation_button,
        panel.promote_button,
        panel.export_button,
        panel.application_profile_button,
        panel.inference_button,
    ):
        assert button.objectName()
        assert button.toolTip()
        assert button.accessibleDescription()

    coordinator.demo_training_suite_action.trigger()

    assert not coordinator.demo_training_suite.is_running
    assert coordinator.current_store is not None
    assert coordinator.current_store.draft_id == "dataset:demo-flowers-mini"
    assert panel.workspace_tabs.currentWidget() is panel.setup_scroll
    assert "датасет готов" in panel.phase_label.text().lower()
    assert "среда" in panel.phase_label.text().lower()
    assert "специальное окно подготовки среды" in panel.phase_label.text().lower()
    assert "кнопк" not in panel.phase_label.text().lower()
    assert "f8 не нужно" in panel.phase_label.text().lower()
    environment_dialog = window.findChild(
        TrainingEnvironmentDialog,
        "learningTrainingEnvironmentDialog",
    )
    assert environment_dialog is not None
    assert environment_dialog.isVisible()
    assert environment_dialog.windowTitle() == "Среда обучения модели"
    assert "текущий датасет уже сохранён" in (
        environment_dialog.intro_label.text().lower()
    )
    assert "остальные компоненты" in environment_dialog.contents_label.text().lower()
    assert environment_dialog.findChildren(QSplitter) == []
    assert dependency_requests == []
    environment_dialog.advanced_button.click()
    assert dependency_requests == ["ml.runtime"]
    assert not panel.environment_repair_button.isVisibleTo(
        coordinator.learning_page
    )
    assert coordinator.more_actions_button.accessibleName() == "Дополнительные действия"
    assert coordinator.training_environment_menu_action.text() == (
        "Подготовить среду обучения…"
    )

    panel.results_help_button.click()
    QApplication.processEvents()
    help_dialog = window.findChild(QDialog, "learningQuickHelpDialog_results")
    assert help_dialog is not None
    assert help_dialog.isVisible()

    coordinator.shutdown()


def test_training_environment_dialog_is_focused_and_compact(
    qtbot,
    monkeypatch,
) -> None:
    component = RuntimeDependencyComponentState(
        id="ml.runtime",
        title="ML dependencies",
        group="ml",
        feature_gate="ml_analysis",
        selected_source="local",
        effective_source="local",
        status="missing",
        local_status="missing",
        global_status="missing",
        local_path=r"C:\ScrephData\deps\venvs\ml-py312\Scripts\python.exe",
        estimated_local_size_mb=6500,
        enabled=True,
    )
    snapshot = RuntimeDependencySnapshot(components=(component,))
    refresh_threads: list[QThread] = []

    class Service:
        def load_snapshot(self):
            return snapshot

        def refresh_status(self, *, component_ids, notify):
            assert tuple(component_ids) == ("ml.runtime",)
            assert notify is False
            refresh_threads.append(QThread.currentThread())
            return snapshot

    monkeypatch.setattr(
        TrainingEnvironmentDialog,
        "_available_pack",
        lambda _self, _component: (None, "download"),
    )
    advanced_requests: list[str] = []
    dialog = TrainingEnvironmentDialog(
        service=Service(),
        advanced_settings_opener=advanced_requests.append,
    )
    status_threads: list[QThread] = []
    dialog.status_changed.connect(
        lambda: status_threads.append(QThread.currentThread())
    )
    qtbot.addWidget(dialog)
    dialog.show()
    qtbot.waitExposed(dialog)

    assert dialog.minimumWidth() >= 560
    assert dialog.windowTitle() == "Среда обучения модели"
    assert dialog.status_title_label.text() == "Среда обучения не установлена"
    assert dialog.prepare_button.text() == (
        "Скачать и установить среду обучения"
    )
    assert dialog.findChildren(QTableWidget) == []
    assert "текущий датасет уже сохранён" in dialog.intro_label.text().lower()
    assert "остальные компоненты" in dialog.contents_label.text().lower()
    assert "ocr" not in dialog.contents_label.text().lower()
    assert "локальный ml runtime pack не найден" in (
        dialog.pack_source_label.text().lower()
    )
    assert dialog.readiness_state_label.text() == "Состояние: не готова"
    assert dialog.pack_path_edit.placeholderText()
    dialog.resize(dialog.minimumWidth(), dialog.minimumHeight())
    QApplication.processEvents()
    assert dialog.prepare_button.geometry().right() < dialog.width()
    assert dialog.refresh_button.geometry().right() < dialog.width()
    assert dialog.advanced_button.geometry().right() < (
        dialog.close_button.geometry().left()
    )
    assert dialog.close_button.geometry().right() < dialog.width()
    for button in (
        dialog.prepare_button,
        dialog.refresh_button,
        dialog.cancel_button,
        dialog.choose_pack_file_button,
        dialog.choose_pack_folder_button,
        dialog.reset_pack_path_button,
        dialog.advanced_button,
        dialog.close_button,
    ):
        assert button.sizePolicy().horizontalPolicy() == QSizePolicy.Policy.Maximum
        assert button.objectName()
        assert button.toolTip()
        assert button.accessibleDescription()

    dialog.refresh_status()
    assert dialog.readiness_state_label.text() == "Состояние: проверка…"
    assert dialog.progress_bar.isVisibleTo(dialog)
    qtbot.waitUntil(lambda: dialog._status_thread is None, timeout=5000)
    assert refresh_threads
    assert refresh_threads[-1] != dialog.thread()
    assert status_threads
    assert status_threads[-1] == dialog.thread()
    assert dialog.readiness_state_label.text() == "Состояние: не готова"
    assert not dialog.progress_bar.isVisible()

    dialog.advanced_button.click()
    assert advanced_requests == ["ml.runtime"]

    dialog._set_busy(
        True,
        "Устанавливаем и проверяем среду обучения…",
        stage="installing",
    )
    dialog.close()
    assert not dialog.isVisible()


def test_training_environment_discovers_exact_source_tree_pack(
    tmp_path: Path,
) -> None:
    project_root = tmp_path / "screph"
    lock_path = (
        project_root
        / "requirements"
        / "runtime"
        / "dependencies"
        / "ml.runtime.lock.txt"
    )
    lock_path.parent.mkdir(parents=True)
    lock_path.write_text("demo==1.0\n", encoding="utf-8")
    archive = (
        project_root
        / ".build"
        / "runtime-dependency-packs"
        / "Screph-ML-Runtime-Pack-ml.runtime.zip"
    )
    archive.parent.mkdir(parents=True)
    archive.write_bytes(b"pack")

    assert source_tree_ml_runtime_pack_path(
        project_root=project_root,
        packaged_runtime=False,
    ) == archive
    assert source_tree_ml_runtime_pack_path(
        project_root=project_root,
        packaged_runtime=True,
    ) is None


def test_training_environment_allows_manual_pack_file_or_folder(
    qtbot,
    monkeypatch,
    tmp_path: Path,
) -> None:
    component = RuntimeDependencyComponentState(
        id="ml.runtime",
        title="ML dependencies",
        group="ml",
        feature_gate="ml_analysis",
        selected_source="local",
        effective_source="local",
        status="missing",
        local_status="missing",
        global_status="missing",
        enabled=True,
    )
    snapshot = RuntimeDependencySnapshot(components=(component,))

    class Service:
        def load_snapshot(self):
            return snapshot

    archive = tmp_path / "Screph-ML-Runtime-Pack-ml.runtime.zip"
    archive.write_bytes(b"pack")
    unpacked = tmp_path / "ml.runtime"
    unpacked.mkdir()
    file_selections = iter(((str(archive), "zip"),))
    folder_selections = iter((str(unpacked),))
    monkeypatch.setattr(
        QFileDialog,
        "getOpenFileName",
        lambda *_args, **_kwargs: next(file_selections),
    )
    monkeypatch.setattr(
        QFileDialog,
        "getExistingDirectory",
        lambda *_args, **_kwargs: next(folder_selections),
    )
    dialog = TrainingEnvironmentDialog(service=Service())
    qtbot.addWidget(dialog)

    dialog.choose_pack_file_button.click()
    assert dialog.pack_path_edit.text() == str(archive)
    assert dialog._available_pack_path(component) == archive
    assert "указанный" in dialog.pack_source_label.text().lower()

    dialog.choose_pack_folder_button.click()
    assert dialog.pack_path_edit.text() == str(unpacked)
    assert dialog._available_pack_path(component) == unpacked

    dialog.reset_pack_path_button.click()
    assert dialog._manual_pack_path_text is None


def test_ready_training_environment_dialog_is_not_opened(
    qtbot,
    tmp_path: Path,
    monkeypatch,
) -> None:
    window = _main_window()
    qtbot.addWidget(window)
    coordinator = LearningWorkspaceCoordinator(window, workspace_root=tmp_path)
    coordinator._ml_runtime_status = "valid"
    probe_requests: list[bool] = []
    monkeypatch.setattr(
        coordinator,
        "_request_training_environment_probe",
        lambda *_args: probe_requests.append(True),
    )

    assert coordinator._open_training_runtime_dependencies("ml.runtime") is True
    assert coordinator._training_environment_dialog is None
    assert probe_requests == [True]

    coordinator.shutdown()


def test_learning_runtime_subscription_returns_to_gui_thread(
    qtbot,
    tmp_path: Path,
) -> None:
    window = _main_window()
    qtbot.addWidget(window)
    window.show()
    coordinator = LearningWorkspaceCoordinator(window, workspace_root=tmp_path)
    coordinator.demo_dataset_action.trigger()
    component = RuntimeDependencyComponentState(
        id="ml.runtime",
        title="ML dependencies",
        group="ml",
        feature_gate="ml_analysis",
        selected_source="local",
        effective_source="local",
        status="missing",
        local_status="missing",
        global_status="missing",
        enabled=True,
    )
    snapshot = RuntimeDependencySnapshot(components=(component,))
    callback_threads: list[QThread] = []
    original = coordinator.training_panel.set_runtime_dependency_status

    def observe_status(*args, **kwargs) -> None:
        callback_threads.append(QThread.currentThread())
        original(*args, **kwargs)

    coordinator.training_panel.set_runtime_dependency_status = observe_status
    publisher = Thread(
        target=coordinator._runtime_dependency_service.subscription_hub.notify,
        args=(snapshot,),
    )
    publisher.start()
    publisher.join()

    qtbot.waitUntil(lambda: bool(callback_threads), timeout=5000)
    assert callback_threads[-1] == coordinator.thread()
    assert coordinator._ml_runtime_status == "missing"
    assert "датасет готов" in coordinator.training_panel.readiness_label.text().lower()

    coordinator.shutdown()


def test_training_environment_dialog_installs_only_ml_runtime(
    qtbot,
    monkeypatch,
    tmp_path: Path,
) -> None:
    missing_component = RuntimeDependencyComponentState(
        id="ml.runtime",
        title="ML dependencies",
        group="ml",
        feature_gate="ml_analysis",
        selected_source="local",
        effective_source="local",
        status="missing",
        local_status="missing",
        global_status="missing",
        local_path=str(tmp_path / "ml-py312" / "Scripts" / "python.exe"),
        estimated_local_size_mb=6500,
        enabled=True,
    )
    ready_component = replace(
        missing_component,
        status="valid",
        local_status="valid",
        version="3.12.10",
    )
    pack_path = tmp_path / "Screph-ML-Runtime-Pack.zip"
    pack_path.write_bytes(b"test-pack")

    class FakeInstaller:
        installed = False
        installed_component_ids: tuple[str, ...] = ()

        def build_targets(self, _snapshot, *, include_valid):
            assert include_valid is True
            return (SimpleNamespace(component_id="ml.runtime"),)

        def install_targets(self, targets, *, component_states):
            self.__class__.installed_component_ids = tuple(
                target.component_id for target in targets
            )
            assert set(component_states) == {"ml.runtime"}
            self.__class__.installed = True
            return RuntimeDependencyInstallResult(
                ok=True,
                code="installed",
                message="installed",
                log_path=str(tmp_path / "install.log"),
                targets=tuple(targets),
            )

    class Service:
        def load_snapshot(self):
            return RuntimeDependencySnapshot(components=(missing_component,))

        def refresh_status(self, *, component_ids, notify):
            assert tuple(component_ids) == ("ml.runtime",)
            assert notify is False
            component = ready_component if FakeInstaller.installed else missing_component
            return RuntimeDependencySnapshot(components=(component,))

        def set_component_enabled(self, component_id, enabled):
            assert (component_id, enabled) == ("ml.runtime", True)

        def set_component_source(self, component_id, source):
            assert (component_id, source) == ("ml.runtime", "local")

        def set_component_external_payload_path(self, component_id, path):
            assert component_id == "ml.runtime"
            assert Path(path) == pack_path

    monkeypatch.setattr(
        "learning_workspace.training_environment_dialog.RuntimeDependencyInstaller",
        FakeInstaller,
    )
    monkeypatch.setattr(
        TrainingEnvironmentDialog,
        "_available_pack_path",
        lambda _self, _component: pack_path,
    )
    dialog = TrainingEnvironmentDialog(service=Service())
    qtbot.addWidget(dialog)
    dialog.show()

    with qtbot.waitSignal(dialog.environment_ready, timeout=5000):
        dialog.prepare_button.click()

    qtbot.waitUntil(lambda: dialog._install_thread is None, timeout=5000)
    assert FakeInstaller.installed_component_ids == ("ml.runtime",)
    assert dialog.component_status == "valid"
    assert dialog.prepare_button.text() == "Среда готова"
    assert not dialog.prepare_button.isEnabled()
    assert not dialog.isVisible()


@pytest.mark.parametrize("kind", ["status", "download", "install"])
def test_training_environment_old_thread_cleanup_preserves_current_job(qtbot, kind):
    class Service:
        def load_snapshot(self):
            return RuntimeDependencySnapshot(components=())

    dialog = TrainingEnvironmentDialog(service=Service())
    qtbot.addWidget(dialog)
    old = QThread(dialog)
    current = QThread(dialog)
    current_worker = QObject(dialog)
    cleanup = getattr(dialog, f"_clear_{kind}_job")
    setattr(dialog, f"_{kind}_thread", current)
    setattr(dialog, f"_{kind}_worker", current_worker)
    old.finished.connect(cleanup)
    current.finished.connect(cleanup)
    old.finished.emit()
    assert getattr(dialog, f"_{kind}_thread") is current
    assert getattr(dialog, f"_{kind}_worker") is current_worker
    current.finished.emit()
    assert getattr(dialog, f"_{kind}_thread") is None
    assert getattr(dialog, f"_{kind}_worker") is None


def test_training_environment_install_failure_opens_nonblocking_notification(
    qtbot,
    tmp_path: Path,
) -> None:
    component = RuntimeDependencyComponentState(
        id="ml.runtime",
        title="ML dependencies",
        group="ml",
        feature_gate="ml_analysis",
        selected_source="local",
        effective_source="local",
        status="missing",
        local_status="missing",
        global_status="missing",
        enabled=True,
    )

    class Service:
        def load_snapshot(self):
            return RuntimeDependencySnapshot(components=(component,))

    host = QMainWindow()
    qtbot.addWidget(host)
    host.show()
    dialog = TrainingEnvironmentDialog(service=Service(), parent=host)
    dialog.show()
    qtbot.waitExposed(dialog)
    log_path = tmp_path / "installer-runtime.log"
    failed_result = RuntimeDependencyInstallResult(
        ok=False,
        code="install_failed",
        message="installation failed",
        log_path=str(log_path),
        targets=(),
        errors=(
            {
                "component_id": "ml.runtime",
                "code": "local_wheel_install_failed",
                "message": "torch wheel installation failed",
            },
        ),
    )

    dialog._on_install_completed(failed_result)
    QApplication.processEvents()

    notification = dialog._failure_message_box
    assert notification is not None
    assert notification.objectName() == "learningTrainingEnvironmentFailureMessage"
    assert notification.isVisible()
    assert notification.windowModality() == Qt.WindowModality.NonModal
    assert notification.isModal() is False
    assert notification.parentWidget() is host
    assert host.isEnabled()
    assert dialog.isVisible()
    assert dialog.isEnabled()
    assert dialog.prepare_button.isEnabled()
    assert "torch wheel installation failed" in notification.informativeText()
    assert str(log_path) in notification.informativeText()
    assert "torch wheel installation failed" in dialog.status_details_label.text()

    dialog._show_inline_failure("second package error")
    QApplication.processEvents()

    assert dialog._failure_message_box is notification
    assert notification.informativeText() == "second package error"
    assert len(
        host.findChildren(
            QMessageBox,
            "learningTrainingEnvironmentFailureMessage",
        )
    ) == 1
    dialog.close()
    QApplication.processEvents()
    assert notification.isVisible()
    assert host.isEnabled()


def test_leaving_learning_tab_restores_original_canvas_source(
    qtbot,
    tmp_path: Path,
) -> None:
    artifacts = ArtifactStore(tmp_path / "artifacts")
    database = tmp_path / "datasets" / "restore" / "draft.sqlite3"
    with DetectionDraftStore.create(
        database,
        draft_id="dataset:restore",
        name="Restore source",
    ) as store:
        store.add_classes(
            (ImageClassDefinition("class:defect", "Defect", "#ef4444"),),
            expected_revision=store.revision,
        )
        store.add_samples(
            (_image_sample(tmp_path, artifacts, index=61),),
            expected_revision=store.revision,
        )
        store.add_object(
            NewDetectionObject(
                object_id="object:restore",
                sample_id="sample:61",
                class_id="class:defect",
                bounds=GeometryBounds(1, 1, 7, 6),
            ),
            expected_revision=store.revision,
        )

    original_image = QImage(40, 24, QImage.Format.Format_RGBA8888)
    original_image.fill(QColor("#111827"))
    original_context = CanvasImageContext.from_image_size(
        width=40,
        height=24,
        capture_context={
            "source_image_ref": "timeline:current-frame",
            "source_image_sha256": "sha256:" + "d" * 64,
        },
    )
    original_source = CanvasImageSource.from_qimage(
        original_image,
        context=original_context,
        source_ref=original_context.source_image_ref,
    )
    window = _main_window()
    window.canvas_controller.set_image_source(original_source)
    qtbot.addWidget(window)
    coordinator = LearningWorkspaceCoordinator(window, workspace_root=tmp_path)

    window.capture_tabs.setCurrentWidget(coordinator.learning_page)

    assert coordinator.active
    assert coordinator.canvas_adapter.current_sample_id == "sample:61"
    assert window.canvas_controller.image_source is not original_source

    window.capture_tabs.setCurrentIndex(0)

    assert not coordinator.active
    assert window.canvas_controller.image_source is original_source
    assert window.canvas_controller.document_tool_handler is None
    coordinator.shutdown()


def test_learning_tab_does_not_open_unverified_selector_sample_on_canvas(
    qtbot,
    tmp_path: Path,
) -> None:
    artifacts = ArtifactStore(tmp_path / "artifacts")
    evidence = artifacts.write_json(
        "datasets/legacy-crop/imports/selector/legacy/manifest.json",
        {
            "format": "screph.selector-dataset-import.v1",
            "source_window_px": {"x": 4, "y": 3, "w": 12, "h": 8},
            "output_to_source_transform": {
                "source_size": [12, 8],
                "target_size": [30, 20],
            },
            "geometry_snapshot": {"schema_version": "screph.geometry.v1"},
            "provenance": {"route": "canvas_source"},
        },
        producer="test.learning_workspace",
    )
    database = tmp_path / "datasets" / "legacy-crop" / "draft.sqlite3"
    with ClassificationDraftStore.create(
        database,
        draft_id="dataset:legacy-crop",
        name="Legacy crop",
    ) as store:
        store.add_classes(
            (ImageClassDefinition("class:defect", "Defect", "#ef4444"),),
            expected_revision=store.revision,
        )
        store.add_samples(
            (
                _image_sample(
                    tmp_path,
                    artifacts,
                    index=64,
                    label_id="class:defect",
                    source_kind=MediaSourceKind.SELECTOR,
                    source_ref=encode_source_evidence_link(
                        evidence.artifact_ref,
                        evidence.content_sha256,
                        "entry:legacy",
                        "source:legacy",
                    ),
                ),
            ),
            expected_revision=store.revision,
        )

    image = QImage(30, 20, QImage.Format.Format_RGBA8888)
    image.fill(QColor("#0f172a"))
    context = CanvasImageContext.from_image_size(
        width=30,
        height=20,
        capture_context={
            "source_image_ref": "screenshot:full-source",
            "source_image_sha256": "sha256:" + "f" * 64,
        },
    )
    source = CanvasImageSource.from_qimage(
        image,
        context=context,
        source_ref=context.source_image_ref,
    )
    window = _main_window()
    window.canvas_controller.set_image_source(source)
    qtbot.addWidget(window)
    coordinator = LearningWorkspaceCoordinator(window, workspace_root=tmp_path)

    coordinator.activate()

    assert coordinator.canvas_adapter.current_sample_id == ""
    assert window.canvas_controller.image_source is source
    assert coordinator.current_store.get_sample("sample:64").state.excluded is False
    coordinator._open_sample("sample:64")
    assert coordinator.canvas_adapter.current_sample_id == ""
    assert window.canvas_controller.image_source is source
    coordinator.shutdown()


def test_learning_tab_prefers_active_full_image_over_newer_ineligible_samples(
    qtbot,
    tmp_path: Path,
) -> None:
    artifacts = ArtifactStore(tmp_path / "artifacts")
    database = tmp_path / "datasets" / "full-before-derived" / "draft.sqlite3"
    with ClassificationDraftStore.create(
        database,
        draft_id="dataset:full-before-derived",
        name="Full image before derived ROI",
    ) as store:
        store.add_classes(
            (ImageClassDefinition("class:defect", "Defect", "#ef4444"),),
            expected_revision=store.revision,
        )
        store.add_samples(
            (
                _image_sample(
                    tmp_path,
                    artifacts,
                    index=65,
                    label_id="class:defect",
                ),
                _derived_roi_sample(
                    tmp_path,
                    artifacts,
                    index=66,
                    label_id="class:defect",
                ),
                _image_sample(
                    tmp_path,
                    artifacts,
                    index=68,
                    label_id="class:defect",
                ),
            ),
            expected_revision=store.revision,
        )
        store.set_excluded(
            ("sample:68",),
            True,
            expected_revision=store.revision,
        )

    window = _main_window()
    qtbot.addWidget(window)
    coordinator = LearningWorkspaceCoordinator(window, workspace_root=tmp_path)

    coordinator.activate()

    assert coordinator.canvas_adapter.current_sample_id == "sample:65"
    assert not coordinator.current_store.get_sample("sample:66").state.excluded
    assert coordinator.current_store.get_sample("sample:68").state.excluded

    coordinator._open_sample("sample:66")

    assert coordinator.canvas_adapter.current_sample_id == "sample:66"
    coordinator.shutdown()


def test_learning_tab_keeps_project_canvas_when_dataset_has_only_derived_roi_outputs(
    qtbot,
    tmp_path: Path,
) -> None:
    artifacts = ArtifactStore(tmp_path / "artifacts")
    database = tmp_path / "datasets" / "derived-only" / "draft.sqlite3"
    with ClassificationDraftStore.create(
        database,
        draft_id="dataset:derived-only",
        name="Derived ROI outputs",
    ) as store:
        store.add_classes(
            (ImageClassDefinition("class:defect", "Defect", "#ef4444"),),
            expected_revision=store.revision,
        )
        store.add_samples(
            (
                _derived_roi_sample(
                    tmp_path,
                    artifacts,
                    index=67,
                    label_id="class:defect",
                ),
            ),
            expected_revision=store.revision,
        )

    image = QImage(30, 20, QImage.Format.Format_RGBA8888)
    image.fill(QColor("#0f172a"))
    context = CanvasImageContext.from_image_size(
        width=30,
        height=20,
        capture_context={"source_image_ref": "timeline:project-frame"},
    )
    project_source = CanvasImageSource.from_qimage(
        image,
        context=context,
        source_ref=context.source_image_ref,
    )
    window = _main_window()
    window.canvas_controller.set_image_source(project_source)
    qtbot.addWidget(window)
    coordinator = LearningWorkspaceCoordinator(window, workspace_root=tmp_path)

    coordinator.activate()

    assert coordinator.canvas_adapter.current_sample_id == ""
    assert window.canvas_controller.image_source is project_source
    assert not coordinator.current_store.get_sample("sample:67").state.excluded
    coordinator.shutdown()


def test_selecting_regular_tool_restores_project_canvas_context(
    qtbot,
    tmp_path: Path,
) -> None:
    window = _main_window()
    window.tools_panel = _ToolsPanelStub()
    image = QImage(32, 18, QImage.Format.Format_RGBA8888)
    image.fill(QColor("#1f2937"))
    context = CanvasImageContext.from_image_size(
        width=32,
        height=18,
        capture_context={
            "source_image_ref": "screenshot:full",
            "source_image_sha256": "sha256:" + "e" * 64,
        },
    )
    source = CanvasImageSource.from_qimage(
        image,
        context=context,
        source_ref=context.source_image_ref,
    )
    window.canvas_controller.set_image_source(source)
    qtbot.addWidget(window)
    coordinator = LearningWorkspaceCoordinator(window, workspace_root=tmp_path)
    coordinator.activate(open_canvas_sample=False)

    window.tools_panel.mode_changed.emit("Element")

    assert not coordinator.active
    assert window.canvas_controller.image_source is source
    assert window.canvas_controller.document_tool_handler is None
    coordinator.shutdown()


def test_learning_tab_owns_ml_actions_without_mutating_tools_or_header(
    qtbot,
    tmp_path: Path,
) -> None:
    window = _main_window()
    qtbot.addWidget(window)
    injected_actions: list[tuple[QAction, ...]] = []
    window.tools_panel = SimpleNamespace(
        set_canvas_annotation_actions=lambda actions: injected_actions.append(
            tuple(actions)
        ),
        set_current_mode_display=lambda _text: None,
    )

    coordinator = LearningWorkspaceCoordinator(window, workspace_root=tmp_path)

    assert injected_actions == []
    assert all(
        action.objectName() != "learningWorkspaceAction"
        for action in window._selector_view_menu.actions()
    )
    assert window.menuBar().findChild(QObject, "learningMenu") is None
    toolbar_actions = coordinator.workspace_toolbar.actions()
    assert coordinator.selector_import_action in toolbar_actions
    assert coordinator.capture_import_action in toolbar_actions
    assert coordinator.project_snapshot_action in toolbar_actions
    assert coordinator._detection_rectangle_action in toolbar_actions
    assert coordinator._segmentation_polygon_action in toolbar_actions
    assert coordinator.context_toolbar.parentWidget() is coordinator.learning_page
    assert (
        window.toolBarArea(coordinator.context_toolbar)
        == Qt.ToolBarArea.NoToolBarArea
    )

    window.capture_tabs.setCurrentWidget(coordinator.learning_page)

    assert coordinator.active
    assert window.centralWidget() is window.canvas_workspace
    coordinator.shutdown()


def test_goal_first_wizard_creates_classes_and_hands_off_to_existing_import(
    qtbot,
    tmp_path: Path,
    monkeypatch,
) -> None:
    window = _main_window()
    qtbot.addWidget(window)
    window.show()
    coordinator = LearningWorkspaceCoordinator(window, workspace_root=tmp_path)
    handoffs: list[str] = []
    wizard_arguments: list[tuple[bool, int, bool, object]] = []

    class AcceptedWizard(_VoiceInputOwnerStub):
        def __init__(
            self,
            *,
            capture_available: bool,
            program_mode: str,
            capture_frame_count: int,
            canvas_area_available: bool,
            fixed_source,
            parent,
        ) -> None:
            super().__init__()
            assert parent is window
            wizard_arguments.append(
                (
                    capture_available,
                    capture_frame_count,
                    canvas_area_available,
                    fixed_source,
                )
            )

        @staticmethod
        def exec() -> QDialog.DialogCode:
            return QDialog.DialogCode.Accepted

        @staticmethod
        def values() -> LearningDatasetWizardResult:
            return LearningDatasetWizardResult(
                name="Precise defects",
                task_ref="segmentation.instance_masks.v1",
                source=DatasetSourceChoice.FILES,
                class_names=("Scratch", "Dent"),
            )

    monkeypatch.setattr(
        "learning_workspace.workflows.datasets.LearningDatasetWizard",
        AcceptedWizard,
    )
    monkeypatch.setattr(
        coordinator,
        "_choose_import_files",
        lambda: handoffs.append(coordinator.current_store.draft_id),
    )

    coordinator._create_dataset()

    assert wizard_arguments == [(False, 0, False, None)]
    assert isinstance(coordinator.current_store, SegmentationDraftStore)
    assert coordinator.current_store.summary().name == "Precise defects"
    assert [item.name for item in coordinator.current_store.list_classes()] == [
        "Scratch",
        "Dent",
    ]
    assert handoffs == [coordinator.current_store.draft_id]
    assert window.centralWidget() is window.canvas_workspace
    coordinator.shutdown()


def test_direct_canvas_intent_defers_quick_handoff_until_creation_finishes(
    qtbot,
    tmp_path: Path,
    monkeypatch,
) -> None:
    database = tmp_path / "datasets" / "direct-handoff" / "draft.sqlite3"
    database.parent.mkdir(parents=True)
    with ClassificationDraftStore.create(
        database,
        draft_id="dataset:direct-handoff",
        name="Direct handoff",
    ) as store:
        store.add_classes(
            (ImageClassDefinition("class:current", "Current", "#22c55e"),),
            expected_revision=store.revision,
        )
    image = QImage(30, 20, QImage.Format.Format_RGBA8888)
    image.fill(QColor("#1f2937"))
    context = CanvasImageContext.from_image_size(
        width=image.width(),
        height=image.height(),
        capture_context={
            "source_image_ref": "project/source/direct-handoff.png",
            "source_image_sha256": "sha256:" + hashlib.sha256(image.constBits()).hexdigest(),
        },
    )
    source = CanvasImageSource.from_qimage(image, context=context)
    window = _main_window()
    window.canvas_controller.set_image_source(source)
    qtbot.addWidget(window)
    coordinator = LearningWorkspaceCoordinator(window, workspace_root=tmp_path)
    coordinator._open_dataset(database, open_canvas_sample=False)
    element = ScreenElement(
        x1=3,
        y1=4,
        x2=13,
        y2=14,
        id="91",
        properties={
            "learning_handoff": {
                "format": "screph.learning-canvas-handoff.v1",
                "route": "dataset_direct",
            }
        },
    )
    window.selection_manager = SimpleNamespace(
        get_element_by_id=lambda element_id: element if element_id == "91" else None
    )
    calls = []

    def choose_existing(menu, _position):
        return next(
            action
            for action in menu.actions()
            if action.data() == "class:current"
        )

    monkeypatch.setattr(
        "learning_workspace.workflows.canvas_handoff._exec_quick_class_menu",
        choose_existing,
    )
    monkeypatch.setattr(
        QInputDialog,
        "getText",
        staticmethod(lambda *_args, **_kwargs: pytest.fail("unexpected confirmation")),
    )
    monkeypatch.setattr(
        coordinator,
        "_import_canvas_geometry",
        lambda geometry, **kwargs: calls.append((geometry, kwargs)),
    )

    coordinator._on_selector_element_created("91")
    assert calls == []
    qtbot.waitUntil(lambda: bool(calls))

    geometry, kwargs = calls[0]
    assert geometry.bounds.width == 10
    assert "confirm" not in kwargs
    assert kwargs["open_sample"] is False
    assert kwargs["source_override"] is source
    assert kwargs["initial_class_id"] == "class:current"
    coordinator.shutdown()


def test_roi_handoff_selects_the_registered_roi_page_not_a_fixed_tab_index(
    qtbot,
    tmp_path: Path,
) -> None:
    window = _main_window()
    qtbot.addWidget(window)
    inserted = QWidget(window.capture_tabs)
    window.capture_tabs.addTab(inserted, "Дополнительная вкладка")
    window.cv_panel_scroll = QScrollArea(window.capture_tabs)
    window.capture_tabs.addTab(window.cv_panel_scroll, "Компьютерное зрение")
    coordinator = LearningWorkspaceCoordinator(window, workspace_root=tmp_path)

    coordinator._open_roi_dataset_handoff()

    assert window.capture_tabs.currentWidget() is window.cv_panel_scroll
    coordinator.shutdown()


def test_add_current_canvas_selection_uses_only_the_class_popup(
    qtbot,
    tmp_path: Path,
    monkeypatch,
) -> None:
    database = tmp_path / "datasets" / "direct" / "draft.sqlite3"
    database.parent.mkdir(parents=True)
    with ClassificationDraftStore.create(
        database,
        draft_id="dataset:direct",
        name="Direct areas",
    ) as store:
        store.add_classes(
            (ImageClassDefinition("class:current", "Current", "#22c55e"),),
            expected_revision=store.revision,
        )
    image = QImage(30, 20, QImage.Format.Format_RGBA8888)
    image.fill(QColor("#1f2937"))
    context = CanvasImageContext.from_image_size(
        width=30,
        height=20,
        capture_context={
            "source_image_ref": "project/source/full.png",
            "source_image_sha256": "sha256:" + "7" * 64,
        },
    )
    source = CanvasImageSource.from_qimage(
        image,
        context=context,
        source_ref=context.source_image_ref,
    )
    geometry = GeometryV1.rect(
        GeometryBounds(4, 3, 18, 13),
        source_size=(30, 20),
        source_revision=context.source_image_sha256,
    )
    window = _main_window()
    window.canvas_controller.set_image_source(source)
    window.canvas_controller.selection_subject = SimpleNamespace(
        kind=SelectionSubjectKind.ELEMENT,
        id="current",
    )
    canvas_elements = {
        "current": SimpleNamespace(geometry_v1=geometry, properties={})
    }
    window.canvas_controller.visible_elements_map = lambda: canvas_elements
    window.selection_manager = SimpleNamespace(
        get_element_by_id=canvas_elements.get,
    )
    window.canvas_controller.update_element = lambda element: canvas_elements.__setitem__(
        "current", element
    )
    window.canvas_controller.visible_features_map = lambda: {}
    qtbot.addWidget(window)
    coordinator = LearningWorkspaceCoordinator(window, workspace_root=tmp_path)
    popup_calls = []

    def choose_existing(menu, position):
        popup_calls.append((menu, position))
        return next(
            action
            for action in menu.actions()
            if action.data() == "class:current"
        )

    monkeypatch.setattr(
        "learning_workspace.workflows.canvas_handoff._exec_quick_class_menu",
        choose_existing,
    )
    monkeypatch.setattr(
        QInputDialog,
        "getText",
        staticmethod(lambda *_args, **_kwargs: pytest.fail("unexpected confirmation")),
    )
    monkeypatch.setattr(
        QMessageBox,
        "question",
        staticmethod(lambda *_args, **_kwargs: pytest.fail("unexpected confirmation")),
    )

    coordinator.activate(open_canvas_sample=False)
    coordinator._import_current_canvas_source()

    assert len(popup_calls) == 1
    assert window.canvas_controller.image_source is source
    samples = coordinator.current_store.list_samples(limit=10)
    assert len(samples) == 1
    assert (samples[0].width, samples[0].height) == (14, 10)
    assert samples[0].state.label_id == "class:current"
    assert coordinator.dataset_panel.model.rowCount() == 1
    assert canvas_elements["current"].properties["learning_dataset"]["dataset_id"] == (
        coordinator.current_store.draft_id
    )
    coordinator.shutdown()


def test_quick_handoff_creates_a_dataset_only_when_none_is_open(
    qtbot,
    tmp_path: Path,
    monkeypatch,
) -> None:
    window = _main_window()
    qtbot.addWidget(window)
    coordinator = LearningWorkspaceCoordinator(window, workspace_root=tmp_path)
    creation_calls = []
    monkeypatch.setattr(
        coordinator,
        "_create_dataset",
        lambda **kwargs: creation_calls.append(kwargs) or True,
    )

    assert coordinator._ensure_dataset_for_quick_handoff()

    assert creation_calls == [
        {
            "fixed_source": DatasetSourceChoice.CANVAS_AREA,
            "defer_canvas_area_import": True,
        }
    ]
    coordinator.shutdown()


def test_quick_handoff_reuses_the_open_dataset_without_an_extra_choice(
    qtbot,
    tmp_path: Path,
    monkeypatch,
) -> None:
    database = tmp_path / "datasets" / "current" / "draft.sqlite3"
    database.parent.mkdir(parents=True)
    with DetectionDraftStore.create(
        database,
        draft_id="dataset:current",
        name="Current dataset",
    ):
        pass
    window = _main_window()
    qtbot.addWidget(window)
    coordinator = LearningWorkspaceCoordinator(window, workspace_root=tmp_path)
    coordinator.activate(open_canvas_sample=False)
    monkeypatch.setattr(
        QInputDialog,
        "getItem",
        staticmethod(lambda *_args, **_kwargs: pytest.fail("unexpected dialog")),
    )
    monkeypatch.setattr(
        coordinator,
        "_create_dataset",
        lambda **_kwargs: pytest.fail("unexpected dataset creation"),
    )

    assert coordinator._ensure_dataset_for_quick_handoff()
    assert coordinator.current_store.draft_id == "dataset:current"
    assert coordinator._cv_result_representation(
        coordinator.current_store
    ).value == "canonical_source_with_result_mask"
    coordinator.shutdown()


def test_quick_handoff_existing_class_is_selected_from_popup_at_cursor(
    qtbot,
    tmp_path: Path,
    monkeypatch,
) -> None:
    database = tmp_path / "datasets" / "classes" / "draft.sqlite3"
    database.parent.mkdir(parents=True)
    with ClassificationDraftStore.create(
        database,
        draft_id="dataset:quick-classes",
        name="Quick classes",
    ) as store:
        store.add_classes(
            (
                ImageClassDefinition("class:first", "First", "#22c55e"),
                ImageClassDefinition("class:other", "Other", "#ef4444"),
            ),
            expected_revision=store.revision,
        )
    window = _main_window()
    qtbot.addWidget(window)
    coordinator = LearningWorkspaceCoordinator(window, workspace_root=tmp_path)
    coordinator._open_dataset(database, open_canvas_sample=False)
    cursor_position = QPoint(420, 315)
    popup_calls = []
    suggestion_snapshots = []

    def choose_existing(menu, position):
        popup_calls.append((menu, position))
        name_edit = menu.findChild(QLineEdit, "learningQuickClassNameEdit")
        assert name_edit is not None
        name_edit.setText("fir")
        suggestion_snapshots.append(
            [
                action.text()
                for action in menu.actions()
                if action.data() and action.isVisible()
            ]
        )
        return next(
            action
            for action in menu.actions()
            if action.data() == "class:first"
        )

    monkeypatch.setattr(QCursor, "pos", staticmethod(lambda: cursor_position))
    monkeypatch.setattr(
        "learning_workspace.workflows.canvas_handoff._exec_quick_class_menu",
        choose_existing,
    )
    monkeypatch.setattr(
        QInputDialog,
        "getText",
        staticmethod(lambda *_args, **_kwargs: pytest.fail("unexpected confirmation")),
    )

    class_id = coordinator._choose_quick_handoff_class(prompt="Класс?")

    assert class_id == "class:first"
    assert len(popup_calls) == 1
    menu, position = popup_calls[0]
    assert position == cursor_position
    assert menu.objectName() == "learningQuickClassMenu"
    assert menu.accessibleName() == "Класс текущей разметки"
    assert menu.actions()[0].text() == "Класс?"
    assert menu.actions()[0].isEnabled() is False
    assert suggestion_snapshots == [["First"]]
    assert [item.name for item in coordinator.current_store.list_classes()] == [
        "First",
        "Other",
    ]
    coordinator.shutdown()


def test_quick_handoff_new_class_uses_the_cursor_menu_line_edit(
    qtbot,
    tmp_path: Path,
    monkeypatch,
) -> None:
    database = tmp_path / "datasets" / "classes" / "draft.sqlite3"
    database.parent.mkdir(parents=True)
    with ClassificationDraftStore.create(
        database,
        draft_id="dataset:quick-classes",
        name="Quick classes",
    ) as store:
        store.add_classes(
            (ImageClassDefinition("class:first", "First", "#22c55e"),),
            expected_revision=store.revision,
        )
    window = _main_window()
    qtbot.addWidget(window)
    coordinator = LearningWorkspaceCoordinator(window, workspace_root=tmp_path)
    coordinator._open_dataset(database, open_canvas_sample=False)
    cursor_position = QPoint(510, 360)
    popup_calls = []

    def enter_new_class(menu, position):
        popup_calls.append((menu, position))
        name_edit = menu.findChild(QLineEdit, "learningQuickClassNameEdit")
        assert name_edit is not None
        assert name_edit.placeholderText() == "Найти или добавить класс…"
        assert name_edit.minimumWidth() >= name_edit.fontMetrics().horizontalAdvance(
            name_edit.placeholderText()
        )
        name_edit.setText("Second")
        name_edit.returnPressed.emit()
        return None

    monkeypatch.setattr(QCursor, "pos", staticmethod(lambda: cursor_position))
    monkeypatch.setattr(
        "learning_workspace.workflows.canvas_handoff._exec_quick_class_menu",
        enter_new_class,
    )
    monkeypatch.setattr(
        QInputDialog,
        "getText",
        staticmethod(lambda *_args, **_kwargs: pytest.fail("unexpected dialog")),
    )

    class_id = coordinator._choose_quick_handoff_class(prompt="Класс?")

    assert len(popup_calls) == 1
    menu, position = popup_calls[0]
    assert position == cursor_position
    assert menu.objectName() == "learningQuickClassMenu"
    assert class_id is not None and class_id != "class:first"
    assert [item.name for item in coordinator.current_store.list_classes()] == [
        "First",
        "Second",
    ]
    coordinator.shutdown()


def test_quick_handoff_native_popup_is_closed_explicitly_by_the_test(
    qtbot,
    tmp_path: Path,
    monkeypatch,
) -> None:
    database = tmp_path / "datasets" / "classes" / "draft.sqlite3"
    database.parent.mkdir(parents=True)
    with ClassificationDraftStore.create(
        database,
        draft_id="dataset:quick-classes",
        name="Quick classes",
    ) as store:
        store.add_classes(
            (ImageClassDefinition("class:first", "First", "#22c55e"),),
            expected_revision=store.revision,
        )
    window = _main_window()
    qtbot.addWidget(window)
    coordinator = LearningWorkspaceCoordinator(window, workspace_root=tmp_path)
    coordinator._open_dataset(database, open_canvas_sample=False)
    opened_menus = []

    def open_and_close(menu, position):
        opened_menus.append((menu.objectName(), position))
        QTimer.singleShot(0, menu.close)
        return menu.exec(position)

    cursor_position = QPoint(600, 420)
    monkeypatch.setattr(QCursor, "pos", staticmethod(lambda: cursor_position))
    monkeypatch.setattr(
        "learning_workspace.workflows.canvas_handoff._exec_quick_class_menu",
        open_and_close,
    )

    assert coordinator._choose_quick_handoff_class(prompt="Класс?") is None
    assert opened_menus == [("learningQuickClassMenu", cursor_position)]
    coordinator.shutdown()


def test_add_class_assigns_its_color_without_a_second_dialog(
    qtbot,
    tmp_path: Path,
    monkeypatch,
) -> None:
    database = tmp_path / "datasets" / "add-class" / "draft.sqlite3"
    database.parent.mkdir(parents=True)
    with ClassificationDraftStore.create(
        database,
        draft_id="dataset:add-class",
        name="Add class",
    ):
        pass
    window = _main_window()
    qtbot.addWidget(window)
    coordinator = LearningWorkspaceCoordinator(window, workspace_root=tmp_path)
    coordinator.activate(open_canvas_sample=False)
    name_dialog_calls = []
    monkeypatch.setattr(
        QInputDialog,
        "getText",
        staticmethod(
            lambda *args, **_kwargs: name_dialog_calls.append(args) or ("Scratch", True)
        ),
    )

    coordinator._add_class()

    assert len(name_dialog_calls) == 1
    classes = coordinator.current_store.list_classes()
    assert [(item.name, item.color) for item in classes] == [("Scratch", "#2563eb")]
    coordinator.shutdown()


def test_quick_handoff_dataset_creation_keeps_current_canvas_tab(
    qtbot,
    tmp_path: Path,
    monkeypatch,
) -> None:
    window = _main_window()
    qtbot.addWidget(window)
    coordinator = LearningWorkspaceCoordinator(window, workspace_root=tmp_path)
    original_tab = window.capture_tabs.currentWidget()

    class AcceptedWizard(_VoiceInputOwnerStub):
        def __init__(self, **kwargs) -> None:
            super().__init__()
            assert kwargs["fixed_source"] is DatasetSourceChoice.CANVAS_AREA

        @staticmethod
        def exec() -> QDialog.DialogCode:
            return QDialog.DialogCode.Accepted

        @staticmethod
        def values() -> LearningDatasetWizardResult:
            return LearningDatasetWizardResult(
                name="Quick Canvas dataset",
                task_ref="classification.single_label.v1",
                source=DatasetSourceChoice.CANVAS_AREA,
                class_names=(),
            )

    monkeypatch.setattr(
        "learning_workspace.workflows.datasets.LearningDatasetWizard",
        AcceptedWizard,
    )

    assert coordinator._create_dataset(
        fixed_source=DatasetSourceChoice.CANVAS_AREA,
        defer_canvas_area_import=True,
    )

    assert coordinator.active is False
    assert window.capture_tabs.currentWidget() is original_tab
    assert coordinator.current_store is not None
    assert coordinator.canvas_adapter.current_sample_id == ""
    coordinator.shutdown()


def test_goal_first_wizard_lets_annotation_import_supply_the_classes(
    qtbot,
    tmp_path: Path,
    monkeypatch,
) -> None:
    window = _main_window()
    qtbot.addWidget(window)
    coordinator = LearningWorkspaceCoordinator(window, workspace_root=tmp_path)
    handoffs: list[str] = []

    class AcceptedWizard(_VoiceInputOwnerStub):
        def __init__(self, **_kwargs) -> None:
            super().__init__()

        @staticmethod
        def exec() -> QDialog.DialogCode:
            return QDialog.DialogCode.Accepted

        @staticmethod
        def values() -> LearningDatasetWizardResult:
            return LearningDatasetWizardResult(
                name="Imported objects",
                task_ref="detection.axis_aligned_boxes.v1",
                source=DatasetSourceChoice.ANNOTATIONS,
                class_names=(),
            )

    monkeypatch.setattr(
        "learning_workspace.workflows.datasets.LearningDatasetWizard",
        AcceptedWizard,
    )
    monkeypatch.setattr(
        coordinator,
        "_choose_detection_annotation_import",
        lambda: handoffs.append(coordinator.current_store.draft_id),
    )

    coordinator._create_dataset()

    assert isinstance(coordinator.current_store, DetectionDraftStore)
    assert coordinator.current_store.list_classes() == ()
    assert handoffs == [coordinator.current_store.draft_id]
    coordinator.shutdown()


def test_learning_tab_exports_complete_project_snapshot_without_code(
    qtbot,
    tmp_path: Path,
    monkeypatch,
) -> None:
    project_path = tmp_path / "project.json"
    project_path.write_text("{}", encoding="utf-8")
    destination_parent = tmp_path / "exports"
    destination_parent.mkdir()
    window = _main_window()
    window.canvas_controller.current_project_file_path = str(project_path)
    window.unsaved_changes = False
    window.temporal_project_context_provider = lambda: SimpleNamespace(
        project_ref=str(project_path), project_generation=1)
    qtbot.addWidget(window)
    coordinator = LearningWorkspaceCoordinator(window, workspace_root=tmp_path)
    coordinator.activate()
    calls = []
    notices = []

    def export(project_file_path, scope_root, destination, *, checkpoint):
        checkpoint()
        calls.append((Path(project_file_path), Path(scope_root), Path(destination)))
        return FrozenProjectSnapshotBundle(
            directory=str(destination),
            project_path=str(Path(destination) / "project.json"),
            snapshot_manifest_path=str(Path(destination) / "snapshot-manifest.json"),
            project_digest="sha256:" + "1" * 64,
            snapshot_id="project-snapshot:test",
            modules=(),
            artifacts=(),
        )

    monkeypatch.setattr(
        QFileDialog,
        "getExistingDirectory",
        staticmethod(lambda *_args, **_kwargs: str(destination_parent)),
    )
    monkeypatch.setattr(
        "learning_workspace.workflows.model_delivery.export_learning_project_snapshot",
        export,
    )
    monkeypatch.setattr(
        notifications,
        "information",
        staticmethod(lambda *_args, **_kwargs: notices.append(_args[-1])),
    )

    assert coordinator.project_snapshot_action.isVisible() is False
    assert coordinator.project_snapshot_menu_action.isEnabled()
    coordinator.project_snapshot_menu_action.trigger()
    qtbot.waitUntil(
        lambda: (
            not coordinator._job_controller.is_running
            and coordinator.project_snapshot_menu_action.isEnabled()
        ),
        timeout=10_000,
    )

    assert coordinator.project_snapshot_action.objectName() == (
        "learningProjectSnapshotAction"
    )
    assert coordinator.project_snapshot_menu_action.isEnabled()
    coordinator._set_display_mode(LearningDisplayMode.ADVANCED, persist=False)
    assert coordinator.project_snapshot_action.isEnabled()
    assert calls[0][0] == project_path
    assert calls[0][1] == tmp_path
    assert calls[0][2].parent == destination_parent
    assert notices and "Снимок проекта создан" in notices[0]
    coordinator.shutdown()


def test_learning_tab_imports_selected_capture_frames_without_code(
    qtbot,
    tmp_path: Path,
    monkeypatch,
) -> None:
    database = tmp_path / "datasets" / "capture" / "draft.sqlite3"
    with ClassificationDraftStore.create(
        database,
        draft_id="dataset:capture-gui",
        name="Capture GUI",
    ):
        pass
    frames = (
        np.zeros((10, 16, 3), dtype=np.uint8),
        np.full((10, 16, 3), 255, dtype=np.uint8),
    )
    mapping = TimelineMappingService(
        timeline_id="timeline:capture-gui",
        timeline_revision=3,
        clips=(
            {
                "clip_id": "clip:capture-gui",
                "asset_id": "asset:capture-gui",
                "asset_revision_id": "asset-revision:capture-gui",
                "start_frame": 0,
                "end_frame": 1,
                "source_start_frame": 0,
                "frame_count": 2,
            },
        ),
    )
    frame_manager = SimpleNamespace(
        timeline_mapping_service=lambda: mapping,
        get_frame_timestamp=lambda _index: None,
        has_external_source=lambda: False,
        get_timeline_media_source_specs=lambda: (),
        get_captured_frame_array=lambda index, _color, **_identity: frames[index].copy(),
    )
    capture = SimpleNamespace(
        is_recording=lambda: False,
        get_frame_count=lambda: 2,
        get_current_frame_number=lambda: 0,
        get_selected_timeline_frame_ranges=lambda: ((0, 1),),
        temporal_source_service=CaptureTemporalSourceService(frame_manager),
    )
    window = _main_window()
    window.screen_capture_widget = capture
    qtbot.addWidget(window)
    coordinator = LearningWorkspaceCoordinator(window, workspace_root=tmp_path)
    coordinator.activate()

    class AcceptedCaptureDialog:
        def __init__(self, **_kwargs) -> None:
            pass

        @staticmethod
        def exec():
            return QDialog.DialogCode.Accepted

        @staticmethod
        def selection() -> CaptureImportSelection:
            return CaptureImportSelection(
                scope="selection",
                ranges=((0, 1),),
                stride=1,
            )

    monkeypatch.setattr(
        "learning_workspace.workflows.media_import.CaptureImportDialog",
        AcceptedCaptureDialog,
    )
    monkeypatch.setattr(
        QMessageBox,
        "question",
        staticmethod(lambda *_args, **_kwargs: QMessageBox.StandardButton.Yes),
    )

    monkeypatch.setattr(coordinator, "_show_operation_failure", pytest.fail)
    coordinator.capture_import_action.trigger()
    qtbot.waitUntil(
        lambda: coordinator._store is not None
        and coordinator._store.summary().sample_count == 2
        and not coordinator._job_controller.is_running,
        timeout=15_000,
    )

    assert coordinator.capture_import_action.objectName() == (
        "learningCaptureImportAction"
    )
    assert tuple(
        (tmp_path / "artifacts").glob(
            "datasets/capture-gui/imports/capture/*/manifest.json"
        )
    )
    assert all(
        sample.source_kind is MediaSourceKind.TIMELINE
        for sample in coordinator._store.list_samples(limit=10)
    )
    coordinator.shutdown()


def test_active_training_blocks_project_rename_but_terminal_run_does_not(
    qtbot,
    tmp_path: Path,
) -> None:
    project_id = "b6625cb8-13ba-4d96-aec2-fdc87f289f60"
    project_path = tmp_path / "project.json"
    project_path.write_text(
        json.dumps({"project_info": {"project_id": project_id}}),
        encoding="utf-8",
    )
    window = _main_window()
    window.canvas_controller.current_project_file_path = str(project_path)
    qtbot.addWidget(window)
    coordinator = LearningWorkspaceCoordinator(window, workspace_root=tmp_path)
    coordinator.activate()

    run_token = "1" * 32
    run_dir = tmp_path / "run_work" / run_token
    store = RunControlStore.create(
        run_dir / "control.sqlite3",
        run_id=f"run:{run_token}",
        experiment_id="experiment:project-operation",
        spec_ref="experiments/project-operation/spec.json",
        spec_digest="sha256:" + "1" * 64,
        attempt_id="attempt:project-operation",
    )
    identity = ProcessIdentity(
        birth=WindowsProcessBirth(pid=4321, process_create_time=1787479200.125),
        launch_nonce="launch:project-operation",
        attempt_id="attempt:project-operation",
    )
    store.activate_supervisor(
        identity,
        lease_nonce="lease:project-operation",
        owner_id="supervisor:project-operation",
    )
    admit_execution(store, "lease:project-operation")
    store.mark_training_started(lease_nonce="lease:project-operation")

    blocked = coordinator.project_operation_blocker("rename", str(project_path))

    assert blocked is not None
    assert "run:" in blocked
    store.complete(
        completion_permit(store, "lease:project-operation"),
        output_manifest_ref="experiments/project-operation/output.json",
        output_manifest_digest="sha256:" + "2" * 64,
    )
    assert coordinator.project_operation_blocker("rename", str(project_path)) is None
    coordinator.shutdown()


def test_learning_workspace_opens_detection_gui_on_the_existing_canvas(
    qtbot,
    tmp_path: Path,
) -> None:
    artifact_root = tmp_path / "artifacts"
    artifact_root.mkdir(parents=True)
    artifacts = ArtifactStore(artifact_root.resolve(strict=True))
    database = tmp_path / "datasets" / "detection" / "draft.sqlite3"
    with DetectionDraftStore.create(
        database,
        draft_id="dataset:detection-gui",
        name="Detection GUI",
    ) as store:
        revision = store.add_classes(
            (ImageClassDefinition("class:defect", "Defect", "#ef4444"),),
            expected_revision=store.revision,
        )
        store.add_samples(
            (_image_sample(tmp_path, artifacts, index=7),),
            expected_revision=revision,
        )
    window = _main_window()
    qtbot.addWidget(window)
    window.show()
    coordinator = LearningWorkspaceCoordinator(window, workspace_root=tmp_path)
    central = window.centralWidget()

    coordinator.activate()

    assert window.centralWidget() is central is window.canvas_workspace
    assert isinstance(coordinator.current_store, DetectionDraftStore)
    assert isinstance(coordinator.dataset_panel, DetectionDatasetPanel)
    assert coordinator.dataset_stack.currentWidget() is coordinator.detection_panel
    assert window.canvas_controller.document_tool_handler is None
    assert coordinator.canvas_adapter.current_sample_id == "sample:7"
    assert coordinator.training_panel.isVisibleTo(coordinator.learning_page)
    assert coordinator.training_panel.architecture_combo.currentData() == (
        "fasterrcnn_mobilenet_v3_large_320_fpn"
    )

    coordinator.deactivate()
    assert window.canvas_controller.document_tool_handler is None
    coordinator.shutdown()


def test_detection_panel_can_explicitly_open_and_advance_canvas_samples(
    qtbot,
    tmp_path: Path,
) -> None:
    artifacts = ArtifactStore(tmp_path / "artifacts")
    database = tmp_path / "datasets" / "detection-navigation" / "draft.sqlite3"
    with DetectionDraftStore.create(
        database,
        draft_id="dataset:detection-navigation",
        name="Detection navigation",
    ) as store:
        revision = store.add_classes(
            (ImageClassDefinition("class:defect", "Defect", "#ef4444"),),
            expected_revision=store.revision,
        )
        store.add_samples(
            (
                _image_sample(tmp_path, artifacts, index=70),
                _image_sample(tmp_path, artifacts, index=71),
            ),
            expected_revision=revision,
        )
    window = _main_window()
    qtbot.addWidget(window)
    coordinator = LearningWorkspaceCoordinator(window, workspace_root=tmp_path)
    coordinator.activate()
    panel = coordinator.detection_panel
    first = panel.model.ensure_sample_loaded("sample:70")
    panel.sample_view.setCurrentIndex(first)

    panel.open_on_canvas_button.click()

    assert coordinator.canvas_adapter.current_sample_id == "sample:70"
    panel.next_button.click()
    assert coordinator.canvas_adapter.current_sample_id == "sample:71"
    coordinator.shutdown()


def test_learning_workspace_opens_segmentation_gui_on_the_existing_canvas(
    qtbot,
    tmp_path: Path,
) -> None:
    artifact_root = tmp_path / "artifacts"
    artifact_root.mkdir(parents=True)
    artifacts = ArtifactStore(artifact_root.resolve(strict=True))
    database = tmp_path / "datasets" / "segmentation" / "draft.sqlite3"
    with SegmentationDraftStore.create(
        database,
        draft_id="dataset:segmentation-gui",
        name="Segmentation GUI",
    ) as store:
        revision = store.add_classes(
            (ImageClassDefinition("class:defect", "Defect", "#ef4444"),),
            expected_revision=store.revision,
        )
        store.add_samples(
            (_image_sample(tmp_path, artifacts, index=8),),
            expected_revision=revision,
        )
    window = _main_window()
    qtbot.addWidget(window)
    window.show()
    coordinator = LearningWorkspaceCoordinator(window, workspace_root=tmp_path)
    central = window.centralWidget()

    coordinator.activate()

    assert window.centralWidget() is central is window.canvas_workspace
    assert isinstance(coordinator.current_store, SegmentationDraftStore)
    assert isinstance(coordinator.dataset_panel, SegmentationDatasetPanel)
    assert coordinator.dataset_stack.currentWidget() is coordinator.segmentation_panel
    assert window.canvas_controller.document_tool_handler is None
    assert coordinator.canvas_adapter.current_sample_id == "sample:8"
    assert coordinator.training_panel.isVisibleTo(coordinator.learning_page)
    assert "сегментации" in coordinator.training_panel.title_label.text().lower()
    assert not coordinator.training_panel.start_button.isEnabled()

    coordinator.deactivate()
    assert window.canvas_controller.document_tool_handler is None
    coordinator.shutdown()


def test_classification_canvas_action_opens_current_selected_sample(qtbot, tmp_path):
    from application_test_lab.guided_tour.recording import image_digest
    artifacts = ArtifactStore(tmp_path / "artifacts")
    database = tmp_path / "datasets" / "classification-navigation" / "draft.sqlite3"
    with ClassificationDraftStore.create(database, draft_id="dataset:classification-navigation",
                                         name="Classification navigation") as store:
        store.add_samples((_image_sample(tmp_path, artifacts, index=70),
                           _image_sample(tmp_path, artifacts, index=71)),
                          expected_revision=store.revision)
    window = _main_window()
    qtbot.addWidget(window)
    coordinator = LearningWorkspaceCoordinator(window, workspace_root=tmp_path)
    try:
        coordinator.activate()
        panel = coordinator.classification_panel
        panel.sample_view.clearSelection()
        assert not panel.open_on_canvas_button.isEnabled()
        index = panel.model.ensure_sample_loaded("sample:70")
        panel.sample_view.selectionModel().setCurrentIndex(
            index, QItemSelectionModel.SelectionFlag.ClearAndSelect)
        assert panel.open_on_canvas_button.isEnabled()
        with qtbot.waitSignal(panel.sample_edit_requested) as emitted:
            panel.open_on_canvas_button.click()
        assert emitted.args == ["sample:70"]
        assert coordinator.canvas_adapter.current_sample_id == "sample:70"
        sample = coordinator.current_store.get_sample("sample:70")
        source = window.canvas_controller.image_source
        assert source.source_ref == sample.artifact_ref
        assert image_digest(source.image) == image_digest(QImage(str(artifacts.resolve_ref(sample.artifact_ref))))
        panel.sample_view.clearSelection()
        assert not panel.open_on_canvas_button.isEnabled()
    finally:
        coordinator.shutdown()


def test_dataset_thumbnail_cell_does_not_collapse_before_async_decode(
    qtbot, tmp_path: Path, monkeypatch,
) -> None:
    artifacts = ArtifactStore(tmp_path / "artifacts")
    with ClassificationDraftStore.create(
        tmp_path / "draft.sqlite3", draft_id="dataset:thumbnails", name="Thumbnails",
    ) as store:
        sample = _image_sample(tmp_path, artifacts, index=1, label_id=None)
        store.add_samples((sample,), expected_revision=store.revision)
        panel = ClassificationDatasetPanel()
        qtbot.addWidget(panel)
        # Hold decoding until Qt has laid out the initial empty DecorationRole.
        monkeypatch.setattr(panel.model, "_request_thumbnail", lambda _sample: None)
        panel.bind(store, artifacts)
        panel.resize(550, 700)
        panel.show()
        QApplication.processEvents()
        index = panel.model.index(0, 0)
        initial_rect = panel.sample_view.visualRect(index)
        assert initial_rect.height() >= panel.sample_view.iconSize().height()

        image = QImage(panel.sample_view.iconSize(), QImage.Format.Format_RGB32)
        image.fill(QColor("#336699"))
        panel.model._on_thumbnail_ready(
            panel.model.data(index, panel.model.DigestRole), image
        )
        for mode in (LearningDisplayMode.ADVANCED, LearningDisplayMode.SIMPLE):
            panel.set_display_mode(mode)
            QApplication.processEvents()
            assert panel.sample_view.visualRect(index).size() == initial_rect.size()
            assert not panel.model.data(index, Qt.ItemDataRole.DecorationRole).isNull()


def test_dataset_thumbnail_double_click_opens_separate_preview_without_canvas_change(
    qtbot,
    tmp_path: Path,
) -> None:
    artifacts = ArtifactStore(tmp_path / "artifacts")
    database = tmp_path / "datasets" / "preview-window" / "draft.sqlite3"
    with ClassificationDraftStore.create(
        database,
        draft_id="dataset:preview-window",
        name="Preview window",
    ) as store:
        store.add_classes(
            (ImageClassDefinition("class:item", "Item", "#3b82f6"),),
            expected_revision=store.revision,
        )
        store.add_samples(
            (
                _image_sample(
                    tmp_path,
                    artifacts,
                    index=62,
                    label_id="class:item",
                ),
                _image_sample(
                    tmp_path,
                    artifacts,
                    index=63,
                    label_id="class:item",
                ),
            ),
            expected_revision=store.revision,
        )

    window = _main_window()
    qtbot.addWidget(window)
    window.show()
    coordinator = LearningWorkspaceCoordinator(window, workspace_root=tmp_path)
    coordinator.activate()
    source_before = window.canvas_controller.image_source
    index = coordinator.dataset_panel.model.index(0, 0)

    coordinator.dataset_panel.sample_view.setCurrentIndex(index)
    assert window.canvas_controller.image_source is source_before

    coordinator.dataset_panel.sample_view.doubleClicked.emit(index)
    qtbot.waitUntil(lambda: len(coordinator._sample_preview_dialogs) == 1)

    dialog = next(iter(coordinator._sample_preview_dialogs))
    assert dialog.isVisible()
    assert dialog.sample_id == "sample:62"
    assert window.canvas_controller.image_source is source_before
    assert coordinator.classification_panel.sample_view.maximumHeight() == 600
    assert coordinator.detection_panel.sample_view.maximumHeight() == 600
    assert coordinator.segmentation_panel.sample_view.maximumHeight() == 600
    dialog.close()
    coordinator.shutdown()


def test_prompt_segmentation_publishes_reviewable_mask_before_ground_truth(
    qtbot,
    tmp_path: Path,
    monkeypatch,
) -> None:
    artifacts = ArtifactStore(tmp_path / "artifacts")
    database = tmp_path / "datasets" / "prompt-segmentation" / "draft.sqlite3"
    with SegmentationDraftStore.create(
        database,
        draft_id="dataset:prompt-segmentation",
        name="Prompt segmentation",
    ) as store:
        store.add_classes(
            (ImageClassDefinition("class:defect", "Defect", "#ef4444"),),
            expected_revision=store.revision,
        )
        store.add_samples(
            (_image_sample(tmp_path, artifacts, index=81),),
            expected_revision=store.revision,
        )
    torch_home = tmp_path / "managed-cache" / "torch"
    model_path = torch_home / "hub" / "checkpoints" / MOBILE_SAM_ASSET.filename
    model_path.parent.mkdir(parents=True)
    model_path.write_bytes(b"test checkpoint boundary")
    for dependency_target in ('learning_workspace.workflows.model_assets.managed_torch_home', 'learning_workspace.workflows.prompt_segmentation.managed_torch_home', 'learning_workspace.workflows.mask_propagation.managed_torch_home'):
        monkeypatch.setattr(
            dependency_target,
            lambda: torch_home,
        )
    for dependency_target in ('learning_workspace.workflows.model_assets.probe_prompt_segmentation_asset', 'learning_workspace.workflows.prompt_segmentation.probe_prompt_segmentation_asset'):
        monkeypatch.setattr(
            dependency_target,
            lambda _torch_home: {
                "status": "valid",
                "filename": MOBILE_SAM_ASSET.filename,
                "content_sha256": MOBILE_SAM_ASSET.digest,
            },
        )

    window = _main_window()
    qtbot.addWidget(window)
    window.show()
    coordinator = LearningWorkspaceCoordinator(window, workspace_root=tmp_path)
    coordinator.activate()
    store = coordinator.current_store
    assert isinstance(store, SegmentationDraftStore)
    coordinator._ml_runtime_status = "valid"
    coordinator.segmentation_panel.set_prompt_model_status(
        "valid",
        "MobileSAM test asset is ready",
    )
    monkeypatch.setattr(
        coordinator._runtime_dependency_service,
        "python_command_for_component",
        lambda _component: ("python",),
    )

    coordinator.segmentation_canvas.set_tool(PROMPT_POSITIVE_TOOL)
    coordinator.segmentation_canvas.handle_canvas_pointer_event(
        CanvasDocumentPointerEvent(
            phase=CanvasPointerPhase.PRESS,
            pane_id="primary",
            canvas_x=8.0,
            canvas_y=7.0,
            button=int(Qt.MouseButton.LeftButton.value),
            buttons=int(Qt.MouseButton.LeftButton.value),
            modifiers=0,
            source_revision=0,
            context_revision=0,
        )
    )
    assert coordinator.segmentation_panel.prompt_run_button.isEnabled()

    crop = BinaryInstanceMask.from_foreground_indices(
        width=4,
        height=3,
        indices=(0, 1, 4, 5, 9),
    )
    captured: dict[str, object] = {}

    def fake_worker(command, spec, token, operation):
        token.checkpoint()
        captured["command"] = command
        captured["spec"] = spec
        return {
            "format": PROMPT_SEGMENTATION_RESULT_FORMAT,
            "purpose": "human_reviewed_prompt_proposal",
            "model_asset_id": MOBILE_SAM_ASSET.asset_id,
            "model_digest": MOBILE_SAM_ASSET.digest,
            "provider_ref": MOBILE_SAM_ASSET.provider_ref,
            "image_path": spec["image_path"],
            "image_content_sha256": spec["image_content_sha256"],
            "width": spec["width"],
            "height": spec["height"],
            "device": "cpu",
            "confidence": 0.91,
            "mask": encode_instance_mask_transport(crop, origin_x=6, origin_y=5),
            "latency_ms": 12.5,
            "torch_version": "test",
            "ultralytics_version": "8.1.2",
        }

    monkeypatch.setattr(
        LearningWorkspaceCoordinator,
        "_inference_preview_job",
        staticmethod(fake_worker),
    )

    def capture_start(operation, execute, **kwargs) -> None:
        captured["operation"] = operation
        captured["context_revision"] = kwargs.get("context_revision")
        captured["resource"] = kwargs.get("resource")
        captured["result"] = execute(
            SimpleNamespace(generation=1),
            SimpleNamespace(checkpoint=lambda: None),
        )

    monkeypatch.setattr(coordinator._job_controller, "start", capture_start)
    revision_before = store.revision

    coordinator.dataset_scroll.ensureWidgetVisible(
        coordinator.segmentation_panel.prompt_run_button
    )
    QApplication.processEvents()
    qtbot.mouseClick(
        coordinator.segmentation_panel.prompt_run_button,
        Qt.MouseButton.LeftButton,
    )

    assert captured["operation"] == "learning.segmentation.prompt"
    assert captured["resource"].cleanup_complete is True
    spec = captured["spec"]
    assert spec["points"] == [[8.0, 7.0, 1]]
    assert spec["box"] is None
    assert spec["model_path"] == str(model_path.resolve(strict=True))
    coordinator._on_job_finished(_succeeded_job(captured))

    assert store.revision == revision_before
    assert store.list_instances("sample:81") == ()
    proposal_sets = list_segmentation_proposal_sets(
        artifacts,
        draft_id=store.draft_id,
    )
    assert len(proposal_sets) == 1
    assert proposal_sets[0].provider_ref == MOBILE_SAM_ASSET.provider_ref
    assert proposal_sets[0].parameters["points"] == [[8.0, 7.0, 1]]
    assert coordinator.segmentation_panel.proposal_list.count() == 1
    overlay = window.canvas_controller.projection_hub.published[
        SEGMENTATION_PROPOSAL_OVERLAY_ID
    ]
    assert len(overlay["masks"]) == 1

    qtbot.mouseClick(
        coordinator.segmentation_panel.proposal_accept_button,
        Qt.MouseButton.LeftButton,
    )

    instances = store.list_instances("sample:81")
    assert len(instances) == 1
    assert instances[0].source_kind is SegmentationSourceKind.ASSISTANT
    assert instances[0].mask.contains_pixel(6, 5)
    coordinator.shutdown()


def test_temporal_mask_propagation_publishes_reviewable_track_on_existing_canvas(
    qtbot,
    tmp_path: Path,
    monkeypatch,
) -> None:
    artifacts = ArtifactStore(tmp_path / "artifacts")
    raw_samples = tuple(
        _image_sample(tmp_path, artifacts, index=index) for index in (11, 12, 13)
    )
    split_group_id = "source-group:propagation-test"
    evidence = artifacts.write_json(
        "datasets/temporal-propagation/imports/capture/test/manifest.json",
        {
            "format": CAPTURE_DATASET_IMPORT_FORMAT,
            "dataset_id": "dataset:temporal-propagation",
            "timeline_id": "timeline:propagation-test",
            "timeline_revision": 3,
            "frames": [
                {
                    "entry_id": f"capture-frame:{index}",
                    "split_group_id": split_group_id,
                    "source_frame_ref": {
                        "asset_id": "asset:propagation-test",
                        "asset_revision_id": "asset-revision:propagation-test",
                        "source_frame_ordinal": ordinal,
                    },
                    "timeline_placement": {"timeline_frame_index": ordinal},
                    "media_ref": sample.artifact.artifact_ref,
                    "media_digest": sample.artifact.content_sha256,
                    "width": sample.width,
                    "height": sample.height,
                }
                for ordinal, (index, sample) in enumerate(
                    zip((11, 12, 13), raw_samples, strict=True)
                )
            ],
        },
        producer="test.temporal_mask_propagation",
    )
    samples = tuple(
        ImageSampleImport(
            sample_id=sample.sample_id,
            artifact=sample.artifact,
            width=sample.width,
            height=sample.height,
            original_name=sample.original_name,
            source_kind=MediaSourceKind.TIMELINE,
            source_ref=encode_source_evidence_link(
                evidence.artifact_ref,
                evidence.content_sha256,
                f"capture-frame:{index}",
                split_group_id,
            ),
        )
        for index, sample in zip((11, 12, 13), raw_samples, strict=True)
    )
    database = tmp_path / "datasets" / "temporal-propagation" / "draft.sqlite3"
    keyframe_mask = BinaryInstanceMask.from_foreground_indices(
        width=12,
        height=8,
        indices=(13, 14, 25, 26),
    )
    with SegmentationDraftStore.create(
        database,
        draft_id="dataset:temporal-propagation",
        name="Temporal propagation",
    ) as store:
        store.add_classes(
            (ImageClassDefinition("class:defect", "Defect", "#ef4444"),),
            expected_revision=store.revision,
        )
        store.add_samples(samples, expected_revision=store.revision)
        store.add_instance(
            NewSegmentationInstance(
                instance_id="instance:propagation-keyframe",
                sample_id="sample:11",
                class_id="class:defect",
                mask=keyframe_mask,
            ),
            expected_revision=store.revision,
        )

    window = _main_window()
    qtbot.addWidget(window)
    window.show()
    coordinator = LearningWorkspaceCoordinator(window, workspace_root=tmp_path)
    coordinator.activate()
    store = coordinator.current_store
    assert isinstance(store, SegmentationDraftStore)
    coordinator.segmentation_canvas.select_instance("instance:propagation-keyframe")
    coordinator._refresh_mask_propagation_context()
    assert coordinator.segmentation_panel.mask_propagation_run_button.isEnabled()
    revision_before = store.revision

    def fake_step(_source_path, _target_path, source_mask, *, parameters):
        assert parameters
        return MaskPropagationStepResult(
            mask=source_mask,
            step_confidence=0.9,
            forward_backward_consistency=0.95,
            valid_mapping_ratio=1.0,
            area_ratio=1.0,
            source_area=source_mask.area,
            target_area=source_mask.area,
            latency_ms=2.5,
            opencv_version="test",
        )

    monkeypatch.setattr(
        "learning_workspace.workflows.mask_propagation_jobs.propagate_mask_step",
        fake_step,
    )
    captured: dict[str, object] = {}

    def capture_start(operation, execute, **kwargs) -> None:
        captured["operation"] = operation
        captured["context_revision"] = kwargs.get("context_revision")
        captured["result"] = execute(
            None,
            SimpleNamespace(checkpoint=lambda: None),
        )

    monkeypatch.setattr(coordinator._job_controller, "start", capture_start)
    coordinator.dataset_scroll.ensureWidgetVisible(
        coordinator.segmentation_panel.mask_propagation_run_button
    )
    QApplication.processEvents()
    qtbot.mouseClick(
        coordinator.segmentation_panel.mask_propagation_run_button,
        Qt.MouseButton.LeftButton,
    )
    assert captured["operation"] == "learning.segmentation.mask-propagation"
    coordinator._on_job_finished(_succeeded_job(captured))

    assert store.revision == revision_before
    assert store.list_instances("sample:12") == ()
    assert store.list_instances("sample:13") == ()
    proposal_sets = list_segmentation_proposal_sets(
        artifacts,
        draft_id=store.draft_id,
    )
    assert len(proposal_sets) == 2
    assert {item.model_id for item in proposal_sets} == {MASK_PROPAGATION_MODEL_ID}
    assert {item.provider_ref for item in proposal_sets} == {
        MASK_PROPAGATION_PROVIDER_REF
    }
    assert len({item.parameters["proposal_track_id"] for item in proposal_sets}) == 1
    assert sorted(item.parameters["step_index"] for item in proposal_sets) == [1, 2]
    assert coordinator.canvas_adapter.current_sample_id == "sample:12"
    assert coordinator.segmentation_panel.proposal_list.count() == 1

    qtbot.mouseClick(
        coordinator.segmentation_panel.proposal_accept_button,
        Qt.MouseButton.LeftButton,
    )
    accepted = store.list_instances("sample:12")
    assert len(accepted) == 1
    assert accepted[0].source_kind is SegmentationSourceKind.ASSISTANT
    assert store.list_instances("sample:13") == ()
    coordinator.shutdown()


def test_learning_workspace_installs_exact_weights_in_the_managed_torch_cache(
    qtbot,
    tmp_path: Path,
    monkeypatch,
) -> None:
    content = b"verified GUI-installed weights"
    asset = TorchVisionWeightAsset(
        asset_id="torchvision.test.gui",
        task_ref=CLASSIFICATION_TASK_REF,
        architecture="mobilenet_v3_small",
        display_name="Test MobileNet weights",
        training_dataset="Test dataset",
        url="https://download.example.test/test-gui-weights.pth",
        filename="test-gui-weights.pth",
        size_bytes=len(content),
        sha256=hashlib.sha256(content).hexdigest(),
        documentation_url="https://docs.example.test/model",
        terms_url="https://docs.example.test/terms",
    )
    torch_home = tmp_path / "managed-cache" / "torch"

    monkeypatch.setattr(
        "learning_workspace.workflows.model_assets.training_model_asset",
        lambda _task_ref, _architecture: asset,
    )
    monkeypatch.setattr(
        "learning_workspace.training_panel.training_model_asset",
        lambda _task_ref, _architecture: asset,
    )
    for dependency_target in ('learning_workspace.workflows.model_assets.managed_torch_home', 'learning_workspace.workflows.prompt_segmentation.managed_torch_home', 'learning_workspace.workflows.mask_propagation.managed_torch_home'):
        monkeypatch.setattr(
            dependency_target,
            lambda: torch_home,
        )

    progress: list[tuple[int, int]] = []

    def download(**kwargs) -> None:
        kwargs["cancellation_callback"]()
        destination = Path(kwargs["destination"])
        destination.write_bytes(content)
        kwargs["progress_callback"](
            kwargs["label"],
            len(content),
            len(content),
        )
        progress.append((len(content), len(content)))

    monkeypatch.setattr(
        "learning_workspace.workflows.model_assets.download_url_to_file",
        download,
    )
    window = _main_window()
    qtbot.addWidget(window)
    coordinator = LearningWorkspaceCoordinator(window, workspace_root=tmp_path)
    reprobes: list[bool] = []
    monkeypatch.setattr(
        coordinator,
        "_request_training_environment_probe",
        lambda *_args: reprobes.append(True),
    )

    coordinator._start_pretrained_weights_install(
        asset.task_ref,
        asset.architecture,
    )
    qtbot.waitUntil(
        lambda: not coordinator._job_controller.is_running,
        timeout=5000,
    )

    expected = weight_checkpoint_path(asset, torch_home / "hub")
    assert expected.read_bytes() == content
    assert progress == [(len(content), len(content))]
    assert reprobes == [True]
    assert coordinator.training_panel.pretrained_checkbox.isChecked() is True
    assert "обучение не запущено" in (
        coordinator.training_panel.environment_status_label.text()
    )
    coordinator.shutdown()


def test_cancelled_weight_install_reprobes_the_committed_state(
    qtbot,
    tmp_path: Path,
    monkeypatch,
) -> None:
    window = _main_window()
    qtbot.addWidget(window)
    coordinator = LearningWorkspaceCoordinator(window, workspace_root=tmp_path)
    reprobes: list[bool] = []
    monkeypatch.setattr(
        coordinator,
        "_request_training_environment_probe",
        lambda *_args: reprobes.append(True),
    )

    coordinator._finish_pretrained_weights_install(
        SimpleNamespace(status=JobStatus.CANCELLED, error=None)
    )

    assert reprobes == [True]
    message = coordinator.training_panel.environment_status_label.text()
    assert "файл мог успеть" in message
    assert "обучение не запущено" in message
    coordinator.shutdown()


def test_classification_panel_bulk_label_has_native_undo_redo(
    qtbot,
    tmp_path: Path,
) -> None:
    artifact_root = tmp_path / "artifacts"
    artifact_root.mkdir()
    artifacts = ArtifactStore(artifact_root.resolve(strict=True))
    store = ClassificationDraftStore.create(
        tmp_path / "draft.sqlite3",
        draft_id="dataset:panel",
        name="Panel",
    )
    store.add_classes(
        (ImageClassDefinition("class:cat", "Cat", "#ef4444"),),
        expected_revision=store.revision,
    )
    store.add_samples(
        (
            _image_sample(tmp_path, artifacts, index=1),
            _image_sample(tmp_path, artifacts, index=2),
        ),
        expected_revision=store.revision,
    )
    panel = ClassificationDatasetPanel()
    qtbot.addWidget(panel)
    panel.bind(store, artifacts)
    selection = panel.sample_view.selectionModel()
    selection.select(
        panel.model.index(0, 0),
        QItemSelectionModel.SelectionFlag.Select,
    )
    selection.select(
        panel.model.index(1, 0),
        QItemSelectionModel.SelectionFlag.Select,
    )

    panel._assign_class("class:cat")
    assert store.summary().labeled_sample_count == 2
    assert panel.undo_stack.canUndo()

    panel.undo_stack.undo()
    assert store.summary().labeled_sample_count == 0
    panel.undo_stack.redo()
    assert store.summary().labeled_sample_count == 2
    store.close()


def test_training_panel_builds_request_only_for_ready_dataset(
    qtbot,
    tmp_path: Path,
) -> None:
    artifact_root = tmp_path / "artifacts"
    artifact_root.mkdir()
    artifacts = ArtifactStore(artifact_root.resolve(strict=True))
    store = ClassificationDraftStore.create(
        tmp_path / "draft.sqlite3",
        draft_id="dataset:training-panel",
        name="Training panel",
    )
    store.add_classes(
        (
            ImageClassDefinition("class:cat", "Cat", "#ef4444"),
            ImageClassDefinition("class:dog", "Dog", "#3b82f6"),
        ),
        expected_revision=store.revision,
    )
    store.add_samples(
        (
            _image_sample(tmp_path, artifacts, index=1, label_id="class:cat"),
            _image_sample(tmp_path, artifacts, index=2, label_id="class:cat"),
            _image_sample(tmp_path, artifacts, index=3, label_id="class:dog"),
            _image_sample(tmp_path, artifacts, index=4, label_id="class:dog"),
        ),
        expected_revision=store.revision,
    )
    panel = ImageTrainingPanel()
    qtbot.addWidget(panel)
    assert panel.application_profile_button.minimumHeight() >= 32
    dependency_requests: list[str] = []
    weight_install_requests: list[tuple[str, str]] = []
    weight_cancel_requests: list[bool] = []
    panel.runtime_dependencies_requested.connect(dependency_requests.append)
    panel.pretrained_weights_install_requested.connect(
        lambda task_ref, architecture: weight_install_requests.append(
            (task_ref, architecture)
        )
    )
    panel.pretrained_weights_cancel_requested.connect(
        lambda: weight_cancel_requests.append(True)
    )
    panel.bind(store, artifacts)
    panel.set_runtime_dependency_status(
        "missing",
        "ML dependencies are missing",
        repair_available=True,
    )
    emitted: list[object] = []
    panel.training_requested.connect(emitted.append)

    assert panel.readiness().can_start is False
    assert "датасет готов" in panel.readiness_label.text().lower()
    assert not panel.environment_repair_button.isVisible()
    assert panel.start_button.isEnabled()
    panel.start_button.click()
    assert dependency_requests == ["ml.runtime"]

    _mark_training_environment_ready(panel)
    assert panel.readiness().can_start is True

    panel.device_combo.setCurrentIndex(panel.device_combo.findData("cuda"))
    assert panel.readiness().can_start is False
    panel.environment_repair_button.click()
    assert panel.device_combo.currentData() == "cpu"
    assert panel.readiness().can_start is True

    _mark_training_environment_ready(panel, weights_status="missing")
    assert panel.readiness().can_start is False
    assert panel.pretrained_checkbox.isChecked() is True
    assert panel.environment_repair_button.text().startswith("Установить веса ·")
    assert "ImageNet-1K" in panel.pretrained_weights_details_label.text()
    panel.environment_repair_button.click()
    assert weight_install_requests == [
        ("classification.single_label.v1", "mobilenet_v3_small")
    ]
    assert panel.pretrained_checkbox.isChecked() is True

    panel.set_pretrained_weights_download_busy(
        "classification.single_label.v1",
        "mobilenet_v3_small",
    )
    panel.set_pretrained_weights_download_progress(
        "classification.single_label.v1",
        "mobilenet_v3_small",
        5_153_276,
        10_306_551,
    )
    assert panel.environment_repair_button.text() == "Отменить загрузку"
    assert panel.environment_repair_button.isEnabled()
    assert "50%" in panel.environment_status_label.text()
    assert panel.start_button.isEnabled() is False
    panel.environment_repair_button.click()
    assert weight_cancel_requests == [True]
    assert panel.pretrained_checkbox.isChecked() is True
    assert emitted == []

    panel.set_pretrained_weights_download_finished("Веса установлены.")
    _mark_training_environment_ready(panel, weights_status="valid")
    assert panel.readiness().can_start is True
    panel.set_display_mode(LearningDisplayMode.ADVANCED)
    panel.executor_combo.setCurrentIndex(panel.executor_combo.findData("ray"))
    panel.ray_dashboard_edit.setText("https://ray-head:8265")
    panel.ray_auth_token_edit.setText(str(tmp_path / "ray.token"))
    panel.ray_local_exchange_edit.setText(str(tmp_path / "ray-exchange"))
    panel.ray_cluster_exchange_edit.setText("/mnt/screph-training")
    panel.ray_storage_edit.setText("s3://test-bucket/ray-train")
    panel.ray_workers_spin.setValue(3)
    panel.ray_gpu_checkbox.setChecked(False)
    assert panel.ray_options.isVisibleTo(panel)
    assert "пакету × числу процессов" in panel.ray_capability_label.text()
    assert panel.readiness().can_start is True
    panel.start_button.click()

    assert len(emitted) == 1
    request = emitted[0]
    assert request.draft_id == "dataset:training-panel"
    assert request.task_ref == "classification.single_label.v1"
    assert request.expected_revision == store.revision
    assert request.architecture == "mobilenet_v3_small"
    assert request.pretrained is True
    assert request.execution.executor == "ray"
    assert request.execution.ray_auth_token_path == str(tmp_path / "ray.token")
    assert request.execution.ray_num_workers == 3
    assert request.execution.ray_use_gpu is False
    store.close()


def test_training_panel_blocks_class_without_active_images(
    qtbot,
    tmp_path: Path,
) -> None:
    artifact_root = tmp_path / "artifacts"
    artifact_root.mkdir()
    artifacts = ArtifactStore(artifact_root.resolve(strict=True))
    store = ClassificationDraftStore.create(
        tmp_path / "draft.sqlite3",
        draft_id="dataset:training-panel-empty-class",
        name="Training panel empty class",
    )
    store.add_classes(
        (
            ImageClassDefinition("class:cat", "Cat", "#ef4444"),
            ImageClassDefinition("class:dog", "Dog", "#3b82f6"),
        ),
        expected_revision=store.revision,
    )
    store.add_samples(
        (
            _image_sample(tmp_path, artifacts, index=1, label_id="class:cat"),
            _image_sample(tmp_path, artifacts, index=2, label_id="class:cat"),
        ),
        expected_revision=store.revision,
    )
    panel = ImageTrainingPanel()
    qtbot.addWidget(panel)
    panel.bind(store, artifacts)

    readiness = panel.readiness()

    assert readiness.can_start is False
    assert any(
        "Добавьте хотя бы одно изображение в каждый класс: Dog." == blocker
        for blocker in readiness.blockers
    )
    store.close()


def test_successful_training_blocks_only_the_unchanged_inputs(
    qtbot,
    tmp_path: Path,
) -> None:
    artifacts = ArtifactStore(tmp_path / "artifacts")
    store = ClassificationDraftStore.create(
        tmp_path / "repeat-training.sqlite3",
        draft_id="dataset:repeat-training",
        name="Repeat training",
    )
    store.add_classes(
        (
            ImageClassDefinition("class:cat", "Cat", "#ef4444"),
            ImageClassDefinition("class:dog", "Dog", "#3b82f6"),
        ),
        expected_revision=store.revision,
    )
    store.add_samples(
        (
            _image_sample(tmp_path, artifacts, index=61, label_id="class:cat"),
            _image_sample(tmp_path, artifacts, index=62, label_id="class:cat"),
            _image_sample(tmp_path, artifacts, index=63, label_id="class:dog"),
            _image_sample(tmp_path, artifacts, index=64, label_id="class:dog"),
        ),
        expected_revision=store.revision,
    )
    panel = ImageTrainingPanel()
    qtbot.addWidget(panel)
    panel.bind(store, artifacts)
    panel.set_display_mode(LearningDisplayMode.ADVANCED)
    _mark_training_environment_ready(panel)
    emitted: list[object] = []
    panel.training_requested.connect(emitted.append)
    panel.start_button.click()
    assert len(emitted) == 1
    request = emitted[0]

    candidate_record = artifacts.write_json(
        "experiments/runs/repeat-training/candidate-model.json",
        {
            "format": CANDIDATE_FORMAT,
            "run_id": "run:repeat-training",
            "task_ref": request.task_ref,
            "architecture": request.architecture,
            "pretrained": request.pretrained,
            "recipe": {
                "draft_id": request.draft_id,
                "draft_revision": request.expected_revision,
                "epochs": request.epochs,
                "batch_size": request.batch_size,
                "learning_rate": request.learning_rate,
                "image_size": request.image_size,
                "validation_fraction": request.validation_fraction,
                "test_fraction": request.test_fraction,
                "seed": request.seed,
                "augmentation": request.augmentation,
                "requested_device": request.device,
            },
            "execution": {
                "executor": "local",
                "world_size": 1,
                "batch_size_semantics": "per_worker",
                "per_worker_batch_size": request.batch_size,
                "effective_global_batch_size": request.batch_size,
            },
        },
        producer="test.learning_workspace",
    )
    candidate = TrainingRunResult(
        run_id="run:repeat-training",
        experiment_spec_ref="experiments/runs/repeat-training/spec.json",
        experiment_spec_digest="sha256:" + "1" * 64,
        dataset_version_ref="datasets/repeat-training/version.json",
        dataset_version_digest="sha256:" + "2" * 64,
        parent_dataset_version_ref=None,
        dataset_version_diff_ref=None,
        dataset_version_diff_digest=None,
        version_diff_summary=(),
        checkpoint_ref="experiments/runs/repeat-training/model.pt",
        checkpoint_digest="sha256:" + "3" * 64,
        metrics_ref="experiments/runs/repeat-training/metrics.json",
        metrics_digest="sha256:" + "4" * 64,
        candidate_manifest_ref=candidate_record.artifact_ref,
        candidate_manifest_digest=candidate_record.content_sha256,
        metrics=(),
        execution=(),
    )

    panel.set_candidate(candidate)
    assert panel.start_button.isEnabled()
    assert not panel.completed_training_status_label.isVisible()

    panel.set_completed_training(candidate)
    assert not panel.start_button.isEnabled()
    assert panel.completed_training_status_label.isVisibleTo(panel)
    assert "уже успешно завершено" in (
        panel.completed_training_status_label.text()
    )
    assert "измените данные или параметры" in panel.start_button.toolTip().lower()
    panel.start_button.click()
    assert len(emitted) == 1

    panel.epochs_spin.setValue(request.epochs + 1)
    assert panel.start_button.isEnabled()
    assert not panel.completed_training_status_label.isVisible()
    assert panel.next_step_title_label.text() == "Данные или настройки изменены"
    panel.start_button.click()
    assert len(emitted) == 2

    panel.epochs_spin.setValue(request.epochs)
    assert not panel.start_button.isEnabled()
    store.add_samples(
        (
            _image_sample(
                tmp_path,
                artifacts,
                index=65,
                label_id="class:cat",
            ),
        ),
        expected_revision=store.revision,
    )
    panel.refresh_readiness()
    assert panel.start_button.isEnabled()
    assert not panel.completed_training_status_label.isVisible()
    store.close()


def test_training_panel_builds_detection_request_from_gui(
    qtbot,
    tmp_path: Path,
) -> None:
    artifacts = ArtifactStore(tmp_path / "artifacts")
    store = DetectionDraftStore.create(
        tmp_path / "detection-training.sqlite3",
        draft_id="dataset:detection-training-panel",
        name="Detection training panel",
    )
    store.add_classes(
        (ImageClassDefinition("class:defect", "Defect", "#ef4444"),),
        expected_revision=store.revision,
    )
    samples = tuple(
        _image_sample(tmp_path, artifacts, index=index) for index in range(10, 14)
    )
    store.add_samples(samples, expected_revision=store.revision)
    for index in range(10, 14):
        store.add_object(
            NewDetectionObject(
                object_id=f"object:{index}",
                sample_id=f"sample:{index}",
                class_id="class:defect",
                bounds=GeometryBounds.from_xywh(1, 1, 6, 5),
            ),
            expected_revision=store.revision,
        )
    panel = ImageTrainingPanel()
    qtbot.addWidget(panel)
    panel.bind(store, artifacts)
    emitted = []
    panel.training_requested.connect(emitted.append)

    _mark_training_environment_ready(panel)
    assert panel.readiness().can_start is True
    panel.executor_combo.setCurrentIndex(panel.executor_combo.findData("ray"))
    panel.ray_dashboard_edit.setText("https://ray-head:8265")
    panel.ray_local_exchange_edit.setText(str(tmp_path / "ray-exchange"))
    panel.ray_cluster_exchange_edit.setText("/mnt/screph-training")
    panel.ray_storage_edit.setText("s3://test-bucket/ray-train")
    distributed_readiness = panel.readiness()
    assert distributed_readiness.can_start is False
    assert any(
        "только classification" in blocker for blocker in distributed_readiness.blockers
    )
    panel.executor_combo.setCurrentIndex(panel.executor_combo.findData("local"))
    assert panel.readiness().can_start is True
    panel.start_button.click()

    assert len(emitted) == 1
    request = emitted[0]
    assert request.task_ref == "detection.axis_aligned_boxes.v1"
    assert request.architecture == "fasterrcnn_mobilenet_v3_large_320_fpn"
    assert request.batch_size == 2
    assert request.image_size == 320
    store.close()


def test_training_panel_explains_correlated_capture_split_blocker(
    qtbot,
    tmp_path: Path,
) -> None:
    artifacts = ArtifactStore(tmp_path / "artifacts")
    evidence = artifacts.write_json(
        "datasets/training-panel/imports/capture/evidence.json",
        {"format": "test.capture-evidence.v1"},
        producer="test.learning_workspace",
    )
    store = ClassificationDraftStore.create(
        tmp_path / "capture-training.sqlite3",
        draft_id="dataset:capture-training-panel",
        name="Capture training panel",
    )
    store.add_classes(
        (
            ImageClassDefinition("class:cat", "Cat", "#ef4444"),
            ImageClassDefinition("class:dog", "Dog", "#3b82f6"),
        ),
        expected_revision=store.revision,
    )
    samples = []
    for index, class_id in enumerate(
        ("class:cat", "class:cat", "class:dog", "class:dog"),
        start=30,
    ):
        samples.append(
            _image_sample(
                tmp_path,
                artifacts,
                index=index,
                label_id=class_id,
                source_kind=MediaSourceKind.TIMELINE,
                source_ref=encode_source_evidence_link(
                    evidence.artifact_ref,
                    evidence.content_sha256,
                    f"source-entry:{index}",
                    "source-group:one-capture-asset",
                ),
            )
        )
    store.add_samples(samples, expected_revision=store.revision)
    panel = ImageTrainingPanel()
    qtbot.addWidget(panel)
    panel.bind(store, artifacts)
    _mark_training_environment_ready(panel)

    readiness = panel.readiness()

    assert readiness.can_start is False
    assert any("независимых" in blocker for blocker in readiness.blockers)
    store.close()


def test_training_panel_requires_confirmation_after_input_preview(qtbot) -> None:
    panel = ImageTrainingPanel()
    qtbot.addWidget(panel)
    continued = []
    variants = []
    previous = []
    following = []
    panel.training_continue_requested.connect(lambda: continued.append(True))
    panel.preprocessing_preview_variant_requested.connect(lambda: variants.append(True))
    panel.preprocessing_preview_previous_requested.connect(
        lambda: previous.append(True)
    )
    panel.preprocessing_preview_next_requested.connect(lambda: following.append(True))

    panel.set_running(True)
    panel.set_preprocessing_preview(
        position=2,
        total=4,
        sample_id="sample:preview",
        summary="seed 42 · exact tensor",
    )

    group = panel.findChild(QWidget, "learningPreprocessingPreviewGroup")
    assert group is not None
    assert "того же TorchVision pipeline" in (
        panel.preprocessing_explanation_label.text()
    )
    assert not panel.start_button.isEnabled()
    assert panel.training_continue_button.isEnabled()
    assert panel.preprocessing_previous_button.isEnabled()
    assert panel.preprocessing_next_button.isEnabled()
    panel.preprocessing_previous_button.click()
    panel.preprocessing_next_button.click()
    panel.preprocessing_variant_button.click()
    panel.training_continue_button.click()

    assert previous == [True]
    assert following == [True]
    assert variants == [True]
    assert continued == [True]


def test_training_panel_exposes_resumable_interrupted_run(qtbot) -> None:
    panel = ImageTrainingPanel()
    qtbot.addWidget(panel)
    requested = []
    panel.training_resume_requested.connect(lambda: requested.append(True))

    panel.set_interrupted_run(
        InterruptedTrainingRun(
            run_id="run:interrupted",
            task_ref="classification.single_label.v1",
            reason="process_missing",
            completed_epoch=3,
            total_epochs=10,
            can_resume=True,
        )
    )

    assert panel.recovery_group.isVisibleTo(panel)
    assert panel.resume_button.isEnabled()
    assert "4" in panel.resume_button.text()
    panel.resume_button.click()
    assert requested == [True]

    panel.set_running(True)
    assert not panel.recovery_group.isVisible()


def test_training_panel_shows_run_history_and_selected_details(qtbot) -> None:
    panel = ImageTrainingPanel()
    qtbot.addWidget(panel)
    panel.workspace_tabs.setCurrentWidget(panel.results_scroll)
    requested_snapshots = []
    requested_runtimes = []
    requested_comparisons = []
    panel.run_snapshot_requested.connect(requested_snapshots.append)
    panel.run_runtime_requested.connect(requested_runtimes.append)
    panel.run_comparison_requested.connect(requested_comparisons.append)
    panel.set_run_history(
        (
            TrainingRunSummary(
                run_id="run:new",
                task_ref="detection.axis_aligned_boxes.v1",
                architecture="fasterrcnn_mobilenet_v3_large_320_fpn",
                executor="local",
                state="interrupted",
                attempt_number=2,
                completed_epoch=4,
                total_epochs=10,
                updated_at="2026-08-24T12:00:00Z",
                can_resume=True,
                snapshot_available=True,
            ),
            TrainingRunSummary(
                run_id="run:old",
                task_ref="classification.single_label.v1",
                architecture="mobilenet_v3_small",
                executor="local",
                state="completed",
                attempt_number=1,
                completed_epoch=10,
                total_epochs=10,
                updated_at="2026-08-23T12:00:00Z",
                can_resume=False,
                snapshot_available=True,
            ),
            TrainingRunSummary(
                run_id="run:older",
                task_ref="classification.single_label.v1",
                architecture="resnet18",
                executor="ray",
                state="completed",
                attempt_number=1,
                completed_epoch=10,
                total_epochs=10,
                updated_at="2026-08-22T12:00:00Z",
                can_resume=False,
                snapshot_available=False,
            ),
        )
    )

    assert panel.run_history_table.rowCount() == 3
    assert panel.run_history_table.item(0, 0).text() == "Прерван"
    assert panel.run_history_table.item(0, 2).text() == "Этот компьютер"
    assert panel.run_history_table.item(0, 4).text() == "4 / 10"
    assert "run:new" in panel.run_history_details_label.text()
    assert "доступно продолжение" in panel.run_history_details_label.text()
    panel.run_history_table.setCurrentCell(1, 0)
    assert "run:old" in panel.run_history_details_label.text()
    assert panel.run_snapshot_button.isEnabled()
    assert panel.run_runtime_button.isEnabled()
    panel.run_snapshot_button.click()
    panel.run_runtime_button.click()
    assert requested_snapshots[0].run_id == "run:old"
    assert requested_runtimes[0].run_id == "run:old"
    panel.run_history_table.setCurrentCell(2, 0)
    assert panel.run_history_table.item(2, 2).text() == "Ray-кластер"
    assert not panel.run_snapshot_button.isEnabled()
    assert not panel.run_runtime_button.isEnabled()
    assert "TrainingResultManifest" in panel.run_snapshot_button.toolTip()
    assert "RunControlStore" in panel.run_runtime_button.toolTip()
    assert panel.run_comparison_left_combo.count() == 2
    assert panel.run_comparison_right_combo.count() == 2
    assert panel.run_comparison_button.isEnabled()
    panel.run_comparison_button.click()
    assert tuple(item.run_id for item in requested_comparisons[0]) == (
        "run:old",
        "run:older",
    )

    panel.set_run_comparison(
        TrainingRunComparison(
            left_run_id="run:old",
            right_run_id="run:older",
            compatibility="comparable",
            reason_code="comparable",
            primary_metric_ref="metric:accuracy",
            preferred_run_id="run:older",
            metrics=(
                RunMetricComparison(
                    metric_ref="metric:accuracy",
                    left_value=0.8,
                    right_value=0.85,
                    delta=0.05,
                ),
            ),
        )
    )

    assert panel.run_comparison_group.isVisibleTo(panel)
    assert "основной метрике" in panel.run_comparison_status_label.text()
    assert panel.run_comparison_table.item(0, 1).text() == "80.00%"
    assert panel.run_comparison_table.item(0, 3).text() == "+5.00 п.п."


def test_training_history_opens_exact_run_in_runtime(
    tmp_path,
    qtbot,
    monkeypatch,
) -> None:
    from learning_workspace import training_runtime_launcher

    window = _main_window()
    qtbot.addWidget(window)
    window.temporal_project_context_provider = lambda: SimpleNamespace(
        project_ref="project:learning-runtime",
        project_generation=7,
    )
    coordinator = LearningWorkspaceCoordinator(window, workspace_root=tmp_path)
    observer_ref = object()
    captured = {}

    class _TrainingControllerStub:
        def training_run_observer_ref(
            self,
            run_id,
            *,
            project_id,
            project_revision,
        ):
            captured["build"] = (
                run_id,
                project_id,
                project_revision,
            )
            return observer_ref

        def describe_shutdown_tasks(self):
            # Closing the window asks about work of this process; there is none.
            return []

    runtime_window = object()

    def _open_runtime(**kwargs):
        captured["open"] = kwargs
        return runtime_window

    monkeypatch.setattr(
        training_runtime_launcher,
        "open_training_run_run_inspection",
        _open_runtime,
    )
    coordinator._training_controller = _TrainingControllerStub()
    summary = TrainingRunSummary(
        run_id="run:" + "a" * 32,
        task_ref="classification.single_label.v1",
        architecture="mobilenet_v3_small",
        executor="local",
        state="running",
        attempt_number=1,
        completed_epoch=2,
        total_epochs=5,
        updated_at="2026-08-27T12:00:00Z",
        can_resume=False,
        snapshot_available=True,
    )
    coordinator.training_panel.set_run_history((summary,))
    coordinator.training_panel.run_runtime_button.click()

    assert captured["build"] == (
        summary.run_id,
        "project:learning-runtime",
        "generation:7",
    )
    assert captured["open"] == {
        "observer_ref": observer_ref,
        "project_id": "project:learning-runtime",
        "project_revision": "generation:7",
        "main_window": window,
        "parent": window,
    }
    assert summary.run_id in window.statusBar().currentMessage()


def test_training_controller_builds_exact_runtime_observer_ref(tmp_path) -> None:
    run_token = "b" * 32
    run_id = f"run:{run_token}"
    artifacts = ArtifactStore(tmp_path / "artifacts")
    experiment = artifacts.write_json(
        f"experiments/runs/{run_token}/experiment-spec.json",
        {
            "experiment_id": "experiment:learning-runtime",
            "run_id": run_id,
            "task_ref": "classification.single_label.v1",
            "recipe": {"epochs": 3},
        },
        producer="tests.learning-runtime",
    )
    run_dir = tmp_path / "run_work" / run_token
    run_dir.mkdir(parents=True)
    RunControlStore.create(
        run_dir / "control.sqlite3",
        run_id=run_id,
        experiment_id="experiment:learning-runtime",
        spec_ref=experiment.artifact_ref,
        spec_digest=experiment.content_sha256,
        attempt_id="attempt:learning-runtime",
    )
    controller = ImageTrainingController(workspace_root=tmp_path)
    try:
        observer_ref = controller.training_run_observer_ref(
            run_id,
            project_id="project:learning-runtime",
            project_revision="generation:4",
        )
    finally:
        controller.shutdown()

    assert observer_ref.control_database_path == str(
        (run_dir / "control.sqlite3").resolve()
    )
    assert observer_ref.run_id == run_id
    assert observer_ref.spec_digest == experiment.content_sha256
    assert observer_ref.project_revision == "generation:4"


def test_training_panel_creates_one_correction_request_for_the_error_queue(
    qtbot,
) -> None:
    panel = ImageTrainingPanel()
    qtbot.addWidget(panel)
    candidate = SimpleNamespace(
        run_id="run:error-gallery",
        version_diff_summary=(),
    )
    panel.set_evaluation_details(
        {
            "class_names": ["Cat", "Dog"],
            "errors": [
                {
                    "sample_id": "sample:first",
                    "truth_index": 0,
                    "predicted_index": 1,
                    "confidence": 0.8,
                },
                {
                    "sample_id": "sample:second",
                    "truth_index": 1,
                    "predicted_index": 0,
                    "confidence": 0.7,
                },
            ],
        }
    )
    panel.set_candidate(candidate)
    emitted = []
    panel.correction_draft_requested.connect(emitted.append)
    panel.error_list.setCurrentRow(1)

    assert panel.correction_button.isEnabled()
    assert "исходной версии" in panel.correction_explanation_label.text()
    panel.correction_button.click()

    assert len(emitted) == 1
    request = emitted[0]
    assert request.candidate is candidate
    assert request.sample_ids == ("sample:first", "sample:second")
    assert request.focus_sample_id == "sample:second"


def test_training_panel_runs_and_presents_separate_final_evaluation(qtbot) -> None:
    panel = ImageTrainingPanel()
    qtbot.addWidget(panel)
    panel.set_display_mode(LearningDisplayMode.ADVANCED)
    prototype_dialog = ModelPromotionDialog(suggested_name="Prototype model")
    qtbot.addWidget(prototype_dialog)
    assert "прототип" in prototype_dialog.evidence_label.text()
    assert prototype_dialog.buttons.button(
        QDialogButtonBox.StandardButton.Ok
    ).isEnabled()
    assert prototype_dialog.values().model_description == ""
    assert prototype_dialog.values().intended_use == ""
    assert prototype_dialog.findChildren(QCheckBox) == []
    field_labels = {
        label.text() for label in prototype_dialog.findChildren(QLabel)
    }
    assert "Описание готовой модели (необязательно):" in field_labels
    assert "Предполагаемое применение (необязательно):" in field_labels
    prototype_dialog.name_edit.clear()
    assert not prototype_dialog.buttons.button(
        QDialogButtonBox.StandardButton.Ok
    ).isEnabled()
    prototype_dialog.name_edit.setText("Prototype model")
    prototype_dialog.intended_use_edit.setPlainText("x" * 4001)
    assert not prototype_dialog.buttons.button(
        QDialogButtonBox.StandardButton.Ok
    ).isEnabled()
    candidate = SimpleNamespace(
        run_id="run:final-evaluation",
        version_diff_summary=(),
    )
    requested = []
    requested_corrections = []
    panel.final_evaluation_requested.connect(requested.append)
    panel.correction_draft_requested.connect(requested_corrections.append)
    panel.set_candidate(candidate)
    panel.set_final_evaluation_readiness(
        available=True,
        message="Locked test отделён: 2 изображения.",
    )

    assert panel.final_evaluation_button.isEnabled()
    panel.final_evaluation_button.click()
    assert requested == [candidate]

    evaluation = FinalEvaluationResult(
        evaluation_id="evaluation:test",
        source_run_id=candidate.run_id,
        task_ref="classification.single_label.v1",
        candidate_manifest_ref="experiments/test/candidate.json",
        candidate_manifest_digest="sha256:" + "1" * 64,
        dataset_version_ref="datasets/test/version.json",
        dataset_version_digest="sha256:" + "2" * 64,
        test_sample_count=2,
        metric_protocol_ref="metric-protocol:classification-v1",
        metric_protocol_version="1.0.0",
        primary_metric_ref="metric:accuracy",
        metrics_ref="evaluations/test/metrics.json",
        metrics_digest="sha256:" + "3" * 64,
        error_index_ref="evaluations/test/errors.json",
        error_index_digest="sha256:" + "4" * 64,
        result_ref="evaluations/test/result.json",
        result_digest="sha256:" + "5" * 64,
        metrics=(
            ("macro_f1", 0.75),
            ("accuracy", 0.5),
            ("class_names", ["Cat", "Dog"]),
        ),
        errors=(
            {
                "sample_id": "sample:test-error",
                "truth_index": 0,
                "predicted_index": 1,
                "confidence": 0.8,
            },
        ),
        device="cpu",
        created_at="2026-08-24T12:00:00Z",
    )
    panel.set_final_evaluation_result(evaluation)

    promotion_dialog = ModelPromotionDialog(
        suggested_name="Final model",
        final_evaluation=evaluation,
    )
    qtbot.addWidget(promotion_dialog)
    promotion_voice_requests = []
    promotion_dialog.voice_input_requested.connect(
        promotion_voice_requests.append
    )
    promotion_row = promotion_dialog.model_description_edit.parentWidget()
    assert isinstance(promotion_row, VoiceInputRow)
    promotion_row.voice_button.click()
    assert promotion_voice_requests == [promotion_dialog.model_description_edit]
    assert evaluation.evaluation_id in promotion_dialog.evidence_label.text()
    assert "2" in promotion_dialog.evidence_label.text()

    assert not panel.final_evaluation_button.isEnabled()
    panel.workspace_tabs.setCurrentWidget(panel.results_scroll)
    assert panel.final_evaluation_table.isVisibleTo(panel)
    assert panel.final_evaluation_table.item(0, 0).text() == "Точность"
    assert panel.final_evaluation_table.item(0, 1).text() == "50.00%"
    assert "evaluation:test" in panel.final_evaluation_status_label.text()
    assert "50.0%" in panel.final_evaluation_status_label.text()
    assert panel.correction_button.isEnabled()
    panel.correction_button.click()
    assert requested_corrections[0].evaluation is evaluation


def test_promoted_model_has_a_separate_non_compressible_application_profile_ui(
    qtbot,
) -> None:
    values = ModelApplicationProfileValues(
        include_in_final_program=False,
        model_description="Recognizes the current part type.",
        program_role="Classify the current part.",
        input_source="Camera ROI.",
        output_usage="Route the part by predicted class.",
    )
    dialog = ModelApplicationProfileDialog(
        model_name="Part classifier",
        task_ref="classification.single_label.v1",
        values=values,
        profile=None,
    )
    qtbot.addWidget(dialog)

    assert not dialog.isModal()
    assert dialog.windowModality() is Qt.WindowModality.NonModal
    assert dialog.minimumWidth() >= 720
    assert dialog.minimumHeight() >= 680
    assert dialog.model_description_edit.minimumHeight() >= 90
    assert dialog.program_role_edit.minimumHeight() >= 90
    voice_requests = []
    dialog.voice_input_requested.connect(voice_requests.append)
    description_row = dialog.model_description_edit.parentWidget()
    assert isinstance(description_row, VoiceInputRow)
    description_row.voice_button.click()
    assert voice_requests == [dialog.model_description_edit]
    scroll = dialog.findChild(QScrollArea, "modelApplicationProfileScroll")
    assert scroll is not None
    explanation = dialog.findChild(QLabel, "modelApplicationProfileExplanation")
    assert explanation is not None
    assert "Canvas" in explanation.text()
    field_labels = {label.text() for label in dialog.findChildren(QLabel)}
    assert "Описание готовой модели (необязательно)" in field_labels
    assert "Роль модели в конечной программе (необязательно)" in field_labels
    assert dialog.help_button.text() == "?"
    assert dialog.help_button.toolTip()
    dialog.help_button.click()
    QApplication.processEvents()
    help_dialog = dialog.findChild(
        QDialog,
        "learningQuickHelpDialog_application_profile",
    )
    assert help_dialog is not None
    assert help_dialog.isVisible()
    help_text = " ".join(
        label.text() for label in help_dialog.findChildren(QLabel)
    ).lower()
    assert "необязательны" in help_text
    assert "чате с кодовым агентом" in help_text
    help_dialog.close()

    dialog.resize(dialog.minimumSize())
    dialog.show()
    QApplication.processEvents()
    assert dialog.model_description_edit.height() >= 90
    assert dialog.program_role_edit.height() >= 90
    assert scroll.verticalScrollBar().maximum() > 0
    assert not dialog.buttons.button(
        QDialogButtonBox.StandardButton.Save
    ).isEnabled()

    dialog.model_description_edit.setPlainText("x" * 4001)
    assert not dialog.buttons.button(
        QDialogButtonBox.StandardButton.Save
    ).isEnabled()
    assert "4001" in dialog.status_label.text()
    dialog.reject()
    QApplication.processEvents()
    discard_confirmation = dialog.findChild(
        QMessageBox,
        "modelApplicationDiscardConfirmation",
    )
    assert discard_confirmation is not None
    assert discard_confirmation.isVisible()
    assert not discard_confirmation.isModal()
    assert dialog.isVisible()
    discard_confirmation.button(QMessageBox.StandardButton.Cancel).click()
    QApplication.processEvents()

    dialog.model_description_edit.clear()
    assert dialog.buttons.button(QDialogButtonBox.StandardButton.Save).isEnabled()
    dialog.program_role_edit.clear()
    dialog.include_checkbox.setChecked(True)
    assert dialog.buttons.button(QDialogButtonBox.StandardButton.Save).isEnabled()
    assert dialog.values().model_description == ""
    assert dialog.values().program_role == ""
    save_requests = []
    dialog.save_requested.connect(save_requests.append)
    dialog.buttons.button(QDialogButtonBox.StandardButton.Save).click()
    assert len(save_requests) == 1
    assert dialog.isVisible()

    dialog.output_usage_edit.clear()
    assert not dialog.buttons.button(QDialogButtonBox.StandardButton.Save).isEnabled()
    dialog.output_usage_edit.setPlainText("Show class and confidence.")
    assert dialog.buttons.button(QDialogButtonBox.StandardButton.Save).isEnabled()
    dialog.include_checkbox.setChecked(values.include_in_final_program)
    dialog.model_description_edit.setPlainText(values.model_description)
    dialog.program_role_edit.setPlainText(values.program_role)
    dialog.output_usage_edit.setPlainText(values.output_usage)
    assert not dialog.buttons.button(QDialogButtonBox.StandardButton.Save).isEnabled()
    dialog.close()

    panel = ImageTrainingPanel()
    qtbot.addWidget(panel)
    panel.set_display_mode(LearningDisplayMode.ADVANCED)
    promoted = PromotedModel(
        model_id="model:" + "1" * 32,
        name="Part classifier",
        task_ref="classification.single_label.v1",
        manifest_ref="models/promoted/test/manifest.json",
        manifest_digest="sha256:" + "1" * 64,
        model_card_ref="models/promoted/test/model-card.json",
        model_card_digest="sha256:" + "2" * 64,
        checkpoint_ref="models/promoted/test/model.pt",
        checkpoint_digest="sha256:" + "3" * 64,
        evaluation_status="validation_only_prototype",
        evaluation_evidence_ref="models/promoted/test/evidence.json",
        evaluation_evidence_digest="sha256:" + "4" * 64,
        confidence_threshold=0.5,
        application_profile_ref="models/application-profiles/test.json",
        application_profile_digest="sha256:" + "5" * 64,
        include_in_final_program=False,
    )
    requested = []
    panel.application_profile_requested.connect(requested.append)
    panel.set_project_models(
        (promoted,),
        active_model_ids={promoted.task_ref: promoted.model_id},
        current_task_ref=promoted.task_ref,
    )
    panel.application_profile_button.click()
    assert requested == [promoted]
    assert "не передаётся" in panel.promoted_summary_label.text()

    included = replace(promoted, include_in_final_program=True)
    panel.set_project_models(
        (included,),
        active_model_ids={},
        current_task_ref=included.task_ref,
    )
    assert "после выбора основной" in panel.promoted_summary_label.text()
    panel.set_project_models(
        (included,),
        active_model_ids={included.task_ref: included.model_id},
        current_task_ref=included.task_ref,
    )
    assert "передаётся в конечную программу" in panel.promoted_summary_label.text()

    detection = replace(
        included,
        model_id="model:" + "2" * 32,
        name="Part detector",
        task_ref="detection.axis_aligned_boxes.v1",
    )
    activated = []
    panel.active_model_requested.connect(activated.append)
    panel.set_project_models(
        (included, detection),
        active_model_ids={included.task_ref: included.model_id},
        current_task_ref=included.task_ref,
        preferred_model_id=detection.model_id,
    )
    assert "поиск объектов" in panel.promoted_combo.currentText()
    assert panel.make_active_button.isEnabled()
    assert not panel.inference_button.isEnabled()
    assert panel.model_runtime_button.isEnabled()
    panel.make_active_button.click()
    assert activated == [detection]

    narrow_panel = ImageTrainingPanel()
    qtbot.addWidget(narrow_panel)
    narrow_panel.set_display_mode(LearningDisplayMode.ADVANCED)
    narrow_panel.resize(narrow_panel.minimumWidth(), 600)
    narrow_panel.show()
    QApplication.processEvents()
    assert narrow_panel.minimumWidth() >= 400
    results_layout = narrow_panel.results_scroll.widget().layout()
    assert results_layout.indexOf(narrow_panel.metrics_group) < (
        results_layout.indexOf(narrow_panel.final_evaluation_group)
    ) < results_layout.indexOf(narrow_panel.history_group)
    for index, scroll in enumerate(
        (
            narrow_panel.setup_scroll,
            narrow_panel.results_scroll,
            narrow_panel.model_scroll,
        )
    ):
        narrow_panel.workspace_tabs.setCurrentIndex(index)
        QApplication.processEvents()
        assert narrow_panel.workflow_header_widget.parentWidget() is scroll.widget()
        assert scroll.horizontalScrollBar().maximum() == 0
        assert scroll.verticalScrollBar().maximum() > 0
        assert scroll.widget().width() <= scroll.viewport().width()
        vertical_scrollbar = scroll.verticalScrollBar()
        vertical_scrollbar.setValue(0)
        QApplication.processEvents()
        header_y = narrow_panel.workflow_header_widget.mapTo(
            scroll.viewport(),
            QPoint(0, 0),
        ).y()
        scroll_delta = min(80, vertical_scrollbar.maximum())
        vertical_scrollbar.setValue(scroll_delta)
        QApplication.processEvents()
        assert narrow_panel.workflow_header_widget.mapTo(
            scroll.viewport(),
            QPoint(0, 0),
        ).y() <= header_y - scroll_delta
    assert narrow_panel.candidate_runtime_button.width() <= (
        narrow_panel.model_scroll.viewport().width() - 16
    )
    assert narrow_panel.model_runtime_button.width() <= (
        narrow_panel.model_scroll.viewport().width() - 16
    )


def test_model_application_profile_opens_without_blocking_learning(
    qtbot,
    tmp_path: Path,
    monkeypatch,
) -> None:
    window = _main_window()
    qtbot.addWidget(window)
    window.show()
    window.temporal_project_context_provider = lambda: SimpleNamespace(
        project_ref="project:profile-owner", project_generation=7)
    coordinator = LearningWorkspaceCoordinator(window, workspace_root=tmp_path)
    coordinator._artifacts = ArtifactStore(tmp_path / "artifacts")
    coordinator._scope_identity = coordinator._project_scope_identity()
    model = PromotedModel(
        model_id="model:" + "7" * 32,
        name="Non-modal model",
        task_ref="classification.single_label.v1",
        manifest_ref="models/promoted/non-modal/manifest.json",
        manifest_digest="sha256:" + "1" * 64,
        model_card_ref="models/promoted/non-modal/model-card.json",
        model_card_digest="sha256:" + "2" * 64,
        checkpoint_ref="models/promoted/non-modal/model.pt",
        checkpoint_digest="sha256:" + "3" * 64,
        evaluation_status="validation_only_prototype",
        evaluation_evidence_ref="models/promoted/non-modal/evidence.json",
        evaluation_evidence_digest="sha256:" + "4" * 64,
        confidence_threshold=0.5,
        application_profile_ref="models/application-profiles/non-modal.json",
        application_profile_digest="sha256:" + "5" * 64,
        include_in_final_program=False,
    )
    values = ModelApplicationProfileValues(
        include_in_final_program=False,
        model_description="",
        program_role="",
        input_source="",
        output_usage="",
    )
    profile = ModelApplicationProfile(
        model_id=model.model_id,
        task_ref=model.task_ref,
        model_manifest_ref=model.manifest_ref,
        model_manifest_digest=model.manifest_digest,
        revision=1,
        previous_profile_digest=None,
        values=values,
        updated_by_actor_ref="actor:human:test",
        updated_at="2026-08-31T12:00:00Z",
        artifact_ref=model.application_profile_ref,
        artifact_digest=model.application_profile_digest,
    )
    monkeypatch.setattr(
        "learning_workspace.workflows.model_delivery.load_model_application_profile",
        lambda **_kwargs: profile,
    )

    def fail_exec(_dialog) -> int:
        raise AssertionError("Application profile must not call exec()")

    monkeypatch.setattr(ModelApplicationProfileDialog, "exec", fail_exec)

    coordinator._request_model_application_profile(model)
    QApplication.processEvents()

    dialog = coordinator._model_application_dialogs[model.model_id]
    assert dialog.isVisible()
    assert not dialog.isModal()
    assert window.isEnabled()
    coordinator._request_model_application_profile(model)
    assert coordinator._model_application_dialogs[model.model_id] is dialog

    saved_values = []

    def save_profile(*, values, **_kwargs):
        saved_values.append(values)
        return replace(
            profile,
            revision=2,
            previous_profile_digest=profile.artifact_digest,
            values=values,
            artifact_digest="sha256:" + "6" * 64,
        )

    monkeypatch.setattr(
        "learning_workspace.workflows.model_delivery.update_model_application_profile",
        save_profile,
    )
    monkeypatch.setattr(
        coordinator,
        "_refresh_promoted_models",
        lambda **_kwargs: None,
    )
    dialog.model_description_edit.setPlainText("Optional context")
    dialog.buttons.button(QDialogButtonBox.StandardButton.Save).click()
    QApplication.processEvents()

    assert len(saved_values) == 1
    assert saved_values[0].model_description == "Optional context"
    assert model.model_id not in coordinator._model_application_dialogs
    assert window.isEnabled()
    coordinator.shutdown()


def test_error_gallery_forks_correction_draft_and_keeps_the_existing_canvas(
    qtbot,
    tmp_path: Path,
    monkeypatch,
) -> None:
    artifacts = ArtifactStore(tmp_path / "artifacts")
    database = tmp_path / "datasets" / "source" / "draft.sqlite3"
    with ClassificationDraftStore.create(
        database,
        draft_id="dataset:correction-gui-source",
        name="Correction GUI source",
    ) as store:
        store.add_classes(
            (
                ImageClassDefinition("class:cat", "Cat", "#ef4444"),
                ImageClassDefinition("class:dog", "Dog", "#3b82f6"),
            ),
            expected_revision=store.revision,
        )
        store.add_samples(
            tuple(
                _image_sample(
                    tmp_path,
                    artifacts,
                    index=index,
                    label_id="class:cat" if index < 2 else "class:dog",
                )
                for index in range(4)
            ),
            expected_revision=store.revision,
        )
        revision = store.revision
    parent = freeze_classification_version(
        ClassificationVersionRequest(
            database_path=str(database),
            artifact_root=str(artifacts.root_dir),
            dataset_token="correction-gui-source",
            expected_revision=revision,
            validation_fraction=0.25,
            test_fraction=0.1,
            seed=42,
        )
    )
    metrics = artifacts.write_json(
        "experiments/runs/correction-gui/metrics.json",
        {"format": "test.metrics"},
        producer="test.learning_workspace",
    )
    candidate = TrainingRunResult(
        run_id="run:correction-gui",
        experiment_spec_ref="experiments/runs/correction-gui/spec.json",
        experiment_spec_digest="sha256:" + "1" * 64,
        dataset_version_ref=parent.version_ref,
        dataset_version_digest=parent.version_digest,
        parent_dataset_version_ref=None,
        dataset_version_diff_ref=None,
        dataset_version_diff_digest=None,
        version_diff_summary=(),
        checkpoint_ref="experiments/runs/correction-gui/model.pt",
        checkpoint_digest="sha256:" + "2" * 64,
        metrics_ref=metrics.artifact_ref,
        metrics_digest=metrics.content_sha256,
        candidate_manifest_ref="experiments/runs/correction-gui/candidate.json",
        candidate_manifest_digest="sha256:" + "3" * 64,
        metrics=(),
        execution=(("executor", "local"), ("world_size", 1)),
    )
    window = _main_window()
    qtbot.addWidget(window)
    window.show()
    coordinator = LearningWorkspaceCoordinator(window, workspace_root=tmp_path)
    coordinator.activate()
    central = window.centralWidget()
    coordinator.training_panel.set_candidate(candidate)
    final_metrics = artifacts.write_json(
        "evaluations/correction-gui/metrics.json",
        {"format": "test.final-metrics"},
        producer="test.learning_workspace",
    )
    final_evaluation = FinalEvaluationResult(
        evaluation_id="evaluation:correction-gui",
        source_run_id=candidate.run_id,
        task_ref="classification.single_label.v1",
        candidate_manifest_ref=candidate.candidate_manifest_ref,
        candidate_manifest_digest=candidate.candidate_manifest_digest,
        dataset_version_ref=candidate.dataset_version_ref,
        dataset_version_digest=candidate.dataset_version_digest,
        test_sample_count=2,
        metric_protocol_ref="metric-protocol:classification-v1",
        metric_protocol_version="1.0.0",
        primary_metric_ref="metric:accuracy",
        metrics_ref=final_metrics.artifact_ref,
        metrics_digest=final_metrics.content_sha256,
        error_index_ref="evaluations/correction-gui/errors.json",
        error_index_digest="sha256:" + "4" * 64,
        result_ref="evaluations/correction-gui/result.json",
        result_digest="sha256:" + "5" * 64,
        metrics=(("class_names", ["Cat", "Dog"]), ("accuracy", 0.5)),
        errors=(
            {
                "sample_id": "sample:1",
                "truth_index": 0,
                "predicted_index": 1,
                "confidence": 0.8,
            },
            {
                "sample_id": "sample:2",
                "truth_index": 1,
                "predicted_index": 0,
                "confidence": 0.7,
            },
        ),
        device="cpu",
        created_at="2026-08-24T12:00:00Z",
    )
    coordinator.training_panel.set_final_evaluation_result(final_evaluation)
    coordinator.training_panel.error_list.setCurrentRow(1)
    monkeypatch.setattr(
        QMessageBox,
        "question",
        staticmethod(lambda *_args, **_kwargs: QMessageBox.StandardButton.Yes),
    )

    coordinator.training_panel.correction_button.click()

    assert window.centralWidget() is central
    assert coordinator.current_store.draft_id != "dataset:correction-gui-source"
    lineage = coordinator.current_store.correction_lineage()
    assert lineage is not None
    assert lineage.parent_version_ref == parent.version_ref
    assert lineage.evaluation_run_id == final_evaluation.evaluation_id
    assert lineage.evaluation_metrics_ref == final_evaluation.metrics_ref
    assert lineage.evaluation_metrics_digest == final_evaluation.metrics_digest
    assert lineage.correction_sample_ids == ("sample:1", "sample:2")
    assert coordinator.canvas_adapter.current_sample_id == "sample:2"
    assert coordinator.correction_queue_label.isVisible()
    assert "2 из 2" in coordinator.correction_queue_label.text()
    coordinator.shutdown()


def test_training_panel_exposes_explicit_experimental_model_preview(qtbot) -> None:
    panel = ImageTrainingPanel()
    qtbot.addWidget(panel)
    model = PromotedModel(
        model_id="model:preview",
        name="Preview model",
        task_ref="classification.single_label.v1",
        manifest_ref="models/promoted/preview/manifest.json",
        manifest_digest="sha256:" + "1" * 64,
        model_card_ref="models/promoted/preview/model-card.json",
        model_card_digest="sha256:" + "2" * 64,
        checkpoint_ref="experiments/preview/best-model.pt",
        checkpoint_digest="sha256:" + "3" * 64,
        evaluation_status="final_test_completed",
        evaluation_evidence_ref="models/promoted/preview/evaluation-evidence.json",
        evaluation_evidence_digest="sha256:" + "4" * 64,
        confidence_threshold=0.65,
        application_profile_ref="models/application-profiles/preview.json",
        application_profile_digest="sha256:" + "5" * 64,
        include_in_final_program=False,
    )
    requested = []
    runtime_requested = []
    closed = []
    thresholds = []
    panel.inference_preview_requested.connect(requested.append)
    panel.model_runtime_requested.connect(runtime_requested.append)
    panel.inference_close_requested.connect(lambda: closed.append(True))
    panel.inference_threshold_changed.connect(thresholds.append)

    panel.set_project_models(
        (model,),
        active_model_ids={model.task_ref: model.model_id},
        current_task_ref=model.task_ref,
    )
    assert "locked test" in panel.promoted_summary_label.text()

    group = panel.findChild(QWidget, "learningInferencePreviewGroup")
    assert group is not None
    assert "ЭКСПЕРИМЕНТАЛЬНО" in group.title()
    assert "не оценка качества" in panel.inference_explanation_label.text()
    assert panel.inference_threshold == 0.65
    assert panel.model_runtime_device == "cpu"
    assert panel.model_runtime_device_combo.findData("auto") == -1
    assert panel.inference_button.isEnabled()
    assert panel.model_runtime_button.isEnabled()
    assert not panel.candidate_runtime_button.isEnabled()
    candidate = SimpleNamespace(
        run_id="run:preview-candidate",
        version_diff_summary=(),
    )
    panel.set_candidate(candidate)
    assert panel.candidate_runtime_button.isEnabled()
    panel.inference_button.click()
    panel.candidate_runtime_button.click()
    panel.model_runtime_button.click()
    assert requested == [model]
    assert runtime_requested == [candidate, model]

    panel.set_inference_busy("Запускаем модель…")
    assert not panel.inference_button.isEnabled()
    assert not panel.model_runtime_button.isEnabled()
    assert not panel.candidate_runtime_button.isEnabled()
    assert not panel.start_button.isEnabled()
    panel.set_inference_preview(
        position=1,
        total=2,
        image_name="first.png",
        summary="Cat 90% · CPU · это не оценка качества.",
    )
    assert panel.inference_next_button.isEnabled()
    assert not panel.inference_previous_button.isEnabled()
    assert panel.inference_close_button.isEnabled()
    panel.inference_threshold_spin.setValue(0.7)
    assert thresholds == [0.7]
    panel.inference_close_button.click()
    assert closed == [True]


def test_learning_model_action_hands_exact_model_to_runtime(
    tmp_path,
    qtbot,
    monkeypatch,
) -> None:
    from learning_workspace import model_runtime_launcher
    from training_experiments.model_promotion import PROMOTED_MODEL_FORMAT

    window = _main_window()
    qtbot.addWidget(window)
    window.temporal_project_context_provider = lambda: SimpleNamespace(
        project_ref="project:model-handoff",
        project_generation=11,
    )
    coordinator = LearningWorkspaceCoordinator(window, workspace_root=tmp_path)
    failures = []
    coordinator._show_operation_failure = failures.append
    artifacts = ArtifactStore(tmp_path / "artifacts")
    manifest = artifacts.write_json(
        "models/promoted/runtime/manifest.json",
        {
            "format": PROMOTED_MODEL_FORMAT,
            "model_id": "model:runtime-handoff",
            "task_ref": "classification.single_label.v1",
        },
        producer="tests.model-runtime-handoff",
    )
    model = PromotedModel(
        model_id="model:runtime-handoff",
        name="Runtime model",
        task_ref="classification.single_label.v1",
        manifest_ref=manifest.artifact_ref,
        manifest_digest=manifest.content_sha256,
        model_card_ref="models/promoted/runtime/model-card.json",
        model_card_digest="sha256:" + "2" * 64,
        checkpoint_ref="models/promoted/runtime/model.pt",
        checkpoint_digest="sha256:" + "3" * 64,
        evaluation_status="final_test_completed",
        evaluation_evidence_ref="models/promoted/runtime/evidence.json",
        evaluation_evidence_digest="sha256:" + "4" * 64,
        confidence_threshold=0.55,
        application_profile_ref="models/application-profiles/runtime.json",
        application_profile_digest="sha256:" + "5" * 64,
        include_in_final_program=False,
    )
    captured = {}

    def _open_runtime(**kwargs):
        captured.update(kwargs)
        return object()

    monkeypatch.setattr(
        model_runtime_launcher,
        "open_image_model_run_inspection",
        _open_runtime,
    )
    monkeypatch.setattr(
        coordinator._runtime_dependency_service,
        "python_command_for_component",
        lambda component_id: (
            (sys.executable,)
            if component_id == "ml.runtime"
            else ()
        ),
    )
    coordinator._active = True
    coordinator._artifacts = artifacts
    coordinator.training_panel.set_project_models(
        (model,),
        active_model_ids={model.task_ref: model.model_id},
        current_task_ref=model.task_ref,
    )
    coordinator.training_panel.model_runtime_button.click()

    assert not failures
    runtime_ref = captured["runtime_ref"]
    assert runtime_ref.model_id == model.model_id
    assert runtime_ref.model_manifest_digest == manifest.content_sha256
    assert runtime_ref.project_id == "project:model-handoff"
    assert runtime_ref.project_revision == "generation:11"
    assert captured["configuration"] == {
        "artifact_root": str(artifacts.root_dir),
        "model_manifest_ref": manifest.artifact_ref,
        "model_manifest_digest": manifest.content_sha256,
        "device": "cpu",
        "confidence_threshold": 0.55,
    }
    assert captured["python_executable"] == sys.executable
    assert captured["main_window"] is window
    assert captured["parent"] is window
    assert model.name in window.statusBar().currentMessage()


def test_latest_training_candidate_uses_the_same_runtime_handoff_before_promotion(
    tmp_path,
    qtbot,
    monkeypatch,
) -> None:
    from learning_workspace import model_runtime_launcher
    from training_experiments.candidate_runtime import CANDIDATE_FORMAT

    window = _main_window()
    qtbot.addWidget(window)
    window.temporal_project_context_provider = lambda: SimpleNamespace(
        project_ref="project:candidate-runtime",
        project_generation=12,
    )
    coordinator = LearningWorkspaceCoordinator(window, workspace_root=tmp_path)
    failures = []
    coordinator._show_operation_failure = failures.append
    artifacts = ArtifactStore(tmp_path / "artifacts")
    manifest = artifacts.write_json(
        "training/runs/runtime-candidate/candidate.json",
        {
            "format": CANDIDATE_FORMAT,
            "run_id": "run:runtime-candidate",
            "task_ref": "classification.single_label.v1",
        },
        producer="tests.candidate-runtime-handoff",
    )
    candidate = TrainingRunResult(
        run_id="run:runtime-candidate",
        experiment_spec_ref="training/runs/runtime-candidate/spec.json",
        experiment_spec_digest="sha256:" + "1" * 64,
        dataset_version_ref="datasets/versions/runtime-candidate.json",
        dataset_version_digest="sha256:" + "2" * 64,
        parent_dataset_version_ref=None,
        dataset_version_diff_ref=None,
        dataset_version_diff_digest=None,
        version_diff_summary=(),
        checkpoint_ref="training/runs/runtime-candidate/model.pt",
        checkpoint_digest="sha256:" + "3" * 64,
        metrics_ref="training/runs/runtime-candidate/metrics.json",
        metrics_digest="sha256:" + "4" * 64,
        candidate_manifest_ref=manifest.artifact_ref,
        candidate_manifest_digest=manifest.content_sha256,
        metrics=(),
        execution=(("executor", "local"),),
    )
    captured = {}
    monkeypatch.setattr(
        model_runtime_launcher,
        "open_image_model_run_inspection",
        lambda **kwargs: captured.update(kwargs) or object(),
    )
    monkeypatch.setattr(
        coordinator._runtime_dependency_service,
        "python_command_for_component",
        lambda component_id: (
            (sys.executable,)
            if component_id == "ml.runtime"
            else ()
        ),
    )
    coordinator._active = True
    coordinator._artifacts = artifacts
    coordinator.training_panel.set_candidate(candidate)

    coordinator.training_panel.candidate_runtime_button.click()

    assert not failures
    runtime_ref = captured["runtime_ref"]
    assert runtime_ref.model_kind == "candidate"
    assert runtime_ref.model_id == candidate.run_id
    assert runtime_ref.task_ref == "classification.single_label.v1"
    assert runtime_ref.model_manifest_ref == manifest.artifact_ref
    assert runtime_ref.model_manifest_digest == manifest.content_sha256
    assert runtime_ref.project_id == "project:candidate-runtime"
    assert runtime_ref.project_revision == "generation:12"
    assert captured["python_executable"] == sys.executable


def test_detection_model_preview_reuses_canvas_and_never_changes_annotations(
    qtbot,
    tmp_path: Path,
) -> None:
    artifacts = ArtifactStore(tmp_path / "artifacts")
    database = tmp_path / "datasets" / "preview" / "draft.sqlite3"
    with DetectionDraftStore.create(
        database,
        draft_id="dataset:detection-preview",
        name="Detection preview",
    ) as store:
        store.add_classes(
            (ImageClassDefinition("class:defect", "Defect", "#ef4444"),),
            expected_revision=store.revision,
        )
        store.add_samples(
            (_image_sample(tmp_path, artifacts, index=31),),
            expected_revision=store.revision,
        )
        store.add_object(
            NewDetectionObject(
                object_id="object:ground-truth",
                sample_id="sample:31",
                class_id="class:defect",
                bounds=GeometryBounds.from_xywh(1, 1, 6, 5),
            ),
            expected_revision=store.revision,
        )

    preview_path = tmp_path / "external-preview.png"
    preview_image = QImage(20, 16, QImage.Format.Format_RGB32)
    preview_image.fill(QColor("#172554"))
    assert preview_image.save(str(preview_path), "PNG")
    window = _main_window()
    qtbot.addWidget(window)
    window.show()
    coordinator = LearningWorkspaceCoordinator(window, workspace_root=tmp_path)
    coordinator.activate()
    central = window.centralWidget()
    store = coordinator.current_store
    assert isinstance(store, DetectionDraftStore)
    revision_before = store.revision
    objects_before = store.list_objects("sample:31")

    coordinator._enter_inference_preview(
        {
            "format": "screph.image-model-inference-preview-result.v1",
            "purpose": "interactive_preview_not_evaluation",
            "model_id": "model:test",
            "task_ref": "detection.axis_aligned_boxes.v1",
            "device": "cpu",
            "results": [
                {
                    "image_path": str(preview_path.resolve(strict=True)),
                    "image_name": preview_path.name,
                    "width": 20,
                    "height": 16,
                    "latency_ms": 12.5,
                    "predictions": [
                        {
                            "class_id": "class:defect",
                            "class_name": "Defect",
                            "confidence": 0.8,
                            "bbox": {"x": 2.0, "y": 3.0, "w": 8.0, "h": 6.0},
                        }
                    ],
                }
            ],
        }
    )

    assert window.centralWidget() is central is window.canvas_workspace
    assert coordinator.canvas_adapter.current_sample_id == ""
    assert window.canvas_controller.image_source.source_ref == str(
        preview_path.resolve(strict=True)
    )
    assert (
        window.canvas_controller.image_source.context.metadata["preview_only"] is True
    )
    assert window.canvas_controller.document_tool_handler is None
    overlay = window.canvas_controller.projection_hub.published[INFERENCE_OVERLAY_ID]
    assert len(overlay["detections"]) == 1
    assert store.revision == revision_before
    assert store.list_objects("sample:31") == objects_before

    coordinator.training_panel.inference_threshold_spin.setValue(0.9)
    assert (
        window.canvas_controller.projection_hub.published[INFERENCE_OVERLAY_ID][
            "detections"
        ]
        == []
    )
    assert store.revision == revision_before

    coordinator._close_inference_preview()

    assert window.centralWidget() is central
    assert coordinator.canvas_adapter.current_sample_id == "sample:31"
    assert window.canvas_controller.document_tool_handler is None
    assert window.canvas_controller.projection_hub.published[INFERENCE_OVERLAY_ID] == {}
    assert store.revision == revision_before
    assert store.list_objects("sample:31") == objects_before
    coordinator.shutdown()


def test_segmentation_model_preview_draws_exact_masks_without_editing_truth(
    qtbot,
    tmp_path: Path,
) -> None:
    artifacts = ArtifactStore(tmp_path / "artifacts")
    database = tmp_path / "datasets" / "segmentation-preview" / "draft.sqlite3"
    with SegmentationDraftStore.create(
        database,
        draft_id="dataset:segmentation-preview",
        name="Segmentation preview",
    ) as store:
        store.add_classes(
            (ImageClassDefinition("class:defect", "Defect", "#ef4444"),),
            expected_revision=store.revision,
        )
        store.add_samples(
            (_image_sample(tmp_path, artifacts, index=41),),
            expected_revision=store.revision,
        )
        store.add_instance(
            NewSegmentationInstance(
                instance_id="instance:ground-truth",
                sample_id="sample:41",
                class_id="class:defect",
                mask=BinaryInstanceMask.from_foreground_indices(
                    width=12,
                    height=8,
                    indices=(13, 14, 25, 26),
                ),
            ),
            expected_revision=store.revision,
        )

    preview_path = tmp_path / "external-segmentation-preview.png"
    preview_image = QImage(20, 16, QImage.Format.Format_RGB32)
    preview_image.fill(QColor("#172554"))
    assert preview_image.save(str(preview_path), "PNG")
    predicted_mask = BinaryInstanceMask.from_foreground_indices(
        width=6,
        height=5,
        indices=(0, 1, 6, 7, 8, 13, 14),
    )
    window = _main_window()
    qtbot.addWidget(window)
    window.show()
    coordinator = LearningWorkspaceCoordinator(window, workspace_root=tmp_path)
    coordinator.activate()
    store = coordinator.current_store
    assert isinstance(store, SegmentationDraftStore)
    revision_before = store.revision
    instances_before = store.list_instances("sample:41")

    coordinator._enter_inference_preview(
        {
            "format": "screph.image-model-inference-preview-result.v1",
            "purpose": "interactive_preview_not_evaluation",
            "model_id": "model:segmentation-test",
            "task_ref": "segmentation.instance_masks.v1",
            "device": "cpu",
            "results": [
                {
                    "image_path": str(preview_path.resolve(strict=True)),
                    "image_name": preview_path.name,
                    "width": 20,
                    "height": 16,
                    "latency_ms": 18.0,
                    "predictions": [
                        {
                            "class_id": "class:defect",
                            "class_name": "Defect",
                            "confidence": 0.8,
                            "bbox": {"x": 2.0, "y": 3.0, "w": 6.0, "h": 5.0},
                            "mask": encode_instance_mask_transport(
                                predicted_mask,
                                origin_x=2,
                                origin_y=3,
                            ),
                        }
                    ],
                }
            ],
        }
    )

    overlay = window.canvas_controller.projection_hub.published[INFERENCE_OVERLAY_ID]
    assert overlay["detections"] == []
    assert len(overlay["masks"]) == 1
    assert overlay["masks"][0]["path"].contains(QPointF(2.5, 3.5))
    assert not overlay["masks"][0]["path"].contains(QPointF(7.5, 7.5))
    assert store.revision == revision_before
    assert store.list_instances("sample:41") == instances_before

    coordinator.training_panel.inference_threshold_spin.setValue(0.9)
    assert (
        window.canvas_controller.projection_hub.published[INFERENCE_OVERLAY_ID]["masks"]
        == []
    )
    assert store.revision == revision_before

    coordinator._close_inference_preview()
    assert coordinator.canvas_adapter.current_sample_id == "sample:41"
    assert window.canvas_controller.document_tool_handler is None
    assert store.list_instances("sample:41") == instances_before
    coordinator.shutdown()


def _publish_test_segmentation_proposals(
    coordinator,
    artifacts: ArtifactStore,
    store: SegmentationDraftStore,
    model: PromotedModel,
    samples,
    *,
    scope: str,
    batch_id: str,
    inference_payload: dict[str, object],
) -> None:
    batch_samples = [
        {
            "sample_id": sample.sample_id,
            "artifact_ref": sample.artifact_ref,
            "content_sha256": sample.content_sha256,
            "width": sample.width,
            "height": sample.height,
            "image_path": str(artifacts.resolve_ref(sample.artifact_ref)),
            "existing_signatures": [
                [instance.class_id, instance.mask_sha256]
                for instance in store.list_instances(sample.sample_id)
            ],
        }
        for sample in samples
    ]
    batch_spec = {
        "artifact_root": str(artifacts.root_dir),
        "batch_id": batch_id,
        "draft_id": store.draft_id,
        "draft_revision": store.revision,
        "model_id": model.model_id,
        "model_manifest_ref": model.manifest_ref,
        "model_manifest_digest": model.manifest_digest,
        "provider_ref": "torchvision.maskrcnn-resnet50-fpn.v2",
        "scope": scope,
        "device": "cpu",
        "class_ids": [item.class_id for item in store.list_classes()],
        "samples": batch_samples,
    }
    records = coordinator._publish_segmentation_proposal_chunk(
        artifacts,
        batch_spec=batch_spec,
        samples=batch_samples,
        payload=inference_payload,
        chunk_index=0,
    )
    coordinator._pending_segmentation_proposal_sample_ids = tuple(
        sample.sample_id for sample in samples
    )
    coordinator._pending_segmentation_proposal_revision = store.revision
    coordinator._pending_segmentation_proposal_model = model
    coordinator._pending_segmentation_proposal_scope = scope
    coordinator._enter_segmentation_proposals(
        {
            "format": "screph.segmentation-proposal-batch-result.v1",
            "batch_id": batch_id,
            "scope": scope,
            "model_id": model.model_id,
            "processed_count": len(samples),
            "proposal_count": sum(int(item["proposal_count"]) for item in records),
            "proposal_sets": list(records),
        }
    )


def test_segmentation_proposal_batch_keeps_completed_chunk_when_cancelled(
    qtbot,
    tmp_path: Path,
    monkeypatch,
) -> None:
    artifacts = ArtifactStore(tmp_path / "artifacts")
    from application_test_lab.fixtures.model_catalog import create_catalog_fixture
    from training_experiments import load_promoted_model_catalog
    model_id, _, _ = create_catalog_fixture(artifacts.root_dir,
        task_ref="segmentation.instance_masks.v1")
    promoted = load_promoted_model_catalog(artifacts.root_dir,
        task_ref="segmentation.instance_masks.v1").models[0]
    imported = tuple(
        _image_sample(tmp_path, artifacts, index=index) for index in range(1, 22)
    )
    samples = [
        {
            "sample_id": item.sample_id,
            "artifact_ref": item.artifact.artifact_ref,
            "content_sha256": item.artifact.content_sha256,
            "width": item.width,
            "height": item.height,
            "image_path": str(artifacts.resolve_ref(item.artifact.artifact_ref)),
            "existing_signatures": [],
        }
        for item in imported
    ]
    batch_spec = {
        "artifact_root": str(artifacts.root_dir),
        "batch_id": "proposal-batch:cancel-test",
        "draft_id": "dataset:batch-cancel-test",
        "draft_revision": 3,
        "model_id": model_id,
        "model_manifest_ref": promoted.manifest_ref,
        "model_manifest_digest": promoted.manifest_digest,
        "provider_ref": "torchvision.maskrcnn-resnet50-fpn.v2",
        "scope": "all_unannotated",
        "device": "cpu",
        "class_ids": ["class:defect"],
        "samples": samples,
    }
    crop = BinaryInstanceMask.from_foreground_indices(
        width=1,
        height=1,
        indices=(0,),
    )

    def fake_inference(_command, spec, _token, operation, *, post_cleanup):
        payload = {
            "format": "screph.image-model-inference-preview-result.v1",
            "purpose": "interactive_preview_not_evaluation",
            "model_id": model_id,
            "task_ref": "segmentation.instance_masks.v1",
            "device": "cpu",
            "minimum_detection_score": 0.05,
            "results": [
                {
                    "image_path": image_path,
                    "width": 12,
                    "height": 8,
                    "predictions": [
                        {
                            "class_id": "class:defect",
                            "confidence": 0.9,
                            "mask": encode_instance_mask_transport(
                                crop,
                                origin_x=0,
                                origin_y=0,
                            ),
                        }
                    ],
                }
                for image_path in spec["image_paths"]
            ],
        }
        return post_cleanup(payload)

    monkeypatch.setattr(
        "learning_workspace.workflows.inference.inference_preview_job",
        fake_inference,
    )

    class CancelAfterProgress:
        cancelled = False

        def checkpoint(self) -> None:
            if self.cancelled:
                raise JobCancelled("cancel after completed chunk")

    token = CancelAfterProgress()
    progress = []

    def cancel_after_progress(processed, total, proposal_count) -> None:
        progress.append((processed, total, proposal_count))
        token.cancelled = True

    with pytest.raises(JobCancelled, match="completed chunk"):
        LearningWorkspaceCoordinator._segmentation_proposal_batch_job(
            ("python",),
            batch_spec,
            token,
            cancel_after_progress,
            MlProcessOperation(),
        )

    discovered = list_segmentation_proposal_sets(
        artifacts,
        draft_id="dataset:batch-cancel-test",
    )
    assert progress == [(20, 21, 20)]
    assert len(discovered) == 20
    assert sum(len(item.proposals) for item in discovered) == 20
    assert {item.parameters["batch_id"] for item in discovered} == {
        "proposal-batch:cancel-test"
    }

    complete_spec = dict(batch_spec)
    complete_spec["batch_id"] = "proposal-batch:complete-test"
    complete_progress = []
    completed = LearningWorkspaceCoordinator._segmentation_proposal_batch_job(
        ("python",),
        complete_spec,
        CancelAfterProgress(),
        lambda processed, total, count: complete_progress.append(
            (processed, total, count)
        ),
        MlProcessOperation(),
    )
    assert completed["processed_count"] == 21
    assert completed["proposal_count"] == 21
    assert len(completed["proposal_sets"]) == 21
    assert complete_progress == [(20, 21, 20), (21, 21, 21)]
    all_sets = list_segmentation_proposal_sets(
        artifacts,
        draft_id="dataset:batch-cancel-test",
    )
    assert (
        sum(
            item.parameters["batch_id"] == "proposal-batch:complete-test"
            for item in all_sets
        )
        == 21
    )


@pytest.mark.skipif(sys.platform != "win32", reason="Owned inert child fixture needs the Windows atomic Job owner")
def test_inference_process_activation_precedes_spec_read() -> None:
    class ActiveToken:
        is_cancelled = False
        reason = ""
        @staticmethod
        def checkpoint() -> None:
            return None

    operation, token = MlProcessOperation(), ActiveToken()
    with pytest.raises(RuntimeError, match="Unsupported inference worker spec"):
        operation.execute(
            SimpleNamespace(generation=1), token,
            lambda: LearningWorkspaceCoordinator._inference_preview_job(
                (sys.executable,), {"format": "invalid-before-activation-test"}, token, operation,
            ),
        )
    assert operation.cleanup_complete is True


def test_experimental_segmentation_proposals_require_human_decisions_on_canvas(
    qtbot,
    tmp_path: Path,
    monkeypatch,
) -> None:
    artifacts = ArtifactStore(tmp_path / "artifacts")
    database = tmp_path / "datasets" / "segmentation-proposals" / "draft.sqlite3"
    with SegmentationDraftStore.create(
        database,
        draft_id="dataset:segmentation-proposals",
        name="Segmentation proposals",
    ) as store:
        store.add_classes(
            (ImageClassDefinition("class:defect", "Defect", "#ef4444"),),
            expected_revision=store.revision,
        )
        store.add_samples(
            (
                _image_sample(tmp_path, artifacts, index=42),
                _image_sample(tmp_path, artifacts, index=43),
            ),
            expected_revision=store.revision,
        )
    model_manifest = artifacts.write_json(
        "models/promoted/segmentation-proposals/manifest.json",
        {"format": "test.promoted-model", "model_id": "model:proposal-test"},
        producer="test.learning_workspace_gui",
    )
    model = PromotedModel(
        model_id="model:proposal-test",
        name="Proposal model",
        task_ref="segmentation.instance_masks.v1",
        manifest_ref=model_manifest.artifact_ref,
        manifest_digest=model_manifest.content_sha256,
        model_card_ref="models/promoted/segmentation-proposals/model-card.json",
        model_card_digest=f"sha256:{2:064x}",
        checkpoint_ref="models/promoted/segmentation-proposals/model.pt",
        checkpoint_digest=f"sha256:{3:064x}",
        evaluation_status="validation_only_prototype",
        evaluation_evidence_ref=(
            "models/promoted/segmentation-proposals/evaluation.json"
        ),
        evaluation_evidence_digest=f"sha256:{4:064x}",
        confidence_threshold=0.5,
        application_profile_ref=(
            "models/application-profiles/segmentation-proposals.json"
        ),
        application_profile_digest=f"sha256:{5:064x}",
        include_in_final_program=False,
    )
    first_crop = BinaryInstanceMask.from_foreground_indices(
        width=3,
        height=2,
        indices=(0, 1, 4, 5),
    )
    second_crop = BinaryInstanceMask.from_foreground_indices(
        width=2,
        height=3,
        indices=(0, 2, 3, 5),
    )
    window = _main_window()
    qtbot.addWidget(window)
    window.show()
    coordinator = LearningWorkspaceCoordinator(window, workspace_root=tmp_path)
    coordinator.activate()
    store = coordinator.current_store
    assert isinstance(store, SegmentationDraftStore)
    all_scope_index = coordinator.segmentation_panel.proposal_scope_combo.findData(
        "all_unannotated"
    )
    assert all_scope_index >= 0
    coordinator.segmentation_panel.proposal_scope_combo.setCurrentIndex(all_scope_index)
    assert coordinator.segmentation_panel.proposal_scope == "all_unannotated"
    unannotated_filter_index = (
        coordinator.segmentation_panel.sample_filter_combo.findData("unannotated")
    )
    coordinator.segmentation_panel.sample_filter_combo.setCurrentIndex(
        unannotated_filter_index
    )
    assert coordinator.segmentation_panel.sample_filter == "unannotated"
    assert coordinator.segmentation_panel.model.rowCount() == 2
    filtered_scope_index = coordinator.segmentation_panel.proposal_scope_combo.findData(
        "current_filter"
    )
    coordinator.segmentation_panel.proposal_scope_combo.setCurrentIndex(
        filtered_scope_index
    )
    assert coordinator.segmentation_panel.proposal_scope == "current_filter"
    coordinator.segmentation_panel.set_proposal_busy(True)
    assert coordinator.segmentation_panel.proposal_cancel_button.isEnabled()
    assert not coordinator.segmentation_panel.proposal_run_button.isEnabled()
    coordinator.dataset_scroll.ensureWidgetVisible(
        coordinator.segmentation_panel.proposal_cancel_button
    )
    QApplication.processEvents()
    with qtbot.waitSignal(coordinator.segmentation_panel.proposal_cancel_requested):
        qtbot.mouseClick(
            coordinator.segmentation_panel.proposal_cancel_button,
            Qt.MouseButton.LeftButton,
        )
    coordinator.segmentation_panel.set_proposal_busy(False)
    captured_start = {}
    from training_experiments import PromotedModelCatalog
    window.temporal_project_context_provider = lambda: SimpleNamespace(
        project_ref="project:proposal-test", project_generation=1)
    def proposal_catalog(_root, *, task_ref):
        return (PromotedModelCatalog((model,), model.model_id)
                if task_ref == model.task_ref else PromotedModelCatalog((), None))
    monkeypatch.setattr("learning_workspace.model_catalog_refresh.load_promoted_model_catalog", proposal_catalog)
    coordinator._refresh_promoted_models()
    qtbot.waitUntil(lambda: coordinator._model_catalog_refresh.current_result is not None)
    monkeypatch.setattr(
        coordinator._runtime_dependency_service,
        "python_command_for_component",
        lambda _component: ("python",),
    )

    def capture_start(operation, execute, **kwargs) -> None:
        captured_start.update(
            operation=operation,
            execute=execute,
            kwargs=kwargs,
        )

    monkeypatch.setattr(coordinator._job_controller, "start", capture_start)
    coordinator._request_segmentation_proposals()
    assert captured_start["operation"] == "learning.segmentation.proposals"
    assert coordinator._pending_segmentation_proposal_scope == "current_filter"
    assert coordinator._pending_segmentation_proposal_sample_ids == (
        "sample:42",
        "sample:43",
    )
    assert coordinator._segmentation_proposal_total_count == 2
    coordinator._job_kind = ""
    coordinator._clear_segmentation_proposals()
    coordinator.segmentation_panel.set_proposal_busy(False)
    sample = store.get_sample("sample:42")
    image_path = artifacts.resolve_ref(sample.artifact_ref).resolve(strict=True)
    revision_before = store.revision
    _publish_test_segmentation_proposals(
        coordinator,
        artifacts,
        store,
        model,
        (sample,),
        scope="current_sample",
        batch_id="proposal-batch:test-current",
        inference_payload={
            "format": "screph.image-model-inference-preview-result.v1",
            "purpose": "interactive_preview_not_evaluation",
            "model_id": model.model_id,
            "task_ref": "segmentation.instance_masks.v1",
            "device": "cpu",
            "minimum_detection_score": 0.05,
            "results": [
                {
                    "image_path": str(image_path),
                    "image_name": image_path.name,
                    "width": 12,
                    "height": 8,
                    "latency_ms": 14.0,
                    "predictions": [
                        {
                            "class_id": "class:defect",
                            "class_name": "Defect",
                            "confidence": 0.91,
                            "bbox": {"x": 2, "y": 1, "w": 3, "h": 2},
                            "mask": encode_instance_mask_transport(
                                first_crop,
                                origin_x=2,
                                origin_y=1,
                            ),
                        },
                        {
                            "class_id": "class:defect",
                            "class_name": "Defect",
                            "confidence": 0.82,
                            "bbox": {"x": 8, "y": 4, "w": 2, "h": 3},
                            "mask": encode_instance_mask_transport(
                                second_crop,
                                origin_x=8,
                                origin_y=4,
                            ),
                        },
                    ],
                }
            ],
        },
    )

    assert store.revision == revision_before
    assert store.list_instances(sample.sample_id) == ()
    assert coordinator.segmentation_panel.proposal_list.count() == 2
    assert coordinator.segmentation_panel.proposal_queue_combo.count() == 1
    overlay = window.canvas_controller.projection_hub.published[
        SEGMENTATION_PROPOSAL_OVERLAY_ID
    ]
    assert len(overlay["masks"]) == 2
    assert all(item["proposal"] is True for item in overlay["masks"])
    assert window.canvas_controller.document_tool_handler is None

    proposal_manifest_ref = str(
        coordinator.segmentation_panel.proposal_queue_combo.currentData()
    )
    coordinator._clear_segmentation_proposals()
    assert coordinator.segmentation_panel.proposal_list.count() == 0
    coordinator._open_queued_segmentation_proposals(proposal_manifest_ref)
    assert coordinator.segmentation_panel.proposal_list.count() == 2
    assert (
        len(
            window.canvas_controller.projection_hub.published[
                SEGMENTATION_PROPOSAL_OVERLAY_ID
            ]["masks"]
        )
        == 2
    )

    coordinator.segmentation_panel.proposal_list.item(1).setCheckState(
        Qt.CheckState.Unchecked
    )
    coordinator._decide_segmentation_proposals(SegmentationProposalDecisionKind.ACCEPT)

    instances = store.list_instances(sample.sample_id)
    assert len(instances) == 1
    assert instances[0].source_kind is SegmentationSourceKind.ASSISTANT
    assert instances[0].source_ref.startswith("proposal-source:")
    assert instances[0].mask.contains_pixel(2, 1)
    assert instances[0].mask.contains_pixel(4, 2)
    assert not instances[0].mask.contains_pixel(8, 4)
    assert coordinator.segmentation_panel.proposal_list.count() == 1

    coordinator._decide_segmentation_proposals(SegmentationProposalDecisionKind.REJECT)

    assert len(store.list_instances(sample.sample_id)) == 1
    assert coordinator.segmentation_panel.proposal_list.count() == 0
    assert coordinator.segmentation_panel.proposal_queue_combo.count() == 0
    assert (
        window.canvas_controller.projection_hub.published[
            SEGMENTATION_PROPOSAL_OVERLAY_ID
        ]
        == {}
    )
    proposal_set = coordinator._segmentation_proposal_set
    assert proposal_set is not None
    decision_head = artifacts.load_json(
        proposal_set.manifest_ref.rsplit("/", 1)[0] + "/decision-head.json"
    )
    assert {row["decision"] for row in decision_head["decisions"].values()} == {
        "accept",
        "reject",
    }

    monkeypatch.setattr(
        QMessageBox,
        "question",
        staticmethod(lambda *_args, **_kwargs: QMessageBox.StandardButton.Yes),
    )
    coordinator.segmentation_panel.proposal_show_decided_checkbox.setChecked(True)
    assert coordinator.segmentation_panel.proposal_queue_combo.count() == 1
    assert coordinator.segmentation_panel.proposal_list.count() == 2
    assert "принято" in coordinator.segmentation_panel.proposal_list.item(0).text()
    assert "отклонено" in coordinator.segmentation_panel.proposal_list.item(1).text()

    coordinator.segmentation_panel.proposal_list.item(0).setCheckState(
        Qt.CheckState.Checked
    )
    assert coordinator.segmentation_panel.proposal_correction_button.isEnabled()
    assert not coordinator.segmentation_panel.proposal_accept_button.isEnabled()
    coordinator._correct_segmentation_proposal_decisions()
    assert store.list_instances(sample.sample_id) == ()
    assert all(
        "отклонено" in coordinator.segmentation_panel.proposal_list.item(index).text()
        for index in range(coordinator.segmentation_panel.proposal_list.count())
    )
    corrected_head = artifacts.load_json(
        proposal_set.manifest_ref.rsplit("/", 1)[0] + "/decision-head.json"
    )
    assert corrected_head["revision"] == 3
    assert (
        corrected_head["decisions"][proposal_set.proposals[0].proposal_id]["operation"]
        == "correct_terminal"
    )
    assert coordinator.segmentation_canvas.undo_stack is not None
    assert "Исправить решение" in coordinator.segmentation_canvas.undo_stack.undoText()

    coordinator.segmentation_panel.proposal_list.item(0).setCheckState(
        Qt.CheckState.Checked
    )
    coordinator._correct_segmentation_proposal_decisions()
    corrected_instances = store.list_instances(sample.sample_id)
    assert len(corrected_instances) == 1
    assert corrected_instances[0].mask.contains_pixel(2, 1)
    assert not corrected_instances[0].mask.contains_pixel(8, 4)
    coordinator.segmentation_panel.proposal_show_decided_checkbox.setChecked(False)
    assert coordinator.segmentation_panel.proposal_queue_combo.count() == 0
    assert coordinator.segmentation_panel.proposal_list.count() == 0

    second_sample = store.get_sample("sample:43")
    second_path = artifacts.resolve_ref(second_sample.artifact_ref).resolve(strict=True)
    _publish_test_segmentation_proposals(
        coordinator,
        artifacts,
        store,
        model,
        (sample, second_sample),
        scope="next_unannotated",
        batch_id="proposal-batch:test-next",
        inference_payload={
            "format": "screph.image-model-inference-preview-result.v1",
            "purpose": "interactive_preview_not_evaluation",
            "model_id": model.model_id,
            "task_ref": "segmentation.instance_masks.v1",
            "device": "cpu",
            "minimum_detection_score": 0.05,
            "results": [
                {
                    "image_path": str(image_path),
                    "image_name": image_path.name,
                    "width": 12,
                    "height": 8,
                    "latency_ms": 10.0,
                    "predictions": [
                        {
                            "class_id": "class:defect",
                            "class_name": "Defect",
                            "confidence": 0.91,
                            "bbox": {"x": 2, "y": 1, "w": 3, "h": 2},
                            "mask": encode_instance_mask_transport(
                                first_crop,
                                origin_x=2,
                                origin_y=1,
                            ),
                        }
                    ],
                },
                {
                    "image_path": str(second_path),
                    "image_name": second_path.name,
                    "width": 12,
                    "height": 8,
                    "latency_ms": 11.0,
                    "predictions": [
                        {
                            "class_id": "class:defect",
                            "class_name": "Defect",
                            "confidence": 0.88,
                            "bbox": {"x": 2, "y": 1, "w": 3, "h": 2},
                            "mask": encode_instance_mask_transport(
                                first_crop,
                                origin_x=2,
                                origin_y=1,
                            ),
                        }
                    ],
                },
            ],
        },
    )

    assert coordinator.canvas_adapter.current_sample_id == second_sample.sample_id
    assert coordinator.segmentation_panel.proposal_list.count() == 1
    assert coordinator.segmentation_panel.proposal_queue_combo.count() == 1
    assert "Пакет готов: 2 изображений · 1 новых масок" in (
        coordinator.segmentation_panel.status_label.text()
    )
    coordinator._decide_segmentation_proposals(SegmentationProposalDecisionKind.UNSURE)
    assert coordinator.segmentation_panel.proposal_queue_combo.count() == 1
    assert coordinator.segmentation_panel.proposal_list.count() == 1
    assert "отложено" in coordinator.segmentation_panel.proposal_list.item(0).text()
    assert (
        coordinator.segmentation_panel.proposal_list.item(0).checkState()
        == Qt.CheckState.Unchecked
    )
    unsure_manifest_ref = coordinator._segmentation_proposal_set.manifest_ref
    coordinator._clear_segmentation_proposals()
    approved_filter_index = coordinator.segmentation_panel.sample_filter_combo.findData(
        "approved"
    )
    coordinator.segmentation_panel.sample_filter_combo.setCurrentIndex(
        approved_filter_index
    )
    assert coordinator.segmentation_panel.model.rowCount() == 0
    coordinator._open_queued_segmentation_proposals(unsure_manifest_ref)
    assert coordinator.segmentation_panel.sample_filter == "all"
    assert "отложено" in coordinator.segmentation_panel.proposal_list.item(0).text()
    coordinator.segmentation_panel.proposal_list.item(0).setCheckState(
        Qt.CheckState.Checked
    )
    coordinator._decide_segmentation_proposals(SegmentationProposalDecisionKind.ACCEPT)
    assert coordinator.segmentation_panel.proposal_queue_combo.count() == 0
    assert len(store.list_instances(second_sample.sample_id)) == 1
    coordinator.shutdown()


def test_training_waits_for_an_active_dataset_job(qtbot, tmp_path, monkeypatch):
    window = _main_window()
    qtbot.addWidget(window)
    coordinator = LearningWorkspaceCoordinator(window, workspace_root=tmp_path)
    failures = []
    monkeypatch.setattr(coordinator, "_show_operation_failure", failures.append)
    with monkeypatch.context() as patch:
        patch.setattr(
            type(coordinator._job_controller), "is_running", property(lambda _self: True)
        )
        # No controller exists yet: the job guard must run before launch lookup.
        coordinator._start_training(None)
    assert failures == ["Дождитесь завершения текущей операции."]
    coordinator.shutdown()


@pytest.mark.parametrize("leave_before_ready", (False, True))
def test_training_input_preview_keeps_detection_draft_read_only(
    qtbot,
    tmp_path: Path,
    monkeypatch,
    leave_before_ready: bool,
) -> None:
    artifacts = ArtifactStore(tmp_path / "artifacts")
    database = tmp_path / "datasets" / "training-preview" / "draft.sqlite3"
    with DetectionDraftStore.create(
        database,
        draft_id="dataset:training-preview",
        name="Training preview",
    ) as store:
        store.add_classes(
            (ImageClassDefinition("class:defect", "Defect", "#ef4444"),),
            expected_revision=store.revision,
        )
        store.add_samples(
            (_image_sample(tmp_path, artifacts, index=51),),
            expected_revision=store.revision,
        )
        store.add_object(
            NewDetectionObject(
                object_id="object:training-preview",
                sample_id="sample:51",
                class_id="class:defect",
                bounds=GeometryBounds.from_xywh(1, 1, 6, 5),
            ),
            expected_revision=store.revision,
        )

    window = _main_window()
    qtbot.addWidget(window)
    window.show()
    coordinator = LearningWorkspaceCoordinator(window, workspace_root=tmp_path)
    coordinator.activate()
    central = window.centralWidget()
    store = coordinator.current_store
    assert isinstance(store, DetectionDraftStore)
    revision_before = store.revision
    objects_before = store.list_objects("sample:51")

    class _PreviewCanvas:
        def __init__(self) -> None:
            self.calls = []
            self.closed = 0

        def show(self, item, **kwargs) -> None:
            self.calls.append((item, kwargs))

        def close(self) -> None:
            self.closed += 1

    preview_canvas = _PreviewCanvas()
    coordinator._training_preview_canvas = preview_canvas
    coordinator._set_display_mode(LearningDisplayMode.ADVANCED, persist=False)
    coordinator._arm_detection_tool("rectangle")
    assert window.canvas_controller.document_tool_handler is coordinator.detection_canvas
    running = [True]
    monkeypatch.setattr(
        type(coordinator._training_controller), "is_running",
        property(lambda _self: running[0]),
    )
    coordinator._on_training_running_changed(True)
    assert coordinator.active
    assert window.canvas_controller.document_tool_handler is None
    for action in (
        coordinator.new_dataset_action, coordinator.import_files_action,
        coordinator.import_folder_action, coordinator.capture_import_action,
        coordinator.selector_import_action, coordinator.demo_dataset_action,
    ):
        assert not action.isEnabled()
    assert not coordinator._create_dataset()
    assert not coordinator._prepare_bundled_demo_dataset()
    # Guards also protect commands reached without a toolbar click.
    coordinator._open_dataset(str(tmp_path / "different.sqlite3"))
    coordinator._choose_import_files()
    coordinator._choose_import_folder()
    coordinator._choose_capture_timeline_frames()
    coordinator._import_current_canvas_source()
    assert coordinator.current_store is store
    if leave_before_ready:
        window.capture_tabs.setCurrentIndex(0)
        assert not coordinator.active
    coordinator._on_preprocessing_preview_ready(
        {
            "format": "screph.image-training-preprocessing-preview-result.v1",
            "purpose": "reproducible_training_input_example",
            "task_ref": "detection.axis_aligned_boxes.v1",
            "experiment_spec_digest": "sha256:" + "1" * 64,
            "preview_seed": 42,
            "backend_version": "0.21.0",
            "augmentation_enabled": True,
            "operations": [
                {"kind": "horizontal_flip", "probability": 0.5},
            ],
            "items": [
                {
                    "sample_id": "sample:51",
                    "source_image_path": "source.png",
                    "source_image_digest": "sha256:" + "2" * 64,
                    "transformed_image_path": "transformed.png",
                    "transformed_image_digest": "sha256:" + "3" * 64,
                    "display_size": [320, 224],
                    "source_boxes": [
                        {
                            "object_id": "object:training-preview",
                            "class_id": "class:defect",
                            "bbox": {"x": 1.0, "y": 1.0, "w": 6.0, "h": 5.0},
                        }
                    ],
                    "transformed_boxes": [
                        {
                            "object_id": "object:training-preview",
                            "class_id": "class:defect",
                            "bbox": {
                                "x": 313.0,
                                "y": 1.0,
                                "w": 6.0,
                                "h": 5.0,
                            },
                        }
                    ],
                    "horizontally_flipped": True,
                }
            ],
        }
    )

    if leave_before_ready:
        assert not preview_canvas.calls
        assert coordinator._pending_preprocessing_preview is not None
        coordinator.activate()
    assert window.centralWidget() is central is window.canvas_workspace
    assert window.canvas_controller.document_tool_handler is None
    assert len(preview_canvas.calls) == 1
    source_overlay = preview_canvas.calls[0][1]["source_overlay"]
    transformed_overlay = preview_canvas.calls[0][1]["transformed_overlay"]
    assert source_overlay["detections"][0]["label"] == "Defect"
    assert transformed_overlay["detections"][0]["color"] == "#ef4444"
    assert coordinator.training_panel.training_continue_button.isEnabled()
    assert store.revision == revision_before
    assert store.list_objects("sample:51") == objects_before

    # Leaving an already displayed preview preserves the confirmation step too.
    window.capture_tabs.setCurrentIndex(0)
    assert coordinator._pending_preprocessing_preview is not None
    coordinator.activate()
    assert len(preview_canvas.calls) == 2
    assert coordinator.training_panel.training_continue_button.isEnabled()
    window.capture_tabs.setCurrentIndex(0)
    running[0] = False
    coordinator._on_training_running_changed(False)
    assert coordinator._pending_preprocessing_preview is None
    coordinator.activate()
    assert len(preview_canvas.calls) == 2  # A cancelled preview must not reopen.
    assert coordinator.new_dataset_action.isEnabled()
    assert coordinator.import_files_action.isEnabled()
    assert window.centralWidget() is central
    assert window.canvas_controller.document_tool_handler is None
    assert store.revision == revision_before
    assert store.list_objects("sample:51") == objects_before
    coordinator.shutdown()


def test_classification_model_preview_shows_thresholded_top_class(
    qtbot,
    tmp_path: Path,
) -> None:
    artifacts = ArtifactStore(tmp_path / "artifacts")
    database = tmp_path / "datasets" / "classification-preview" / "draft.sqlite3"
    with ClassificationDraftStore.create(
        database,
        draft_id="dataset:classification-preview",
        name="Classification preview",
    ) as store:
        store.add_classes(
            (ImageClassDefinition("class:cat", "Cat", "#ef4444"),),
            expected_revision=store.revision,
        )
        store.add_samples(
            (
                _image_sample(
                    tmp_path,
                    artifacts,
                    index=41,
                    label_id="class:cat",
                ),
            ),
            expected_revision=store.revision,
        )
    preview_path = tmp_path / "classification-external.png"
    preview_image = QImage(14, 10, QImage.Format.Format_RGB32)
    preview_image.fill(QColor("#78350f"))
    assert preview_image.save(str(preview_path), "PNG")
    window = _main_window()
    qtbot.addWidget(window)
    window.show()
    coordinator = LearningWorkspaceCoordinator(window, workspace_root=tmp_path)
    coordinator.activate()
    revision_before = coordinator.current_store.revision

    coordinator._enter_inference_preview(
        {
            "format": "screph.image-model-inference-preview-result.v1",
            "purpose": "interactive_preview_not_evaluation",
            "model_id": "model:test-classifier",
            "task_ref": "classification.single_label.v1",
            "device": "cpu",
            "results": [
                {
                    "image_path": str(preview_path.resolve(strict=True)),
                    "image_name": preview_path.name,
                    "width": 14,
                    "height": 10,
                    "latency_ms": 4.0,
                    "predictions": [
                        {
                            "class_id": "class:cat",
                            "class_name": "Cat",
                            "confidence": 0.75,
                        }
                    ],
                }
            ],
        }
    )

    classification = window.canvas_controller.projection_hub.published[
        INFERENCE_OVERLAY_ID
    ]["classification"]
    assert classification["above_threshold"] is True
    assert "ПРЕДПРОСМОТР" in classification["text"]
    coordinator.training_panel.inference_threshold_spin.setValue(0.8)
    classification = window.canvas_controller.projection_hub.published[
        INFERENCE_OVERLAY_ID
    ]["classification"]
    assert classification["above_threshold"] is False
    assert "ниже порога" in classification["text"]
    assert coordinator.current_store.revision == revision_before
    coordinator._close_inference_preview()
    assert coordinator.canvas_adapter.current_sample_id == "sample:41"
    coordinator.shutdown()


def test_detection_annotation_exchange_is_available_entirely_through_gui(
    qtbot,
    tmp_path: Path,
    monkeypatch,
) -> None:
    artifacts = ArtifactStore(tmp_path / "artifacts")
    database = tmp_path / "datasets" / "exchange" / "draft.sqlite3"
    with DetectionDraftStore.create(
        database,
        draft_id="dataset:detection-exchange",
        name="Detection exchange",
    ) as store:
        store.add_classes(
            (ImageClassDefinition("class:defect", "Defect", "#ef4444"),),
            expected_revision=store.revision,
        )
        store.add_samples(
            (_image_sample(tmp_path, artifacts, index=20),),
            expected_revision=store.revision,
        )
    coco_path = tmp_path / "annotations.json"
    coco_path.write_text(
        json.dumps(
            {
                "categories": [
                    {
                        "id": 1,
                        "name": "Defect",
                        "screph_class_id": "class:defect",
                        "screph_color": "#ef4444",
                    }
                ],
                "images": [
                    {
                        "id": 1,
                        "file_name": "source-20.png",
                        "width": 12,
                        "height": 8,
                        "screph_sample_id": "sample:20",
                    }
                ],
                "annotations": [
                    {
                        "id": 1,
                        "image_id": 1,
                        "category_id": 1,
                        "bbox": [1, 1, 5, 4],
                        "iscrowd": 0,
                    }
                ],
            }
        ),
        encoding="utf-8",
    )
    window = _main_window()
    qtbot.addWidget(window)
    window.show()
    coordinator = LearningWorkspaceCoordinator(window, workspace_root=tmp_path)
    coordinator.activate()
    warnings = []
    monkeypatch.setattr(
        QInputDialog,
        "getItem",
        staticmethod(lambda *_args, **_kwargs: ("COCO Detection (JSON)", True)),
    )
    monkeypatch.setattr(
        QFileDialog,
        "getOpenFileName",
        staticmethod(lambda *_args, **_kwargs: (str(coco_path), "")),
    )
    monkeypatch.setattr(
        QMessageBox,
        "question",
        staticmethod(lambda *_args, **_kwargs: QMessageBox.StandardButton.Yes),
    )
    monkeypatch.setattr(
        notifications,
        "warning",
        staticmethod(lambda *_args, **_kwargs: warnings.append(_args[-1])),
    )

    coordinator._choose_detection_annotation_import()

    assert warnings == []
    imported = coordinator.current_store.list_objects("sample:20")
    assert imported[0].bounds.to_bbox_payload() == {"x": 1, "y": 1, "w": 5, "h": 4}
    assert coordinator.detection_panel.object_list.count() == 1

    exported_path = tmp_path / "exported-coco.json"
    monkeypatch.setattr(
        QFileDialog,
        "getSaveFileName",
        staticmethod(lambda *_args, **_kwargs: (str(exported_path), "")),
    )
    coordinator._choose_detection_annotation_export()
    qtbot.waitUntil(exported_path.is_file, timeout=10_000)

    exported = json.loads(exported_path.read_text("utf-8"))
    assert exported["annotations"][0]["screph_object_id"] == imported[0].object_id
    coordinator.shutdown()


def test_segmentation_annotation_exchange_is_available_entirely_through_gui(
    qtbot,
    tmp_path: Path,
    monkeypatch,
) -> None:
    artifacts = ArtifactStore(tmp_path / "artifacts")
    database = tmp_path / "datasets" / "segmentation-exchange" / "draft.sqlite3"
    with SegmentationDraftStore.create(
        database,
        draft_id="dataset:segmentation-exchange",
        name="Segmentation exchange",
    ) as store:
        store.add_classes(
            (ImageClassDefinition("class:defect", "Defect", "#ef4444"),),
            expected_revision=store.revision,
        )
        store.add_samples(
            (_image_sample(tmp_path, artifacts, index=21),),
            expected_revision=store.revision,
        )
    expected_mask = BinaryInstanceMask.from_foreground_indices(
        width=12,
        height=8,
        indices=(13, 14, 25, 26, 39, 83),
    )
    coco_path = tmp_path / "segmentation-annotations.json"
    coco_path.write_text(
        json.dumps(
            {
                "categories": [
                    {
                        "id": 1,
                        "name": "Defect",
                        "screph_class_id": "class:defect",
                        "screph_color": "#ef4444",
                    }
                ],
                "images": [
                    {
                        "id": 1,
                        "file_name": "source-21.png",
                        "width": 12,
                        "height": 8,
                        "screph_sample_id": "sample:21",
                    }
                ],
                "annotations": [
                    {
                        "id": 1,
                        "image_id": 1,
                        "category_id": 1,
                        "segmentation": binary_mask_to_coco_rle(expected_mask),
                        "iscrowd": 0,
                    }
                ],
            }
        ),
        encoding="utf-8",
    )
    window = _main_window()
    qtbot.addWidget(window)
    window.show()
    coordinator = LearningWorkspaceCoordinator(window, workspace_root=tmp_path)
    coordinator.activate()
    warnings = []
    monkeypatch.setattr(
        QFileDialog,
        "getOpenFileName",
        staticmethod(lambda *_args, **_kwargs: (str(coco_path), "")),
    )
    monkeypatch.setattr(
        QMessageBox,
        "question",
        staticmethod(lambda *_args, **_kwargs: QMessageBox.StandardButton.Yes),
    )
    monkeypatch.setattr(
        notifications,
        "warning",
        staticmethod(lambda *_args, **_kwargs: warnings.append(_args[-1])),
    )

    coordinator._choose_segmentation_annotation_import()

    assert warnings == []
    imported = coordinator.current_store.list_instances("sample:21")
    assert imported[0].mask == expected_mask
    assert coordinator.segmentation_panel.instance_list.count() == 1

    exported_path = tmp_path / "exported-segmentation-coco.json"
    monkeypatch.setattr(
        QFileDialog,
        "getSaveFileName",
        staticmethod(lambda *_args, **_kwargs: (str(exported_path), "")),
    )
    coordinator._choose_segmentation_annotation_export()
    qtbot.waitUntil(exported_path.is_file, timeout=10_000)

    exported = json.loads(exported_path.read_text("utf-8"))
    assert exported["info"]["screph_mask_policy"] == "exact-compressed-rle"
    assert exported["annotations"][0]["screph_instance_id"] == imported[0].instance_id
    coordinator.shutdown()
