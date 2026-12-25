"""Typed settings access for selector canvas runtime helpers."""

from __future__ import annotations

import logging
from copy import deepcopy
from typing import Any

from screen_selector.cursor_guides import (
    CURSOR_GUIDES_CURSOR_MODE_SETTING_KEY,
    DEFAULT_CURSOR_GUIDES_CURSOR_MODE,
)
from screen_selector.settings_schema import SELECTOR_USER_DEFAULTS
from settings_core.issues import (
    SettingsIssue,
    SettingsIssueSeverity,
    report_settings_issue,
)
from settings_core.stores import get_nested
from screph_process.messages import translate

logger = logging.getLogger(__name__)

OWNER = "screen_selector"
STORE_NAME = "SelectorCanvasSettings"
SETTINGS_MANAGER_PATH = "<SettingsManager:settings_modules/settings.json>"
IN_MEMORY_PATH = "<in-memory:screen_selector.selector.canvas>"

_REPORTED_ISSUES: set[tuple[str, str, str]] = set()


def _default(key: str, fallback: Any = None) -> Any:
    return deepcopy(get_nested(SELECTOR_USER_DEFAULTS, key, fallback))


def _report_once(
    *,
    key: str,
    message: str,
    reason: str,
    details: str = "",
    fallback_value: Any = None,
    severity: SettingsIssueSeverity = SettingsIssueSeverity.ERROR,
    path: str = SETTINGS_MANAGER_PATH,
    context: str,
) -> None:
    issue_id = (context, key, reason)
    if issue_id in _REPORTED_ISSUES:
        return
    _REPORTED_ISSUES.add(issue_id)
    report_settings_issue(
        SettingsIssue(
            key=key,
            owner=OWNER,
            store=STORE_NAME,
            path=path,
            reason=reason,
            message=message,
            details=details,
            fallback_value=fallback_value,
            severity=severity,
            user_action=(
                translate(
                    "SelectorMessages",
                    "Проверьте настройки выделения/канвы или выполните явный сброс "
                    "selector settings.",
                )
            ),
        )
    )


def _read_setting(
    settings_manager: Any,
    *,
    key: str,
    default: Any,
    expected_type: type,
    context: str,
) -> Any:
    if settings_manager is None:
        _report_once(
            key="selector.canvas.settings_backend_missing",
            message=(
                translate(
                    "SelectorMessages",
                    "Selector canvas запущен без backend настроек. Используются in-memory "
                    "значения по умолчанию.",
                )
            ),
            reason="settings_backend_missing",
            details=translate(
                "SelectorMessages",
                "{context} не получил injected settings_manager.",
            ).format(context=context),
            fallback_value="selector canvas defaults",
            severity=SettingsIssueSeverity.WARNING,
            path=IN_MEMORY_PATH,
            context=context,
        )
        return deepcopy(default)
    try:
        return settings_manager.get_setting(
            key,
            deepcopy(default),
            expected_type=expected_type,
        )
    except Exception as exc:
        logger.exception("Failed to load selector canvas setting %s", key)
        _report_once(
            key=key,
            message=(
                translate(
                    "SelectorMessages",
                    "Не удалось загрузить настройку selector canvas. Будет использовано "
                    "значение по умолчанию.",
                )
            ),
            reason="default_fallback",
            details=translate(
                "SelectorMessages",
                "Context: {context}\n"
                "Ошибка: {exc}",
            ).format(context=context, exc=exc),
            fallback_value=default,
            context=context,
        )
        return deepcopy(default)


def selector_settings_manager_from_controller(controller: Any) -> Any:
    return getattr(
        getattr(controller, "main_window_logic", None), "settings_manager", None
    )


class GeometrySettingsAccessor:
    """Small runtime accessor for canvas geometry settings."""

    def __init__(self, settings_manager: Any, *, context: str = "SelectorCanvas"):
        self._settings_manager = settings_manager
        self._context = context

    def _get(self, key: str, fallback: Any, expected_type: type) -> Any:
        return _read_setting(
            self._settings_manager,
            key=key,
            default=_default(key, fallback),
            expected_type=expected_type,
            context=self._context,
        )

    def get_handle_size(self) -> float:
        return float(self._get("selection.geometry.vertex_handle_size", 8, int))

    def get_path_hit_width(self) -> float:
        return float(self._get("selection.geometry.path_hit_width", 3.0, float))

    def get_close_snap_radius(self) -> float:
        return float(self._get("selection.geometry.close_snap_radius", 12.0, float))

    def get_magnetic_lasso_width(self) -> int:
        value = int(self._get("selection.geometry.magnetic_lasso_width", 18, int))
        return max(1, min(256, value))

    def get_magnetic_lasso_contrast(self) -> int:
        value = int(self._get("selection.geometry.magnetic_lasso_contrast", 20, int))
        return max(1, min(100, value))

    def get_magnetic_lasso_frequency(self) -> int:
        value = int(self._get("selection.geometry.magnetic_lasso_frequency", 57, int))
        return max(0, min(100, value))

    def cursor_guides_enabled(self) -> bool:
        return bool(self._get("selection.geometry.cursor_guides_enabled", True, bool))

    def cursor_guides_cursor_mode(self) -> str:
        return str(
            self._get(
                CURSOR_GUIDES_CURSOR_MODE_SETTING_KEY,
                DEFAULT_CURSOR_GUIDES_CURSOR_MODE,
                str,
            )
        )

    def cursor_guides_horizontal_enabled(self) -> bool:
        return bool(
            self._get("selection.geometry.cursor_guides_horizontal", True, bool)
        )

    def cursor_guides_vertical_enabled(self) -> bool:
        return bool(self._get("selection.geometry.cursor_guides_vertical", True, bool))

    def cursor_guides_color(self) -> str:
        return str(
            self._get(
                "selection.geometry.cursor_guides_color",
                "#00C2FF",
                str,
            )
        )

    def cursor_guides_width(self) -> float:
        value = float(self._get("selection.geometry.cursor_guides_width", 1.0, float))
        return max(0.5, min(10.0, value))

    def cursor_guides_opacity_percent(self) -> int:
        value = int(
            self._get(
                "selection.geometry.cursor_guides_opacity_percent",
                65,
                int,
            )
        )
        return max(0, min(100, value))

    def cursor_guides_dashed(self) -> bool:
        return bool(self._get("selection.geometry.cursor_guides_dashed", True, bool))

    def auto_pan_enabled(self) -> bool:
        return bool(self._get("selection.geometry.auto_pan_enabled", True, bool))

    def auto_pan_speed_percent(self) -> int:
        value = int(self._get("selection.geometry.auto_pan_speed_percent", 100, int))
        return max(25, min(300, value))

    def auto_pan_speed_factor(self) -> float:
        return self.auto_pan_speed_percent() / 100.0

    def edge_focus_enabled(self) -> bool:
        return bool(self._get("selection.edges.focus_mode", False, bool))

    def get_min_size(self) -> tuple[int, int]:
        min_w = int(self._get("selection.min_width", 1, int))
        min_h = int(self._get("selection.min_height", 1, int))
        return max(min_w, 1), max(min_h, 1)


def geometry_settings_for_controller(controller: Any) -> GeometrySettingsAccessor:
    accessor = getattr(
        getattr(controller, "element_controller", None), "settings_accessor", None
    )
    if isinstance(accessor, GeometrySettingsAccessor):
        return accessor
    return GeometrySettingsAccessor(
        selector_settings_manager_from_controller(controller),
        context="SelectorCanvas",
    )
