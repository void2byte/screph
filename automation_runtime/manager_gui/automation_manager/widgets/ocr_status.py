"""OCR readiness projection and language selector for Automation Manager."""

from collections.abc import Mapping

from PySide6.QtCore import Signal, QEvent, QCoreApplication, QT_TRANSLATE_NOOP
from PySide6.QtWidgets import (
    QWidget,
    QHBoxLayout,
    QLabel,
    QComboBox,
)


class OcrStatusWidget(QWidget):
    """Render OCR readiness reported for the selected script.runtime."""

    language_changed = Signal(str)

    LANGUAGES = [
        ("rus", QT_TRANSLATE_NOOP("OcrStatusWidget", "Русский")),
        ("eng", QT_TRANSLATE_NOOP("OcrStatusWidget", "English")),
        ("rus+eng", QT_TRANSLATE_NOOP("OcrStatusWidget", "Русский + English")),
    ]

    def __init__(self, parent=None):
        super().__init__(parent)
        self._ocr_available = False
        self._ocr_status_error = ""
        self._ocr_version = ""
        self._setup_ui()

    def _setup_ui(self):
        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)

        self.status_label = QLabel()
        layout.addWidget(self.status_label)

        self.lang_combo = QComboBox()
        self.lang_combo.setFixedWidth(150)
        self.lang_combo.currentIndexChanged.connect(self._on_language_changed)
        layout.addWidget(self.lang_combo)
        self.retranslate_ui()

    def set_readiness(self, readiness: Mapping[str, object] | None) -> None:
        """Apply owner-provided readiness; never probe the Manager environment."""

        payload = readiness or {}
        self._ocr_available = bool(payload.get("ready"))
        self._ocr_version = str(payload.get("version") or "").strip()
        detail = str(payload.get("detail") or "").strip()
        repair_hint = str(payload.get("repair_hint") or "").strip()
        self._ocr_status_error = " ".join(
            value for value in (detail, repair_hint) if value
        )
        self.lang_combo.setEnabled(True)
        self.retranslate_ui()

    def _on_language_changed(self, index: int):
        code = self.lang_combo.itemData(index)
        if code:
            self.language_changed.emit(code)

    def is_ocr_available(self) -> bool:
        """Return readiness for the selected script/OCR runtime pair."""

        return self._ocr_available

    def get_language(self) -> str:
        """Returns the currently selected language."""
        return self.lang_combo.currentData() or "rus"

    def set_language(self, lang: str):
        """Sets the language."""
        for i in range(self.lang_combo.count()):
            if self.lang_combo.itemData(i) == lang:
                self.lang_combo.setCurrentIndex(i)
                break

    def refresh_status(self):
        """Reset the projection until the GUI owner performs inspection."""

        self.set_readiness(None)

    def retranslate_ui(self) -> None:
        current_language = self.get_language()
        self.lang_combo.blockSignals(True)
        self.lang_combo.clear()
        for code, name in self.LANGUAGES:
            self.lang_combo.addItem(
                QCoreApplication.translate("OcrStatusWidget", name),
                code,
            )
        index = self.lang_combo.findData(current_language)
        if index >= 0:
            self.lang_combo.setCurrentIndex(index)
        self.lang_combo.blockSignals(False)

        self.status_label.setText(
            self.tr("🟢 OCR") if self._ocr_available else self.tr("🔴 OCR")
        )
        if self._ocr_available:
            detail = self.tr("Tesseract OCR доступен")
            if self._ocr_version:
                detail = f"{detail}: {self._ocr_version}"
            self.status_label.setToolTip(detail)
        elif self._ocr_status_error:
            self.status_label.setToolTip(
                self.tr("OCR недоступен: {error}").format(error=self._ocr_status_error)
            )
        else:
            self.status_label.setToolTip(self.tr("Статус OCR не проверен"))

    def changeEvent(self, event) -> None:
        if event.type() == QEvent.Type.LanguageChange:
            self.retranslate_ui()
        super().changeEvent(event)
