"""The window which hands Screph's permanent command to the agent chosen by the person."""

from dataclasses import dataclass
from datetime import datetime
import json
import logging
import os

from PySide6.QtCore import QEvent, Qt, QTimer
from PySide6.QtGui import QTextOption
from PySide6.QtWidgets import (
    QApplication, QButtonGroup, QDialog, QDialogButtonBox, QFrame, QHBoxLayout, QLabel, QPlainTextEdit, QPushButton,
    QRadioButton, QVBoxLayout,
)

from runtime.qt_jobs import CommittedJobValue, QtJobController
from settings_modules.history_ui_actions import user_settings_action
from ui_common.agent_dialogs import mark_human_only
from ..settings_access import AIAgentSettingsAccess
from .access import set_connected_agents_access
from .activity import client_title, external_agent_activity
from .agent_command import agent_command, check_agent_command, prepare_codex_workspace
from .claude_code_settings import SERVER_NAME, entry_text, find_entry, remove_entry, settings_path, write_entry
from .handoff import external_client_sources
from .shared_workspace import application_workspace_path

CLAUDE, CODEX, OTHER = "claude_code", "codex", "other"
# After these an agent has the command, so a new one has to be handed over again.
HANDED_OVER = frozenset({"written", "same", "opened", "prepared", "copied", "changed"})
logger = logging.getLogger(__name__)


@dataclass
class _Progress:
    """What became of one agent's connection; an answer can come while another agent is chosen."""

    outcome: str = ""  # of the last action, or what the last check found in the settings
    link: str = ""  # of the last run of the command
    found: object = None  # another entry named screph, until the person decides about it
    projects: int = 0  # with an entry of their own, which goes before the personal one


class ApplicationConnectionDialog(QDialog):
    def __init__(self, connection, parent=None, *, settings_manager):
        super().__init__(parent)
        self.setObjectName("applicationMcpConnectionDialog")
        # An agent which works in this Screph must not write itself into anybody's settings.
        mark_human_only(self)
        self.connection = connection
        self.settings_manager = settings_manager
        self._command = None
        self._missing = "python"  # what the command lacks while there is none
        self._path = None  # of the settings of Claude Code
        self._progress = {agent: _Progress() for agent in (CLAUDE, CODEX, OTHER)}
        self._job = ("", "")  # the agent and the kind of the running job
        self.jobs = QtJobController(self)
        self.jobs.finished.connect(self._finished)
        self._look_up_again = False
        # The decision takes the place of the button just pressed: a double click must not make it.
        self._question_pause = QTimer(self, singleShot=True)
        self._question_pause.timeout.connect(self._refresh)

        layout = QVBoxLayout(self)
        row = QHBoxLayout()
        self.agents = QButtonGroup(self)
        self.agent_buttons = {}
        for agent in self._progress:
            button = self.agent_buttons[agent] = QRadioButton(self)
            button.setObjectName("connectAgent_" + agent)
            self.agents.addButton(button)
            row.addWidget(button)
        row.addStretch(1)
        layout.addLayout(row)
        self.agent_buttons[CLAUDE].setChecked(True)
        self.agents.buttonClicked.connect(self._refresh)

        self.description = self._label("connectAgentDescription")
        layout.addWidget(self.description)
        row = QHBoxLayout()
        self.action_button = self._button("connectAgentAction", self._act)
        row.addWidget(self.action_button, 1)
        self.check_button = self._button("connectAgentCheck", self._check)
        row.addWidget(self.check_button)
        self.remove_button = self._button("connectAgentRemove", self._remove)
        row.addWidget(self.remove_button)
        self.keep_button = self._button("connectAgentKeep", self._keep)
        row.addWidget(self.keep_button)
        layout.addLayout(row)
        self.status_label = self._label("connectAgentStatus")
        layout.addWidget(self.status_label)
        self.details = QPlainTextEdit(self)
        self.details.setObjectName("connectAgentDetails")
        self.details.setReadOnly(True)
        self.details.setWordWrapMode(QTextOption.WrapMode.WrapAnywhere)  # mostly long paths
        layout.addWidget(self.details, 1)

        line = QFrame(self)
        line.setFrameShape(QFrame.Shape.HLine)
        line.setFrameShadow(QFrame.Shadow.Sunken)
        layout.addWidget(line)
        self.connected_label = self._label("connectedAgents")
        layout.addWidget(self.connected_label)
        row = QHBoxLayout()
        self.access_label = self._label("applicationMcpStatus")
        row.addWidget(self.access_label, 1)
        self.access_button = self._button("applicationMcpAccess", self._switch_access)
        row.addWidget(self.access_button)
        layout.addLayout(row)

        self.buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Close, parent=self)
        self.practice_button = self._button("applicationMcpPracticeButton", self._open_practice)
        self.buttons.addButton(self.practice_button, QDialogButtonBox.ButtonRole.HelpRole)
        # Enter pressed for something else must not write a file: no button takes it by default.
        self.buttons.button(QDialogButtonBox.StandardButton.Close).setAutoDefault(False)
        self.buttons.rejected.connect(self.reject)
        layout.addWidget(self.buttons)
        self.setMinimumWidth(480)
        self.resize(600, 520)
        connection.changed.connect(self._access_changed)
        external_agent_activity().changed.connect(self._show_connected)
        external_agent_activity().access_changed.connect(self._show_access)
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

    @property
    def agent(self):
        return next(agent for agent, button in self.agent_buttons.items() if button.isChecked())

    def showEvent(self, event):
        super().showEvent(event)
        self.look_up()

    def present(self):
        """The person asks for the window, which can be open already."""
        if self.isVisible():
            self.look_up()
        self.show()
        self.raise_()
        self.activateWindow()

    def look_up(self):
        """Find the command again, after the running job if there is one."""
        self._look_up_again = self.jobs.is_running
        self._start("", "command")

    def _open_practice(self):
        from ai_agent.ui.mcp_practice import open_mcp_practice

        open_mcp_practice(self, self.settings_manager)

    # -- background work

    @staticmethod
    def _look_up(settings_manager):
        """The command of this moment, what it lacks if there is none, and the settings of Claude Code."""
        path, missing = settings_path(), "program"
        try:
            external_client_sources()
            missing = "python"
            return agent_command(settings_manager), "", path
        except RuntimeError:
            logger.warning("The command for agents is unavailable", exc_info=True)
            return None, missing, path

    def _start(self, agent, kind, work=None):
        """Run ``work(command, path, checkpoint)`` with the command of this moment.

        Another Python can be chosen while the window is open. A command which the
        person has not seen is not written.
        """
        if self.jobs.is_running:
            return
        shown, settings_manager = self._command, self.settings_manager

        def run(_request, token):
            found = command, _missing, path = self._look_up(settings_manager)
            ready = kind == "remove" or command is not None and (kind != "write" or command == shown)
            value = work(command, path, token.checkpoint) if work and ready else None
            # Committed: a written file is reported even if the window was closed meanwhile.
            return CommittedJobValue((found, value)) if kind in ("write", "remove") else (found, value)
        self._job = (agent, kind)
        self.jobs.start("connect_agent_" + kind, run)
        self._refresh()

    def _act(self):
        agent, progress = self.agent, self._progress[self.agent]
        found, progress.link = progress.found, ""
        if agent == CLAUDE:
            self._start(agent, "write", lambda command, path, checkpoint: write_entry(
                path, command, replacing=found, checkpoint=checkpoint))
        elif agent == CODEX:
            self._start(agent, "prepare", lambda command, _path, _checkpoint: prepare_codex_workspace(command))
        else:
            QApplication.clipboard().setText(self._client_json())
            progress.outcome = "copied"
            self._check()

    def _remove(self):
        progress = self._progress[CLAUDE]
        found, progress.link = progress.found, ""
        self._start(CLAUDE, "remove", lambda _command, path, checkpoint: remove_entry(
            path, approved=found, checkpoint=checkpoint))

    def _keep(self):
        self._progress[CLAUDE] = _Progress()
        self._refresh()

    def _check(self, agent=""):
        agent = agent or self.agent
        instance_id = self.connection.instance_id

        def work(command, path, checkpoint):
            link = check_agent_command(command, instance_id, checkpoint) if instance_id else "closed"
            # Read after the command has run: a working session of Claude Code can have written its own copy.
            return link, find_entry(path, command) if agent == CLAUDE else None
        self._start(agent, "check", work)

    def _finished(self, result):
        agent, kind = self._job
        value = None
        if result.ok:
            (command, self._missing, self._path), value = result.value
            if command != self._command:  # what was recorded and checked is another command now
                replaced = self._command is not None and command is not None
                self._progress = {name: _Progress("changed" if replaced and (
                    progress.outcome in HANDED_OVER or (name, kind) == (agent, "write")) else "")
                    for name, progress in self._progress.items()}
                self._command = command
        progress = self._progress.get(agent)
        if not result.ok and progress is not None:
            progress.outcome = "failed"
        elif value is None:
            pass  # there is no command, or not the one which the person has seen
        elif kind == "check":
            progress.link, settings = value
            if settings is not None:
                self._settle(progress, settings)
        elif kind == "prepare":
            progress.outcome = self._open_codex(value)
            self._check(agent)
        else:
            progress.outcome, progress.found, progress.projects = value.status, value.found, value.projects
            if progress.outcome in ("written", "same"):
                self._check(agent)
        if progress is not None and progress.found is not None:
            self._question_pause.start(QApplication.doubleClickInterval())
        if self._look_up_again:
            self.look_up()
        self._refresh()

    @staticmethod
    def _settle(progress, settings):
        """The check has read the file again: keep what it confirms, tell what it does not."""
        recorded = progress.outcome in ("written", "same", "vanished")
        if settings.status == "absent" and recorded:
            progress.outcome = "vanished"
        elif settings.status != "same" or not recorded or progress.outcome == "vanished":
            progress.outcome = settings.status
        progress.found, progress.projects = settings.found, settings.projects

    def _open_codex(self, workspace):
        if os.name != "nt":
            return "prepared"
        from runtime.agent_hosts.codex.desktop import open_workspace
        try:
            open_workspace(workspace, prompt=self.tr("Проверь подключение к Screph. Затем выполни мою задачу: "))
            return "opened"
        except Exception:
            logger.warning("Codex was not opened", exc_info=True)
            return "prepared"

    def _switch_access(self):
        if self.connection.state == "disconnected":
            self.connection.enable()
        else:
            self._set_access(not self._shown_open)

    @user_settings_action
    def _set_access(self, allowed):
        saved = set_connected_agents_access(self.settings_manager, allowed)
        self._show_access()
        if not saved:
            self.access_label.setText(self.access_label.text() + " " + self.tr(
                "Не удалось сохранить: действует до закрытия Screph."))

    def _access_changed(self):
        for progress in self._progress.values():
            progress.link = ""  # it told about the access which there was
        self._refresh()

    # -- texts

    def retranslate_ui(self):
        self.setWindowTitle(self.tr("Подключить агента"))
        self.agent_buttons[CLAUDE].setText("Claude Code")
        self.agent_buttons[CODEX].setText("Codex")
        self.agent_buttons[OTHER].setText(self.tr("Другой"))
        self.details.setAccessibleName(self.tr("Что и где запишет Screph"))
        self.check_button.setText(self.tr("Проверить"))
        self.check_button.setToolTip(self.tr("Запустить команду подключения один раз и узнать, отвечает ли ей Screph"))
        self.keep_button.setText(self.tr("Оставить как есть"))
        self.practice_button.setText(self.tr("Схема: MCP и несколько агентов…"))
        self.practice_button.setToolTip(self.tr(
            "Наглядная схема работы через MCP: подключение, задачи, показ действий, ветки проекта и слияние"))
        self.buttons.button(QDialogButtonBox.StandardButton.Close).setText(self.tr("Закрыть"))
        self._refresh()
        self._show_connected()

    def changeEvent(self, event):
        super().changeEvent(event)
        if event.type() == QEvent.Type.LanguageChange:
            self.retranslate_ui()

    def _refresh(self, *_):
        agent, progress = self.agent, self._progress[self.agent]
        busy, asked = self.jobs.is_running, progress.found is not None
        self.description.setText({
            CLAUDE: self.tr("Screph добавит в личные настройки Claude Code один раздел: команду подключения. "
                            "Остальное в файле не изменится. Записать нужно один раз."),
            CODEX: self.tr("Screph подготовит свою папку с командой подключения и откроет её в Codex. "
                           "Личные настройки Codex не меняются. Если Codex спросит, доверяете ли вы папке, согласитесь."),
            OTHER: self.tr("Подойдёт любой агент, который умеет запускать локальные серверы MCP. "
                           "Вставьте эту команду в его настройки один раз."),
        }[agent])
        text = self._details_text(agent, progress.found)
        if text != self.details.toPlainText():  # keeps the selection and the scroll position
            self.details.setPlainText(text)
        self.action_button.setText(
            self.tr("Заменить") if asked else self.tr("Записать в настройки") if agent == CLAUDE else
            self.tr("Скопировать настройки") if agent == OTHER else
            self.tr("Открыть в Codex") if os.name == "nt" else self.tr("Подготовить папку"))
        self.remove_button.setText(self.tr("Удалить") if asked else self.tr("Убрать из настроек"))
        self.remove_button.setVisible(agent == CLAUDE)
        self.check_button.setVisible(not asked)
        self.keep_button.setVisible(asked)
        early = busy or self._question_pause.isActive()
        self.action_button.setEnabled(self._command is not None and not early)
        self.remove_button.setEnabled(self._path is not None and not early)  # also while there is no command
        self.check_button.setEnabled(not busy)
        self.keep_button.setEnabled(not busy)
        status = self._status_text(progress)
        self.status_label.setText(status)
        self.status_label.setVisible(bool(status))
        self._show_access()

    def _details_text(self, agent, found):
        if agent == CLAUDE and self._path is not None:
            parts = [self.tr("Файл:") + f"\n{self._path}"]
            if found is not None:
                parts.append(self.tr("Сейчас в файле:") + "\n" + entry_text(found))
            if self._command is not None:
                parts.append((self.tr("Раздел в mcpServers:") if found is None else self.tr("Запишет Screph:"))
                             + "\n" + entry_text(self._command))
            return "\n\n".join(parts)
        if self._command is None:
            return ""
        command = (self.tr("Команда:") + "\n" + self._command["command"] + "\n\n"
                   + self.tr("Аргументы:") + "\n" + "\n".join(self._command["args"]))
        if agent == CODEX:
            return self.tr("Папка:") + f"\n{application_workspace_path()}\n\n" + command
        return command + "\n\nJSON:\n" + self._client_json()

    def _client_json(self):
        return json.dumps({"mcpServers": {SERVER_NAME: self._command}}, ensure_ascii=False, indent=2)

    def _status_text(self, progress):
        agent, kind = self._job
        if self.jobs.is_running and agent in ("", self.agent):
            return {
                "command": self.tr("Готовлю команду…"),
                "write": self.tr("Записываю…"),
                "remove": self.tr("Убираю…"),
                "prepare": self.tr("Готовлю папку…"),
                "check": self._outcome_text(progress) + "\n" + self.tr("Проверяю команду…"),
            }[kind].strip()
        links = {
            "": "",
            "python": self.tr("Screph не нашла Python, который запускает подключение. "
                              "Выберите его в настройках, в разделе «Компоненты и среды», и нажмите «Проверить»."),
            "program": self.tr("В папке Screph нет файлов подключения. Установите Screph заново."),
            "works": self.tr("Команда проверена: Screph отвечает."),
            "several": self.tr("Команда проверена: Screph отвечает. Но сейчас запущено несколько Screph: "
                               "попросите агента подключиться к нужной."),
            "not_started": self.tr("Команда не запускается. Выберите другой Python в настройках, "
                                   "в разделе «Компоненты и среды», и нажмите «Проверить»."),
            "timeout": self.tr("Команда запустилась, но не ответила вовремя. Повторите проверку."),
            "failed": self.tr("Команда запустилась, но Screph ей не ответила. Повторите проверку. "
                              "Если не поможет, перезапустите Screph."),
            "closed": self.tr("Команда не проверена: подключение агентов к этой Screph не запущено."),
        }
        link = self._missing if self._command is None and not self.jobs.is_running else progress.link
        return (self._outcome_text(progress) + "\n" + links[link]).strip()

    def _outcome_text(self, progress):
        text = {
            "": "",
            "changed": self.tr("Команда изменилась: теперь выбран другой Python. "
                               "Посмотрите на неё и нажмите главную кнопку ещё раз."),
            "written": self.tr("Записано. Начните новый сеанс Claude Code."),
            "same": self.tr("Команда уже записана. Чтобы агент появился на связи, начните новый сеанс Claude Code."),
            "removed": self.tr("Раздел убран.") if progress.projects else self.tr(
                "Раздел убран. Новые сеансы Claude Code к Screph не подключатся."),
            "absent": self.tr("Раздела Screph в файле нет."),
            "vanished": self.tr("Раздела Screph в файле снова нет: его затёр открытый сеанс Claude Code. "
                                "Закройте сеансы и запишите ещё раз."),
            "differs": self.tr("В файле уже есть другой раздел screph. Сравните оба и решите, что с ним делать."),
            "missing": self.tr("Файла настроек нет. Запустите Claude Code один раз и повторите."),
            "link": self.tr("Вместо файла стоит ссылка. Screph такие не меняет: добавьте раздел сами."),
            "unreadable": self.tr("Файл не удалось разобрать, Screph его не меняла. Проверьте, открывается ли Claude Code."),
            "busy": self.tr("Файл сейчас меняет Claude Code, Screph ничего не записала. Закройте его сеансы и повторите."),
            "denied": self.tr("Файл не удалось открыть или заменить, Screph его не меняла. "
                              "Проверьте права на файл и его папку и повторите."),
            "opened": self.tr("Папка открыта в Codex. Допишите в черновик свою задачу и отправьте его."),
            "prepared": self.tr("Папка готова. Откройте её в Codex сами."),
            "copied": self.tr("Скопировано. Вставьте команду в настройки агента и начните в нём новый сеанс."),
            "failed": self.tr("Не получилось. Причина записана в журнал Screph."),
        }[progress.outcome]
        if progress.projects and progress.found is None:
            text += "\n" + self.tr(
                "Свой раздел screph есть у проектов: {count}. В их папках Claude Code берёт его, а не личный. "
                "Чтобы убрать его, выполните в папке проекта: claude mcp remove screph --scope local"
            ).format(count=progress.projects)
        return text

    def _show_access(self):
        state = self.connection.state
        # The button does what it says, although another Screph can have changed the same settings since.
        opened = self._shown_open = AIAgentSettingsAccess(self.settings_manager).connected_agents_enabled()
        self.access_label.setText({
            "available": self.tr("Агентам открыт доступ к Screph.") if opened else
                         self.tr("Доступ агентов к Screph закрыт. Сообщения ждут."),
            "starting": self.tr("Подключение агентов запускается…"),
            "stopping": self.tr("Подключение агентов останавливается…"),
            "disconnected": self.tr("Подключение агентов не запустилось. Причина записана в журнал Screph."),
        }[state])
        self.access_button.setText(self.tr("Запустить снова") if state == "disconnected" else
                                   self.tr("Закрыть доступ") if opened else self.tr("Открыть доступ"))
        self.access_button.setToolTip(self.tr(
            "Остановить начатую работу агентов. Они будут видеть только состояние программы и свои задачи")
            if opened and state == "available" else "")
        self.access_button.setEnabled(state in ("available", "disconnected"))

    def _show_connected(self):
        today = datetime.now().date()
        rows = [self.tr("{agent} на связи с {time}").format(
                    agent=client_title(record.name),
                    time=record.first_seen.strftime("%H:%M" if record.first_seen.date() == today else "%d.%m %H:%M"))
                for record in external_agent_activity().sessions() if record.connected]
        self.connected_label.setText("\n".join(rows) or self.tr("Сейчас на связи никого нет."))
