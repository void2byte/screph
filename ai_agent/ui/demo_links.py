"""Safe handling for assistant links that launch built-in demonstrations."""

from __future__ import annotations

from collections.abc import Callable

from PySide6.QtCore import QCoreApplication, QObject, QUrl, Slot

from ai_agent.chat.demo_links import scenario_id_from_url


class DemonstrationLinkHandler(QObject):
    """Launch a demo after an explicit click, with no confirmation dialog."""

    def __init__(
        self,
        settings_manager: object,
        error_callback: Callable[[str], None],
        parent: QObject | None = None,
    ) -> None:
        super().__init__(parent)
        self._settings_manager = settings_manager
        self._error_callback = error_callback

    @Slot(QUrl)
    def open_url(self, url: QUrl) -> None:
        scenario_id = scenario_id_from_url(url)
        if not scenario_id:
            return
        try:
            from ai_agent.settings_access import AIAgentSettingsAccess
            from ai_agent.adapters.demonstrations import launch_demonstration

            # The person's own click plays a recorded tour: no agent works, so no agent has to be on.
            if not AIAgentSettingsAccess(self._settings_manager).competence_enabled("demonstrations"):
                self._error_callback(QCoreApplication.translate(
                    "AgentWorkspaceWindow",
                    "Включите компетенцию «Учебные демонстрации» в настройках агента.",
                ))
                return
            launch_demonstration(scenario_id, self._settings_manager)
        except (ValueError, RuntimeError) as error:
            self._error_callback(
                QCoreApplication.translate(
                    "AgentWorkspaceWindow",
                    "Не удалось запустить демонстрацию: {error}",
                ).format(error=error)
            )
