"""Visible destination for successive Canvas dataset areas."""

from PySide6.QtCore import QEvent, QSignalBlocker, Qt, Signal
from ui_common.icons import themed_icon
from PySide6.QtWidgets import QComboBox, QLabel, QToolBar

from .dataset_selection_ui import decorate_dataset_choices


class CanvasDatasetTargetBar(QToolBar):
    dataset_selected = Signal(str)
    class_selected = Signal(str)
    choose_class_requested = Signal()
    create_dataset_requested = Signal()

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.setObjectName("learningCanvasDatasetTargetBar")
        self.setMovable(False)
        self.setFloatable(False)
        self.dataset_label = QLabel(self)
        self.addWidget(self.dataset_label)
        self.dataset_combo = QComboBox(self)
        self.dataset_combo.setObjectName("learningCanvasTargetDataset")
        self.dataset_combo.setSizeAdjustPolicy(
            QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon
        )
        self.dataset_combo.setMinimumContentsLength(16)
        self.addWidget(self.dataset_combo)
        self.new_dataset_action = self.addAction("")
        self.new_dataset_action.setObjectName("learningCanvasNewDataset")
        self.new_dataset_action.triggered.connect(self.create_dataset_requested.emit)
        self.addSeparator()
        self.class_label = QLabel(self)
        self.addWidget(self.class_label)
        self.class_combo = QComboBox(self)
        self.class_combo.setObjectName("learningCanvasTargetClass")
        self.class_combo.setSizeAdjustPolicy(
            QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon
        )
        self.class_combo.setMinimumContentsLength(12)
        self.addWidget(self.class_combo)
        self.choose_class_action = self.addAction("")
        self.choose_class_action.setObjectName("learningCanvasChooseClass")
        self.choose_class_action.triggered.connect(self.choose_class_requested.emit)
        self.dataset_combo.activated.connect(self._select_dataset)
        self.class_combo.activated.connect(self._select_class)
        self.retranslate_ui()
        self.hide()

    def set_datasets(self, choices, *, current_path: str) -> None:
        with QSignalBlocker(self.dataset_combo):
            self.dataset_combo.clear()
            for choice in choices:
                self.dataset_combo.addItem(choice.name, choice.database_path)
                self.dataset_combo.setItemData(
                    self.dataset_combo.count() - 1,
                    choice.tooltip,
                    Qt.ItemDataRole.ToolTipRole,
                )
            decorate_dataset_choices(
                self.dataset_combo, choices, current_path=current_path
            )

    def set_classes(self, classes, *, current_class_id: str, available: bool) -> None:
        with QSignalBlocker(self.class_combo):
            self.class_combo.clear()
            for item in classes:
                swatch = themed_icon("dataset", backing=item.color, max_size=14)
                self.class_combo.addItem(swatch, item.name, item.class_id)
                index = self.class_combo.count() - 1
                selected = item.class_id == current_class_id
                font = self.class_combo.font()
                font.setBold(selected)
                self.class_combo.setItemData(index, font, Qt.ItemDataRole.FontRole)
                self.class_combo.setItemData(
                    index,
                    Qt.CheckState.Checked if selected else Qt.CheckState.Unchecked,
                    Qt.ItemDataRole.CheckStateRole,
                )
            self.class_combo.setCurrentIndex(
                self.class_combo.findData(current_class_id) if current_class_id else -1
            )
        self.class_combo.setEnabled(available and bool(classes))
        self.choose_class_action.setEnabled(available)

    def _select_dataset(self, index: int) -> None:
        if index >= 0:
            self.dataset_selected.emit(str(self.dataset_combo.itemData(index)))

    def _select_class(self, index: int) -> None:
        if index >= 0:
            self.class_selected.emit(str(self.class_combo.itemData(index)))

    def retranslate_ui(self) -> None:
        self.setWindowTitle(self.tr("Области датасета"))
        self.setAccessibleName(self.windowTitle())
        self.dataset_label.setText(self.tr("Датасет:"))
        self.class_label.setText(self.tr("Класс:"))
        self.dataset_combo.setPlaceholderText(self.tr("Выберите датасет…"))
        self.class_combo.setPlaceholderText(self.tr("Выберите класс…"))
        self.dataset_combo.setAccessibleName(self.tr("Датасет следующей области"))
        self.class_combo.setAccessibleName(self.tr("Класс следующей области"))
        hint = self.tr(
            "Следующая область автоматически попадёт в выделенный датасет "
            "с выделенным классом. Чтобы изменить назначение, выберите другой пункт."
        )
        for combo in (self.dataset_combo, self.class_combo):
            combo.setToolTip(hint)
            combo.setAccessibleDescription(hint)
        self.new_dataset_action.setText(self.tr("Новый…"))
        self.new_dataset_action.setToolTip(
            self.tr("Создать датасет для областей Canvas")
        )
        self.choose_class_action.setText(self.tr("Найти / добавить…"))
        self.choose_class_action.setToolTip(
            self.tr("Выбрать существующий или создать новый класс")
        )

    def changeEvent(self, event) -> None:
        super().changeEvent(event)
        if event.type() == QEvent.Type.LanguageChange:
            self.retranslate_ui()
