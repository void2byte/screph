from __future__ import annotations

import logging
from pathlib import Path

from PySide6.QtGui import QIcon
from PySide6.QtWidgets import QApplication, QStyle

from utils.app_paths import get_resource_root
from .icon_catalog import ASSET_GLYPHS
from .icon_motion import register_icon_motion
from .icons import themed_icon

try:
    from assets import icons_rc as _icons_rc  # noqa: F401
except Exception:
    _icons_rc = None


logger = logging.getLogger(__name__)
APP_ICON_CANDIDATES = (
    ":/icons/app_icon.svg",
    "app_icon.svg",
    ":/icons/app_icon.ico",
    ":/icons/custom_icon.ico",
    "app_icon.ico",
    "custom_icon.ico",
)


def _resource_dirs() -> tuple[Path, Path, Path]:
    root = get_resource_root()
    assets_dir = root / "assets"
    icons_dir = assets_dir / "icons"
    return root, assets_dir, icons_dir


def _as_path(value: str | Path | None) -> Path | None:
    if value is None:
        return None
    if isinstance(value, Path):
        return value
    text = str(value).strip()
    if not text or text.startswith(":/"):
        return None
    return Path(text)


def _iter_resource_candidates(text: str):
    if text.startswith(":/"):
        yield text
        return
    icon_name = Path(text).name
    if icon_name:
        yield f":/icons/{icon_name}"


def resolve_asset_path(value: str | Path | None) -> Path | None:
    path = _as_path(value)
    if path is None:
        return None
    if path.is_absolute():
        return path if path.exists() else None

    root_dir, assets_dir, icons_dir = _resource_dirs()
    for candidate in (
        root_dir / path,
        assets_dir / path,
        icons_dir / path,
        icons_dir / path.name,
    ):
        if candidate.exists():
            return candidate
    return None


def load_icon(
    value: str | Path | None,
    fallback_standard: QStyle.StandardPixmap | None = None,
    *,
    surface: str = "",
) -> QIcon:
    if value:
        text = str(value).strip()
        spec = ASSET_GLYPHS.get(Path(text).name)
        if spec is not None:
            glyph, semantic = spec
            return register_icon_motion(
                themed_icon(glyph, semantic, surface=surface),
                Path(text).name,
                glyph=glyph,
                semantic=semantic,
                surface=surface,
            )
        for resource_path in _iter_resource_candidates(text):
            icon = QIcon(resource_path)
            if not icon.isNull():
                return register_icon_motion(icon, Path(text).name)
        resolved = resolve_asset_path(text)
        if resolved is not None:
            icon = QIcon(str(resolved))
            if not icon.isNull():
                return register_icon_motion(icon, resolved.name)

    app = QApplication.instance()
    if app is not None and fallback_standard is not None:
        return app.style().standardIcon(fallback_standard)
    return QIcon()


def load_app_icon(
    fallback_standard: QStyle.StandardPixmap = QStyle.StandardPixmap.SP_ComputerIcon,
) -> QIcon:
    for candidate in APP_ICON_CANDIDATES:
        icon = load_icon(candidate)
        if not icon.isNull():
            return icon
    logger.warning(
        "App icon was not found in program resources; falling back to a standard system icon."
    )
    return load_icon(None, fallback_standard)
