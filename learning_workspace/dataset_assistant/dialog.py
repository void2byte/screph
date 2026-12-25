"""Non-modal task controls and read-only review; no dataset mutation here."""

from PySide6.QtCore import QEvent, Qt, Signal
from PySide6.QtWidgets import (
    QComboBox,
    QDialog,
    QFormLayout,
    QHBoxLayout,
    QLabel,
    QListWidget,
    QListWidgetItem,
    QPushButton,
    QSpinBox,
    QSplitter,
    QTabWidget,
    QTextEdit,
    QVBoxLayout,
    QWidget,
)
from ui_common.agent_dialogs import mark_human_only
from ui_common.agents_stop import AgentsStoppedRow
from ui_common.image_region_review import ImageRegionReview
from ..ui_sizing import make_push_button_compact


class DatasetAssistantDialog(QDialog):
    start_requested = Signal(str)
    stop_requested = Signal()
    apply_requested = Signal()
    preview_requested = Signal(str)
    refresh_models_requested = Signal()
    closing = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("learningDatasetAssistant")
        self.setModal(False)
        self._timeline_ranges = None
        self.resize(1000, 720)
        layout = QVBoxLayout(self)
        self.dataset_label = QLabel(self)
        self.dataset_label.setTextFormat(Qt.TextFormat.PlainText)
        self.dataset_label.setWordWrap(True)
        layout.addWidget(self.dataset_label)
        self.source_summary = QLabel(self)
        self.source_summary.setWordWrap(True)
        self.source_summary.setTextFormat(Qt.TextFormat.PlainText)
        self.source_summary.hide()
        layout.addWidget(self.source_summary)
        self.settings_toggle = QPushButton(self)
        self.settings_toggle.setCheckable(True)
        self.settings_toggle.setChecked(True)
        self.settings_toggle.hide()
        layout.addWidget(self.settings_toggle, 0, Qt.AlignmentFlag.AlignLeft)
        self.tabs = QTabWidget(self)
        self.settings_toggle.toggled.connect(self.tabs.setVisible)
        self.tabs.setObjectName("learningDatasetAssistantTasks")
        self.models = {}
        self.starts = {}
        self.model_labels = {}
        self.model_hints = {}
        for operation in ("annotation", "generation"):
            page = QWidget(self.tabs)
            form = QFormLayout(page)
            combo = QComboBox(page)
            combo.setObjectName(f"learningDataset{operation.title()}Model")
            combo.setMinimumContentsLength(28)
            combo.setSizeAdjustPolicy(
                QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon
            )
            self.models[operation] = combo
            label = QLabel(page)
            label.setBuddy(combo)
            self.model_labels[operation] = label
            form.addRow(label, combo)
            hint = QLabel(page)
            hint.setWordWrap(True)
            form.addRow(hint)
            self.model_hints[operation] = hint
            if operation == "annotation":
                self.annotation_source = QComboBox(page)
                self.annotation_source.setObjectName("learningAssistantImageSource")
                self.annotation_source.addItem("", "dataset")
                self.annotation_source.addItem("", "timeline")
                self.annotation_source_label = QLabel(page)
                form.addRow(self.annotation_source_label, self.annotation_source)
                self.stride = QSpinBox(page)
                self.stride.setObjectName("learningAssistantTimelineStride")
                self.stride.setRange(1, 10000)
                self.stride_label = QLabel(page)
                form.addRow(self.stride_label, self.stride)
                self.timeline_selection_summary = QLabel(page)
                self.timeline_selection_summary.setObjectName("learningAssistantTimelineSelection")
                self.timeline_selection_summary.setWordWrap(True)
                self.timeline_selection_summary.setTextFormat(Qt.TextFormat.PlainText)
                form.addRow(self.timeline_selection_summary)
                self.stride.valueChanged.connect(self._sync_source)
                self.annotation_source.currentIndexChanged.connect(self._sync_source)
                self._sync_source()
                self.classes = QListWidget(page)
                self.classes.setObjectName("learningAssistantClasses")
                self.classes.setMaximumHeight(120)
                self.classes_label = QLabel(page)
                form.addRow(self.classes_label, self.classes)
                self.shape = QComboBox(page)
                self.shape.setObjectName("learningAssistantRegionShape")
                for value in ("rect", "ellipse", "polygon"):
                    self.shape.addItem(value, value)
                self.shape_label = QLabel(page)
                form.addRow(self.shape_label, self.shape)
                self.annotation_prompt = QTextEdit(page)
                self.annotation_prompt.setMaximumHeight(80)
                self.annotation_prompt.setObjectName(
                    "learningAssistantAnnotationInstructions"
                )
                self.annotation_prompt_label = QLabel(page)
                form.addRow(self.annotation_prompt_label, self.annotation_prompt)
                self.consent = QLabel(page)
                self.consent.setWordWrap(True)
                form.addRow(self.consent)
            else:
                self.generation_prompt = QTextEdit(page)
                self.generation_prompt.setObjectName(
                    "learningAssistantGenerationPrompt"
                )
                self.generation_prompt.setMaximumHeight(90)
                self.generation_prompt_label = QLabel(page)
                form.addRow(self.generation_prompt_label, self.generation_prompt)
                self.count = QSpinBox(page)
                self.count.setObjectName("learningAssistantGenerationCount")
                self.count.setRange(1, 100)
                self.count.setValue(4)
                self.count_label = QLabel(page)
                form.addRow(self.count_label, self.count)
                self.generation_size_combo = QComboBox(page)
                self.generation_size_combo.addItems(
                    ("1024x1024", "1536x1024", "1024x1536")
                )
                self.size_label = QLabel(page)
                form.addRow(self.size_label, self.generation_size_combo)
                self.generation_hint = QLabel(page)
                self.generation_hint.setWordWrap(True)
                form.addRow(self.generation_hint)
            button = QPushButton(page)
            button.setObjectName(f"learningAssistantStart{operation.title()}")
            button.clicked.connect(
                lambda checked=False, operation=operation: self.start_requested.emit(
                    operation
                )
            )
            self.starts[operation] = button
            form.addRow(button)
            self.tabs.addTab(page, "")
        mark_human_only(self.starts["annotation"])  # Consent to send the dataset images to a model.
        layout.addWidget(self.tabs)
        row = QHBoxLayout()
        self.refresh = QPushButton(self)
        self.refresh.clicked.connect(self.refresh_models_requested.emit)
        self.stop = QPushButton(self)
        self.stop.setEnabled(False)
        self.stop.clicked.connect(self.stop_requested.emit)
        row.addWidget(self.refresh)
        row.addWidget(self.stop)
        row.addStretch(1)
        layout.addLayout(row)
        self.status = QLabel(self)
        self.status.setTextFormat(Qt.TextFormat.PlainText)
        self.status.setWordWrap(True)
        layout.addWidget(self.status)
        layout.addWidget(AgentsStoppedRow(self))
        splitter = QSplitter(self)
        self.splitter = splitter
        self._splitter_initialized = False
        splitter.setChildrenCollapsible(False)
        self.results = QListWidget(splitter)
        self.results.setObjectName("learningAssistantResults")
        self.results.currentItemChanged.connect(
            lambda item, _: (
                self.preview_requested.emit(str(item.data(Qt.ItemDataRole.UserRole)))
                if item
                else None
            )
        )
        self.results.itemChanged.connect(self._sync_apply)
        self.preview = ImageRegionReview(splitter)
        self.preview.setObjectName("learningAssistantPreview")
        splitter.addWidget(self.results)
        splitter.addWidget(self.preview)
        splitter.setStretchFactor(0, 1)
        splitter.setStretchFactor(1, 3)
        layout.addWidget(splitter, 1)
        self.preview_summary = QLabel(self)
        self.preview_summary.setTextFormat(Qt.TextFormat.PlainText)
        self.preview_summary.setWordWrap(True)
        layout.addWidget(self.preview_summary)
        self.apply = QPushButton(self)
        self.apply.setObjectName("learningAssistantApplySelected")
        self.apply.setEnabled(False)
        self.apply.clicked.connect(self.apply_requested.emit)
        mark_human_only(self.apply)  # The person's choice among the model's proposals.
        layout.addWidget(self.apply, 0, Qt.AlignmentFlag.AlignLeft)
        self._busy = False
        self.retranslate_ui()
        for button in self.findChildren(QPushButton):
            make_push_button_compact(button)

    def set_models(self, rows):
        for operation, combo in self.models.items():
            previous = combo.currentData()
            combo.clear()
            combo.addItem(self.tr("Выберите модель…"), None)
            for model in rows:
                if (
                    model.accepts_images
                    if operation == "annotation"
                    else model.generates_images
                ):
                    combo.addItem(model.label, model)
                    combo.setItemData(
                        combo.count() - 1, model.label, Qt.ItemDataRole.ToolTipRole
                    )
                    if previous and (model.profile_id, model.model_id) == (
                        previous.profile_id,
                        previous.model_id,
                    ):
                        combo.setCurrentIndex(combo.count() - 1)
            combo.setEnabled(not self._busy and combo.count() > 1)
            self.model_hints[operation].setText(
                self.tr(
                    "Модели для этого действия не найдены. Обновите список или настройте подключение LLM."
                )
                if combo.count() == 1
                else ""
            )

    def bind_dataset(self, store):
        self._dataset_name = store.summary().name
        self.dataset_label.setText(
            self.tr("Датасет: {name}").format(name=store.summary().name)
        )
        self.classes.clear()
        for definition in store.list_classes():
            item = QListWidgetItem(definition.name, self.classes)
            item.setData(Qt.ItemDataRole.UserRole, definition.class_id)
            item.setCheckState(Qt.CheckState.Checked)
        task = store.summary().task_ref
        self.shape.setCurrentIndex(2 if task.startswith("segmentation.") else 0)
        self.shape.setEnabled(not task.startswith("classification."))
        self._spatial = not task.startswith("classification.")

    def selected_classes(self):
        return tuple(
            self.classes.item(i).data(Qt.ItemDataRole.UserRole)
            for i in range(self.classes.count())
            if self.classes.item(i).checkState() == Qt.CheckState.Checked
        )

    def _sync_source(self):
        timeline = self.annotation_source.currentData() == "timeline"
        self.stride.setVisible(timeline)
        self.stride_label.setVisible(timeline)
        self.timeline_selection_summary.setVisible(timeline)
        if self._timeline_ranges is None:
            self.timeline_selection_summary.setText(
                self.tr("Будет использовано текущее выделение, а без выделения — весь таймлайн.")
            )
            self.timeline_selection_summary.setToolTip("")
            return
        ranges = self._timeline_ranges
        labels = [str(start + 1) if start == end else f"{start + 1}–{end + 1}"
                  for start, end in ranges]
        visible = ", ".join(labels[:8])
        if len(labels) > 8:
            visible += self.tr(" … (ещё {count})").format(count=len(labels) - 8)
        count = sum((end - start) // self.stride.value() + 1 for start, end in ranges)
        self.timeline_selection_summary.setText(
            self.tr(
                "Кадры: {ranges}. К отправке с учётом шага: {count}. "
                "Выбор зафиксирован при открытии задания."
            ).format(ranges=visible, count=count)
        )
        self.timeline_selection_summary.setToolTip(", ".join(labels))

    def set_timeline_selection(self, ranges):
        self._timeline_ranges = None if ranges is None else tuple(ranges)
        self._sync_source()

    def bind_task(self, submission):
        self.set_timeline_selection(submission.timeline.ranges if submission.timeline else None)
        self.annotation_source.setCurrentIndex(1 if submission.timeline else 0)
        if submission.timeline:
            self.stride.setValue(submission.timeline.stride)
        self.annotation_prompt.setPlainText(submission.prompt)
        self.shape.setCurrentIndex(self.shape.findData(submission.shape))
        chosen = {item.class_id for item in submission.plan.classes}
        for index in range(self.classes.count()):
            item = self.classes.item(index)
            item.setCheckState(
                Qt.CheckState.Checked
                if item.data(Qt.ItemDataRole.UserRole) in chosen
                else Qt.CheckState.Unchecked
            )
        combo = self.models["annotation"]
        for index in range(combo.count()):
            model = combo.itemData(index)
            if model and (model.profile_id, model.model_id) == (
                submission.selection.profile_id,
                submission.selection.model_id,
            ):
                combo.setCurrentIndex(index)
                break

    def show_source_summary(self, summary):
        self._source_details = dict(summary)
        self.source_summary.setVisible(bool(summary))
        self.source_summary.setText(
            self.tr(
                "Кадров выбрано: {selected}; подготовлено: {ready}; дубликатов: {duplicates}; ошибок чтения: {errors}."
            ).format(**summary)
            if summary
            else ""
        )

    def add_result(self, identity, text, *, applicable, tooltip=""):
        item = QListWidgetItem(text, self.results)
        item.setData(Qt.ItemDataRole.UserRole, identity)
        item.setToolTip(tooltip)
        if applicable:
            item.setCheckState(Qt.CheckState.Unchecked)
        self.settings_toggle.show()
        if self.results.count() == 1:
            self.settings_toggle.setChecked(False)

    def selected_results(self):
        return tuple(
            self.results.item(i).data(Qt.ItemDataRole.UserRole)
            for i in range(self.results.count())
            if self.results.item(i).checkState() == Qt.CheckState.Checked
        )

    def remove_results(self, identities):
        for index in range(self.results.count() - 1, -1, -1):
            if self.results.item(index).data(Qt.ItemDataRole.UserRole) in identities:
                self.results.takeItem(index)
        self.preview.scene().clear()
        self.preview_summary.clear()

    def set_busy(self, busy):
        self._busy = busy
        self.tabs.setEnabled(not busy)
        self.refresh.setEnabled(not busy)
        self.stop.setEnabled(busy)
        self._sync_apply()

    def _sync_apply(self, *_):
        self.apply.setEnabled(not self._busy and bool(self.selected_results()))

    def retranslate_ui(self):
        self.setWindowTitle(self.tr("Ассистент датасета"))
        self.settings_toggle.setText(self.tr("Параметры задачи"))
        self.annotation_source_label.setText(self.tr("Источник изображений:"))
        self.annotation_source.setItemText(
            0, self.tr("Неразмеченные изображения датасета")
        )
        self.annotation_source.setItemText(
            1, self.tr("Выделенные диапазоны таймлайна или весь таймлайн")
        )
        self.stride_label.setText(self.tr("Шаг кадров таймлайна:"))
        self.tabs.setTabText(0, self.tr("Разметить оставшиеся"))
        self.tabs.setTabText(1, self.tr("Дополнить генерацией"))
        self.model_labels["annotation"].setText(self.tr("Модель разметки:"))
        self.model_labels["generation"].setText(self.tr("Модель генерации:"))
        self.classes_label.setText(self.tr("Искать классы:"))
        self.shape_label.setText(self.tr("Вид рамки:"))
        for i, text in enumerate(
            (self.tr("Прямоугольник"), self.tr("Эллипс"), self.tr("Полигон"))
        ):
            self.shape.setItemText(i, text)
        self.annotation_prompt_label.setText(self.tr("Указания:"))
        self.generation_prompt_label.setText(self.tr("Что сгенерировать:"))
        self.count_label.setText(self.tr("Изображений:"))
        self.size_label.setText(self.tr("Размер:"))
        self.consent.setText(
            self.tr(
                "При запуске выбранная модель получит полные изображения выбранного источника, ваше задание и примеры отмеченных классов. Проверьте кадры и шаг отбора выше. Результаты появятся ниже для просмотра; в датасете детекции любая форма сохраняется как ограничивающий прямоугольник."
            )
        )
        self.generation_hint.setText(
            self.tr(
                "Будет отправлено описание. Проверенные изображения добавляются без меток, с отметкой синтетического происхождения. Через аккаунт Codex доступна разметка. Для генерации выберите API-подключение."
            )
        )
        self.starts["annotation"].setText(self.tr("Отправить изображения на разметку"))
        self.starts["generation"].setText(self.tr("Сгенерировать дополнение"))
        self.refresh.setText(self.tr("Обновить доступные модели"))
        self.stop.setText(self.tr("Остановить"))
        self.apply.setText(self.tr("Применить выбранные результаты"))
        if hasattr(self, "_dataset_name"):
            self.dataset_label.setText(
                self.tr("Датасет: {name}").format(name=self._dataset_name)
            )
        for combo in self.models.values():
            if combo.count():
                combo.setItemText(0, self.tr("Выберите модель…"))
        for operation, hint in self.model_hints.items():
            if hint.text():
                hint.setText(
                    self.tr(
                        "Модели для этого действия не найдены. Обновите список или настройте подключение LLM."
                    )
                )
        for label in self.model_labels.values():
            label.buddy().setAccessibleName(label.text())
        self.show_source_summary(getattr(self, "_source_details", {}))
        self.timeline_selection_summary.setAccessibleName(self.tr("Кадры для разметки"))
        self._sync_source()

    def changeEvent(self, event):
        super().changeEvent(event)
        if event.type() == QEvent.Type.LanguageChange:
            self.retranslate_ui()

    def showEvent(self, event):
        super().showEvent(event)
        if not self._splitter_initialized:
            self._splitter_initialized = True
            left = self.fontMetrics().horizontalAdvance("M") * 30
            self.splitter.setSizes([left, max(left * 2, self.splitter.width() - left)])

    def closeEvent(self, event):
        self.closing.emit()
        self.preview.scene().clear()
        super().closeEvent(event)
