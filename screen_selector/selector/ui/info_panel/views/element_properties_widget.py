"""
Module for the element properties widget (for example, the main annotation).
"""

from PySide6.QtCore import QEvent, QSignalBlocker, QSize, Signal
from PySide6.QtGui import QKeySequence, QShortcut
from PySide6.QtWidgets import (
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QHBoxLayout,
    QLabel,
    QPlainTextEdit,
    QSizePolicy,
    QStyle,
    QTextEdit,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from ui_common.assets import load_icon
from ui_common.voice_input import VoiceInputButton
from .annotation_text_edit import AnnotationTextEdit


class AnnotationEditorDialog(QDialog):
    """Plain-text editor for a selected element's main annotation."""

    def __init__(self, text: str, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("MainAnnotationEditorDialog")
        self.setWindowTitle(self.tr("Редактор главной аннотации"))
        self.setModal(True)
        self.resize(640, 420)
        self.setMinimumSize(440, 280)

        layout = QVBoxLayout(self)
        self.text_label = QLabel(self.tr("Текст аннотации:"), self)
        layout.addWidget(self.text_label)

        self.text_editor = QPlainTextEdit(self)
        self.text_editor.setObjectName("MainAnnotationDialogText")
        self.text_editor.setAccessibleName(self.tr("Главная аннотация"))
        self.text_editor.setPlainText(str(text or ""))
        self.text_editor.setPlaceholderText(
            self.tr("Введите главную аннотацию для выбранного элемента...")
        )
        layout.addWidget(self.text_editor, 1)

        self.buttons = buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Save
            | QDialogButtonBox.StandardButton.Cancel,
            parent=self,
        )
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)
        self.save_shortcut = QShortcut(self)
        self.save_shortcut.setKeys([
            QKeySequence("Ctrl+Return"), QKeySequence("Ctrl+Enter"),
        ])
        self.save_shortcut.activated.connect(self.accept)
        buttons.button(QDialogButtonBox.StandardButton.Save).setToolTip(
            self.tr("Сохранить аннотацию (Ctrl+Enter)")
        )
        self.text_editor.setFocus()

    def changeEvent(self, event) -> None:
        super().changeEvent(event)
        if event.type() == QEvent.Type.LanguageChange:
            self.setWindowTitle(self.tr("Редактор главной аннотации"))
            self.text_label.setText(self.tr("Текст аннотации:"))
            self.text_editor.setAccessibleName(self.tr("Главная аннотация"))
            self.text_editor.setPlaceholderText(
                self.tr("Введите главную аннотацию для выбранного элемента...")
            )
            self.buttons.button(QDialogButtonBox.StandardButton.Save).setToolTip(
                self.tr("Сохранить аннотацию (Ctrl+Enter)")
            )

    def annotation_text(self) -> str:
        return self.text_editor.toPlainText()


class ElementPropertiesWidget(QWidget):
    main_annotation_changed = Signal(str)  # new_text
    main_annotation_voice_requested = Signal()
    markup_type_changed = Signal(str, str)  # type_catalog_id, type_id

    def __init__(self, parent=None):
        super().__init__(parent)
        self._init_ui()

    def _init_ui(self):
        self._layout = QVBoxLayout(self)
        self._layout.setContentsMargins(0, 0, 0, 0)
        self._layout.setSpacing(8)

        type_row = QHBoxLayout()
        self.markup_type_label = QLabel(self.tr("Тип разметки:"), self)
        type_row.addWidget(self.markup_type_label)

        self.markup_type_combo = QComboBox(self)
        self.markup_type_combo.setObjectName("AnnotationMarkupTypeCombo")
        self.markup_type_combo.setMinimumContentsLength(12)
        self.markup_type_combo.setSizeAdjustPolicy(
            QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon
        )
        self.markup_type_label.setBuddy(self.markup_type_combo)
        self.markup_type_combo.currentIndexChanged.connect(
            self._on_markup_type_changed
        )
        type_row.addWidget(self.markup_type_combo, 1)
        self._layout.addLayout(type_row)

        # Main Annotation
        self.main_annotation_label = QLabel(self.tr("Главная аннотация:"), self)
        self._layout.addWidget(self.main_annotation_label)

        self.main_annotation_edit = AnnotationTextEdit(self)
        self.main_annotation_edit.setObjectName("MainAnnotationTextEdit")
        self.main_annotation_label.setBuddy(self.main_annotation_edit)
        self.main_annotation_edit.setPlaceholderText(
            self.tr("Введите главную аннотацию для выбранного элемента...")
        )
        self.main_annotation_edit.setSizePolicy(
            QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding
        )
        self.main_annotation_edit.textChanged.connect(
            self._on_main_annotation_text_changed
        )
        self._layout.addWidget(self.main_annotation_edit, 3)

        self.main_annotation_voice_button = VoiceInputButton(
            tooltip=self.tr("Ввести главную аннотацию голосом"),
            accessible_name=self.tr("Голосовой ввод главной аннотации"),
            parent=self,
        )
        self.main_annotation_voice_button.setObjectName(
            "MainAnnotationVoiceInputButton"
        )
        self.main_annotation_voice_button.requested.connect(
            self.main_annotation_voice_requested
        )
        self.open_annotation_editor_button = QToolButton(self)
        self.open_annotation_editor_button.setObjectName(
            "OpenMainAnnotationEditorButton"
        )
        self.open_annotation_editor_button.setIcon(
            load_icon(
                "edit_annotation.svg",
                QStyle.StandardPixmap.SP_FileDialogDetailedView,
            )
        )
        self.open_annotation_editor_button.setIconSize(QSize(18, 18))
        self.open_annotation_editor_button.setMinimumSize(30, 30)
        self.open_annotation_editor_button.setAutoRaise(True)
        self.open_annotation_editor_button.setToolTip(
            self.tr("Открыть аннотацию в текстовом редакторе")
        )
        self.open_annotation_editor_button.setAccessibleName(
            self.tr("Открыть редактор главной аннотации")
        )
        self.open_annotation_editor_button.clicked.connect(
            self._open_annotation_editor
        )
        self.main_annotation_edit.add_action_button(self.open_annotation_editor_button)
        self.main_annotation_edit.add_action_button(self.main_annotation_voice_button)
        QWidget.setTabOrder(self.main_annotation_edit, self.open_annotation_editor_button)
        QWidget.setTabOrder(self.open_annotation_editor_button, self.main_annotation_voice_button)

        # OCR Text (Read-only) - shown only for Text/OCR mode
        self.ocr_text_label = QLabel(self.tr("Распознанный текст (OCR):"), self)
        self._layout.addWidget(self.ocr_text_label)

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
        self._layout.addWidget(self.ocr_text_edit, 2)

        # Hide the OCR field by default
        self.ocr_text_label.setVisible(False)
        self.ocr_text_edit.setVisible(False)

        # UI Label (OmniParser) - shown for OmniParser mode
        self.ui_label_label = QLabel(self.tr("UI Элемент (OmniParser):"), self)
        self._layout.addWidget(self.ui_label_label)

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
        self._layout.addWidget(self.ui_label_edit, 2)

        # Hide the UI Label field by default
        self.ui_label_label.setVisible(False)
        self.ui_label_edit.setVisible(False)
        self.retranslate_ui()

    def retranslate_ui(self) -> None:
        self.markup_type_label.setText(self.tr("Тип разметки:"))
        self.markup_type_combo.setAccessibleName(self.tr("Тип разметки"))
        if self.markup_type_combo.count():
            self.markup_type_combo.setItemText(0, self.tr("Generic"))
        self.main_annotation_label.setText(self.tr("Главная аннотация:"))
        self.main_annotation_edit.setAccessibleName(self.tr("Главная аннотация"))
        self.main_annotation_edit.setPlaceholderText(self.tr("Введите аннотацию…"))
        self.open_annotation_editor_button.setToolTip(
            self.tr("Открыть аннотацию в отдельном редакторе")
        )
        self.open_annotation_editor_button.setAccessibleName(
            self.tr("Открыть редактор главной аннотации")
        )
        self.main_annotation_voice_button.setToolTip(
            self.tr("Ввести главную аннотацию голосом")
        )
        self.main_annotation_voice_button.setAccessibleName(
            self.tr("Голосовой ввод главной аннотации")
        )
        self.ocr_text_label.setText(self.tr("Распознанный текст (OCR):"))
        self.ocr_text_edit.setPlaceholderText(self.tr("Нет распознанного текста"))
        self.ui_label_label.setText(self.tr("UI Элемент (OmniParser):"))
        self.ui_label_edit.setPlaceholderText(self.tr("Нет данных OmniParser"))

    def changeEvent(self, event) -> None:
        super().changeEvent(event)
        if event.type() == QEvent.Type.LanguageChange:
            self.retranslate_ui()

    def _on_main_annotation_text_changed(self):
        """Internal slot for handling a text change; emits the external signal."""
        current_text = self.main_annotation_edit.toPlainText()
        self.main_annotation_changed.emit(current_text)

    def _open_annotation_editor(self) -> None:
        dialog = AnnotationEditorDialog(
            self.main_annotation_edit.toPlainText(),
            parent=self,
        )
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return
        self.main_annotation_edit.setPlainText(dialog.annotation_text())

    def _on_markup_type_changed(self):
        data = self.markup_type_combo.currentData()
        if isinstance(data, dict):
            self.markup_type_changed.emit(
                str(data.get("type_catalog_id") or ""),
                str(data.get("type_id") or ""),
            )

    def set_markup_type_catalog(
        self,
        catalog: dict | None,
        *,
        current_type_catalog_id: str = "",
        current_type_id: str = "",
    ) -> None:
        with QSignalBlocker(self.markup_type_combo):
            self.markup_type_combo.clear()
            self.markup_type_combo.addItem(
                self.tr("Generic"),
                {"type_catalog_id": "", "type_id": ""},
            )
            catalog_payload = catalog if isinstance(catalog, dict) else {}
            catalog_id = str(catalog_payload.get("catalog_id") or "").strip()
            type_rows = catalog_payload.get("types")
            if isinstance(type_rows, (list, tuple)):
                for item in type_rows:
                    if not isinstance(item, dict):
                        continue
                    type_id = str(item.get("type_id") or "").strip().upper()
                    if not type_id:
                        continue
                    label = str(item.get("label") or type_id).strip()
                    self.markup_type_combo.addItem(
                        f"{label} ({catalog_id}:{type_id})",
                        {"type_catalog_id": catalog_id, "type_id": type_id},
                    )
            current_catalog = str(current_type_catalog_id or "").strip()
            current_type = str(current_type_id or "").strip().upper()
            index = 0
            for row in range(self.markup_type_combo.count()):
                data = self.markup_type_combo.itemData(row)
                if not isinstance(data, dict):
                    continue
                if (
                    str(data.get("type_catalog_id") or "") == current_catalog
                    and str(data.get("type_id") or "") == current_type
                ):
                    index = row
                    break
            else:
                if current_catalog and current_type:
                    self.markup_type_combo.addItem(
                        self.tr("Foreign: {catalog}:{type_id}").format(
                            catalog=current_catalog,
                            type_id=current_type,
                        ),
                        {
                            "type_catalog_id": current_catalog,
                            "type_id": current_type,
                        },
                    )
                    index = self.markup_type_combo.count() - 1
            self.markup_type_combo.setCurrentIndex(index)

    def set_element_data(
        self,
        main_text: str,
        ocr_text: str = "",
        ui_label: str = "",
        *,
        markup_type_catalog: dict | None = None,
        current_type_catalog_id: str = "",
        current_type_id: str = "",
    ):
        """Sets the element data into the widget."""
        self.set_markup_type_catalog(
            markup_type_catalog,
            current_type_catalog_id=current_type_catalog_id,
            current_type_id=current_type_id,
        )
        self.set_main_annotation_text(main_text)

        self.ocr_text_edit.setPlainText(ocr_text if ocr_text is not None else "")
        self.ui_label_edit.setPlainText(ui_label if ui_label is not None else "")

    def set_main_annotation_text(self, text: str | None) -> None:
        """Synchronize model text without replacing an identical document.

        The editor emits ``textChanged`` synchronously. Reapplying that same text
        would recreate its document and move the caret to the beginning.
        """
        normalized_text = text if text is not None else ""
        if self.main_annotation_edit.toPlainText() == normalized_text:
            return
        with QSignalBlocker(self.main_annotation_edit):
            self.main_annotation_edit.setPlainText(normalized_text)

    def get_annotation_text(self) -> str:
        """Returns the current text of the main annotation."""
        return self.main_annotation_edit.toPlainText()

    def show_ocr_field(self, visible: bool):
        """Shows or hides the OCR text field."""
        self.ocr_text_label.setVisible(visible)
        self.ocr_text_edit.setVisible(visible)

    def show_ui_label_field(self, visible: bool):
        """Shows or hides the UI Label (OmniParser) field."""
        self.ui_label_label.setVisible(visible)
        self.ui_label_edit.setVisible(visible)

    def set_enabled_state(self, enabled: bool):
        """Enables or disables the annotation editing widgets."""
        self.markup_type_label.setVisible(enabled)
        self.markup_type_combo.setEnabled(enabled)
        self.markup_type_combo.setVisible(enabled)

        self.main_annotation_label.setVisible(enabled)
        self.main_annotation_edit.setEnabled(enabled)
        self.main_annotation_edit.setVisible(enabled)
        self.main_annotation_voice_button.setEnabled(enabled)
        self.main_annotation_voice_button.setVisible(enabled)
        self.open_annotation_editor_button.setEnabled(enabled)
        self.open_annotation_editor_button.setVisible(enabled)

        # The OCR and UI Label fields are managed separately
        # When disabling, hide them
        if not enabled:
            self.markup_type_combo.clear()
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
                self.tr("Введите аннотацию…")
            )
