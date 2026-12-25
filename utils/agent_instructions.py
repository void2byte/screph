"""Resolve the selected coding contract for the resulting Screph program."""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path

from utils.app_paths import get_resource_file
from utils.project_localization import PROJECT_LANGUAGE_CODES
from screen_selector.project_consumer_policy import (
    GUI_PROJECT_CONSUMERS,
    require_project_consumer,
)


AGENT_INSTRUCTIONS_ROOT_PARTS = ("assets", "agent_instructions")

SCREPH_AUTOMATE_INSTRUCTIONS_NAME = "AGENT_INSTRUCTIONS.screph_automate.ru_RU.md"
PYAUTOGUI_INSTRUCTIONS_NAME = "AGENT_INSTRUCTIONS.pyautogui.ru_RU.md"
AGENT_INSTRUCTIONS_OUTPUT_NAME = "AGENT_INSTRUCTIONS.md"
AGENT_INSTRUCTIONS_PROGRAM_MODES = (
    "general",
    "gui_automation",
    "industrial",
    "uav",
    "ground_robotics",
)
AGENT_INSTRUCTIONS_LANGUAGES = PROJECT_LANGUAGE_CODES


@lru_cache(maxsize=1)
def get_agent_instructions_root() -> Path:
    return get_resource_file(*AGENT_INSTRUCTIONS_ROOT_PARTS)


def resolve_instruction_asset_path(*relative_parts: str) -> Path:
    return get_agent_instructions_root().joinpath(*relative_parts)


def agent_instructions_asset_name(
    program_mode: object,
    language_code: object,
    *,
    project_target: object = "internal",
) -> str:
    mode = str(getattr(program_mode, "value", program_mode) or "").strip().lower()
    language = str(language_code or "").strip()
    target = str(project_target or "").strip().lower()
    if mode not in AGENT_INSTRUCTIONS_PROGRAM_MODES:
        raise ValueError(f"Unsupported agent instructions ProgramMode: {mode!r}")
    if language not in AGENT_INSTRUCTIONS_LANGUAGES:
        raise ValueError(f"Unsupported agent instructions language: {language!r}")
    require_project_consumer(mode, target)
    if target in GUI_PROJECT_CONSUMERS:
        return f"AGENT_INSTRUCTIONS.{target}.{language}.md"
    return f"AGENT_INSTRUCTIONS.{mode}.{language}.md"


def resolve_agent_instructions_path(
    program_mode: object,
    language_code: object,
    *,
    project_target: object = "internal",
) -> Path:
    return resolve_instruction_asset_path(
        agent_instructions_asset_name(
            program_mode,
            language_code,
            project_target=project_target,
        )
    )


def clear_agent_instructions_cache() -> None:
    get_agent_instructions_root.cache_clear()
