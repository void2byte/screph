"""Typed settings for Selector/CV context synchronization."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from screen_selector.cv.settings_boundary import CVSettingsBoundary
from screen_selector.cv.settings_schema import CV_USER_DEFAULTS
from settings_core.stores import get_nested
from screph_process.messages import QT_TRANSLATE_NOOP, translate


GEOMETRY_COMMIT_POLICY_KEY = "cv.panel.geometry_commit_policy"
STALE_RESULT_POLICY_KEY = "cv.panel.stale_result_policy"

GEOMETRY_COMMIT_POLICIES = ("prompt", "mark_stale", "refresh_current")
STALE_RESULT_POLICIES = ("keep_marked", "clear")

BOUNDARY = CVSettingsBoundary(
    store="CVSelectionContextSettings",
    in_memory_path="<in-memory:screen_selector.cv.selection_context>",
    user_action=QT_TRANSLATE_NOOP(
        "SettingsMessages",
        "Проверьте настройки синхронизации Selector и CV.",
    ),
)


def _default(key: str) -> Any:
    return get_nested(CV_USER_DEFAULTS, key)


@dataclass(frozen=True, slots=True)
class CVSelectionContextSettings:
    geometry_commit_policy: str = str(_default(GEOMETRY_COMMIT_POLICY_KEY))
    stale_result_policy: str = str(_default(STALE_RESULT_POLICY_KEY))

    @classmethod
    def load(cls, settings_manager: object | None) -> "CVSelectionContextSettings":
        if settings_manager is None:
            BOUNDARY.report_missing_backend_once(
                key="cv.selection_context.settings_backend_missing",
                message=translate(
                    "CVMessages",
                    "Не удалось загрузить настройки синхронизации Selector и CV.",
                ),
                fallback_value="provider defaults",
                context="CVSelectionContextSettings.load",
            )
            return cls()
        geometry = BOUNDARY.load_value(
            settings_manager,
            key=GEOMETRY_COMMIT_POLICY_KEY,
            default=_default(GEOMETRY_COMMIT_POLICY_KEY),
            expected_type=str,
            context="CVSelectionContextSettings.load.geometry",
            failure_message=translate(
                "CVMessages",
                "Не удалось загрузить политику изменения геометрии.",
            ),
            report_missing_backend=False,
        )
        stale = BOUNDARY.load_value(
            settings_manager,
            key=STALE_RESULT_POLICY_KEY,
            default=_default(STALE_RESULT_POLICY_KEY),
            expected_type=str,
            context="CVSelectionContextSettings.load.stale",
            failure_message=translate(
                "CVMessages",
                "Не удалось загрузить политику устаревших CV-результатов.",
            ),
            report_missing_backend=False,
        )
        return cls(
            geometry_commit_policy=(
                str(geometry) if str(geometry) in GEOMETRY_COMMIT_POLICIES else "prompt"
            ),
            stale_result_policy=(
                str(stale) if str(stale) in STALE_RESULT_POLICIES else "keep_marked"
            ),
        )

    def persist(self, settings_manager: object) -> None:
        values = {
            GEOMETRY_COMMIT_POLICY_KEY: self.geometry_commit_policy,
            STALE_RESULT_POLICY_KEY: self.stale_result_policy,
        }
        for key, value in values.items():
            if not BOUNDARY.save_value(
                settings_manager,
                key=key,
                value=value,
                context="CVSelectionContextSettings.persist",
                failure_message=translate(
                    "CVMessages",
                    "Не удалось сохранить настройку синхронизации Selector и CV.",
                ),
                backend_declined_message=translate(
                    "CVMessages",
                    "Backend отклонил настройку синхронизации Selector и CV.",
                ),
                fallback_value=value,
            ):
                raise RuntimeError(f"Could not save CV context setting {key!r}")

