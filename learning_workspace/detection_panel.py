"""Beginner-facing controls for object detection annotation."""

from __future__ import annotations

from ui_common.compact_icons import set_compact_icon

from PySide6.QtCore import QCoreApplication, Qt, Signal, Slot
from PySide6.QtGui import QKeySequence, QShortcut
from PySide6.QtWidgets import (
    QAbstractItemView,
    QComboBox,
    QDoubleSpinBox,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QListView,
    QListWidget,
    QListWidgetItem,
    QPushButton,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)

from learning_data import DetectionDraftStore, DetectionReviewState
from project_core import ArtifactStore
from visual_authoring import GeometryBounds

from .sample_grid_view import SampleGridView
from .dataset_choice import DatasetChoice
from .dataset_selection_ui import decorate_dataset_choices
from .detection_canvas import (
    RECTANGLE_TOOL,
    SELECT_TOOL,
    DetectionCanvasController,
)
from .display_mode import LearningDisplayMode, learning_display_mode
from .sample_model import (
    DATASET_SAMPLE_VIEW_MAX_HEIGHT,
    THUMBNAIL_CELL_SIZE,
    THUMBNAIL_SIZE,
    ImageSampleListModel,
    detection_sample_status,
)
from .ui_sizing import make_child_push_buttons_compact, make_push_button_compact


class DetectionDatasetPanel(QWidget):
    create_dataset_requested = Signal()
    dataset_selected = Signal(str)
    import_files_requested = Signal()
    import_folder_requested = Signal()
    annotation_import_requested = Signal()
    annotation_export_requested = Signal()
    add_class_requested = Signal()
    class_selected = Signal(str)
    sample_preview_requested = Signal(str)
    sample_edit_requested = Signal(str)
    operation_failed = Signal(str)
    dataset_changed = Signal()

    def __init__(
        self,
        canvas: DetectionCanvasController,
        *,
        parent=None,
    ) -> None:
        super().__init__(parent)
        from .ui_translations import UiTranslations
        self._ui_translations = UiTranslations(self, 'DetectionDatasetPanel')
        self.setObjectName("learningDetectionDatasetPanel")
        self.setMinimumWidth(340)
        self.setSizePolicy(
            QSizePolicy.Policy.MinimumExpanding,
            QSizePolicy.Policy.Expanding,
        )
        self._canvas = canvas
        self._store: DetectionDraftStore | None = None
        self._artifacts: ArtifactStore | None = None
        self._display_mode = LearningDisplayMode.SIMPLE
        self._class_shortcuts: list[QShortcut] = []
        self._connected_undo_stacks: set[int] = set()
        self._syncing_object_selection = False
        self._current_class_id = ""

        layout = QVBoxLayout(self)
        layout.setContentsMargins(10, 10, 10, 10)
        layout.setSpacing(8)

        title = QLabel(
            QCoreApplication.translate(
                "DetectionDatasetPanel",
                "Разметка объектов на изображениях",
            ),
            self,
        )
        self._ui_translations.bind(title, 'text', 'Разметка объектов на изображениях')
        title.setObjectName("learningDetectionTitle")
        title.setSizePolicy(
            QSizePolicy.Policy.Preferred,
            QSizePolicy.Policy.Maximum,
        )
        layout.addWidget(title)

        dataset_row = QHBoxLayout()
        self.dataset_combo = QComboBox(self)
        self.dataset_combo.setObjectName("learningDetectionDatasetCombo")
        self.dataset_combo.setAccessibleName(
            QCoreApplication.translate("DetectionDatasetPanel", "Текущий датасет")
        )
        self._ui_translations.bind(self.dataset_combo, 'accessibleName', 'Текущий датасет')
        self.dataset_combo.currentIndexChanged.connect(self._emit_dataset_selection)
        dataset_row.addWidget(self.dataset_combo, 1)
        self.new_dataset_button = QPushButton(
            QCoreApplication.translate("DetectionDatasetPanel", "Новый"),
            self,
        )
        self._ui_translations.bind(self.new_dataset_button, 'text', 'Новый')
        self.new_dataset_button.setMaximumHeight(self.dataset_combo.sizeHint().height())
        self.new_dataset_button.clicked.connect(self.create_dataset_requested.emit)
        dataset_row.addWidget(self.new_dataset_button)
        # The theme caps combo width; keep the list and "New" at the start.
        dataset_row.addStretch(0)
        layout.addLayout(dataset_row)

        self.summary_label = QLabel(self)
        self.summary_label.setWordWrap(True)
        self.summary_label.setObjectName("learningDetectionSummary")
        self.summary_label.setSizePolicy(
            QSizePolicy.Policy.Preferred,
            QSizePolicy.Policy.Maximum,
        )
        layout.addWidget(self.summary_label)

        import_row = QGridLayout()
        self.import_files_button = QPushButton(
            QCoreApplication.translate(
                "DetectionDatasetPanel", "Добавить изображения…"
            ),
            self,
        )
        self._ui_translations.bind(self.import_files_button, 'text', 'Добавить изображения…')
        self.import_files_button.clicked.connect(self.import_files_requested.emit)
        import_row.addWidget(self.import_files_button, 0, 0)
        self.import_folder_button = QPushButton(
            QCoreApplication.translate("DetectionDatasetPanel", "Импортировать папку…"),
            self,
        )
        self._ui_translations.bind(self.import_folder_button, 'text', 'Импортировать папку…')
        self.import_folder_button.clicked.connect(self.import_folder_requested.emit)
        import_row.addWidget(self.import_folder_button, 0, 1)
        self.next_button = QPushButton(
            QCoreApplication.translate(
                "DetectionDatasetPanel", "Следующее неразмеченное"
            ),
            self,
        )
        self._ui_translations.bind(self.next_button, 'text', 'Следующее неразмеченное')
        self.next_button.clicked.connect(self.select_next_unannotated)
        import_row.addWidget(self.next_button, 1, 0)
        import_row.setColumnStretch(2, 1)
        layout.addLayout(import_row)

        annotation_exchange_row = QHBoxLayout()
        self.import_annotations_button = QPushButton(
            QCoreApplication.translate(
                "DetectionDatasetPanel",
                "Импорт разметки…",
            ),
            self,
        )
        self._ui_translations.bind(self.import_annotations_button, 'text', 'Импорт разметки…')
        self.import_annotations_button.clicked.connect(
            self.annotation_import_requested.emit
        )
        annotation_exchange_row.addWidget(self.import_annotations_button)
        self.export_annotations_button = QPushButton(
            QCoreApplication.translate(
                "DetectionDatasetPanel",
                "Экспорт датасета…",
            ),
            self,
        )
        self._ui_translations.bind(self.export_annotations_button, 'text', 'Экспорт датасета…')
        self.export_annotations_button.clicked.connect(
            self.annotation_export_requested.emit
        )
        annotation_exchange_row.addWidget(self.export_annotations_button)
        layout.addLayout(annotation_exchange_row)

        self.model = ImageSampleListModel(
            status_text=detection_sample_status,
            parent=self,
        )
        self.sample_view = SampleGridView(self)
        self.sample_view.setObjectName("learningDetectionSampleGrid")
        self.sample_view.set_placeholder_text(
            QCoreApplication.translate("DetectionDatasetPanel", "Миниатюры изображений датасета появятся здесь")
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
        self.sample_view.doubleClicked.connect(self._request_sample_preview)
        layout.addWidget(self.sample_view, 1)
        self.open_on_canvas_button = QPushButton(
            QCoreApplication.translate(
                "DetectionDatasetPanel",
                "Открыть выбранное на Canvas",
            ),
            self,
        )
        self._ui_translations.bind(self.open_on_canvas_button, 'text', 'Открыть выбранное на Canvas')
        self.open_on_canvas_button.setObjectName("learningDetectionOpenOnCanvas")
        self.open_on_canvas_button.clicked.connect(self._request_sample_edit)
        layout.addWidget(self.open_on_canvas_button)

        tool_row = QHBoxLayout()
        self.tool_label = QLabel(QCoreApplication.translate("DetectionDatasetPanel", "Инструмент:"), self)
        self._ui_translations.bind(self.tool_label, 'text', 'Инструмент:')
        tool_row.addWidget(self.tool_label)
        self.select_button = QPushButton(QCoreApplication.translate("DetectionDatasetPanel", "Выбор (V)"), self)
        set_compact_icon(self.select_button, QCoreApplication.translate("DetectionDatasetPanel", "Выбор (V)"), glyph='cursor')
        self._ui_translations.bind_compact(self.select_button, 'Выбор (V)', glyph='cursor')
        self.select_button.setCheckable(True)
        self.select_button.clicked.connect(lambda: self._canvas.set_tool(SELECT_TOOL))
        tool_row.addWidget(self.select_button)
        self.rectangle_button = QPushButton(QCoreApplication.translate("DetectionDatasetPanel", "Рамка (R)"), self)
        set_compact_icon(self.rectangle_button, QCoreApplication.translate("DetectionDatasetPanel", "Рамка (R)"), glyph='rectangle')
        self._ui_translations.bind_compact(self.rectangle_button, 'Рамка (R)', glyph='rectangle')
        self.rectangle_button.setCheckable(True)
        self.rectangle_button.clicked.connect(
            lambda: self._canvas.set_tool(RECTANGLE_TOOL)
        )
        tool_row.addWidget(self.rectangle_button)
        tool_row.addStretch(1)
        layout.addLayout(tool_row)

        classes_header = QHBoxLayout()
        self.class_label = QLabel(QCoreApplication.translate("DetectionDatasetPanel", "Класс новой рамки:"), self)
        self._ui_translations.bind(self.class_label, 'text', 'Класс новой рамки:')
        classes_header.addWidget(self.class_label, 1)
        self.add_class_button = QPushButton(QCoreApplication.translate("DetectionDatasetPanel", "Добавить класс…"), self)
        set_compact_icon(self.add_class_button, QCoreApplication.translate("DetectionDatasetPanel", "Добавить класс…"), glyph='add')
        self._ui_translations.bind_compact(self.add_class_button, 'Добавить класс…', glyph='add')
        self.add_class_button.clicked.connect(self.add_class_requested.emit)
        classes_header.addWidget(self.add_class_button)
        layout.addLayout(classes_header)
        self.classes_widget = QWidget(self)
        self.classes_layout = QGridLayout(self.classes_widget)
        self.classes_layout.setContentsMargins(0, 0, 0, 0)
        self.classes_layout.setSpacing(6)
        self.classes_widget.setSizePolicy(
            QSizePolicy.Policy.Preferred,
            QSizePolicy.Policy.Maximum,
        )
        layout.addWidget(self.classes_widget)
        self.assign_selected_class_button = QPushButton(
            QCoreApplication.translate("DetectionDatasetPanel", "Назначить этот класс выбранному объекту"),
            self,
        )
        self._ui_translations.bind(self.assign_selected_class_button, 'text', 'Назначить этот класс выбранному объекту')
        self.assign_selected_class_button.clicked.connect(
            self._assign_class_to_selected
        )
        layout.addWidget(self.assign_selected_class_button)

        objects_header = QHBoxLayout()
        self.objects_label = QLabel(QCoreApplication.translate("DetectionDatasetPanel", "Объекты на изображении"), self)
        self._ui_translations.bind(self.objects_label, 'text', 'Объекты на изображении')
        objects_header.addWidget(self.objects_label, 1)
        self.delete_object_button = QPushButton(QCoreApplication.translate("DetectionDatasetPanel", "Удалить"), self)
        self._ui_translations.bind(self.delete_object_button, 'text', 'Удалить')
        self.delete_object_button.clicked.connect(self._delete_selected_object)
        objects_header.addWidget(self.delete_object_button)
        layout.addLayout(objects_header)
        self.object_list = QListWidget(self)
        self.object_list.setObjectName("learningDetectionObjectList")
        self.object_list.setAccessibleName(QCoreApplication.translate('DetectionDatasetPanel', 'Список размеченных объектов'))
        self._ui_translations.bind(self.object_list, 'accessibleName', 'Список размеченных объектов')
        self.object_list.setMaximumHeight(150)
        self.object_list.currentItemChanged.connect(self._on_object_selected)
        layout.addWidget(self.object_list)

        properties_widget = QWidget(self)
        properties_widget.setObjectName("learningDetectionGeometryEditor")
        self.geometry_editor = properties_widget
        properties_widget.setSizePolicy(
            QSizePolicy.Policy.Preferred,
            QSizePolicy.Policy.Maximum,
        )
        properties = QGridLayout(properties_widget)
        properties.setContentsMargins(0, 0, 0, 0)
        self.geometry_inputs: dict[str, QDoubleSpinBox] = {}
        for column, (field, label) in enumerate(
            (("x", "X"), ("y", "Y"),
             ("w", QCoreApplication.translate('DetectionDatasetPanel', 'Ширина')),
             ("h", QCoreApplication.translate('DetectionDatasetPanel', 'Высота')))
        ):
            geometry_label = QLabel(label, properties_widget)
            properties.addWidget(geometry_label, 0, column)
            if field in {'w', 'h'}:
                self._ui_translations.bind(geometry_label, 'text', {'w': 'Ширина', 'h': 'Высота'}[field])
            editor = QDoubleSpinBox(properties_widget)
            editor.setRange(
                0.1 if field in {"w", "h"} else 0.0,
                10_000_000.0,
            )
            editor.setDecimals(1)
            editor.setKeyboardTracking(False)
            editor.setAccessibleName(QCoreApplication.translate('DetectionDatasetPanel', '{label} рамки').format(label=label))
            self._ui_translations.retranslated.connect(
                lambda target=editor, label_widget=geometry_label:
                target.setAccessibleName(QCoreApplication.translate('DetectionDatasetPanel', '{label} рамки').format(label=label_widget.text()))
            )
            properties.addWidget(editor, 1, column)
            self.geometry_inputs[field] = editor
        self.apply_geometry_button = QPushButton(
            QCoreApplication.translate("DetectionDatasetPanel", "Применить размеры"),
            properties_widget,
        )
        self._ui_translations.bind(self.apply_geometry_button, 'text', 'Применить размеры')
        self.apply_geometry_button.clicked.connect(self._apply_geometry)
        properties.addWidget(self.apply_geometry_button, 2, 0, 1, 4)
        layout.addWidget(properties_widget)

        command_row = QHBoxLayout()
        self.empty_button = QPushButton(QCoreApplication.translate("DetectionDatasetPanel", "На изображении нет объектов"), self)
        self._ui_translations.bind(self.empty_button, 'text', 'На изображении нет объектов')
        self.empty_button.clicked.connect(self._mark_empty)
        command_row.addWidget(self.empty_button)
        self.undo_button = QPushButton(QCoreApplication.translate("DetectionDatasetPanel", "Отменить"), self)
        set_compact_icon(self.undo_button, QCoreApplication.translate("DetectionDatasetPanel", "Отменить"), glyph='undo')
        self._ui_translations.bind_compact(self.undo_button, 'Отменить', glyph='undo')
        self.undo_button.clicked.connect(self._undo)
        command_row.addWidget(self.undo_button)
        self.redo_button = QPushButton(QCoreApplication.translate("DetectionDatasetPanel", "Повторить"), self)
        set_compact_icon(self.redo_button, QCoreApplication.translate("DetectionDatasetPanel", "Повторить"), glyph='redo')
        self._ui_translations.bind_compact(self.redo_button, 'Повторить', glyph='redo')
        self.redo_button.clicked.connect(self._redo)
        command_row.addWidget(self.redo_button)
        command_row.addStretch(1)
        layout.addLayout(command_row)

        review_row = QGridLayout()
        self.exclude_button = QPushButton(QCoreApplication.translate("DetectionDatasetPanel", "Исключить из обучения"), self)
        self._ui_translations.bind(self.exclude_button, 'text', 'Исключить из обучения')
        self.exclude_button.clicked.connect(lambda: self._set_current_excluded(True))
        review_row.addWidget(self.exclude_button, 0, 0)
        self.include_button = QPushButton(QCoreApplication.translate("DetectionDatasetPanel", "Вернуть в обучение"), self)
        self._ui_translations.bind(self.include_button, 'text', 'Вернуть в обучение')
        self.include_button.clicked.connect(lambda: self._set_current_excluded(False))
        review_row.addWidget(self.include_button, 0, 1)
        self.needs_review_button = QPushButton(QCoreApplication.translate("DetectionDatasetPanel", "Нужна проверка"), self)
        self._ui_translations.bind(self.needs_review_button, 'text', 'Нужна проверка')
        self.needs_review_button.clicked.connect(
            lambda: self._set_review_state(DetectionReviewState.NEEDS_REVIEW)
        )
        review_row.addWidget(self.needs_review_button, 1, 0)
        self.approve_button = QPushButton(QCoreApplication.translate("DetectionDatasetPanel", "Подтвердить разметку"), self)
        self._ui_translations.bind(self.approve_button, 'text', 'Подтвердить разметку')
        self.approve_button.clicked.connect(
            lambda: self._set_review_state(DetectionReviewState.APPROVED)
        )
        review_row.addWidget(self.approve_button, 1, 1)
        self.unreviewed_button = QPushButton(QCoreApplication.translate("DetectionDatasetPanel", "Снять отметку проверки"), self)
        self._ui_translations.bind(self.unreviewed_button, 'text', 'Снять отметку проверки')
        self.unreviewed_button.clicked.connect(
            lambda: self._set_review_state(DetectionReviewState.UNREVIEWED)
        )
        review_row.addWidget(self.unreviewed_button, 2, 0, 1, 2)
        layout.addLayout(review_row)

        self.status_label = QLabel(self)
        self.status_label.setWordWrap(True)
        self.status_label.setObjectName("learningDetectionStatus")
        self.status_label.setSizePolicy(
            QSizePolicy.Policy.Preferred,
            QSizePolicy.Policy.Maximum,
        )
        layout.addWidget(self.status_label)
        layout.addStretch(1)

        canvas.objects_changed.connect(self._on_objects_changed)
        canvas.selection_changed.connect(self._sync_object_selection)
        canvas.tool_changed.connect(self._sync_tool)
        canvas.undo_stack_changed.connect(self._bind_undo_stack)
        canvas.operation_failed.connect(self.operation_failed.emit)
        make_child_push_buttons_compact(self)
        self._sync_tool(canvas.tool)
        self._sync_enabled_state()
        self._ui_translations.retranslated.connect(self.refresh_summary)

    def set_dataset_choices(
        self,
        choices: tuple[DatasetChoice, ...],
        *,
        current_path: str = "",
    ) -> None:
        self.dataset_combo.blockSignals(True)
        self.dataset_combo.clear()
        for choice in choices:
            task_label = (
                QCoreApplication.translate("DetectionDatasetPanel", "Объекты") if "detection" in choice.task_ref
                else QCoreApplication.translate("DetectionDatasetPanel", "Классы")
            )
            label = f"{choice.name} · {task_label}"
            if choice.is_correction:
                label = QCoreApplication.translate('DetectionDatasetPanel', '{name} · {task} · исправление {count} ошибок').format(name=choice.name, task=task_label, count=choice.correction_sample_count)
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
        store: DetectionDraftStore | None,
        artifacts: ArtifactStore | None,
    ) -> None:
        if store is not self._store:
            self._current_class_id = ""
        self._store = store
        self._artifacts = artifacts
        self._connected_undo_stacks.clear()
        self.model.bind(store, artifacts)
        self._rebuild_class_buttons()
        self.object_list.clear()
        self.refresh_summary()
        self._sync_enabled_state()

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
            self.rectangle_button, self.delete_object_button, self.apply_geometry_button,
            *self.geometry_inputs.values(),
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
                QCoreApplication.translate("DetectionDatasetPanel", "Создайте датасет поиска объектов — код и YAML не понадобятся.")
            )
            self._sync_mode_visibility()
            return
        summary = self._store.summary()
        self._feedback_display_revision = (self._store, summary.draft_id, summary.revision)
        self.summary_label.setText(
            QCoreApplication.translate("DetectionDatasetPanel",
                "{images} изображений · {objects} объектов · {unannotated} не размечено · {empty} без объектов · {approved} подтверждено"
            ).format(images=summary.sample_count, objects=summary.object_count,
                     unannotated=summary.unannotated_sample_count, empty=summary.empty_sample_count,
                     approved=summary.approved_sample_count)
        )
        self._sync_mode_visibility()

    def sample_opened(self, sample_id: str) -> None:
        if self._store is None:
            return
        self._refresh_objects(sample_id)
        self.model.refresh_samples((sample_id,))
        self.refresh_summary()
        self._sync_enabled_state()

    def select_next_unannotated(self) -> None:
        if self._store is None:
            return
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
            self.status_label.setText(QCoreApplication.translate('DetectionDatasetPanel', 'Все активные изображения размечены.'))
            return
        index = self.model.ensure_sample_loaded(candidates[0].sample_id)
        if index.isValid():
            self.sample_view.setCurrentIndex(index)
            self.sample_view.scrollTo(index)
            self.sample_edit_requested.emit(candidates[0].sample_id)

    def _emit_dataset_selection(self, index: int) -> None:
        if index >= 0:
            self.dataset_selected.emit(str(self.dataset_combo.itemData(index) or ""))

    def _request_sample_preview(self, index) -> None:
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
            button.setObjectName("learningDetectionClassButton")
            button.setStyleSheet(
                f"QPushButton {{ border-left: 5px solid {definition.color}; }}"
            )
            button.clicked.connect(
                lambda _checked=False, class_id=definition.class_id: self._choose_class(
                    class_id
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
        self.rectangle_button.setChecked(tool == RECTANGLE_TOOL)

    def _refresh_objects(self, sample_id: str) -> None:
        self._feedback_annotation_rows = {}
        if self._store is None:
            return
        from .context_feedback.cache import annotation_data
        from feedback.learning_entity_policy import TASKS
        summary = self._store.summary()
        classes = {item.class_id: item.name for item in self._store.list_classes()}
        self._syncing_object_selection = True
        self.object_list.clear()
        for obj in self._store.list_objects(sample_id):
            bbox = obj.bounds.to_bbox_payload()
            item = QListWidgetItem(
                f"{classes.get(obj.class_id, obj.class_id)} · "
                f"{bbox['w']}×{bbox['h']} px"
            )
            item.setData(Qt.ItemDataRole.UserRole, obj.object_id)
            try:
                self._feedback_annotation_rows[obj.object_id] = annotation_data(summary.draft_id, summary.revision, obj, TASKS[1])
            except ValueError:
                pass
            self.object_list.addItem(item)
        if self._store.revision != summary.revision:
            self._feedback_annotation_rows.clear()
        self._syncing_object_selection = False
        self._sync_object_selection(self._canvas.selected_object_id)
        self._sync_history_buttons()

    def _on_object_selected(
        self,
        current: QListWidgetItem | None,
        _previous: QListWidgetItem | None,
    ) -> None:
        if self._syncing_object_selection:
            return
        object_id = (
            str(current.data(Qt.ItemDataRole.UserRole) or "")
            if current is not None
            else ""
        )
        try:
            self._canvas.select_object(object_id)
        except Exception as error:
            self.operation_failed.emit(str(error))

    def _sync_object_selection(self, object_id: str) -> None:
        self._syncing_object_selection = True
        target = None
        for index in range(self.object_list.count()):
            item = self.object_list.item(index)
            if str(item.data(Qt.ItemDataRole.UserRole) or "") == object_id:
                target = item
                break
        self.object_list.setCurrentItem(target)
        self._syncing_object_selection = False
        self.delete_object_button.setEnabled(bool(object_id))
        self.assign_selected_class_button.setEnabled(bool(object_id))
        self.apply_geometry_button.setEnabled(bool(object_id))
        for editor in self.geometry_inputs.values():
            editor.setEnabled(bool(object_id))
        if object_id and self._store is not None:
            bbox = self._store.get_object(object_id).bounds.to_bbox_payload()
            for field, editor in self.geometry_inputs.items():
                editor.setValue(float(bbox[field]))
        self._sync_mutation_controls()

    def _delete_selected_object(self) -> None:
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

    def _apply_geometry(self) -> None:
        try:
            bounds = GeometryBounds.from_xywh(
                self.geometry_inputs["x"].value(),
                self.geometry_inputs["y"].value(),
                self.geometry_inputs["w"].value(),
                self.geometry_inputs["h"].value(),
            )
            self._canvas.update_selected(bounds=bounds)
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

    def _set_review_state(self, state: DetectionReviewState) -> None:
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

    def _on_objects_changed(self, sample_id: str, _objects: object) -> None:
        if sample_id == self._canvas.current_sample_id:
            self._refresh_objects(sample_id)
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
            self.next_button,
            self.add_class_button,
            self.select_button,
            self.rectangle_button,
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
        self.delete_object_button.setEnabled(
            enabled and bool(self._canvas.selected_object_id)
        )
        selected = enabled and bool(self._canvas.selected_object_id)
        self.assign_selected_class_button.setEnabled(selected)
        self.apply_geometry_button.setEnabled(selected)
        for editor in self.geometry_inputs.values():
            editor.setEnabled(selected)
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
            self.geometry_editor,
            self.needs_review_button,
            self.unreviewed_button,
        ):
            widget.setVisible(not simple)
        summary = self._store.summary() if self._store is not None else None
        self.next_button.setVisible(
            not simple or bool(summary is not None and summary.unannotated_sample_count)
        )
        current = self.model.sample_at(self.sample_view.currentIndex())
        excluded = bool(current is not None and current.state.excluded)
        approved = bool(
            current is not None
            and current.state.review_state is DetectionReviewState.APPROVED
        )
        if simple:
            self.exclude_button.setVisible(current is not None and not excluded)
            self.include_button.setVisible(current is not None and excluded)
            self.approve_button.setVisible(current is not None and not approved)
        else:
            self.exclude_button.show()
            self.include_button.show()
            self.approve_button.show()


__all__ = ["DetectionDatasetPanel"]
