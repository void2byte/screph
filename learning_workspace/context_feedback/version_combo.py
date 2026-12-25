"""Read-only selection among headers published by the catalog refresh owner."""

from PySide6.QtCore import QEvent
from PySide6.QtWidgets import QComboBox


class PublishedVersionCombo(QComboBox):
    def __init__(self, parent):
        super().__init__(parent)
        self.setObjectName("learningPublishedDatasetVersions")
        self._retranslate()

    def _retranslate(self):
        text = self.tr("Опубликованные версии датасетов")
        self.setAccessibleName(text)
        self.setPlaceholderText(text)
        self.setToolTip(self.tr("Версии из проверенного каталога проекта; обновляются вместе с каталогом моделей."))

    def changeEvent(self, event):
        if event.type() == QEvent.Type.LanguageChange:
            self._retranslate()
        super().changeEvent(event)
