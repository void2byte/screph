"""Beginner-facing controls for instance-segmentation annotation."""

from __future__ import annotations


from PySide6.QtCore import QCoreApplication, QModelIndex, Qt, Signal, Slot
from PySide6.QtGui import QKeySequence, QShortcut
from PySide6.QtWidgets import (
    QAbstractItemView,
    QCheckBox,
    QComboBox,
    QDoubleSpinBox,
    QGridLayout,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QListView,
    QListWidget,
    QListWidgetItem,
    QPushButton,
    QSizePolicy,
    QSpinBox,
    QVBoxLayout,
    QWidget,
)

from learning_data import (
    SegmentationDraftStore,
    SegmentationReviewState,
    SegmentationSceneDisposition,
)
from project_core import ArtifactStore
from training_experiments.mask_propagation import (
    MASK_PROPAGATION_DOCUMENTATION_URL,
    MASK_PROPAGATION_LICENSE_URL,
    MASK_PROPAGATION_PROVIDER_REF,
)
from training_experiments.prompt_segmentation import MOBILE_SAM_ASSET
from training_experiments.sam2_mask_propagation import (
    SAM2_DOCUMENTATION_URL,
    SAM2_LICENSE_URL,
    SAM2_MASK_PROPAGATION_PROVIDER_REF,
)

from .sample_grid_view import SampleGridView
from .ui_translations import UiTranslations
from .dataset_choice import DatasetChoice
from .dataset_selection_ui import decorate_dataset_choices
from .display_mode import LearningDisplayMode, learning_display_mode
from .sample_model import (
    DATASET_SAMPLE_VIEW_MAX_HEIGHT,
    THUMBNAIL_CELL_SIZE,
    THUMBNAIL_SIZE,
    ImageSampleListModel,
    segmentation_sample_status,
)
from .ui_sizing import make_child_push_buttons_compact, make_push_button_compact
from .segmentation_canvas import (
    BRUSH_ADD_TOOL,
    BRUSH_ERASE_TOOL,
    POLYGON_TOOL,
    PROMPT_BOX_TOOL,
    PROMPT_NEGATIVE_TOOL,
    PROMPT_POSITIVE_TOOL,
    SELECT_TOOL,
    SegmentationCanvasController,
    SegmentationPromptState,
)


class SegmentationDatasetPanel(QWidget):
    create_dataset_requested = Signal()
    dataset_selected = Signal(str)
    import_files_requested = Signal()
    import_folder_requested = Signal()
    annotation_import_requested = Signal()
    annotation_export_requested = Signal()
    proposal_run_requested = Signal()
    proposal_accept_requested = Signal()
    proposal_reject_requested = Signal()
    proposal_unsure_requested = Signal()
    proposal_correction_requested = Signal()
    proposal_history_visibility_changed = Signal(bool)
    proposal_selection_changed = Signal()
    proposal_queue_open_requested = Signal(str)
    proposal_cancel_requested = Signal()
    prompt_segmentation_requested = Signal()
    prompt_model_install_requested = Signal()
    prompt_model_cancel_requested = Signal()
    mask_propagation_requested = Signal()
    mask_propagation_cancel_requested = Signal()
    mask_propagation_provider_changed = Signal(str)
    mask_propagation_model_install_requested = Signal()
    mask_propagation_model_cancel_requested = Signal()
    mask_propagation_runtime_requested = Signal()
    add_class_requested = Signal()
    class_selected = Signal(str)
    sample_preview_requested = Signal(str)
    sample_edit_requested = Signal(str)
    operation_failed = Signal(str)
    dataset_changed = Signal()

    def __init__(
        self,
        canvas: SegmentationCanvasController,
        *,
        parent=None,
    ) -> None:
        super().__init__(parent)
        self._ui_translations = UiTranslations(self, "SegmentationDatasetPanel")
        self.setObjectName("learningSegmentationDatasetPanel")
        self.setMinimumWidth(340)
        self.setSizePolicy(
            QSizePolicy.Policy.MinimumExpanding,
            QSizePolicy.Policy.Expanding,
        )
        self._canvas = canvas
        self._store: SegmentationDraftStore | None = None
        self._artifacts: ArtifactStore | None = None
        self._display_mode = LearningDisplayMode.SIMPLE
        self._class_shortcuts: list[QShortcut] = []
        self._connected_undo_stacks: set[int] = set()
        self._syncing_instance_selection = False
        self._current_class_id = ""
        self._proposal_model_available = False
        self._proposal_model_name = None
        self._proposal_busy = False
        self._prompt_model_status = "unknown"
        self._prompt_model_install_busy = False
        self._prompt_inference_busy = False
        self._mask_propagation_context_available = False
        self._mask_propagation_provider_available = True
        self._mask_propagation_provider_status = "ready"
        self._mask_propagation_model_install_busy = False
        self._mask_propagation_busy = False

        content = self
        layout = QVBoxLayout(content)
        layout.setContentsMargins(10, 10, 10, 10)
        layout.setSpacing(8)

        title = QLabel(
            QCoreApplication.translate(
                "SegmentationDatasetPanel",
                "Разметка масок и обучение сегментации",
            ),
            content,
        )
        title.setObjectName("learningSegmentationTitle")
        layout.addWidget(title)

        dataset_row = QHBoxLayout()
        self.dataset_combo = QComboBox(content)
        self.dataset_combo.setObjectName("learningSegmentationDatasetCombo")
        self.dataset_combo.setAccessibleName(
            QCoreApplication.translate("SegmentationDatasetPanel", "Текущий датасет")
        )
        self.dataset_combo.currentIndexChanged.connect(self._emit_dataset_selection)
        dataset_row.addWidget(self.dataset_combo, 1)
        self.new_dataset_button = QPushButton(
            QCoreApplication.translate("SegmentationDatasetPanel", "Новый"),
            content,
        )
        self.new_dataset_button.clicked.connect(self.create_dataset_requested.emit)
        dataset_row.addWidget(self.new_dataset_button)
        # The theme caps combo width; keep the list and "New" at the start.
        dataset_row.addStretch(0)
        layout.addLayout(dataset_row)

        self.summary_label = QLabel(content)
        self.summary_label.setWordWrap(True)
        self.summary_label.setObjectName("learningSegmentationSummary")
        layout.addWidget(self.summary_label)

        sample_filter_row = QHBoxLayout()
        self.sample_filter_label = QLabel(QCoreApplication.translate('SegmentationDatasetPanel', 'Показать:'), content)
        self._ui_translations.bind(self.sample_filter_label, 'text', 'Показать:')
        sample_filter_row.addWidget(self.sample_filter_label)
        self.sample_filter_combo = QComboBox(content)
        self.sample_filter_combo.setObjectName("learningSegmentationSampleFilter")
        self.sample_filter_combo.setAccessibleName(QCoreApplication.translate('SegmentationDatasetPanel', 'Фильтр изображений'))
        self._ui_translations.bind(self.sample_filter_combo, 'accessibleName', 'Фильтр изображений')
        self.sample_filter_combo.addItem(QCoreApplication.translate('SegmentationDatasetPanel', 'Все изображения'), "all")
        self._ui_translations.bind(self.sample_filter_combo, 'itemText', 'Все изображения', index=self.sample_filter_combo.count() - 1)
        self.sample_filter_combo.addItem(QCoreApplication.translate('SegmentationDatasetPanel', 'Неразмеченные'), "unannotated")
        self._ui_translations.bind(self.sample_filter_combo, 'itemText', 'Неразмеченные', index=self.sample_filter_combo.count() - 1)
        self.sample_filter_combo.addItem(QCoreApplication.translate('SegmentationDatasetPanel', 'Нужна проверка'), "needs_review")
        self._ui_translations.bind(self.sample_filter_combo, 'itemText', 'Нужна проверка', index=self.sample_filter_combo.count() - 1)
        self.sample_filter_combo.addItem(QCoreApplication.translate('SegmentationDatasetPanel', 'Подтверждённые'), "approved")
        self._ui_translations.bind(self.sample_filter_combo, 'itemText', 'Подтверждённые', index=self.sample_filter_combo.count() - 1)
        self.sample_filter_combo.addItem(QCoreApplication.translate('SegmentationDatasetPanel', 'Исключённые'), "excluded")
        self._ui_translations.bind(self.sample_filter_combo, 'itemText', 'Исключённые', index=self.sample_filter_combo.count() - 1)
        self.sample_filter_combo.currentIndexChanged.connect(self._apply_sample_filter)
        sample_filter_row.addWidget(self.sample_filter_combo, 1)
        layout.addLayout(sample_filter_row)

        import_row = QGridLayout()
        self.import_files_button = QPushButton(
            QCoreApplication.translate(
                "SegmentationDatasetPanel", "Добавить изображения…"
            ),
            content,
        )
        self.import_files_button.clicked.connect(self.import_files_requested.emit)
        import_row.addWidget(self.import_files_button, 0, 0)
        self.import_folder_button = QPushButton(
            QCoreApplication.translate(
                "SegmentationDatasetPanel", "Импортировать папку…"
            ),
            content,
        )
        self.import_folder_button.clicked.connect(self.import_folder_requested.emit)
        import_row.addWidget(self.import_folder_button, 0, 1)
        self.next_button = QPushButton(
            QCoreApplication.translate(
                "SegmentationDatasetPanel", "Следующее неразмеченное"
            ),
            content,
        )
        self.next_button.clicked.connect(self.select_next_unannotated)
        import_row.addWidget(self.next_button, 1, 0)
        import_row.setColumnStretch(2, 1)
        layout.addLayout(import_row)

        annotation_exchange_row = QHBoxLayout()
        self.import_annotations_button = QPushButton(
            QCoreApplication.translate(
                "SegmentationDatasetPanel",
                "Импорт разметки…",
            ),
            content,
        )
        self.import_annotations_button.clicked.connect(
            self.annotation_import_requested.emit
        )
        annotation_exchange_row.addWidget(self.import_annotations_button)
        self.export_annotations_button = QPushButton(
            QCoreApplication.translate(
                "SegmentationDatasetPanel",
                "Экспорт датасета…",
            ),
            content,
        )
        self.export_annotations_button.clicked.connect(
            self.annotation_export_requested.emit
        )
        annotation_exchange_row.addWidget(self.export_annotations_button)
        layout.addLayout(annotation_exchange_row)

        self.model = ImageSampleListModel(
            status_text=segmentation_sample_status,
            parent=self,
        )
        self.sample_view = SampleGridView(content)
        self.sample_view.setObjectName("learningSegmentationSampleGrid")
        self.sample_view.set_placeholder_text(
            QCoreApplication.translate("SegmentationDatasetPanel", "Миниатюры изображений датасета появятся здесь")
        )
        self._ui_translations.bind(self.sample_view, "placeholderText", "Миниатюры изображений датасета появятся здесь")
        self.sample_view.setModel(self.model)
        self.sample_view.setViewMode(QListView.ViewMode.IconMode)
        self.sample_view.setResizeMode(QListView.ResizeMode.Adjust)
        self.sample_view.setMovement(QListView.Movement.Static)
        self.sample_view.setUniformItemSizes(True)
        self.sample_view.setIconSize(THUMBNAIL_SIZE)
        self.sample_view.setGridSize(THUMBNAIL_CELL_SIZE)
        self.sample_view.setWordWrap(True)
        self.sample_view.setSelectionMode(
            QAbstractItemView.SelectionMode.SingleSelection
        )
        self.sample_view.setMinimumHeight(180)
        self.sample_view.setMaximumHeight(DATASET_SAMPLE_VIEW_MAX_HEIGHT)
        self.sample_view.setSizePolicy(
            QSizePolicy.Policy.Expanding,
            QSizePolicy.Policy.MinimumExpanding,
        )
        self.sample_view.doubleClicked.connect(self._request_sample_preview)
        layout.addWidget(self.sample_view, 1)
        self.open_on_canvas_button = QPushButton(
            QCoreApplication.translate(
                "SegmentationDatasetPanel",
                "Открыть выбранное на Canvas",
            ),
            content,
        )
        self.open_on_canvas_button.setObjectName("learningSegmentationOpenOnCanvas")
        self.open_on_canvas_button.clicked.connect(self._request_sample_edit)
        layout.addWidget(self.open_on_canvas_button)

        annotation_tool_label = QLabel(QCoreApplication.translate('SegmentationDatasetPanel', 'Инструмент разметки'), content)
        layout.addWidget(annotation_tool_label)
        self._ui_translations.bind(annotation_tool_label, 'text', 'Инструмент разметки')
        tool_row = QHBoxLayout()
        self.select_button = QPushButton(self.tr("Выбор (V)"), content)
        self._ui_translations.bind_compact(self.select_button, "Выбор (V)", glyph='cursor')
        self.select_button.setCheckable(True)
        self.select_button.clicked.connect(lambda: self._canvas.set_tool(SELECT_TOOL))
        tool_row.addWidget(self.select_button)
        self.polygon_button = QPushButton(self.tr("Полигон (P)"), content)
        self._ui_translations.bind_compact(self.polygon_button, "Полигон (P)", glyph='polygon')
        self.polygon_button.setCheckable(True)
        self.polygon_button.clicked.connect(lambda: self._canvas.set_tool(POLYGON_TOOL))
        tool_row.addWidget(self.polygon_button)
        self.brush_add_button = QPushButton(self.tr("Кисть + (B)"), content)
        self._ui_translations.bind_compact(self.brush_add_button, "Кисть + (B)", glyph='brush')
        self.brush_add_button.setCheckable(True)
        self.brush_add_button.clicked.connect(
            lambda: self._canvas.set_tool(BRUSH_ADD_TOOL)
        )
        tool_row.addWidget(self.brush_add_button)
        self.brush_erase_button = QPushButton(self.tr("Ластик (E)"), content)
        self._ui_translations.bind_compact(self.brush_erase_button, "Ластик (E)", glyph='clear')
        self.brush_erase_button.setCheckable(True)
        self.brush_erase_button.clicked.connect(
            lambda: self._canvas.set_tool(BRUSH_ERASE_TOOL)
        )
        tool_row.addWidget(self.brush_erase_button)
        tool_row.addStretch(1)
        layout.addLayout(tool_row)

        brush_row = QHBoxLayout()
        brush_radius_label = QLabel(QCoreApplication.translate('SegmentationDatasetPanel', 'Радиус кисти:'), content)
        brush_row.addWidget(brush_radius_label)
        self._ui_translations.bind(brush_radius_label, 'text', 'Радиус кисти:')
        self.brush_radius_input = QDoubleSpinBox(content)
        self.brush_radius_input.setRange(0.5, 512.0)
        self.brush_radius_input.setDecimals(1)
        self.brush_radius_input.setSingleStep(1.0)
        self.brush_radius_input.setSuffix(" px")
        self.brush_radius_input.setKeyboardTracking(False)
        self.brush_radius_input.setValue(canvas.brush_radius)
        self.brush_radius_input.valueChanged.connect(self._canvas.set_brush_radius)
        brush_row.addWidget(self.brush_radius_input)
        self.new_brush_instance_button = QPushButton(QCoreApplication.translate('SegmentationDatasetPanel', 'Новая маска кистью'), content)
        self._ui_translations.bind(self.new_brush_instance_button, 'text', 'Новая маска кистью')
        self.new_brush_instance_button.clicked.connect(self._start_new_brush_instance)
        brush_row.addWidget(self.new_brush_instance_button, 1)
        layout.addLayout(brush_row)

        hint = QLabel(
            QCoreApplication.translate('SegmentationDatasetPanel', 'Полигон: ставьте точки и завершите двойным щелчком, Enter или щелчком по первой точке. Кисть изменяет выбранную маску; без выбора создаёт новую.'),
            content,
        )
        self._ui_translations.bind(hint, 'text', 'Полигон: ставьте точки и завершите двойным щелчком, Enter или щелчком по первой точке. Кисть изменяет выбранную маску; без выбора создаёт новую.')
        hint.setWordWrap(True)
        hint.setObjectName("learningSegmentationToolHint")
        layout.addWidget(hint)

        classes_header = QHBoxLayout()
        new_mask_class_label = QLabel(QCoreApplication.translate('SegmentationDatasetPanel', 'Класс новой маски:'), content)
        classes_header.addWidget(new_mask_class_label, 1)
        self._ui_translations.bind(new_mask_class_label, 'text', 'Класс новой маски:')
        self.add_class_button = QPushButton(QCoreApplication.translate('SegmentationDatasetPanel', 'Добавить класс…'), content)
        self._ui_translations.bind(self.add_class_button, 'text', 'Добавить класс…')
        self.add_class_button.clicked.connect(self.add_class_requested.emit)
        classes_header.addWidget(self.add_class_button)
        layout.addLayout(classes_header)
        self.classes_widget = QWidget(content)
        self.classes_layout = QGridLayout(self.classes_widget)
        self.classes_layout.setContentsMargins(0, 0, 0, 0)
        self.classes_layout.setSpacing(6)
        layout.addWidget(self.classes_widget)
        self.assign_selected_class_button = QPushButton(
            QCoreApplication.translate('SegmentationDatasetPanel', 'Назначить этот класс выбранной маске'),
            content,
        )
        self._ui_translations.bind(self.assign_selected_class_button, 'text', 'Назначить этот класс выбранной маске')
        self.assign_selected_class_button.clicked.connect(
            self._assign_class_to_selected
        )
        layout.addWidget(self.assign_selected_class_button)

        instances_header = QHBoxLayout()
        instances_title_label = QLabel(QCoreApplication.translate('SegmentationDatasetPanel', 'Маски на изображении'), content)
        instances_header.addWidget(instances_title_label, 1)
        self._ui_translations.bind(instances_title_label, 'text', 'Маски на изображении')
        self.delete_instance_button = QPushButton(QCoreApplication.translate('SegmentationDatasetPanel', 'Удалить'), content)
        self._ui_translations.bind(self.delete_instance_button, 'text', 'Удалить')
        self.delete_instance_button.clicked.connect(self._delete_selected_instance)
        instances_header.addWidget(self.delete_instance_button)
        layout.addLayout(instances_header)
        self.instance_list = QListWidget(content)
        self.instance_list.setObjectName("learningSegmentationInstanceList")
        self.instance_list.setAccessibleName(QCoreApplication.translate('SegmentationDatasetPanel', 'Список размеченных масок'))
        self._ui_translations.bind(self.instance_list, 'accessibleName', 'Список размеченных масок')
        self.instance_list.setMaximumHeight(150)
        self.instance_list.currentItemChanged.connect(self._on_instance_selected)
        layout.addWidget(self.instance_list)

        prompt_group = QGroupBox(
            QCoreApplication.translate(
                "SegmentationDatasetPanel",
                "ЭКСПЕРИМЕНТ · Маска по точкам и рамке",
            ),
            content,
        )
        self.prompt_group = prompt_group
        prompt_group.setObjectName("learningSegmentationPromptGroup")
        prompt_layout = QVBoxLayout(prompt_group)
        prompt_hint = QLabel(
            QCoreApplication.translate(
                "SegmentationDatasetPanel",
                "Отметьте объект зелёными точками, фон — красными; при "
                "необходимости обведите объект рамкой. MobileSAM создаст "
                "временную маску выбранного класса для проверки на Canvas.",
            ),
            prompt_group,
        )
        prompt_hint.setWordWrap(True)
        prompt_layout.addWidget(prompt_hint)
        self.prompt_model_label = QLabel(prompt_group)
        self.prompt_model_label.setObjectName("learningSegmentationPromptModelStatus")
        self.prompt_model_label.setWordWrap(True)
        prompt_layout.addWidget(self.prompt_model_label)
        prompt_source_label = QLabel(
            (
                QCoreApplication.translate('SegmentationDatasetPanel', '<a href="{documentation_url}">Описание MobileSAM</a> · <a href="{terms_url}">лицензия и источник</a>').format(documentation_url=MOBILE_SAM_ASSET.documentation_url, terms_url=MOBILE_SAM_ASSET.terms_url)
            ),
            prompt_group,
        )
        prompt_source_label.setOpenExternalLinks(True)
        self._ui_translations.retranslated.connect(
            lambda target=prompt_source_label: target.setText(QCoreApplication.translate('SegmentationDatasetPanel', '<a href="{documentation_url}">Описание MobileSAM</a> · <a href="{terms_url}">лицензия и источник</a>').format(documentation_url=MOBILE_SAM_ASSET.documentation_url, terms_url=MOBILE_SAM_ASSET.terms_url))
        )
        prompt_source_label.setWordWrap(True)
        prompt_layout.addWidget(prompt_source_label)
        self.prompt_state_label = QLabel(
            QCoreApplication.translate('SegmentationDatasetPanel', 'Подсказки не заданы.'),
            prompt_group,
        )
        self._ui_translations.bind(self.prompt_state_label, 'text', 'Подсказки не заданы.')
        self.prompt_state_label.setObjectName("learningSegmentationPromptState")
        self.prompt_state_label.setWordWrap(True)
        prompt_layout.addWidget(self.prompt_state_label)
        prompt_tool_grid = QGridLayout()
        self.prompt_positive_button = QPushButton(
            QCoreApplication.translate('SegmentationDatasetPanel', 'Объект + (F)'),
            prompt_group,
        )
        self._ui_translations.bind(self.prompt_positive_button, 'text', 'Объект + (F)')
        self.prompt_positive_button.setCheckable(True)
        self.prompt_positive_button.clicked.connect(
            lambda: self._canvas.set_tool(PROMPT_POSITIVE_TOOL)
        )
        prompt_tool_grid.addWidget(self.prompt_positive_button, 0, 0)
        self.prompt_negative_button = QPushButton(
            QCoreApplication.translate('SegmentationDatasetPanel', 'Фон − (N)'),
            prompt_group,
        )
        self._ui_translations.bind(self.prompt_negative_button, 'text', 'Фон − (N)')
        self.prompt_negative_button.setCheckable(True)
        self.prompt_negative_button.clicked.connect(
            lambda: self._canvas.set_tool(PROMPT_NEGATIVE_TOOL)
        )
        prompt_tool_grid.addWidget(self.prompt_negative_button, 0, 1)
        self.prompt_box_button = QPushButton(
            QCoreApplication.translate('SegmentationDatasetPanel', 'Рамка (R)'),
            prompt_group,
        )
        self._ui_translations.bind(self.prompt_box_button, 'text', 'Рамка (R)')
        self.prompt_box_button.setCheckable(True)
        self.prompt_box_button.clicked.connect(
            lambda: self._canvas.set_tool(PROMPT_BOX_TOOL)
        )
        prompt_tool_grid.addWidget(self.prompt_box_button, 1, 0)
        self.prompt_clear_button = QPushButton(
            QCoreApplication.translate('SegmentationDatasetPanel', 'Очистить подсказки'),
            prompt_group,
        )
        self._ui_translations.bind(self.prompt_clear_button, 'text', 'Очистить подсказки')
        self.prompt_clear_button.clicked.connect(self._canvas.clear_prompt)
        prompt_tool_grid.addWidget(self.prompt_clear_button, 1, 1)
        prompt_layout.addLayout(prompt_tool_grid)
        prompt_action_row = QHBoxLayout()
        self.prompt_model_install_button = QPushButton(
            QCoreApplication.translate('SegmentationDatasetPanel', 'Проверяем MobileSAM…'),
            prompt_group,
        )
        self._ui_translations.bind(self.prompt_model_install_button, 'text', 'Проверяем MobileSAM…')
        self.prompt_model_install_button.setObjectName(
            "learningSegmentationPromptModelInstall"
        )
        self.prompt_model_install_button.clicked.connect(
            self._apply_prompt_model_action
        )
        prompt_action_row.addWidget(self.prompt_model_install_button)
        self.prompt_run_button = QPushButton(
            QCoreApplication.translate('SegmentationDatasetPanel', 'Создать временную маску'),
            prompt_group,
        )
        self._ui_translations.bind(self.prompt_run_button, 'text', 'Создать временную маску')
        self.prompt_run_button.setObjectName("learningSegmentationPromptRun")
        self.prompt_run_button.clicked.connect(self.prompt_segmentation_requested.emit)
        prompt_action_row.addWidget(self.prompt_run_button, 1)
        prompt_layout.addLayout(prompt_action_row)
        layout.addWidget(prompt_group)

        propagation_group = QGroupBox(
            QCoreApplication.translate(
                "SegmentationDatasetPanel",
                "Распространение маски по кадрам",
            ),
            content,
        )
        self.propagation_group = propagation_group
        propagation_group.setObjectName("learningSegmentationPropagationGroup")
        propagation_layout = QVBoxLayout(propagation_group)
        propagation_hint = QLabel(
            QCoreApplication.translate(
                "SegmentationDatasetPanel",
                "Выберите готовую маску на текущем кадре. Screph перенесёт "
                "её по соседним кадрам импортированной Capture/Timeline-"
                "последовательности и сохранит только временные предложения "
                "для проверки на этом же Canvas.",
            ),
            propagation_group,
        )
        propagation_hint.setWordWrap(True)
        propagation_layout.addWidget(propagation_hint)
        self.mask_propagation_context_label = QLabel(
            QCoreApplication.translate('SegmentationDatasetPanel', 'Откройте кадр импортированной последовательности.'),
            propagation_group,
        )
        self._ui_translations.bind(self.mask_propagation_context_label, 'text', 'Откройте кадр импортированной последовательности.')
        self.mask_propagation_context_label.setObjectName(
            "learningSegmentationPropagationContext"
        )
        self.mask_propagation_context_label.setWordWrap(True)
        propagation_layout.addWidget(self.mask_propagation_context_label)
        propagation_options = QGridLayout()
        propagation_method_label = QLabel(QCoreApplication.translate('SegmentationDatasetPanel', 'Способ переноса:'), propagation_group)
        propagation_options.addWidget(
            propagation_method_label, 0, 0
        )
        self._ui_translations.bind(propagation_method_label, 'text', 'Способ переноса:')
        self.mask_propagation_provider_combo = QComboBox(propagation_group)
        self.mask_propagation_provider_combo.setObjectName(
            "learningSegmentationPropagationProvider"
        )
        self.mask_propagation_provider_combo.addItem(
            QCoreApplication.translate('SegmentationDatasetPanel', 'OpenCV · быстро, локально'),
            MASK_PROPAGATION_PROVIDER_REF,
        )
        self._ui_translations.bind(self.mask_propagation_provider_combo, 'itemText', 'OpenCV · быстро, локально', index=self.mask_propagation_provider_combo.count() - 1)
        self.mask_propagation_provider_combo.addItem(
            QCoreApplication.translate('SegmentationDatasetPanel', 'SAM 2.1 Tiny · точнее, эксперимент'),
            SAM2_MASK_PROPAGATION_PROVIDER_REF,
        )
        self._ui_translations.bind(self.mask_propagation_provider_combo, 'itemText', 'SAM 2.1 Tiny · точнее, эксперимент', index=self.mask_propagation_provider_combo.count() - 1)
        self.mask_propagation_provider_combo.currentIndexChanged.connect(
            self._on_mask_propagation_provider_changed
        )
        propagation_options.addWidget(self.mask_propagation_provider_combo, 0, 1)
        propagation_direction_label = QLabel(QCoreApplication.translate('SegmentationDatasetPanel', 'Направление:'), propagation_group)
        propagation_options.addWidget(propagation_direction_label, 1, 0)
        self._ui_translations.bind(propagation_direction_label, 'text', 'Направление:')
        self.mask_propagation_direction_combo = QComboBox(propagation_group)
        self.mask_propagation_direction_combo.setObjectName(
            "learningSegmentationPropagationDirection"
        )
        self.mask_propagation_direction_combo.addItem(QCoreApplication.translate('SegmentationDatasetPanel', 'Вперёд'), "next")
        self._ui_translations.bind(self.mask_propagation_direction_combo, 'itemText', 'Вперёд', index=self.mask_propagation_direction_combo.count() - 1)
        self.mask_propagation_direction_combo.addItem(QCoreApplication.translate('SegmentationDatasetPanel', 'Назад'), "previous")
        self._ui_translations.bind(self.mask_propagation_direction_combo, 'itemText', 'Назад', index=self.mask_propagation_direction_combo.count() - 1)
        self.mask_propagation_direction_combo.addItem(QCoreApplication.translate('SegmentationDatasetPanel', 'В обе стороны'), "both")
        self._ui_translations.bind(self.mask_propagation_direction_combo, 'itemText', 'В обе стороны', index=self.mask_propagation_direction_combo.count() - 1)
        propagation_options.addWidget(
            self.mask_propagation_direction_combo,
            1,
            1,
        )
        propagation_limit_label = QLabel(QCoreApplication.translate('SegmentationDatasetPanel', 'Кадров в каждую сторону:'), propagation_group)
        propagation_options.addWidget(
            propagation_limit_label,
            2,
            0,
        )
        self._ui_translations.bind(propagation_limit_label, 'text', 'Кадров в каждую сторону:')
        self.mask_propagation_limit_spin = QSpinBox(propagation_group)
        self.mask_propagation_limit_spin.setObjectName(
            "learningSegmentationPropagationLimit"
        )
        self.mask_propagation_limit_spin.setRange(1, 100)
        self.mask_propagation_limit_spin.setValue(10)
        propagation_options.addWidget(self.mask_propagation_limit_spin, 2, 1)
        self.mask_propagation_device_label = QLabel(
            QCoreApplication.translate('SegmentationDatasetPanel', 'Вычисление SAM 2:'), propagation_group
        )
        self._ui_translations.bind(self.mask_propagation_device_label, 'text', 'Вычисление SAM 2:')
        propagation_options.addWidget(self.mask_propagation_device_label, 3, 0)
        self.mask_propagation_device_combo = QComboBox(propagation_group)
        self.mask_propagation_device_combo.setObjectName(
            "learningSegmentationPropagationDevice"
        )
        self.mask_propagation_device_combo.addItem("CPU", "cpu")
        self.mask_propagation_device_combo.addItem("NVIDIA CUDA", "cuda")
        propagation_options.addWidget(self.mask_propagation_device_combo, 3, 1)
        propagation_layout.addLayout(propagation_options)
        self.mask_propagation_provider_label = QLabel(propagation_group)
        self.mask_propagation_provider_label.setObjectName(
            "learningSegmentationPropagationProviderStatus"
        )
        self.mask_propagation_provider_label.setWordWrap(True)
        propagation_layout.addWidget(self.mask_propagation_provider_label)
        self.mask_propagation_source_label = QLabel(propagation_group)
        self.mask_propagation_source_label.setOpenExternalLinks(True)
        self.mask_propagation_source_label.setWordWrap(True)
        propagation_layout.addWidget(self.mask_propagation_source_label)
        self.mask_propagation_model_install_button = QPushButton(
            QCoreApplication.translate('SegmentationDatasetPanel', 'Установить SAM 2.1 Tiny · 156 MB'),
            propagation_group,
        )
        self._ui_translations.bind(self.mask_propagation_model_install_button, 'text', 'Установить SAM 2.1 Tiny · 156 MB')
        self.mask_propagation_model_install_button.setObjectName(
            "learningSegmentationPropagationModelInstall"
        )
        self.mask_propagation_model_install_button.clicked.connect(
            self._apply_mask_propagation_model_action
        )
        propagation_layout.addWidget(self.mask_propagation_model_install_button)
        propagation_actions = QHBoxLayout()
        self.mask_propagation_cancel_button = QPushButton(
            QCoreApplication.translate('SegmentationDatasetPanel', 'Остановить'),
            propagation_group,
        )
        self._ui_translations.bind(self.mask_propagation_cancel_button, 'text', 'Остановить')
        self.mask_propagation_cancel_button.clicked.connect(
            self.mask_propagation_cancel_requested.emit
        )
        propagation_actions.addWidget(self.mask_propagation_cancel_button)
        self.mask_propagation_run_button = QPushButton(
            QCoreApplication.translate('SegmentationDatasetPanel', 'Создать временные маски'),
            propagation_group,
        )
        self._ui_translations.bind(self.mask_propagation_run_button, 'text', 'Создать временные маски')
        self.mask_propagation_run_button.setObjectName(
            "learningSegmentationPropagationRun"
        )
        self.mask_propagation_run_button.clicked.connect(
            self.mask_propagation_requested.emit
        )
        propagation_actions.addWidget(self.mask_propagation_run_button, 1)
        propagation_layout.addLayout(propagation_actions)
        layout.addWidget(propagation_group)

        proposal_group = QGroupBox(
            QCoreApplication.translate(
                "SegmentationDatasetPanel",
                "ЭКСПЕРИМЕНТ · Предложения модели",
            ),
            content,
        )
        self.proposal_group = proposal_group
        proposal_group.setObjectName("learningSegmentationProposalGroup")
        proposal_layout = QVBoxLayout(proposal_group)
        proposal_hint = QLabel(
            QCoreApplication.translate(
                "SegmentationDatasetPanel",
                "Модель показывает временные маски поверх разметки. Ни одна "
                "маска не станет обучающей разметкой без вашего решения.",
            ),
            proposal_group,
        )
        proposal_hint.setWordWrap(True)
        proposal_layout.addWidget(proposal_hint)
        self.proposal_model_label = QLabel(proposal_group)
        self.proposal_model_label.setWordWrap(True)
        proposal_layout.addWidget(self.proposal_model_label)
        self.proposal_queue_label = QLabel(
            QCoreApplication.translate('SegmentationDatasetPanel', 'Сохранённых предложений для проверки нет.'),
            proposal_group,
        )
        self._ui_translations.bind(self.proposal_queue_label, 'text', 'Сохранённых предложений для проверки нет.')
        self.proposal_queue_label.setWordWrap(True)
        proposal_layout.addWidget(self.proposal_queue_label)
        proposal_queue_row = QHBoxLayout()
        self.proposal_queue_combo = QComboBox(proposal_group)
        self.proposal_queue_combo.setObjectName("learningSegmentationProposalQueue")
        self.proposal_queue_combo.setAccessibleName(QCoreApplication.translate('SegmentationDatasetPanel', 'Сохранённая очередь предложений'))
        self._ui_translations.bind(self.proposal_queue_combo, 'accessibleName', 'Сохранённая очередь предложений')
        self.proposal_queue_combo.currentIndexChanged.connect(
            self._sync_proposal_actions
        )
        proposal_queue_row.addWidget(self.proposal_queue_combo, 1)
        self.proposal_queue_open_button = QPushButton(
            QCoreApplication.translate('SegmentationDatasetPanel', 'Открыть'),
            proposal_group,
        )
        self._ui_translations.bind(self.proposal_queue_open_button, 'text', 'Открыть')
        self.proposal_queue_open_button.clicked.connect(self._emit_proposal_queue_open)
        proposal_queue_row.addWidget(self.proposal_queue_open_button)
        proposal_layout.addLayout(proposal_queue_row)
        self.proposal_show_decided_checkbox = QCheckBox(
            QCoreApplication.translate('SegmentationDatasetPanel', 'Показывать принятые и отклонённые'),
            proposal_group,
        )
        self._ui_translations.bind(self.proposal_show_decided_checkbox, 'text', 'Показывать принятые и отклонённые')
        self.proposal_show_decided_checkbox.setAccessibleName(
            QCoreApplication.translate('SegmentationDatasetPanel', 'Показывать завершённые решения по предложениям')
        )
        self._ui_translations.bind(self.proposal_show_decided_checkbox, 'accessibleName', 'Показывать завершённые решения по предложениям')
        self.proposal_show_decided_checkbox.toggled.connect(
            self.proposal_history_visibility_changed.emit
        )
        proposal_layout.addWidget(self.proposal_show_decided_checkbox)
        proposal_scope_row = QHBoxLayout()
        proposal_scope_label = QLabel(QCoreApplication.translate('SegmentationDatasetPanel', 'Обработать:'), proposal_group)
        proposal_scope_row.addWidget(proposal_scope_label)
        self._ui_translations.bind(proposal_scope_label, 'text', 'Обработать:')
        self.proposal_scope_combo = QComboBox(proposal_group)
        self.proposal_scope_combo.setObjectName("learningSegmentationProposalScope")
        self.proposal_scope_combo.addItem(
            QCoreApplication.translate('SegmentationDatasetPanel', 'Текущее изображение'),
            "current_sample",
        )
        self._ui_translations.bind(self.proposal_scope_combo, 'itemText', 'Текущее изображение', index=self.proposal_scope_combo.count() - 1)
        self.proposal_scope_combo.addItem(
            QCoreApplication.translate('SegmentationDatasetPanel', 'Следующие неразмеченные (до 20)'),
            "next_unannotated",
        )
        self._ui_translations.bind(self.proposal_scope_combo, 'itemText', 'Следующие неразмеченные (до 20)', index=self.proposal_scope_combo.count() - 1)
        self.proposal_scope_combo.addItem(
            QCoreApplication.translate('SegmentationDatasetPanel', 'Все неразмеченные'),
            "all_unannotated",
        )
        self._ui_translations.bind(self.proposal_scope_combo, 'itemText', 'Все неразмеченные', index=self.proposal_scope_combo.count() - 1)
        self.proposal_scope_combo.addItem(
            QCoreApplication.translate('SegmentationDatasetPanel', 'Изображения текущего фильтра'),
            "current_filter",
        )
        self._ui_translations.bind(self.proposal_scope_combo, 'itemText', 'Изображения текущего фильтра', index=self.proposal_scope_combo.count() - 1)
        proposal_scope_row.addWidget(self.proposal_scope_combo, 1)
        self.proposal_cancel_button = QPushButton(QCoreApplication.translate('SegmentationDatasetPanel', 'Остановить'), proposal_group)
        self._ui_translations.bind(self.proposal_cancel_button, 'text', 'Остановить')
        self.proposal_cancel_button.clicked.connect(self.proposal_cancel_requested.emit)
        proposal_scope_row.addWidget(self.proposal_cancel_button)
        proposal_layout.addLayout(proposal_scope_row)
        proposal_threshold_row = QHBoxLayout()
        proposal_threshold_label = QLabel(QCoreApplication.translate('SegmentationDatasetPanel', 'Порог:'), proposal_group)
        proposal_threshold_row.addWidget(proposal_threshold_label)
        self._ui_translations.bind(proposal_threshold_label, 'text', 'Порог:')
        self.proposal_threshold_input = QDoubleSpinBox(proposal_group)
        self.proposal_threshold_input.setRange(0.05, 0.95)
        self.proposal_threshold_input.setSingleStep(0.05)
        self.proposal_threshold_input.setDecimals(2)
        self.proposal_threshold_input.setValue(0.5)
        self.proposal_threshold_input.valueChanged.connect(
            self._apply_proposal_threshold
        )
        proposal_threshold_row.addWidget(self.proposal_threshold_input)
        self.proposal_run_button = QPushButton(
            QCoreApplication.translate('SegmentationDatasetPanel', 'Создать предложения'),
            proposal_group,
        )
        self._ui_translations.bind(self.proposal_run_button, 'text', 'Создать предложения')
        self.proposal_run_button.clicked.connect(self.proposal_run_requested.emit)
        proposal_threshold_row.addWidget(self.proposal_run_button, 1)
        proposal_layout.addLayout(proposal_threshold_row)
        self.proposal_list = QListWidget(proposal_group)
        self.proposal_list.setObjectName("learningSegmentationProposalList")
        self.proposal_list.setAccessibleName(QCoreApplication.translate('SegmentationDatasetPanel', 'Список предложенных масок'))
        self._ui_translations.bind(self.proposal_list, 'accessibleName', 'Список предложенных масок')
        self.proposal_list.setMaximumHeight(140)
        self.proposal_list.itemChanged.connect(self._on_proposal_selection_changed)
        proposal_layout.addWidget(self.proposal_list)
        proposal_actions = QGridLayout()
        self.proposal_accept_button = QPushButton(
            QCoreApplication.translate('SegmentationDatasetPanel', 'Принять выбранные'),
            proposal_group,
        )
        self._ui_translations.bind(self.proposal_accept_button, 'text', 'Принять выбранные')
        self.proposal_accept_button.clicked.connect(self.proposal_accept_requested.emit)
        proposal_actions.addWidget(self.proposal_accept_button, 0, 0)
        self.proposal_reject_button = QPushButton(
            QCoreApplication.translate('SegmentationDatasetPanel', 'Отклонить выбранные'),
            proposal_group,
        )
        self._ui_translations.bind(self.proposal_reject_button, 'text', 'Отклонить выбранные')
        self.proposal_reject_button.clicked.connect(self.proposal_reject_requested.emit)
        proposal_actions.addWidget(self.proposal_reject_button, 0, 1)
        self.proposal_unsure_button = QPushButton(
            QCoreApplication.translate('SegmentationDatasetPanel', 'Не уверен'),
            proposal_group,
        )
        self._ui_translations.bind(self.proposal_unsure_button, 'text', 'Не уверен')
        self.proposal_unsure_button.clicked.connect(self.proposal_unsure_requested.emit)
        proposal_actions.addWidget(self.proposal_unsure_button, 1, 0, 1, 2)
        self.proposal_correction_button = QPushButton(
            QCoreApplication.translate('SegmentationDatasetPanel', 'Исправить завершённое решение…'),
            proposal_group,
        )
        self._ui_translations.bind(self.proposal_correction_button, 'text', 'Исправить завершённое решение…')
        self.proposal_correction_button.clicked.connect(
            self.proposal_correction_requested.emit
        )
        proposal_actions.addWidget(self.proposal_correction_button, 2, 0, 1, 2)
        proposal_layout.addLayout(proposal_actions)
        layout.addWidget(proposal_group)

        command_row = QHBoxLayout()
        self.empty_button = QPushButton(QCoreApplication.translate('SegmentationDatasetPanel', 'На изображении нет объектов'), content)
        self._ui_translations.bind(self.empty_button, 'text', 'На изображении нет объектов')
        self.empty_button.clicked.connect(self._mark_empty)
        command_row.addWidget(self.empty_button)
        self.undo_button = QPushButton(self.tr("Отменить"), content)
        self._ui_translations.bind_compact(self.undo_button, "Отменить", glyph='undo')
        self.undo_button.clicked.connect(self._undo)
        command_row.addWidget(self.undo_button)
        self.redo_button = QPushButton(self.tr("Повторить"), content)
        self._ui_translations.bind_compact(self.redo_button, "Повторить", glyph='redo')
        self.redo_button.clicked.connect(self._redo)
        command_row.addWidget(self.redo_button)
        command_row.addStretch(1)
        layout.addLayout(command_row)

        review_row = QGridLayout()
        self.exclude_button = QPushButton(QCoreApplication.translate('SegmentationDatasetPanel', 'Исключить из обучения'), content)
        self._ui_translations.bind(self.exclude_button, 'text', 'Исключить из обучения')
        self.exclude_button.clicked.connect(lambda: self._set_current_excluded(True))
        review_row.addWidget(self.exclude_button, 0, 0)
        self.include_button = QPushButton(QCoreApplication.translate('SegmentationDatasetPanel', 'Вернуть в обучение'), content)
        self._ui_translations.bind(self.include_button, 'text', 'Вернуть в обучение')
        self.include_button.clicked.connect(lambda: self._set_current_excluded(False))
        review_row.addWidget(self.include_button, 0, 1)
        self.needs_review_button = QPushButton(QCoreApplication.translate('SegmentationDatasetPanel', 'Нужна проверка'), content)
        self._ui_translations.bind(self.needs_review_button, 'text', 'Нужна проверка')
        self.needs_review_button.clicked.connect(
            lambda: self._set_review_state(SegmentationReviewState.NEEDS_REVIEW)
        )
        review_row.addWidget(self.needs_review_button, 1, 0)
        self.approve_button = QPushButton(QCoreApplication.translate('SegmentationDatasetPanel', 'Подтвердить разметку'), content)
        self._ui_translations.bind(self.approve_button, 'text', 'Подтвердить разметку')
        self.approve_button.clicked.connect(
            lambda: self._set_review_state(SegmentationReviewState.APPROVED)
        )
        review_row.addWidget(self.approve_button, 1, 1)
        self.unreviewed_button = QPushButton(QCoreApplication.translate('SegmentationDatasetPanel', 'Снять отметку проверки'), content)
        self._ui_translations.bind(self.unreviewed_button, 'text', 'Снять отметку проверки')
        self.unreviewed_button.clicked.connect(
            lambda: self._set_review_state(SegmentationReviewState.UNREVIEWED)
        )
        review_row.addWidget(self.unreviewed_button, 2, 0, 1, 2)
        layout.addLayout(review_row)

        self.status_label = QLabel(content)
        self.status_label.setWordWrap(True)
        self.status_label.setObjectName("learningSegmentationStatus")
        layout.addWidget(self.status_label)

        canvas.instances_changed.connect(self._on_instances_changed)
        canvas.selection_changed.connect(self._sync_instance_selection)
        canvas.tool_changed.connect(self._sync_tool)
        canvas.brush_radius_changed.connect(self.brush_radius_input.setValue)
        canvas.prompt_changed.connect(self._sync_prompt_state)
        canvas.undo_stack_changed.connect(self._bind_undo_stack)
        canvas.operation_failed.connect(self.operation_failed.emit)
        self._on_mask_propagation_provider_changed()
        self._sync_tool(canvas.tool)
        self._sync_prompt_state(canvas.prompt_state)
        self.set_prompt_model_status(
            "unknown",
            QCoreApplication.translate('SegmentationDatasetPanel', 'Проверяем локальную модель MobileSAM…'),
        )
        self.set_proposal_model(None)
        make_child_push_buttons_compact(self)
        self._sync_enabled_state()

        self._ui_translations.retranslated.connect(self._retranslate_dynamic_labels)

    def _retranslate_dynamic_labels(self) -> None:
        self.refresh_summary()
        self._sync_prompt_state(self._canvas.prompt_state)
        self.set_proposal_model(self._proposal_model_name)
        is_sam2 = self.mask_propagation_provider == SAM2_MASK_PROPAGATION_PROVIDER_REF
        if is_sam2:
            self.mask_propagation_source_label.setText(
                QCoreApplication.translate('SegmentationDatasetPanel', '<a href="{documentation_url}">Meta SAM 2.1</a> · <a href="{license_url}">Apache-2.0 и исходный код</a>').format(documentation_url=SAM2_DOCUMENTATION_URL, license_url=SAM2_LICENSE_URL)
            )
        else:
            self.mask_propagation_source_label.setText(
                QCoreApplication.translate('SegmentationDatasetPanel', '<a href="{documentation_url}">Алгоритм OpenCV Farneback</a> · <a href="{license_url}">Apache-2.0 и исходный код</a>').format(documentation_url=MASK_PROPAGATION_DOCUMENTATION_URL, license_url=MASK_PROPAGATION_LICENSE_URL)
            )

    def set_dataset_choices(
        self,
        choices: tuple[DatasetChoice, ...],
        *,
        current_path: str = "",
    ) -> None:
        self.dataset_combo.blockSignals(True)
        self.dataset_combo.clear()
        for choice in choices:
            label = QCoreApplication.translate('SegmentationDatasetPanel', '{name} · Сегментация').format(name=choice.name)
            if choice.is_correction:
                label = QCoreApplication.translate('SegmentationDatasetPanel', '{name} · Сегментация · исправление {count} ошибок').format(name=choice.name, count=choice.correction_sample_count)
            self.dataset_combo.addItem(label, choice.database_path)
            self.dataset_combo.setItemData(
                self.dataset_combo.count() - 1,
                choice.tooltip,
                Qt.ItemDataRole.ToolTipRole,
            )
        decorate_dataset_choices(
            self.dataset_combo,
            choices,
            current_path=current_path,
        )
        self.dataset_combo.blockSignals(False)

    def bind(
        self,
        store: SegmentationDraftStore | None,
        artifacts: ArtifactStore | None,
    ) -> None:
        if store is not self._store:
            self._current_class_id = ""
        self._store = store
        self._artifacts = artifacts
        self._connected_undo_stacks.clear()
        self.clear_proposals()
        self.set_proposal_queue(())
        self.set_proposal_model(None)
        self._mask_propagation_busy = False
        self.set_mask_propagation_context(
            False,
            QCoreApplication.translate(
                "LearningMessages",
                "Откройте кадр импортированной Capture/Timeline-последовательности.",
            ),
        )
        self.model.bind(store, artifacts)
        self._rebuild_class_buttons()
        self.instance_list.clear()
        self.refresh_summary()
        self._sync_enabled_state()

    @property
    def proposal_threshold(self) -> float:
        return float(self.proposal_threshold_input.value())

    @property
    def proposal_scope(self) -> str:
        return str(self.proposal_scope_combo.currentData() or "current_sample")

    @property
    def show_terminal_proposals(self) -> bool:
        return self.proposal_show_decided_checkbox.isChecked()

    @property
    def mask_propagation_direction(self) -> str:
        return str(self.mask_propagation_direction_combo.currentData() or "next")

    @property
    def mask_propagation_provider(self) -> str:
        return str(
            self.mask_propagation_provider_combo.currentData()
            or MASK_PROPAGATION_PROVIDER_REF
        )

    @property
    def mask_propagation_device(self) -> str:
        return str(self.mask_propagation_device_combo.currentData() or "cpu")

    @property
    def mask_propagation_limit(self) -> int:
        return int(self.mask_propagation_limit_spin.value())

    @property
    def sample_filter(self) -> str:
        return str(self.sample_filter_combo.currentData() or "all")

    def sample_filter_query(self) -> dict[str, object]:
        return {
            "all": {},
            "unannotated": {
                "disposition": SegmentationSceneDisposition.UNANNOTATED,
                "excluded": False,
            },
            "needs_review": {
                "review_state": SegmentationReviewState.NEEDS_REVIEW,
                "excluded": False,
            },
            "approved": {
                "review_state": SegmentationReviewState.APPROVED,
                "excluded": False,
            },
            "excluded": {"excluded": True},
        }[self.sample_filter]

    def ensure_sample_visible(self, sample_id: str) -> QModelIndex:
        index = self.model.ensure_sample_loaded(sample_id)
        if index.isValid() or self.sample_filter == "all":
            return index
        self.sample_filter_combo.setCurrentIndex(
            self.sample_filter_combo.findData("all")
        )
        return self.model.ensure_sample_loaded(sample_id)

    def _apply_sample_filter(self, _index: int = -1) -> None:
        self.model.set_sample_query(**self.sample_filter_query())

    def set_proposal_model(
        self,
        model_name: str | None,
        *,
        confidence_threshold: float | None = None,
    ) -> None:
        self._proposal_model_name = model_name
        self._proposal_model_available = bool(model_name)
        if model_name:
            self.proposal_model_label.setText(
                QCoreApplication.translate('SegmentationDatasetPanel', 'Активная модель: {model_name}. Результат требует проверки.').format(model_name=model_name)
            )
            if confidence_threshold is not None:
                self.proposal_threshold_input.setValue(
                    max(0.05, min(0.95, float(confidence_threshold)))
                )
        else:
            self.proposal_model_label.setText(
                QCoreApplication.translate('SegmentationDatasetPanel', 'Сначала обучите и продвиньте модель сегментации во вкладке обучения.')
            )
        self._sync_enabled_state()

    def set_prompt_model_status(self, status: str, message: str) -> None:
        self._prompt_model_status = str(status)
        self.prompt_model_label.setText(str(message))
        self._sync_enabled_state()

    def set_prompt_model_install_busy(self, busy: bool, message: str = "") -> None:
        self._prompt_model_install_busy = bool(busy)
        if message:
            self.prompt_model_label.setText(message)
        self._sync_enabled_state()

    def set_prompt_model_download_progress(
        self,
        received: int,
        total: int,
    ) -> None:
        total_bytes = max(1, int(total))
        percent = min(100, round(max(0, int(received)) * 100 / total_bytes))
        self.prompt_model_label.setText(
            QCoreApplication.translate('SegmentationDatasetPanel', 'Загружаем MobileSAM: {percent}% · {received_mb:.1f} из {total_mb:.1f} MB').format(percent=percent, received_mb=max(0, int(received)) / 1_000_000, total_mb=total_bytes / 1_000_000)
        )

    def set_prompt_inference_busy(self, busy: bool, message: str = "") -> None:
        self._prompt_inference_busy = bool(busy)
        if message:
            self.status_label.setText(message)
        self._sync_enabled_state()

    def set_mask_propagation_context(self, available: bool, message: str) -> None:
        self._mask_propagation_context_available = bool(available)
        self.mask_propagation_context_label.setText(str(message))
        self._sync_enabled_state()

    def set_mask_propagation_provider_status(
        self,
        status: str,
        message: str,
    ) -> None:
        self._mask_propagation_provider_status = str(status)
        self._mask_propagation_provider_available = status == "valid"
        self.mask_propagation_provider_label.setText(str(message))
        self._sync_enabled_state()

    def set_mask_propagation_model_install_busy(
        self,
        busy: bool,
        message: str = "",
    ) -> None:
        self._mask_propagation_model_install_busy = bool(busy)
        if message:
            self.mask_propagation_provider_label.setText(str(message))
        self._sync_enabled_state()

    def set_mask_propagation_model_download_progress(
        self,
        received: int,
        total: int,
    ) -> None:
        total_bytes = max(1, int(total))
        percent = min(100, round(max(0, int(received)) * 100 / total_bytes))
        self.mask_propagation_provider_label.setText(
            QCoreApplication.translate('SegmentationDatasetPanel', 'Загружаем SAM 2.1 Tiny: {percent}% · {received_mb:.1f} из {total_mb:.1f} MB').format(percent=percent, received_mb=max(0, int(received)) / 1_000_000, total_mb=total_bytes / 1_000_000)
        )

    def set_mask_propagation_busy(self, busy: bool, message: str = "") -> None:
        self._mask_propagation_busy = bool(busy)
        if message:
            self.mask_propagation_context_label.setText(str(message))
        self._sync_enabled_state()

    def set_mask_propagation_progress(
        self,
        processed: int,
        total: int,
        proposal_count: int,
        message: str = "",
    ) -> None:
        detail = (
            QCoreApplication.translate(
                "LearningMessages",
                "Перенос: обработано {processed} из {total} · временных масок "
                "{proposal_count}.",
            ).format(processed=processed, total=total, proposal_count=proposal_count)
        )
        if message:
            detail += f" {message}"
        self.mask_propagation_context_label.setText(detail)

    def set_proposal_busy(self, busy: bool, message: str = "") -> None:
        self._proposal_busy = bool(busy)
        if message:
            self.status_label.setText(message)
        self._sync_enabled_state()

    def set_proposal_progress(
        self,
        processed: int,
        total: int,
        proposal_count: int,
    ) -> None:
        self.status_label.setText(
            QCoreApplication.translate('SegmentationDatasetPanel', 'Предложения: обработано {processed} из {total} · новых масок {proposal_count}. Завершённые пакеты сохранены.').format(processed=processed, total=total, proposal_count=proposal_count)
        )

    def set_proposals(self, proposals: tuple[dict[str, object], ...]) -> None:
        self.proposal_list.blockSignals(True)
        self.proposal_list.clear()
        threshold = self.proposal_threshold
        for proposal in proposals:
            confidence = float(proposal["confidence"])
            existing_note = (
                QCoreApplication.translate("LearningMessages", " · уже в разметке") if bool(proposal.get("already_in_truth")) else ""
            )
            decision = str(proposal.get("decision") or "")
            decision_note = {
                "accept": QCoreApplication.translate("LearningMessages", " · принято"),
                "reject": QCoreApplication.translate("LearningMessages", " · отклонено"),
                "unsure": QCoreApplication.translate("LearningMessages", " · отложено"),
            }.get(decision, "")
            item = QListWidgetItem(
                f"{proposal['class_name']} · {confidence:.1%}"
                f"{existing_note}{decision_note}",
                self.proposal_list,
            )
            item.setData(Qt.ItemDataRole.UserRole, str(proposal["proposal_id"]))
            item.setFlags(
                item.flags()
                | Qt.ItemFlag.ItemIsUserCheckable
                | Qt.ItemFlag.ItemIsSelectable
            )
            item.setCheckState(
                Qt.CheckState.Checked
                if confidence >= threshold and not decision
                else Qt.CheckState.Unchecked
            )
            item.setData(Qt.ItemDataRole.UserRole + 1, confidence)
            item.setData(Qt.ItemDataRole.UserRole + 2, decision)
        self.proposal_list.blockSignals(False)
        self._sync_proposal_actions()
        self.proposal_selection_changed.emit()

    def clear_proposals(self, message: str = "") -> None:
        self.proposal_list.clear()
        if message:
            self.status_label.setText(message)
        self._sync_proposal_actions()

    def set_proposal_queue(
        self,
        entries: tuple[dict[str, object], ...],
        *,
        current_manifest_ref: str = "",
    ) -> None:
        self.proposal_queue_combo.blockSignals(True)
        self.proposal_queue_combo.clear()
        pending_total = 0
        terminal_total = 0
        for entry in entries:
            manifest_ref = str(entry["manifest_ref"])
            pending_count = int(entry["pending_count"])
            pending_total += pending_count
            terminal_total += int(entry.get("terminal_count", 0))
            self.proposal_queue_combo.addItem(
                str(entry["label"]),
                manifest_ref,
            )
        if current_manifest_ref:
            index = self.proposal_queue_combo.findData(current_manifest_ref)
            if index >= 0:
                self.proposal_queue_combo.setCurrentIndex(index)
        self.proposal_queue_combo.blockSignals(False)
        if entries:
            if self.show_terminal_proposals:
                self.proposal_queue_label.setText(
                    QCoreApplication.translate('SegmentationDatasetPanel', 'Наборы предложений: {count} · ожидают решения {pending_total} · завершено {terminal_total}.').format(count=len(entries), pending_total=pending_total, terminal_total=terminal_total)
                )
            else:
                self.proposal_queue_label.setText(
                    QCoreApplication.translate('SegmentationDatasetPanel', 'Очередь проверки: {count} изображений · {pending_total} масок.').format(count=len(entries), pending_total=pending_total)
                )
        else:
            self.proposal_queue_label.setText(
                QCoreApplication.translate('SegmentationDatasetPanel', 'Сохранённых предложений для проверки нет.')
            )
        self._sync_proposal_actions()

    def _emit_proposal_queue_open(self) -> None:
        manifest_ref = str(self.proposal_queue_combo.currentData() or "")
        if manifest_ref:
            self.proposal_queue_open_requested.emit(manifest_ref)

    def checked_proposal_ids(self) -> tuple[str, ...]:
        return tuple(
            str(self.proposal_list.item(index).data(Qt.ItemDataRole.UserRole))
            for index in range(self.proposal_list.count())
            if self.proposal_list.item(index).checkState() == Qt.CheckState.Checked
        )

    def _apply_proposal_threshold(self, threshold: float) -> None:
        self.proposal_list.blockSignals(True)
        for index in range(self.proposal_list.count()):
            item = self.proposal_list.item(index)
            confidence = float(item.data(Qt.ItemDataRole.UserRole + 1) or 0.0)
            item.setCheckState(
                Qt.CheckState.Checked
                if confidence >= float(threshold)
                and not str(item.data(Qt.ItemDataRole.UserRole + 2) or "")
                else Qt.CheckState.Unchecked
            )
        self.proposal_list.blockSignals(False)
        self._sync_proposal_actions()
        self.proposal_selection_changed.emit()

    def _on_proposal_selection_changed(self, _item: QListWidgetItem) -> None:
        self._sync_proposal_actions()
        self.proposal_selection_changed.emit()

    def _sync_proposal_actions(self) -> None:
        selected_items = tuple(
            self.proposal_list.item(index)
            for index in range(self.proposal_list.count())
            if self.proposal_list.item(index).checkState() == Qt.CheckState.Checked
        )
        decisions = {
            str(item.data(Qt.ItemDataRole.UserRole + 2) or "")
            for item in selected_items
        }
        has_selection = bool(selected_items)
        enabled = (
            self._store is not None
            and bool(self._canvas.current_sample_id)
            and not self._proposal_busy
            and not self._mask_propagation_busy
            and has_selection
        )
        enabled = enabled and getattr(self, "_mode_editable", True) and self._canvas.mutation_available()
        reviewable = enabled and decisions.issubset({"", "unsure"})
        correctable = enabled and decisions in ({"accept"}, {"reject"})
        self.proposal_accept_button.setEnabled(reviewable)
        self.proposal_reject_button.setEnabled(reviewable)
        self.proposal_unsure_button.setEnabled(enabled and decisions == {""})
        self.proposal_correction_button.setEnabled(correctable)
        self.proposal_queue_combo.setEnabled(
            self._store is not None
            and not self._proposal_busy
            and not self._mask_propagation_busy
        )
        self.proposal_show_decided_checkbox.setEnabled(
            self._store is not None
            and not self._proposal_busy
            and not self._mask_propagation_busy
        )
        self.proposal_queue_open_button.setEnabled(
            self._store is not None
            and not self._proposal_busy
            and not self._mask_propagation_busy
            and self.proposal_queue_combo.currentIndex() >= 0
        )

    def set_busy(self, busy: bool, message: str = "") -> None:
        self.setEnabled(not busy)
        if message:
            self.status_label.setText(message)

    def set_creation_guard(self, guard) -> None:
        self._creation_guard = guard

    def creation_available(self) -> bool:
        guard = getattr(self, "_creation_guard", None)
        return bool(guard()) if guard is not None else getattr(self, "_mode_editable", True)

    def set_mode_editable(self, editable: bool) -> None:
        self._mode_editable = bool(editable)
        self._sync_enabled_state()

    def _sync_mutation_controls(self) -> None:
        self.new_dataset_button.setEnabled(self.creation_available())
        if getattr(self, "_mode_editable", True) and self._canvas.mutation_available():
            return
        for widget in (
            self.import_files_button, self.import_folder_button,
            self.import_annotations_button, self.add_class_button,
            self.empty_button, self.exclude_button, self.include_button,
            self.needs_review_button, self.approve_button, self.unreviewed_button,
            self.assign_selected_class_button, self.undo_button, self.redo_button,
            self.polygon_button, self.brush_add_button, self.brush_erase_button,
            self.brush_radius_input, self.new_brush_instance_button,
            self.delete_instance_button, self.prompt_positive_button,
            self.prompt_negative_button, self.prompt_box_button, self.prompt_run_button,
            self.proposal_run_button, self.proposal_accept_button,
            self.proposal_reject_button, self.proposal_unsure_button,
            self.proposal_correction_button, self.mask_propagation_run_button,
        ):
            widget.setEnabled(False)

    def refresh_after_import(self) -> None:
        self.model.reload()
        self._rebuild_class_buttons()
        self.refresh_summary()
        self.dataset_changed.emit()

    def refresh_summary(self) -> None:
        self._feedback_display_revision = None
        if self._store is None:
            self.summary_label.setText(
                QCoreApplication.translate('SegmentationDatasetPanel', 'Создайте датасет сегментации — код и YAML не понадобятся.')
            )
            self._sync_mode_visibility()
            return
        summary = self._store.summary()
        self._feedback_display_revision = (self._store, summary.draft_id, summary.revision)
        batch_count = min(20, summary.unannotated_sample_count)
        self.proposal_scope_combo.setItemText(
            1,
            QCoreApplication.translate('SegmentationDatasetPanel', 'Следующие неразмеченные ({batch_count} из {unannotated_count})').format(batch_count=batch_count, unannotated_count=summary.unannotated_sample_count),
        )
        self.proposal_scope_combo.setItemText(
            2,
            QCoreApplication.translate('SegmentationDatasetPanel', 'Все неразмеченные ({unannotated_count})').format(unannotated_count=summary.unannotated_sample_count),
        )
        self.summary_label.setText(
            QCoreApplication.translate('SegmentationDatasetPanel', '{sample_count} изображений · {instance_count} масок · {unannotated_count} не размечено · {empty_count} без объектов · {approved_count} подтверждено').format(sample_count=summary.sample_count, instance_count=summary.instance_count, unannotated_count=summary.unannotated_sample_count, empty_count=summary.empty_sample_count, approved_count=summary.approved_sample_count)
        )
        self._sync_mode_visibility()

    def sample_opened(self, sample_id: str) -> None:
        if self._store is None:
            return
        self._refresh_instances(sample_id)
        self.model.refresh_samples((sample_id,))
        self.refresh_summary()
        self._sync_enabled_state()

    def select_next_unannotated(self) -> None:
        if self._store is None:
            return
        if self.sample_filter != "unannotated":
            self.sample_filter_combo.setCurrentIndex(
                self.sample_filter_combo.findData("unannotated")
            )
        current = self.model.sample_at(self.sample_view.currentIndex())
        after = current.ordinal if current is not None else -1
        candidates = tuple(
            item
            for item in self._store.list_samples(after_ordinal=after, limit=500)
            if not item.state.excluded and item.state.disposition.value == "unannotated"
        )
        if not candidates and after >= 0:
            candidates = tuple(
                item
                for item in self._store.list_samples(limit=500)
                if not item.state.excluded
                and item.state.disposition.value == "unannotated"
            )
        if not candidates:
            self.status_label.setText(QCoreApplication.translate('SegmentationDatasetPanel', 'Все активные изображения размечены.'))
            return
        index = self.model.ensure_sample_loaded(candidates[0].sample_id)
        if index.isValid():
            self.sample_view.setCurrentIndex(index)
            self.sample_view.scrollTo(index)
            self.sample_edit_requested.emit(candidates[0].sample_id)

    def _emit_dataset_selection(self, index: int) -> None:
        if index >= 0:
            self.dataset_selected.emit(str(self.dataset_combo.itemData(index) or ""))

    def _request_sample_preview(self, index: QModelIndex) -> None:
        sample = self.model.sample_at(index)
        if sample is not None:
            self.sample_preview_requested.emit(sample.sample_id)

    def _request_sample_edit(self) -> None:
        sample = self.model.sample_at(self.sample_view.currentIndex())
        if sample is not None:
            self.sample_edit_requested.emit(sample.sample_id)

    def _rebuild_class_buttons(self) -> None:
        while self.classes_layout.count():
            item = self.classes_layout.takeAt(0)
            widget = item.widget()
            if widget is not None:
                widget.deleteLater()
        for shortcut in self._class_shortcuts:
            shortcut.deleteLater()
        self._class_shortcuts.clear()
        classes = self._store.list_classes() if self._store is not None else ()
        for index, definition in enumerate(classes):
            shortcut_text = str(index + 1) if index < 9 else ""
            label = (
                f"{shortcut_text}  {definition.name}"
                if shortcut_text
                else definition.name
            )
            button = QPushButton(label, self.classes_widget)
            button.setCheckable(True)
            button.setObjectName("learningSegmentationClassButton")
            button.setStyleSheet(
                f"QPushButton {{ border-left: 5px solid {definition.color}; }}"
            )
            button.clicked.connect(
                lambda _checked=False, class_id=definition.class_id: (
                    self._choose_class(class_id)
                )
            )
            make_push_button_compact(button)
            self.classes_layout.addWidget(button, index // 2, index % 2)
            button.setProperty("class_id", definition.class_id)
            if shortcut_text:
                shortcut = QShortcut(QKeySequence(shortcut_text), self)
                shortcut.activated.connect(button.click)
                self._class_shortcuts.append(shortcut)
        self._sync_current_class(self._current_class_id)

    def _choose_class(self, class_id: str) -> None:
        self.set_current_class(class_id)
        self.class_selected.emit(class_id)

    def set_current_class(self, class_id: str) -> None:
        """Select an existing Canvas class without assigning an annotation."""

        normalized = str(class_id or "")
        if normalized:
            self._canvas.set_current_class(normalized)
        self._current_class_id = normalized
        self._sync_current_class(normalized)

    def _sync_current_class(self, class_id: str) -> None:
        for index in range(self.classes_layout.count()):
            widget = self.classes_layout.itemAt(index).widget()
            if isinstance(widget, QPushButton):
                widget.setChecked(widget.property("class_id") == class_id)

    def _sync_tool(self, tool: str) -> None:
        self.select_button.setChecked(tool == SELECT_TOOL)
        self.polygon_button.setChecked(tool == POLYGON_TOOL)
        self.brush_add_button.setChecked(tool == BRUSH_ADD_TOOL)
        self.brush_erase_button.setChecked(tool == BRUSH_ERASE_TOOL)
        self.prompt_positive_button.setChecked(tool == PROMPT_POSITIVE_TOOL)
        self.prompt_negative_button.setChecked(tool == PROMPT_NEGATIVE_TOOL)
        self.prompt_box_button.setChecked(tool == PROMPT_BOX_TOOL)

    def _sync_prompt_state(self, state: SegmentationPromptState) -> None:
        positive = sum(1 for _x, _y, label in state.points if label == 1)
        negative = len(state.points) - positive
        parts = []
        if positive:
            parts.append(QCoreApplication.translate('SegmentationDatasetPanel', 'объект: {count}').format(count=positive))
        if negative:
            parts.append(QCoreApplication.translate('SegmentationDatasetPanel', 'фон: {count}').format(count=negative))
        if state.box is not None:
            parts.append(QCoreApplication.translate('SegmentationDatasetPanel', 'рамка: 1'))
        self.prompt_state_label.setText(
            QCoreApplication.translate('SegmentationDatasetPanel', 'Подсказки · ') + " · ".join(parts) if parts else QCoreApplication.translate('SegmentationDatasetPanel', 'Подсказки не заданы.')
        )
        self._sync_enabled_state()

    def _apply_prompt_model_action(self) -> None:
        if self._prompt_model_install_busy:
            self.prompt_model_cancel_requested.emit()
        elif self._prompt_model_status in {"missing", "broken"}:
            self.prompt_model_install_requested.emit()

    def _apply_mask_propagation_model_action(self) -> None:
        if self._mask_propagation_model_install_busy:
            self.mask_propagation_model_cancel_requested.emit()
        elif self._mask_propagation_provider_status in {"missing", "broken"}:
            self.mask_propagation_model_install_requested.emit()
        elif self._mask_propagation_provider_status == "runtime":
            self.mask_propagation_runtime_requested.emit()

    def _on_mask_propagation_provider_changed(self, _index: int = -1) -> None:
        is_sam2 = self.mask_propagation_provider == SAM2_MASK_PROPAGATION_PROVIDER_REF
        self.mask_propagation_device_label.setVisible(is_sam2)
        self.mask_propagation_device_combo.setVisible(is_sam2)
        self.mask_propagation_model_install_button.setVisible(is_sam2)
        if is_sam2:
            self.mask_propagation_source_label.setText(
                QCoreApplication.translate('SegmentationDatasetPanel', '<a href="{documentation_url}">Meta SAM 2.1</a> · <a href="{license_url}">Apache-2.0 и исходный код</a>').format(documentation_url=SAM2_DOCUMENTATION_URL, license_url=SAM2_LICENSE_URL)
            )
        else:
            self.mask_propagation_source_label.setText(
                QCoreApplication.translate('SegmentationDatasetPanel', '<a href="{documentation_url}">Алгоритм OpenCV Farneback</a> · <a href="{license_url}">Apache-2.0 и исходный код</a>').format(documentation_url=MASK_PROPAGATION_DOCUMENTATION_URL, license_url=MASK_PROPAGATION_LICENSE_URL)
            )
        self.mask_propagation_provider_changed.emit(self.mask_propagation_provider)
        self._sync_enabled_state()

    def _start_new_brush_instance(self) -> None:
        self._canvas.select_instance("")
        self._canvas.set_tool(BRUSH_ADD_TOOL)

    def _refresh_instances(self, sample_id: str) -> None:
        self._feedback_annotation_rows = {}
        if self._store is None:
            return
        from .context_feedback.cache import annotation_data
        from feedback.learning_entity_policy import TASKS
        summary = self._store.summary()
        classes = {item.class_id: item.name for item in self._store.list_classes()}
        self._syncing_instance_selection = True
        self.instance_list.clear()
        for instance in self._store.list_instances(sample_id):
            item = QListWidgetItem(
                f"{classes.get(instance.class_id, instance.class_id)} · "
                f"{instance.mask.area} px"
            )
            item.setData(Qt.ItemDataRole.UserRole, instance.instance_id)
            try:
                self._feedback_annotation_rows[instance.instance_id] = annotation_data(summary.draft_id, summary.revision, instance, TASKS[2])
            except ValueError:
                pass
            self.instance_list.addItem(item)
        if self._store.revision != summary.revision:
            self._feedback_annotation_rows.clear()
        self._syncing_instance_selection = False
        self._sync_instance_selection(self._canvas.selected_instance_id)
        self._sync_history_buttons()

    def _on_instance_selected(
        self,
        current: QListWidgetItem | None,
        _previous: QListWidgetItem | None,
    ) -> None:
        if self._syncing_instance_selection:
            return
        instance_id = (
            str(current.data(Qt.ItemDataRole.UserRole) or "")
            if current is not None
            else ""
        )
        try:
            self._canvas.select_instance(instance_id)
        except Exception as error:
            self.operation_failed.emit(str(error))

    def _sync_instance_selection(self, instance_id: str) -> None:
        self._syncing_instance_selection = True
        target = None
        for index in range(self.instance_list.count()):
            item = self.instance_list.item(index)
            if str(item.data(Qt.ItemDataRole.UserRole) or "") == instance_id:
                target = item
                break
        self.instance_list.setCurrentItem(target)
        self._syncing_instance_selection = False
        selected = bool(instance_id)
        self.delete_instance_button.setEnabled(selected)
        self.assign_selected_class_button.setEnabled(selected)
        self._sync_mutation_controls()
        self._sync_enabled_state()

    def _delete_selected_instance(self) -> None:
        try:
            self._canvas.delete_selected()
        except Exception as error:
            self.operation_failed.emit(str(error))

    def _mark_empty(self) -> None:
        try:
            self._canvas.mark_current_empty()
        except Exception as error:
            self.operation_failed.emit(str(error))

    def _assign_class_to_selected(self) -> None:
        try:
            self._canvas.update_selected(
                class_id=self._canvas.current_class_id,
            )
        except Exception as error:
            self.operation_failed.emit(str(error))

    def _undo(self) -> None:
        stack = self._canvas.undo_stack
        if stack is not None:
            stack.undo()

    def _redo(self) -> None:
        stack = self._canvas.undo_stack
        if stack is not None:
            stack.redo()

    def _set_current_excluded(self, excluded: bool) -> None:
        try:
            self._canvas.set_current_excluded(excluded)
        except Exception as error:
            self.operation_failed.emit(str(error))

    def _set_review_state(self, state: SegmentationReviewState) -> None:
        try:
            self._canvas.set_current_review_state(state)
        except Exception as error:
            self.operation_failed.emit(str(error))

    def _bind_undo_stack(self, stack) -> None:
        identity = id(stack)
        if identity in self._connected_undo_stacks:
            self._sync_history_buttons()
            return
        self._connected_undo_stacks.add(identity)
        stack.canUndoChanged.connect(self._sync_history_buttons)
        stack.canRedoChanged.connect(self._sync_history_buttons)
        self._sync_history_buttons()

    @Slot(bool)
    def _sync_history_buttons(self, *_args) -> None:
        stack = self._canvas.undo_stack
        self.undo_button.setEnabled(bool(stack is not None and stack.canUndo()))
        self.redo_button.setEnabled(bool(stack is not None and stack.canRedo()))
        self._sync_mutation_controls()

    def _on_instances_changed(self, sample_id: str, _instances: object) -> None:
        if sample_id == self._canvas.current_sample_id:
            self._refresh_instances(sample_id)
        self.model.refresh_samples((sample_id,))
        self.refresh_summary()
        self.dataset_changed.emit()

    def _sync_enabled_state(self) -> None:
        enabled = self._store is not None
        for widget in (
            self.import_files_button,
            self.import_folder_button,
            self.import_annotations_button,
            self.export_annotations_button,
            self.sample_filter_combo,
            self.next_button,
            self.add_class_button,
            self.select_button,
            self.polygon_button,
            self.brush_add_button,
            self.brush_erase_button,
            self.brush_radius_input,
            self.new_brush_instance_button,
            self.prompt_positive_button,
            self.prompt_negative_button,
            self.prompt_box_button,
            self.sample_view,
            self.open_on_canvas_button,
        ):
            widget.setEnabled(enabled)
        has_sample = enabled and bool(self._canvas.current_sample_id)
        for widget in (
            self.empty_button,
            self.exclude_button,
            self.include_button,
            self.needs_review_button,
            self.approve_button,
            self.unreviewed_button,
        ):
            widget.setEnabled(has_sample)
        selected = enabled and bool(self._canvas.selected_instance_id)
        self.delete_instance_button.setEnabled(selected)
        self.assign_selected_class_button.setEnabled(selected)
        self._sync_mutation_controls()
        proposal_ready = (
            has_sample
            and self._proposal_model_available
            and not self._proposal_busy
            and not self._mask_propagation_busy
        )
        self.proposal_threshold_input.setEnabled(
            enabled
            and self._proposal_model_available
            and not self._proposal_busy
            and not self._mask_propagation_busy
        )
        self.proposal_scope_combo.setEnabled(
            enabled
            and self._proposal_model_available
            and not self._proposal_busy
            and not self._mask_propagation_busy
        )
        self.proposal_run_button.setEnabled(proposal_ready)
        self.proposal_cancel_button.setEnabled(self._proposal_busy)
        self.proposal_list.setEnabled(
            has_sample and not self._proposal_busy and not self._mask_propagation_busy
        )
        prompt_state = self._canvas.prompt_state
        prompt_busy = self._prompt_model_install_busy or self._prompt_inference_busy
        prompt_tools_enabled = has_sample and not self._prompt_inference_busy
        self.prompt_positive_button.setEnabled(prompt_tools_enabled)
        self.prompt_negative_button.setEnabled(prompt_tools_enabled)
        self.prompt_box_button.setEnabled(prompt_tools_enabled)
        self.prompt_clear_button.setEnabled(prompt_tools_enabled and prompt_state.ready)
        if self._prompt_model_install_busy:
            self.prompt_model_install_button.setText(QCoreApplication.translate('SegmentationDatasetPanel', 'Остановить загрузку'))
            self.prompt_model_install_button.setEnabled(True)
        elif self._prompt_model_status == "valid":
            self.prompt_model_install_button.setText(QCoreApplication.translate('SegmentationDatasetPanel', 'MobileSAM установлен'))
            self.prompt_model_install_button.setEnabled(False)
        elif self._prompt_model_status == "broken":
            self.prompt_model_install_button.setText(QCoreApplication.translate('SegmentationDatasetPanel', 'Переустановить · 40,7 MB'))
            self.prompt_model_install_button.setEnabled(
                enabled
                and not self._prompt_inference_busy
                and not self._mask_propagation_busy
            )
        else:
            self.prompt_model_install_button.setText(QCoreApplication.translate('SegmentationDatasetPanel', 'Установить · 40,7 MB'))
            self.prompt_model_install_button.setEnabled(
                enabled
                and self._prompt_model_status == "missing"
                and not self._prompt_inference_busy
                and not self._mask_propagation_busy
            )
        self.prompt_run_button.setEnabled(
            has_sample
            and bool(self._canvas.current_class_id)
            and prompt_state.ready
            and self._prompt_model_status == "valid"
            and not prompt_busy
            and not self._proposal_busy
            and not self._mask_propagation_busy
        )
        self.prompt_run_button.setText(
            QCoreApplication.translate('SegmentationDatasetPanel', 'MobileSAM создаёт маску…')
            if self._prompt_inference_busy
            else QCoreApplication.translate('SegmentationDatasetPanel', 'Создать временную маску')
        )
        propagation_ready = (
            has_sample
            and selected
            and self._mask_propagation_context_available
            and self._mask_propagation_provider_available
            and not self._mask_propagation_busy
            and not self._mask_propagation_model_install_busy
            and not self._proposal_busy
            and not prompt_busy
        )
        self.mask_propagation_provider_combo.setEnabled(
            enabled
            and not self._mask_propagation_busy
            and not self._mask_propagation_model_install_busy
        )
        self.mask_propagation_direction_combo.setEnabled(propagation_ready)
        self.mask_propagation_limit_spin.setEnabled(propagation_ready)
        self.mask_propagation_device_combo.setEnabled(propagation_ready)
        is_sam2 = self.mask_propagation_provider == SAM2_MASK_PROPAGATION_PROVIDER_REF
        if self._mask_propagation_model_install_busy:
            self.mask_propagation_model_install_button.setText(QCoreApplication.translate('SegmentationDatasetPanel', 'Остановить загрузку'))
            self.mask_propagation_model_install_button.setEnabled(True)
        elif self._mask_propagation_provider_status == "valid":
            self.mask_propagation_model_install_button.setText(
                QCoreApplication.translate('SegmentationDatasetPanel', 'SAM 2.1 Tiny установлен')
            )
            self.mask_propagation_model_install_button.setEnabled(False)
        elif self._mask_propagation_provider_status == "broken":
            self.mask_propagation_model_install_button.setText(
                QCoreApplication.translate('SegmentationDatasetPanel', 'Переустановить · 156 MB')
            )
            self.mask_propagation_model_install_button.setEnabled(
                enabled and is_sam2 and not self._mask_propagation_busy
            )
        elif self._mask_propagation_provider_status == "runtime":
            self.mask_propagation_model_install_button.setText(QCoreApplication.translate('SegmentationDatasetPanel', 'Открыть ML-компоненты'))
            self.mask_propagation_model_install_button.setEnabled(
                enabled and is_sam2 and not self._mask_propagation_busy
            )
        else:
            self.mask_propagation_model_install_button.setText(QCoreApplication.translate('SegmentationDatasetPanel', 'Установить · 156 MB'))
            self.mask_propagation_model_install_button.setEnabled(
                enabled
                and is_sam2
                and self._mask_propagation_provider_status == "missing"
                and not self._mask_propagation_busy
            )
        self.mask_propagation_run_button.setEnabled(propagation_ready)
        self.mask_propagation_run_button.setText(
            QCoreApplication.translate('SegmentationDatasetPanel', 'Переносим маску…')
            if self._mask_propagation_busy
            else QCoreApplication.translate('SegmentationDatasetPanel', 'Создать временные маски')
        )
        self.mask_propagation_cancel_button.setEnabled(self._mask_propagation_busy)
        self._sync_proposal_actions()
        self._sync_history_buttons()
        self._sync_mode_visibility()
        self._sync_mutation_controls()

    @property
    def display_mode(self) -> LearningDisplayMode:
        return self._display_mode

    def set_display_mode(self, mode: LearningDisplayMode | str) -> None:
        self._display_mode = learning_display_mode(mode)
        self._sync_mode_visibility()

    def _sync_mode_visibility(self) -> None:
        simple = self._display_mode is LearningDisplayMode.SIMPLE
        self.model.set_compact_labels(simple)
        for widget in (
            self.new_dataset_button,
            self.import_files_button,
            self.import_folder_button,
            self.import_annotations_button,
            self.export_annotations_button,
            self.sample_filter_label,
            self.sample_filter_combo,
            self.prompt_group,
            self.propagation_group,
            self.proposal_group,
            self.needs_review_button,
            self.unreviewed_button,
        ):
            widget.setVisible(not simple)
        summary = self._store.summary() if self._store is not None else None
        self.next_button.setVisible(
            not simple
            or bool(summary is not None and summary.unannotated_sample_count)
        )
        current = self.model.sample_at(self.sample_view.currentIndex())
        excluded = bool(current is not None and current.state.excluded)
        approved = bool(
            current is not None
            and current.state.review_state is SegmentationReviewState.APPROVED
        )
        if simple:
            self.exclude_button.setVisible(current is not None and not excluded)
            self.include_button.setVisible(current is not None and excluded)
            self.approve_button.setVisible(current is not None and not approved)
        else:
            self.exclude_button.show()
            self.include_button.show()
            self.approve_button.show()


__all__ = ["SegmentationDatasetPanel"]
