from __future__ import annotations

import logging
import subprocess
from pathlib import Path
from typing import Optional

from ide_interaction.code_interaction import CodeInteractionBase
from settings_modules.settings_manager import SettingsManager

from .session import (
    ClickermannSession,
    get_default_clickermann_script,
    parse_clickermann_log_path,
    resolve_clickermann_executable,
)

logger = logging.getLogger(__name__)


def launch_clickermann(
    workspace_or_script: Path,
    *,
    executable_path: Optional[str] = None,
    settings_manager: Optional[SettingsManager] = None,
) -> subprocess.Popen:
    session = ClickermannSession(
        settings_manager=settings_manager or SettingsManager.instance(),
        executable_path=executable_path,
    )
    return session.start(workspace_or_script)


class ClickermannInteraction(CodeInteractionBase):
    mode = "clickermann"
    display_name = "Clickermann"

    def is_enabled(self) -> bool:
        try:
            return bool(
                self.settings_manager.get_setting(
                    "clickermann.enabled", True, expected_type=bool
                )
            )
        except Exception:
            return True

    def open(self, workspace: Optional[Path] = None) -> bool:
        try:
            launch_clickermann(
                workspace or Path.cwd(),
                settings_manager=self.settings_manager,
            )
            return True
        except Exception:
            logger.exception("Не удалось открыть Clickermann")
            return False
