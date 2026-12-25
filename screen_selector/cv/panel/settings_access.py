"""Typed settings access for processing panel runtime/local state."""

from __future__ import annotations

from collections.abc import Mapping
from contextlib import contextmanager
from copy import deepcopy
from dataclasses import dataclass, field
from typing import Any

from screen_selector.cv.settings_boundary import CVSettingsBoundary
from screen_selector.cv.settings_schema import CV_LOCAL_STATE_DEFAULTS, CV_USER_DEFAULTS
from .layout_state import PANEL_LAYOUT_KEY, valid_panel_layout
from settings_core.access_boundary import one_commit
from settings_core.issues import SettingsIssueSeverity
from settings_core.stores import get_nested
from screph_process.messages import QT_TRANSLATE_NOOP, translate

STORE_NAME = "CVPanelSettings"
IN_MEMORY_PATH = "<in-memory:screen_selector.cv.panel>"
BOUNDARY = CVSettingsBoundary(
    store=STORE_NAME,
    in_memory_path=IN_MEMORY_PATH,
    user_action=QT_TRANSLATE_NOOP(
        "SettingsMessages",
        "Проверьте настройки обработки или выполните явный сброс настроек обработки.",
    ),
)

APPLY_TO_FULL_IMAGE_KEY = "cv_panel.apply_to_full_image"
AUTO_APPLY_FUTURE_SELECTION_KEY = "cv_panel.auto_apply_future_selection"
AUTO_RECALCULATE_RESULT_KEY = "cv.panel.auto_recalculate_result"
AUTO_COMPUTE_COST_KEY = "cv.panel.auto_compute_cost"
SEGMENT_GEOMETRY_KEY = "cv_panel.segment_geometry"
SAVE_SEGMENTS_MODE_KEY = "cv_panel.save_segments_mode"
PER_SEGMENT_COLOR_KEY = "cv_panel.per_segment_color"
CONTROL_VALUES_KEY = "cv_panel.control_values"
LAST_MODE_KEY = "cv_panel.last_mode"
SHOW_LLM_DEBUG_PANEL_KEY = "cv.panel.show_llm_debug_panel"
CONFIRM_METHOD_REPLACEMENT_KEY = "cv.panel.confirm_method_replacement"
METHOD_PARAMS_KEY = "cv_panel.method_params"
PIPELINE_STEP_SETTINGS_WINDOW_KEY = "cv_panel.pipeline.step_settings_window"
LEGACY_CURSOR_PICK_UI_MODE = "cursor_pick"
LEGACY_CURSOR_PICK_LABEL = "Под курсором"


def load_cv_panel_layout_for_panel(panel: Any) -> dict[str, Any]:
    context = "CVPanel.layout"
    settings_manager = _settings_manager_for_panel(panel)
    default: dict[str, Any] = {}
    if settings_manager is None:
        _report_missing_backend_once(context)
        return default
    value = _load_value(
        settings_manager,
        key=PANEL_LAYOUT_KEY,
        default=default,
        expected_type=dict,
        context=context,
    )
    if not valid_panel_layout(value):
        _report_once(
            key=PANEL_LAYOUT_KEY,
            message=translate(
                "CVMessages",
                "Состояние расположения панели компьютерного зрения имеет некорректный "
                "формат. Будет использовано значение по умолчанию.",
            ),
            reason="default_fallback",
            details=translate(
                "CVMessages",
                "Context: {context}\n"
                "Значение: {value!r}",
            ).format(context=context, value=value),
            fallback_value={},
            context=context,
        )
        return {}
    return deepcopy(dict(value))


def save_cv_panel_layout_for_panel(panel: Any, payload: Mapping[str, Any]) -> bool:
    context = "CVPanel.layout.save"
    if not valid_panel_layout(payload):
        _report_once(
            key=PANEL_LAYOUT_KEY,
            message=translate(
                "CVMessages",
                "Состояние расположения панели компьютерного зрения имеет некорректный "
                "формат и не будет сохранено.",
            ),
            reason="invalid_value",
            details=translate(
                "CVMessages",
                "Context: {context}\n"
                "Значение: {payload!r}",
            ).format(context=context, payload=payload),
            fallback_value={},
            context=context,
        )
        return False
    return _persist_value(
        _settings_manager_for_panel(panel),
        key=PANEL_LAYOUT_KEY,
        value=deepcopy(dict(payload)),
        context=context,
    )


def _local_default(key: str, fallback: Any = None) -> Any:
    return deepcopy(get_nested(CV_LOCAL_STATE_DEFAULTS, key, fallback))


def _user_default(key: str, fallback: Any = None) -> Any:
    return deepcopy(get_nested(CV_USER_DEFAULTS, key, fallback))


def _report_once(
    *,
    key: str,
    message: str,
    reason: str,
    details: str = "",
    fallback_value: Any = None,
    severity: SettingsIssueSeverity = SettingsIssueSeverity.ERROR,
    path: str | None = None,
    context: str,
) -> None:
    BOUNDARY.report_once(
        key=key,
        message=message,
        reason=reason,
        details=details,
        fallback_value=fallback_value,
        severity=severity,
        path=path,
        context=context,
    )


def _settings_manager_for_panel(panel: Any) -> Any:
    ports = getattr(panel, "context_ports", None) if panel is not None else None
    settings_port = getattr(ports, "settings", None)
    parameter_store = getattr(settings_port, "parameter_store", None)
    if parameter_store is not None:
        return parameter_store
    return (
        getattr(getattr(panel, "mw", None), "settings_manager", None)
        if panel is not None
        else None
    )


@contextmanager
def cv_panel_settings_action(panel: Any):
    """Publish the panel settings written by one user action as one commit.

    Several owners of the panel write on the same action (the mode, the
    parameters of an operation, the editor tab). The settings owner makes each
    value active at once and commits them together when the action ends. A
    store without that scope, such as the in-memory store of a presentation
    panel, writes each value as before.
    """
    with one_commit(_settings_manager_for_panel(panel)) as outcome:
        yield outcome


def _report_missing_backend_once(context: str) -> None:
    BOUNDARY.report_missing_backend_once(
        key="cv_panel.settings_backend_missing",
        message=(
            translate(
                "CVMessages",
                "Панель компьютерного зрения запущена без backend настроек. Изменения "
                "состояния панели сохранятся только в памяти.",
            )
        ),
        fallback_value="in-memory processing panel defaults",
        context=context,
    )


def _load_value(
    settings_manager: Any,
    *,
    key: str,
    default: Any,
    expected_type: type | None = None,
    context: str,
) -> Any:
    return BOUNDARY.load_value(
        settings_manager,
        key=key,
        default=default,
        expected_type=expected_type,
        context=context,
        failure_message=(
            translate(
                "CVMessages",
                "Не удалось загрузить настройку обработки. Будет использовано значение по "
                "умолчанию.",
            )
        ),
        report_missing_backend=False,
        retry_without_expected_type_on_type_error=True,
    )


def _persist_value(
    settings_manager: Any,
    *,
    key: str,
    value: Any,
    context: str,
) -> bool:
    return BOUNDARY.save_value(
        settings_manager,
        key=key,
        value=value,
        context=context,
        failure_message=translate("CVMessages", "Не удалось сохранить настройку обработки."),
        backend_declined_message=(
            translate("CVMessages", "Backend настроек отказался сохранить настройку обработки.")
        ),
        fallback_value=value,
        missing_backend_key="cv_panel.settings_backend_missing",
        missing_backend_message=(
            translate(
                "CVMessages",
                "Панель компьютерного зрения запущена без backend настроек. Изменения "
                "состояния панели сохранятся только в памяти.",
            )
        ),
        missing_backend_fallback="in-memory processing panel defaults",
    )


def _normalize_bool_mapping(
    value: Any,
    *,
    key: str,
    context: str,
) -> dict[str, bool]:
    if not isinstance(value, Mapping):
        _report_once(
            key=key,
            message=(
                translate(
                    "CVMessages",
                    "Настройка обработки имеет некорректный тип. Будет использовано "
                    "значение по умолчанию.",
                )
            ),
            reason="default_fallback",
            details=translate(
                "CVMessages",
                "Context: {context}\n"
                "Значение: {value!r}",
            ).format(context=context, value=value),
            fallback_value={},
            context=context,
        )
        return {}
    normalized: dict[str, bool] = {}
    for raw_key, raw_value in value.items():
        state_key = str(raw_key or "").strip()
        if state_key:
            normalized[state_key] = bool(raw_value)
    return normalized


def _normalize_mapping(
    value: Any,
    *,
    key: str,
    context: str,
) -> dict[str, Any]:
    if not isinstance(value, Mapping):
        _report_once(
            key=key,
            message=(
                translate(
                    "CVMessages",
                    "Настройка обработки имеет некорректный тип. Будет использовано "
                    "значение по умолчанию.",
                )
            ),
            reason="default_fallback",
            details=translate(
                "CVMessages",
                "Context: {context}\n"
                "Значение: {value!r}",
            ).format(context=context, value=value),
            fallback_value={},
            context=context,
        )
        return {}
    return {str(raw_key): raw_value for raw_key, raw_value in value.items()}


def _normalize_nested_mapping(
    value: Any,
    *,
    key: str,
    context: str,
) -> dict[str, dict[str, Any]]:
    if not isinstance(value, Mapping):
        _report_once(
            key=key,
            message=(
                translate(
                    "CVMessages",
                    "Настройка обработки имеет некорректный тип. Будет использовано "
                    "значение по умолчанию.",
                )
            ),
            reason="default_fallback",
            details=translate(
                "CVMessages",
                "Context: {context}\n"
                "Значение: {value!r}",
            ).format(context=context, value=value),
            fallback_value={},
            context=context,
        )
        return {}
    normalized: dict[str, dict[str, Any]] = {}
    for raw_key, raw_value in value.items():
        item_key = str(raw_key or "").strip()
        if not item_key:
            continue
        if isinstance(raw_value, Mapping):
            normalized[item_key] = dict(raw_value)
            continue
        _report_once(
            key=f"{key}.{item_key}",
            message=(
                translate(
                    "CVMessages",
                    "Вложенная настройка обработки имеет некорректный тип. Будет "
                    "использовано значение по умолчанию.",
                )
            ),
            reason="default_fallback",
            details=translate(
                "CVMessages",
                "Context: {context}\n"
                "Значение: {raw_value!r}",
            ).format(context=context, raw_value=raw_value),
            fallback_value={},
            context=context,
        )
        normalized[item_key] = {}
    return normalized


def _normalize_step_geometry(value: Any, *, context: str) -> dict[str, int] | None:
    if not isinstance(value, Mapping):
        if value not in (None, {}):
            _report_once(
                key=PIPELINE_STEP_SETTINGS_WINDOW_KEY,
                message=(
                    translate(
                        "CVMessages",
                        "Геометрия окна настроек шага CV pipeline имеет некорректный "
                        "формат. Будет использован размер по умолчанию.",
                    )
                ),
                reason="default_fallback",
                details=translate(
                    "CVMessages",
                    "Context: {context}\n"
                    "Значение: {value!r}",
                ).format(context=context, value=value),
                fallback_value=None,
                context=context,
            )
        return None
    try:
        x = int(value.get("x"))
        y = int(value.get("y"))
        w = int(value.get("w"))
        h = int(value.get("h"))
    except Exception:
        _report_once(
            key=PIPELINE_STEP_SETTINGS_WINDOW_KEY,
            message=(
                translate(
                    "CVMessages",
                    "Геометрия окна настроек шага CV pipeline содержит некорректные "
                    "значения. Будет использован размер по умолчанию.",
                )
            ),
            reason="default_fallback",
            details=translate(
                "CVMessages",
                "Context: {context}\n"
                "Значение: {value!r}",
            ).format(context=context, value=value),
            fallback_value=None,
            context=context,
        )
        return None
    if w <= 120 or h <= 120 or not (-20000 < x < 20000 and -20000 < y < 20000):
        _report_once(
            key=PIPELINE_STEP_SETTINGS_WINDOW_KEY,
            message=(
                translate(
                    "CVMessages",
                    "Геометрия окна настроек шага CV pipeline вышла за безопасные границы. "
                    "Будет использован размер по умолчанию.",
                )
            ),
            reason="default_fallback",
            details=translate(
                "CVMessages",
                "Context: {context}\n"
                "Значение: {value!r}",
            ).format(context=context, value=value),
            fallback_value=None,
            context=context,
        )
        return None
    return {"x": x, "y": y, "w": w, "h": h}


def _normalize_optional_bool(
    value: Any,
    *,
    key: str,
    context: str,
) -> bool | None:
    if value is None:
        return None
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
    _report_once(
        key=key,
        message=(
            translate(
                "CVMessages",
                "Настройка обработки имеет некорректное значение. Будет использовано "
                "значение по умолчанию.",
            )
        ),
        reason="default_fallback",
        details=translate(
            "CVMessages",
            "Context: {context}\n"
            "Значение: {value!r}",
        ).format(context=context, value=value),
        fallback_value=None,
        context=context,
    )
    return None


def _normalize_optional_text(
    value: Any,
    *,
    key: str,
    context: str,
) -> str | None:
    if value is None:
        return None
    try:
        text = str(value).strip()
    except Exception:
        text = ""
    if text:
        return text
    if value in {"", None}:
        return None
    _report_once(
        key=key,
        message=(
            translate(
                "CVMessages",
                "Настройка обработки имеет некорректное значение. Будет использовано "
                "значение по умолчанию.",
            )
        ),
        reason="default_fallback",
        details=translate(
            "CVMessages",
            "Context: {context}\n"
            "Значение: {value!r}",
        ).format(context=context, value=value),
        fallback_value=None,
        context=context,
    )
    return None


def _normalize_required_bool(
    value: Any,
    *,
    key: str,
    default: bool,
    context: str,
) -> bool:
    normalized = _normalize_optional_bool(value, key=key, context=context)
    if normalized is None:
        return bool(default)
    return normalized


def _normalize_last_mode(value: Any, *, context: str) -> dict[str, str] | str | None:
    if value is None:
        return None
    if isinstance(value, Mapping):
        ui_mode = str(value.get("ui_mode") or "").strip()
        single_method = str(value.get("single_method") or "").strip()
        if not ui_mode and not single_method:
            return None
        if ui_mode == LEGACY_CURSOR_PICK_UI_MODE:
            ui_mode = "single_method"
        return {
            "ui_mode": ui_mode,
            "single_method": single_method,
        }
    text = _normalize_optional_text(value, key=LAST_MODE_KEY, context=context)
    if text == LEGACY_CURSOR_PICK_LABEL:
        return {
            "ui_mode": "single_method",
            "single_method": "",
        }
    return text


def _is_legacy_cursor_pick_last_mode(value: Any) -> bool:
    if isinstance(value, Mapping):
        return (
            str(value.get("ui_mode") or "").strip()
            == LEGACY_CURSOR_PICK_UI_MODE
        )
    return str(value or "").strip() == LEGACY_CURSOR_PICK_LABEL


@dataclass(frozen=True)
class CVPanelSettingsState:
    apply_to_full_image: bool = bool(_local_default(APPLY_TO_FULL_IMAGE_KEY, False))
    auto_apply_future_selection: bool = bool(
        _local_default(AUTO_APPLY_FUTURE_SELECTION_KEY, False)
    )
    auto_recalculate_result: bool = bool(
        _user_default(AUTO_RECALCULATE_RESULT_KEY, True)
    )
    auto_compute_cost: bool = bool(_user_default(AUTO_COMPUTE_COST_KEY, True))
    segment_geometry: str | None = None
    save_segments_mode: str | None = None
    per_segment_color: bool = bool(_local_default(PER_SEGMENT_COLOR_KEY, False))
    control_values: dict[str, Any] = field(default_factory=dict)
    last_mode: dict[str, str] | str | None = None
    show_llm_debug_panel: bool = bool(_user_default(SHOW_LLM_DEBUG_PANEL_KEY, False))

    @classmethod
    def load(
        cls,
        settings_manager: Any,
        *,
        context: str = "CVPanelState",
    ) -> "CVPanelSettingsState":
        if settings_manager is None:
            _report_missing_backend_once(context)
            return cls()
        apply_to_full_image = _normalize_required_bool(
            _load_value(
                settings_manager,
                key=APPLY_TO_FULL_IMAGE_KEY,
                default=_local_default(APPLY_TO_FULL_IMAGE_KEY, False),
                expected_type=bool,
                context=context,
            ),
            key=APPLY_TO_FULL_IMAGE_KEY,
            default=bool(_local_default(APPLY_TO_FULL_IMAGE_KEY, False)),
            context=context,
        )
        auto_apply_future = _normalize_required_bool(
            _load_value(
                settings_manager,
                key=AUTO_APPLY_FUTURE_SELECTION_KEY,
                default=_local_default(AUTO_APPLY_FUTURE_SELECTION_KEY, False),
                expected_type=bool,
                context=context,
            ),
            key=AUTO_APPLY_FUTURE_SELECTION_KEY,
            default=bool(_local_default(AUTO_APPLY_FUTURE_SELECTION_KEY, False)),
            context=context,
        )
        auto_recalculate_result = _normalize_required_bool(
            _load_value(
                settings_manager,
                key=AUTO_RECALCULATE_RESULT_KEY,
                default=_user_default(AUTO_RECALCULATE_RESULT_KEY, True),
                expected_type=bool,
                context=context,
            ),
            key=AUTO_RECALCULATE_RESULT_KEY,
            default=bool(_user_default(AUTO_RECALCULATE_RESULT_KEY, True)),
            context=context,
        )
        segment_geometry = _normalize_optional_text(
            _load_value(
                settings_manager,
                key=SEGMENT_GEOMETRY_KEY,
                default=_local_default(SEGMENT_GEOMETRY_KEY),
                context=context,
            ),
            key=SEGMENT_GEOMETRY_KEY,
            context=context,
        )
        save_segments_mode = _normalize_optional_text(
            _load_value(
                settings_manager,
                key=SAVE_SEGMENTS_MODE_KEY,
                default=_local_default(SAVE_SEGMENTS_MODE_KEY),
                context=context,
            ),
            key=SAVE_SEGMENTS_MODE_KEY,
            context=context,
        )
        per_segment_color = _normalize_required_bool(
            _load_value(
                settings_manager,
                key=PER_SEGMENT_COLOR_KEY,
                default=_local_default(PER_SEGMENT_COLOR_KEY, False),
                expected_type=bool,
                context=context,
            ),
            key=PER_SEGMENT_COLOR_KEY,
            default=bool(_local_default(PER_SEGMENT_COLOR_KEY, False)),
            context=context,
        )
        control_values = _normalize_mapping(
            _load_value(
                settings_manager,
                key=CONTROL_VALUES_KEY,
                default=_local_default(CONTROL_VALUES_KEY, {}),
                expected_type=dict,
                context=context,
            ),
            key=CONTROL_VALUES_KEY,
            context=context,
        )
        raw_last_mode = _load_value(
            settings_manager,
            key=LAST_MODE_KEY,
            default=_local_default(LAST_MODE_KEY),
            context=context,
        )
        last_mode = _normalize_last_mode(raw_last_mode, context=context)
        if _is_legacy_cursor_pick_last_mode(raw_last_mode) and isinstance(
            last_mode,
            dict,
        ):
            _persist_value(
                settings_manager,
                key=LAST_MODE_KEY,
                value=last_mode,
                context="CVPanel.last_mode.cursor_pick_migration",
            )
        show_llm_debug_panel = _normalize_required_bool(
            _load_value(
                settings_manager,
                key=SHOW_LLM_DEBUG_PANEL_KEY,
                default=_user_default(SHOW_LLM_DEBUG_PANEL_KEY, False),
                expected_type=bool,
                context=context,
            ),
            key=SHOW_LLM_DEBUG_PANEL_KEY,
            default=bool(_user_default(SHOW_LLM_DEBUG_PANEL_KEY, False)),
            context=context,
        )
        return cls(
            apply_to_full_image=apply_to_full_image,
            auto_apply_future_selection=auto_apply_future,
            auto_recalculate_result=auto_recalculate_result,
            auto_compute_cost=_normalize_required_bool(
                _load_value(
                    settings_manager,
                    key=AUTO_COMPUTE_COST_KEY,
                    default=_user_default(AUTO_COMPUTE_COST_KEY, True),
                    expected_type=bool,
                    context=context,
                ),
                key=AUTO_COMPUTE_COST_KEY,
                default=bool(_user_default(AUTO_COMPUTE_COST_KEY, True)),
                context=context,
            ),
            segment_geometry=segment_geometry,
            save_segments_mode=save_segments_mode,
            per_segment_color=per_segment_color,
            control_values=control_values,
            last_mode=last_mode,
            show_llm_debug_panel=show_llm_debug_panel,
        )


def cv_panel_settings_for_panel(panel: Any) -> CVPanelSettingsState:
    return CVPanelSettingsState.load(
        _settings_manager_for_panel(panel),
        context="CVPanelState",
    )


def cv_panel_show_llm_debug_panel_for_panel(panel: Any) -> bool:
    return cv_panel_settings_for_panel(panel).show_llm_debug_panel


def save_cv_panel_apply_to_full_image_for_panel(panel: Any, checked: bool) -> bool:
    from ..pipeline.authoring_scope import active_trial_scope
    if active_trial_scope(panel) is not None:
        return True
    return _persist_value(
        _settings_manager_for_panel(panel),
        key=APPLY_TO_FULL_IMAGE_KEY,
        value=bool(checked),
        context="CVPanel.apply_to_full_image",
    )


def save_cv_panel_auto_apply_future_selection_for_panel(
    panel: Any,
    checked: bool,
) -> bool:
    return _persist_value(
        _settings_manager_for_panel(panel),
        key=AUTO_APPLY_FUTURE_SELECTION_KEY,
        value=bool(checked),
        context="CVPanel.auto_apply_future_selection",
    )


def save_cv_panel_auto_recalculate_result_for_panel(
    panel: Any,
    checked: bool,
) -> bool:
    return _persist_value(
        _settings_manager_for_panel(panel),
        key=AUTO_RECALCULATE_RESULT_KEY,
        value=bool(checked),
        context="CVPanel.auto_recalculate_result",
    )


def save_cv_panel_auto_compute_cost_for_panel(panel: Any, checked: bool) -> bool:
    return _persist_value(
        _settings_manager_for_panel(panel),
        key=AUTO_COMPUTE_COST_KEY,
        value=bool(checked),
        context="CVPanel.auto_compute_cost",
    )


def save_cv_panel_segment_geometry_for_panel(panel: Any, value: Any) -> bool:
    return _persist_value(
        _settings_manager_for_panel(panel),
        key=SEGMENT_GEOMETRY_KEY,
        value=_normalize_optional_text(
            value,
            key=SEGMENT_GEOMETRY_KEY,
            context="CVPanel.segment_geometry",
        ),
        context="CVPanel.segment_geometry",
    )


def save_cv_panel_save_segments_mode_for_panel(panel: Any, value: Any) -> bool:
    return _persist_value(
        _settings_manager_for_panel(panel),
        key=SAVE_SEGMENTS_MODE_KEY,
        value=_normalize_optional_text(
            value,
            key=SAVE_SEGMENTS_MODE_KEY,
            context="CVPanel.save_segments_mode",
        ),
        context="CVPanel.save_segments_mode",
    )


def save_cv_panel_per_segment_color_for_panel(panel: Any, value: Any) -> bool:
    return _persist_value(
        _settings_manager_for_panel(panel),
        key=PER_SEGMENT_COLOR_KEY,
        value=_normalize_required_bool(
            value,
            key=PER_SEGMENT_COLOR_KEY,
            default=bool(_local_default(PER_SEGMENT_COLOR_KEY, False)),
            context="CVPanel.per_segment_color",
        ),
        context="CVPanel.per_segment_color",
    )


def save_cv_panel_control_values_for_panel(
    panel: Any,
    control_values: Mapping[str, Any],
) -> bool:
    from ..pipeline.authoring_scope import active_trial_scope
    if active_trial_scope(panel) is not None:
        return True
    return _persist_value(
        _settings_manager_for_panel(panel),
        key=CONTROL_VALUES_KEY,
        value=_normalize_mapping(
            control_values,
            key=CONTROL_VALUES_KEY,
            context="CVPanel.control_values",
        ),
        context="CVPanel.control_values",
    )


def save_cv_panel_last_mode_for_panel(
    panel: Any,
    state: Mapping[str, Any],
) -> bool:
    from ..pipeline.authoring_scope import active_authoring_scope
    if active_authoring_scope(panel) is not None:
        return True
    normalized = _normalize_last_mode(state, context="CVPanel.last_mode")
    return _persist_value(
        _settings_manager_for_panel(panel),
        key=LAST_MODE_KEY,
        value=normalized,
        context="CVPanel.last_mode",
    )


def save_cv_panel_show_llm_debug_panel_for_panel(
    panel: Any,
    checked: bool,
) -> bool:
    return _persist_value(
        _settings_manager_for_panel(panel),
        key=SHOW_LLM_DEBUG_PANEL_KEY,
        value=bool(checked),
        context="CVPanel.llm_debug_panel",
    )


def confirm_method_replacement_for_panel(panel: Any) -> bool:
    default = _user_default(CONFIRM_METHOD_REPLACEMENT_KEY)
    context = "CVPanel.method_replacement"
    value = _load_value(
        _settings_manager_for_panel(panel),
        key=CONFIRM_METHOD_REPLACEMENT_KEY,
        default=default,
        context=context,
    )
    return _normalize_required_bool(
        value, key=CONFIRM_METHOD_REPLACEMENT_KEY, default=default, context=context,
    )


def save_confirm_method_replacement_for_panel(panel: Any, checked: bool) -> bool:
    return _persist_value(
        _settings_manager_for_panel(panel),
        key=CONFIRM_METHOD_REPLACEMENT_KEY,
        value=bool(checked),
        context="CVPanel.method_replacement",
    )


def load_cv_panel_method_params_for_panel(
    panel: Any,
    mode: str,
) -> dict[str, Any]:
    mode_key = str(mode or "").strip()
    if not mode_key:
        return {}
    from ..pipeline.authoring_scope import active_trial_scope
    scope = active_trial_scope(panel)
    if scope is not None:
        return scope.load_method_params(mode_key)
    return dict(load_cv_panel_method_params_snapshot_for_panel(panel).get(mode_key) or {})


def load_cv_panel_method_params_snapshot_for_panel(panel: Any) -> dict[str, dict[str, Any]]:
    """Read the ordinary persisted parameter map before binding a temporary editor."""
    context = "CVPanel.method_params"
    settings_manager = _settings_manager_for_panel(panel)
    if settings_manager is None:
        _report_missing_backend_once(context)
        return {}
    payload = _normalize_nested_mapping(
        _load_value(
            settings_manager,
            key=METHOD_PARAMS_KEY,
            default=_local_default(METHOD_PARAMS_KEY, {}),
            expected_type=dict,
            context=context,
        ),
        key=METHOD_PARAMS_KEY,
        context=context,
    )
    return deepcopy(payload)


def save_cv_panel_method_params_for_panel(
    panel: Any,
    mode: str,
    params: Mapping[str, Any],
) -> bool:
    mode_key = str(mode or "").strip()
    if not mode_key:
        return False
    from ..pipeline.authoring_scope import active_trial_scope
    scope = active_trial_scope(panel)
    if scope is not None:
        scope.save_method_params(mode_key, dict(params or {}))
        return True
    context = "CVPanel.method_params.save"
    settings_manager = _settings_manager_for_panel(panel)
    if settings_manager is None:
        _report_missing_backend_once(context)
        return False
    payload = _normalize_nested_mapping(
        _load_value(
            settings_manager,
            key=METHOD_PARAMS_KEY,
            default=_local_default(METHOD_PARAMS_KEY, {}),
            expected_type=dict,
            context=context,
        ),
        key=METHOD_PARAMS_KEY,
        context=context,
    )
    payload[mode_key] = dict(params or {})
    return _persist_value(
        settings_manager,
        key=METHOD_PARAMS_KEY,
        value=payload,
        context=context,
    )


def load_cv_panel_step_settings_window_geometry_for_panel(
    panel: Any,
    step_type: str,
) -> dict[str, int] | None:
    step_key = str(step_type or "unknown").strip() or "unknown"
    context = "CVPanel.pipeline.step_settings_window"
    settings_manager = _settings_manager_for_panel(panel)
    if settings_manager is None:
        _report_missing_backend_once(context)
        return None
    payload = _normalize_nested_mapping(
        _load_value(
            settings_manager,
            key=PIPELINE_STEP_SETTINGS_WINDOW_KEY,
            default=_local_default(PIPELINE_STEP_SETTINGS_WINDOW_KEY, {}),
            expected_type=dict,
            context=context,
        ),
        key=PIPELINE_STEP_SETTINGS_WINDOW_KEY,
        context=context,
    )
    return _normalize_step_geometry(
        payload.get(step_key),
        context=f"{context}.{step_key}",
    )


def save_cv_panel_step_settings_window_geometry_for_panel(
    panel: Any,
    step_type: str,
    geometry: Mapping[str, Any],
) -> bool:
    step_key = str(step_type or "unknown").strip() or "unknown"
    context = "CVPanel.pipeline.step_settings_window.save"
    normalized = _normalize_step_geometry(
        geometry,
        context=f"{context}.{step_key}",
    )
    if normalized is None:
        return False
    settings_manager = _settings_manager_for_panel(panel)
    if settings_manager is None:
        _report_missing_backend_once(context)
        return False
    payload = _normalize_nested_mapping(
        _load_value(
            settings_manager,
            key=PIPELINE_STEP_SETTINGS_WINDOW_KEY,
            default=_local_default(PIPELINE_STEP_SETTINGS_WINDOW_KEY, {}),
            expected_type=dict,
            context=context,
        ),
        key=PIPELINE_STEP_SETTINGS_WINDOW_KEY,
        context=context,
    )
    payload[step_key] = normalized
    return _persist_value(
        settings_manager,
        key=PIPELINE_STEP_SETTINGS_WINDOW_KEY,
        value=payload,
        context=context,
    )
