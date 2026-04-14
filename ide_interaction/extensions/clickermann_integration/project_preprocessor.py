from __future__ import annotations

import json
import logging
from pathlib import Path
from typing import Any, Optional

from .guide_config import BASE_GUIDE_NAME
from .runtime_assets import (
    runtime_asset_reference,
    stage_clickermann_runtime_asset,
)

logger = logging.getLogger(__name__)

SOURCE_IMAGE_SUFFIXES = {
    ".png",
    ".jpg",
    ".jpeg",
    ".webp",
    ".gif",
    ".tif",
    ".tiff",
}
JSON_IMAGE_SUFFIXES = SOURCE_IMAGE_SUFFIXES | {".bmp"}
IGNORED_DIR_NAMES = {
    ".git",
    ".hg",
    ".svn",
    "__pycache__",
}


def is_clickermann_project(
    *,
    project_json_path: Optional[Path] = None,
    workspace: Optional[Path] = None,
    guide_path: Optional[Path] = None,
) -> bool:
    if guide_path is not None:
        try:
            if Path(guide_path).name.lower() == BASE_GUIDE_NAME.lower():
                return True
        except Exception:
            pass

    candidates: list[Path] = []
    if project_json_path is not None:
        try:
            candidates.append(Path(project_json_path).parent)
        except Exception:
            pass
    if workspace is not None:
        try:
            candidates.append(Path(workspace))
        except Exception:
            pass

    seen: set[str] = set()
    for candidate in candidates:
        try:
            resolved = candidate.resolve()
        except Exception:
            resolved = candidate
        key = str(resolved).lower()
        if key in seen:
            continue
        seen.add(key)
        try:
            if (resolved / BASE_GUIDE_NAME).exists():
                return True
            if (resolved / "main.cms").exists():
                return True
            if any(resolved.glob("*.cms")):
                return True
        except Exception:
            continue
    return False


def _iter_project_images(project_dir: Path) -> list[Path]:
    items: list[Path] = []
    root = Path(project_dir)
    if not root.exists() or not root.is_dir():
        return items
    for path in root.rglob("*"):
        try:
            if not path.is_file():
                continue
        except Exception:
            continue
        if any(part in IGNORED_DIR_NAMES for part in path.parts):
            continue
        suffix = path.suffix.lower()
        if suffix not in SOURCE_IMAGE_SUFFIXES:
            continue
        if path.name.lower().endswith(".clickermann.bmp"):
            continue
        items.append(path)
    return items


def _normalize_json_path(raw: str) -> str:
    return str(raw or "").strip().replace("\\", "/")


def _rewrite_json_image_paths(value: Any, project_dir: Path) -> tuple[Any, int]:
    if isinstance(value, dict):
        total = 0
        updated: dict[str, Any] = {}
        for key, item in value.items():
            new_item, changed = _rewrite_json_image_paths(item, project_dir)
            updated[key] = new_item
            total += changed
        return updated, total

    if isinstance(value, list):
        total = 0
        updated_items: list[Any] = []
        for item in value:
            new_item, changed = _rewrite_json_image_paths(item, project_dir)
            updated_items.append(new_item)
            total += changed
        return updated_items, total

    if not isinstance(value, str):
        return value, 0

    raw = _normalize_json_path(str(value or ""))
    if not raw:
        return value, 0
    suffix = Path(raw).suffix.lower()
    if suffix not in JSON_IMAGE_SUFFIXES:
        return value, 0

    original_path = Path(raw)
    resolved = original_path if original_path.is_absolute() else (project_dir / original_path)
    if not resolved.exists():
        return value, 0

    target = resolved
    try:
        new_value = runtime_asset_reference(project_dir, target)
    except Exception:
        logger.exception("Failed to stage Clickermann runtime asset: %s", target)
        return value, 0
    if new_value == value:
        return value, 0
    return new_value, 1


def ensure_clickermann_project_prepared(
    *,
    project_json_path: Path,
    workspace: Optional[Path] = None,
    guide_path: Optional[Path] = None,
) -> dict[str, object]:
    project_json = Path(project_json_path)
    project_dir = Path(workspace) if workspace is not None else project_json.parent
    report = {
        "applied": False,
        "project_json_path": project_json,
        "project_dir": project_dir,
        "converted_images": 0,
        "rewritten_json_paths": 0,
        "bmp_paths": [],
    }

    if not is_clickermann_project(
        project_json_path=project_json,
        workspace=project_dir,
        guide_path=guide_path,
    ):
        return report

    converted_paths: list[str] = []
    for image_path in _iter_project_images(project_dir):
        try:
            bmp_path = stage_clickermann_runtime_asset(project_dir, image_path)
        except Exception:
            logger.exception("Failed to preprocess Clickermann image: %s", image_path)
            continue
        converted_paths.append(bmp_path.as_posix())

    report["converted_images"] = len(converted_paths)

    try:
        raw = project_json.read_text(encoding="utf-8")
        data = json.loads(raw)
    except Exception:
        logger.exception("Failed to read Clickermann project json: %s", project_json)
        return report

    updated_data, rewritten = _rewrite_json_image_paths(data, project_dir)
    if rewritten:
        project_json.write_text(
            json.dumps(updated_data, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
    report["rewritten_json_paths"] = int(rewritten)
    report["bmp_paths"] = converted_paths
    report["applied"] = bool(int(report["converted_images"]) or int(rewritten))
    return report
