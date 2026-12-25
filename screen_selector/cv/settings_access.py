"""Typed access to CV runtime settings."""

from __future__ import annotations

from copy import deepcopy
from dataclasses import dataclass
from typing import Any

from screen_selector.cv.settings_boundary import CVSettingsBoundary
from screen_selector.cv.settings_schema import CV_USER_DEFAULTS
from screen_selector.cv.app_mode import (
    AppMode,
    app_mode_unavailable_reason,
    deferred_app_mode_values,
    is_deferred_app_mode,
    is_selectable_app_mode,
    parse_app_mode,
    selectable_app_mode_values,
)
from settings_core.stores import get_nested
from screph_process.messages import QT_TRANSLATE_NOOP, translate

STORE_NAME = "CVRuntimeSettings"
IN_MEMORY_PATH = "<in-memory:screen_selector.cv>"
BOUNDARY = CVSettingsBoundary(
    store=STORE_NAME,
    in_memory_path=IN_MEMORY_PATH,
    user_action=(
        QT_TRANSLATE_NOOP(
            "SettingsMessages",
            "Проверьте настройки CV сохранения или выполните явный сброс CV settings.",
        )
    ),
)

CV_SAVE_RESULTS_DATA_KEY = "cv.results.save_data"
CV_SAVE_OCR_IMAGES_KEY = "cv.ocr.save_images"
CV_APP_MODE_KEY = "cv.app_mode"


def _default(key: str, fallback: Any = None) -> Any:
    return deepcopy(get_nested(CV_USER_DEFAULTS, key, fallback))


def _coerce_bool(value: Any, *, default: bool, key: str, context: str) -> bool:
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)):
        return bool(value)
    if isinstance(value, str):
        text = value.strip().lower()
        if text in {"true", "yes", "on", "1"}:
            return True
        if text in {"false", "no", "off", "0"}:
            return False
    BOUNDARY.report_once(
        key=key,
        message=(
            translate(
                "CVMessages",
                "Настройка CV сохранения имеет некорректный тип. Будет использовано "
                "значение по умолчанию.",
            )
        ),
        reason="default_fallback",
        details=translate(
            "CVMessages",
            "Context: {context}\n"
            "Значение: {value!r}",
        ).format(context=context, value=value),
        fallback_value=default,
        context=context,
    )
    return bool(default)


def _read_bool(
    settings_manager: Any,
    *,
    key: str,
    default: bool,
    context: str,
    report_missing_backend: bool,
) -> bool:
    if settings_manager is None:
        if report_missing_backend:
            BOUNDARY.report_missing_backend_once(
                key="cv.runtime.settings_backend_missing",
                message=(
                    translate(
                        "CVMessages",
                        "CV runtime запущен без backend настроек. Используются значения "
                        "сохранения по умолчанию.",
                    )
                ),
                fallback_value="CV runtime defaults",
                context=context,
            )
        return bool(default)
    value = BOUNDARY.load_value(
        settings_manager,
        key=key,
        default=default,
        expected_type=bool,
        context=context,
        failure_message=(
            translate(
                "CVMessages",
                "Не удалось загрузить настройку CV сохранения. Будет использовано значение "
                "по умолчанию.",
            )
        ),
        report_missing_backend=False,
        retry_without_expected_type_on_type_error=True,
    )
    return _coerce_bool(value, default=default, key=key, context=context)


@dataclass(frozen=True)
class CVSaveSettings:
    save_results_data: bool = bool(_default(CV_SAVE_RESULTS_DATA_KEY, True))
    save_ocr_images: bool = bool(_default(CV_SAVE_OCR_IMAGES_KEY, False))

    @classmethod
    def load(
        cls,
        settings_manager: Any,
        *,
        context: str = "CVRuntime",
        report_missing_backend: bool = False,
    ) -> "CVSaveSettings":
        return cls(
            save_results_data=_read_bool(
                settings_manager,
                key=CV_SAVE_RESULTS_DATA_KEY,
                default=bool(_default(CV_SAVE_RESULTS_DATA_KEY, True)),
                context=context,
                report_missing_backend=report_missing_backend,
            ),
            save_ocr_images=_read_bool(
                settings_manager,
                key=CV_SAVE_OCR_IMAGES_KEY,
                default=bool(_default(CV_SAVE_OCR_IMAGES_KEY, False)),
                context=context,
                report_missing_backend=report_missing_backend,
            ),
        )


def cv_settings_manager_for_panel(panel: Any) -> Any:
    if panel is None:
        return None
    direct = getattr(panel, "settings_manager", None)
    if direct is not None:
        return direct
    return getattr(getattr(panel, "mw", None), "settings_manager", None)


def cv_save_settings_for_panel(panel: Any) -> CVSaveSettings:
    return CVSaveSettings.load(
        cv_settings_manager_for_panel(panel),
        context="CVPanelRuntime",
        report_missing_backend=panel is not None,
    )


def _validated_selectable_app_mode(
    value: Any,
    *,
    context: str,
) -> AppMode | None:
    try:
        mode = parse_app_mode(value)
    except ValueError as exc:
        BOUNDARY.report_once(
            key=CV_APP_MODE_KEY,
            message=(
                translate(
                    "CVMessages",
                    "Некорректный CV app mode заблокирован. Выберите доступный режим явно.",
                )
            ),
            reason="mode_invalid",
            details=f"Context: {context}\nValue: {value!r}\nError: {exc}",
            fallback_value=None,
            context=context,
        )
        return None
    if is_selectable_app_mode(mode):
        return mode
    is_deferred = is_deferred_app_mode(mode)
    reason = app_mode_unavailable_reason(mode)
    if is_deferred:
        message = (
            translate(
                "CVMessages",
                "CV app mode {value!r} отключен во входных точках пользовательского "
                "переключения и будет реализован позже. Режим CV заблокирован до явного "
                "выбора доступного режима.",
            ).format(value=mode.value)
        )
        reason_code = "mode_deferred"
    else:
        message = (
            translate(
                "CVMessages",
                "Выбранный CV app mode отключен для переключения. Режим CV заблокирован до "
                "явного выбора доступного режима.",
            )
        )
        reason_code = "mode_disabled"
    BOUNDARY.report_once(
        key=CV_APP_MODE_KEY,
        message=message,
        reason=reason_code,
        details=(
            translate(
                "CVMessages",
                "Context: {context}\n"
                "Значение: {value!r}\n"
                "Selectable modes: {items}\n"
                "Deferred modes: {items2}\n"
                "Reason: {reason}",
            ).format(
                context=context,
                value=mode.value,
                items=', '.join(selectable_app_mode_values()),
                items2=', '.join(deferred_app_mode_values()) or '-',
                reason=reason or 'Mode is not in selectable app modes.',
            )
        ),
        fallback_value=None,
        context=context,
    )
    return None


def cv_app_mode_for_settings_manager(
    settings_manager: Any,
    *,
    context: str = "CVRuntime",
    report_missing_backend: bool = False,
) -> AppMode | None:
    default = str(_default(CV_APP_MODE_KEY, AppMode.GENERAL.value))
    if settings_manager is None:
        if report_missing_backend:
            BOUNDARY.report_missing_backend_once(
                key="cv.app_mode.settings_backend_missing",
                message=(
                    translate(
                        "CVMessages",
                        "CV runtime запущен без backend настроек. Эффективный CV режим не "
                        "определён.",
                    )
                ),
                fallback_value=None,
                context=context,
            )
        return None
    try:
        try:
            value = settings_manager.get_setting(
                CV_APP_MODE_KEY,
                default,
                expected_type=str,
            )
        except TypeError:
            value = settings_manager.get_setting(CV_APP_MODE_KEY, default)
    except Exception as exc:
        BOUNDARY.report_once(
            key=CV_APP_MODE_KEY,
            message=(
                translate(
                    "CVMessages",
                    "Не удалось загрузить режим CV. Эффективный CV режим не определён.",
                )
            ),
            reason="mode_read_failed",
            details=f"Context: {context}\nError: {type(exc).__name__}: {exc}",
            fallback_value=None,
            context=context,
        )
        return None
    return _validated_selectable_app_mode(value, context=context)


def cv_app_mode_for_panel(
    panel: Any,
    *,
    context: str = "CVPanelRuntime",
) -> AppMode | None:
    return cv_app_mode_for_settings_manager(
        cv_settings_manager_for_panel(panel),
        context=context,
        report_missing_backend=panel is not None,
    )


def cv_method_catalog_mode_for_panel(
    panel: Any,
    *,
    context: str = "CVMethodCatalog",
) -> AppMode | None:
    """Resolve the registry authority used by this exact panel context."""

    execution_context = getattr(panel, "execution_context", None)
    declared_mode = str(
        getattr(execution_context, "method_catalog_mode", "") or ""
    ).strip()
    if declared_mode:
        return parse_app_mode(declared_mode)
    return cv_app_mode_for_panel(panel, context=context)
