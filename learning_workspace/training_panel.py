"""GUI-only configuration and progress surface for image-model learning."""

from __future__ import annotations

from ui_common.compact_icons import set_compact_icon
from ui_common.combobox import set_combo_item_enabled

from collections.abc import Mapping
from dataclasses import dataclass, field

from PySide6.QtCore import QCoreApplication, QT_TRANSLATE_NOOP, Qt, Signal
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDoubleSpinBox,
    QDialog,
    QDialogButtonBox,
    QFileDialog,
    QFormLayout,
    QGridLayout,
    QGroupBox,
    QHeaderView,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QProgressBar,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QSpinBox,
    QTableWidget,
    QTableWidgetItem,
    QTabWidget,
    QTextEdit,
    QVBoxLayout,
    QWidget,
)

from learning_data import (
    CLASSIFICATION_TASK_REF,
    DETECTION_TASK_REF,
    INSTANCE_SEGMENTATION_TASK_REF,
    ClassificationDraftStore,
    DetectionDraftStore,
    SegmentationDraftStore,
)
from project_core import ArtifactStore
from training_experiments import FinalEvaluationResult, TrainingRunComparison
from training_experiments.candidate_runtime import CANDIDATE_FORMAT
from training_experiments.execution import (
    LOCAL_ATTACHED,
    LOCAL_DETACHED,
    LOCAL_EXECUTOR,
    RAY_EXECUTOR,
    TrainingExecutionRequest,
    TrainingExecutionEvidence,
    training_execution_from_settings,
)
from training_experiments.result_publication import TrainingRunResult
from training_experiments.model_catalog import (
    training_backend_for_model,
    training_model_definition,
)
from training_experiments.training_model_assets import (
    TrainingModelAsset,
    training_model_asset,
)
from ui_common.voice_input import VoiceInputRow

from .demo_dataset import DEMO_DRAFT_ID
from .display_mode import LearningDisplayMode, learning_display_mode
from .help import LearningHelpButton, LearningHelpTopic
from .run_states import run_state_label
from .training_model_selector import TrainingModelSelector
from training_experiments.training_mode_policy import (
    diagnose_training_model_compatibility,
    require_current_profile_action_allowed,
    training_mode_policy,
)
from .ui_sizing import make_child_push_buttons_compact


@dataclass(frozen=True, slots=True)
class TrainingLaunchRequest:
    task_ref: str
    database_path: str
    artifact_root: str
    draft_id: str
    expected_revision: int
    architecture: str
    pretrained: bool
    epochs: int
    batch_size: int
    learning_rate: float
    image_size: int
    validation_fraction: float
    test_fraction: float
    seed: int
    device: str
    augmentation: bool
    execution: TrainingExecutionRequest = field(
        default_factory=TrainingExecutionRequest
    )


@dataclass(frozen=True, slots=True)
class _CompletedTrainingSignature:
    task_ref: str
    draft_id: str
    draft_revision: int
    architecture: str
    pretrained: bool
    epochs: int
    batch_size: int
    learning_rate: float
    image_size: int
    validation_fraction: float
    test_fraction: float
    seed: int
    requested_device: str
    augmentation: bool
    executor: str
    world_size: int


@dataclass(frozen=True, slots=True)
class TrainingReadiness:
    can_start: bool
    blockers: tuple[str, ...]
    warnings: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class TrainingCorrectionRequest:
    candidate: object
    sample_ids: tuple[str, ...]
    focus_sample_id: str
    evaluation: FinalEvaluationResult | None = None

    def __post_init__(self) -> None:
        sample_ids = tuple(str(value) for value in self.sample_ids)
        if not sample_ids or len(sample_ids) != len(set(sample_ids)):
            raise ValueError("sample_ids must be non-empty and unique")
        if self.focus_sample_id not in sample_ids:
            raise ValueError("focus_sample_id must belong to sample_ids")
        object.__setattr__(self, "sample_ids", sample_ids)


@dataclass(frozen=True, slots=True)
class ModelPromotionForm:
    name: str
    model_description: str
    intended_use: str
    confidence_threshold: float
    note: str


class ModelPromotionDialog(QDialog):
    voice_input_requested = Signal(object)

    def __init__(
        self,
        *,
        suggested_name: str,
        final_evaluation: FinalEvaluationResult | None = None,
        parent=None,
    ) -> None:
        super().__init__(parent)
        self.setWindowTitle(
            QCoreApplication.translate(
                "ModelPromotionDialog",
                "Сделать модель основной",
            )
        )
        self.setMinimumSize(640, 620)
        layout = QVBoxLayout(self)
        explanation = QLabel(
            QCoreApplication.translate(
                "ModelPromotionDialog",
                "Основная модель останется связана с точной версией датасета, "
                "метриками и карточкой ограничений.",
            ),
            self,
        )
        explanation.setWordWrap(True)
        layout.addWidget(explanation)
        self.evidence_label = QLabel(self)
        self.evidence_label.setObjectName("modelPromotionEvidenceLabel")
        self.evidence_label.setWordWrap(True)
        if final_evaluation is None:
            self.evidence_label.setText(
                QCoreApplication.translate(
                    "ModelPromotionDialog",
                    "Финальная проверка на locked test не выполнена. Модель будет "
                    "явно сохранена как прототип только с validation-метриками.",
                )
            )
        else:
            self.evidence_label.setText(
                QCoreApplication.translate(
                    "ModelPromotionDialog",
                    "К модели будет приложена финальная проверка {evaluation_id}: "
                    "{sample_count} изображений locked test.",
                ).format(
                    evaluation_id=final_evaluation.evaluation_id,
                    sample_count=final_evaluation.test_sample_count,
                )
            )
        layout.addWidget(self.evidence_label)
        form = QFormLayout()
        self.name_edit = QLineEdit(str(suggested_name), self)
        self.name_edit.setMaxLength(160)
        self.name_edit.setAccessibleName(
            QCoreApplication.translate("ModelPromotionDialog", "Название модели")
        )
        form.addRow(
            QCoreApplication.translate("ModelPromotionDialog", "Название:"),
            self.name_edit,
        )
        self.model_description_edit = QTextEdit(self)
        self.model_description_edit.setAccessibleName(
            QCoreApplication.translate(
                "ModelPromotionDialog", "Описание готовой модели"
            )
        )
        self.model_description_edit.setPlaceholderText(
            QCoreApplication.translate(
                "ModelPromotionDialog",
                "Что модель распознаёт и что означает её результат",
            )
        )
        self.model_description_edit.setMinimumHeight(80)
        form.addRow(
            QCoreApplication.translate(
                "ModelPromotionDialog",
                "Описание готовой модели (необязательно):",
            ),
            self._voice_row(self.model_description_edit),
        )
        self.intended_use_edit = QTextEdit(self)
        self.intended_use_edit.setAccessibleName(
            QCoreApplication.translate(
                "ModelPromotionDialog", "Предполагаемая область применения"
            )
        )
        self.intended_use_edit.setPlaceholderText(
            QCoreApplication.translate(
                "ModelPromotionDialog",
                "В каких условиях и для каких решений модель предполагается применять",
            )
        )
        self.intended_use_edit.setMinimumHeight(80)
        form.addRow(
            QCoreApplication.translate(
                "ModelPromotionDialog",
                "Предполагаемое применение (необязательно):",
            ),
            self._voice_row(self.intended_use_edit),
        )
        self.threshold_spin = QDoubleSpinBox(self)
        self.threshold_spin.setRange(0.0, 1.0)
        self.threshold_spin.setSingleStep(0.05)
        self.threshold_spin.setDecimals(2)
        self.threshold_spin.setValue(0.5)
        form.addRow(
            QCoreApplication.translate("ModelPromotionDialog", "Порог уверенности:"),
            self.threshold_spin,
        )
        self.note_edit = QTextEdit(self)
        self.note_edit.setAccessibleName(
            QCoreApplication.translate("ModelPromotionDialog", "Заметка о выпуске")
        )
        self.note_edit.setMinimumHeight(60)
        form.addRow(
            QCoreApplication.translate("ModelPromotionDialog", "Заметка:"),
            self._voice_row(self.note_edit),
        )
        layout.addLayout(form)
        acknowledgement = QLabel(
            (
                QCoreApplication.translate(
                    "ModelPromotionDialog",
                    "Метрики относятся только к locked test этой версии датасета.",
                )
                if final_evaluation is not None
                else QCoreApplication.translate(
                    "ModelPromotionDialog",
                    "Без locked test модель остаётся экспериментальным прототипом.",
                )
            ),
            self,
        )
        acknowledgement.setWordWrap(True)
        layout.addWidget(acknowledgement)
        self.validation_label = QLabel(self)
        self.validation_label.setObjectName("modelPromotionValidationLabel")
        self.validation_label.setWordWrap(True)
        layout.addWidget(self.validation_label)
        self.buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel,
            parent=self,
        )
        self.buttons.accepted.connect(self.accept)
        self.buttons.rejected.connect(self.reject)
        layout.addWidget(self.buttons)
        self.name_edit.textChanged.connect(self._sync_accept)
        self.model_description_edit.textChanged.connect(self._sync_accept)
        self.intended_use_edit.textChanged.connect(self._sync_accept)
        self.note_edit.textChanged.connect(self._sync_accept)
        self._sync_accept()

    def _voice_row(self, editor: QTextEdit) -> VoiceInputRow:
        row = VoiceInputRow(
            editor,
            tooltip=QCoreApplication.translate(
                "ModelPromotionDialog", "Ввести текст голосом"
            ),
            accessible_name=QCoreApplication.translate(
                "ModelPromotionDialog", "Голосовой ввод: {field}"
            ).format(field=editor.accessibleName()),
            parent=self,
        )
        row.requested.connect(self.voice_input_requested)
        return row

    def values(self) -> ModelPromotionForm:
        return ModelPromotionForm(
            name=self.name_edit.text().strip(),
            model_description=self.model_description_edit.toPlainText().strip(),
            intended_use=self.intended_use_edit.toPlainText().strip(),
            confidence_threshold=self.threshold_spin.value(),
            note=self.note_edit.toPlainText().strip(),
        )

    def _sync_accept(self) -> None:
        fields = (
            (
                QCoreApplication.translate(
                    "ModelPromotionDialog", "Описание готовой модели"
                ),
                self.model_description_edit.toPlainText().strip(),
                4000,
            ),
            (
                QCoreApplication.translate(
                    "ModelPromotionDialog", "Предполагаемое применение"
                ),
                self.intended_use_edit.toPlainText().strip(),
                4000,
            ),
            (
                QCoreApplication.translate("ModelPromotionDialog", "Заметка"),
                self.note_edit.toPlainText().strip(),
                8000,
            ),
        )
        over_limit = next(
            (
                (label, len(text), maximum)
                for label, text, maximum in fields
                if len(text) > maximum
            ),
            None,
        )
        button = self.buttons.button(QDialogButtonBox.StandardButton.Ok)
        button.setEnabled(bool(self.name_edit.text().strip()) and over_limit is None)
        if over_limit is None:
            self.validation_label.clear()
        else:
            label, length, maximum = over_limit
            self.validation_label.setText(
                QCoreApplication.translate(
                    "ModelPromotionDialog",
                    "Поле «{field}» слишком длинное: {length} из {maximum} символов.",
                ).format(field=label, length=length, maximum=maximum)
            )


class ImageTrainingPanel(QWidget):
    _WORKING_MINIMUM_WIDTH = 400
    _PAGE_CONTENT_MINIMUM_WIDTH = 340

    training_requested = Signal(object)
    environment_probe_requested = Signal(str, str)
    runtime_dependencies_requested = Signal(str)
    pretrained_weights_install_requested = Signal(str, str)
    pretrained_weights_cancel_requested = Signal()
    training_continue_requested = Signal()
    training_resume_requested = Signal()
    cancel_requested = Signal()
    run_snapshot_requested = Signal(object)
    run_runtime_requested = Signal(object)
    run_comparison_requested = Signal(object)
    final_evaluation_requested = Signal(object)
    preprocessing_preview_previous_requested = Signal()
    preprocessing_preview_next_requested = Signal()
    preprocessing_preview_variant_requested = Signal()
    error_sample_requested = Signal(str)
    correction_draft_requested = Signal(object)
    promotion_requested = Signal(object)
    export_requested = Signal(object)
    application_profile_requested = Signal(object)
    active_model_requested = Signal(object)
    inference_preview_requested = Signal(object)
    model_runtime_requested = Signal(object)
    inference_previous_requested = Signal()
    inference_next_requested = Signal()
    inference_close_requested = Signal()
    inference_threshold_changed = Signal(float)
    create_dataset_requested = Signal()
    dataset_next_step_requested = Signal()
    tutorial_training_requested = Signal()
    advanced_mode_requested = Signal()

    def __init__(self, *, settings_manager=None, parent=None) -> None:
        super().__init__(parent)
        from .ui_translations import UiTranslations
        self._ui_translations = UiTranslations(self, 'ImageTrainingPanel')
        self.setObjectName("learningImageTrainingPanel")
        self.setMinimumWidth(self._WORKING_MINIMUM_WIDTH)
        self.setSizePolicy(
            QSizePolicy.Policy.MinimumExpanding,
            QSizePolicy.Policy.Expanding,
        )
        self._store: (
            ClassificationDraftStore
            | DetectionDraftStore
            | SegmentationDraftStore
            | None
        ) = None
        self._display_mode = LearningDisplayMode.SIMPLE
        self._next_step_action = ""
        self._syncing_simple_controls = False
        self._artifacts: ArtifactStore | None = None
        self._running = False
        self._interrupted_run = None
        self._run_history: tuple[object, ...] = ()
        self._feedback_current_run = None
        self._run_comparison_ids: tuple[str, str] | None = None
        self._final_evaluation_available = False
        self._final_evaluation_busy = False
        self._final_evaluation_result: FinalEvaluationResult | None = None
        self._correction_evaluation: FinalEvaluationResult | None = None
        self._candidate = None
        self._completed_training_signature: _CompletedTrainingSignature | None = None
        self._promoted = None
        self._active_model_ids: dict[str, str] = {}
        self._current_task_ref = ""
        self._inference_busy = False
        self._inference_active = False
        self._preprocessing_preview_busy = False
        self._preprocessing_preview_active = False
        self._preprocessing_preview_position = 0
        self._preprocessing_preview_total = 0
        self._runtime_dependency_status = "unknown"
        self._runtime_dependency_identity = ""
        self._runtime_dependency_message = QCoreApplication.translate(
            "ImageTrainingPanel",
            "ML-компоненты ещё не проверены.",
        )
        self._runtime_repair_available = False
        self._environment_probe_status = "unknown"
        self._environment_probe_revision = 0
        self._pending_environment_probe: tuple[str, int] | None = None
        self._environment_probe_task_ref = ""
        self._environment_probe_architecture = ""
        self._environment_probe_error = ""
        self._environment_python_version = ""
        self._environment_torch_version = ""
        self._environment_torchvision_version = ""
        self._environment_backend_ref = ""
        self._environment_backend_version = ""
        self._environment_cuda_available = False
        self._environment_cuda_device_name: str | None = None
        self._environment_weights_status = "unknown"
        self._environment_weights_filename = ""
        self._weights_download_busy = False
        self._weights_download_task_ref = ""
        self._weights_download_architecture = ""
        self._weights_download_received = 0
        self._weights_download_total = 0
        self._weights_download_message = ""
        self._settings_manager = settings_manager
        self._program_mode: str | None = None
        self._execution_defaults = (
            training_execution_from_settings(settings_manager)
            if settings_manager is not None
            else TrainingExecutionRequest()
        )

        root_layout = QVBoxLayout(self)
        root_layout.setContentsMargins(10, 10, 10, 10)
        root_layout.setSpacing(9)

        self.title_label = QLabel(
            QCoreApplication.translate(
                "ImageTrainingPanel",
                "Обучение и оценка модели",
            ),
            self,
        )
        self._ui_translations.bind(self.title_label, 'text', 'Обучение и оценка модели')
        self.title_label.setObjectName("learningTrainingTitle")
        title_row = QHBoxLayout()
        title_row.addWidget(self.title_label, 1)
        self.training_help_button = LearningHelpButton(
            LearningHelpTopic.TRAINING,
            object_name="learningTrainingHelpButton",
            tooltip=QCoreApplication.translate(
                "ImageTrainingPanel",
                "Открыть краткую справку по подготовке и запуску обучения",
            ),
            parent=self,
        )
        self._ui_translations.bind(self.training_help_button, 'toolTip', 'Открыть краткую справку по подготовке и запуску обучения')
        title_row.addWidget(self.training_help_button)
        root_layout.addLayout(title_row)

        self.workflow_header_widget = QWidget(self)
        self.workflow_header_widget.setObjectName("learningTrainingWorkflowHeader")
        workflow_header_layout = QVBoxLayout(self.workflow_header_widget)
        workflow_header_layout.setContentsMargins(0, 0, 0, 0)
        workflow_header_layout.setSpacing(9)

        self.next_step_group = QGroupBox(
            QCoreApplication.translate(
                "ImageTrainingPanel",
                "Следующий шаг",
            ),
            self.workflow_header_widget,
        )
        self._ui_translations.bind(self.next_step_group, 'title', 'Следующий шаг')
        self.next_step_group.setObjectName("learningTrainingNextStepGroup")
        next_step_layout = QVBoxLayout(self.next_step_group)
        self.next_step_title_label = QLabel(self.next_step_group)
        self.next_step_title_label.setObjectName("learningTrainingNextStepTitle")
        self.next_step_title_label.setWordWrap(True)
        next_step_layout.addWidget(self.next_step_title_label)
        self.next_step_description_label = QLabel(self.next_step_group)
        self.next_step_description_label.setObjectName(
            "learningTrainingNextStepDescription"
        )
        self.next_step_description_label.setWordWrap(True)
        next_step_layout.addWidget(self.next_step_description_label)
        next_step_actions = QHBoxLayout()
        self.next_step_button = QPushButton(self.next_step_group)
        self.next_step_button.setObjectName("learningTrainingNextStepButton")
        self.next_step_button.clicked.connect(self._activate_next_step)
        next_step_actions.addWidget(self.next_step_button)
        self.next_step_advanced_button = QPushButton(
            QCoreApplication.translate(
                "ImageTrainingPanel",
                "Расширенные настройки",
            ),
            self.next_step_group,
        )
        self._ui_translations.bind(self.next_step_advanced_button, 'text', 'Расширенные настройки')
        self.next_step_advanced_button.setObjectName(
            "learningTrainingShowAdvancedButton"
        )
        self.next_step_advanced_button.setToolTip(
            QCoreApplication.translate(
                "ImageTrainingPanel",
                "Показать все параметры запуска, диагностику и дополнительные действия.",
            )
        )
        self._ui_translations.bind(self.next_step_advanced_button, 'toolTip', 'Показать все параметры запуска, диагностику и дополнительные действия.')
        self.next_step_advanced_button.clicked.connect(self._request_advanced_mode)
        next_step_actions.addWidget(self.next_step_advanced_button)
        next_step_actions.addStretch(1)
        next_step_layout.addLayout(next_step_actions)
        workflow_header_layout.addWidget(self.next_step_group)

        self.readiness_label = QLabel(self.workflow_header_widget)
        self.readiness_label.setObjectName("learningTrainingReadiness")
        self.readiness_label.setWordWrap(True)
        workflow_header_layout.addWidget(self.readiness_label)

        self.environment_status_label = QLabel(
            self._runtime_dependency_message,
            self.workflow_header_widget,
        )
        self.environment_status_label.setObjectName("learningTrainingEnvironmentStatus")
        self.environment_status_label.setWordWrap(True)
        workflow_header_layout.addWidget(self.environment_status_label)
        self.environment_repair_button = QPushButton(self.workflow_header_widget)
        self.environment_repair_button.setObjectName(
            "learningTrainingEnvironmentRepairButton"
        )
        self.environment_repair_button.clicked.connect(self._apply_environment_repair)
        workflow_header_layout.addWidget(self.environment_repair_button)

        self.workspace_tabs = QTabWidget(self)
        self.workspace_tabs.setObjectName("learningTrainingWorkspaceTabs")
        self.workspace_tabs.setSizePolicy(
            QSizePolicy.Policy.Expanding,
            QSizePolicy.Policy.Expanding,
        )
        root_layout.addWidget(self.workspace_tabs, 1)
        setup_layout, self.setup_scroll = self._add_workspace_page(
            QCoreApplication.translate("ImageTrainingPanel", "Запуск"),
            "learningTrainingSetupScroll",
        )
        self._ui_translations.bind(self.workspace_tabs, 'tabText', 'Запуск', index=self.workspace_tabs.count()-1)
        results_layout, self.results_scroll = self._add_workspace_page(
            QCoreApplication.translate("ImageTrainingPanel", "Результаты"),
            "learningTrainingResultsScroll",
        )
        self._ui_translations.bind(self.workspace_tabs, 'tabText', 'Результаты', index=self.workspace_tabs.count()-1)
        model_layout, self.model_scroll = self._add_workspace_page(
            QCoreApplication.translate("ImageTrainingPanel", "Модель"),
            "learningTrainingModelScroll",
        )
        self._ui_translations.bind(self.workspace_tabs, 'tabText', 'Модель', index=self.workspace_tabs.count()-1)
        self._workspace_page_layouts = (
            setup_layout,
            results_layout,
            model_layout,
        )
        self.workspace_tabs.currentChanged.connect(self._move_workflow_header)
        self._move_workflow_header(self.workspace_tabs.currentIndex())
        layout = setup_layout
        self.setup_help_button = self._add_help_header(
            layout,
            QCoreApplication.translate(
                "ImageTrainingPanel",
                "1. Подготовка запуска",
            ),
            LearningHelpTopic.TRAINING,
            "learningTrainingSetupHelpButton",
            QCoreApplication.translate(
                "ImageTrainingPanel",
                "Открыть подсказку по параметрам, ML-компонентам и запуску",
            ),
        )

        self.model_selector = TrainingModelSelector(
            settings_manager=settings_manager,
            parent=self,
        )
        self.model_selector.architecture_changed.connect(
            self._on_training_architecture_changed
        )
        self.architecture_combo = self.model_selector.model_combo
        layout.addWidget(self.model_selector)

        self.simple_settings_group = QGroupBox(
            QCoreApplication.translate(
                "ImageTrainingPanel",
                "Основные настройки",
            ),
            self,
        )
        self._ui_translations.bind(self.simple_settings_group, 'title', 'Основные настройки')
        self.simple_settings_group.setObjectName("learningTrainingSimpleSettings")
        simple_form = QFormLayout(self.simple_settings_group)
        self._configure_responsive_form(simple_form)
        self.simple_preset_combo = QComboBox(self.simple_settings_group)
        self.simple_preset_combo.setObjectName("learningTrainingPresetCombo")
        self.simple_preset_combo.setAccessibleName(
            QCoreApplication.translate(
                "ImageTrainingPanel", "Набор параметров обучения"
            )
        )
        self._ui_translations.bind(self.simple_preset_combo, 'accessibleName', 'Набор параметров обучения')
        self.simple_preset_combo.addItem(
            QCoreApplication.translate("ImageTrainingPanel", "Быстро"),
            "quick",
        )
        self._ui_translations.bind(self.simple_preset_combo, 'itemText', 'Быстро', index=self.simple_preset_combo.count()-1)
        self.simple_preset_combo.addItem(
            QCoreApplication.translate(
                "ImageTrainingPanel",
                "Сбалансированно · рекомендуется",
            ),
            "balanced",
        )
        self._ui_translations.bind(self.simple_preset_combo, 'itemText', 'Сбалансированно · рекомендуется', index=self.simple_preset_combo.count()-1)
        self.simple_preset_combo.addItem(
            QCoreApplication.translate("ImageTrainingPanel", "Тщательно"),
            "thorough",
        )
        self._ui_translations.bind(self.simple_preset_combo, 'itemText', 'Тщательно', index=self.simple_preset_combo.count()-1)
        self.simple_preset_combo.addItem(
            QCoreApplication.translate(
                "ImageTrainingPanel",
                "Собственные параметры",
            ),
            "custom",
        )
        self._ui_translations.bind(self.simple_preset_combo, 'itemText', 'Собственные параметры', index=self.simple_preset_combo.count()-1)
        set_combo_item_enabled(self.simple_preset_combo, 3, False)
        self.simple_preset_combo.setCurrentIndex(1)
        self.simple_preset_combo.currentIndexChanged.connect(
            self._on_simple_preset_changed
        )
        simple_form.addRow(
            QCoreApplication.translate(
                "ImageTrainingPanel", "Набор параметров обучения:"
            ),
            self.simple_preset_combo,
        )
        self._ui_translations.bind(simple_form.labelForField(self.simple_preset_combo), 'text', 'Набор параметров обучения:')
        self.simple_device_combo = QComboBox(self.simple_settings_group)
        self.simple_device_combo.setObjectName("learningTrainingSimpleDeviceCombo")
        self.simple_device_combo.addItem(
            QCoreApplication.translate("ImageTrainingPanel", "Автоматически"),
            "auto",
        )
        self._ui_translations.bind(self.simple_device_combo, 'itemText', 'Автоматически', index=self.simple_device_combo.count()-1)
        self.simple_device_combo.addItem("CPU", "cpu")
        self.simple_device_combo.addItem("CUDA", "cuda")
        self.simple_device_combo.currentIndexChanged.connect(
            self._on_simple_device_changed
        )
        simple_form.addRow(
            QCoreApplication.translate("ImageTrainingPanel", "Вычисления:"),
            self.simple_device_combo,
        )
        self._ui_translations.bind(simple_form.labelForField(self.simple_device_combo), 'text', 'Вычисления:')
        self.simple_launch_summary_label = QLabel(self.simple_settings_group)
        self.simple_launch_summary_label.setObjectName("learningTrainingSimpleSummary")
        self.simple_launch_summary_label.setWordWrap(True)
        simple_form.addRow(self.simple_launch_summary_label)
        layout.addWidget(self.simple_settings_group)

        self.advanced_settings_group = QGroupBox(
            QCoreApplication.translate("ImageTrainingPanel", "Параметры"),
            self,
        )
        self._ui_translations.bind(self.advanced_settings_group, 'title', 'Параметры')
        self.advanced_settings_group.setObjectName("learningTrainingAdvancedSettings")
        settings = self.advanced_settings_group
        form = QFormLayout(settings)
        self._configure_responsive_form(form)

        self.device_combo = QComboBox(settings)
        self.device_combo.addItem(
            QCoreApplication.translate("ImageTrainingPanel", "Автоматически"),
            "auto",
        )
        self._ui_translations.bind(self.device_combo, 'itemText', 'Автоматически', index=self.device_combo.count()-1)
        self.device_combo.addItem("CPU", "cpu")
        self.device_combo.addItem("CUDA", "cuda")
        form.addRow(
            QCoreApplication.translate("ImageTrainingPanel", "Вычисления:"),
            self.device_combo,
        )
        self._ui_translations.bind(form.labelForField(self.device_combo), 'text', 'Вычисления:')

        self.epochs_spin = QSpinBox(settings)
        self.epochs_spin.setRange(1, 1000)
        self.epochs_spin.setValue(10)
        form.addRow(
            QCoreApplication.translate("ImageTrainingPanel", "Эпохи:"),
            self.epochs_spin,
        )
        self._ui_translations.bind(form.labelForField(self.epochs_spin), 'text', 'Эпохи:')

        self.batch_spin = QSpinBox(settings)
        self.batch_spin.setRange(1, 512)
        self.batch_spin.setValue(16)
        form.addRow(
            QCoreApplication.translate("ImageTrainingPanel", "Размер пакета:"),
            self.batch_spin,
        )
        self._ui_translations.bind(form.labelForField(self.batch_spin), 'text', 'Размер пакета:')

        self.learning_rate_spin = QDoubleSpinBox(settings)
        self.learning_rate_spin.setRange(0.000001, 0.1)
        self.learning_rate_spin.setDecimals(6)
        self.learning_rate_spin.setSingleStep(0.0001)
        self.learning_rate_spin.setValue(0.001)
        form.addRow(
            QCoreApplication.translate("ImageTrainingPanel", "Скорость обучения:"),
            self.learning_rate_spin,
        )
        self._ui_translations.bind(form.labelForField(self.learning_rate_spin), 'text', 'Скорость обучения:')

        self.image_size_spin = QSpinBox(settings)
        self.image_size_spin.setRange(64, 1024)
        self.image_size_spin.setSingleStep(32)
        self.image_size_spin.setValue(224)
        form.addRow(
            QCoreApplication.translate("ImageTrainingPanel", "Размер изображения:"),
            self.image_size_spin,
        )
        self._ui_translations.bind(form.labelForField(self.image_size_spin), 'text', 'Размер изображения:')

        self.validation_spin = QDoubleSpinBox(settings)
        self.validation_spin.setRange(0.10, 0.50)
        self.validation_spin.setSingleStep(0.05)
        self.validation_spin.setDecimals(2)
        self.validation_spin.setValue(0.20)
        form.addRow(
            QCoreApplication.translate("ImageTrainingPanel", "Доля проверки:"),
            self.validation_spin,
        )
        self._ui_translations.bind(form.labelForField(self.validation_spin), 'text', 'Доля проверки:')

        self.test_fraction_spin = QDoubleSpinBox(settings)
        self.test_fraction_spin.setRange(0.05, 0.30)
        self.test_fraction_spin.setSingleStep(0.05)
        self.test_fraction_spin.setDecimals(2)
        self.test_fraction_spin.setValue(0.10)
        self.test_fraction_spin.setToolTip(
            QCoreApplication.translate(
                "ImageTrainingPanel",
                "Screph резервирует эти изображения для отдельной финальной проверки и не передаёт их обучению. Если классов недостаточно, версия честно останется train/validation-прототипом.",
            )
        )
        self._ui_translations.bind(self.test_fraction_spin, 'toolTip', 'Screph резервирует эти изображения для отдельной финальной проверки и не передаёт их обучению. Если классов недостаточно, версия честно останется train/validation-прототипом.')
        form.addRow(
            QCoreApplication.translate(
                "ImageTrainingPanel",
                "Доля финальной проверки:",
            ),
            self.test_fraction_spin,
        )
        self._ui_translations.bind(form.labelForField(self.test_fraction_spin), 'text', 'Доля финальной проверки:')
        self.validation_spin.valueChanged.connect(self._sync_split_fraction_limits)
        self.test_fraction_spin.valueChanged.connect(self._sync_split_fraction_limits)
        self._sync_split_fraction_limits()

        self.seed_spin = QSpinBox(settings)
        self.seed_spin.setRange(0, 2_147_483_647)
        self.seed_spin.setValue(42)
        form.addRow(
            QCoreApplication.translate("ImageTrainingPanel", "Seed:"),
            self.seed_spin,
        )
        self._ui_translations.bind(form.labelForField(self.seed_spin), 'text', 'Seed:')

        self.pretrained_checkbox = QCheckBox(
            QCoreApplication.translate(
                "ImageTrainingPanel",
                "Предобученные веса",
            ),
            settings,
        )
        self._ui_translations.bind(self.pretrained_checkbox, 'text', 'Предобученные веса')
        self.pretrained_checkbox.setChecked(True)
        self.pretrained_checkbox.setToolTip(
            QCoreApplication.translate(
                "ImageTrainingPanel",
                "Обычно это даёт полезный результат быстрее. Screph использует только точный официальный файл для выбранной модели, загружает его лишь по вашей команде и проверяет полный SHA-256.",
            )
        )
        self._ui_translations.bind(self.pretrained_checkbox, 'toolTip', 'Обычно это даёт полезный результат быстрее. Screph использует только точный официальный файл для выбранной модели, загружает его лишь по вашей команде и проверяет полный SHA-256.')
        form.addRow(self.pretrained_checkbox)
        self.pretrained_weights_details_label = QLabel(settings)
        self.pretrained_weights_details_label.setObjectName(
            "learningPretrainedWeightsDetails"
        )
        self.pretrained_weights_details_label.setWordWrap(True)
        self.pretrained_weights_details_label.setTextFormat(Qt.TextFormat.RichText)
        self.pretrained_weights_details_label.setTextInteractionFlags(
            Qt.TextInteractionFlag.TextBrowserInteraction
        )
        self.pretrained_weights_details_label.setOpenExternalLinks(True)
        form.addRow(self.pretrained_weights_details_label)

        self.augmentation_checkbox = QCheckBox(
            QCoreApplication.translate(
                "ImageTrainingPanel",
                "Аугментации изображений",
            ),
            settings,
        )
        self._ui_translations.bind(self.augmentation_checkbox, 'text', 'Аугментации изображений')
        self.augmentation_checkbox.setChecked(True)
        form.addRow(self.augmentation_checkbox)
        layout.addWidget(settings)

        self.execution_group = QGroupBox(
            QCoreApplication.translate("ImageTrainingPanel", "Где выполнять обучение"),
            self,
        )
        self._ui_translations.bind(self.execution_group, 'title', 'Где выполнять обучение')
        self.execution_group.setObjectName("learningTrainingExecutionSettings")
        execution_group = self.execution_group
        execution_form = QFormLayout(execution_group)
        self._configure_responsive_form(execution_form)
        self.executor_combo = QComboBox(execution_group)
        self.executor_combo.addItem(
            QCoreApplication.translate("ImageTrainingPanel", "Локально"),
            LOCAL_EXECUTOR,
        )
        self._ui_translations.bind(self.executor_combo, 'itemText', 'Локально', index=self.executor_combo.count()-1)
        self.executor_combo.addItem(
            QCoreApplication.translate("ImageTrainingPanel", "Ray-кластер"),
            RAY_EXECUTOR,
        )
        self._ui_translations.bind(self.executor_combo, 'itemText', 'Ray-кластер', index=self.executor_combo.count()-1)
        execution_form.addRow(
            QCoreApplication.translate("ImageTrainingPanel", "Исполнитель:"),
            self.executor_combo,
        )
        self._ui_translations.bind(execution_form.labelForField(self.executor_combo), 'text', 'Исполнитель:')
        self.local_lifecycle_combo = QComboBox(execution_group)
        self.local_lifecycle_combo.addItem(
            QCoreApplication.translate("ImageTrainingPanel", "Фоновый"),
            LOCAL_DETACHED,
        )
        self._ui_translations.bind(self.local_lifecycle_combo, 'itemText', 'Фоновый', index=self.local_lifecycle_combo.count()-1)
        self.local_lifecycle_combo.addItem(
            QCoreApplication.translate("ImageTrainingPanel", "Связанный с Screph"),
            LOCAL_ATTACHED,
        )
        self._ui_translations.bind(self.local_lifecycle_combo, 'itemText', 'Связанный с Screph', index=self.local_lifecycle_combo.count()-1)
        self.local_lifecycle_combo.setToolTip(
            QCoreApplication.translate(
                "ImageTrainingPanel",
                "Оба режима используют один supervisor. В связанном режиме "
                "его дерево процессов завершается вместе со Screph.",
            )
        )
        self._ui_translations.bind(self.local_lifecycle_combo, 'toolTip', 'Оба режима используют один supervisor. В связанном режиме его дерево процессов завершается вместе со Screph.')
        execution_form.addRow(
            QCoreApplication.translate("ImageTrainingPanel", "Локальный процесс:"),
            self.local_lifecycle_combo,
        )
        self._ui_translations.bind(execution_form.labelForField(self.local_lifecycle_combo), 'text', 'Локальный процесс:')
        self.ray_options = QWidget(execution_group)
        ray_form = QFormLayout(self.ray_options)
        ray_form.setContentsMargins(0, 0, 0, 0)
        self._configure_responsive_form(ray_form)
        self.ray_dashboard_edit = QLineEdit(self.ray_options)
        self.ray_dashboard_edit.setPlaceholderText("https://ray-head:8265")
        ray_form.addRow(
            QCoreApplication.translate("ImageTrainingPanel", "Ray Dashboard:"),
            self.ray_dashboard_edit,
        )
        self._ui_translations.bind(ray_form.labelForField(self.ray_dashboard_edit), 'text', 'Ray Dashboard:')
        ray_token_row = QWidget(self.ray_options)
        ray_token_layout = QHBoxLayout(ray_token_row)
        ray_token_layout.setContentsMargins(0, 0, 0, 0)
        self.ray_auth_token_edit = QLineEdit(ray_token_row)
        self.ray_auth_token_edit.setPlaceholderText(
            QCoreApplication.translate(
                "ImageTrainingPanel", "Необязательно для локального tunnel"
            )
        )
        self._ui_translations.bind(self.ray_auth_token_edit, 'placeholderText', 'Необязательно для локального tunnel')
        self.ray_auth_token_browse = QPushButton(
            QCoreApplication.translate("ImageTrainingPanel", "Обзор…"),
            ray_token_row,
        )
        self._ui_translations.bind(self.ray_auth_token_browse, 'text', 'Обзор…')
        self.ray_auth_token_browse.clicked.connect(self._browse_ray_auth_token)
        ray_token_layout.addWidget(self.ray_auth_token_edit, 1)
        ray_token_layout.addWidget(self.ray_auth_token_browse)
        ray_form.addRow(
            QCoreApplication.translate("ImageTrainingPanel", "Файл токена Ray:"),
            ray_token_row,
        )
        self._ui_translations.bind(ray_form.labelForField(ray_token_row), 'text', 'Файл токена Ray:')
        self.ray_local_exchange_edit = QLineEdit(self.ray_options)
        ray_form.addRow(
            QCoreApplication.translate("ImageTrainingPanel", "Общая папка:"),
            self.ray_local_exchange_edit,
        )
        self._ui_translations.bind(ray_form.labelForField(self.ray_local_exchange_edit), 'text', 'Общая папка:')
        self.ray_cluster_exchange_edit = QLineEdit(self.ray_options)
        self.ray_cluster_exchange_edit.setPlaceholderText("/mnt/screph-training")
        ray_form.addRow(
            QCoreApplication.translate("ImageTrainingPanel", "Путь на кластере:"),
            self.ray_cluster_exchange_edit,
        )
        self._ui_translations.bind(ray_form.labelForField(self.ray_cluster_exchange_edit), 'text', 'Путь на кластере:')
        self.ray_storage_edit = QLineEdit(self.ray_options)
        self.ray_storage_edit.setPlaceholderText("s3://bucket/ray-train")
        ray_form.addRow(
            QCoreApplication.translate("ImageTrainingPanel", "Ray Train storage:"),
            self.ray_storage_edit,
        )
        self._ui_translations.bind(ray_form.labelForField(self.ray_storage_edit), 'text', 'Ray Train storage:')
        self.ray_workers_spin = QSpinBox(self.ray_options)
        self.ray_workers_spin.setRange(1, 64)
        ray_form.addRow(
            QCoreApplication.translate("ImageTrainingPanel", "Процессов:"),
            self.ray_workers_spin,
        )
        self._ui_translations.bind(ray_form.labelForField(self.ray_workers_spin), 'text', 'Процессов:')
        self.ray_gpu_checkbox = QCheckBox(
            QCoreApplication.translate("ImageTrainingPanel", "Одна GPU на процесс"),
            self.ray_options,
        )
        self._ui_translations.bind(self.ray_gpu_checkbox, 'text', 'Одна GPU на процесс')
        ray_form.addRow(self.ray_gpu_checkbox)
        self.ray_capability_label = QLabel(
            QCoreApplication.translate(
                "ImageTrainingPanel",
                "Экспериментальный distributed workflow сейчас доступен только "
                "для classification; resume отключён до квалификации multi-rank "
                "checkpoint. Размер пакета применяется к каждому процессу; "
                "глобальный размер равен пакету × числу процессов. На кластере "
                "должен быть установлен совместимый Screph-ML-Workers wheel. "
                "Перед созданием версии датасета Screph автоматически проверит "
                "версии, ровно выбранное число CPU/GPU workers, общую папку и "
                "Ray Train storage; писать код или запускать команды не нужно.",
            ),
            self.ray_options,
        )
        self._ui_translations.bind(self.ray_capability_label, 'text', 'Экспериментальный distributed workflow сейчас доступен только для classification; resume отключён до квалификации multi-rank checkpoint. Размер пакета применяется к каждому процессу; глобальный размер равен пакету × числу процессов. На кластере должен быть установлен совместимый Screph-ML-Workers wheel. Перед созданием версии датасета Screph автоматически проверит версии, ровно выбранное число CPU/GPU workers, общую папку и Ray Train storage; писать код или запускать команды не нужно.')
        self.ray_capability_label.setWordWrap(True)
        ray_form.addRow(self.ray_capability_label)
        execution_form.addRow(self.ray_options)
        layout.addWidget(execution_group)
        self._load_execution_defaults()
        self.executor_combo.currentIndexChanged.connect(
            self._on_execution_controls_changed
        )
        self.local_lifecycle_combo.currentIndexChanged.connect(
            self._on_execution_controls_changed
        )
        for control in (
            self.ray_dashboard_edit,
            self.ray_auth_token_edit,
            self.ray_local_exchange_edit,
            self.ray_cluster_exchange_edit,
            self.ray_storage_edit,
        ):
            control.textChanged.connect(self._on_execution_controls_changed)
        self.ray_workers_spin.valueChanged.connect(self._on_execution_controls_changed)
        self.ray_gpu_checkbox.toggled.connect(self._on_execution_controls_changed)
        self._sync_execution_controls()

        self.launch_summary_group = QGroupBox(
            QCoreApplication.translate(
                "ImageTrainingPanel",
                "Конфигурация обучения",
            ),
            self,
        )
        self._ui_translations.bind(self.launch_summary_group, 'title', 'Конфигурация обучения')
        self.launch_summary_group.setObjectName("learningTrainingLaunchSummaryGroup")
        launch_summary_layout = QVBoxLayout(self.launch_summary_group)
        self.launch_summary_label = QLabel(self.launch_summary_group)
        self.launch_summary_label.setObjectName("learningTrainingLaunchSummary")
        self.launch_summary_label.setWordWrap(True)
        launch_summary_layout.addWidget(self.launch_summary_label)
        self.reset_recommended_button = QPushButton(
            QCoreApplication.translate(
                "ImageTrainingPanel",
                "Восстановить рекомендуемые параметры",
            ),
            self.launch_summary_group,
        )
        self._ui_translations.bind(self.reset_recommended_button, 'text', 'Восстановить рекомендуемые параметры')
        self.reset_recommended_button.setObjectName(
            "learningTrainingResetRecommendedButton"
        )
        self.reset_recommended_button.setToolTip(
            QCoreApplication.translate(
                "ImageTrainingPanel",
                "Вернуть сбалансированный набор параметров для текущей задачи.",
            )
        )
        self._ui_translations.bind(self.reset_recommended_button, 'toolTip', 'Вернуть сбалансированный набор параметров для текущей задачи.')
        self.reset_recommended_button.clicked.connect(
            lambda: self._select_simple_preset("balanced")
        )
        launch_summary_layout.addWidget(self.reset_recommended_button)
        layout.addWidget(self.launch_summary_group)

        self.advanced_action_widget = QWidget(self)
        self.advanced_action_widget.setObjectName("learningTrainingAdvancedActions")
        action_layout = QVBoxLayout(self.advanced_action_widget)
        action_layout.setContentsMargins(0, 0, 0, 0)
        action_row = QHBoxLayout()
        action_layout.addLayout(action_row)
        self.start_button = QPushButton(
            QCoreApplication.translate(
                "ImageTrainingPanel",
                "Начать обучение",
            ),
            self.advanced_action_widget,
        )
        self._ui_translations.bind(self.start_button, 'text', 'Начать обучение')
        self.start_button.setToolTip(
            QCoreApplication.translate(
                "ImageTrainingPanel",
                "Сначала Screph зафиксирует версию данных и покажет фактические преобразования. Обучение начнётся только после подтверждения.",
            )
        )
        self._ui_translations.bind(self.start_button, 'toolTip', 'Сначала Screph зафиксирует версию данных и покажет фактические преобразования. Обучение начнётся только после подтверждения.')
        self.start_button.clicked.connect(self._begin_training_from_primary_action)
        action_row.addWidget(self.start_button)
        self.cancel_button = QPushButton(
            QCoreApplication.translate("ImageTrainingPanel", "Остановить"),
            self.advanced_action_widget,
        )
        self._ui_translations.bind(self.cancel_button, 'text', 'Остановить')
        self.cancel_button.clicked.connect(self.cancel_requested.emit)
        action_row.addWidget(self.cancel_button)
        action_row.addStretch(1)
        self.completed_training_status_label = QLabel(self.advanced_action_widget)
        self.completed_training_status_label.setObjectName(
            "learningCompletedTrainingStatus"
        )
        self.completed_training_status_label.setWordWrap(True)
        self.completed_training_status_label.setVisible(False)
        action_layout.addWidget(self.completed_training_status_label)

        self.recovery_group = QGroupBox(
            QCoreApplication.translate(
                "ImageTrainingPanel",
                "Прерванное обучение",
            ),
            self,
        )
        self._ui_translations.bind(self.recovery_group, 'title', 'Прерванное обучение')
        self.recovery_group.setObjectName("learningTrainingRecoveryGroup")
        recovery_layout = QVBoxLayout(self.recovery_group)
        self.recovery_status_label = QLabel(self.recovery_group)
        self.recovery_status_label.setWordWrap(True)
        recovery_layout.addWidget(self.recovery_status_label)
        self.resume_button = QPushButton(
            QCoreApplication.translate(
                "ImageTrainingPanel",
                "Продолжить обучение",
            ),
            self.recovery_group,
        )
        self._ui_translations.bind(self.resume_button, 'text', 'Продолжить обучение')
        self.resume_button.setObjectName("learningTrainingResumeButton")
        self.resume_button.clicked.connect(self.training_resume_requested.emit)
        recovery_layout.addWidget(self.resume_button)
        self.recovery_group.setVisible(False)
        layout.addWidget(self.recovery_group)

        self.preprocessing_group = QGroupBox(
            QCoreApplication.translate(
                "ImageTrainingPanel",
                "Предпросмотр входа модели",
            ),
            self,
        )
        self._ui_translations.bind(self.preprocessing_group, 'title', 'Предпросмотр входа модели')
        preprocessing_group = self.preprocessing_group
        preprocessing_group.setObjectName("learningPreprocessingPreviewGroup")
        preprocessing_layout = QVBoxLayout(preprocessing_group)
        self.preprocessing_explanation_label = QLabel(
            QCoreApplication.translate(
                "ImageTrainingPanel",
                "Screph покажет исходное и преобразованное изображение из того же TorchVision pipeline, который получит обучение. Внутренняя нормализация точно отменяется только для показа.",
            ),
            preprocessing_group,
        )
        self._ui_translations.bind(self.preprocessing_explanation_label, 'text', 'Screph покажет исходное и преобразованное изображение из того же TorchVision pipeline, который получит обучение. Внутренняя нормализация точно отменяется только для показа.')
        self.preprocessing_explanation_label.setWordWrap(True)
        preprocessing_layout.addWidget(self.preprocessing_explanation_label)
        self.preprocessing_status_label = QLabel(
            QCoreApplication.translate(
                "ImageTrainingPanel",
                "Предпросмотр появится после подготовки неизменяемого запуска.",
            ),
            preprocessing_group,
        )
        self._ui_translations.bind(self.preprocessing_status_label, 'text', 'Предпросмотр появится после подготовки неизменяемого запуска.')
        self.preprocessing_status_label.setWordWrap(True)
        preprocessing_layout.addWidget(self.preprocessing_status_label)
        preprocessing_navigation = QHBoxLayout()
        self.preprocessing_previous_button = QPushButton(
            QCoreApplication.translate("ImageTrainingPanel", "Назад"),
            preprocessing_group,
        )
        set_compact_icon(self.preprocessing_previous_button, QCoreApplication.translate("ImageTrainingPanel", "Назад"), glyph='chevron-left')
        self._ui_translations.bind_compact(self.preprocessing_previous_button, 'Назад', glyph='chevron-left', tooltip_source="Показать предыдущий пример подготовленного входа модели.")
        self.preprocessing_previous_button.clicked.connect(
            self.preprocessing_preview_previous_requested.emit
        )
        preprocessing_navigation.addWidget(self.preprocessing_previous_button)
        self.preprocessing_next_button = QPushButton(
            QCoreApplication.translate("ImageTrainingPanel", "Дальше"),
            preprocessing_group,
        )
        set_compact_icon(self.preprocessing_next_button, QCoreApplication.translate("ImageTrainingPanel", "Дальше"), glyph='chevron-right')
        self._ui_translations.bind_compact(self.preprocessing_next_button, 'Дальше', glyph='chevron-right', tooltip_source="Показать следующий пример подготовленного входа модели.")
        self.preprocessing_next_button.clicked.connect(
            self.preprocessing_preview_next_requested.emit
        )
        preprocessing_navigation.addWidget(self.preprocessing_next_button)
        self.preprocessing_variant_button = QPushButton(
            QCoreApplication.translate("ImageTrainingPanel", "Вариант"),
            preprocessing_group,
        )
        self._ui_translations.bind(self.preprocessing_variant_button, 'text', 'Вариант')
        self.preprocessing_variant_button.setToolTip(
            QCoreApplication.translate(
                "ImageTrainingPanel",
                "Показать другой воспроизводимый вариант тех же случайных преобразований.",
            )
        )
        self._ui_translations.bind(self.preprocessing_variant_button, 'toolTip', 'Показать другой воспроизводимый вариант тех же случайных преобразований.')
        self.preprocessing_variant_button.clicked.connect(
            self.preprocessing_preview_variant_requested.emit
        )
        preprocessing_navigation.addWidget(self.preprocessing_variant_button)
        preprocessing_navigation.addStretch(1)
        preprocessing_layout.addLayout(preprocessing_navigation)
        self.training_continue_button = QPushButton(
            QCoreApplication.translate(
                "ImageTrainingPanel",
                "Начать обучение",
            ),
            preprocessing_group,
        )
        self._ui_translations.bind(self.training_continue_button, 'text', 'Начать обучение')
        self.training_continue_button.clicked.connect(
            self.training_continue_requested.emit
        )
        preprocessing_layout.addWidget(self.training_continue_button)
        layout.addWidget(preprocessing_group)

        self.run_status_widget = QWidget(self)
        self.run_status_widget.setObjectName("learningTrainingRunStatus")
        run_status_layout = QVBoxLayout(self.run_status_widget)
        run_status_layout.setContentsMargins(0, 0, 0, 0)
        self.phase_label = QLabel(self.run_status_widget)
        self.phase_label.setObjectName("learningTrainingPhase")
        self.phase_label.setWordWrap(True)
        run_status_layout.addWidget(self.phase_label)
        self.progress_bar = QProgressBar(self.run_status_widget)
        self.progress_bar.setObjectName("learningTrainingProgress")
        self.progress_bar.setRange(0, 1000)
        self.progress_bar.setValue(0)
        self.progress_bar.setTextVisible(True)
        run_status_layout.addWidget(self.progress_bar)
        run_status_layout.addWidget(self.advanced_action_widget)
        root_layout.addWidget(self.run_status_widget)
        layout.addStretch(1)
        layout = results_layout
        self.results_help_button = self._add_help_header(
            layout,
            QCoreApplication.translate(
                "ImageTrainingPanel",
                "2. Результаты и проверка",
            ),
            LearningHelpTopic.RESULTS,
            "learningTrainingResultsHelpButton",
            QCoreApplication.translate(
                "ImageTrainingPanel",
                "Открыть подсказку по истории, метрикам и финальной проверке",
            ),
        )

        self.results_empty_widget = QWidget(self)
        self.results_empty_widget.setObjectName("learningTrainingResultsEmptyState")
        results_empty_layout = QVBoxLayout(self.results_empty_widget)
        results_empty_layout.setContentsMargins(0, 0, 0, 0)
        self.results_empty_label = QLabel(
            QCoreApplication.translate(
                "ImageTrainingPanel",
                "Запусков обучения пока нет. Подготовьте данные и выполните первый запуск.",
            ),
            self.results_empty_widget,
        )
        self._ui_translations.bind(self.results_empty_label, 'text', 'Запусков обучения пока нет. Подготовьте данные и выполните первый запуск.')
        self.results_empty_label.setWordWrap(True)
        results_empty_layout.addWidget(self.results_empty_label)
        self.results_go_to_setup_button = QPushButton(
            QCoreApplication.translate(
                "ImageTrainingPanel",
                "Перейти к запуску",
            ),
            self.results_empty_widget,
        )
        self._ui_translations.bind(self.results_go_to_setup_button, 'text', 'Перейти к запуску')
        self.results_go_to_setup_button.setObjectName(
            "learningTrainingResultsGoToSetupButton"
        )
        self.results_go_to_setup_button.clicked.connect(
            lambda: self.workspace_tabs.setCurrentWidget(self.setup_scroll)
        )
        results_empty_layout.addWidget(self.results_go_to_setup_button)
        layout.addWidget(self.results_empty_widget)
        from .context_feedback.version_combo import PublishedVersionCombo
        self.dataset_version_combo = PublishedVersionCombo(self)
        layout.addWidget(self.dataset_version_combo)

        self.history_group = QGroupBox(
            QCoreApplication.translate(
                "ImageTrainingPanel",
                "История запусков",
            ),
            self,
        )
        self._ui_translations.bind(self.history_group, 'title', 'История запусков')
        history_group = self.history_group
        history_group.setObjectName("learningTrainingHistoryGroup")
        history_layout = QVBoxLayout(history_group)
        self.run_history_table = QTableWidget(0, 5, history_group)
        self.run_history_table.setHorizontalHeaderLabels(
            (
                QCoreApplication.translate("ImageTrainingPanel", "Состояние"),
                QCoreApplication.translate("ImageTrainingPanel", "Задача"),
                QCoreApplication.translate("ImageTrainingPanel", "Исполнитель"),
                QCoreApplication.translate("ImageTrainingPanel", "Модель"),
                QCoreApplication.translate("ImageTrainingPanel", "Эпохи"),
            )
        )
        self.run_history_table.horizontalHeader().setStretchLastSection(True)
        self.run_history_table.verticalHeader().setVisible(False)
        self.run_history_table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.run_history_table.setSelectionBehavior(
            QTableWidget.SelectionBehavior.SelectRows
        )
        self.run_history_table.setSelectionMode(
            QTableWidget.SelectionMode.SingleSelection
        )
        self.run_history_table.currentCellChanged.connect(
            self._show_selected_run_history
        )
        history_layout.addWidget(self.run_history_table)
        self.run_history_details_label = QLabel(
            QCoreApplication.translate(
                "ImageTrainingPanel",
                "Запусков обучения пока нет.",
            ),
            history_group,
        )
        self._ui_translations.bind(self.run_history_details_label, 'text', 'Запусков обучения пока нет.')
        self.run_history_details_label.setWordWrap(True)
        history_layout.addWidget(self.run_history_details_label)
        self.run_snapshot_button = QPushButton(
            QCoreApplication.translate(
                "ImageTrainingPanel",
                "Экспорт снимка…",
            ),
            history_group,
        )
        self._ui_translations.bind(self.run_snapshot_button, 'text', 'Экспорт снимка…')
        self.run_snapshot_button.setObjectName("learningTrainingRunSnapshotButton")
        self.run_snapshot_button.setToolTip(
            QCoreApplication.translate(
                "ImageTrainingPanel",
                "Сохранить согласованный снимок запуска вместе с зафиксированными данными, моделью и результатами без остановки обучения.",
            )
        )
        self._ui_translations.bind(self.run_snapshot_button, 'toolTip', 'Сохранить согласованный снимок запуска вместе с зафиксированными данными, моделью и результатами без остановки обучения.')
        self.run_snapshot_button.setEnabled(False)
        self.run_snapshot_button.clicked.connect(self._request_selected_run_snapshot)
        history_layout.addWidget(self.run_snapshot_button)
        self.run_runtime_button = QPushButton(
            QCoreApplication.translate(
                "ImageTrainingPanel",
                "Открыть запуск",
            ),
            history_group,
        )
        self._ui_translations.bind(self.run_runtime_button, 'text', 'Открыть запуск')
        self.run_runtime_button.setObjectName("learningTrainingRunRuntimeButton")
        self.run_runtime_button.setSizePolicy(
            QSizePolicy.Policy.Expanding,
            QSizePolicy.Policy.Fixed,
        )
        self.run_runtime_button.setMinimumHeight(
            max(32, self.run_runtime_button.sizeHint().height())
        )
        self.run_runtime_button.setToolTip(
            QCoreApplication.translate(
                "ImageTrainingPanel",
                "Наблюдать точный запуск обучения: прогресс, метрики, журналы, контрольные точки и артефакты.",
            )
        )
        self._ui_translations.bind(self.run_runtime_button, 'toolTip', 'Наблюдать точный запуск обучения: прогресс, метрики, журналы, контрольные точки и артефакты.')
        self.run_runtime_button.setEnabled(False)
        self.run_runtime_button.clicked.connect(self._request_selected_run_runtime)
        history_layout.addWidget(self.run_runtime_button)

        self.comparison_choice_group = QGroupBox(
            QCoreApplication.translate(
                "ImageTrainingPanel",
                "Сравнить завершённые запуски",
            ),
            history_group,
        )
        self._ui_translations.bind(self.comparison_choice_group, 'title', 'Сравнить завершённые запуски')
        comparison_choice_group = self.comparison_choice_group
        comparison_choice_group.setObjectName("learningTrainingComparisonChoiceGroup")
        comparison_choice_layout = QVBoxLayout(comparison_choice_group)
        self.run_comparison_help_label = QLabel(comparison_choice_group)
        self.run_comparison_help_label.setWordWrap(True)
        comparison_choice_layout.addWidget(self.run_comparison_help_label)
        comparison_form = QFormLayout()
        self._configure_responsive_form(comparison_form)
        self.run_comparison_left_combo = QComboBox(comparison_choice_group)
        self.run_comparison_left_combo.setObjectName(
            "learningTrainingComparisonLeftCombo"
        )
        self.run_comparison_left_combo.setAccessibleName(
            QCoreApplication.translate("ImageTrainingPanel", "Запуск A")
        )
        self._ui_translations.bind(self.run_comparison_left_combo, 'accessibleName', 'Запуск A')
        comparison_form.addRow(
            QCoreApplication.translate("ImageTrainingPanel", "Запуск A:"),
            self.run_comparison_left_combo,
        )
        self._ui_translations.bind(comparison_form.labelForField(self.run_comparison_left_combo), 'text', 'Запуск A:')
        self.run_comparison_right_combo = QComboBox(comparison_choice_group)
        self.run_comparison_right_combo.setObjectName(
            "learningTrainingComparisonRightCombo"
        )
        self.run_comparison_right_combo.setAccessibleName(
            QCoreApplication.translate("ImageTrainingPanel", "Запуск B")
        )
        self._ui_translations.bind(self.run_comparison_right_combo, 'accessibleName', 'Запуск B')
        comparison_form.addRow(
            QCoreApplication.translate("ImageTrainingPanel", "Запуск B:"),
            self.run_comparison_right_combo,
        )
        self._ui_translations.bind(comparison_form.labelForField(self.run_comparison_right_combo), 'text', 'Запуск B:')
        comparison_choice_layout.addLayout(comparison_form)
        self.run_comparison_button = QPushButton(
            QCoreApplication.translate("ImageTrainingPanel", "Сравнить"),
            comparison_choice_group,
        )
        self._ui_translations.bind(self.run_comparison_button, 'text', 'Сравнить')
        self.run_comparison_button.setObjectName("learningTrainingComparisonButton")
        self.run_comparison_button.setEnabled(False)
        self.run_comparison_button.clicked.connect(self._request_run_comparison)
        self.run_comparison_left_combo.currentIndexChanged.connect(
            self._sync_run_comparison_action
        )
        self.run_comparison_right_combo.currentIndexChanged.connect(
            self._sync_run_comparison_action
        )
        comparison_choice_layout.addWidget(self.run_comparison_button)
        history_layout.addWidget(comparison_choice_group)
        layout.addWidget(history_group)

        self.run_comparison_group = QGroupBox(
            QCoreApplication.translate(
                "ImageTrainingPanel",
                "Сравнение запусков",
            ),
            self,
        )
        self._ui_translations.bind(self.run_comparison_group, 'title', 'Сравнение запусков')
        self.run_comparison_group.setObjectName("learningTrainingComparisonGroup")
        run_comparison_layout = QVBoxLayout(self.run_comparison_group)
        self.run_comparison_status_label = QLabel(self.run_comparison_group)
        self.run_comparison_status_label.setWordWrap(True)
        run_comparison_layout.addWidget(self.run_comparison_status_label)
        self.run_comparison_table = QTableWidget(0, 4, self.run_comparison_group)
        self.run_comparison_table.setObjectName("learningTrainingComparisonTable")
        self.run_comparison_table.setHorizontalHeaderLabels(
            (
                QCoreApplication.translate("ImageTrainingPanel", "Метрика"),
                QCoreApplication.translate("ImageTrainingPanel", "Запуск A"),
                QCoreApplication.translate("ImageTrainingPanel", "Запуск B"),
                QCoreApplication.translate("ImageTrainingPanel", "B − A"),
            )
        )
        self.run_comparison_table.horizontalHeader().setStretchLastSection(True)
        self.run_comparison_table.verticalHeader().setVisible(False)
        self.run_comparison_table.setEditTriggers(
            QTableWidget.EditTrigger.NoEditTriggers
        )
        self.run_comparison_table.setSelectionMode(
            QTableWidget.SelectionMode.NoSelection
        )
        run_comparison_layout.addWidget(self.run_comparison_table)
        self.run_comparison_group.setVisible(False)
        layout.addWidget(self.run_comparison_group)

        self.metrics_group = QGroupBox(
            QCoreApplication.translate(
                "ImageTrainingPanel",
                "Оценка на отложенной выборке",
            ),
            self,
        )
        self._ui_translations.bind(self.metrics_group, 'title', 'Оценка на отложенной выборке')
        metrics_group = self.metrics_group
        metrics_layout = QVBoxLayout(metrics_group)
        self.evaluation_tabs = QTabWidget(metrics_group)
        self.metrics_table = QTableWidget(0, 2, self.evaluation_tabs)
        self.metrics_table.setObjectName("learningTrainingMetricsTable")
        self.metrics_table.setHorizontalHeaderLabels(
            (
                QCoreApplication.translate("ImageTrainingPanel", "Метрика"),
                QCoreApplication.translate("ImageTrainingPanel", "Значение"),
            )
        )
        self.metrics_table.horizontalHeader().setSectionResizeMode(
            0, QHeaderView.ResizeMode.Stretch
        )
        self.metrics_table.horizontalHeader().setSectionResizeMode(
            1, QHeaderView.ResizeMode.ResizeToContents
        )
        self.metrics_table.verticalHeader().setVisible(False)
        self.metrics_table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.metrics_table.setSelectionMode(QTableWidget.SelectionMode.NoSelection)
        self.evaluation_tabs.addTab(
            self.metrics_table,
            QCoreApplication.translate("ImageTrainingPanel", "Итог"),
        )
        self._ui_translations.bind(self.evaluation_tabs, 'tabText', 'Итог', index=self.evaluation_tabs.count()-1)
        self.per_class_table = QTableWidget(0, 5, self.evaluation_tabs)
        self._set_per_class_headers(average_precision=False)
        self.per_class_table.horizontalHeader().setStretchLastSection(True)
        self.per_class_table.verticalHeader().setVisible(False)
        self.per_class_table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.per_class_table.setSelectionMode(QTableWidget.SelectionMode.NoSelection)
        self.evaluation_tabs.addTab(
            self.per_class_table,
            QCoreApplication.translate("ImageTrainingPanel", "По классам"),
        )
        self._ui_translations.bind(self.evaluation_tabs, 'tabText', 'По классам', index=self.evaluation_tabs.count()-1)
        self.confusion_table = QTableWidget(0, 0, self.evaluation_tabs)
        self.confusion_table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.confusion_table.setSelectionMode(QTableWidget.SelectionMode.NoSelection)
        self.evaluation_tabs.addTab(
            self.confusion_table,
            QCoreApplication.translate("ImageTrainingPanel", "Матрица ошибок"),
        )
        self._ui_translations.bind(self.evaluation_tabs, 'tabText', 'Матрица ошибок', index=self.evaluation_tabs.count()-1)
        self.error_list = QListWidget(self.evaluation_tabs)
        self.error_list.itemActivated.connect(self._open_error_sample)
        self.evaluation_tabs.addTab(
            self.error_list,
            QCoreApplication.translate("ImageTrainingPanel", "Ошибки"),
        )
        self._ui_translations.bind(self.evaluation_tabs, 'tabText', 'Ошибки', index=self.evaluation_tabs.count()-1)
        metrics_layout.addWidget(self.evaluation_tabs)
        self.correction_explanation_label = QLabel(
            QCoreApplication.translate(
                "ImageTrainingPanel",
                "Ошибки исходной версии нельзя исправлять задним числом. "
                "Screph создаст связанный черновик, откроет первую ошибку на Canvas "
                "и сохранит diff в следующей версии.",
            ),
            metrics_group,
        )
        self._ui_translations.bind(self.correction_explanation_label, 'text', 'Ошибки исходной версии нельзя исправлять задним числом. Screph создаст связанный черновик, откроет первую ошибку на Canvas и сохранит diff в следующей версии.')
        self.correction_explanation_label.setWordWrap(True)
        metrics_layout.addWidget(self.correction_explanation_label)
        self.correction_button = QPushButton(
            QCoreApplication.translate(
                "ImageTrainingPanel",
                "Черновик исправлений",
            ),
            metrics_group,
        )
        self._ui_translations.bind(self.correction_button, 'text', 'Черновик исправлений')
        self.correction_button.clicked.connect(self._request_correction_draft)
        metrics_layout.addWidget(self.correction_button)
        layout.insertWidget(layout.indexOf(self.history_group), metrics_group)

        self.final_evaluation_group = QGroupBox(
            QCoreApplication.translate(
                "ImageTrainingPanel",
                "Финальная проверка на test",
            ),
            self,
        )
        self._ui_translations.bind(self.final_evaluation_group, 'title', 'Финальная проверка на test')
        self.final_evaluation_group.setObjectName("learningFinalEvaluationGroup")
        final_evaluation_layout = QVBoxLayout(self.final_evaluation_group)
        self.final_evaluation_status_label = QLabel(self.final_evaluation_group)
        self.final_evaluation_status_label.setWordWrap(True)
        self.final_evaluation_status_label.setText(
            QCoreApplication.translate(
                "ImageTrainingPanel",
                "Сначала завершите обучение. Если версия содержит locked test, Screph предложит отдельную однократную проверку кандидата.",
            )
        )
        self._ui_translations.bind(self.final_evaluation_status_label, 'text', 'Сначала завершите обучение. Если версия содержит locked test, Screph предложит отдельную однократную проверку кандидата.')
        final_evaluation_layout.addWidget(self.final_evaluation_status_label)
        self.final_evaluation_button = QPushButton(
            QCoreApplication.translate(
                "ImageTrainingPanel",
                "Финальная проверка…",
            ),
            self.final_evaluation_group,
        )
        self._ui_translations.bind(self.final_evaluation_button, 'text', 'Финальная проверка…')
        self.final_evaluation_button.setObjectName("learningFinalEvaluationButton")
        self.final_evaluation_button.setEnabled(False)
        self.final_evaluation_button.clicked.connect(self._request_final_evaluation)
        final_evaluation_layout.addWidget(self.final_evaluation_button)
        self.final_evaluation_table = QTableWidget(
            0,
            2,
            self.final_evaluation_group,
        )
        self.final_evaluation_table.setObjectName("learningFinalEvaluationTable")
        self.final_evaluation_table.setHorizontalHeaderLabels(
            (
                QCoreApplication.translate("ImageTrainingPanel", "Метрика"),
                QCoreApplication.translate("ImageTrainingPanel", "Test"),
            )
        )
        self.final_evaluation_table.horizontalHeader().setStretchLastSection(True)
        self.final_evaluation_table.verticalHeader().setVisible(False)
        self.final_evaluation_table.setEditTriggers(
            QTableWidget.EditTrigger.NoEditTriggers
        )
        self.final_evaluation_table.setSelectionMode(
            QTableWidget.SelectionMode.NoSelection
        )
        self.final_evaluation_table.setVisible(False)
        final_evaluation_layout.addWidget(self.final_evaluation_table)
        layout.insertWidget(
            layout.indexOf(self.history_group), self.final_evaluation_group
        )
        layout.addStretch(1)
        layout = model_layout
        self.model_help_button = self._add_help_header(
            layout,
            QCoreApplication.translate(
                "ImageTrainingPanel",
                "3. Выпуск и применение модели",
            ),
            LearningHelpTopic.MODEL,
            "learningTrainingModelHelpButton",
            QCoreApplication.translate(
                "ImageTrainingPanel",
                "Открыть подсказку по выпуску, проверке и экспорту модели",
            ),
        )

        self.model_empty_widget = QWidget(self)
        self.model_empty_widget.setObjectName("learningTrainingModelEmptyState")
        model_empty_layout = QVBoxLayout(self.model_empty_widget)
        model_empty_layout.setContentsMargins(0, 0, 0, 0)
        self.model_empty_label = QLabel(
            QCoreApplication.translate(
                "ImageTrainingPanel",
                "Здесь появится кандидат после успешного обучения.",
            ),
            self.model_empty_widget,
        )
        self._ui_translations.bind(self.model_empty_label, 'text', 'Здесь появится кандидат после успешного обучения.')
        self.model_empty_label.setWordWrap(True)
        model_empty_layout.addWidget(self.model_empty_label)
        self.model_go_to_setup_button = QPushButton(
            QCoreApplication.translate(
                "ImageTrainingPanel",
                "Перейти к запуску",
            ),
            self.model_empty_widget,
        )
        self._ui_translations.bind(self.model_go_to_setup_button, 'text', 'Перейти к запуску')
        self.model_go_to_setup_button.setObjectName(
            "learningTrainingModelGoToSetupButton"
        )
        self.model_go_to_setup_button.clicked.connect(
            lambda: self.workspace_tabs.setCurrentWidget(self.setup_scroll)
        )
        model_empty_layout.addWidget(self.model_go_to_setup_button)
        layout.addWidget(self.model_empty_widget)

        from .model_catalog_status import ModelCatalogStatus
        self.model_catalog_status = ModelCatalogStatus(self)
        layout.addWidget(self.model_catalog_status)

        self.candidate_group = QGroupBox(
            QCoreApplication.translate("ImageTrainingPanel", "Модель"),
            self,
        )
        self._ui_translations.bind(self.candidate_group, 'title', 'Модель')
        candidate_group = self.candidate_group
        candidate_layout = QVBoxLayout(candidate_group)
        self.candidate_label = QLabel(
            QCoreApplication.translate(
                "ImageTrainingPanel",
                "После обучения здесь появится кандидат модели.",
            ),
            candidate_group,
        )
        self._ui_translations.bind(self.candidate_label, 'text', 'После обучения здесь появится кандидат модели.')
        self.candidate_label.setWordWrap(True)
        candidate_layout.addWidget(self.candidate_label)
        self.promoted_summary_label = QLabel(
            QCoreApplication.translate(
                "ImageTrainingPanel",
                "Выпущенных моделей проекта пока нет.",
            ),
            candidate_group,
        )
        self._ui_translations.bind(self.promoted_summary_label, 'text', 'Выпущенных моделей проекта пока нет.')
        self.promoted_summary_label.setWordWrap(True)
        candidate_layout.addWidget(self.promoted_summary_label)
        self.promoted_combo = QComboBox(candidate_group)
        self.promoted_combo.setAccessibleName(
            QCoreApplication.translate(
                "ImageTrainingPanel",
                "Выпущенные модели проекта",
            )
        )
        self._ui_translations.bind(self.promoted_combo, 'accessibleName', 'Выпущенные модели проекта')
        self.promoted_combo.currentIndexChanged.connect(self._on_promoted_combo_changed)
        candidate_layout.addWidget(self.promoted_combo)
        self.promote_button = QPushButton(
            QCoreApplication.translate(
                "ImageTrainingPanel",
                "Выпустить кандидата…",
            ),
            candidate_group,
        )
        self._ui_translations.bind(self.promote_button, 'text', 'Выпустить кандидата…')
        self.promote_button.clicked.connect(self._request_promotion)
        candidate_layout.addWidget(self.promote_button)
        self.make_active_button = QPushButton(
            QCoreApplication.translate(
                "ImageTrainingPanel",
                "Сделать основной",
            ),
            candidate_group,
        )
        self._ui_translations.bind(self.make_active_button, 'text', 'Сделать основной')
        self.make_active_button.setObjectName("learningMakeModelActiveButton")
        self.make_active_button.clicked.connect(self._request_make_active)
        candidate_layout.addWidget(self.make_active_button)
        self.export_button = QPushButton(
            QCoreApplication.translate("ImageTrainingPanel", "Экспортировать…"),
            candidate_group,
        )
        self._ui_translations.bind(self.export_button, 'text', 'Экспортировать…')
        self.export_button.clicked.connect(self._request_export)
        candidate_layout.addWidget(self.export_button)
        self.application_profile_button = QPushButton(
            QCoreApplication.translate(
                "ImageTrainingPanel",
                "Описание и роль модели…",
            ),
            candidate_group,
        )
        self._ui_translations.bind(self.application_profile_button, 'text', 'Описание и роль модели…')
        self.application_profile_button.setObjectName(
            "learningModelApplicationProfileButton"
        )
        self.application_profile_button.setMinimumHeight(32)
        self.application_profile_button.clicked.connect(
            self._request_application_profile
        )
        candidate_layout.addWidget(self.application_profile_button)
        layout.addWidget(candidate_group)

        self.inference_group = QGroupBox(
            QCoreApplication.translate(
                "ImageTrainingPanel",
                "ЭКСПЕРИМЕНТАЛЬНО · Проверка модели",
            ),
            self,
        )
        self._ui_translations.bind(self.inference_group, 'title', 'ЭКСПЕРИМЕНТАЛЬНО · Проверка модели')
        inference_group = self.inference_group
        inference_group.setObjectName("learningInferencePreviewGroup")
        inference_layout = QVBoxLayout(inference_group)
        self.inference_explanation_label = QLabel(
            QCoreApplication.translate(
                "ImageTrainingPanel",
                "Локальный предпросмотр на новых изображениях. Это не оценка "
                "качества и не использует test split. В окне «Запуск и проверка» можно "
                "проверить как свежий результат обучения до выпуска, так и "
                "выбранную выпущенную модель на изображении, видео или live-экране.",
            ),
            inference_group,
        )
        self._ui_translations.bind(self.inference_explanation_label, 'text', 'Локальный предпросмотр на новых изображениях. Это не оценка качества и не использует test split. В окне «Запуск и проверка» можно проверить как свежий результат обучения до выпуска, так и выбранную выпущенную модель на изображении, видео или live-экране.')
        self.inference_explanation_label.setWordWrap(True)
        inference_layout.addWidget(self.inference_explanation_label)
        inference_form = QFormLayout()
        self._configure_responsive_form(inference_form)
        self.inference_threshold_spin = QDoubleSpinBox(inference_group)
        self.inference_threshold_spin.setObjectName("learningInferenceThreshold")
        self.inference_threshold_spin.setRange(0.05, 0.95)
        self.inference_threshold_spin.setSingleStep(0.05)
        self.inference_threshold_spin.setDecimals(2)
        self.inference_threshold_spin.setValue(0.5)
        self.inference_threshold_spin.valueChanged.connect(
            self.inference_threshold_changed.emit
        )
        inference_form.addRow(
            QCoreApplication.translate(
                "ImageTrainingPanel",
                "Показывать от уверенности:",
            ),
            self.inference_threshold_spin,
        )
        self._ui_translations.bind(inference_form.labelForField(self.inference_threshold_spin), 'text', 'Показывать от уверенности:')
        self.model_runtime_device_combo = QComboBox(inference_group)
        self.model_runtime_device_combo.setObjectName("learningImageModelRuntimeDevice")
        self.model_runtime_device_combo.addItem("CPU", "cpu")
        self.model_runtime_device_combo.addItem("CUDA", "cuda")
        self.model_runtime_device_combo.setToolTip(
            QCoreApplication.translate(
                "ImageTrainingPanel",
                "Устройство проверки модели. Недоступная CUDA даст "
                "ошибку и не будет заменена CPU.",
            )
        )
        self._ui_translations.bind(self.model_runtime_device_combo, 'toolTip', 'Устройство проверки модели. Недоступная CUDA даст ошибку и не будет заменена CPU.')
        inference_form.addRow(
            QCoreApplication.translate(
                "ImageTrainingPanel",
                "Устройство проверки модели:",
            ),
            self.model_runtime_device_combo,
        )
        self._ui_translations.bind(inference_form.labelForField(self.model_runtime_device_combo), 'text', 'Устройство проверки модели:')
        inference_layout.addLayout(inference_form)
        self.inference_button = QPushButton(
            QCoreApplication.translate(
                "ImageTrainingPanel",
                "Проверить на изображениях…",
            ),
            inference_group,
        )
        self._ui_translations.bind(self.inference_button, 'text', 'Проверить на изображениях…')
        self.inference_button.setObjectName("learningInferencePreviewButton")
        self.inference_button.clicked.connect(self._request_inference_preview)
        inference_layout.addWidget(self.inference_button)
        self.candidate_runtime_button = QPushButton(
            QCoreApplication.translate(
                "ImageTrainingPanel",
                "Проверить кандидата",
            ),
            inference_group,
        )
        self._ui_translations.bind(self.candidate_runtime_button, 'text', 'Проверить кандидата')
        self.candidate_runtime_button.setObjectName(
            "learningCandidateModelRuntimeButton"
        )
        self.candidate_runtime_button.setSizePolicy(
            QSizePolicy.Policy.Expanding,
            QSizePolicy.Policy.Fixed,
        )
        self.candidate_runtime_button.setMinimumHeight(
            max(32, self.candidate_runtime_button.sizeHint().height())
        )
        self.candidate_runtime_button.setToolTip(
            QCoreApplication.translate(
                "ImageTrainingPanel",
                "Открыть точный candidate manifest последнего обучения без "
                "предварительного выпуска модели.",
            )
        )
        self._ui_translations.bind(self.candidate_runtime_button, 'toolTip', 'Открыть точный candidate manifest последнего обучения без предварительного выпуска модели.')
        self.candidate_runtime_button.clicked.connect(
            self._request_candidate_model_runtime
        )
        inference_layout.addWidget(self.candidate_runtime_button)
        self.model_runtime_button = QPushButton(
            QCoreApplication.translate(
                "ImageTrainingPanel",
                "Проверить модель",
            ),
            inference_group,
        )
        self._ui_translations.bind(self.model_runtime_button, 'text', 'Проверить модель')
        self.model_runtime_button.setObjectName("learningReleasedModelRuntimeButton")
        self.model_runtime_button.setSizePolicy(
            QSizePolicy.Policy.Expanding,
            QSizePolicy.Policy.Fixed,
        )
        self.model_runtime_button.setMinimumHeight(
            max(32, self.model_runtime_button.sizeHint().height())
        )
        self.model_runtime_button.setToolTip(
            QCoreApplication.translate(
                "ImageTrainingPanel",
                "Открыть exact promoted model в окне «Запуск и проверка» и выбрать "
                "изображение, видео либо текущий Capture monitor/region.",
            )
        )
        self._ui_translations.bind(self.model_runtime_button, 'toolTip', 'Открыть exact promoted model в окне «Запуск и проверка» и выбрать изображение, видео либо текущий Capture monitor/region.')
        self.model_runtime_button.clicked.connect(self._request_model_runtime)
        inference_layout.addWidget(self.model_runtime_button)
        self.inference_status_label = QLabel(
            QCoreApplication.translate(
                "ImageTrainingPanel",
                "Выберите модель проекта и новые изображения для проверки.",
            ),
            inference_group,
        )
        self._ui_translations.bind(self.inference_status_label, 'text', 'Выберите модель проекта и новые изображения для проверки.')
        self.inference_status_label.setObjectName("learningInferenceStatus")
        self.inference_status_label.setWordWrap(True)
        inference_layout.addWidget(self.inference_status_label)
        inference_navigation = QHBoxLayout()
        self.inference_previous_button = QPushButton(
            QCoreApplication.translate("ImageTrainingPanel", "← Предыдущее"),
            inference_group,
        )
        set_compact_icon(self.inference_previous_button, QCoreApplication.translate("ImageTrainingPanel", "← Предыдущее"), glyph='chevron-left')
        self._ui_translations.bind_compact(self.inference_previous_button, '← Предыдущее', glyph='chevron-left', tooltip_source="Показать предыдущее изображение во время проверки модели.")
        self.inference_previous_button.clicked.connect(
            self.inference_previous_requested.emit
        )
        inference_navigation.addWidget(self.inference_previous_button)
        self.inference_next_button = QPushButton(
            QCoreApplication.translate("ImageTrainingPanel", "Следующее →"),
            inference_group,
        )
        set_compact_icon(self.inference_next_button, QCoreApplication.translate("ImageTrainingPanel", "Следующее →"), glyph='chevron-right')
        self._ui_translations.bind_compact(self.inference_next_button, 'Следующее →', glyph='chevron-right', tooltip_source="Показать следующее изображение во время проверки модели.")
        self.inference_next_button.clicked.connect(self.inference_next_requested.emit)
        inference_navigation.addWidget(self.inference_next_button)
        self.inference_close_button = QPushButton(
            QCoreApplication.translate("ImageTrainingPanel", "Закрыть проверку"),
            inference_group,
        )
        self._ui_translations.bind(self.inference_close_button, 'text', 'Закрыть проверку')
        self.inference_close_button.clicked.connect(self.inference_close_requested.emit)
        inference_navigation.addWidget(self.inference_close_button)
        inference_navigation.addStretch(1)
        inference_layout.addLayout(inference_navigation)
        layout.addWidget(inference_group)
        layout.addStretch(1)

        self.device_combo.currentIndexChanged.connect(
            self._on_training_environment_option_changed
        )
        self.pretrained_checkbox.toggled.connect(
            self._on_training_environment_option_changed
        )
        for control in (
            self.architecture_combo,
            self.epochs_spin,
            self.batch_spin,
            self.learning_rate_spin,
            self.image_size_spin,
            self.validation_spin,
            self.test_fraction_spin,
            self.pretrained_checkbox,
            self.augmentation_checkbox,
            self.executor_combo,
            self.local_lifecycle_combo,
            self.ray_workers_spin,
            self.ray_gpu_checkbox,
        ):
            signal = (
                control.toggled
                if isinstance(control, QCheckBox)
                else (
                    control.valueChanged
                    if isinstance(control, (QSpinBox, QDoubleSpinBox))
                    else control.currentIndexChanged
                )
            )
            signal.connect(self._on_advanced_parameters_changed)
        self.device_combo.currentIndexChanged.connect(self._on_advanced_device_changed)
        self._configure_button_tooltips()
        self.workspace_tabs.currentChanged.connect(self._sync_run_status)
        make_child_push_buttons_compact(self)
        self._populate_run_comparison_choices()
        self._sync_presentation()
        self._update_next_step()
        self._update_environment_status()
        self._sync_simple_controls_from_advanced()
        self._update_launch_summaries()
        self.set_display_mode(self._display_mode)
        self._sync_state()
        self._ui_translations.retranslated.connect(self._retranslate_dynamic_ui)

    def _retranslate_dynamic_ui(self):
        self._update_next_step()
        self._update_launch_summaries()
        self._update_environment_status()
        self.refresh_readiness()

    def bind(
        self,
        store: (
            ClassificationDraftStore
            | DetectionDraftStore
            | SegmentationDraftStore
            | None
        ),
        artifacts: ArtifactStore | None,
    ) -> None:
        if self._running:
            raise RuntimeError("Cannot switch datasets while training is running")
        self._store = store
        self._artifacts = artifacts
        self.dataset_version_combo.clear()
        self._feedback_current_run = None
        self._invalidate_environment_probe()
        self._configure_task()
        self.progress_bar.setValue(0)
        self.phase_label.clear()
        self.set_metrics(())
        self.set_evaluation_details({})
        self.set_candidate(None)
        self.clear_preprocessing_preview()
        self.clear_inference_preview()
        self.set_project_models(
            (),
            active_model_ids={},
            current_task_ref=(
                self._store.summary().task_ref if self._store is not None else ""
            ),
        )
        self.refresh_readiness()
        self._request_environment_probe()

    def _add_help_header(
        self,
        layout: QVBoxLayout,
        title: str,
        topic: LearningHelpTopic,
        object_name: str,
        tooltip: str,
    ) -> LearningHelpButton:
        parent = layout.parentWidget()
        if parent is None:
            raise RuntimeError("Learning help header requires a widget-owned layout")
        row = QHBoxLayout()
        label = QLabel(title, parent)
        sources = {
            "learningTrainingSetupHelpButton": "1. Подготовка запуска",
            "learningTrainingResultsHelpButton": "2. Результаты и проверка",
            "learningTrainingModelHelpButton": "3. Выпуск и применение модели",
        }
        self._ui_translations.bind(label, "text", sources[object_name])
        label.setObjectName(f"{object_name}Label")
        row.addWidget(label, 1)
        button = LearningHelpButton(
            topic,
            object_name=object_name,
            tooltip=tooltip,
            parent=parent,
        )
        row.addWidget(button)
        layout.addLayout(row)
        return button

    def _configure_button_tooltips(self) -> None:
        controls = (
            (
                self.environment_repair_button,
                "learningTrainingEnvironmentRepairButton",
                QT_TRANSLATE_NOOP(
                    "ImageTrainingPanel",
                    "Устранить показанную выше проблему ML-компонентов, устройства или весов.",
                ),
            ),
            (
                self.ray_auth_token_browse,
                "learningTrainingRayTokenBrowseButton",
                QT_TRANSLATE_NOOP(
                    "ImageTrainingPanel",
                    "Выбрать файл токена для подключения к Ray-кластеру.",
                ),
            ),
            (
                self.start_button,
                "learningTrainingPrepareButton",
                QT_TRANSLATE_NOOP(
                    "ImageTrainingPanel",
                    "Зафиксировать версию данных и показать фактические преобразования до начала обучения.",
                ),
            ),
            (
                self.cancel_button,
                "learningTrainingCancelButton",
                QT_TRANSLATE_NOOP(
                    "ImageTrainingPanel",
                    "Остановить активное обучение. Кнопка доступна только во время запуска.",
                ),
            ),
            (
                self.resume_button,
                "learningTrainingResumeButton",
                QT_TRANSLATE_NOOP(
                    "ImageTrainingPanel",
                    "Продолжить прерванный запуск из сохранённой контрольной точки.",
                ),
            ),
            (
                self.preprocessing_previous_button,
                "learningTrainingPreviewPreviousButton",
                QT_TRANSLATE_NOOP(
                    "ImageTrainingPanel",
                    "Показать предыдущий пример подготовленного входа модели.",
                ),
            ),
            (
                self.preprocessing_next_button,
                "learningTrainingPreviewNextButton",
                QT_TRANSLATE_NOOP(
                    "ImageTrainingPanel",
                    "Показать следующий пример подготовленного входа модели.",
                ),
            ),
            (
                self.preprocessing_variant_button,
                "learningTrainingPreviewVariantButton",
                QT_TRANSLATE_NOOP(
                    "ImageTrainingPanel",
                    "Показать другой воспроизводимый вариант случайных преобразований.",
                ),
            ),
            (
                self.training_continue_button,
                "learningTrainingContinueButton",
                QT_TRANSLATE_NOOP(
                    "ImageTrainingPanel",
                    "Начать обучение после проверки подготовленных изображений на Canvas.",
                ),
            ),
            (
                self.run_snapshot_button,
                "learningTrainingRunSnapshotButton",
                QT_TRANSLATE_NOOP(
                    "ImageTrainingPanel",
                    "Выберите запуск в истории, чтобы экспортировать согласованный снимок его данных и результатов.",
                ),
            ),
            (
                self.run_runtime_button,
                "learningTrainingRunRuntimeButton",
                QT_TRANSLATE_NOOP(
                    "ImageTrainingPanel",
                    "Выберите запуск в истории, чтобы открыть его прогресс и артефакты.",
                ),
            ),
            (
                self.run_comparison_button,
                "learningTrainingComparisonButton",
                QT_TRANSLATE_NOOP(
                    "ImageTrainingPanel",
                    "Выберите два совместимых завершённых запуска для сравнения метрик.",
                ),
            ),
            (
                self.correction_button,
                "learningTrainingCorrectionButton",
                QT_TRANSLATE_NOOP(
                    "ImageTrainingPanel",
                    "После оценки выберите ошибочные примеры и создайте черновик исправлений.",
                ),
            ),
            (
                self.final_evaluation_button,
                "learningFinalEvaluationButton",
                QT_TRANSLATE_NOOP(
                    "ImageTrainingPanel",
                    "Доступно для кандидата, если версия датасета содержит отдельную locked-test выборку.",
                ),
            ),
            (
                self.promote_button,
                "learningPromoteCandidateButton",
                QT_TRANSLATE_NOOP(
                    "ImageTrainingPanel",
                    "После успешного обучения выпустить кандидата с описанием назначения и ограничений.",
                ),
            ),
            (
                self.make_active_button,
                "learningMakeModelActiveButton",
                QT_TRANSLATE_NOOP(
                    "ImageTrainingPanel",
                    "Сделать выбранную выпущенную модель основной для её типа задачи.",
                ),
            ),
            (
                self.export_button,
                "learningExportModelButton",
                QT_TRANSLATE_NOOP(
                    "ImageTrainingPanel",
                    "Экспортировать выбранную выпущенную модель и связанные с ней сведения.",
                ),
            ),
            (
                self.application_profile_button,
                "learningModelApplicationProfileButton",
                QT_TRANSLATE_NOOP(
                    "ImageTrainingPanel",
                    "Описать назначение выбранной модели и её роль в программе.",
                ),
            ),
            (
                self.inference_button,
                "learningInferencePreviewButton",
                QT_TRANSLATE_NOOP(
                    "ImageTrainingPanel",
                    "Проверить выбранную выпущенную модель на изображениях текущего датасета.",
                ),
            ),
            (
                self.candidate_runtime_button,
                "learningCandidateModelRuntimeButton",
                QT_TRANSLATE_NOOP(
                    "ImageTrainingPanel",
                    "Открыть точный кандидат последнего обучения в окне «Запуск и проверка».",
                ),
            ),
            (
                self.model_runtime_button,
                "learningReleasedModelRuntimeButton",
                QT_TRANSLATE_NOOP(
                    "ImageTrainingPanel",
                    "Открыть выбранную выпущенную модель в окне «Запуск и проверка».",
                ),
            ),
            (
                self.inference_previous_button,
                "learningInferencePreviousButton",
                QT_TRANSLATE_NOOP(
                    "ImageTrainingPanel",
                    "Показать предыдущее изображение во время проверки модели.",
                ),
            ),
            (
                self.inference_next_button,
                "learningInferenceNextButton",
                QT_TRANSLATE_NOOP(
                    "ImageTrainingPanel",
                    "Показать следующее изображение во время проверки модели.",
                ),
            ),
            (
                self.inference_close_button,
                "learningInferenceCloseButton",
                QT_TRANSLATE_NOOP(
                    "ImageTrainingPanel",
                    "Закрыть текущую проверку модели и вернуть прежнее изображение Canvas.",
                ),
            ),
        )
        for button, object_name, source_text in controls:
            tooltip = QCoreApplication.translate("ImageTrainingPanel", source_text)
            button.setObjectName(object_name)
            if button.property("compactIconGlyph"):
                set_compact_icon(button, button.accessibleName(),
                                 glyph=button.property("compactIconGlyph"), tooltip=tooltip)
            else:
                button.setToolTip(tooltip)
                button.setAccessibleDescription(tooltip)
            button.setProperty("learningBaseTooltip", tooltip)

    def _add_workspace_page(
        self,
        title: str,
        object_name: str,
    ) -> tuple[QVBoxLayout, QScrollArea]:
        scroll = QScrollArea(self.workspace_tabs)
        scroll.setObjectName(object_name)
        scroll.setWidgetResizable(True)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        scroll.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        scroll.setSizePolicy(
            QSizePolicy.Policy.Expanding,
            QSizePolicy.Policy.Expanding,
        )
        scroll.setMinimumHeight(240)
        content = QWidget(scroll)
        content.setMinimumWidth(self._PAGE_CONTENT_MINIMUM_WIDTH)
        content.setSizePolicy(
            QSizePolicy.Policy.Expanding,
            QSizePolicy.Policy.MinimumExpanding,
        )
        page_layout = QVBoxLayout(content)
        page_layout.setContentsMargins(8, 8, 8, 8)
        page_layout.setSpacing(9)
        scroll.setWidget(content)
        self.workspace_tabs.addTab(scroll, title)
        return page_layout, scroll

    def _move_workflow_header(self, page_index: int) -> None:
        if not 0 <= page_index < len(self._workspace_page_layouts):
            return
        self._workspace_page_layouts[page_index].insertWidget(
            0,
            self.workflow_header_widget,
        )

    @staticmethod
    def _configure_responsive_form(form: QFormLayout) -> None:
        form.setFieldGrowthPolicy(QFormLayout.FieldGrowthPolicy.AllNonFixedFieldsGrow)
        form.setRowWrapPolicy(QFormLayout.RowWrapPolicy.WrapLongRows)

    @property
    def display_mode(self) -> LearningDisplayMode:
        return self._display_mode

    def set_display_mode(self, mode: LearningDisplayMode | str) -> None:
        self._display_mode = learning_display_mode(mode)
        simple = self._display_mode is LearningDisplayMode.SIMPLE
        self.training_help_button.setVisible(not simple)
        self.readiness_label.setVisible(not simple)
        self.environment_status_label.setVisible(not simple)
        repair_action, _repair_label = self._environment_repair()
        self.environment_repair_button.setVisible(not simple and bool(repair_action))
        self.simple_settings_group.setVisible(simple)
        self.advanced_settings_group.setVisible(not simple)
        self.execution_group.setVisible(not simple)
        self.launch_summary_group.setVisible(not simple)
        self.next_step_advanced_button.setVisible(simple)
        self._sync_presentation()
        self._update_next_step()

    def _request_advanced_mode(self) -> None:
        self.set_display_mode(LearningDisplayMode.ADVANCED)
        self.advanced_mode_requested.emit()

    def _preset_values(self, preset: str) -> dict[str, object]:
        task_ref = self.training_task_ref or CLASSIFICATION_TASK_REF
        task_values: dict[str, dict[str, dict[str, object]]] = {
            CLASSIFICATION_TASK_REF: {
                "quick": {
                    "epochs": 2,
                    "batch_size": 16,
                    "learning_rate": 0.001,
                    "image_size": 224,
                    "augmentation": False,
                },
                "balanced": {
                    "epochs": 10,
                    "batch_size": 16,
                    "learning_rate": 0.001,
                    "image_size": 224,
                    "augmentation": True,
                },
                "thorough": {
                    "epochs": 30,
                    "batch_size": 8,
                    "learning_rate": 0.0005,
                    "image_size": 224,
                    "augmentation": True,
                },
            },
            DETECTION_TASK_REF: {
                "quick": {
                    "epochs": 5,
                    "batch_size": 2,
                    "learning_rate": 0.0005,
                    "image_size": 320,
                    "augmentation": False,
                },
                "balanced": {
                    "epochs": 20,
                    "batch_size": 2,
                    "learning_rate": 0.0005,
                    "image_size": 320,
                    "augmentation": True,
                },
                "thorough": {
                    "epochs": 50,
                    "batch_size": 2,
                    "learning_rate": 0.0002,
                    "image_size": 512,
                    "augmentation": True,
                },
            },
            INSTANCE_SEGMENTATION_TASK_REF: {
                "quick": {
                    "epochs": 5,
                    "batch_size": 2,
                    "learning_rate": 0.0005,
                    "image_size": 512,
                    "augmentation": False,
                },
                "balanced": {
                    "epochs": 20,
                    "batch_size": 2,
                    "learning_rate": 0.0005,
                    "image_size": 512,
                    "augmentation": True,
                },
                "thorough": {
                    "epochs": 50,
                    "batch_size": 2,
                    "learning_rate": 0.0002,
                    "image_size": 640,
                    "augmentation": True,
                },
            },
        }
        return dict(task_values[task_ref][preset])

    def _select_simple_preset(self, preset: str) -> None:
        index = self.simple_preset_combo.findData(str(preset))
        if index < 0 or str(preset) == "custom":
            raise ValueError(f"Unsupported simple training preset: {preset}")
        self.simple_preset_combo.blockSignals(True)
        self.simple_preset_combo.setCurrentIndex(index)
        self.simple_preset_combo.blockSignals(False)
        self._apply_simple_preset(str(preset))

    def _on_simple_preset_changed(self, _index: int) -> None:
        if self._syncing_simple_controls:
            return
        preset = str(self.simple_preset_combo.currentData() or "")
        if preset != "custom":
            self._apply_simple_preset(preset)

    def _apply_simple_preset(self, preset: str) -> None:
        values = self._preset_values(preset)
        self._syncing_simple_controls = True
        try:
            self.epochs_spin.setValue(int(values["epochs"]))
            self.batch_spin.setValue(int(values["batch_size"]))
            self.learning_rate_spin.setValue(float(values["learning_rate"]))
            self.image_size_spin.setValue(int(values["image_size"]))
            if self.training_task_ref and self.training_architecture:
                model = training_model_definition(
                    self.training_task_ref,
                    self.training_architecture,
                )
                if model.fixed_image_size is not None:
                    self.image_size_spin.setValue(model.fixed_image_size)
            self.augmentation_checkbox.setChecked(bool(values["augmentation"]))
            preset_index = self.simple_preset_combo.findData(preset)
            self.simple_preset_combo.blockSignals(True)
            self.simple_preset_combo.setCurrentIndex(preset_index)
            self.simple_preset_combo.blockSignals(False)
        finally:
            self._syncing_simple_controls = False
        self._update_launch_summaries()
        self.refresh_readiness()

    def _on_simple_device_changed(self, _index: int) -> None:
        if self._syncing_simple_controls:
            return
        device = str(self.simple_device_combo.currentData() or "auto")
        advanced_index = self.device_combo.findData(device)
        if advanced_index < 0:
            raise ValueError(f"Unsupported training device: {device}")
        self.device_combo.setCurrentIndex(advanced_index)

    def _on_advanced_device_changed(self, *_args) -> None:
        self._sync_simple_controls_from_advanced()
        self._update_launch_summaries()

    def _on_advanced_parameters_changed(self, *_args) -> None:
        if self._syncing_simple_controls:
            return
        self._sync_simple_controls_from_advanced()
        self._update_launch_summaries()
        self.refresh_readiness()

    def _sync_simple_controls_from_advanced(self) -> None:
        self._syncing_simple_controls = True
        try:
            device_index = self.simple_device_combo.findData(
                self.device_combo.currentData()
            )
            if device_index >= 0:
                self.simple_device_combo.setCurrentIndex(device_index)
            matched = "custom"
            current = {
                "epochs": self.epochs_spin.value(),
                "batch_size": self.batch_spin.value(),
                "learning_rate": self.learning_rate_spin.value(),
                "image_size": self.image_size_spin.value(),
                "augmentation": self.augmentation_checkbox.isChecked(),
            }
            for preset in ("quick", "balanced", "thorough"):
                if current == self._preset_values(preset):
                    matched = preset
                    break
            preset_index = self.simple_preset_combo.findData(matched)
            if preset_index >= 0:
                self.simple_preset_combo.setCurrentIndex(preset_index)
        finally:
            self._syncing_simple_controls = False

    def _resolved_device_label(self) -> str:
        requested = str(self.device_combo.currentData() or "auto")
        if requested == "cpu":
            return "CPU"
        if requested == "cuda":
            return self._environment_cuda_device_name or "CUDA"
        if self._environment_probe_status != "ready":
            return QCoreApplication.translate(
                "ImageTrainingPanel",
                "будет определено после проверки",
            )
        return (
            self._environment_cuda_device_name or "CUDA"
            if self._environment_cuda_available
            else "CPU"
        )

    def _update_launch_summaries(self) -> None:
        architecture = self.architecture_combo.currentText() or "—"
        device = self._resolved_device_label()
        simple_text = QCoreApplication.translate(
            "ImageTrainingPanel",
            "{architecture} · {epochs} эпох · пакет {batch} · {device}",
        ).format(
            architecture=architecture,
            epochs=self.epochs_spin.value(),
            batch=self.batch_spin.value(),
            device=device,
        )
        self.simple_launch_summary_label.setText(simple_text)
        executor = (
            QCoreApplication.translate("ImageTrainingPanel", "локально")
            if self.executor_combo.currentData() == LOCAL_EXECUTOR
            else QCoreApplication.translate("ImageTrainingPanel", "Ray-кластер")
        )
        lifecycle = (
            QCoreApplication.translate("ImageTrainingPanel", "в фоне")
            if self.local_lifecycle_combo.currentData() == LOCAL_DETACHED
            else QCoreApplication.translate(
                "ImageTrainingPanel",
                "связан со Screph",
            )
        )
        effective_batch = self.batch_spin.value()
        if self.executor_combo.currentData() == RAY_EXECUTOR:
            effective_batch *= self.ray_workers_spin.value()
            lifecycle = QCoreApplication.translate(
                "ImageTrainingPanel",
                "внешний запуск",
            )
        self.launch_summary_label.setText(
            QCoreApplication.translate(
                "ImageTrainingPanel",
                "Архитектура: {architecture}. Устройство: {device}. "
                "Запуск: {executor}, {lifecycle}. Эпох: {epochs}; пакет на процесс: "
                "{batch}; эффективный пакет: {effective_batch}; learning rate: {rate}; "
                "размер входа: {image_size}; validation/test: {validation:.0%}/{test:.0%}; "
                "seed: {seed}; предобученные веса: {pretrained}; аугментации: {augmentation}.",
            ).format(
                architecture=architecture,
                device=device,
                executor=executor,
                lifecycle=lifecycle,
                epochs=self.epochs_spin.value(),
                batch=self.batch_spin.value(),
                effective_batch=effective_batch,
                rate=self.learning_rate_spin.value(),
                image_size=self.image_size_spin.value(),
                validation=self.validation_spin.value(),
                test=self.test_fraction_spin.value(),
                seed=self.seed_spin.value(),
                pretrained=(
                    QCoreApplication.translate("ImageTrainingPanel", "да")
                    if self.pretrained_checkbox.isChecked()
                    else QCoreApplication.translate("ImageTrainingPanel", "нет")
                ),
                augmentation=(
                    QCoreApplication.translate("ImageTrainingPanel", "да")
                    if self.augmentation_checkbox.isChecked()
                    else QCoreApplication.translate("ImageTrainingPanel", "нет")
                ),
            )
        )

    def _sync_presentation(self) -> None:
        simple = self._display_mode is LearningDisplayMode.SIMPLE
        self._sync_run_status()
        self.preprocessing_group.setVisible(
            not simple
            or self._preprocessing_preview_busy
            or self._preprocessing_preview_active
        )
        has_runs = bool(self._run_history)
        self.results_empty_widget.setVisible(simple and not has_runs)
        self.history_group.setVisible(not simple or has_runs)
        self.comparison_choice_group.setVisible(
            not simple or self.run_comparison_left_combo.count() >= 2
        )
        has_evaluation = (
            self._candidate is not None
            or self.metrics_table.rowCount() > 0
            or self.error_list.count() > 0
        )
        self.metrics_group.setVisible(not simple or has_evaluation)
        self.final_evaluation_group.setVisible(not simple)
        has_model = self._candidate is not None or self.promoted_combo.count() > 0
        self.model_empty_widget.setVisible(simple and not has_model)
        self.candidate_group.setVisible(not simple or has_model)
        self.inference_group.setVisible(
            not simple or self._inference_busy or self._inference_active
        )
        if simple:
            has_promoted = self.promoted_combo.count() > 0
            self.candidate_label.setVisible(self._candidate is not None)
            self.promote_button.setVisible(self._candidate is not None)
            self.promoted_summary_label.setVisible(has_promoted)
            self.promoted_combo.setVisible(has_promoted)
            self.make_active_button.setVisible(has_promoted)
            self.export_button.setVisible(has_promoted)
            self.application_profile_button.setVisible(has_promoted)
        else:
            for widget in (
                self.candidate_label,
                self.promote_button,
                self.promoted_summary_label,
                self.promoted_combo,
                self.make_active_button,
                self.export_button,
                self.application_profile_button,
            ):
                widget.show()

    def _sync_run_status(self, _page_index: int = -1) -> None:
        """Keep the existing run controls reachable on every workspace page."""

        advanced_setup = (
            self._display_mode is LearningDisplayMode.ADVANCED
            and self.workspace_tabs.currentWidget() is self.setup_scroll
        )
        self.start_button.setVisible(advanced_setup and not self._running)
        self.cancel_button.setVisible(self._running)
        self.advanced_action_widget.setVisible(advanced_setup or self._running)
        self.phase_label.setVisible(bool(self.phase_label.text()))
        self.progress_bar.setVisible(self._running)
        self.run_status_widget.setVisible(
            advanced_setup or self._running or bool(self.phase_label.text())
        )

    def _set_next_step(
        self,
        *,
        title: str,
        description: str,
        action: str = "",
        button_text: str = "",
        enabled: bool = True,
    ) -> None:
        self._next_step_action = action
        self.next_step_title_label.setText(title)
        self.next_step_description_label.setText(description)
        self.next_step_button.setText(button_text)
        self.next_step_button.setVisible(bool(action and button_text))
        self.next_step_button.setEnabled(bool(enabled))
        self.next_step_button.setToolTip(description)
        self.next_step_button.setAccessibleDescription(description)

    @staticmethod
    def _completed_training_lock_message() -> str:
        return QCoreApplication.translate(
            "ImageTrainingPanel",
            "Обучение с текущими данными и настройками уже успешно завершено. "
            "Измените данные или параметры обучения, чтобы запустить его повторно.",
        )

    def _update_next_step(self) -> None:
        if self._running:
            if self._preprocessing_preview_active:
                self._set_next_step(
                    title=QCoreApplication.translate(
                        "ImageTrainingPanel",
                        "Проверьте подготовленные изображения",
                    ),
                    description=QCoreApplication.translate(
                        "ImageTrainingPanel",
                        "Screph показывает фактический вход модели. Если преобразования выглядят правильно, подтвердите запуск.",
                    ),
                    action="continue",
                    button_text=QCoreApplication.translate(
                        "ImageTrainingPanel",
                        "Начать обучение",
                    ),
                )
            elif self._preprocessing_preview_busy:
                self._set_next_step(
                    title=QCoreApplication.translate(
                        "ImageTrainingPanel",
                        "Подготавливаем запуск",
                    ),
                    description=self.preprocessing_status_label.text(),
                    action="cancel",
                    button_text=QCoreApplication.translate(
                        "ImageTrainingPanel",
                        "Остановить",
                    ),
                )
            else:
                self._set_next_step(
                    title=QCoreApplication.translate(
                        "ImageTrainingPanel",
                        "Обучение выполняется",
                    ),
                    description=(
                        self.phase_label.text()
                        or QCoreApplication.translate(
                            "ImageTrainingPanel",
                            "Прогресс и результаты сохраняются в проекте.",
                        )
                    ),
                    action="cancel",
                    button_text=QCoreApplication.translate(
                        "ImageTrainingPanel",
                        "Остановить обучение",
                    ),
                )
            return
        if self._interrupted_run is not None:
            self._set_next_step(
                title=QCoreApplication.translate(
                    "ImageTrainingPanel",
                    "Найдено прерванное обучение",
                ),
                description=self.recovery_status_label.text(),
                action="resume",
                button_text=self.resume_button.text(),
                enabled=self.resume_button.isEnabled(),
            )
            return
        if (
            self._candidate is not None
            and self._completed_training_matches_current_inputs()
        ):
            if self._display_mode is LearningDisplayMode.SIMPLE:
                self._set_next_step(
                    title=QCoreApplication.translate(
                        "ImageTrainingPanel",
                        "Обучение завершено",
                    ),
                    description=QCoreApplication.translate(
                        "ImageTrainingPanel",
                        "Модель для текущих данных и настроек уже обучена. "
                        "Повторный запуск станет доступен после изменения данных "
                        "или параметров обучения. Посмотрите метрики и ошибки "
                        "перед выпуском модели.",
                    ),
                    action="promote",
                    button_text=QCoreApplication.translate(
                        "ImageTrainingPanel",
                        "Выпустить модель…",
                    ),
                )
            elif self._final_evaluation_available:
                self._set_next_step(
                    title=QCoreApplication.translate(
                        "ImageTrainingPanel",
                        "Кандидат готов к финальной проверке",
                    ),
                    description=self.final_evaluation_status_label.text(),
                    action="final-evaluation",
                    button_text=QCoreApplication.translate(
                        "ImageTrainingPanel",
                        "Выполнить финальную проверку",
                    ),
                )
            elif self._final_evaluation_result is not None:
                self._set_next_step(
                    title=QCoreApplication.translate(
                        "ImageTrainingPanel",
                        "Кандидат проверен и готов к выпуску",
                    ),
                    description=self.final_evaluation_status_label.text(),
                    action="promote",
                    button_text=QCoreApplication.translate(
                        "ImageTrainingPanel",
                        "Выпустить модель…",
                    ),
                )
            else:
                self._set_next_step(
                    title=QCoreApplication.translate(
                        "ImageTrainingPanel",
                        "Обучение завершено",
                    ),
                    description=QCoreApplication.translate(
                        "ImageTrainingPanel",
                        "Модель для текущих данных и настроек уже обучена. "
                        "Повторный запуск станет доступен после изменения данных "
                        "или параметров обучения. Посмотрите метрики и ошибки "
                        "перед выпуском модели.",
                    ),
                    action="results",
                    button_text=QCoreApplication.translate(
                        "ImageTrainingPanel",
                        "Посмотреть результаты",
                    ),
                )
            return
        if self._store is None:
            self._set_next_step(
                title=QCoreApplication.translate(
                    "ImageTrainingPanel",
                    "Создайте или выберите датасет",
                ),
                description=QCoreApplication.translate(
                    "ImageTrainingPanel",
                    "Начните со своих изображений или откройте готовый учебный пример.",
                ),
                action="create-dataset",
                button_text=QCoreApplication.translate(
                    "ImageTrainingPanel",
                    "Создать датасет",
                ),
            )
            return
        data_readiness = self._dataset_readiness()
        if not data_readiness.can_start:
            self._set_next_step(
                title=QCoreApplication.translate(
                    "ImageTrainingPanel",
                    "Подготовьте данные",
                ),
                description="\n".join(data_readiness.blockers),
                action="dataset",
                button_text=QCoreApplication.translate(
                    "ImageTrainingPanel",
                    "Перейти к данным",
                ),
            )
            return
        if self._runtime_dependency_status != "valid":
            self._set_next_step(
                title=QCoreApplication.translate(
                    "ImageTrainingPanel",
                    "Датасет готов к обучению",
                ),
                description=QCoreApplication.translate(
                    "ImageTrainingPanel",
                    "Нажмите «Начать обучение». Screph проверит среду и, если "
                    "PyTorch или TorchVision ещё не готовы, откроет отдельное "
                    "окно их подготовки.",
                ),
                action="start",
                button_text=QCoreApplication.translate(
                    "ImageTrainingPanel",
                    "Начать обучение",
                ),
                enabled=bool(self._runtime_repair_available),
            )
            return
        if self._environment_probe_status in {"unknown", "failed"}:
            self._set_next_step(
                title=QCoreApplication.translate(
                    "ImageTrainingPanel",
                    "Датасет готов к обучению",
                ),
                description=self.environment_status_label.text(),
                action="start",
                button_text=QCoreApplication.translate(
                    "ImageTrainingPanel",
                    "Начать обучение",
                ),
            )
            return
        if self._environment_probe_status == "running":
            self._set_next_step(
                title=QCoreApplication.translate(
                    "ImageTrainingPanel",
                    "Проверяем среду обучения",
                ),
                description=self.environment_status_label.text(),
                action="start",
                button_text=QCoreApplication.translate(
                    "ImageTrainingPanel",
                    "Начать обучение",
                ),
                enabled=False,
            )
            return
        is_demo = (
            isinstance(self._store, ClassificationDraftStore)
            and self._store.draft_id == DEMO_DRAFT_ID
        )
        if is_demo:
            self._set_next_step(
                title=QCoreApplication.translate(
                    "ImageTrainingPanel",
                    "Учебный пример готов к сравнению",
                ),
                description=QCoreApplication.translate(
                    "ImageTrainingPanel",
                    "Screph выполнит два коротких CPU-запуска: базовый и с безопасными аугментациями. Результаты можно будет сравнить в обычной истории.",
                ),
                action="tutorial",
                button_text=QCoreApplication.translate(
                    "ImageTrainingPanel",
                    "Начать обучение",
                ),
            )
            return
        readiness = self.readiness()
        if not readiness.can_start:
            action, _label = self._environment_repair()
            if action:
                self._set_next_step(
                    title=QCoreApplication.translate(
                        "ImageTrainingPanel",
                        "Устраните последнее условие запуска",
                    ),
                    description="\n".join(readiness.blockers),
                    action="start",
                    button_text=QCoreApplication.translate(
                        "ImageTrainingPanel",
                        "Начать обучение",
                    ),
                )
            else:
                self._set_next_step(
                    title=QCoreApplication.translate(
                        "ImageTrainingPanel",
                        "Проверьте расширенные настройки",
                    ),
                    description="\n".join(readiness.blockers),
                    action="advanced",
                    button_text=QCoreApplication.translate(
                        "ImageTrainingPanel",
                        "Открыть расширенные настройки",
                    ),
                )
            return
        warnings = "\n".join(readiness.warnings)
        inputs_changed = (
            self._candidate is not None
            and self._completed_training_signature is not None
        )
        description = warnings or (
            QCoreApplication.translate(
                "ImageTrainingPanel",
                "Предыдущая модель сохранена. Данные или параметры обучения "
                "изменились, поэтому можно запустить новый воспроизводимый run.",
            )
            if inputs_changed
            else QCoreApplication.translate(
                "ImageTrainingPanel",
                "Screph зафиксирует версию данных и покажет фактические преобразования перед началом обучения.",
            )
        )
        title = (
            QCoreApplication.translate(
                "ImageTrainingPanel",
                "Данные или настройки изменены",
            )
            if inputs_changed
            else QCoreApplication.translate(
                "ImageTrainingPanel",
                "Всё готово к обучению",
            )
        )
        self._set_next_step(
            title=title,
            description=description,
            action="start",
            button_text=QCoreApplication.translate(
                "ImageTrainingPanel",
                "Начать обучение",
            ),
        )

    def _activate_next_step(self) -> None:
        action = self._next_step_action
        if action == "create-dataset":
            self.create_dataset_requested.emit()
        elif action == "dataset":
            self.dataset_next_step_requested.emit()
        elif action == "advanced":
            self.advanced_mode_requested.emit()
        elif action == "start":
            self._begin_training_from_primary_action()
        elif action == "tutorial":
            self.tutorial_training_requested.emit()
        elif action == "continue":
            self.training_continue_requested.emit()
        elif action == "cancel":
            self.cancel_requested.emit()
        elif action == "resume":
            self.training_resume_requested.emit()
        elif action == "results":
            self.workspace_tabs.setCurrentWidget(self.results_scroll)
        elif action == "final-evaluation":
            self._request_final_evaluation()
        elif action == "promote":
            self._request_promotion()

    def _sync_split_fraction_limits(self, _value: float = 0.0) -> None:
        self.test_fraction_spin.setMaximum(
            min(0.30, 0.50 - self.validation_spin.value())
        )
        self.validation_spin.setMaximum(0.50 - self.test_fraction_spin.value())

    def readiness(self) -> TrainingReadiness:
        data_readiness = self._dataset_readiness()
        if self._store is None:
            return data_readiness
        result = self._with_execution_readiness(
            self._with_environment_readiness(data_readiness)
        )
        reason = self._mode_blocker()
        if reason:
            return TrainingReadiness(False, result.blockers + (reason,), result.warnings)
        return result

    def _mode_blocker(self) -> str:
        if self._program_mode is None:
            return ""
        try:
            require_current_profile_action_allowed(
                self._program_mode, "training.start", task_ref=self.training_task_ref,
            )
            diagnostic = diagnose_training_model_compatibility(
                self._program_mode, self.training_task_ref, self.training_architecture,
            )
            if not diagnostic.compatible:
                raise ValueError(diagnostic.reason_code)
            policy = training_mode_policy(self._program_mode).task_policy(self.training_task_ref)
            if self.execution_request().executor not in policy.allowed_executor_ids:
                raise ValueError("executor_outside_mode_profile")
        except ValueError as error:
            return self.tr("Текущий выбор недоступен в режиме программы: {reason}").format(reason=str(error))
        return ""

    def set_program_mode(self, mode: str) -> None:
        if mode == self._program_mode:
            self.refresh_readiness()
            return
        self._program_mode = mode
        self._completed_training_signature = None
        self.model_selector.set_program_mode(mode)
        self.refresh_readiness()

    def _dataset_readiness(self) -> TrainingReadiness:
        if self._store is None:
            return TrainingReadiness(
                False,
                (
                    QCoreApplication.translate(
                        "ImageTrainingPanel",
                        "Сначала создайте или выберите датасет.",
                    ),
                ),
                (),
            )
        if isinstance(
            self._store,
            (DetectionDraftStore, SegmentationDraftStore),
        ):
            return self._object_task_readiness()
        summary = self._store.summary()
        statistics = self._store.class_statistics()
        source_group_counts = self._store.class_source_group_counts()
        populated = tuple(item for item in statistics if item.active_sample_count)
        empty = tuple(item.name for item in statistics if not item.active_sample_count)
        blockers: list[str] = []
        warnings: list[str] = []
        if summary.unlabeled_sample_count:
            blockers.append(
                QCoreApplication.translate(
                    "ImageTrainingPanel",
                    "Назначьте класс ещё {count} изображениям.",
                ).format(count=summary.unlabeled_sample_count)
            )
        if empty:
            blockers.append(
                QCoreApplication.translate(
                    "ImageTrainingPanel",
                    "Добавьте хотя бы одно изображение в каждый класс: {names}.",
                ).format(names=", ".join(empty))
            )
        if len(populated) < 2:
            blockers.append(
                QCoreApplication.translate(
                    "ImageTrainingPanel",
                    "Нужны изображения как минимум двух классов.",
                )
            )
        sparse = tuple(
            item.name
            for item in populated
            if source_group_counts.get(item.class_id, 0) < 2
        )
        if sparse:
            blockers.append(
                QCoreApplication.translate(
                    "ImageTrainingPanel",
                    "Для обучения и честной проверки нужны минимум 2 независимых изображения, видео или Capture-сессии в классе: {names}.",
                ).format(names=", ".join(sparse))
            )
        final_test_sparse = tuple(
            item.name
            for item in populated
            if source_group_counts.get(item.class_id, 0) < 3
        )
        if not blockers and final_test_sparse:
            warnings.append(
                QCoreApplication.translate(
                    "ImageTrainingPanel",
                    "Финальная проверка будет недоступна: для отдельного train/validation/test нужны минимум 3 независимых источника каждого класса ({names}).",
                ).format(names=", ".join(final_test_sparse))
            )
        if summary.needs_review_sample_count:
            warnings.append(
                QCoreApplication.translate(
                    "ImageTrainingPanel",
                    "{count} изображений ожидают проверки.",
                ).format(count=summary.needs_review_sample_count)
            )
        if summary.active_sample_count and not summary.approved_sample_count:
            warnings.append(
                QCoreApplication.translate(
                    "ImageTrainingPanel",
                    "Разметка ещё не подтверждена; обучение возможно, но проверка рекомендуется.",
                )
            )
        return TrainingReadiness(not blockers, tuple(blockers), tuple(warnings))

    def _with_execution_readiness(
        self, readiness: TrainingReadiness
    ) -> TrainingReadiness:
        blockers = list(readiness.blockers)
        warnings = list(readiness.warnings)
        try:
            execution = self.execution_request()
        except (TypeError, ValueError) as error:
            blockers.append(str(error))
        else:
            if execution.executor == RAY_EXECUTOR and self.training_task_ref != (
                CLASSIFICATION_TASK_REF
            ):
                blockers.append(
                    QCoreApplication.translate(
                        "ImageTrainingPanel",
                        "Ray пока поддерживает только classification. Для detection "
                        "и segmentation выберите локальный исполнитель.",
                    )
                )
            if execution.executor == RAY_EXECUTOR:
                warnings.append(
                    QCoreApplication.translate(
                        "ImageTrainingPanel",
                        "Ray executor экспериментальный: обучение продолжится на "
                        "кластере после закрытия Screph, distributed resume отключён.",
                    )
                )
        return TrainingReadiness(not blockers, tuple(blockers), tuple(warnings))

    def execution_request(self) -> TrainingExecutionRequest:
        return TrainingExecutionRequest(
            executor=str(self.executor_combo.currentData()),
            local_lifecycle=str(self.local_lifecycle_combo.currentData()),
            ray_dashboard_url=self.ray_dashboard_edit.text().strip(),
            ray_auth_token_path=self.ray_auth_token_edit.text().strip(),
            local_exchange_root=self.ray_local_exchange_edit.text().strip(),
            cluster_exchange_root=self.ray_cluster_exchange_edit.text().strip(),
            ray_storage_path=self.ray_storage_edit.text().strip(),
            ray_num_workers=self.ray_workers_spin.value(),
            ray_use_gpu=self.ray_gpu_checkbox.isChecked(),
        )

    def _load_execution_defaults(self) -> None:
        defaults = self._execution_defaults
        for combo, value in (
            (self.executor_combo, defaults.executor),
            (self.local_lifecycle_combo, defaults.local_lifecycle),
        ):
            index = combo.findData(value)
            if index < 0:
                raise ValueError(f"Unsupported training execution default: {value}")
            combo.setCurrentIndex(index)
        self.ray_dashboard_edit.setText(defaults.ray_dashboard_url)
        self.ray_auth_token_edit.setText(defaults.ray_auth_token_path)
        self.ray_local_exchange_edit.setText(defaults.local_exchange_root)
        self.ray_cluster_exchange_edit.setText(defaults.cluster_exchange_root)
        self.ray_storage_edit.setText(defaults.ray_storage_path)
        self.ray_workers_spin.setValue(defaults.ray_num_workers)
        self.ray_gpu_checkbox.setChecked(defaults.ray_use_gpu)

    def _browse_ray_auth_token(self) -> None:
        selected, _filter = QFileDialog.getOpenFileName(
            self,
            QCoreApplication.translate(
                "ImageTrainingPanel", "Выберите файл bearer token для Ray Jobs"
            ),
            self.ray_auth_token_edit.text(),
            QCoreApplication.translate(
                "ImageTrainingPanel",
                "Текстовые файлы (*.txt *.token);;Все файлы (*)",
            ),
        )
        if selected:
            self.ray_auth_token_edit.setText(selected)

    def _on_execution_controls_changed(self, *_args) -> None:
        self._sync_execution_controls()
        self.refresh_readiness()

    def _sync_execution_controls(self) -> None:
        ray = self.executor_combo.currentData() == RAY_EXECUTOR
        self.local_lifecycle_combo.setVisible(not ray)
        self.ray_options.setVisible(ray)
        workspace_blocked = (
            self._running
            or self._inference_busy
            or self._inference_active
            or self._weights_download_busy
        )
        self.device_combo.setEnabled(not ray and not workspace_blocked)
        self.simple_device_combo.setEnabled(not ray and not workspace_blocked)
        if ray:
            self.device_combo.setToolTip(
                QCoreApplication.translate(
                    "ImageTrainingPanel",
                    "Для Ray ресурс CPU/GPU выбирается в параметрах executor.",
                )
            )
        else:
            self.device_combo.setToolTip("")

    def _object_task_readiness(self) -> TrainingReadiness:
        store = self._store
        if not isinstance(store, (DetectionDraftStore, SegmentationDraftStore)):
            raise RuntimeError("Object-task readiness requires an object draft")
        segmentation = isinstance(store, SegmentationDraftStore)
        summary = store.summary()
        statistics = store.class_statistics()
        source_group_counts = store.class_source_group_counts()
        blockers: list[str] = []
        warnings: list[str] = []
        if summary.unannotated_sample_count:
            blockers.append(
                QCoreApplication.translate(
                    "ImageTrainingPanel",
                    "Разметьте ещё {count} изображений или явно отметьте, что объектов нет.",
                ).format(count=summary.unannotated_sample_count)
            )
        if summary.active_sample_count < 2:
            blockers.append(
                QCoreApplication.translate(
                    "ImageTrainingPanel",
                    "Нужно минимум два размеченных изображения для обучения и проверки.",
                )
            )
        sparse = tuple(
            item.name
            for item in statistics
            if source_group_counts.get(item.class_id, 0) < 2
        )
        if sparse:
            blockers.append(
                QCoreApplication.translate(
                    "ImageTrainingPanel",
                    "Каждый класс должен встречаться минимум в двух независимых изображениях, видео или Capture-сессиях: {names}.",
                ).format(names=", ".join(sparse))
            )
        final_test_sparse = tuple(
            item.name
            for item in statistics
            if source_group_counts.get(item.class_id, 0) < 3
        )
        if not blockers and final_test_sparse:
            warnings.append(
                QCoreApplication.translate(
                    "ImageTrainingPanel",
                    "Финальная проверка будет недоступна: каждый класс должен встречаться минимум в 3 независимых источниках ({names}).",
                ).format(names=", ".join(final_test_sparse))
            )
        if summary.needs_review_sample_count:
            warnings.append(
                QCoreApplication.translate(
                    "ImageTrainingPanel",
                    "{count} изображений ожидают проверки.",
                ).format(count=summary.needs_review_sample_count)
            )
        if summary.active_sample_count and not summary.approved_sample_count:
            warnings.append(
                (
                    QCoreApplication.translate(
                        "ImageTrainingPanel",
                        "Маски ещё не подтверждены; перед долгим запуском рекомендуется проверка.",
                    )
                    if segmentation
                    else QCoreApplication.translate(
                        "ImageTrainingPanel",
                        "Рамки ещё не подтверждены; перед долгим запуском рекомендуется проверка.",
                    )
                )
            )
        return TrainingReadiness(not blockers, tuple(blockers), tuple(warnings))

    @property
    def training_task_ref(self) -> str:
        if isinstance(self._store, DetectionDraftStore):
            return DETECTION_TASK_REF
        if isinstance(self._store, SegmentationDraftStore):
            return INSTANCE_SEGMENTATION_TASK_REF
        if isinstance(self._store, ClassificationDraftStore):
            return CLASSIFICATION_TASK_REF
        return ""

    @property
    def runtime_dependencies_ready(self) -> bool:
        return self._runtime_dependency_status == "valid"

    @property
    def training_architecture(self) -> str:
        return str(self.architecture_combo.currentData() or "")

    def set_runtime_dependency_status(
        self,
        status: str,
        message: str,
        *,
        repair_available: bool,
        runtime_identity: str = "",
    ) -> None:
        normalized = str(status or "unknown").strip().lower()
        if normalized != "valid" or runtime_identity != self._runtime_dependency_identity:
            self._invalidate_environment_probe()
        self._runtime_dependency_identity = runtime_identity
        self._runtime_dependency_status = normalized
        self._runtime_dependency_message = str(message or "ML runtime is unavailable")
        self._runtime_repair_available = bool(repair_available)
        self._update_environment_status()
        self.refresh_readiness()

    def set_environment_probe_busy(self, request_id: str, task_ref: str, architecture: str) -> None:
        if not request_id or self._runtime_dependency_status != "valid" or (
            str(task_ref),
            str(architecture),
        ) != (
            self.training_task_ref,
            self.training_architecture,
        ):
            return
        self._pending_environment_probe = (request_id, self._environment_probe_revision)
        self._environment_probe_status = "running"
        self._environment_probe_task_ref = str(task_ref)
        self._environment_probe_architecture = str(architecture)
        self._environment_probe_error = ""
        self._update_environment_status()
        self.refresh_readiness()

    def set_environment_probe_result(self, result: object) -> bool:
        task_ref = str(getattr(result, "task_ref", "") or "")
        architecture = str(getattr(result, "architecture", "") or "")
        request_id = str(getattr(result, "request_id", "") or "")
        if not self._accept_environment_probe(request_id, task_ref, architecture):
            return False
        self._environment_probe_status = "ready"
        self._environment_probe_task_ref = task_ref
        self._environment_probe_architecture = architecture
        self._environment_probe_error = ""
        self._environment_python_version = str(
            getattr(result, "python_version", "") or ""
        )
        self._environment_torch_version = str(
            getattr(result, "torch_version", "") or ""
        )
        self._environment_torchvision_version = str(
            getattr(result, "torchvision_version", "") or ""
        )
        self._environment_backend_ref = str(
            getattr(result, "backend_ref", "") or ""
        )
        self._environment_backend_version = str(
            getattr(result, "backend_version", "") or ""
        )
        self._environment_cuda_available = bool(
            getattr(result, "cuda_available", False)
        )
        cuda_name = getattr(result, "cuda_device_name", None)
        self._environment_cuda_device_name = (
            str(cuda_name) if cuda_name is not None else None
        )
        self._environment_weights_status = str(
            getattr(result, "pretrained_weights_status", "unknown") or "unknown"
        )
        self._environment_weights_filename = str(
            getattr(result, "pretrained_weights_filename", "") or ""
        )
        if self._environment_weights_status == "valid":
            self._weights_download_message = ""
        self._update_environment_status()
        self.refresh_readiness()
        return True

    def set_pretrained_weights_download_busy(
        self,
        task_ref: str,
        architecture: str,
    ) -> None:
        self._weights_download_busy = True
        self._weights_download_task_ref = str(task_ref)
        self._weights_download_architecture = str(architecture)
        self._weights_download_received = 0
        self._weights_download_total = training_model_asset(
            task_ref,
            architecture,
        ).size_bytes
        self._weights_download_message = ""
        self._update_environment_status()
        self.refresh_readiness()

    def set_pretrained_weights_download_progress(
        self,
        task_ref: str,
        architecture: str,
        received: int,
        total: int,
    ) -> None:
        if not self._weights_download_busy or (
            str(task_ref),
            str(architecture),
        ) != (
            self._weights_download_task_ref,
            self._weights_download_architecture,
        ):
            return
        self._weights_download_received = max(0, int(received))
        if int(total) > 0:
            self._weights_download_total = int(total)
        self._update_environment_status()

    def set_pretrained_weights_download_finished(self, message: str) -> None:
        self._weights_download_busy = False
        self._weights_download_received = 0
        self._weights_download_total = 0
        self._weights_download_message = str(message)
        self._update_environment_status()
        self.refresh_readiness()

    def set_environment_probe_failure(
        self,
        request_id: str,
        task_ref: str,
        architecture: str,
        message: str,
    ) -> bool:
        if not self._accept_environment_probe(request_id, str(task_ref), str(architecture)):
            return False
        self._environment_probe_status = "failed"
        self._environment_probe_task_ref = str(task_ref)
        self._environment_probe_architecture = str(architecture)
        self._environment_probe_error = str(message or "ML runtime probe failed")
        self._update_environment_status()
        self.refresh_readiness()
        return True

    def _accept_environment_probe(self, request_id: str, task_ref: str, architecture: str) -> bool:
        pending = self._pending_environment_probe
        if (
            pending is None or pending[0] != request_id
            or self._runtime_dependency_status != "valid"
            or (task_ref, architecture) != (self.training_task_ref, self.training_architecture)
            or pending[1] != self._environment_probe_revision
        ):
            return False
        self._pending_environment_probe = None
        return True

    def needs_environment_probe(self, task_ref: str, architecture: str) -> bool:
        """Automatic refresh reuses ready/busy results; explicit retry invalidates first."""
        return (
            self._runtime_dependency_status == "valid"
            and bool(task_ref and architecture)
            and (task_ref, architecture) == (self.training_task_ref, self.training_architecture)
            and self._environment_probe_status == "unknown"
        )

    def _with_environment_readiness(
        self,
        data_readiness: TrainingReadiness,
    ) -> TrainingReadiness:
        blockers = list(data_readiness.blockers)
        warnings = list(data_readiness.warnings)
        runtime_status = self._runtime_dependency_status
        if runtime_status != "valid":
            blockers.append(
                (
                    QCoreApplication.translate(
                        "ImageTrainingPanel",
                        "Датасет готов. Для запуска отдельно подготовьте среду "
                        "обучения с PyTorch и TorchVision.",
                    )
                    if not data_readiness.blockers
                    else QCoreApplication.translate(
                        "ImageTrainingPanel",
                        "Для запуска также подготовьте среду обучения с PyTorch и "
                        "TorchVision.",
                    )
                )
            )
            return TrainingReadiness(False, tuple(blockers), tuple(warnings))

        probe_matches = (
            self._environment_probe_task_ref == self.training_task_ref
            and self._environment_probe_architecture == self.training_architecture
        )
        if not probe_matches or self._environment_probe_status == "unknown":
            blockers.append(
                QCoreApplication.translate(
                    "ImageTrainingPanel",
                    "Проверка ML-среды для выбранной модели ещё не выполнена.",
                )
            )
        elif self._environment_probe_status == "running":
            blockers.append(
                QCoreApplication.translate(
                    "ImageTrainingPanel",
                    "Проверяем PyTorch, устройство и локальные веса…",
                )
            )
        elif self._environment_probe_status == "failed":
            blockers.append(
                QCoreApplication.translate(
                    "ImageTrainingPanel",
                    "Среда обучения не прошла проверку; откройте компоненты и зависимости.",
                )
            )
        else:
            requested_device = str(self.device_combo.currentData() or "auto")
            if requested_device == "cuda" and not self._environment_cuda_available:
                blockers.append(
                    QCoreApplication.translate(
                        "ImageTrainingPanel",
                        "Выбрана CUDA, но доступная видеокарта CUDA не найдена.",
                    )
                )
            elif requested_device == "auto":
                if self._environment_cuda_available:
                    resolved = self._environment_cuda_device_name or "CUDA"
                    warnings.append(
                        QCoreApplication.translate(
                            "ImageTrainingPanel",
                            "Автоматический режим выберет CUDA: {device}.",
                        ).format(device=resolved)
                    )
                else:
                    warnings.append(
                        QCoreApplication.translate(
                            "ImageTrainingPanel",
                            "Автоматический режим выберет CPU, потому что CUDA недоступна.",
                        )
                    )
            if (
                self.pretrained_checkbox.isChecked()
                and self._environment_weights_status != "valid"
            ):
                blockers.append(
                    QCoreApplication.translate(
                        "ImageTrainingPanel",
                        "Для выбранной модели нет проверенных локальных предобученных весов.",
                    )
                )
        return TrainingReadiness(not blockers, tuple(blockers), tuple(warnings))

    def _invalidate_environment_probe(self) -> None:
        self._environment_probe_revision += 1
        self._environment_probe_status = "unknown"
        self._environment_probe_task_ref = ""
        self._environment_probe_architecture = ""
        self._environment_probe_error = ""
        self._environment_python_version = ""
        self._environment_torch_version = ""
        self._environment_torchvision_version = ""
        self._environment_backend_ref = ""
        self._environment_backend_version = ""
        self._environment_cuda_available = False
        self._environment_cuda_device_name = None
        self._environment_weights_status = "unknown"
        self._environment_weights_filename = ""

    def _request_environment_probe(self) -> None:
        task_ref = self.training_task_ref
        architecture = self.training_architecture
        if task_ref and architecture:
            self.environment_probe_requested.emit(task_ref, architecture)

    def _on_training_architecture_changed(self, _architecture: object) -> None:
        if self.training_task_ref and self.training_architecture:
            model = training_model_definition(
                self.training_task_ref,
                self.training_architecture,
            )
            if model.requires_pretrained:
                self.pretrained_checkbox.setChecked(True)
                self.pretrained_checkbox.setEnabled(False)
                self.pretrained_checkbox.setToolTip(
                    QCoreApplication.translate(
                        "ImageTrainingPanel",
                        "Для этой модели поддерживается только дообучение точных проверенных официальных весов.",
                    )
                )
            else:
                self.pretrained_checkbox.setEnabled(True)
                self.pretrained_checkbox.setToolTip(
                    QCoreApplication.translate(
                        "ImageTrainingPanel",
                        "Обычно это даёт полезный результат быстрее. Screph использует только точный официальный файл для выбранной модели, загружает его лишь по вашей команде и проверяет полный SHA-256.",
                    )
                )
            self.image_size_spin.setMinimum(model.minimum_image_size)
            if model.fixed_image_size is not None:
                self.image_size_spin.setValue(model.fixed_image_size)
                self.image_size_spin.setEnabled(False)
                self.image_size_spin.setToolTip(
                    QCoreApplication.translate(
                        "ImageTrainingPanel",
                        "Эта архитектура квалифицирована только для фиксированного входа 320×320.",
                    )
                )
            else:
                self.image_size_spin.setEnabled(True)
                self.image_size_spin.setToolTip(
                    QCoreApplication.translate(
                        "ImageTrainingPanel",
                        "Размер изображения, поступающего на вход модели. Минимум для выбранной архитектуры: {minimum}px.",
                    ).format(minimum=model.minimum_image_size)
                )
        self._invalidate_environment_probe()
        if not self._weights_download_busy:
            self._weights_download_message = ""
        self._update_environment_status()
        self._sync_simple_controls_from_advanced()
        self._update_launch_summaries()
        self.refresh_readiness()
        self._request_environment_probe()

    def _on_training_environment_option_changed(self, *_args) -> None:
        self._update_environment_status()
        self.refresh_readiness()

    def _environment_repair(self) -> tuple[str, str]:
        if self._weights_download_busy:
            return (
                "cancel-weights",
                QCoreApplication.translate(
                    "ImageTrainingPanel",
                    "Отменить загрузку",
                ),
            )
        if self._runtime_dependency_status != "valid":
            return ("", "")
        if self._environment_probe_status == "failed":
            return (
                "probe",
                QCoreApplication.translate("ImageTrainingPanel", "Проверить снова"),
            )
        if (
            self._environment_probe_status == "ready"
            and str(self.device_combo.currentData() or "") == "cuda"
            and not self._environment_cuda_available
        ):
            return (
                "cpu",
                QCoreApplication.translate("ImageTrainingPanel", "Использовать CPU"),
            )
        if (
            self._environment_probe_status == "ready"
            and self.pretrained_checkbox.isChecked()
            and self._environment_weights_status != "valid"
        ):
            asset = self._selected_weight_asset()
            verb = (
                QCoreApplication.translate(
                    "ImageTrainingPanel",
                    "Переустановить веса",
                )
                if self._environment_weights_status == "broken"
                else QCoreApplication.translate(
                    "ImageTrainingPanel",
                    "Установить веса",
                )
            )
            return (
                "weights",
                f"{verb} · {self._weight_size_text(asset)}",
            )
        return ("", "")

    def _apply_environment_repair(self) -> None:
        action, _label = self._environment_repair()
        if action == "probe":
            self._invalidate_environment_probe()
            self._update_environment_status()
            self.refresh_readiness()
            self._request_environment_probe()
        elif action == "cpu":
            index = self.device_combo.findData("cpu")
            if index >= 0:
                self.device_combo.setCurrentIndex(index)
        elif action == "weights":
            self.pretrained_weights_install_requested.emit(
                self.training_task_ref,
                self.training_architecture,
            )
        elif action == "cancel-weights":
            self.pretrained_weights_cancel_requested.emit()

    def _update_environment_status(self) -> None:
        if self._weights_download_busy:
            asset = training_model_asset(
                self._weights_download_task_ref,
                self._weights_download_architecture,
            )
            total = self._weights_download_total or asset.size_bytes
            percent = min(
                100,
                round(self._weights_download_received * 100 / total),
            )
            text = QCoreApplication.translate(
                "ImageTrainingPanel",
                "Загружаем официальные веса {model}: {percent}% ({received} из {total}). После загрузки Screph проверит полный SHA-256.",
            ).format(
                model=asset.display_name,
                percent=percent,
                received=self._byte_count_text(self._weights_download_received),
                total=self._byte_count_text(total),
            )
        elif self._runtime_dependency_status != "valid":
            text = self._runtime_dependency_message
        elif self._environment_probe_status == "running":
            text = QCoreApplication.translate(
                "ImageTrainingPanel",
                "Проверяем установленный PyTorch, CUDA и локальные веса…",
            )
        elif self._environment_probe_status == "failed":
            text = QCoreApplication.translate(
                "ImageTrainingPanel",
                "Проверка ML-среды завершилась ошибкой: {error}",
            ).format(error=self._environment_probe_error)
        elif self._environment_probe_status != "ready":
            text = QCoreApplication.translate(
                "ImageTrainingPanel",
                "ML-компоненты найдены; ожидается проверка выбранной модели.",
            )
        else:
            backend = training_backend_for_model(
                self.training_task_ref,
                self.training_architecture,
            )
            device = (
                self._environment_cuda_device_name or "CUDA"
                if self._environment_cuda_available
                else "CPU"
            )
            weights = {
                "valid": QCoreApplication.translate(
                    "ImageTrainingPanel", "локальные веса готовы"
                ),
                "missing": QCoreApplication.translate(
                    "ImageTrainingPanel", "локальные веса не найдены"
                ),
                "broken": QCoreApplication.translate(
                    "ImageTrainingPanel", "локальные веса повреждены"
                ),
            }.get(
                self._environment_weights_status,
                QCoreApplication.translate(
                    "ImageTrainingPanel", "состояние весов неизвестно"
                ),
            )
            text = QCoreApplication.translate(
                "ImageTrainingPanel",
                "ML-среда готова: Python {python}, PyTorch {torch}, {backend} {backend_version}; устройство: {device}; {weights}.",
            ).format(
                python=self._environment_python_version or "—",
                torch=self._environment_torch_version or "—",
                backend=backend.display_name,
                backend_version=self._environment_backend_version or "—",
                device=device,
                weights=weights,
            )
        if self._weights_download_message:
            text = f"{text}\n{self._weights_download_message}"
        self.environment_status_label.setText(text)
        self._update_pretrained_weights_details()
        self._update_launch_summaries()
        action, label = self._environment_repair()
        self.environment_repair_button.setText(label)
        self.environment_repair_button.setVisible(
            bool(action) and self._display_mode is LearningDisplayMode.ADVANCED
        )
        repair_tooltip = label
        self.environment_repair_button.setToolTip(repair_tooltip)
        self.environment_repair_button.setAccessibleDescription(repair_tooltip)

    def _selected_weight_asset(self) -> TrainingModelAsset:
        return training_model_asset(
            self.training_task_ref,
            self.training_architecture,
        )

    @staticmethod
    def _byte_count_text(value: int) -> str:
        size = max(0, int(value)) / (1024 * 1024)
        return f"{size:.1f}".replace(".", ",") + QCoreApplication.translate(
            "LearningMessages",
            " МБ",
        )

    @classmethod
    def _weight_size_text(cls, asset: TrainingModelAsset) -> str:
        return cls._byte_count_text(asset.size_bytes)

    def _update_pretrained_weights_details(self) -> None:
        if not self.training_task_ref or not self.training_architecture:
            self.pretrained_weights_details_label.clear()
            self.pretrained_weights_details_label.hide()
            return
        asset = self._selected_weight_asset()
        backend = training_backend_for_model(
            self.training_task_ref,
            self.training_architecture,
        )
        backend_version = str(
            getattr(asset, "torchvision_version", "")
            or getattr(asset, "ultralytics_version", "")
            or "—"
        )
        text = QCoreApplication.translate(
            "ImageTrainingPanel",
            'Проверенный файл {backend} {version} · {size} · данные обучения: {dataset}. <a href="{documentation}">Описание модели</a> · <a href="{terms}">источник и условия</a>.',
        ).format(
            backend=backend.display_name,
            version=backend_version,
            size=self._weight_size_text(asset),
            dataset=asset.training_dataset,
            documentation=asset.documentation_url,
            terms=asset.terms_url,
        )
        self.pretrained_weights_details_label.setText(text)
        self.pretrained_weights_details_label.show()

    def _set_per_class_headers(self, *, average_precision: bool) -> None:
        score_header = (
            QCoreApplication.translate("ImageTrainingPanel", "AP50")
            if average_precision
            else QCoreApplication.translate("ImageTrainingPanel", "F1")
        )
        self.per_class_table.setHorizontalHeaderLabels(
            (
                QCoreApplication.translate("ImageTrainingPanel", "Класс"),
                QCoreApplication.translate("ImageTrainingPanel", "Precision"),
                QCoreApplication.translate("ImageTrainingPanel", "Recall"),
                score_header,
                QCoreApplication.translate("ImageTrainingPanel", "Support"),
            )
        )

    def _configure_task(self) -> None:
        detection = isinstance(self._store, DetectionDraftStore)
        segmentation = isinstance(self._store, SegmentationDraftStore)
        task_ref = self.training_task_ref
        self.model_selector.set_task(task_ref)
        if segmentation:
            self.title_label.setText(
                QCoreApplication.translate(
                    "ImageTrainingPanel",
                    "Обучение и оценка сегментации объектов",
                )
            )
            self.epochs_spin.setValue(20)
            self.batch_spin.setValue(2)
            self.learning_rate_spin.setValue(0.0005)
            self.image_size_spin.setValue(512)
        elif detection:
            self.title_label.setText(
                QCoreApplication.translate(
                    "ImageTrainingPanel",
                    "Обучение и оценка детектора объектов",
                )
            )
            self.epochs_spin.setValue(20)
            self.batch_spin.setValue(2)
            self.learning_rate_spin.setValue(0.0005)
            self.image_size_spin.setValue(320)
        elif task_ref == CLASSIFICATION_TASK_REF:
            self.title_label.setText(
                QCoreApplication.translate(
                    "ImageTrainingPanel",
                    "Обучение и оценка классификатора изображений",
                )
            )
            self.epochs_spin.setValue(10)
            self.batch_spin.setValue(16)
            self.learning_rate_spin.setValue(0.001)
            self.image_size_spin.setValue(224)
        else:
            self.title_label.setText(
                QCoreApplication.translate(
                    "ImageTrainingPanel",
                    "Обучение и оценка модели",
                )
            )
        self._set_per_class_headers(
            average_precision=detection or segmentation,
        )
        self.evaluation_tabs.setTabVisible(2, not (detection or segmentation))
        self._sync_simple_controls_from_advanced()
        self._update_launch_summaries()

    def refresh_readiness(self) -> TrainingReadiness:
        result = self.readiness()
        if result.blockers:
            text = "\n".join(f"• {item}" for item in result.blockers)
        else:
            text = QCoreApplication.translate(
                "ImageTrainingPanel",
                "Датасет готов к воспроизводимому запуску.",
            )
        if result.warnings:
            text = f"{text}\n" + "\n".join(f"• {item}" for item in result.warnings)
        lineage = self._store.correction_lineage() if self._store is not None else None
        if lineage is not None:
            text += QCoreApplication.translate(
                "ImageTrainingPanel",
                "\n• Черновик исправляет {count} ошибок запуска {run_id}; "
                "новая версия сохранит связь с исходной версией и список изменений.",
            ).format(
                count=len(lineage.correction_sample_ids),
                run_id=lineage.evaluation_run_id,
            )
        self.readiness_label.setText(text)
        data_ready = self._dataset_readiness().can_start
        completed_inputs_unchanged = self._completed_training_matches_current_inputs()
        completed_message = self._completed_training_lock_message()
        self.completed_training_status_label.setText(
            completed_message if completed_inputs_unchanged else ""
        )
        self.completed_training_status_label.setVisible(completed_inputs_unchanged)
        if completed_inputs_unchanged:
            start_tooltip = completed_message
        elif result.blockers and not data_ready:
            start_tooltip = QCoreApplication.translate(
                "ImageTrainingPanel",
                "Обучение пока недоступно:\n{blockers}",
            ).format(blockers="\n".join(f"• {item}" for item in result.blockers))
        elif self._runtime_dependency_status != "valid":
            start_tooltip = QCoreApplication.translate(
                "ImageTrainingPanel",
                "Начать обучение. Если PyTorch и TorchVision ещё не готовы, "
                "Screph откроет окно настройки среды.",
            )
        elif result.blockers:
            start_tooltip = QCoreApplication.translate(
                "ImageTrainingPanel",
                "Начать обучение после автоматической проверки следующего "
                "условия:\n{blockers}",
            ).format(blockers="\n".join(f"• {item}" for item in result.blockers))
        else:
            start_tooltip = str(self.start_button.property("learningBaseTooltip") or "")
        self.start_button.setToolTip(start_tooltip)
        self.start_button.setAccessibleDescription(start_tooltip)
        self._sync_state(can_start=result.can_start)
        return result

    def set_running(self, running: bool) -> None:
        if bool(running) != self._running:
            self._feedback_current_run = None
        self._running = bool(running)
        if self._running:
            self._interrupted_run = None
            self.recovery_group.setVisible(False)
        if not self._running:
            self._preprocessing_preview_busy = False
            self._preprocessing_preview_active = False
            self._preprocessing_preview_position = 0
            self._preprocessing_preview_total = 0
            self.preprocessing_status_label.setText(
                QCoreApplication.translate(
                    "ImageTrainingPanel",
                    "Предпросмотр появится после подготовки неизменяемого запуска.",
                )
            )
        self._sync_state()

    def set_interrupted_run(self, run: object) -> None:
        self._interrupted_run = run
        completed_epoch = int(getattr(run, "completed_epoch", 0))
        total_epochs = int(getattr(run, "total_epochs", 0))
        can_resume = bool(getattr(run, "can_resume", False))
        if can_resume:
            self.recovery_status_label.setText(
                QCoreApplication.translate(
                    "ImageTrainingPanel",
                    "Обучение остановилось после эпохи {completed} из {total}. "
                    "Screph продолжит тот же эксперимент, сохранив модель, "
                    "optimizer и воспроизводимое состояние случайных преобразований.",
                ).format(completed=completed_epoch, total=total_epochs)
            )
            self.resume_button.setText(
                QCoreApplication.translate(
                    "ImageTrainingPanel",
                    "Продолжить с эпохи {epoch}",
                ).format(epoch=completed_epoch + 1)
            )
        else:
            self.recovery_status_label.setText(
                QCoreApplication.translate(
                    "ImageTrainingPanel",
                    "Процесс завершился до первой сохранённой границы эпохи. "
                    "Этот запуск нельзя продолжить; можно начать новый.",
                )
            )
            self.resume_button.setText(
                QCoreApplication.translate(
                    "ImageTrainingPanel",
                    "Нет checkpoint для продолжения",
                )
            )
        self.recovery_group.setVisible(True)
        self._sync_state()

    def clear_interrupted_run(self) -> None:
        self._interrupted_run = None
        self.recovery_group.setVisible(False)
        self._sync_state()

    def set_displayed_run(self, data) -> None:
        self._feedback_current_run = dict(data) if type(data) is dict else None

    def set_run_history(self, runs: object) -> None:
        selected_run_id = ""
        current_row = self.run_history_table.currentRow()
        if 0 <= current_row < len(self._run_history):
            selected_run_id = str(getattr(self._run_history[current_row], "run_id", ""))
        self._run_history = tuple(runs) if isinstance(runs, (list, tuple)) else ()
        task_labels = {
            CLASSIFICATION_TASK_REF: QCoreApplication.translate("LearningMessages", "Классификация"),
            DETECTION_TASK_REF: QCoreApplication.translate("LearningMessages", "Объекты"),
            INSTANCE_SEGMENTATION_TASK_REF: QCoreApplication.translate(
                "LearningMessages",
                "Маски объектов",
            ),
        }
        executor_labels = {
            LOCAL_EXECUTOR: QCoreApplication.translate("LearningMessages", "Этот компьютер"),
            RAY_EXECUTOR: QCoreApplication.translate("LearningMessages", "Ray-кластер"),
        }
        self.run_history_table.setRowCount(len(self._run_history))
        selected_row = 0 if self._run_history else -1
        for row, summary in enumerate(self._run_history):
            state = str(getattr(summary, "state", ""))
            task_ref = str(getattr(summary, "task_ref", ""))
            completed = int(getattr(summary, "completed_epoch", 0))
            total = int(getattr(summary, "total_epochs", 0))
            values = (
                run_state_label(state),
                task_labels.get(task_ref, task_ref),
                executor_labels.get(
                    str(getattr(summary, "executor", "")),
                    str(getattr(summary, "executor", "")),
                ),
                str(getattr(summary, "architecture", "")),
                f"{completed} / {total}",
            )
            for column, value in enumerate(values):
                item = QTableWidgetItem(value)
                if column == 0:
                    item.setData(Qt.ItemDataRole.UserRole, summary)
                self.run_history_table.setItem(row, column, item)
            if str(getattr(summary, "run_id", "")) == selected_run_id:
                selected_row = row
        if selected_row >= 0:
            self.run_history_table.setCurrentCell(selected_row, 0)
        else:
            self.run_history_details_label.setText(
                QCoreApplication.translate(
                    "ImageTrainingPanel",
                    "Запусков обучения пока нет.",
                )
            )
            self.run_snapshot_button.setEnabled(False)
            self.run_runtime_button.setEnabled(False)
        self._populate_run_comparison_choices()
        self._sync_presentation()
        self._update_next_step()

    def _show_selected_run_history(
        self,
        current_row: int,
        _current_column: int,
        _previous_row: int,
        _previous_column: int,
    ) -> None:
        if not 0 <= current_row < len(self._run_history):
            self.run_snapshot_button.setEnabled(False)
            self.run_runtime_button.setEnabled(False)
            return
        summary = self._run_history[current_row]
        text = QCoreApplication.translate(
            "ImageTrainingPanel",
            "{run_id} · попытка {attempt} · обновлён {updated_at}",
        ).format(
            run_id=str(getattr(summary, "run_id", "")),
            attempt=int(getattr(summary, "attempt_number", 0)),
            updated_at=str(getattr(summary, "updated_at", "")),
        )
        if bool(getattr(summary, "can_resume", False)):
            text += QCoreApplication.translate(
                "ImageTrainingPanel",
                " · доступно продолжение",
            )
        self.run_history_details_label.setText(text)
        snapshot_available = bool(getattr(summary, "snapshot_available", False))
        self.run_snapshot_button.setEnabled(snapshot_available)
        self.run_runtime_button.setEnabled(snapshot_available)
        if snapshot_available:
            snapshot_tooltip = QCoreApplication.translate(
                "ImageTrainingPanel",
                "Сохранить согласованный SQLite, данные, модель и результаты "
                "без остановки локального обучения.",
            )
            runtime_tooltip = QCoreApplication.translate(
                "ImageTrainingPanel",
                "Наблюдать этот локальный запуск в окне «Запуск и проверка»: "
                "прогресс, метрики, журналы, контрольные точки и артефакты. "
                "Команда остановки будет передана владельцу запуска.",
            )
        else:
            snapshot_tooltip = QCoreApplication.translate(
                "ImageTrainingPanel",
                "Удалённый запуск уже представлен переносимыми "
                "TrainingJobBundle и TrainingResultManifest в общей папке.",
            )
            runtime_tooltip = QCoreApplication.translate(
                "ImageTrainingPanel",
                "Наблюдение в реальном времени доступно только для "
                "локального запуска с durable RunControlStore. Удалённый запуск "
                "представлен TrainingJobBundle и TrainingResultManifest.",
            )
        self.run_snapshot_button.setToolTip(snapshot_tooltip)
        self.run_runtime_button.setToolTip(runtime_tooltip)

    def _request_selected_run_snapshot(self) -> None:
        row = self.run_history_table.currentRow()
        if not 0 <= row < len(self._run_history):
            return
        self.run_snapshot_requested.emit(self._run_history[row])

    def _request_selected_run_runtime(self) -> None:
        row = self.run_history_table.currentRow()
        if not 0 <= row < len(self._run_history):
            return
        self.run_runtime_requested.emit(self._run_history[row])

    def _populate_run_comparison_choices(self) -> None:
        previous_left = self._comparison_run_id(self.run_comparison_left_combo)
        previous_right = self._comparison_run_id(self.run_comparison_right_combo)
        completed = tuple(
            summary
            for summary in self._run_history
            if str(getattr(summary, "state", "")) == "completed"
        )
        combos = (self.run_comparison_left_combo, self.run_comparison_right_combo)
        for combo in combos:
            combo.blockSignals(True)
            combo.clear()
            for summary in completed:
                run_id = str(getattr(summary, "run_id", ""))
                task_ref = str(getattr(summary, "task_ref", ""))
                task_label = {
                    CLASSIFICATION_TASK_REF: QCoreApplication.translate(
                        "LearningMessages",
                        "Классификация",
                    ),
                    DETECTION_TASK_REF: QCoreApplication.translate("LearningMessages", "Объекты"),
                    INSTANCE_SEGMENTATION_TASK_REF: QCoreApplication.translate(
                        "LearningMessages",
                        "Маски объектов",
                    ),
                }.get(task_ref, task_ref)
                architecture = str(getattr(summary, "architecture", ""))
                token = run_id.removeprefix("run:")[:8]
                combo.addItem(
                    QCoreApplication.translate(
                        "ImageTrainingPanel",
                        "{task} · {architecture} · {token}",
                    ).format(
                        task=task_label,
                        architecture=architecture,
                        token=token,
                    ),
                    summary,
                )
                combo.setItemData(
                    combo.count() - 1,
                    run_id,
                    Qt.ItemDataRole.ToolTipRole,
                )
            combo.blockSignals(False)

        completed_ids = tuple(str(getattr(item, "run_id", "")) for item in completed)
        left_id = previous_left if previous_left in completed_ids else ""
        right_id = previous_right if previous_right in completed_ids else ""
        if not left_id and completed_ids:
            left_id = completed_ids[0]
        if not right_id and len(completed_ids) > 1:
            right_id = next(run_id for run_id in completed_ids if run_id != left_id)
        self._select_comparison_run(self.run_comparison_left_combo, left_id)
        self._select_comparison_run(self.run_comparison_right_combo, right_id)
        self._run_comparison_ids = None
        self.run_comparison_group.setVisible(False)
        self._sync_run_comparison_action()

    @staticmethod
    def _comparison_run_id(combo: QComboBox) -> str:
        summary = combo.currentData()
        return str(getattr(summary, "run_id", ""))

    def _select_comparison_run(self, combo: QComboBox, run_id: str) -> None:
        combo.blockSignals(True)
        for index in range(combo.count()):
            summary = combo.itemData(index)
            if str(getattr(summary, "run_id", "")) == run_id:
                combo.setCurrentIndex(index)
                break
        combo.blockSignals(False)

    def _sync_run_comparison_action(self, _index: int = -1) -> None:
        left_id = self._comparison_run_id(self.run_comparison_left_combo)
        right_id = self._comparison_run_id(self.run_comparison_right_combo)
        ready = bool(left_id and right_id and left_id != right_id)
        self.run_comparison_button.setEnabled(ready)
        completed_count = self.run_comparison_left_combo.count()
        if completed_count < 2:
            message = QCoreApplication.translate(
                "ImageTrainingPanel",
                "Для сравнения нужны два завершённых запуска.",
            )
        elif not ready:
            message = QCoreApplication.translate(
                "ImageTrainingPanel",
                "Выберите разные запуски A и B.",
            )
        else:
            message = QCoreApplication.translate(
                "ImageTrainingPanel",
                "Сравнение проверит совпадение данных, split и протокола метрик.",
            )
        self.run_comparison_help_label.setText(message)
        if self._run_comparison_ids != (left_id, right_id):
            self.run_comparison_group.setVisible(False)

    def _request_run_comparison(self) -> None:
        left = self.run_comparison_left_combo.currentData()
        right = self.run_comparison_right_combo.currentData()
        left_id = str(getattr(left, "run_id", ""))
        right_id = str(getattr(right, "run_id", ""))
        if left_id and right_id and left_id != right_id:
            self.run_comparison_requested.emit((left, right))

    def set_run_comparison(self, comparison: TrainingRunComparison) -> None:
        if not isinstance(comparison, TrainingRunComparison):
            raise TypeError("comparison must be TrainingRunComparison")
        self._run_comparison_ids = (
            comparison.left_run_id,
            comparison.right_run_id,
        )
        reason_labels = {
            "task_mismatch": QCoreApplication.translate(
                "LearningMessages",
                "задачи обучения различаются",
            ),
            "class_mapping_mismatch": QCoreApplication.translate(
                "LearningMessages",
                "набор или порядок классов различается",
            ),
            "metric_protocol_mismatch": QCoreApplication.translate(
                "LearningMessages",
                "протоколы метрик различаются",
            ),
            "primary_metric_missing": QCoreApplication.translate(
                "LearningMessages",
                "в результате нет основной метрики",
            ),
            "dataset_version_mismatch": QCoreApplication.translate(
                "LearningMessages",
                "версии датасета различаются",
            ),
            "split_assignment_mismatch": QCoreApplication.translate(
                "LearningMessages",
                "разбиение train/validation различается",
            ),
            "dataset_and_split_mismatch": (
                QCoreApplication.translate(
                    "LearningMessages",
                    "версии датасета и разбиение train/validation различаются",
                )
            ),
        }
        if comparison.compatibility == "comparable":
            if comparison.preferred_run_id == comparison.left_run_id:
                primary_result = QCoreApplication.translate(
                    "ImageTrainingPanel",
                    "По основной метрике лучше результат запуска A.",
                )
            elif comparison.preferred_run_id == comparison.right_run_id:
                primary_result = QCoreApplication.translate(
                    "ImageTrainingPanel",
                    "По основной метрике лучше результат запуска B.",
                )
            else:
                primary_result = QCoreApplication.translate(
                    "ImageTrainingPanel",
                    "По основной метрике результаты равны.",
                )
            status = QCoreApplication.translate(
                "ImageTrainingPanel",
                "Строгое сравнение: DatasetVersion, split и протокол метрик совпадают. {primary_result}",
            ).format(primary_result=primary_result)
        elif comparison.compatibility == "exploratory":
            status = QCoreApplication.translate(
                "ImageTrainingPanel",
                "Только обзор: {reason}. Значения показаны рядом, но дельта и победитель не определяются.",
            ).format(reason=reason_labels[comparison.reason_code])
        elif comparison.compatibility == "incompatible":
            status = QCoreApplication.translate(
                "ImageTrainingPanel",
                "Сравнение недоступно: {reason}.",
            ).format(reason=reason_labels[comparison.reason_code])
        else:
            raise ValueError(
                f"Unsupported run comparison compatibility: {comparison.compatibility}"
            )
        self.run_comparison_status_label.setText(status)
        self.run_comparison_table.setRowCount(len(comparison.metrics))
        for row, metric in enumerate(comparison.metrics):
            values = (
                self._comparison_metric_label(metric.metric_ref),
                self._format_comparison_metric(metric.metric_ref, metric.left_value),
                self._format_comparison_metric(metric.metric_ref, metric.right_value),
                self._format_comparison_delta(metric.metric_ref, metric.delta),
            )
            for column, value in enumerate(values):
                self.run_comparison_table.setItem(
                    row,
                    column,
                    QTableWidgetItem(value),
                )
        self.run_comparison_table.resizeColumnsToContents()
        self.run_comparison_group.setVisible(True)

    @staticmethod
    def _comparison_metric_label(metric_ref: str) -> str:
        return {
            "metric:accuracy": QCoreApplication.translate("LearningMessages", "Точность"),
            "metric:macro_f1": "Macro F1",
            "metric:map50": "mAP@0.50",
            "metric:map50_95": "mAP@0.50–0.95",
            "metric:mask-map50": "Mask mAP@0.50",
            "metric:mask-map50_95": "Mask mAP@0.50–0.95",
            "metric:mask-precision": "Mask precision",
            "metric:mask-recall": "Mask recall",
            "metric:precision": "Precision",
            "metric:recall": "Recall",
            "metric:train_loss": QCoreApplication.translate("LearningMessages", "Ошибка обучения"),
            "metric:validation_loss": QCoreApplication.translate(
                "LearningMessages",
                "Ошибка validation",
            ),
        }.get(metric_ref, metric_ref.removeprefix("metric:"))

    @staticmethod
    def _format_comparison_metric(metric_ref: str, value: float) -> str:
        if metric_ref in {
            "metric:accuracy",
            "metric:macro_f1",
            "metric:map50",
            "metric:map50_95",
            "metric:mask-map50",
            "metric:mask-map50_95",
            "metric:mask-precision",
            "metric:mask-recall",
            "metric:precision",
            "metric:recall",
        }:
            return f"{value:.2%}"
        return f"{value:.4f}"

    @staticmethod
    def _format_comparison_delta(metric_ref: str, delta: float | None) -> str:
        if delta is None:
            return "—"
        if metric_ref in {
            "metric:accuracy",
            "metric:macro_f1",
            "metric:map50",
            "metric:map50_95",
            "metric:mask-map50",
            "metric:mask-map50_95",
            "metric:mask-precision",
            "metric:mask-recall",
            "metric:precision",
            "metric:recall",
        }:
            return QCoreApplication.translate(
                "LearningMessages",
                "{value:+.2f} п.п.",
            ).format(value=delta * 100)
        return f"{delta:+.4f}"

    def set_preprocessing_preview_busy(self, message: str) -> None:
        self._preprocessing_preview_busy = True
        self._preprocessing_preview_active = False
        self._preprocessing_preview_position = 0
        self._preprocessing_preview_total = 0
        self.preprocessing_status_label.setText(str(message))
        self._sync_state()

    def set_preprocessing_preview(
        self,
        *,
        position: int,
        total: int,
        sample_id: str,
        summary: str,
    ) -> None:
        self._preprocessing_preview_busy = False
        self._preprocessing_preview_active = True
        self._preprocessing_preview_position = int(position)
        self._preprocessing_preview_total = int(total)
        self.preprocessing_status_label.setText(
            QCoreApplication.translate(
                "ImageTrainingPanel",
                "{position} из {total} · {sample_id}\n{summary}",
            ).format(
                position=int(position),
                total=int(total),
                sample_id=str(sample_id),
                summary=str(summary),
            )
        )
        self._sync_state()

    def clear_preprocessing_preview(self) -> None:
        self._preprocessing_preview_busy = False
        self._preprocessing_preview_active = False
        self._preprocessing_preview_position = 0
        self._preprocessing_preview_total = 0
        self.preprocessing_status_label.setText(
            QCoreApplication.translate(
                "ImageTrainingPanel",
                "Предпросмотр появится после подготовки неизменяемого запуска.",
            )
        )
        self._sync_state()

    @property
    def inference_threshold(self) -> float:
        return self.inference_threshold_spin.value()

    @property
    def inference_device(self) -> str:
        return str(self.device_combo.currentData())

    @property
    def model_runtime_device(self) -> str:
        return str(self.model_runtime_device_combo.currentData())

    def set_inference_busy(self, message: str) -> None:
        self._inference_busy = True
        self._inference_active = False
        self.inference_status_label.setText(str(message))
        self._sync_state()

    def set_inference_preview(
        self,
        *,
        position: int,
        total: int,
        image_name: str,
        summary: str,
    ) -> None:
        self._inference_busy = False
        self._inference_active = True
        self.inference_status_label.setText(
            QCoreApplication.translate(
                "ImageTrainingPanel",
                "{position} из {total} · {image_name}\n{summary}",
            ).format(
                position=int(position),
                total=int(total),
                image_name=str(image_name),
                summary=str(summary),
            )
        )
        self.inference_previous_button.setEnabled(position > 1)
        self.inference_next_button.setEnabled(position < total)
        self._sync_state()

    def clear_inference_preview(self) -> None:
        self._inference_busy = False
        self._inference_active = False
        self.inference_status_label.setText(
            QCoreApplication.translate(
                "ImageTrainingPanel",
                "Выберите модель проекта и новые изображения для проверки.",
            )
        )
        self._sync_state()

    def set_progress(self, fraction: float, phase: str) -> None:
        bounded = max(0.0, min(1.0, float(fraction)))
        self.progress_bar.setValue(round(bounded * 1000))
        self.set_status_message(phase)

    def set_status_message(self, message: str) -> None:
        self.phase_label.setText(str(message))
        self._sync_presentation()
        self._update_next_step()

    def set_metrics(self, metrics: tuple[tuple[str, str], ...]) -> None:
        self.metrics_table.setRowCount(len(metrics))
        for row, (name, value) in enumerate(metrics):
            for column, text in enumerate((name, value)):
                item = QTableWidgetItem(str(text))
                item.setToolTip(str(text))
                self.metrics_table.setItem(row, column, item)
        self._sync_presentation()

    def set_evaluation_details(
        self,
        metrics: Mapping[str, object],
        *,
        evaluation: FinalEvaluationResult | None = None,
    ) -> None:
        self._correction_evaluation = evaluation
        if evaluation is None:
            self.correction_explanation_label.setText(
                QCoreApplication.translate(
                    "ImageTrainingPanel",
                    "Ошибки исходной версии нельзя исправлять задним числом. "
                    "Screph создаст связанный черновик, откроет первую ошибку на Canvas "
                    "и сохранит diff в следующей версии.",
                )
            )
        else:
            self.correction_explanation_label.setText(
                QCoreApplication.translate(
                    "ImageTrainingPanel",
                    "Показаны ошибки финального test. Новый черновик сохранит связь "
                    "с EvaluationRun {evaluation_id} и откроет первую ошибку на Canvas.",
                ).format(evaluation_id=evaluation.evaluation_id)
            )
        task_ref = str(metrics.get("task_ref") or self.training_task_ref)
        detection = task_ref == DETECTION_TASK_REF
        segmentation = task_ref == INSTANCE_SEGMENTATION_TASK_REF
        object_task = detection or segmentation
        class_names = tuple(str(value) for value in metrics.get("class_names", ()))
        per_class = tuple(
            item for item in metrics.get("per_class", ()) if isinstance(item, Mapping)
        )
        self.per_class_table.setRowCount(len(per_class))
        for row, item in enumerate(per_class):
            values = (
                str(item.get("class_name") or ""),
                f"{float(item.get('precision') or 0.0):.4f}",
                f"{float(item.get('recall') or 0.0):.4f}",
                f"{float(item.get('ap50' if object_task else 'f1') or 0.0):.4f}",
                str(int(item.get("support") or 0)),
            )
            for column, value in enumerate(values):
                self.per_class_table.setItem(row, column, QTableWidgetItem(value))

        confusion = tuple(
            tuple(int(value) for value in row)
            for row in metrics.get("confusion_matrix", ())
            if isinstance(row, (list, tuple))
        )
        size = len(class_names) if len(confusion) == len(class_names) else 0
        self.confusion_table.setRowCount(size)
        self.confusion_table.setColumnCount(size)
        self.confusion_table.setHorizontalHeaderLabels(class_names[:size])
        self.confusion_table.setVerticalHeaderLabels(class_names[:size])
        for row in range(size):
            for column in range(size):
                value = confusion[row][column] if column < len(confusion[row]) else 0
                self.confusion_table.setItem(
                    row,
                    column,
                    QTableWidgetItem(str(value)),
                )

        self.error_list.clear()
        for error in metrics.get("errors", ()):
            if not isinstance(error, Mapping):
                continue
            sample_id = str(error.get("sample_id") or "")
            if not sample_id:
                continue
            if object_task:
                missed = int(
                    error.get("missed_instances" if segmentation else "missed_objects")
                    or 0
                )
                false_positive = int(
                    error.get(
                        "false_positive_instances"
                        if segmentation
                        else "false_positive_objects"
                    )
                    or 0
                )
                item = QListWidgetItem(
                    (
                        QCoreApplication.translate(
                            "ImageTrainingPanel",
                            "{sample_id} · пропущено масок: {missed} · лишних масок: {false_positive}",
                        )
                        if segmentation
                        else QCoreApplication.translate(
                            "ImageTrainingPanel",
                            "{sample_id} · пропущено: {missed} · лишних рамок: {false_positive}",
                        )
                    ).format(
                        sample_id=sample_id,
                        missed=missed,
                        false_positive=false_positive,
                    )
                )
                item.setData(Qt.ItemDataRole.UserRole, sample_id)
                self.error_list.addItem(item)
                continue
            truth_index = int(error.get("truth_index") or 0)
            predicted_index = int(error.get("predicted_index") or 0)
            truth = (
                class_names[truth_index]
                if 0 <= truth_index < len(class_names)
                else str(truth_index)
            )
            predicted = (
                class_names[predicted_index]
                if 0 <= predicted_index < len(class_names)
                else str(predicted_index)
            )
            confidence = float(error.get("confidence") or 0.0)
            item = QListWidgetItem(
                f"{sample_id} · {truth} → {predicted} · {confidence:.1%}"
            )
            item.setData(Qt.ItemDataRole.UserRole, sample_id)
            self.error_list.addItem(item)
        if self.error_list.count():
            self.error_list.setCurrentRow(0)
        self._sync_model_actions()

    def _open_error_sample(self, item: QListWidgetItem) -> None:
        sample_id = str(item.data(Qt.ItemDataRole.UserRole) or "")
        if sample_id:
            self.error_sample_requested.emit(sample_id)

    def _request_correction_draft(self) -> None:
        if self._candidate is None or not self.error_list.count():
            return
        sample_ids = tuple(
            dict.fromkeys(
                str(self.error_list.item(index).data(Qt.ItemDataRole.UserRole) or "")
                for index in range(self.error_list.count())
            )
        )
        sample_ids = tuple(sample_id for sample_id in sample_ids if sample_id)
        current = self.error_list.currentItem() or self.error_list.item(0)
        focus_sample_id = str(current.data(Qt.ItemDataRole.UserRole) or "")
        self.correction_draft_requested.emit(
            TrainingCorrectionRequest(
                candidate=self._candidate,
                sample_ids=sample_ids,
                focus_sample_id=focus_sample_id,
                evaluation=self._correction_evaluation,
            )
        )

    def show_failure(self, message: str) -> None:
        self.set_running(False)
        self.set_status_message(
            QCoreApplication.translate(
                "ImageTrainingPanel",
                "Обучение завершилось ошибкой: {error}",
            ).format(error=str(message))
        )

    def set_candidate(self, candidate) -> None:
        self._completed_training_signature = None
        self._candidate = candidate
        self._final_evaluation_available = False
        self._final_evaluation_busy = False
        self._final_evaluation_result = None
        self._correction_evaluation = None
        self.final_evaluation_table.setVisible(False)
        self.final_evaluation_table.setRowCount(0)
        if candidate is None:
            self.candidate_label.setText(
                QCoreApplication.translate(
                    "ImageTrainingPanel",
                    "После обучения здесь появится кандидат модели.",
                )
            )
            self.final_evaluation_status_label.setText(
                QCoreApplication.translate(
                    "ImageTrainingPanel",
                    "Сначала завершите обучение. Если версия содержит locked test, Screph предложит отдельную однократную проверку кандидата.",
                )
            )
        else:
            text = QCoreApplication.translate(
                "ImageTrainingPanel",
                "Кандидат {run_id} · сохранены веса, версия датасета и оценка.",
            ).format(run_id=str(candidate.run_id))
            diff_summary = dict(candidate.version_diff_summary)
            if diff_summary:
                text += QCoreApplication.translate(
                    "ImageTrainingPanel",
                    "\nИзменения новой версии: классы {relabelled}, геометрия {geometry}, "
                    "добавлено {added}, удалено {removed}.",
                ).format(
                    relabelled=int(diff_summary.get("relabelled", 0)),
                    geometry=int(diff_summary.get("geometry_changed", 0)),
                    added=int(diff_summary.get("samples_added", 0)),
                    removed=int(diff_summary.get("samples_removed", 0)),
                )
            self.candidate_label.setText(text)
            self.final_evaluation_status_label.setText(
                QCoreApplication.translate(
                    "ImageTrainingPanel",
                    "Проверяем, был ли locked test физически отделён от обучения…",
                )
            )
        self._sync_model_actions()

    def set_completed_training(self, candidate: TrainingRunResult) -> None:
        """Show a candidate and lock only the exact successfully trained inputs."""

        if not isinstance(candidate, TrainingRunResult):
            raise TypeError("candidate must be a TrainingRunResult")
        signature = self._completed_signature_from_candidate(candidate)
        self.set_candidate(candidate)
        self._completed_training_signature = signature
        self.refresh_readiness()

    def _completed_signature_from_candidate(
        self,
        candidate: TrainingRunResult,
    ) -> _CompletedTrainingSignature:
        artifacts = self._artifacts
        if artifacts is None:
            raise RuntimeError("Artifact store is unavailable")
        if artifacts.current_digest(candidate.candidate_manifest_ref) != (
            candidate.candidate_manifest_digest
        ):
            raise RuntimeError("Completed candidate manifest digest changed")
        document = artifacts.load_json(candidate.candidate_manifest_ref)
        if (
            not isinstance(document, Mapping)
            or document.get("format") != CANDIDATE_FORMAT
            or document.get("run_id") != candidate.run_id
        ):
            raise RuntimeError("Completed candidate manifest is invalid")
        recipe = document.get("recipe")
        if not isinstance(recipe, Mapping):
            raise RuntimeError("Completed candidate recipe is missing")
        expected_recipe_fields = {
            "draft_id",
            "draft_revision",
            "epochs",
            "batch_size",
            "learning_rate",
            "image_size",
            "validation_fraction",
            "test_fraction",
            "seed",
            "augmentation",
            "requested_device",
        }
        if set(recipe) != expected_recipe_fields:
            raise RuntimeError("Completed candidate recipe fields differ")

        def required_text(document: Mapping[str, object], field: str) -> str:
            value = document[field]
            if type(value) is not str or not value:
                raise RuntimeError(f"Completed candidate has invalid {field}")
            return value

        def required_int(document: Mapping[str, object], field: str) -> int:
            value = document[field]
            if type(value) is not int:
                raise RuntimeError(f"Completed candidate has invalid {field}")
            return value

        def required_number(document: Mapping[str, object], field: str) -> float:
            value = document[field]
            if type(value) not in {int, float}:
                raise RuntimeError(f"Completed candidate has invalid {field}")
            return float(value)

        def required_bool(document: Mapping[str, object], field: str) -> bool:
            value = document[field]
            if type(value) is not bool:
                raise RuntimeError(f"Completed candidate has invalid {field}")
            return value

        try:
            execution = TrainingExecutionEvidence.from_document(
                document.get("execution")
            )
        except (TypeError, ValueError) as error:
            raise RuntimeError(
                "Completed candidate execution evidence is invalid"
            ) from error
        return _CompletedTrainingSignature(
            task_ref=required_text(document, "task_ref"),
            draft_id=required_text(recipe, "draft_id"),
            draft_revision=required_int(recipe, "draft_revision"),
            architecture=required_text(document, "architecture"),
            pretrained=required_bool(document, "pretrained"),
            epochs=required_int(recipe, "epochs"),
            batch_size=required_int(recipe, "batch_size"),
            learning_rate=required_number(recipe, "learning_rate"),
            image_size=required_int(recipe, "image_size"),
            validation_fraction=required_number(recipe, "validation_fraction"),
            test_fraction=required_number(recipe, "test_fraction"),
            seed=required_int(recipe, "seed"),
            requested_device=required_text(recipe, "requested_device"),
            augmentation=required_bool(recipe, "augmentation"),
            executor=execution.executor,
            world_size=execution.world_size,
        )

    def _current_training_signature(self) -> _CompletedTrainingSignature | None:
        store = self._store
        if store is None:
            return None
        try:
            execution = self.execution_request()
        except (TypeError, ValueError):
            return None
        world_size = (
            execution.ray_num_workers if execution.executor == RAY_EXECUTOR else 1
        )
        requested_device = (
            ("cuda" if execution.ray_use_gpu else "cpu")
            if execution.executor == RAY_EXECUTOR
            else str(self.device_combo.currentData() or "auto")
        )
        return _CompletedTrainingSignature(
            task_ref=self.training_task_ref,
            draft_id=store.draft_id,
            draft_revision=store.revision,
            architecture=self.training_architecture,
            pretrained=self.pretrained_checkbox.isChecked(),
            epochs=self.epochs_spin.value(),
            batch_size=self.batch_spin.value(),
            learning_rate=self.learning_rate_spin.value(),
            image_size=self.image_size_spin.value(),
            validation_fraction=self.validation_spin.value(),
            test_fraction=self.test_fraction_spin.value(),
            seed=self.seed_spin.value(),
            requested_device=requested_device,
            augmentation=self.augmentation_checkbox.isChecked(),
            executor=execution.executor,
            world_size=world_size,
        )

    def _completed_training_matches_current_inputs(self) -> bool:
        return bool(
            self._completed_training_signature is not None
            and self._current_training_signature() == self._completed_training_signature
        )

    @property
    def current_candidate(self):
        """Latest exact training result available to user-facing integrations."""

        return self._candidate

    def set_final_evaluation_readiness(
        self,
        *,
        available: bool,
        message: str,
    ) -> None:
        self._final_evaluation_available = bool(available)
        self._final_evaluation_busy = False
        self._final_evaluation_result = None
        self.final_evaluation_status_label.setText(str(message))
        self.final_evaluation_table.setRowCount(0)
        self.final_evaluation_table.setVisible(False)
        self._sync_model_actions()

    def set_final_evaluation_busy(self, message: str) -> None:
        if self._candidate is None:
            raise RuntimeError("Final evaluation requires a candidate")
        self._final_evaluation_busy = True
        self.final_evaluation_status_label.setText(str(message))
        self._sync_model_actions()

    def set_final_evaluation_result(self, result: FinalEvaluationResult) -> None:
        if not isinstance(result, FinalEvaluationResult):
            raise TypeError("result must be FinalEvaluationResult")
        if result.test_sample_count < 1:
            raise ValueError("Final evaluation test_sample_count must be positive")
        self._final_evaluation_available = False
        self._final_evaluation_busy = False
        self._final_evaluation_result = result
        self.final_evaluation_status_label.setText(
            QCoreApplication.translate(
                "ImageTrainingPanel",
                "Финальная проверка завершена на {count} ранее скрытых изображениях · {evaluation_id}. Эти значения относятся только к зафиксированному test split; одно изображение составляет {sample_share:.1f}% этой выборки.",
            ).format(
                count=result.test_sample_count,
                evaluation_id=result.evaluation_id,
                sample_share=100.0 / result.test_sample_count,
            )
        )
        scalar_metrics = tuple(
            (name, float(value))
            for name, value in result.metrics
            if isinstance(value, (int, float)) and not isinstance(value, bool)
        )
        primary_name = result.primary_metric_ref.removeprefix("metric:")
        ordered = tuple(
            sorted(
                scalar_metrics,
                key=lambda item: (item[0] != primary_name, item[0]),
            )
        )
        self.final_evaluation_table.setRowCount(len(ordered))
        for row, (name, value) in enumerate(ordered):
            metric_ref = name if name.startswith("metric:") else f"metric:{name}"
            self.final_evaluation_table.setItem(
                row,
                0,
                QTableWidgetItem(self._comparison_metric_label(metric_ref)),
            )
            self.final_evaluation_table.setItem(
                row,
                1,
                QTableWidgetItem(self._format_comparison_metric(metric_ref, value)),
            )
        self.final_evaluation_table.resizeColumnsToContents()
        self.final_evaluation_table.setVisible(True)
        details = dict(result.metrics)
        details["task_ref"] = result.task_ref
        details["errors"] = list(result.errors)
        if "class_names" not in details:
            details["class_names"] = [
                str(item.get("class_name") or "")
                for item in details.get("per_class", ())
                if isinstance(item, Mapping)
            ]
        self.set_evaluation_details(details, evaluation=result)
        self._sync_model_actions()

    def _request_final_evaluation(self) -> None:
        if self._candidate is not None and self._final_evaluation_available:
            self.final_evaluation_requested.emit(self._candidate)

    def set_project_models(
        self,
        models: tuple[object, ...],
        *,
        active_model_ids: Mapping[str, str],
        current_task_ref: str,
        preferred_model_id: str | None = None,
    ) -> None:
        self.promoted_combo.blockSignals(True)
        self._active_model_ids = {
            str(task_ref): str(model_id)
            for task_ref, model_id in active_model_ids.items()
            if str(task_ref) and str(model_id)
        }
        self._current_task_ref = str(current_task_ref or "")
        self.promoted_combo.clear()
        for model in models:
            label = str(getattr(model, "name", getattr(model, "model_id", "")))
            task_ref = str(getattr(model, "task_ref", ""))
            task_label = self._model_task_label(task_ref)
            label = QCoreApplication.translate(
                "ImageTrainingPanel",
                "{name} · {task}",
            ).format(name=label, task=task_label)
            if str(getattr(model, "model_id", "")) == self._active_model_ids.get(
                task_ref
            ):
                label = QCoreApplication.translate(
                    "ImageTrainingPanel",
                    "{name} · основная",
                ).format(name=label)
            self.promoted_combo.addItem(label, model)
        selected_id = preferred_model_id or self._active_model_ids.get(
            self._current_task_ref
        )
        selected = next(
            (
                index
                for index, model in enumerate(models)
                if str(getattr(model, "model_id", "")) == selected_id
            ),
            0 if models else -1,
        )
        self.promoted_combo.setCurrentIndex(selected)
        self.promoted_combo.setEnabled(bool(models) and not self._running)
        self.promoted_combo.blockSignals(False)
        self._on_promoted_combo_changed(selected)

    def _on_promoted_combo_changed(self, index: int) -> None:
        model = self.promoted_combo.itemData(index) if index >= 0 else None
        self.set_promoted_model(model)

    def set_promoted_model(self, promoted) -> None:
        self._promoted = promoted
        if promoted is None:
            self.promoted_summary_label.setText(
                QCoreApplication.translate(
                    "ImageTrainingPanel",
                    "Выпущенных моделей проекта пока нет.",
                )
            )
        else:
            task_ref = str(getattr(promoted, "task_ref", ""))
            is_active = str(
                getattr(promoted, "model_id", "")
            ) == self._active_model_ids.get(task_ref)
            prefix = (
                QCoreApplication.translate("ImageTrainingPanel", "Основная модель")
                if is_active
                else QCoreApplication.translate(
                    "ImageTrainingPanel", "Выпущенная модель"
                )
            )
            evaluation_status = str(promoted.evaluation_status)
            evidence_label = (
                QCoreApplication.translate(
                    "ImageTrainingPanel",
                    "проверена на locked test",
                )
                if evaluation_status == "final_test_completed"
                else QCoreApplication.translate(
                    "ImageTrainingPanel",
                    "прототип · только validation",
                )
            )
            included = bool(getattr(promoted, "include_in_final_program", False))
            if included and is_active:
                application_label = QCoreApplication.translate(
                    "ImageTrainingPanel",
                    "передаётся в конечную программу",
                )
            elif included:
                application_label = QCoreApplication.translate(
                    "ImageTrainingPanel",
                    "будет передана после выбора основной",
                )
            else:
                application_label = QCoreApplication.translate(
                    "ImageTrainingPanel",
                    "не передаётся в конечную программу",
                )
            self.promoted_summary_label.setText(
                QCoreApplication.translate(
                    "ImageTrainingPanel",
                    "{prefix} для задачи «{task}»: {name} · {model_id} · {evidence} · {application}",
                ).format(
                    prefix=prefix,
                    task=self._model_task_label(task_ref),
                    name=str(getattr(promoted, "name", "")),
                    model_id=str(getattr(promoted, "model_id", "")),
                    evidence=evidence_label,
                    application=application_label,
                )
            )
            self.inference_threshold_spin.blockSignals(True)
            self.inference_threshold_spin.setValue(
                max(0.05, min(0.95, float(promoted.confidence_threshold)))
            )
            self.inference_threshold_spin.blockSignals(False)
        self._sync_model_actions()

    @staticmethod
    def _model_task_label(task_ref: str) -> str:
        return {
            CLASSIFICATION_TASK_REF: QCoreApplication.translate(
                "ImageTrainingPanel", "классификация"
            ),
            DETECTION_TASK_REF: QCoreApplication.translate(
                "ImageTrainingPanel", "поиск объектов"
            ),
            INSTANCE_SEGMENTATION_TASK_REF: QCoreApplication.translate(
                "ImageTrainingPanel", "сегментация объектов"
            ),
        }.get(str(task_ref), str(task_ref))

    def _request_promotion(self) -> None:
        if self._candidate is not None:
            self.promotion_requested.emit(self._candidate)

    def _request_export(self) -> None:
        if self._promoted is not None:
            self.export_requested.emit(self._promoted)

    def _request_application_profile(self) -> None:
        if self._promoted is not None:
            self.application_profile_requested.emit(self._promoted)

    def _request_make_active(self) -> None:
        if self._promoted is not None:
            self.active_model_requested.emit(self._promoted)

    def _request_inference_preview(self) -> None:
        if self._promoted is not None:
            self.inference_preview_requested.emit(self._promoted)

    def _request_model_runtime(self) -> None:
        if self._promoted is not None:
            self.model_runtime_requested.emit(self._promoted)

    def _request_candidate_model_runtime(self) -> None:
        if self._candidate is not None:
            self.model_runtime_requested.emit(self._candidate)

    def _sync_model_actions(self) -> None:
        model_actions_blocked = (
            self._running
            or self._inference_busy
            or self._inference_active
            or self._final_evaluation_busy
        )
        self.promote_button.setEnabled(
            self._candidate is not None and not model_actions_blocked
        )
        self.correction_button.setEnabled(
            self._candidate is not None
            and self.error_list.count() > 0
            and not model_actions_blocked
        )
        self.export_button.setEnabled(
            self._promoted is not None and not model_actions_blocked
        )
        self.application_profile_button.setEnabled(
            self._promoted is not None and not model_actions_blocked
        )
        selected_task_ref = str(getattr(self._promoted, "task_ref", ""))
        selected_model_id = str(getattr(self._promoted, "model_id", ""))
        self.make_active_button.setEnabled(
            self._promoted is not None
            and self._active_model_ids.get(selected_task_ref) != selected_model_id
            and not model_actions_blocked
        )
        self.promoted_combo.setEnabled(
            self.promoted_combo.count() > 0 and not model_actions_blocked
        )
        self.inference_button.setEnabled(
            self._promoted is not None
            and selected_task_ref == self._current_task_ref
            and not model_actions_blocked
        )
        self.model_runtime_button.setEnabled(
            self._promoted is not None and not model_actions_blocked
        )
        self.candidate_runtime_button.setEnabled(
            self._candidate is not None and not model_actions_blocked
        )
        # The candidate check reads the same device and threshold controls.
        self.model_runtime_device_combo.setEnabled(
            (self._promoted is not None or self._candidate is not None)
            and not model_actions_blocked
        )
        self.inference_threshold_spin.setEnabled(
            (
                self._candidate is not None
                or (
                    self._promoted is not None
                    and selected_task_ref == self._current_task_ref
                )
            )
            and not self._running
            and not self._inference_busy
        )
        self.final_evaluation_button.setEnabled(
            self._candidate is not None
            and self._final_evaluation_available
            and not model_actions_blocked
        )
        self.inference_close_button.setEnabled(self._inference_active)
        if not self._inference_active:
            self.inference_previous_button.setEnabled(False)
            self.inference_next_button.setEnabled(False)
        self._sync_presentation()
        self._update_next_step()

    def _begin_training_from_primary_action(self) -> None:
        if self._completed_training_matches_current_inputs():
            return
        if self._runtime_dependency_status != "valid":
            if self._runtime_repair_available:
                self.runtime_dependencies_requested.emit("ml.runtime")
            return
        if self._environment_probe_status in {"unknown", "failed"}:
            self._invalidate_environment_probe()
            self._update_environment_status()
            self.refresh_readiness()
            self._request_environment_probe()
            return
        if self._environment_probe_status == "running":
            return
        readiness = self.refresh_readiness()
        if not readiness.can_start:
            action, _label = self._environment_repair()
            if action:
                self._apply_environment_repair()
            elif self._display_mode is LearningDisplayMode.SIMPLE:
                self.advanced_mode_requested.emit()
            return
        self._emit_training_request()

    def _emit_training_request(self) -> None:
        readiness = self.refresh_readiness()
        if (
            self._completed_training_matches_current_inputs()
            or not readiness.can_start
            or self._store is None
            or self._artifacts is None
        ):
            return
        request = TrainingLaunchRequest(
            task_ref=self.training_task_ref,
            database_path=str(self._store.database_path),
            artifact_root=str(self._artifacts.root_dir),
            draft_id=self._store.draft_id,
            expected_revision=self._store.revision,
            architecture=str(self.architecture_combo.currentData()),
            pretrained=self.pretrained_checkbox.isChecked(),
            epochs=self.epochs_spin.value(),
            batch_size=self.batch_spin.value(),
            learning_rate=self.learning_rate_spin.value(),
            image_size=self.image_size_spin.value(),
            validation_fraction=self.validation_spin.value(),
            test_fraction=self.test_fraction_spin.value(),
            seed=self.seed_spin.value(),
            device=str(self.device_combo.currentData()),
            augmentation=self.augmentation_checkbox.isChecked(),
            execution=self.execution_request(),
        )
        self.training_requested.emit(request)

    def _sync_state(self, *, can_start: bool | None = None) -> None:
        if can_start is None:
            can_start = self.readiness().can_start
        workspace_blocked = (
            self._running
            or self._inference_busy
            or self._inference_active
            or self._weights_download_busy
        )
        data_can_start = self._dataset_readiness().can_start
        completed_inputs_unchanged = self._completed_training_matches_current_inputs()
        self.start_button.setEnabled(
            bool(data_can_start)
            and not self._mode_blocker()
            and not workspace_blocked
            and self._environment_probe_status != "running"
            and not completed_inputs_unchanged
        )
        repair_action, _repair_label = self._environment_repair()
        self.environment_repair_button.setEnabled(
            bool(repair_action)
            and (repair_action == "cancel-weights" or not workspace_blocked)
        )
        self.cancel_button.setEnabled(self._running)
        self.resume_button.setEnabled(
            self._interrupted_run is not None
            and bool(getattr(self._interrupted_run, "can_resume", False))
            and not workspace_blocked
        )
        preview_controls_enabled = (
            self._running
            and self._preprocessing_preview_active
            and not self._preprocessing_preview_busy
        )
        self.preprocessing_previous_button.setEnabled(
            preview_controls_enabled and self._preprocessing_preview_position > 1
        )
        self.preprocessing_next_button.setEnabled(
            preview_controls_enabled
            and self._preprocessing_preview_position < self._preprocessing_preview_total
        )
        self.preprocessing_variant_button.setEnabled(preview_controls_enabled)
        self.training_continue_button.setEnabled(preview_controls_enabled)
        self._sync_model_actions()
        for widget in (
            self.simple_preset_combo,
            self.simple_device_combo,
            self.architecture_combo,
            self.device_combo,
            self.epochs_spin,
            self.batch_spin,
            self.learning_rate_spin,
            self.image_size_spin,
            self.validation_spin,
            self.test_fraction_spin,
            self.seed_spin,
            self.pretrained_checkbox,
            self.augmentation_checkbox,
            self.executor_combo,
            self.local_lifecycle_combo,
            self.ray_dashboard_edit,
            self.ray_auth_token_edit,
            self.ray_local_exchange_edit,
            self.ray_cluster_exchange_edit,
            self.ray_storage_edit,
            self.ray_workers_spin,
            self.ray_gpu_checkbox,
        ):
            widget.setEnabled(not workspace_blocked)
        self._sync_execution_controls()
        self._sync_presentation()
        self._update_next_step()


__all__ = [
    "ImageTrainingPanel",
    "ModelPromotionDialog",
    "ModelPromotionForm",
    "TrainingLaunchRequest",
    "TrainingCorrectionRequest",
    "TrainingReadiness",
]
