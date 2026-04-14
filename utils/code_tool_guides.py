"""Public-safe resolver for bundled code tool guide assets."""

from __future__ import annotations

import os
from functools import lru_cache
from pathlib import Path

from utils.app_paths import get_resource_file


PUBLIC_GUIDES_ROOT_PARTS = ("assets", "guides", "code_tools")
LEGACY_CODEGEN_PROMPTS_ROOT_PARTS = ("ide_interaction", "codegen", "prompts")
PYAUTOGUI_GUIDE_NAME = "LLM_PYAUTOGUI_GUIDE.md"
CLICKERMANN_GUIDE_NAME = "LLM_CLICKERMANN_GUIDE.md"


def _candidate_guide_roots() -> tuple[Path, ...]:
    return (
        get_resource_file(*PUBLIC_GUIDES_ROOT_PARTS),
        get_resource_file(*LEGACY_CODEGEN_PROMPTS_ROOT_PARTS),
    )


@lru_cache(maxsize=1)
def get_code_tool_guides_root() -> Path:
    candidates = _candidate_guide_roots()
    for candidate in candidates:
        if candidate.exists():
            return candidate
    return candidates[0]


def resolve_code_tool_guide_path(*relative_parts: str) -> Path:
    return get_code_tool_guides_root().joinpath(*relative_parts)


PYAUTOGUI_GUIDE_PATH = os.fspath(resolve_code_tool_guide_path(PYAUTOGUI_GUIDE_NAME))
CLICKERMANN_GUIDE_PATH = os.fspath(resolve_code_tool_guide_path(CLICKERMANN_GUIDE_NAME))


def clear_code_tool_guides_cache() -> None:
    get_code_tool_guides_root.cache_clear()
