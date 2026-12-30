from __future__ import annotations

import logging
from pathlib import Path
from typing import Any, Iterable, Optional

from ide_interaction.code_mode_settings import (
    MODE_ENABLED_KEYS,
    code_mode_settings_backend_or_default,
    load_code_mode,
    normalize_code_mode_name,
)
from optional_features.codegen import (
    create_codegen_backend,
    get_codegen_mode_status,
)


class CodeInteractionBase:
    mode = ""
    display_name = ""

    def __init__(self, settings_manager: Optional[Any] = None):
        self.settings_manager = code_mode_settings_backend_or_default(
            settings_manager,
            context=type(self).__name__,
        )

    def open(self, workspace: Optional[Path] = None) -> bool:
        raise NotImplementedError()

    def is_enabled(self) -> bool:
        return True

    def send_context(
        self,
        workspace: Optional[Path],
        project_json_path: Optional[Path],
        guide_path: Optional[Path],
        *, project_file_policy: dict | None = None,
    ) -> Optional[Path]:
        return None

    def send_generation_request(
        self,
        workspace: Optional[Path],
        project_json_path: Optional[Path],
        guide_path: Optional[Path],
        *,
        delivery_resources: Iterable[Any] = (),
        objective: str | None = None,
        auto_generate: bool = True,
        coding_scope=None,
        project_file_policy: dict | None = None,
    ) -> Optional[Path]:
        """Explicit generation boundary for every backend.

        A backend that cannot implement a generation task must fail closed
        here.  Falling back to ``send_context`` would turn a save action into
        an ambiguous context-only side effect.
        """

        error = RuntimeError(
            "unsupported_target: backend does not implement generation requests"
        )
        setattr(error, "code", "unsupported_target")
        raise error


class CodeInteractionManager:
    def __init__(self, settings_manager: Optional[Any] = None):
        self.settings_manager = code_mode_settings_backend_or_default(
            settings_manager,
            context="CodeInteractionManager",
        )
        self._backend: Optional[CodeInteractionBase] = None

    def _normalize_code_mode(self, mode: str) -> str:
        normalized_mode = normalize_code_mode_name(mode)
        if normalized_mode not in MODE_ENABLED_KEYS:
            raise ValueError(
                "Unsupported code mode: "
                f"{normalized_mode!r}; allowed={sorted(MODE_ENABLED_KEYS)}"
            )
        return normalized_mode

    def set_mode(self, mode: str) -> Optional[CodeInteractionBase]:
        normalized_mode = self._normalize_code_mode(mode)
        self._backend = create_backend(
            normalized_mode, self.settings_manager
        )
        logger.info(
            "Manually set mode to '%s'. Settings-owned backend updated: %s",
            normalized_mode,
            self._backend,
        )
        return self._backend

    def get_backend(self) -> Optional[CodeInteractionBase]:
        return self._resolve_backend()[1]

    def _resolve_backend(self) -> tuple[str, Optional[CodeInteractionBase]]:
        if hasattr(self.settings_manager, "reload_if_changed"):
            self.settings_manager.reload_if_changed()
        try:
            raw_mode = load_code_mode(
                self.settings_manager,
                context="CodeInteractionManager",
                raise_on_error=True,
            )
        except Exception:
            # The settings boundary reported the failure. Keep the current
            # backend for recovery without dispatching to an unconfirmed target.
            return "", None
        normalized_mode = self._normalize_code_mode(raw_mode)
        
        logger.debug(
            "CodeInteractionManager: settings mode='%s', normalized='%s'",
            raw_mode,
            normalized_mode,
        )

        current = self._backend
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
            self._backend = create_backend(
                normalized_mode, self.settings_manager
            )
            current = self._backend
            if current is not None:
                logger.info(
                    "Code tool selected: mode=%s display_name=%s",
                    getattr(current, "mode", None),
                    getattr(current, "display_name", None),
                )
            else:
                if normalized_mode == "codegen":
                    status = get_codegen_mode_status()
                    logger.error(
                        "Screph Code mode is selected but unavailable: %s",
                        status.reason,
                    )
                else:
                    logger.error(
                        "CodeInteractionManager: no backend created for mode='%s'",
                        normalized_mode,
                    )
        return normalized_mode, current

    def get_display_name(self) -> str:
        mode, backend = self._resolve_backend()
        if backend and backend.display_name:
            return backend.display_name
        return mode


def create_backend(
    mode: str, settings_manager: Optional[Any] = None
) -> Optional[CodeInteractionBase]:
    normalized = str(mode or "").strip().lower()
    if normalized == "codex_cli":
        from ide_interaction.codex_cli import CodexCLIInteraction
        return CodexCLIInteraction(settings_manager=settings_manager)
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
    if normalized == "generic_manual":
        from ide_interaction.generic_manual import GenericManualInteraction

        return GenericManualInteraction(settings_manager=settings_manager)
    return None


logger = logging.getLogger(__name__)
