"""Beginner-facing classification dataset panel."""

from __future__ import annotations

from PySide6.QtCore import QCoreApplication, Qt, QT_TRANSLATE_NOOP, Signal
from PySide6.QtGui import QKeySequence, QShortcut, QUndoCommand
from PySide6.QtWidgets import (
    QAbstractItemView,
    QComboBox,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QListView,
    QPushButton,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)

from learning_data import (
    BulkSampleStateChange,
    ClassificationDraftStore,
    ReviewState,
)
from project_core import ArtifactStore

from ui_common.undo_stack import destroy_undo_owner_before_collection
from .mutation_guard import MutationUndoStack
from .sample_grid_view import SampleGridView
from .demo_dataset import DEMO_DRAFT_ID
from .display_mode import LearningDisplayMode, learning_display_mode
from .help import LearningHelpButton, LearningHelpTopic
from .sample_model import (
    DATASET_SAMPLE_VIEW_MAX_HEIGHT,
    ImageSampleListModel,
    THUMBNAIL_CELL_SIZE,
    THUMBNAIL_SIZE,
    classification_sample_status,
)
from .dataset_choice import DatasetChoice
from .dataset_selection_ui import decorate_dataset_choices
from .ui_sizing import make_child_push_buttons_compact, make_push_button_compact


class _StateCommand(QUndoCommand):
    def __init__(
        self,
        store: ClassificationDraftStore,
        change: BulkSampleStateChange,
        *,
        text: str,
        applied,
        can_mutate,
    ) -> None:
        super().__init__(text)
        self._store = store
        self._change = change
        self._applied = applied
        self._can_mutate = can_mutate
        self._first_redo = True

    def undo(self) -> None:
        if not self._can_mutate():
            raise ValueError(QCoreApplication.translate("ClassificationDatasetPanel", "Learning dataset editing is unavailable"))
        result = self._store.restore_change(
            self._change,
            undo=True,
            expected_revision=self._store.revision,
        )
        self._applied(result)

    def redo(self) -> None:
        if self._first_redo:
            self._first_redo = False
            return
        if not self._can_mutate():
            raise ValueError(QCoreApplication.translate("ClassificationDatasetPanel", "Learning dataset editing is unavailable"))
        result = self._store.restore_change(
            self._change,
            undo=False,
            expected_revision=self._store.revision,
        )
        self._applied(result)


class ClassificationDatasetPanel(QWidget):
    create_dataset_requested = Signal()
    dataset_selected = Signal(str)
    import_files_requested = Signal()
    import_folder_requested = Signal()
    add_class_requested = Signal()
    class_selected = Signal(str)
    sample_preview_requested = Signal(str)
    sample_edit_requested = Signal(str)
    operation_failed = Signal(str)
    dataset_changed = Signal()

    # Reclaimed by the cyclic collector, the owner is destroyed on the C++ side
    # before any wrapper of its undo stacks is cleared; see ui_common.undo_stack.
    _destroy_before_collection = staticmethod(destroy_undo_owner_before_collection)

    def __del__(self) -> None:
        self._destroy_before_collection(self)

    def __init__(self, *, parent=None) -> None:
        super().__init__(parent)
        self.setObjectName("learningClassificationDatasetPanel")
        self.setMinimumWidth(340)
        self.setSizePolicy(
            QSizePolicy.Policy.MinimumExpanding,
            QSizePolicy.Policy.Expanding,
        )
        self._mutation_guard = None
        self._store: ClassificationDraftStore | None = None
        self._artifacts: ArtifactStore | None = None
        self._display_mode = LearningDisplayMode.SIMPLE
        self._class_shortcuts: list[QShortcut] = []
        self._class_buttons: dict[str, QPushButton] = {}
        self._current_class_id = ""
        self.undo_stack = MutationUndoStack(self, can_mutate=self.mutation_available)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(10, 10, 10, 10)
        layout.setSpacing(8)

        title = QLabel(
            QCoreApplication.translate(
                "ClassificationDatasetPanel",
                "Датасет изображений",
            ),
            self,
        )
        title.setObjectName("learningDatasetTitle")
        title_row = QHBoxLayout()
        title_row.addWidget(title, 1)
        self.dataset_help_button = LearningHelpButton(
            LearningHelpTopic.DATASET,
            object_name="learningDatasetHelpButton",
            tooltip=QCoreApplication.translate(
                "ClassificationDatasetPanel",
                "Открыть краткую справку по подготовке датасета",
            ),
            parent=self,
        )
        title_row.addWidget(self.dataset_help_button)
        layout.addLayout(title_row)

        dataset_row = QHBoxLayout()
        self.dataset_combo = QComboBox(self)
        self.dataset_combo.setObjectName("learningClassificationDatasetCombo")
        self.dataset_combo.setAccessibleName(
            QCoreApplication.translate(
                "ClassificationDatasetPanel",
                "Текущий датасет",
            )
        )
        self.dataset_combo.currentIndexChanged.connect(self._emit_dataset_selection)
        dataset_row.addWidget(self.dataset_combo, 1)
        self.new_dataset_button = QPushButton(
            QCoreApplication.translate("ClassificationDatasetPanel", "Новый"),
            self,
        )
        self.new_dataset_button.clicked.connect(self.create_dataset_requested.emit)
        dataset_row.addWidget(self.new_dataset_button)
        # The theme caps combo width; keep the list and "New" at the start.
        dataset_row.addStretch(0)
        layout.addLayout(dataset_row)

        self.summary_label = QLabel(self)
        self.summary_label.setWordWrap(True)
        self.summary_label.setObjectName("learningDatasetSummary")
        layout.addWidget(self.summary_label)

        self.demo_guide_widget = QWidget(self)
        self.demo_guide_widget.setObjectName("learningDemoDatasetGuide")
        demo_guide_layout = QHBoxLayout(self.demo_guide_widget)
        demo_guide_layout.setContentsMargins(0, 0, 0, 0)
        self.demo_guide_label = QLabel(
            QCoreApplication.translate(
                "ClassificationDatasetPanel",
                "Учебный набор уже размечен. Следующий обязательный шаг показан "
                "справа; менять классы перед запуском не требуется.",
            ),
            self.demo_guide_widget,
        )
        self.demo_guide_label.setObjectName("learningDemoDatasetGuideText")
        self.demo_guide_label.setWordWrap(True)
        demo_guide_layout.addWidget(self.demo_guide_label, 1)
        self.demo_help_button = LearningHelpButton(
            LearningHelpTopic.DEMO,
            object_name="learningDemoDatasetHelpButton",
            tooltip=QCoreApplication.translate(
                "ClassificationDatasetPanel",
                "Открыть пошаговую справку по учебному Flowers mini",
            ),
            parent=self.demo_guide_widget,
        )
        demo_guide_layout.addWidget(self.demo_help_button)
        self.demo_guide_widget.hide()
        layout.addWidget(self.demo_guide_widget)

        import_row = QGridLayout()
        self.import_files_button = QPushButton(
            QCoreApplication.translate(
                "ClassificationDatasetPanel",
                "Добавить изображения…",
            ),
            self,
        )
        self.import_files_button.clicked.connect(self.import_files_requested.emit)
        import_row.addWidget(self.import_files_button, 0, 0)
        self.import_folder_button = QPushButton(
            QCoreApplication.translate(
                "ClassificationDatasetPanel",
                "Импортировать папку…",
            ),
            self,
        )
        self.import_folder_button.clicked.connect(self.import_folder_requested.emit)
        import_row.addWidget(self.import_folder_button, 0, 1)
        self.next_button = QPushButton(
            QCoreApplication.translate(
                "ClassificationDatasetPanel",
                "Следующий без класса",
            ),
            self,
        )
        self.next_button.clicked.connect(self.select_next_unlabeled)
        import_row.addWidget(self.next_button, 1, 0)
        import_row.setColumnStretch(2, 1)
        layout.addLayout(import_row)

        self.model = ImageSampleListModel(
            status_text=classification_sample_status,
            parent=self,
        )
        self.sample_view = SampleGridView(self)
        self.sample_view.setObjectName("learningSampleGrid")
        self.sample_view.set_placeholder_text(
            QCoreApplication.translate(
                "ClassificationDatasetPanel",
                "Миниатюры изображений датасета появятся здесь",
            )
        )
        self.sample_view.setModel(self.model)
        self.sample_view.setViewMode(QListView.ViewMode.IconMode)
        self.sample_view.setResizeMode(QListView.ResizeMode.Adjust)
        self.sample_view.setMovement(QListView.Movement.Static)
        self.sample_view.setUniformItemSizes(True)
        self.sample_view.setIconSize(THUMBNAIL_SIZE)
        self.sample_view.setGridSize(THUMBNAIL_CELL_SIZE)
        self.sample_view.setWordWrap(True)
        self.sample_view.setSelectionMode(
            QAbstractItemView.SelectionMode.ExtendedSelection
        )
        self.sample_view.setMinimumHeight(260)
        self.sample_view.setMaximumHeight(DATASET_SAMPLE_VIEW_MAX_HEIGHT)
        self.sample_view.doubleClicked.connect(self._request_sample_preview)
        self.sample_view.selectionModel().selectionChanged.connect(
            self._sync_enabled_state
        )
        self.sample_view.selectionModel().currentChanged.connect(self._sync_enabled_state)
        layout.addWidget(self.sample_view, 1)
        self.open_on_canvas_button = QPushButton(
            QCoreApplication.translate("ClassificationDatasetPanel", "Открыть выбранное на Canvas"), self)
        self.open_on_canvas_button.setObjectName("learningClassificationOpenOnCanvas")
        self.open_on_canvas_button.clicked.connect(self._request_sample_edit)
        layout.addWidget(self.open_on_canvas_button)

        classes_header = QHBoxLayout()
        classes_label = QLabel(
            QCoreApplication.translate(
                "ClassificationDatasetPanel",
                "Класс для выбранных изображений",
            ),
            self,
        )
        classes_header.addWidget(classes_label, 1)
        self.add_class_button = QPushButton(
            QCoreApplication.translate(
                "ClassificationDatasetPanel",
                "Добавить класс…",
            ),
            self,
        )
        self.add_class_button.clicked.connect(self.add_class_requested.emit)
        classes_header.addWidget(self.add_class_button)
        layout.addLayout(classes_header)
        self.classes_widget = QWidget(self)
        self.classes_layout = QGridLayout(self.classes_widget)
        self.classes_layout.setContentsMargins(0, 0, 0, 0)
        self.classes_layout.setSpacing(6)
        layout.addWidget(self.classes_widget)

        review_row = QGridLayout()
        self.exclude_button = QPushButton(
            QCoreApplication.translate("ClassificationDatasetPanel", "Исключить"),
            self,
        )
        self.exclude_button.clicked.connect(lambda: self._set_excluded(True))
        review_row.addWidget(self.exclude_button, 0, 0)
        self.include_button = QPushButton(
            QCoreApplication.translate("ClassificationDatasetPanel", "Вернуть"),
            self,
        )
        self.include_button.clicked.connect(lambda: self._set_excluded(False))
        review_row.addWidget(self.include_button, 0, 1)
        self.needs_review_button = QPushButton(
            QCoreApplication.translate(
                "ClassificationDatasetPanel",
                "Нужна проверка",
            ),
            self,
        )
        self.needs_review_button.clicked.connect(
            lambda: self._set_review_state(ReviewState.NEEDS_REVIEW)
        )
        review_row.addWidget(self.needs_review_button, 1, 0)
        self.approve_button = QPushButton(
            QCoreApplication.translate("ClassificationDatasetPanel", "Подтвердить"),
            self,
        )
        self.approve_button.clicked.connect(
            lambda: self._set_review_state(ReviewState.APPROVED)
        )
        review_row.addWidget(self.approve_button, 1, 1)
        self.unreviewed_button = QPushButton(
            QCoreApplication.translate(
                "ClassificationDatasetPanel",
                "Снять статус проверки",
            ),
            self,
        )
        self.unreviewed_button.clicked.connect(
            lambda: self._set_review_state(ReviewState.UNREVIEWED)
        )
        review_row.addWidget(self.unreviewed_button, 2, 0, 1, 2)
        layout.addLayout(review_row)

        self.status_label = QLabel(self)
        self.status_label.setWordWrap(True)
        self.status_label.setObjectName("learningDatasetStatus")
        layout.addWidget(self.status_label)
        self._configure_tooltips()
        make_child_push_buttons_compact(self)
        self._sync_enabled_state()

    def _configure_tooltips(self) -> None:
        tooltips = (
            (
                self.new_dataset_button,
                QT_TRANSLATE_NOOP(
                    "ClassificationDatasetPanel",
                    "Создать новый датасет и выбрать источник изображений.",
                ),
            ),
            (
                self.import_files_button,
                QT_TRANSLATE_NOOP(
                    "ClassificationDatasetPanel",
                    "Добавить отдельные изображения в выбранный датасет.",
                ),
            ),
            (
                self.import_folder_button,
                QT_TRANSLATE_NOOP(
                    "ClassificationDatasetPanel",
                    "Добавить поддерживаемые изображения из папки.",
                ),
            ),
            (
                self.next_button,
                QT_TRANSLATE_NOOP(
                    "ClassificationDatasetPanel",
                    "Выбрать следующее изображение, которому ещё не назначен класс.",
                ),
            ),
            (
                self.sample_view,
                QT_TRANSLATE_NOOP(
                    "ClassificationDatasetPanel",
                    "Выберите одну или несколько миниатюр, затем назначьте им класс ниже.",
                ),
            ),
            (
                self.open_on_canvas_button,
                QT_TRANSLATE_NOOP(
                    "ClassificationDatasetPanel",
                    "Открыть текущую выбранную миниатюру на общем Canvas.",
                ),
            ),
            (
                self.add_class_button,
                QT_TRANSLATE_NOOP(
                    "ClassificationDatasetPanel",
                    "Добавить новый класс в текущий датасет.",
                ),
            ),
            (
                self.exclude_button,
                QT_TRANSLATE_NOOP(
                    "ClassificationDatasetPanel",
                    "Не использовать выбранные изображения в следующих версиях обучения.",
                ),
            ),
            (
                self.include_button,
                QT_TRANSLATE_NOOP(
                    "ClassificationDatasetPanel",
                    "Вернуть выбранные изображения в обучение.",
                ),
            ),
            (
                self.needs_review_button,
                QT_TRANSLATE_NOOP(
                    "ClassificationDatasetPanel",
                    "Отметить выбранные изображения для последующей проверки.",
                ),
            ),
            (
                self.approve_button,
                QT_TRANSLATE_NOOP(
                    "ClassificationDatasetPanel",
                    "Подтвердить правильность классов выбранных изображений.",
                ),
            ),
            (
                self.unreviewed_button,
                QT_TRANSLATE_NOOP(
                    "ClassificationDatasetPanel",
                    "Снять отметку проверки с выбранных изображений.",
                ),
            ),
        )
        for widget, source_text in tooltips:
            tooltip = QCoreApplication.translate(
                "ClassificationDatasetPanel",
                source_text,
            )
            widget.setToolTip(tooltip)
            widget.setAccessibleDescription(tooltip)
            widget.setProperty("learningBaseTooltip", tooltip)

    def set_dataset_choices(
        self,
        choices: tuple[DatasetChoice, ...],
        *,
        current_path: str = "",
    ) -> None:
        self.dataset_combo.blockSignals(True)
        self.dataset_combo.clear()
        for choice in choices:
            label = (
                QCoreApplication.translate(
                    "LearningMessages",
                    "{name} · исправление {correction_sample_count} ошибок",
                ).format(name=choice.name, correction_sample_count=choice.correction_sample_count)
                if choice.is_correction
                else choice.name
            )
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
        store: ClassificationDraftStore | None,
        artifacts: ArtifactStore | None,
    ) -> None:
        self.undo_stack.clear()
        if store is not self._store:
            self._current_class_id = ""
        self._store = store
        self._artifacts = artifacts
        self.model.bind(store, artifacts)
        self._rebuild_class_buttons()
        self.refresh_summary()
        self._sync_enabled_state()

    def set_busy(self, busy: bool, message: str = "") -> None:
        self.setEnabled(not busy)
        if message:
            self.status_label.setText(message)

    def set_mutation_guard(self, guard) -> None:
        self._mutation_guard = guard

    def mutation_available(self) -> bool:
        return getattr(self, "_mode_editable", True) and (
            self._mutation_guard is None or bool(self._mutation_guard())
        )

    def set_creation_guard(self, guard) -> None:
        self._creation_guard = guard

    def creation_available(self) -> bool:
        guard = getattr(self, "_creation_guard", None)
        return bool(guard()) if guard is not None else getattr(self, "_mode_editable", True)

    def set_mode_editable(self, editable: bool) -> None:
        self._mode_editable = bool(editable)
        self._sync_enabled_state()

    def refresh_after_import(self) -> None:
        self.undo_stack.clear()
        self.model.reload()
        self._rebuild_class_buttons()
        self.refresh_summary()
        self.dataset_changed.emit()

    def refresh_summary(self) -> None:
        self._feedback_display_revision = None
        if self._store is None:
            self.demo_guide_widget.hide()
            self.summary_label.setText(
                QCoreApplication.translate(
                    "ClassificationDatasetPanel",
                    "Создайте датасет — код и YAML не понадобятся.",
                )
            )
            self._sync_mode_visibility()
            return
        summary = self._store.summary()
        self._feedback_display_revision = (self._store, summary.draft_id, summary.revision)
        self.demo_guide_widget.setVisible(summary.draft_id == DEMO_DRAFT_ID)
        self.summary_label.setText(
            QCoreApplication.translate(
                "ClassificationDatasetPanel",
                "{total} изображений · {labeled} с классом · "
                "{unlabeled} без класса · {excluded} исключено",
            ).format(
                total=summary.sample_count,
                labeled=summary.labeled_sample_count,
                unlabeled=summary.unlabeled_sample_count,
                excluded=summary.excluded_sample_count,
            )
        )
        self._sync_mode_visibility()

    def selected_sample_ids(self) -> tuple[str, ...]:
        return tuple(
            str(index.data(self.model.SampleIdRole))
            for index in self.sample_view.selectionModel().selectedIndexes()
        )

    def select_next_unlabeled(self) -> None:
        if self._store is None:
            return
        current = self.model.sample_at(self.sample_view.currentIndex())
        after = current.ordinal if current is not None else -1
        candidates = self._store.list_samples(
            after_ordinal=after,
            limit=1,
            only_unlabeled=True,
            excluded=False,
        )
        if not candidates and after >= 0:
            candidates = self._store.list_samples(
                limit=1,
                only_unlabeled=True,
                excluded=False,
            )
        if not candidates:
            self.status_label.setText(
                QCoreApplication.translate(
                    "ClassificationDatasetPanel",
                    "Все активные изображения уже имеют класс.",
                )
            )
            return
        index = self.model.ensure_sample_loaded(candidates[0].sample_id)
        if index.isValid():
            self.sample_view.setCurrentIndex(index)
            self.sample_view.scrollTo(index)

    def _emit_dataset_selection(self, index: int) -> None:
        if index >= 0:
            self.dataset_selected.emit(str(self.dataset_combo.itemData(index) or ""))

    def _request_sample_preview(self, index) -> None:
        sample = self.model.sample_at(index)
        if sample is not None:
            self.sample_preview_requested.emit(sample.sample_id)

    def _request_sample_edit(self) -> None:
        sample = self.model.sample_at(self.sample_view.currentIndex())
        if sample is not None and sample.sample_id in self.selected_sample_ids():
            self.sample_edit_requested.emit(sample.sample_id)

    def _rebuild_class_buttons(self) -> None:
        # Drop the owner's reference before scheduling the previous controls for
        # deletion; an unbound panel has no clear-class control to refresh.
        self.clear_class_button = None
        self._class_buttons.clear()
        while self.classes_layout.count():
            item = self.classes_layout.takeAt(0)
            widget = item.widget()
            if widget is not None:
                widget.deleteLater()
        for shortcut in self._class_shortcuts:
            shortcut.deleteLater()
        self._class_shortcuts.clear()
        if self._store is None:
            return
        clear_label = (
            QCoreApplication.translate(
                "ClassificationDatasetPanel",
                "Снять класс",
            )
            if self._display_mode is LearningDisplayMode.SIMPLE
            else QCoreApplication.translate(
                "ClassificationDatasetPanel",
                "0 · Без класса",
            )
        )
        clear_button = QPushButton(
            clear_label,
            self.classes_widget,
        )
        self.clear_class_button = clear_button
        clear_button.clicked.connect(lambda: self._assign_class(None))
        clear_button.setObjectName("learningClearClassButton")
        clear_tooltip = QCoreApplication.translate(
            "ClassificationDatasetPanel",
            "Снять назначенный класс с выбранных изображений.",
        )
        clear_button.setToolTip(clear_tooltip)
        clear_button.setProperty("learningBaseTooltip", clear_tooltip)
        make_push_button_compact(clear_button)
        self.classes_layout.addWidget(clear_button, 0, 0, 1, 2)
        clear_shortcut = QShortcut(QKeySequence("0"), self)
        clear_shortcut.setContext(Qt.ShortcutContext.WindowShortcut)
        clear_shortcut.activated.connect(lambda: self._assign_class(None))
        self._class_shortcuts.append(clear_shortcut)
        for index, class_item in enumerate(self._store.list_classes()):
            shortcut_text = str(index + 1) if index < 9 else ""
            label = class_item.name
            if (
                self._display_mode is LearningDisplayMode.ADVANCED
                and shortcut_text
            ):
                label = f"{shortcut_text} · {class_item.name}"
            button = QPushButton(label, self.classes_widget)
            button.setCheckable(True)
            tooltip = QCoreApplication.translate(
                "ClassificationDatasetPanel",
                "Класс «{name}» для новых областей и выбранных изображений",
            ).format(name=class_item.name)
            if shortcut_text:
                tooltip += QCoreApplication.translate(
                    "ClassificationDatasetPanel",
                    " · клавиша {shortcut}",
                ).format(shortcut=shortcut_text)
            button.setToolTip(tooltip)
            button.setProperty("learningBaseTooltip", button.toolTip())
            button.clicked.connect(
                lambda _checked=False, class_id=class_item.class_id: (
                    self._choose_class(class_id)
                )
            )
            button.setProperty("learningClassId", class_item.class_id)
            button.setObjectName("learningClassButton")
            make_push_button_compact(button)
            self._class_buttons[class_item.class_id] = button
            self.classes_layout.addWidget(button, 1 + index // 2, index % 2)
            if shortcut_text:
                shortcut = QShortcut(QKeySequence(shortcut_text), self)
                shortcut.setContext(Qt.ShortcutContext.WindowShortcut)
                shortcut.activated.connect(
                    lambda class_id=class_item.class_id: self._choose_class(class_id)
                )
                self._class_shortcuts.append(shortcut)
        self._sync_current_class(self._current_class_id)

    def class_button(self, class_id: str) -> QPushButton | None:
        """Return the semantic GUI control for a class, independent of layout."""

        return self._class_buttons.get(str(class_id))

    def set_current_class(self, class_id: str) -> None:
        """Show the active class without changing any sample annotations."""

        normalized = str(class_id or "")
        self._current_class_id = normalized
        self._sync_current_class(normalized)

    def _choose_class(self, class_id: str) -> None:
        self.set_current_class(class_id)
        self.class_selected.emit(class_id)
        self._assign_class(class_id)

    def _sync_current_class(self, class_id: str) -> None:
        for candidate_id, button in self._class_buttons.items():
            button.setChecked(candidate_id == class_id)

    def _assign_class(self, class_id: str | None) -> None:
        if not self.mutation_available():
            return
        ids = self.selected_sample_ids()
        if self._store is None or not ids:
            return
        try:
            change = self._store.set_label(
                ids,
                class_id,
                expected_revision=self._store.revision,
            )
            if class_id is None:
                label = QCoreApplication.translate("LearningMessages", "Снять класс")
            else:
                class_name = next(
                    item.name
                    for item in self._store.list_classes()
                    if item.class_id == class_id
                )
                label = QCoreApplication.translate(
                    "LearningMessages",
                    "Назначить класс {class_name}",
                ).format(class_name=class_name)
            self._push_change(change, label)
        except Exception as error:
            self.operation_failed.emit(str(error))

    def _set_excluded(self, excluded: bool) -> None:
        if not self.mutation_available():
            return
        ids = self.selected_sample_ids()
        if self._store is None or not ids:
            return
        try:
            change = self._store.set_excluded(
                ids,
                excluded,
                expected_revision=self._store.revision,
            )
            self._push_change(
                change,
                QCoreApplication.translate("LearningMessages", "Исключить изображения") if excluded else QCoreApplication.translate(
                    "LearningMessages",
                    "Вернуть изображения",
                ),
            )
        except Exception as error:
            self.operation_failed.emit(str(error))

    def _set_review_state(self, state: ReviewState) -> None:
        if not self.mutation_available():
            return
        ids = self.selected_sample_ids()
        if self._store is None or not ids:
            return
        try:
            change = self._store.set_review_state(
                ids,
                state,
                expected_revision=self._store.revision,
            )
            labels = {
                ReviewState.APPROVED: QCoreApplication.translate(
                    "LearningMessages",
                    "Подтвердить разметку",
                ),
                ReviewState.NEEDS_REVIEW: QCoreApplication.translate(
                    "LearningMessages",
                    "Отметить для проверки",
                ),
                ReviewState.UNREVIEWED: QCoreApplication.translate(
                    "LearningMessages",
                    "Снять статус проверки",
                ),
            }
            label = labels[state]
            self._push_change(change, label)
        except Exception as error:
            self.operation_failed.emit(str(error))

    def _push_change(self, change: BulkSampleStateChange, label: str) -> None:
        if not change.deltas or self._store is None:
            return
        self.model.apply_change(change)
        self.refresh_summary()
        self.undo_stack.push(
            _StateCommand(
                self._store,
                change,
                text=label,
                applied=self._on_history_change_applied,
                can_mutate=self.mutation_available,
            )
        )
        self.dataset_changed.emit()

    def _on_history_change_applied(self, change: BulkSampleStateChange) -> None:
        self.model.apply_change(change)
        self.refresh_summary()
        self.dataset_changed.emit()

    def _sync_enabled_state(self, *_args) -> None:
        available = self._store is not None
        for widget in (
            self.import_files_button,
            self.import_folder_button,
            self.next_button,
            self.sample_view,
            self.add_class_button,
        ):
            widget.setEnabled(available)
            base_tooltip = str(widget.property("learningBaseTooltip") or "")
            tooltip = (
                base_tooltip
                if available
                else QCoreApplication.translate(
                    "ClassificationDatasetPanel",
                    "Сначала создайте или выберите датасет.",
                )
            )
            widget.setToolTip(tooltip)
            widget.setAccessibleDescription(tooltip)

        has_selection = available and bool(self.selected_sample_ids())
        current_sample = self.model.sample_at(self.sample_view.currentIndex())
        self.open_on_canvas_button.setEnabled(
            bool(has_selection and current_sample is not None
                 and current_sample.sample_id in self.selected_sample_ids()))
        select_prompt = QCoreApplication.translate(
            "ClassificationDatasetPanel",
            "Сначала выберите одну или несколько миниатюр.",
        )
        for widget in (
            self.exclude_button,
            self.include_button,
            self.needs_review_button,
            self.approve_button,
            self.unreviewed_button,
        ):
            widget.setEnabled(has_selection and self.mutation_available())
            base_tooltip = str(widget.property("learningBaseTooltip") or "")
            tooltip = base_tooltip if has_selection else select_prompt
            widget.setToolTip(tooltip)
            widget.setAccessibleDescription(tooltip)
        for button in self._class_buttons.values():
            button.setEnabled(available and self.mutation_available())
        for button in (self.import_files_button, self.import_folder_button, self.add_class_button):
            button.setEnabled(available and self.mutation_available())
        clear_button = getattr(self, "clear_class_button", None)
        if clear_button is not None:
            clear_button.setEnabled(available and self.mutation_available())
        self.new_dataset_button.setEnabled(self.creation_available())
        self._sync_mode_visibility()

    @property
    def display_mode(self) -> LearningDisplayMode:
        return self._display_mode

    def set_display_mode(self, mode: LearningDisplayMode | str) -> None:
        resolved = learning_display_mode(mode)
        if resolved is self._display_mode:
            self._sync_mode_visibility()
            return
        self._display_mode = resolved
        self._rebuild_class_buttons()
        self._sync_enabled_state()

    def _sync_mode_visibility(self) -> None:
        simple = self._display_mode is LearningDisplayMode.SIMPLE
        self.model.set_compact_labels(simple)
        for widget in (
            self.new_dataset_button,
            self.import_files_button,
            self.import_folder_button,
            self.needs_review_button,
            self.unreviewed_button,
        ):
            widget.setVisible(not simple)
        summary = self._store.summary() if self._store is not None else None
        self.next_button.setVisible(
            not simple
            or bool(summary is not None and summary.unlabeled_sample_count)
        )
        selected = tuple(
            self.model.sample_at(index)
            for index in self.sample_view.selectionModel().selectedIndexes()
        )
        selected = tuple(sample for sample in selected if sample is not None)
        all_excluded = bool(selected) and all(
            sample.state.excluded for sample in selected
        )
        all_approved = bool(selected) and all(
            sample.state.review_state is ReviewState.APPROVED for sample in selected
        )
        if simple:
            self.exclude_button.setVisible(bool(selected) and not all_excluded)
            self.include_button.setVisible(bool(selected) and all_excluded)
            self.approve_button.setVisible(bool(selected) and not all_approved)
        else:
            self.exclude_button.show()
            self.include_button.show()
            self.approve_button.show()
