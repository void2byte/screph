from __future__ import annotations

import logging
from dataclasses import dataclass, field
from types import SimpleNamespace

from .app_mode import (
    AppMode,
    app_mode_unavailable_reason,
    is_deferred_app_mode,
    is_selectable_app_mode,
    parse_app_mode,
)
from .app_mode_profile import cv_app_mode_profile
from .settings_access import CV_APP_MODE_KEY

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class CVAppModeTransitionResult:
    ok: bool
    status: str
    previous_mode: str
    requested_mode: str
    effective_mode: str
    profile: dict[str, object]
    error: str = ""
    mode_runtime: dict[str, object] = field(default_factory=dict)
    mode_runtime_warnings: tuple[str, ...] = ()

    def as_dict(self) -> dict[str, object]:
        return {
            "ok": self.ok,
            "status": self.status,
            "previous_mode": self.previous_mode,
            "requested_mode": self.requested_mode,
            "effective_mode": self.effective_mode,
            "profile": dict(self.profile),
            "error": self.error,
            "mode_runtime": dict(self.mode_runtime),
            "mode_runtime_warnings": list(self.mode_runtime_warnings),
        }


class CVAppModeTransitionService:
    """Typed application boundary for changing the CV app mode.

    This service changes only ``cv.app_mode``. It intentionally does not sync
    selector mode, promote industrial workflow readiness, or hide runtime
    blockers behind an automatic fallback. A whole-program coordinator may
    defer the cross-mode snapshot until it has also changed Selector; that
    coordinator then owns the final runtime check, including after rollback.
    """

    def __init__(
        self,
        settings_manager,
        *,
        owner: object | None = None,
        defer_mode_runtime: bool = False,
    ) -> None:
        self.settings_manager = settings_manager
        self.owner = owner
        self._defer_mode_runtime = defer_mode_runtime
        self.current_mode, startup_error = self._load_current_mode()
        self.last_result = self._result(
            ok=not startup_error,
            status="ready" if not startup_error else "blocked",
            previous=self.current_mode,
            requested=self.current_mode.value,
            error=startup_error,
        )

    def transition(self, requested_mode: object) -> CVAppModeTransitionResult:
        previous, current_error = self._load_current_mode()
        self.current_mode = previous
        requested_text = str(
            getattr(requested_mode, "value", requested_mode) or ""
        ).strip()
        try:
            requested = parse_app_mode(requested_mode)
        except ValueError:
            logger.exception(
                "CVAppModeTransitionService: invalid CV app mode requested: %r",
                requested_mode,
            )
            return self._publish(
                self._result(
                    ok=False,
                    status="rejected",
                    previous=previous,
                    requested=requested_text,
                    error="cv_app_mode_invalid",
                )
            )

        if not is_selectable_app_mode(requested):
            reason = app_mode_unavailable_reason(requested) or "mode_not_selectable"
            error = (
                "cv_app_mode_deferred"
                if is_deferred_app_mode(requested)
                else "cv_app_mode_not_selectable"
            )
            logger.error(
                "CVAppModeTransitionService: non-selectable CV app mode "
                "rejected: %s reason=%s",
                requested.value,
                reason,
            )
            return self._publish(
                self._result(
                    ok=False,
                    status="rejected",
                    previous=previous,
                    requested=requested.value,
                    error=error,
                )
            )

        if current_error:
            if requested is AppMode.GENERAL:
                logger.warning(
                    "CVAppModeTransitionService: explicit General reset is "
                    "recovering blocked startup state error=%s",
                    current_error,
                )
            else:
                logger.error(
                    "CVAppModeTransitionService: current CV app mode is invalid; "
                    "refusing transition requested=%s error=%s",
                    requested.value,
                    current_error,
                )
                return self._publish(
                    self._result(
                        ok=False,
                        status="blocked",
                        previous=previous,
                        requested=requested.value,
                        error=current_error,
                    )
                )

        if requested == previous:
            return self._publish(
                self._result(
                    ok=True,
                    status="unchanged",
                    previous=previous,
                    requested=requested.value,
                )
            )

        if self.settings_manager is None:
            logger.error(
                "CVAppModeTransitionService: settings backend missing; "
                "requested=%s",
                requested.value,
            )
            return self._publish(
                self._result(
                    ok=False,
                    status="failed",
                    previous=previous,
                    requested=requested.value,
                    error="cv_app_mode_settings_backend_missing",
                )
            )

        try:
            saved = self.settings_manager.set_setting(
                CV_APP_MODE_KEY,
                requested.value,
            )
            if saved is False:
                logger.error(
                    "CVAppModeTransitionService: settings backend rejected "
                    "CV app mode write requested=%s",
                    requested.value,
                )
                return self._publish(
                    self._result(
                        ok=False,
                        status="failed",
                        previous=previous,
                        requested=requested.value,
                        error="cv_app_mode_persist_failed",
                    )
                )
            self.current_mode = requested
        except Exception as exc:
            logger.exception(
                "CVAppModeTransitionService: CV app mode transition failed."
            )
            return self._publish(
                self._result(
                    ok=False,
                    status="failed",
                    previous=previous,
                    requested=requested.value,
                    error=f"cv_app_mode_apply_failed:{exc}",
                )
            )

        return self._publish(
            self._result(
                ok=True,
                status="applied",
                previous=previous,
                requested=requested.value,
            )
        )

    def publish_current_state(self) -> CVAppModeTransitionResult:
        return self._publish(self.last_result)

    def _load_current_mode(self) -> tuple[AppMode, str]:
        if self.settings_manager is None:
            logger.error(
                "CVAppModeTransitionService: settings backend missing at startup."
            )
            return AppMode.GENERAL, "cv_app_mode_settings_backend_missing"
        try:
            raw_mode = self.settings_manager.get_setting(
                CV_APP_MODE_KEY,
                AppMode.GENERAL.value,
                expected_type=str,
            )
            mode = parse_app_mode(raw_mode)
        except Exception as exc:
            logger.exception(
                "CVAppModeTransitionService: CV app mode startup resolution "
                "failed closed."
            )
            return AppMode.GENERAL, f"cv_app_mode_startup_invalid:{exc}"
        if not is_selectable_app_mode(mode):
            reason = app_mode_unavailable_reason(mode) or "mode_not_selectable"
            logger.error(
                "CVAppModeTransitionService: non-selectable CV app mode "
                "loaded fail-closed: %s reason=%s",
                mode.value,
                reason,
            )
            error = (
                "cv_app_mode_deferred"
                if is_deferred_app_mode(mode)
                else "cv_app_mode_not_selectable"
            )
            return mode, error
        return mode, ""

    def _result(
        self,
        *,
        ok: bool,
        status: str,
        previous: AppMode,
        requested: str,
        error: str = "",
    ) -> CVAppModeTransitionResult:
        effective = self.current_mode
        effective_value = (
            ""
            if (
                not is_selectable_app_mode(effective)
                or (status == "blocked" and bool(error))
            )
            else effective.value
        )
        mode_runtime, mode_runtime_warnings = (
            ({}, ()) if self._defer_mode_runtime else self._mode_runtime_snapshot()
        )
        return CVAppModeTransitionResult(
            ok=ok,
            status=status,
            previous_mode=previous.value,
            requested_mode=requested,
            effective_mode=effective_value,
            profile=cv_app_mode_profile(effective).to_dict(),
            error=error,
            mode_runtime=mode_runtime,
            mode_runtime_warnings=mode_runtime_warnings,
        )

    def _mode_runtime_snapshot(self) -> tuple[dict[str, object], tuple[str, ...]]:
        warnings: list[str] = []
        try:
            from .mode_runtime import build_mode_runtime_snapshot

            runtime_owner = SimpleNamespace(
                settings_manager=self.settings_manager,
                mode_transition_service=getattr(
                    self.owner,
                    "mode_transition_service",
                    None,
                ),
                main_window=self.owner,
            )
            snapshot = build_mode_runtime_snapshot(
                runtime_owner,
                warnings=warnings,
                context="CVAppModeTransitionService.result",
            )
            return snapshot, tuple(warnings)
        except Exception:
            logger.exception(
                "CVAppModeTransitionService: mode runtime snapshot failed."
            )
            return {}, ("cv.app_mode_runtime.snapshot_failed",)

    def _publish(
        self,
        result: CVAppModeTransitionResult,
    ) -> CVAppModeTransitionResult:
        self.last_result = result
        return result


def transition_cv_app_mode(
    settings_manager,
    requested_mode: object,
    *,
    owner: object | None = None,
) -> CVAppModeTransitionResult:
    service = CVAppModeTransitionService(settings_manager, owner=owner)
    return service.transition(requested_mode)
