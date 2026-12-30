"""The two parts with which the settings page begins: the agent of Screph and the connected agents."""

from __future__ import annotations

from collections import Counter
import logging

from PySide6.QtCore import QCoreApplication, QSignalBlocker, Qt, Signal
from PySide6.QtGui import QPalette
from PySide6.QtWidgets import (
    QCheckBox, QComboBox, QFormLayout, QGroupBox, QHBoxLayout, QLabel, QPushButton, QSizePolicy, QVBoxLayout,
    QWidget)

from llm.core.codex_routes import offered_reasoning_efforts
from runtime.agent_hosts.codex.settings import selected_source
from settings_modules.history_ui_actions import user_settings_action
from ui_common.information_popover import InformationButton

from .backends.contracts import (
    API_KEY, BETWEEN_STEPS, CHATGPT_ACCOUNT, CODEX, CONNECTED_AGENT, IN_OWN_APPLICATION, IN_SCREPH, IN_TURN,
    NEXT_CALL, OPENCODEX, OWN_APPLICATION, SCREPH_BACKENDS, SCREPH_LOOP, BackendDescriptor)
from .external.access import set_connected_agents_access
from .external.activity import client_title, external_agent_activity
from .external.agent_records_dialog import OFFER_KEY, open_agent_records
from .model_access import model_access
from .settings_access import AIAgentSettingsAccess

ADD_KEY = "ai_agent.connected_agents.add_records"
logger = logging.getLogger(__name__)


def configure_combo(combo: QComboBox) -> None:
    combo.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
    combo.setMinimumWidth(260)


def secondary_label(parent: QWidget | None = None) -> QLabel:
    label = QLabel(parent)
    label.setWordWrap(True)
    label.setTextFormat(Qt.TextFormat.PlainText)
    label.setForegroundRole(QPalette.ColorRole.PlaceholderText)
    return label


def agent_place(agent: BackendDescriptor) -> str:
    return {
        IN_SCREPH: QCoreApplication.translate(
            "AgentDescriptions", "Работает внутри Screph: окно «Агенты», агент обработки и голосовые запросы."),
        IN_OWN_APPLICATION: QCoreApplication.translate(
            "AgentDescriptions", "Claude Code, Codex и другие работают в своих приложениях и обращаются к Screph."),
    }[agent.place]


def agent_facts(agent: BackendDescriptor, payments: tuple[str, ...] = ()) -> str:
    """Who pays for the model and when the agent reads a new message, a line for each.

    ``payments``: those in use now, otherwise all which the agent can have.
    """
    payers = {
        API_KEY: QCoreApplication.translate("AgentDescriptions", "ваш ключ API"),
        CHATGPT_ACCOUNT: QCoreApplication.translate("AgentDescriptions", "ваш аккаунт ChatGPT"),
        OPENCODEX: QCoreApplication.translate("AgentDescriptions", "подключения OpenCodex"),
        OWN_APPLICATION: QCoreApplication.translate("AgentDescriptions", "в приложении самого агента"),
    }
    reads = {
        IN_TURN: QCoreApplication.translate("AgentDescriptions", "сразу, не прерывая работу"),
        BETWEEN_STEPS: QCoreApplication.translate("AgentDescriptions", "между шагами работы"),
        NEXT_CALL: QCoreApplication.translate("AgentDescriptions", "при следующем обращении к Screph"),
    }
    return "\n".join((
        QCoreApplication.translate("AgentDescriptions", "Оплата модели: {who}.").format(
            who=QCoreApplication.translate("AgentDescriptions", " или ").join(
                payers[item] for item in payments or agent.payments)),
        QCoreApplication.translate("AgentDescriptions", "Сообщение во время работы читает {when}.").format(
            when=reads[agent.reads_messages])))


def agent_abilities(agent: BackendDescriptor) -> str:
    abilities = [text for has, text in (
        (agent.images, QCoreApplication.translate("AgentDescriptions", "смотреть разрешённые изображения")),
        (agent.subagents, QCoreApplication.translate("AgentDescriptions", "поручать части задачи субагентам")),
    ) if has]
    return QCoreApplication.translate("AgentDescriptions", "Может {what}.").format(
        what=QCoreApplication.translate("AgentDescriptions", " и ").join(abilities)) if abilities else ""


class ScrephAgentGroup(QGroupBox):
    """The agent which works inside Screph: its switch, who executes it and what that costs."""

    changed = Signal()
    models_requested = Signal()

    def __init__(self, settings, parent=None):
        super().__init__(parent)
        self.setObjectName("screphAgentGroup")
        self._settings = settings
        self.place_label = secondary_label(self)
        self.enabled_checkbox = QCheckBox(self)
        self.backend_label = QLabel(self)
        self.backend_combo = QComboBox(self)
        configure_combo(self.backend_combo)
        for backend in SCREPH_BACKENDS:
            self.backend_combo.addItem(backend.title, backend.id)
        self.backend_label.setBuddy(self.backend_combo)
        self.differences_button = InformationButton(self)
        self.differences_button.setObjectName("agentExecutorDifferences")
        self.facts_label = secondary_label(self)
        self.effort_label = QLabel(self)
        self.effort_combo = QComboBox(self)
        self.effort_combo.setObjectName("agentCodexReasoningEffort")
        configure_combo(self.effort_combo)
        self.effort_label.setBuddy(self.effort_combo)
        self.access_label = QLabel(self)
        self.access_label.setObjectName("screphAgentAccess")
        self.access_label.setWordWrap(True)
        self.access_label.setTextFormat(Qt.TextFormat.PlainText)
        self.models_button = QPushButton(self)
        self.models_button.setObjectName("agentModelConnections")

        self._form = form = QFormLayout(self)
        form.setLabelAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        form.addRow(self.place_label)
        form.addRow(self.enabled_checkbox)
        executor = QHBoxLayout()
        executor.addWidget(self.backend_combo)
        executor.addWidget(self.differences_button)
        executor.addStretch(1)
        form.addRow(self.backend_label, executor)
        form.addRow("", self.facts_label)
        form.addRow("", self.access_label)
        form.addRow(self.effort_label, self.effort_combo)
        form.addRow("", self.models_button)

        self.enabled_checkbox.toggled.connect(self.changed)
        self.backend_combo.currentIndexChanged.connect(self._backend_changed)
        self.effort_combo.currentIndexChanged.connect(self.changed)
        self.models_button.clicked.connect(self.models_requested)
        self.retranslate_ui()

    def values(self) -> dict:
        """The part of the page's view model which this group edits."""
        return {"enabled": self.enabled_checkbox.isChecked(),
                "default_backend": self.backend_combo.currentData(),
                "codex_reasoning_effort": self.effort_combo.currentData()}

    def show_values(self, view_model) -> None:
        with QSignalBlocker(self.enabled_checkbox), QSignalBlocker(self.backend_combo):
            self.enabled_checkbox.setChecked(view_model.enabled)
            self.backend_combo.setCurrentIndex(self.backend_combo.findData(view_model.default_backend))
        self._offer_efforts(view_model.codex_reasoning_effort)
        self.refresh()

    def refresh(self) -> None:
        """What other pages decide: the connection of the models and the depths which Codex has told."""
        self._offer_efforts(self.effort_combo.currentData())
        backend = next(item for item in SCREPH_BACKENDS if item.id == self.backend_combo.currentData())
        self._form.setRowVisible(self.effort_combo, backend is CODEX)
        payments = ()
        try:
            if backend is CODEX:
                payments = (OPENCODEX if selected_source(self._settings) == "opencodex" else CHATGPT_ACCOUNT,)
            text = model_access(self._settings, backend).text
        except Exception:
            # A key store or a settings file which cannot be read: the page of the connections shows the reason.
            logger.exception("The connection of the models of the agent could not be read")
            text = self.tr("Не удалось прочитать подключение к модели.")
        self.facts_label.setText(agent_facts(backend, payments) + "\n" + agent_abilities(backend))
        self.access_label.setText(text)

    def _backend_changed(self) -> None:
        self.refresh()
        self.changed.emit()

    def _offer_efforts(self, chosen: str) -> None:
        """The person's choice stays in the list even when the model has no such depth."""
        offered = offered_reasoning_efforts(self._settings)
        if chosen and chosen not in offered:
            offered = (*offered, chosen)
        with QSignalBlocker(self.effort_combo):
            self.effort_combo.clear()
            for effort in offered:
                self.effort_combo.addItem(self._effort_title(effort), effort)
            self.effort_combo.setCurrentIndex(max(0, self.effort_combo.findData(chosen)))

    def _effort_title(self, effort: str) -> str:
        return {"none": self.tr("Без рассуждения"), "minimal": self.tr("Минимальная"), "low": self.tr("Низкая"),
                "medium": self.tr("Средняя"), "high": self.tr("Высокая"),
                "xhigh": self.tr("Очень высокая")}.get(effort, effort)

    def retranslate_ui(self) -> None:
        self.setTitle(self.tr("Агент Screph"))
        self.place_label.setText(agent_place(SCREPH_LOOP))
        self.enabled_checkbox.setText(self.tr("Включить агента Screph"))
        self.backend_label.setText(self.tr("Исполнитель для новых диалогов:"))
        self.differences_button.set_content(self.tr("Чем отличаются исполнители"), "\n\n".join(
            f"{backend.title}\n{agent_facts(backend)}" for backend in SCREPH_BACKENDS))
        self.effort_label.setText(self.tr("Глубина рассуждения Codex:"))
        self.effort_combo.setToolTip(self.tr(
            "Чем глубже рассуждение, тем дольше ответ и больше расход. "
            "Действует со следующего сообщения, и в прежних диалогах тоже."))
        self.models_button.setText(self.tr("Подключения к моделям…"))
        self.refresh()


class ConnectedAgentsGroup(QGroupBox):
    """Agents which work in their own applications: their access to Screph and who is on the line."""

    connection_requested = Signal()
    practice_requested = Signal()

    def __init__(self, settings, parent=None):
        super().__init__(parent)
        self.setObjectName("connectedAgentsGroup")
        self.settings_manager = settings  # the name by which ``user_settings_action`` finds the history
        self.place_label = secondary_label(self)
        self.access_checkbox = QCheckBox(self)
        self.access_checkbox.setObjectName("connectedAgentsAccess")
        self.access_hint = secondary_label(self)
        self.error_label = QLabel(self)
        self.error_label.setWordWrap(True)
        self.error_label.hide()
        self.online_status_label = QLabel(self)
        self.online_status_label.setObjectName("connectedAgentsOnline")
        self.online_status_label.setWordWrap(True)
        self.online_status_label.setTextFormat(Qt.TextFormat.PlainText)
        self.facts_label = secondary_label(self)
        self.connection_button = QPushButton(self)
        self.connection_button.setObjectName("agentExternalConnectionButton")
        self.practice_button = QPushButton(self)
        self.practice_button.setObjectName("agentMcpPracticeButton")
        self.records_label = secondary_label(self)
        self.add_records_checkbox = QCheckBox(self)
        self.add_records_checkbox.setObjectName("agentRecordsAutomatic")
        self.offer_records_checkbox = QCheckBox(self)
        self.offer_records_checkbox.setObjectName("agentRecordsOffer")
        self.records_button = QPushButton(self)
        self.records_button.setObjectName("agentRecordsButton")
        layout = QVBoxLayout(self)
        for widget in (self.place_label, self.access_checkbox, self.access_hint, self.error_label,
                       self.online_status_label, self.facts_label):
            layout.addWidget(widget)
        # One under the other: side by side the two captions scrolled the page sideways in a 900 px window.
        for button in (self.connection_button, self.practice_button):
            layout.addWidget(button, 0, Qt.AlignmentFlag.AlignLeft)
        for widget in (self.records_label, self.add_records_checkbox, self.offer_records_checkbox):
            layout.addWidget(widget)
        layout.addWidget(self.records_button, 0, Qt.AlignmentFlag.AlignLeft)
        # ``clicked`` calls a decorated method without its argument.
        self.access_checkbox.clicked.connect(lambda allowed: self._switch(allowed))
        self.add_records_checkbox.clicked.connect(lambda chosen: self._save(ADD_KEY, chosen))
        self.offer_records_checkbox.clicked.connect(lambda chosen: self._save(OFFER_KEY, chosen))
        self.records_button.clicked.connect(self._open_records)
        self.connection_button.clicked.connect(self.connection_requested)
        self.practice_button.clicked.connect(self.practice_requested)
        activity = external_agent_activity()
        activity.access_changed.connect(self.refresh)
        activity.changed.connect(self._show_sessions)
        self.retranslate_ui()

    def refresh(self) -> None:
        access = AIAgentSettingsAccess(self.settings_manager)
        self.access_checkbox.setChecked(access.connected_agents_enabled())
        self.add_records_checkbox.setChecked(access.adds_agent_records())
        self.offer_records_checkbox.setChecked(access.offers_agent_records())
        self.offer_records_checkbox.setEnabled(not access.adds_agent_records())  # then nothing is left to offer
        self.error_label.hide()
        self._show_sessions()

    @user_settings_action
    def _switch(self, allowed: bool) -> None:
        if not set_connected_agents_access(self.settings_manager, allowed):
            self.refresh()
            self.error_label.show()

    @user_settings_action
    def _save(self, key: str, chosen: bool) -> None:
        saved = self.settings_manager.set_setting(key, chosen) is not False
        self.refresh()
        self.error_label.setVisible(not saved)

    def _open_records(self) -> None:
        open_agent_records(self.window(), self.settings_manager)

    def _show_sessions(self) -> None:
        names = Counter(client_title(row.name) for row in external_agent_activity().sessions() if row.connected)
        self.online_status_label.setText(self.tr("Сейчас на связи: {names}.").format(names=", ".join(
            f"{name} ({count})" if count > 1 else name for name, count in names.items())) if names
            else self.tr("Сейчас на связи никого нет."))

    def retranslate_ui(self) -> None:
        self.setTitle(self.tr("Подключённые агенты"))
        self.place_label.setText(agent_place(CONNECTED_AGENT))
        self.access_checkbox.setText(self.tr("Открыть подключённым агентам доступ к Screph"))
        self.access_hint.setText(self.tr(
            "Без доступа агент видит только состояние программы и свои задачи. Когда вы закрываете доступ, начатая "
            "работа агентов останавливается, а непрочитанные сообщения ждут. Включение само ничего не начинает: "
            "остановленную работу продолжают в её диалоге."))
        self.error_label.setText(self.tr("Не удалось сохранить настройку."))
        self.facts_label.setText(agent_facts(CONNECTED_AGENT) + "\n" + agent_abilities(CONNECTED_AGENT))
        self.connection_button.setText(self.tr("Подключить агента…"))
        self.connection_button.setToolTip(self.tr("Подключить Claude Code, Codex или другого агента к этой Screph"))
        self.records_label.setText(self.tr(
            "Агенту хватает слов «подключись к Screph», если у него есть короткая запись о том, где она находится."))
        self.add_records_checkbox.setText(self.tr("При запуске добавлять запись найденным агентам без вопроса"))
        self.offer_records_checkbox.setText(self.tr("При запуске предлагать запись агентам, у которых её нет"))
        self.records_button.setText(self.tr("Найти агентов на этом компьютере…"))
        self.records_button.setToolTip(self.tr(
            "Найти Claude Code, Codex, Kimi Code и других агентов и посмотреть, что и куда будет добавлено"))
        self.practice_button.setText(self.tr("Схема: MCP и несколько агентов…"))
        self.practice_button.setToolTip(self.tr(
            "Наглядная схема работы через MCP: подключение, задачи, показ действий, ветки проекта и слияние"))
        self.refresh()


__all__ = [
    "ConnectedAgentsGroup", "ScrephAgentGroup", "agent_abilities", "agent_facts", "agent_place", "configure_combo",
    "secondary_label"]
