"""Typed access to frame-bound capture lifecycle settings."""

from __future__ import annotations

from dataclasses import dataclass

from settings_core.access_boundary import SettingsAccessBoundary
from screph_process.messages import QT_TRANSLATE_NOOP, translate


FRAME_BOUND_GEOMETRY_CHANGE_POLICY_KEY = (
    "capture.frame_bound.geometry_change_policy"
)
FRAME_BOUND_GEOMETRY_CHANGE_POLICIES = ("stop", "restart")

BOUNDARY = SettingsAccessBoundary(
    owner="screen_selector.capture",
    store="FrameBoundCaptureSettings",
    in_memory_path="<in-memory:screen_selector.capture.frame_bound>",
    user_action=QT_TRANSLATE_NOOP("SettingsMessages", "Проверьте настройки захвата серий из рамок."),
)


@dataclass(frozen=True, slots=True)
class FrameBoundGeometrySettings:
    geometry_change_policy: str = "stop"

    @classmethod
    def load(cls, settings_manager: object | None) -> "FrameBoundGeometrySettings":
        if settings_manager is None:
            BOUNDARY.report_missing_backend_once(
                key="capture.frame_bound.settings_backend_missing",
                message=translate(
                    "CaptureMessages",
                    "Не удалось загрузить настройки frame-bound capture.",
                ),
                fallback_value="stop",
                context="FrameBoundGeometrySettings.load",
            )
            return cls()
        value = BOUNDARY.load_value(
            settings_manager,
            key=FRAME_BOUND_GEOMETRY_CHANGE_POLICY_KEY,
            default="stop",
            expected_type=str,
            context="FrameBoundGeometrySettings.load",
            failure_message=translate(
                "CaptureMessages",
                "Не удалось загрузить политику изменения рамки записи.",
            ),
            report_missing_backend=False,
        )
        normalized = str(value or "")
        if normalized not in FRAME_BOUND_GEOMETRY_CHANGE_POLICIES:
            normalized = "stop"
        return cls(geometry_change_policy=normalized)

    def persist(self, settings_manager: object) -> None:
        if not BOUNDARY.save_value(
            settings_manager,
            key=FRAME_BOUND_GEOMETRY_CHANGE_POLICY_KEY,
            value=self.geometry_change_policy,
            context="FrameBoundGeometrySettings.persist",
            failure_message=translate(
                "CaptureMessages",
                "Не удалось сохранить политику изменения рамки записи.",
            ),
            backend_declined_message=translate(
                "CaptureMessages",
                "Backend отклонил политику изменения рамки записи.",
            ),
            fallback_value=self.geometry_change_policy,
        ):
            raise RuntimeError("Could not save frame-bound geometry change policy")
