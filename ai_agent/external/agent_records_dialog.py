"""The window which tells the agents of this computer where Screph is, and its offer after the start."""

from __future__ import annotations

import logging
import os

from PySide6.QtCore import QEvent, QObject, QSignalBlocker, Qt
from PySide6.QtGui import QTextOption
from PySide6.QtWidgets import (
    QApplication, QCheckBox, QDialog, QDialogButtonBox, QHBoxLayout, QHeaderView, QLabel, QLineEdit, QPlainTextEdit,
    QPushButton, QTreeWidget, QTreeWidgetItem, QVBoxLayout,
)

from runtime.qt_jobs import CommittedJobValue, QtJobController
from settings_modules.history_ui_actions import user_settings_action
from ui_common.agent_dialogs import mark_human_only
from ..settings_access import AIAgentSettingsAccess
from .agent_records import (
    ABSENT, CURRENT, FOREIGN, OTHER, OUTDATED, find_records, remove_record, write_record,
)

OFFER_KEY = "ai_agent.connected_agents.offer_records"
logger = logging.getLogger(__name__)


class AgentRecordsDialog(QDialog):
    def __init__(self, parent=None, *, settings_manager):
        super().__init__(parent)
        self.setObjectName("agentRecordsDialog")
        # An agent which works in this Screph must not write into the folders of others.
        mark_human_only(self)
        self.settings_manager = settings_manager
        self.view = None
        self._problem = ""  # why there is no list, or which agents were not written
        self.jobs = QtJobController(self)
        self.jobs.finished.connect(self._finished)

        layout = QVBoxLayout(self)
        self.description = self._label("agentRecordsDescription")
        layout.addWidget(self.description)
        self.agents = QTreeWidget(self)
        self.agents.setObjectName("agentRecordsAgents")
        self.agents.setColumnCount(3)
        self.agents.setRootIsDecorated(False)
        self.agents.header().setSectionResizeMode(QHeaderView.ResizeMode.ResizeToContents)
        self.agents.setTextElideMode(Qt.TextElideMode.ElideMiddle)
        self.agents.itemChanged.connect(lambda *_: self._refresh())
        layout.addWidget(self.agents, 3)
        self.status_label = self._label("agentRecordsStatus")
        layout.addWidget(self.status_label)

        self.text_label = self._label("agentRecordsTextLabel")
        layout.addWidget(self.text_label)
        self.text = QPlainTextEdit(self)
        self.text.setObjectName("agentRecordsText")
        self.text.setReadOnly(True)
        self.text.setWordWrapMode(QTextOption.WrapMode.WrapAnywhere)  # mostly long paths
        layout.addWidget(self.text, 4)

        self.other_way_label = self._label("agentRecordsOtherWay")
        layout.addWidget(self.other_way_label)
        row = QHBoxLayout()
        self.phrase = QLineEdit(self)
        self.phrase.setObjectName("agentRecordsPhrase")
        self.phrase.setReadOnly(True)
        row.addWidget(self.phrase, 1)
        self.copy_button = self._button("agentRecordsCopy", self._copy)
        row.addWidget(self.copy_button)
        layout.addLayout(row)

        self.silent_checkbox = QCheckBox(self)
        self.silent_checkbox.setObjectName("agentRecordsSilent")
        # ``clicked`` calls a decorated method without its argument.
        self.silent_checkbox.clicked.connect(lambda silent: self._set_silent(silent))
        layout.addWidget(self.silent_checkbox)
        self.buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Close, parent=self)
        self.add_button = self._button("agentRecordsAdd", self._add)
        self.buttons.addButton(self.add_button, QDialogButtonBox.ButtonRole.ActionRole)
        self.remove_button = self._button("agentRecordsRemove", self._remove)
        self.buttons.addButton(self.remove_button, QDialogButtonBox.ButtonRole.ActionRole)
        self.search_button = self._button("agentRecordsSearch", self.search)
        self.buttons.addButton(self.search_button, QDialogButtonBox.ButtonRole.ActionRole)
        # Enter pressed for something else must not write a file: no button takes it by default.
        self.buttons.button(QDialogButtonBox.StandardButton.Close).setAutoDefault(False)
        self.buttons.rejected.connect(self.reject)
        layout.addWidget(self.buttons)
        self.setMinimumWidth(480)
        self.resize(720, 640)
        self.retranslate_ui()

    def _label(self, name):
        label = QLabel(self)
        label.setObjectName(name)
        label.setWordWrap(True)
        label.setTextFormat(Qt.TextFormat.PlainText)
        return label

    def _button(self, name, command):
        button = QPushButton(self)
        button.setObjectName(name)
        button.setAutoDefault(False)
        button.clicked.connect(lambda: command())
        return button

    def present(self, view=None):
        """``view``: what the search at the start has found, otherwise the window searches itself."""
        with QSignalBlocker(self.silent_checkbox):
            self.silent_checkbox.setChecked(not AIAgentSettingsAccess(self.settings_manager).offers_agent_records())
        if view is None:
            self.search()
        else:
            self._show_view(view)
        self.show()
        self.raise_()
        self.activateWindow()

    # -- background work

    def search(self):
        self._run("find", lambda _view: ())

    def _add(self):
        chosen = self._chosen()
        self._run("add", lambda view: [record.agent for record in view.records if record.agent in chosen
                                       and record.state != CURRENT and not write_record(record, view.text)])

    def _remove(self):
        self._run("remove", lambda view: [record.agent for record in view.of(CURRENT, OUTDATED)
                                          if not remove_record(record, view.text)])

    def _run(self, kind, work):
        """``work`` returns the agents with which it failed; the list is read again after it."""
        if self.jobs.is_running:
            return
        settings_manager = self.settings_manager

        def run(_request, _token):
            view = find_records(settings_manager)
            failed = work(view)
            value = (view if kind == "find" else find_records(settings_manager), tuple(failed))
            # Committed: a written file is reported even if the window was closed meanwhile.
            return value if kind == "find" else CommittedJobValue(value)
        self.jobs.start("agent_records_" + kind, run)
        self._refresh()

    def _finished(self, result):
        if result.ok:
            view, failed = result.value
            self._show_view(view, failed)
        else:
            logger.warning("The agents were not searched: %s", result.error and result.error.exception_type)
            self._problem = self.tr("Не получилось: Screph не нашла Python или свои файлы подключения. Выберите Python "
                                    "в настройках, в разделе «Компоненты и среды», и нажмите «Искать снова».")
            self._refresh()

    def _show_view(self, view, failed=()):
        self.view = view
        self._problem = self.tr("Не удалось изменить файлы: {agents}. Причина записана в журнал Screph.").format(
            agents=", ".join(failed)) if failed else ""
        with QSignalBlocker(self.agents):
            self.agents.clear()
            for record in view.records:
                item = QTreeWidgetItem([record.agent, "", os.path.normpath(record.path)])
                item.setData(0, Qt.ItemDataRole.UserRole, record.state)
                item.setToolTip(2, item.text(2))
                if record.state in (ABSENT, OUTDATED, OTHER):
                    # Another copy of Screph keeps its record until the person decides otherwise.
                    item.setCheckState(0, Qt.CheckState.Unchecked if record.state == OTHER else Qt.CheckState.Checked)
                self.agents.addTopLevelItem(item)
        self.text.setPlainText(view.text)
        self._retranslate_view()

    def _chosen(self):
        items = (self.agents.topLevelItem(index) for index in range(self.agents.topLevelItemCount()))
        return {item.text(0) for item in items if item.checkState(0) == Qt.CheckState.Checked}

    def _copy(self):
        QApplication.clipboard().setText(self.phrase.text())

    @user_settings_action
    def _set_silent(self, silent):
        self.settings_manager.set_setting(OFFER_KEY, not silent)

    # -- texts

    def changeEvent(self, event):
        super().changeEvent(event)
        if event.type() == QEvent.Type.LanguageChange:
            self.retranslate_ui()

    def retranslate_ui(self):
        self.setWindowTitle(self.tr("Рассказать агентам о Screph"))
        self.description.setText(self.tr(
            "Чтобы агенту хватало слов «подключись к Screph», ему нужно знать, где она находится. Screph добавит "
            "отмеченным агентам короткий личный навык. Пока вы не говорите о Screph, агент помнит из него только "
            "название и одну строку. Другие файлы агентов не меняются."))
        self.agents.setHeaderLabels([self.tr("Агент"), self.tr("Запись"), self.tr("Файл")])
        self.agents.setAccessibleName(self.tr("Агенты на этом компьютере"))
        self.text_label.setText(self.tr("Что будет в каждом файле:"))
        self.text.setAccessibleName(self.tr("Текст записи"))
        self.other_way_label.setText(self.tr(
            "Можно и без записи: покажите агенту файл AGENTS.md в папке Screph. Отправьте ему эту фразу:"))
        self.phrase.setAccessibleName(self.tr("Фраза для агента"))
        self.copy_button.setText(self.tr("Скопировать"))
        self.silent_checkbox.setText(self.tr("Больше не показывать при запуске"))
        self.silent_checkbox.setToolTip(self.tr("Открыть это окно можно в настройках, в разделе «Агенты»"))
        self.add_button.setText(self.tr("Добавить"))
        self.remove_button.setText(self.tr("Убрать записи"))
        self.remove_button.setToolTip(self.tr("Удалить записи этой Screph у всех агентов из списка"))
        self.search_button.setText(self.tr("Искать снова"))
        self.buttons.button(QDialogButtonBox.StandardButton.Close).setText(self.tr("Закрыть"))
        self._retranslate_view()

    def _retranslate_view(self):
        states = {ABSENT: self.tr("нет"), CURRENT: self.tr("есть"), OUTDATED: self.tr("устарела"),
                  OTHER: self.tr("ведёт в другую Screph"), FOREIGN: self.tr("занято чужим файлом")}
        with QSignalBlocker(self.agents):
            for index in range(self.agents.topLevelItemCount()):
                item = self.agents.topLevelItem(index)
                item.setText(1, states[item.data(0, Qt.ItemDataRole.UserRole)])
        self.phrase.setText("" if self.view is None else self.tr("Подключись к Screph. Инструкция в файле {path}").format(
            path=self.view.agents_file))
        self.phrase.setCursorPosition(0)
        self._refresh()

    def _refresh(self):
        busy, view = self.jobs.is_running, self.view
        self.add_button.setEnabled(not busy and bool(self._chosen()))
        self.remove_button.setEnabled(not busy and view is not None and bool(view.of(CURRENT, OUTDATED)))
        self.search_button.setEnabled(not busy)
        self.copy_button.setEnabled(view is not None)
        text = (self.tr("Ищу агентов…") if busy else self._problem if self._problem else "" if view is None else
                self.tr("Агентов на этом компьютере не нашлось.") if not view.records else
                self.tr("Готово. Новый чат агента уже знает о Screph; открытый чат может узнать о ней после "
                        "перезапуска.") if view.of(CURRENT) and not view.of(ABSENT, OUTDATED) else "")
        self.status_label.setText(text)
        self.status_label.setVisible(bool(text))


def open_agent_records(parent, settings_manager, view=None) -> AgentRecordsDialog:
    """One window for each parent; the settings and the offer after the start share it."""
    dialog = parent.findChild(AgentRecordsDialog) or AgentRecordsDialog(parent, settings_manager=settings_manager)
    dialog.present(view)
    return dialog


class AgentRecordsStartup(QObject):
    """After the start: the records follow this Screph, and an agent without one gets it or is offered it."""

    def __init__(self, window, settings_manager):
        super().__init__(window)
        self._window = window
        self.settings_manager = settings_manager
        self.jobs = QtJobController(self)
        self.jobs.finished.connect(self._finished)

    def start(self, environ=os.environ) -> bool:
        """False: nothing to do. A copy with a data folder of its own is a test or a served one: it asks nobody."""
        access = AIAgentSettingsAccess(self.settings_manager)
        if environ.get("SCREPH_CONFIG_DIR", "").strip() or not access.connected_agents_enabled():
            return False
        settings_manager = self.settings_manager
        written = (OUTDATED, ABSENT) if access.adds_agent_records() else (OUTDATED,)

        def run(_request, _token):
            view = find_records(settings_manager)
            for record in view.of(*written):
                write_record(record, view.text)
            return CommittedJobValue(find_records(settings_manager) if view.of(*written) else view)
        self.jobs.start("agent_records_start", run)
        return True

    def _finished(self, result):
        # Without the command for agents there is nothing to offer; the window of the settings tells why.
        if result.ok and result.value.of(ABSENT) and AIAgentSettingsAccess(self.settings_manager).offers_agent_records():
            open_agent_records(self._window, self.settings_manager, result.value)


__all__ = ["OFFER_KEY", "AgentRecordsDialog", "AgentRecordsStartup", "open_agent_records"]
