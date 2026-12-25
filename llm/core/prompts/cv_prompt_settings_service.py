"""Typed service for editable CV prompt settings."""

from __future__ import annotations

from dataclasses import dataclass

from llm.core.prompts.cv_prompts_config import (
    load_custom_prompt,
    is_prompt_modified,
    reset_all_prompts,
    save_custom_prompt,
)
from settings_core.requirements import require_settings_manager


PROMPT_ORDER = (
    "system",
    "algorithm_selector",
    "combined",
    "algorithm_contexts",
)


@dataclass(frozen=True)
class CVPromptEditorViewModel:
    system: str
    algorithm_selector: str
    combined: str
    algorithm_contexts: str

    @classmethod
    def from_mapping(cls, prompts: dict[str, str]) -> "CVPromptEditorViewModel":
        return cls(
            system=str(prompts.get("system", "")),
            algorithm_selector=str(prompts.get("algorithm_selector", "")),
            combined=str(prompts.get("combined", "")),
            algorithm_contexts=str(prompts.get("algorithm_contexts", "")),
        )

    def to_mapping(self) -> dict[str, str]:
        return {
            "system": self.system,
            "algorithm_selector": self.algorithm_selector,
            "combined": self.combined,
            "algorithm_contexts": self.algorithm_contexts,
        }


class CVPromptSettingsService:
    """Loads, saves, resets and inspects editable CV prompts."""

    def __init__(self, settings_manager=None) -> None:
        self._settings_manager = require_settings_manager(
            settings_manager,
            owner="CVPromptSettingsService",
        )

    def load(self) -> CVPromptEditorViewModel:
        return CVPromptEditorViewModel.from_mapping(
            {
                key: load_custom_prompt(
                    key,
                    settings_manager=self._settings_manager,
                )
                for key in PROMPT_ORDER
            }
        )

    def save(self, view_model: CVPromptEditorViewModel) -> None:
        for key, text in view_model.to_mapping().items():
            if not save_custom_prompt(
                key,
                text,
                settings_manager=self._settings_manager,
            ):
                raise RuntimeError(f"Could not save CV prompt '{key}'")

    def reset_to_defaults(self) -> CVPromptEditorViewModel:
        return CVPromptEditorViewModel.from_mapping(
            reset_all_prompts(settings_manager=self._settings_manager)
        )

    def modified_keys(self) -> tuple[str, ...]:
        return tuple(
            key
            for key in PROMPT_ORDER
            if is_prompt_modified(
                key,
                settings_manager=self._settings_manager,
            )
        )
