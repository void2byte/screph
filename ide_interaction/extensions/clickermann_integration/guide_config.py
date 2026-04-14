from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path
from typing import Optional

from settings_modules.settings_manager import SettingsManager
from utils.code_tool_guides import (
    CLICKERMANN_GUIDE_NAME as BASE_GUIDE_NAME,
    get_code_tool_guides_root,
    resolve_code_tool_guide_path,
)


PROMPTS_DIR = get_code_tool_guides_root()


@dataclass(frozen=True)
class ClickermannGuideSpec:
    guide_id: str
    label: str
    path: Path
    default_enabled: bool = False


GUIDE_SPECS: tuple[ClickermannGuideSpec, ...] = (
    ClickermannGuideSpec(
        guide_id="base",
        label="LLM Clickermann Guide",
        path=resolve_code_tool_guide_path(BASE_GUIDE_NAME),
        default_enabled=True,
    ),
    ClickermannGuideSpec(
        guide_id="ai_guide_en",
        label="Clickermann AI Guide EN",
        path=resolve_code_tool_guide_path(
            "clickermann_full_guide",
            "CLICKERMANN_AI_GUIDE_EN.md",
        ),
        default_enabled=True,
    ),
)


def iter_guide_specs() -> tuple[ClickermannGuideSpec, ...]:
    return GUIDE_SPECS


def _default_selected_ids() -> list[str]:
    return [spec.guide_id for spec in GUIDE_SPECS if spec.default_enabled]


def is_clickermann_guide_path(path: Optional[Path]) -> bool:
    if path is None:
        return False
    try:
        name = Path(path).name.lower()
    except Exception:
        return False
    if name == BASE_GUIDE_NAME.lower():
        return True
    for spec in GUIDE_SPECS:
        if spec.path.name.lower() == name:
            return True
    return False


def get_selected_guide_ids(
    settings_manager: Optional[SettingsManager] = None,
) -> list[str]:
    sm = settings_manager or SettingsManager.instance()
    raw = sm.get_setting(
        "clickermann.guide_ids_json",
        json.dumps(_default_selected_ids(), ensure_ascii=False),
        expected_type=str,
    )
    try:
        items = json.loads(str(raw or "[]"))
    except Exception:
        items = _default_selected_ids()
    result: list[str] = []
    allowed = {spec.guide_id for spec in GUIDE_SPECS}
    for item in items if isinstance(items, list) else []:
        key = str(item or "").strip()
        if key and key in allowed and key not in result:
            result.append(key)
    if not result:
        result = _default_selected_ids()
    return result


def resolve_selected_guide_paths(
    *,
    settings_manager: Optional[SettingsManager] = None,
    preferred_guide_path: Optional[Path] = None,
) -> list[Path]:
    selected_ids = set(get_selected_guide_ids(settings_manager))
    result: list[Path] = []
    seen: set[str] = set()

    preferred = Path(preferred_guide_path) if preferred_guide_path is not None else None
    if preferred is not None and preferred.name.lower() == BASE_GUIDE_NAME.lower():
        key = str(preferred).lower()
        seen.add(key)
        if "base" in selected_ids:
            result.append(preferred)

    for spec in GUIDE_SPECS:
        if spec.guide_id not in selected_ids:
            continue
        candidate = (
            preferred if spec.guide_id == "base" and preferred is not None else spec.path
        )
        key = str(candidate).lower()
        if key in seen:
            continue
        seen.add(key)
        result.append(candidate)
    return result
