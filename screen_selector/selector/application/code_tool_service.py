from __future__ import annotations

import logging
import os
import traceback
from pathlib import Path
from typing import Optional

from PySide6.QtWidgets import QMessageBox

from settings_modules.settings_manager import SettingsManager

from .save_service import (
    CLICKERMANN_GUIDE_PATH,
    PYAUTOGUI_GUIDE_PATH,
)

logger = logging.getLogger(__name__)


def get_code_tool_name(handler) -> str:
    backend = handler._code_interaction_manager.get_backend()
    if backend and backend.display_name:
        return backend.display_name
    return str(
        SettingsManager.instance().get_setting("code.mode", "pearai") or "pearai"
    )


def resolve_project_guide_path(
    project_dir: str, preferred_path: Optional[str] = None
) -> Optional[str]:
    candidates: list[Path] = []
    if preferred_path:
        try:
            candidates.append(Path(preferred_path))
        except Exception:
            pass

    try:
        project_path = Path(project_dir)
        candidates.append(project_path / Path(PYAUTOGUI_GUIDE_PATH).name)
        candidates.append(project_path / Path(CLICKERMANN_GUIDE_PATH).name)
    except Exception:
        pass

    for candidate in candidates:
        try:
            if candidate.exists():
                return str(candidate)
        except Exception:
            continue

    for fallback in (
        PYAUTOGUI_GUIDE_PATH,
        CLICKERMANN_GUIDE_PATH,
    ):
        try:
            if os.path.exists(fallback):
                return fallback
        except Exception:
            pass
    return None


def send_code_context(
    handler,
    project_dir: str,
    project_json_path: str,
    guide_path: Optional[str] = None,
) -> None:
    if not handler.code_tool_autostart_enabled:
        logger.info("Контекст инструмента кода не отправлен: автозапуск выключен")
        return

    backend = handler._code_interaction_manager.get_backend()
    if backend is None:
        logger.info("Контекст инструмента кода не отправлен: нет активного режима")
        return
    if hasattr(backend, "is_enabled") and not backend.is_enabled():
        logger.info(
            "Контекст инструмента кода не отправлен: инструмент отключен (%s)",
            backend.display_name or backend.mode or "unknown",
        )
        return

    try:
        project_json = Path(project_json_path) if project_json_path else None
        resolved_guide = resolve_project_guide_path(project_dir, guide_path)
        guide = Path(resolved_guide) if resolved_guide else None
        request_path = backend.send_context(
            workspace=Path(project_dir),
            project_json_path=project_json,
            guide_path=guide,
        )
        if request_path:
            logger.info("Контекст инструмента кода сохранен: %s", request_path)
        else:
            logger.info(
                "Контекст инструмента кода не сохранен: %s",
                backend.display_name or backend.mode or "unknown",
            )

        if handler.code_tool_autostart_enabled and hasattr(
            backend, "send_generation_request"
        ):
            try:
                generation_request = backend.send_generation_request(
                    workspace=Path(project_dir),
                    project_json_path=project_json,
                    guide_path=guide,
                )
                if generation_request:
                    logger.info(
                        "Запрос генерации для инструмента кода сохранен: %s",
                        generation_request,
                    )
                else:
                    logger.info(
                        "Запрос генерации для инструмента кода не сохранен: %s",
                        backend.display_name or backend.mode or "unknown",
                    )
            except Exception:
                logger.exception(
                    "Не удалось отправить запрос генерации для инструмента кода"
                )
    except Exception:
        logger.exception("Не удалось отправить контекст инструмента кода")


def launch_code_tool(handler, project_dir: str) -> None:
    """Запускает выбранный инструмент кода для текущего проекта."""
    backend = handler._code_interaction_manager.get_backend()
    logger.info(
        "Запуск инструмента кода: project_dir=%s backend=%s mode=%s display_name=%s",
        project_dir,
        backend,
        getattr(backend, "mode", None),
        getattr(backend, "display_name", None),
    )
    if backend is None:
        logger.info("Инструмент кода не задан, запуск пропущен")
        return
    if hasattr(backend, "is_enabled") and not backend.is_enabled():
        logger.info(
            "Инструмент кода отключен в настройках: %s",
            backend.display_name or backend.mode or "unknown",
        )
        return

    if backend.open(Path(project_dir)):
        logger.info("Инструмент кода запущен: %s", backend.display_name)
        return

    logger.error(
        "Не удалось запустить инструмент кода: %s",
        backend.display_name or backend.mode or "unknown",
    )
    handler._show_detailed_dialog(
        handler.main_window_ref.tr("Инструмент кода"),
        handler.main_window_ref.tr(
            f"Не удалось запустить {backend.display_name or 'инструмент кода'}."
        ),
        details=traceback.format_exc(),
        icon=QMessageBox.Icon.Warning,
    )
