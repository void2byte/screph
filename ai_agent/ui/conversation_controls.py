"""Conversation and backend selection; account setup reuses the LLM card."""

from PySide6.QtCore import QObject, QSignalBlocker, Signal, Qt
from PySide6.QtWidgets import QDialog, QPushButton, QVBoxLayout

from ai_agent.backends.contracts import SCREPH_BACKENDS
from ai_agent.model_access import READY, REFUSED
from ui_common.agent_chat.controls import ChatChoiceCombo, ChatOptionsMenu
from ui_common.combobox import set_combo_item_enabled
from ui_common.icons import themed_icon

from .responder_choice import ResponderChoice


class ConversationControls(QObject):
    backend_selected = Signal(str)
    model_selected = Signal(str)
    source_selected = Signal(str)

    def __init__(self, settings_manager, parent):
        super().__init__(parent)
        self.settings_manager = settings_manager
        self.backend = ResponderChoice(parent)
        self.model = ChatChoiceCombo(parent, compact_model=True)
        self.options_menu = ChatOptionsMenu(parent)
        self._native = False
        self._refused = False
        self._displayed = True
        self.options_menu.setIcon(themed_icon("link"))
        self.options_menu.setObjectName("agentConnectionOptions")
        self.provider = ChatChoiceCombo(self.options_menu.body)
        self.provider.setObjectName("agentCodexProvider")
        self._source = "chatgpt"
        self._proxy_models = ()
        for widget, name in ((self.backend, "agentBackend"),
                             (self.model, "agentCodexModel")):
            widget.setObjectName(name)
        for backend in SCREPH_BACKENDS:
            self.backend.addItem(backend.title, backend.id)
        self.connection_button = QPushButton(self.options_menu.body)
        self.options_menu.content_layout.addWidget(self.provider)
        self.options_menu.content_layout.addWidget(self.connection_button)
        self.backend.activated.connect(lambda _: self.backend_selected.emit(self.backend.currentData()))
        self.model.activated.connect(lambda _: self.model_selected.emit(self.model.currentData()))
        self.provider.activated.connect(self._provider_changed)
        self.connection_button.clicked.connect(self._connection)
        self.retranslate_ui()

    def retranslate_ui(self):
        self.options_menu.setTitle(self.tr("Подключение и поставщик"))
        self.backend.setAccessibleName(self.tr("Кто отвечает"))
        self.backend.setToolTip(self.tr(
            "Кто отвечает: агент Screph или чат Claude Code и Codex, который можно подключить по MCP. "
            "Для другого исполнителя начинается новый диалог, прежний остаётся в истории."))
        self.backend.setItemData(self.backend.findData("openhands"), self.tr(
            "OpenHands: API и локальные модели, история диалога и шаги плана. Другое подключение открывается в новом диалоге. Отмена ожидает завершения текущего запроса к модели."
        ), Qt.ItemDataRole.ToolTipRole)
        self.model.setAccessibleName(self.tr("Модель этого диалога"))
        self.provider.setAccessibleName(self.tr("Поставщик моделей OpenCodex"))
        self.connection_button.setText(self.tr("Подключение Codex"))
        self.model.setToolTip(self.tr("Модель этого диалога. Codex хранит собственную историю; модель по умолчанию для агента применяется только к новым диалогам."))
        index = self.model.findData("")
        if index >= 0:
            self.model.setItemText(index, self.tr("Выберите модель OpenCodex") if self._source == "opencodex"
                                   else self.tr("Модель аккаунта по умолчанию"))
        index = self.provider.findData("")
        if index >= 0:
            self.provider.setItemText(index, self.tr("Все поставщики"))

    def set_displayed(self, displayed):
        self._displayed = displayed
        self.backend.setVisible(displayed)
        self.model.setVisible(displayed and self._native)
        self.options_menu.menuAction().setVisible(displayed and self._native)

    def set_editable(self, editable):
        self.backend.setEnabled(editable)
        self.model.setEnabled(editable and not self._refused)
        self.options_menu.setEnabled(editable)

    def render(self, binding, access):
        blockers = [QSignalBlocker(w) for w in (self.backend, self.model, self.provider)]
        self.backend.setCurrentIndex(self.backend.findData(binding["backend_id"]))
        native = binding["backend_id"] == "codex"
        self._source = binding.get("profile_id") or "chatgpt"
        proxy = native and self._source == "opencodex"
        self.provider.setVisible(proxy)
        self._native = native
        self.set_displayed(self._displayed)
        self.model.clear()
        self.model.addItem(self.tr("Выберите модель OpenCodex") if proxy else self.tr("Модель аккаунта по умолчанию"), "")
        if proxy:
            from runtime.agent_hosts.opencodex.client import OpenCodexConnection, cached_models
            self._proxy_models = cached_models(OpenCodexConnection(self.settings_manager).base_url)
            self.provider.clear()
            self.provider.addItem(self.tr("Все поставщики"), "")
            for name in sorted({m.provider for m in self._proxy_models}):
                self.provider.addItem(name, name)
            for model in self._proxy_models:
                self.model.addItem(model.label, model.id)
        elif native:
            from llm.core.chatgpt import get_chatgpt_service

            for model in get_chatgpt_service(self.settings_manager).snapshot.models:
                self.model.addItem(model.label, model.id)
        model_id = binding["model_id"]
        refused = native and access.state == REFUSED
        if refused:
            # No model can answer, so the name of one would promise too much. The dialogue keeps its choice.
            self.model.clear()
            self.model.addItem(self.tr("Нет доступных моделей"), model_id)
        elif self.model.findData(model_id) < 0:
            missing = native and access.account and access.state == READY
            self.model.addItem(self.tr("{model} · нет в аккаунте").format(model=model_id) if missing else model_id,
                               model_id)
            set_combo_item_enabled(self.model, self.model.count() - 1, not missing)
        self.model.setCurrentIndex(self.model.findData(model_id))
        self._refused = refused
        self.model.setEnabled(self.backend.isEnabled() and not refused)
        del blockers
        for choice in (self.backend, self.model):  # the row has not heard of the new texts either
            choice.updateGeometry()

    def _provider_changed(self):
        current = self.model.currentData()
        with QSignalBlocker(self.model):
            self.model.clear()
            self.model.addItem(self.tr("Выберите модель OpenCodex"), "")
            for model in self._proxy_models:
                if not self.provider.currentData() or model.provider == self.provider.currentData():
                    self.model.addItem(model.label, model.id)
            if self.model.findData(current) >= 0:
                self.model.setCurrentIndex(self.model.findData(current))
            elif current:
                # Filtering choices must not hide the model that will run.
                self.model.addItem(current, current)
                self.model.setCurrentIndex(self.model.findData(current))

    def _connection(self):
        from llm.ui.codex_connection import CodexConnectionCard

        dialog = QDialog(self.parent())
        dialog.setWindowTitle(self.tr("Подключение Codex"))
        dialog.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        layout = QVBoxLayout(dialog)
        card = CodexConnectionCard(self.settings_manager, dialog, source=self._source)
        card.source_selected.connect(self.source_selected)
        card.connection_changed.connect(lambda: self.model_selected.emit(str(self.model.currentData() or "")))
        layout.addWidget(card)
        dialog.show()
