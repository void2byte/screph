"""The two task choices in the composer. Code permissions belong to Settings."""

from PySide6.QtCore import QCoreApplication, Qt

from ai_agent.chat.task_grant import DEFAULT_TASK_MODE, TASK_MODES
from runtime.agent_hosts.codex.permission_policy import capture_permission_policy
from ui_common.agent_chat.controls import ChatChoiceCombo
from ui_common.icons import themed_icon


class TaskModeCombo(ChatChoiceCombo):
    def __init__(self, settings, parent):
        super().__init__(parent)
        self.setObjectName("agent_workspace_task_mode")
        self._settings = settings
        for mode, icon in zip(TASK_MODES, ("hand", "ai_agent"), strict=True):
            self.addItem(themed_icon(icon), "", mode)
        self.setCurrentIndex(self.findData(DEFAULT_TASK_MODE))
        self.retranslate_ui()

    def display_text(self):
        if self.currentData() == "manual":
            return self.tr("Спрашивать")
        return super().display_text()

    def retranslate_ui(self):
        self.setAccessibleName(self.tr("Разрешения для задачи в Screph"))
        self.setItemText(self.findData("manual"), QCoreApplication.translate(
            "CodexPermissionWidget", "Запрашивать подтверждение"))
        self.setItemText(self.findData("delegated"), QCoreApplication.translate(
            "CodexPermissionWidget", "Полный доступ"))
        if self.isEnabled():
            self.refresh_permissions()
        else:
            self.set_full_access_available(self.model().item(self.findData("delegated")).isEnabled())

    def refresh_permissions(self):
        # A running task keeps the permissions captured when it started.
        if self.isEnabled():
            self.set_full_access_available(capture_permission_policy(self._settings).full_access)

    def set_full_access_available(self, available: bool):
        index = self.findData("delegated")
        self.model().item(index).setEnabled(available)
        if not available:
            self.setCurrentIndex(self.findData("manual"))
        manual = self.tr("Вы проверяете каждое изменение. Агент может задать вопрос.")
        full = self.tr(
            "Агент выполняет разрешённые действия в Screph без вопросов и подтверждений. "
            "Если продолжить нельзя, он укажет причину в итоге. Остановить задачу можно в любой момент."
        ) if available else self.tr(
            "Полный доступ отключён в настройке «Разрешения агента и кодовых задач». "
            "Она также определяет доступ встроенного Codex к файлам и командам."
        )
        self.setItemData(self.findData("manual"), manual, Qt.ItemDataRole.ToolTipRole)
        self.setItemData(index, full, Qt.ItemDataRole.ToolTipRole)
        self.setToolTip(manual + "\n\n" + full)

    def showPopup(self):
        self.refresh_permissions()
        super().showPopup()
