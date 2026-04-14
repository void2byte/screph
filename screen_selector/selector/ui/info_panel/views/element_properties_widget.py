"""
Модуль для виджета свойств элемента (например, главная аннотация).
"""

from PySide6.QtCore import Signal
from PySide6.QtWidgets import QLabel, QSizePolicy, QTextEdit, QVBoxLayout, QWidget


class ElementPropertiesWidget(QWidget):
    main_annotation_changed = Signal(str)  # new_text

    def __init__(self, parent=None):
        super().__init__(parent)
        self._init_ui()

    def _init_ui(self):
        self.layout = QVBoxLayout(self)
        self.setLayout(self.layout)
        self.layout.setContentsMargins(0, 0, 0, 0)
        self.layout.setSpacing(8)

        # Main Annotation
        self.main_annotation_label = QLabel(self.tr("Главная аннотация:"), self)
        self.layout.addWidget(self.main_annotation_label)

        self.main_annotation_edit = QTextEdit(self)
        self.main_annotation_edit.setPlaceholderText(
            self.tr("Введите главную аннотацию для выбранного элемента...")
        )
        self.main_annotation_edit.setMinimumHeight(72)
        self.main_annotation_edit.setSizePolicy(
            QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding
        )
        self.main_annotation_edit.textChanged.connect(
            self._on_main_annotation_text_changed
        )
        self.layout.addWidget(self.main_annotation_edit, 3)

        # OCR Text (Read-only) - отображается только для режима Text/OCR
        self.ocr_text_label = QLabel(self.tr("Распознанный текст (OCR):"), self)
        self.layout.addWidget(self.ocr_text_label)

        self.ocr_text_edit = QTextEdit(self)
        self.ocr_text_edit.setReadOnly(True)
        self.ocr_text_edit.setPlaceholderText(self.tr("Нет распознанного текста"))
        self.ocr_text_edit.setMinimumHeight(56)
        self.ocr_text_edit.setSizePolicy(
            QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding
        )
        self.ocr_text_edit.setStyleSheet(
            "QTextEdit { "
            "background-color: palette(alternate-base); "
            "color: palette(text); "
            "border: 1px solid palette(midlight); "
            "}"
        )
        self.layout.addWidget(self.ocr_text_edit, 2)

        # По умолчанию скрываем OCR поле
        self.ocr_text_label.setVisible(False)
        self.ocr_text_edit.setVisible(False)

        # UI Label (OmniParser) - отображается для режима OmniParser
        self.ui_label_label = QLabel(self.tr("UI Элемент (OmniParser):"), self)
        self.layout.addWidget(self.ui_label_label)

        self.ui_label_edit = QTextEdit(self)
        self.ui_label_edit.setReadOnly(True)
        self.ui_label_edit.setPlaceholderText(self.tr("Нет данных OmniParser"))
        self.ui_label_edit.setMinimumHeight(48)
        self.ui_label_edit.setSizePolicy(
            QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding
        )
        self.ui_label_edit.setStyleSheet(
            "QTextEdit { "
            "background-color: palette(base); "
            "color: palette(text); "
            "border: 1px solid palette(midlight); "
            "}"
        )
        self.layout.addWidget(self.ui_label_edit, 2)

        # По умолчанию скрываем UI Label поле
        self.ui_label_label.setVisible(False)
        self.ui_label_edit.setVisible(False)

    def _on_main_annotation_text_changed(self):
        """Внутренний слот для обработки изменения текста, испускает внешний сигнал."""
        current_text = self.main_annotation_edit.toPlainText()
        self.main_annotation_changed.emit(current_text)

    def set_element_data(self, main_text: str, ocr_text: str = "", ui_label: str = ""):
        """Устанавливает данные элемента в виджет."""
        self.main_annotation_edit.blockSignals(True)
        self.main_annotation_edit.setText(main_text if main_text is not None else "")
        self.main_annotation_edit.blockSignals(False)

        self.ocr_text_edit.setText(ocr_text if ocr_text is not None else "")
        self.ui_label_edit.setText(ui_label if ui_label is not None else "")

    def set_annotation_text(self, text: str):
        """Legacy wrapper for backward compatibility."""
        self.set_element_data(text, "")

    def get_annotation_text(self) -> str:
        """Возвращает текущий текст главной аннотации."""
        return self.main_annotation_edit.toPlainText()

    def show_ocr_field(self, visible: bool):
        """Показывает или скрывает поле OCR текста."""
        self.ocr_text_label.setVisible(visible)
        self.ocr_text_edit.setVisible(visible)

    def show_ui_label_field(self, visible: bool):
        """Показывает или скрывает поле UI Label (OmniParser)."""
        self.ui_label_label.setVisible(visible)
        self.ui_label_edit.setVisible(visible)

    def set_enabled_state(self, enabled: bool):
        """Включает или отключает виджеты редактирования аннотации."""
        self.main_annotation_label.setVisible(enabled)
        self.main_annotation_edit.setEnabled(enabled)
        self.main_annotation_edit.setVisible(enabled)

        # OCR и UI Label поля управляются отдельно
        # При отключении скрываем их
        if not enabled:
            self.ocr_text_label.setVisible(False)
            self.ocr_text_edit.setVisible(False)
            self.ui_label_label.setVisible(False)
            self.ui_label_edit.setVisible(False)

        if not enabled:
            self.main_annotation_edit.setPlaceholderText(
                self.tr("Выберите элемент для просмотра/редактирования аннотаций.")
            )
        else:
            self.main_annotation_edit.setPlaceholderText(
                self.tr("Введите главную аннотацию для выбранного элемента...")
            )
