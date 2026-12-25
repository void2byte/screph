"""Deprecated import surface; shared asset helpers live in :mod:`ui_common`."""

from ui_common.assets import (
    APP_ICON_CANDIDATES,
    load_app_icon,
    load_icon,
    resolve_asset_path,
)

__all__ = [
    "APP_ICON_CANDIDATES",
    "load_app_icon",
    "load_icon",
    "resolve_asset_path",
]
