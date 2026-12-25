"""Native code-task model picker, projected from the selected connection."""

from PySide6.QtCore import QSignalBlocker
from PySide6.QtWidgets import QComboBox

from runtime.agent_hosts.codex.settings import selected_source, use_desktop_ui


class CodexCodingModelPicker(QComboBox):
    def __init__(self, settings, parent=None):
        super().__init__(parent)
        self.settings = settings
        self.setObjectName("codexCodingModel")
        self.setEditable(True)
        self.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self.lineEdit().editingFinished.connect(self._save)
        self.activated.connect(self._save)
        self.refresh()

    def _save(self):
        if use_desktop_ui(self.settings):
            return
        value = str(self.currentData() or "") if self.currentIndex() >= 0 and self.currentText() == self.itemText(self.currentIndex()) else self.currentText().strip()
        self.settings.set_setting("codex_cli.model", value)

    def refresh(self):
        desktop = use_desktop_ui(self.settings)
        self.setEnabled(not desktop)
        if desktop:
            with QSignalBlocker(self):
                self.clear()
                self.addItem(self.tr("Модель выбирается в Codex Desktop"), "")
            self.setToolTip(self.tr("Аккаунт и модель выбираются в графическом приложении Codex."))
            return
        source = selected_source(self.settings)
        current = str(self.settings.get_setting("codex_cli.model", "") or "")
        if source == "opencodex":
            from runtime.agent_hosts.opencodex.client import OpenCodexConnection, cached_models
            models = cached_models(OpenCodexConnection(self.settings).base_url)
        else:
            from llm.core.chatgpt import get_chatgpt_service
            models = get_chatgpt_service(self.settings).snapshot.models
        with QSignalBlocker(self):
            self.clear()
            self.addItem(self.tr("Выберите модель OpenCodex") if source == "opencodex" else self.tr("Модель аккаунта по умолчанию"), "")
            for model in models:
                self.addItem(model.label, model.id)
            index = self.findData(current)
            if index >= 0:
                self.setCurrentIndex(index)
            else:
                self.setEditText(current)
        self.setToolTip(
            self.tr(
                "Модель по умолчанию для новых кодовых заданий. Для OpenCodex выберите ID поставщика/модели из его каталога."
            )
        )
