"""Compose the same skills library with an Agent or Code chat composer."""

from pathlib import Path
import re

from PySide6.QtCore import QObject, Signal
from PySide6.QtWidgets import QMessageBox, QPushButton


def _mentions(text):
    return {token.rstrip(".:;") for token in re.findall(
        r"(?<![\w$])\$([A-Za-z0-9][A-Za-z0-9_.:-]*)", str(text))}


class SkillChatController(QObject):
    selection_changed = Signal()

    def __init__(self, parent, composer, settings_manager, project_path_getter, backend_getter, *, browser_ports,
                 agent="assistant", task_kind_getter=None):
        super().__init__(parent)
        self.composer = composer
        self.settings_manager = settings_manager
        self.project_path_getter = project_path_getter
        self.backend_getter = backend_getter
        self.browser_ports = browser_ports
        self.agent = agent
        self.task_kind_getter = task_kind_getter
        self.button = QPushButton(parent)
        self.button.setObjectName("chatSkillsButton")
        self.button.clicked.connect(self.open)
        self._dialog = None
        self._selection = {}
        self._scope = ""
        self._task_kind_scope = None
        self.retranslate_ui()

    def retranslate_ui(self):
        self.button.setText(self.tr("Навыки"))
        self.button.setToolTip(self.tr("Выбрать, включить или создать навык агента"))
        self.button.setAccessibleName(self.tr("Навыки агента"))
        if self._dialog is not None:
            self._dialog.retranslate_ui()

    def _current_scope(self):
        return str(self.project_path_getter() or "")

    def selected_paths(self, text):
        if self._scope != self._current_scope() or self._task_kind_scope != self._task_kind():
            self._selection.clear()
        mentions = _mentions(text)
        return tuple(path for name, path in self._selection.items() if name in mentions)

    def clear_selection(self):
        self.close()
        self._selection.clear()
        self._scope = ""
        self._task_kind_scope = None
        self.selection_changed.emit()

    def open(self):
        from runtime.agent_skills import SkillLibrary
        from .agent_skills_dialog import SkillsDialog

        scope = self._current_scope()
        task_kind = self._task_kind()
        if self._dialog is not None:
            self._dialog.close()
        service = SkillLibrary(self.settings_manager, project_path=scope,
                               backend=str(self.backend_getter() or "codex"), agent=self.agent,
                               task_kind=task_kind)
        dialog = SkillsDialog(service, parent=self.parent(), ports=self.browser_ports)
        self._dialog = dialog
        dialog.use_requested.connect(lambda row: self._use(row, scope, task_kind))
        dialog.create_requested.connect(self._create)
        dialog.finished.connect(lambda *_args: self._finished(dialog))
        dialog.show()
        dialog.raise_()

    def _finished(self, dialog):
        if self._dialog is dialog:
            self._dialog = None
        dialog.deleteLater()

    def _task_kind(self):
        from runtime.agent_skills import TaskKind, task_kind_for_agent
        return TaskKind(self.task_kind_getter()) if self.task_kind_getter else task_kind_for_agent(self.agent)

    def _use(self, row, scope, task_kind=None):
        task_kind = self._task_kind() if task_kind is None else task_kind
        if scope != self._current_scope() or task_kind != self._task_kind():
            return
        name, path = str(row.get("name", "")), str(row.get("path", ""))
        if not name or not path:
            return
        if self._scope != scope:
            self._selection.clear()
        self._scope = scope
        self._task_kind_scope = task_kind
        self._selection[name] = path
        text = self.composer.toPlainText()
        if name not in _mentions(text):
            self.composer.setPlainText((text.rstrip() + "\n" if text.strip() else "") + "$" + name + " ")
        self.composer.setFocus()
        self.selection_changed.emit()

    def _create(self, objective):
        from runtime.agent_hosts.codex.account_profile import selected_account_profile
        from ide_interaction.codegen.workspace_entry import open_codegen_workspace_task

        try:
            root = selected_account_profile(self.settings_manager).home / "skills"
            root.mkdir(parents=True, exist_ok=True)
            message = self.tr(
                "$skill-creator Создай навык для следующей специализации: {objective}\n\n"
                "Сохрани его отдельной папкой со стандартным SKILL.md в текущей рабочей папке навыков. "
                "Добавляй references/scripts только по необходимости. Навык будет использоваться "
                "встроенными агентами Screph. Используй доступные инструменты Screph; сам навык не выдаёт "
                "дополнительных разрешений и не должен автоматически выполнять команды из Markdown. "
                "Проверь результат штатными средствами skill-creator."
            ).format(objective=str(objective).strip())
            open_codegen_workspace_task(Path(root), message, settings_manager=self.settings_manager, backend="codex")
        except (ValueError, OSError, RuntimeError) as exc:
            QMessageBox.warning(self.parent(), self.tr("Создание навыка"), str(exc))

    def close(self):
        if self._dialog is not None:
            self._dialog.close()
