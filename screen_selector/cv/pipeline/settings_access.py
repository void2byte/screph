"""Typed settings access for the CV linear pipeline UI/runtime."""

from __future__ import annotations

from collections.abc import Mapping
from copy import deepcopy
from dataclasses import dataclass, field, replace
from typing import Any

from screen_selector.cv.settings_boundary import CVSettingsBoundary
from screen_selector.cv.settings_schema import CV_LOCAL_STATE_DEFAULTS
from settings_core.stores import get_nested
from screph_process.messages import QT_TRANSLATE_NOOP, translate

STORE_NAME = "CVPipelineSettings"
IN_MEMORY_PATH = "<in-memory:screen_selector.cv.pipeline>"
BOUNDARY = CVSettingsBoundary(
    store=STORE_NAME,
    in_memory_path=IN_MEMORY_PATH,
    user_action=(
        QT_TRANSLATE_NOOP(
            "SettingsMessages",
            "Проверьте настройки CV pipeline или выполните явный сброс настроек CV через "
            "окно настроек.",
        )
    ),
)

COLLAPSED_STEPS_KEY = "cv_panel.pipeline.collapsed_steps"


@dataclass(frozen=True)
class CVPipelineSettingsContext:
    """Explicit settings owner for an editor without a live CV panel."""

    settings_manager: Any


def _local_default(key: str) -> Any:
    return deepcopy(get_nested(CV_LOCAL_STATE_DEFAULTS, key))


def _default_collapsed_steps() -> dict[str, bool]:
    return _normalize_collapsed_steps(_local_default(COLLAPSED_STEPS_KEY))


def _normalize_collapsed_steps(value: Any) -> dict[str, bool]:
    if not isinstance(value, Mapping):
        return {}
    collapsed: dict[str, bool] = {}
    for key, is_collapsed in value.items():
        step_id = str(key or "").strip()
        if step_id:
            collapsed[step_id] = bool(is_collapsed)
    return collapsed


def _settings_manager_for_panel(panel: Any) -> Any:
    if isinstance(panel, CVPipelineSettingsContext):
        return panel.settings_manager
    return getattr(getattr(panel, "mw", None), "settings_manager", None)


def _report_missing_backend_once(context: str) -> None:
    BOUNDARY.report_missing_backend_once(
        key="cv_panel.pipeline.settings_backend_missing",
        message=(
            translate(
                "CVMessages",
                "Построение схемы запущено без хранилища настроек. Изменения схемы будут "
                "храниться только в памяти.",
            )
        ),
        fallback_value="in-memory CV pipeline defaults",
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
                "Не удалось загрузить настройку построения схемы. Будет использовано "
                "значение по умолчанию.",
            )
        ),
        report_missing_backend=False,
        dedupe_failures=False,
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
        failure_message=translate("CVMessages", "Не удалось сохранить настройку построения схемы."),
        backend_declined_message=(
            translate("CVMessages", "Хранилище настроек не сохранило настройку построения схемы.")
        ),
        missing_backend_key="cv_panel.pipeline.settings_backend_missing",
        missing_backend_message=(
            translate(
                "CVMessages",
                "Построение схемы запущено без хранилища настроек. Изменения схемы будут "
                "храниться только в памяти.",
            )
        ),
        missing_backend_fallback="in-memory CV pipeline defaults",
        dedupe_failures=False,
    )


@dataclass(frozen=True)
class CVPipelineSettingsViewModel:
    """Typed persisted state for the CV pipeline runtime editor."""

    collapsed_steps: dict[str, bool] = field(default_factory=_default_collapsed_steps)

    @classmethod
    def load(
        cls,
        settings_manager: Any,
        *,
        context: str = "CVPipelineSettingsViewModel",
    ) -> "CVPipelineSettingsViewModel":
        if settings_manager is None:
            _report_missing_backend_once(context)
            return cls()
        collapsed_steps = _load_value(
            settings_manager,
            key=COLLAPSED_STEPS_KEY,
            default=_local_default(COLLAPSED_STEPS_KEY),
            expected_type=dict,
            context=context,
        )
        return cls(
            collapsed_steps=_normalize_collapsed_steps(collapsed_steps),
        )

    def with_collapsed_steps(
        self,
        collapsed_steps: Mapping[str, Any],
    ) -> "CVPipelineSettingsViewModel":
        return replace(
            self,
            collapsed_steps=_normalize_collapsed_steps(collapsed_steps),
        )

    def persist(
        self,
        settings_manager: Any,
        *,
        context: str = "CVPipelineSettingsViewModel",
    ) -> bool:
        return self.persist_collapsed_steps(
            settings_manager,
            context=context,
        )

    def persist_collapsed_steps(
        self,
        settings_manager: Any,
        *,
        context: str = "CVPipelineSettingsViewModel",
    ) -> bool:
        return _persist_value(
            settings_manager,
            key=COLLAPSED_STEPS_KEY,
            value=dict(_normalize_collapsed_steps(self.collapsed_steps)),
            context=context,
        )


def load_pipeline_settings_for_panel(panel: Any) -> CVPipelineSettingsViewModel:
    return CVPipelineSettingsViewModel.load(
        _settings_manager_for_panel(panel),
        context="PipelineEditor",
    )


def save_pipeline_collapsed_steps_for_panel(
    panel: Any,
    collapsed_steps: Mapping[str, Any],
) -> bool:
    settings = CVPipelineSettingsViewModel().with_collapsed_steps(collapsed_steps)
    return settings.persist_collapsed_steps(
        _settings_manager_for_panel(panel),
        context="PipelineEditor",
    )


def load_pipeline_setting_for_panel(
    panel: Any,
    *,
    key: str,
    default: Any,
    expected_type: type | None = None,
    context: str = "CVPipelinePersistence",
) -> Any:
    settings_manager = _settings_manager_for_panel(panel)
    if settings_manager is None:
        _report_missing_backend_once(context)
        return deepcopy(default)
    return _load_value(
        settings_manager,
        key=key,
        default=default,
        expected_type=expected_type,
        context=context,
    )


def save_pipeline_setting_for_panel(
    panel: Any,
    *,
    key: str,
    value: Any,
    context: str = "CVPipelinePersistence",
) -> bool:
    return _persist_value(
        _settings_manager_for_panel(panel),
        key=key,
        value=value,
        context=context,
    )
