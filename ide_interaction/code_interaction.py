from __future__ import annotations

import logging
from pathlib import Path
from typing import Optional

from ide_interaction.extensions import iter_extension_entries
from optional_features.codegen import create_codegen_backend, normalize_code_mode
from settings_modules.settings_manager import SettingsManager


class CodeInteractionBase:
    mode = ""
    display_name = ""

    def __init__(self, settings_manager: Optional[SettingsManager] = None):
        self.settings_manager = settings_manager or SettingsManager.instance()

    def open(self, workspace: Optional[Path] = None) -> bool:
        raise NotImplementedError()

    def is_enabled(self) -> bool:
        return True

    def send_context(
        self,
        workspace: Optional[Path],
        project_json_path: Optional[Path],
        guide_path: Optional[Path],
    ) -> Optional[Path]:
        return None


class CodeInteractionManager:
    _global_backend: Optional[CodeInteractionBase] = None

    def __init__(self, settings_manager: Optional[SettingsManager] = None):
        self.settings_manager = settings_manager or SettingsManager.instance()

    def _normalize_code_mode(self, mode: str) -> str:
        normalized_mode = normalize_code_mode(mode)
        original_mode = str(mode or "").strip().lower()
        if normalized_mode != original_mode:
            logger.info(
                "Code mode '%s' unavailable, falling back to '%s'",
                original_mode,
                normalized_mode,
            )
            try:
                self.settings_manager.set_setting("code.mode", normalized_mode)
            except Exception:
                logger.exception("Failed to persist fallback code.mode=%s", normalized_mode)
        return normalized_mode

    def set_mode(self, mode: str) -> Optional[CodeInteractionBase]:
        normalized_mode = self._normalize_code_mode(mode)
        CodeInteractionManager._global_backend = create_backend(
            normalized_mode, self.settings_manager
        )
        logger.info(
            "Manually set mode to '%s'. Global backend pointer updated: %s",
            normalized_mode,
            CodeInteractionManager._global_backend,
        )
        return CodeInteractionManager._global_backend

    def get_backend(self) -> Optional[CodeInteractionBase]:
        if hasattr(self.settings_manager, "reload_if_changed"):
            self.settings_manager.reload_if_changed()
        raw_mode = self.settings_manager.get_setting("code.mode", "pearai")
        normalized_mode = self._normalize_code_mode(str(raw_mode or "pearai"))
        
        logger.debug(
            "CodeInteractionManager: settings mode='%s', normalized='%s'",
            raw_mode,
            normalized_mode,
        )

        current = CodeInteractionManager._global_backend
        logger.debug(
            "CodeInteractionManager: current backend=%s current_mode=%s",
            current,
            getattr(current, "mode", None),
        )
        if (
            current is None
            or not getattr(current, "mode", "")
            or str(getattr(current, "mode", "")).strip().lower() != normalized_mode
        ):
            logger.info(f"Switching backend from '{getattr(current, 'mode', None)}' to '{normalized_mode}'")
            CodeInteractionManager._global_backend = create_backend(
                normalized_mode, self.settings_manager
            )
            logger.info(f"Updated global backend pointer (base class): {CodeInteractionManager._global_backend}")
            current = CodeInteractionManager._global_backend
            if current is not None:
                logger.info(
                    "Выбран инструмент кода: mode=%s display_name=%s",
                    getattr(current, "mode", None),
                    getattr(current, "display_name", None),
                )
            else:
                logger.warning(
                    "CodeInteractionManager: backend не создан для mode='%s'",
                    normalized_mode,
                )
        return current

    def get_display_name(self) -> str:
        backend = self.get_backend()
        if backend and backend.display_name:
            return backend.display_name
        mode = self._normalize_code_mode(
            str(self.settings_manager.get_setting("code.mode", "pearai") or "pearai")
        )
        return str(mode or "pearai")


def create_backend(
    mode: str, settings_manager: Optional[SettingsManager] = None
) -> Optional[CodeInteractionBase]:
    normalized = str(mode or "").strip().lower()
    if normalized == "pearai":
        from ide_interaction.pearai.pearai_launcher import PearAIInteraction

        return PearAIInteraction(settings_manager=settings_manager)
    if normalized == "codex_vscode":
        from ide_interaction.codex_vscode.codex_vscode_launcher import (
            CodexVSCodeInteraction,
        )

        return CodexVSCodeInteraction(settings_manager=settings_manager)
    if normalized == "codegen":
        return create_codegen_backend(settings_manager=settings_manager)
    if normalized == "trae":
        from ide_interaction.trae.trae_main import TraeInteraction

        return TraeInteraction(settings_manager=settings_manager)
    if normalized == "window_commander":
        from ide_interaction.window_commander.window_commander import (
            WindowCommanderInteraction,
        )

        return WindowCommanderInteraction(settings_manager=settings_manager)
    for entry in iter_extension_entries():
        factory = getattr(entry, "create_code_interaction_backend", None)
        if factory is None:
            continue
        try:
            backend = factory(normalized, settings_manager=settings_manager)
        except TypeError:
            backend = factory(normalized)
        except Exception:
            logger.exception("Failed to create extension backend for mode=%s", normalized)
            continue
        if backend is not None:
            return backend
    return None


logger = logging.getLogger(__name__)
