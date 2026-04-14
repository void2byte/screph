from __future__ import annotations

import hashlib
import re
from pathlib import Path

from PIL import Image


RUNTIME_ASSET_PREFIX = "cmrt_"


def _sanitize_stem(value: str) -> str:
    cleaned = re.sub(r"[^A-Za-z0-9._-]+", "_", str(value or "").strip())
    cleaned = cleaned.strip("._-")
    return cleaned or "asset"


def runtime_assets_dir(project_dir: Path) -> Path:
    return Path(project_dir)


def is_runtime_asset_path(project_dir: Path, candidate: Path) -> bool:
    root = Path(project_dir)
    current = Path(candidate)
    try:
        current.resolve().relative_to(root.resolve())
    except Exception:
        return False
    name = current.name.lower()
    return name.startswith(RUNTIME_ASSET_PREFIX) and name.endswith(".bmp")


def _runtime_asset_name(source_path: Path) -> str:
    source = Path(source_path)
    stem = source.name
    if stem.lower().endswith(".clickermann.bmp"):
        stem = stem[: -len(".clickermann.bmp")]
    else:
        stem = source.stem
    safe_stem = _sanitize_stem(stem)[:40]
    digest = hashlib.sha1(
        source.as_posix().encode("utf-8"),
        usedforsecurity=False,
    ).hexdigest()[:12]
    return f"{RUNTIME_ASSET_PREFIX}{safe_stem}_{digest}.bmp"


def stage_clickermann_runtime_asset(project_dir: Path, image_path: Path) -> Path:
    project_root = Path(project_dir)
    source = Path(image_path)
    target_dir = runtime_assets_dir(project_root)
    target_dir.mkdir(parents=True, exist_ok=True)

    if is_runtime_asset_path(project_root, source):
        return source

    target = target_dir / _runtime_asset_name(source)
    source_mtime = 0.0
    target_mtime = -1.0
    try:
        source_mtime = float(source.stat().st_mtime)
    except Exception:
        source_mtime = 0.0
    try:
        target_mtime = float(target.stat().st_mtime)
    except Exception:
        target_mtime = -1.0

    if target.exists() and target_mtime >= source_mtime:
        return target

    with Image.open(source) as img:
        img.convert("RGB").save(target, format="BMP")
    return target


def runtime_asset_reference(
    project_dir: Path,
    image_path: Path,
    *,
    absolute: bool = False,
) -> str:
    staged = stage_clickermann_runtime_asset(project_dir, image_path)
    if absolute:
        return staged.as_posix()
    return staged.name
