from __future__ import annotations

import logging
from dataclasses import dataclass, field, replace
from types import SimpleNamespace

from screen_selector.cv.app_mode_transition_service import (
    CVAppModeTransitionResult,
    CVAppModeTransitionService,
)
from screen_selector.cv.mode_runtime import build_mode_runtime_snapshot
from screen_selector.program_mode import (
    ProgramModeProfile,
    parse_program_mode,
    program_mode_profile,
)
from screen_selector.program_mode_runtime import build_program_mode_runtime_snapshot
from screen_selector.selector.application.mode_transition_service import (
    ModeTransitionResult,
)

logger = logging.getLogger(__name__)
from screen_selector.program_submode import (
    parse_program_submode, saved_contexts, restore_contexts,
    program_submode_from_settings, persist_program_submode,
)

PROGRAM_MODE_TRANSITION_SCHEMA = "program-mode-transition.v6"


@dataclass(frozen=True)
class ProgramModeTransitionResult:
    ok: bool
    status: str
    requested_mode: str
    effective_mode: str
    error: str = ""
    mode_profile: dict[str, object] = field(default_factory=dict)
    cv_result: dict[str, object] = field(default_factory=dict)
    selector_result: dict[str, object] = field(default_factory=dict)
    rollback_result: dict[str, object] = field(default_factory=dict)
    mode_runtime: dict[str, object] = field(default_factory=dict)
    program_runtime: dict[str, object] = field(default_factory=dict)
    mode_runtime_warnings: tuple[str, ...] = ()
    projection_revision: int = 0
    requested_submode: str = "default"
    effective_submode: str = "default"

    def as_dict(self) -> dict[str, object]:
        return {
            "schema_version": PROGRAM_MODE_TRANSITION_SCHEMA,
            "ok": self.ok,
            "status": self.status,
            "requested_mode": self.requested_mode,
            "effective_mode": self.effective_mode,
            "error": self.error,
            "mode_profile": dict(self.mode_profile),
            "cv_result": dict(self.cv_result),
            "selector_result": dict(self.selector_result),
            "rollback_result": dict(self.rollback_result),
            "mode_runtime": dict(self.mode_runtime),
            "program_runtime": dict(self.program_runtime),
            "mode_runtime_warnings": list(self.mode_runtime_warnings),
            "projection_revision": self.projection_revision,
            "requested_submode": self.requested_submode,
            "effective_submode": self.effective_submode,
        }


class ProgramModeTransitionService:
    """Explicit coordinator for changing both CV and selector app modes.

    The coordinator is intentionally not a hidden sync path. Callers opt in to
    a whole-program mode transition and still receive ``mode_runtime.ready`` and
    blockers when the requested mode is only a foundation.
    """

    def __init__(
        self,
        *,
        owner: object | None,
        settings_manager,
        selector_transition_service: object | None = None,
        workspace_projection: object | None = None,
    ) -> None:
        self.owner = owner
        self.settings_manager = settings_manager
        self.workspace_projection = workspace_projection
        self.projection_revision = 0
        self.projection_error = ""
        self._transition_active = False
        self.selector_transition_service = (
            selector_transition_service
            or getattr(owner, "mode_transition_service", None)
        )
        self.last_result = self._current_state_result()

    def transition(self, requested_mode: object, *, submode: object = None) -> ProgramModeTransitionResult:
        if self._transition_active:
            return self._result(
                ok=False, status="busy", requested_mode=str(requested_mode),
                effective_mode="", error="program_mode_transition_in_progress",
            )
        previous_submode = saved_contexts(self.settings_manager)
        previous_revision = self.projection_revision
        self._previous_submode_setting = previous_submode
        self._transition_active = True
        try:
            result = self._transition(requested_mode, submode=submode)
            if not result.ok:
                result = self._restore_submode(previous_submode, previous_revision, result)
            return self._publish(result)
        except Exception:
            self._restore_submode(previous_submode, previous_revision, None)
            raise
        finally:
            self._transition_active = False

    def _restore_submode(self, previous, revision, result):
        current = saved_contexts(self.settings_manager)
        if current == previous:
            return result
        try:
            restore_contexts(self.settings_manager, previous)
            if self.workspace_projection is not None:
                mode = self._current_selector_mode_value()
                self.workspace_projection.refresh(mode, revision)
            self.projection_revision = revision
        except Exception as exc:
            self.projection_error = f"program_submode_rollback_failed:{exc}"
            if result is not None:
                return replace(result, ok=False, status="partial_failed", error=self.projection_error)
        return result

    def _transition(self, requested_mode: object, *, submode: object = None) -> ProgramModeTransitionResult:
        requested_text = str(
            getattr(requested_mode, "value", requested_mode) or ""
        ).strip()
        try:
            program_mode = parse_program_mode(requested_mode)
            profile = program_mode_profile(program_mode)
            requested_submode = (program_submode_from_settings(self.settings_manager, program_mode)
                                 if submode is None else parse_program_submode(program_mode, submode))
        except ValueError:
            logger.exception(
                "ProgramModeTransitionService: invalid program mode requested: %r",
                requested_mode,
            )
            return self._publish(
                self._result(
                    ok=False,
                    status="rejected",
                    requested_mode=requested_text,
                    effective_mode="",
                    error="program_mode_invalid",
                )
            )

        if not profile.selectable:
            logger.error(
                "ProgramModeTransitionService: unavailable program mode "
                "rejected requested=%s reason=%s",
                requested_text,
                profile.availability_reason,
            )
            return self._publish(
                self._result(
                    ok=False,
                    status="rejected",
                    requested_mode=program_mode.value,
                    effective_mode="",
                    error="program_mode_deferred",
                    mode_profile=profile,
                )
            )

        selector_service = self.selector_transition_service
        selector_transition = getattr(selector_service, "transition", None)
        if not callable(selector_transition):
            logger.error(
                "ProgramModeTransitionService: selector transition service missing."
            )
            return self._publish(
                self._result(
                    ok=False,
                    status="failed",
                    requested_mode=program_mode.value,
                    effective_mode="",
                    error="selector_mode_transition_service_missing",
                    mode_profile=profile,
                )
            )

        projection = self.workspace_projection
        if projection is not None:
            try:
                blocker = projection.preflight(profile.mode)
            except Exception as exc:
                logger.exception("Program mode projection preflight failed")
                return self._publish(self._result(
                    ok=False, status="failed", requested_mode=program_mode.value,
                    effective_mode="", error=f"program_mode_preflight_failed:{exc}",
                    mode_profile=profile,
                ))
            if blocker:
                return self._publish(self._result(
                    ok=False, status="busy", requested_mode=program_mode.value,
                    effective_mode="", error=str(blocker), mode_profile=profile,
                ))
        # Also cover narrow callers that deliberately omit GUI composition.
        preflight = getattr(selector_service, "program_mode_transition_blocker", None)
        try:
            blocker = preflight() if callable(preflight) else None
        except Exception as exc:
            return self._publish(self._result(
                ok=False, status="failed", requested_mode=program_mode.value,
                effective_mode="", error=f"program_mode_preflight_failed:{exc}",
                mode_profile=profile,
            ))
        if blocker:
            return self._publish(self._result(
                ok=False, status="busy", requested_mode=program_mode.value,
                effective_mode="", error=str(blocker), mode_profile=profile,
            ))

        previous_cv_mode = self._current_cv_mode_value()
        previous_selector_mode = self._current_selector_mode_value()
        previous_submode = saved_contexts(self.settings_manager).get(program_mode.value, "default")
        try:
            if previous_submode != requested_submode:
                persist_program_submode(self.settings_manager, program_mode, requested_submode)
        except (ValueError, RuntimeError) as exc:
            return self._publish(self._result(
                ok=False, status="failed", requested_mode=program_mode.value,
                effective_mode="", error=str(exc), mode_profile=profile,
            ))
        cv_result = self._transition_cv_mode(profile.cv_mode)
        if not cv_result.ok:
            rollback_result = {}
            status = "failed"
            if (self._current_cv_mode_value() != previous_cv_mode
                    or self._current_selector_mode_value() != previous_selector_mode):
                rollback_result = self._rollback_program_modes(
                    previous_cv_mode=previous_cv_mode,
                    previous_selector_mode=previous_selector_mode,
                )
                status = "failed_rolled_back" if rollback_result.get("ok") else "partial_failed"
            return self._publish(
                self._result(
                    ok=False,
                    status=status,
                    requested_mode=program_mode.value,
                    effective_mode=cv_result.effective_mode,
                    error=cv_result.error or "cv_app_mode_transition_failed",
                    cv_result=cv_result.as_dict(),
                    rollback_result=rollback_result,
                    mode_profile=profile,
                )
            )

        selector_result = self._transition_selector_mode(profile.selector_mode)
        if not getattr(selector_result, "ok", False):
            rollback_result = self._rollback_program_modes(
                previous_cv_mode=previous_cv_mode,
                previous_selector_mode=previous_selector_mode,
            )
            rollback_ok = bool(rollback_result.get("ok"))
            status = "failed_rolled_back" if rollback_ok else "partial_failed"
            error = str(
                getattr(selector_result, "error", "")
                or "selector_mode_transition_failed"
            )
            return self._publish(
                self._result(
                    ok=False,
                    status=status,
                    requested_mode=program_mode.value,
                    effective_mode=self._effective_mode_from_runtime({}),
                    error=error,
                    cv_result=cv_result.as_dict(),
                    selector_result=_transition_result_dict(selector_result),
                    rollback_result=rollback_result,
                    mode_profile=profile,
                )
            )

        mode_runtime, program_runtime, warnings = self._runtime_snapshots()
        effective_mode = self._effective_mode_from_runtime(
            mode_runtime,
            program_runtime,
        )
        runtime_error = _program_transition_runtime_error(
            requested_mode=program_mode.value,
            effective_mode=effective_mode,
            program_runtime=program_runtime,
            mode_runtime=mode_runtime,
            warnings=warnings,
        )
        if runtime_error:
            rollback_result = self._rollback_program_modes(
                previous_cv_mode=previous_cv_mode,
                previous_selector_mode=previous_selector_mode,
            )
            rollback_ok = bool(rollback_result.get("ok"))
            logger.error(
                "ProgramModeTransitionService: runtime post-check failed "
                "requested=%s effective=%s error=%s rollback_ok=%s",
                program_mode.value,
                effective_mode,
                runtime_error,
                rollback_ok,
            )
            return self._publish(
                self._result(
                    ok=False,
                    status=(
                        "runtime_failed_rolled_back"
                        if rollback_ok
                        else "runtime_partial_failed"
                    ),
                    requested_mode=program_mode.value,
                    effective_mode="",
                    error=runtime_error,
                    cv_result=cv_result.as_dict(),
                    selector_result=_transition_result_dict(selector_result),
                    rollback_result=rollback_result,
                    mode_profile=profile,
                )
            )
        previous_revision = self.projection_revision
        next_revision = previous_revision + 1
        self.projection_error = ""
        if projection is not None:
            try:
                projection.refresh(program_mode.value, next_revision)
            except Exception as exc:
                logger.exception("Program mode projection refresh failed")
                rollback_result = self._rollback_projection(
                    previous_cv_mode, previous_selector_mode, previous_revision,
                )
                return self._publish(self._result(
                    ok=False,
                    status="failed_rolled_back" if rollback_result.get("ok") else "partial_failed",
                    requested_mode=program_mode.value, effective_mode="",
                    error=f"program_mode_workspace_refresh_failed:{exc}",
                    cv_result=cv_result.as_dict(),
                    rollback_result=rollback_result,
                    selector_result=_transition_result_dict(selector_result),
                    mode_profile=profile,
                ))
        self.projection_revision = next_revision
        mode_runtime, program_runtime, warnings = self._runtime_snapshots()
        effective_mode = self._effective_mode_from_runtime(mode_runtime, program_runtime)
        runtime_error = _program_transition_runtime_error(
            requested_mode=program_mode.value, effective_mode=effective_mode,
            program_runtime=program_runtime, mode_runtime=mode_runtime,
            warnings=warnings,
        )
        if runtime_error:
            rollback_result = self._rollback_projection(
                previous_cv_mode, previous_selector_mode, previous_revision,
            )
            return self._publish(self._result(
                ok=False,
                status="runtime_failed_rolled_back" if rollback_result.get("ok") else "runtime_partial_failed",
                requested_mode=program_mode.value, effective_mode="", error=runtime_error,
                cv_result=cv_result.as_dict(), selector_result=_transition_result_dict(selector_result),
                rollback_result=rollback_result, mode_profile=profile,
            ))
        return self._publish(
            ProgramModeTransitionResult(
                ok=True,
                status=(
                    "unchanged"
                    if cv_result.status == "unchanged"
                    and getattr(selector_result, "status", "") == "unchanged"
                    and previous_submode == requested_submode
                    else "applied"
                ),
                requested_mode=program_mode.value,
                effective_mode=effective_mode,
                mode_profile=profile.to_dict(),
                cv_result=cv_result.as_dict(),
                selector_result=_transition_result_dict(selector_result),
                mode_runtime=mode_runtime,
                program_runtime=program_runtime,
                mode_runtime_warnings=warnings,
                projection_revision=self.projection_revision,
                requested_submode=requested_submode,
                effective_submode=requested_submode,
            )
        )

    def publish_current_state(self) -> ProgramModeTransitionResult:
        """Rebuild and publish the current whole-program runtime snapshot."""
        return self._publish(self._current_state_result())

    def _cv_service(self) -> CVAppModeTransitionService:
        return CVAppModeTransitionService(
            self.settings_manager,
            owner=self._runtime_owner(),
            # CV is only one stage here. The coordinator checks both modes after
            # Selector completes (or rollback finishes), not between writes.
            defer_mode_runtime=True,
        )

    def _current_cv_mode_value(self) -> str:
        service = self._cv_service()
        return service.last_result.effective_mode

    def _transition_cv_mode(self, requested: object) -> CVAppModeTransitionResult:
        try:
            return self._cv_service().transition(requested)
        except Exception as exc:
            logger.exception("CV mode stage raised")
            return CVAppModeTransitionResult(
                ok=False, status="failed", previous_mode="",
                requested_mode=str(getattr(requested, "value", requested)),
                effective_mode="", profile={}, error=f"cv_mode_stage_failed:{exc}",
            )

    def _transition_selector_mode(self, requested: object) -> object:
        try:
            return self.selector_transition_service.transition(requested)
        except Exception as exc:
            logger.exception("Selector mode stage raised")
            return SimpleNamespace(
                ok=False, status="failed", requested_mode=str(getattr(requested, "value", requested)),
                effective_mode=self._current_selector_mode_value(),
                error=f"selector_mode_stage_failed:{exc}",
            )

    def _current_selector_mode_value(self) -> str:
        service = self.selector_transition_service
        current_mode = getattr(service, "current_mode", None)
        if current_mode is not None:
            return str(getattr(current_mode, "value", current_mode) or "").strip()
        last_result = getattr(service, "last_result", None)
        return str(getattr(last_result, "effective_mode", "") or "").strip()

    def _rollback_projection(
        self, previous_cv_mode: str, previous_selector_mode: str, previous_revision: int,
    ) -> dict[str, object]:
        self.projection_revision = previous_revision
        result = self._rollback_program_modes(
            previous_cv_mode=previous_cv_mode, previous_selector_mode=previous_selector_mode,
        )
        if result.get("ok") and self.workspace_projection is not None:
            try:
                self.workspace_projection.refresh(previous_cv_mode, previous_revision)
            except Exception as exc:
                logger.exception("Program mode projection rollback failed")
                result.update(ok=False, error=f"projection_rollback_failed:{exc}")
        if not result.get("ok"):
            self.projection_error = str(result.get("error") or "projection_rollback_failed")
        return result

    def _rollback_program_modes(
        self,
        *,
        previous_cv_mode: str,
        previous_selector_mode: str,
    ) -> dict[str, object]:
        submode_error = ""
        try:
            current = saved_contexts(self.settings_manager)
            if current != self._previous_submode_setting:
                restore_contexts(self.settings_manager, self._previous_submode_setting)
        except Exception as exc:
            submode_error = f"program_submode_rollback_failed:{exc}"
        cv_result = self._rollback_cv_mode(previous_cv_mode)
        selector_result = self._rollback_selector_mode(previous_selector_mode)
        selector_ok = bool(selector_result.get("ok"))
        cv_ok = bool(cv_result.get("ok"))
        cv_effective = str(cv_result.get("effective_mode") or "").strip()
        selector_effective = str(
            selector_result.get("effective_mode") or ""
        ).strip()
        effective_mode = (
            cv_effective
            if cv_effective and cv_effective == selector_effective
            else ""
        )
        rollback_result = {
            "ok": selector_ok and cv_ok and not submode_error,
            "status": (
                "rolled_back" if selector_ok and cv_ok else "partial_failed"
            ),
            "effective_mode": effective_mode,
            "cv_effective_mode": cv_effective,
            "selector_effective_mode": selector_effective,
            "cv_result": cv_result,
            "selector_result": selector_result,
        }
        if rollback_result["ok"]:
            return rollback_result
        rollback_result["error"] = submode_error or _rollback_error(
            cv_result=cv_result,
            selector_result=selector_result,
        )
        self.projection_error = str(rollback_result["error"])
        logger.error(
            "ProgramModeTransitionService: program mode rollback incomplete "
            "previous_cv=%s previous_selector=%s cv_ok=%s selector_ok=%s "
            "error=%s",
            previous_cv_mode,
            previous_selector_mode,
            cv_ok,
            selector_ok,
            rollback_result["error"],
        )
        return rollback_result

    def _rollback_selector_mode(self, previous_selector_mode: str) -> dict[str, object]:
        if not previous_selector_mode:
            return {
                "ok": False,
                "status": "skipped",
                "error": "previous_selector_mode_missing",
            }
        transition = getattr(self.selector_transition_service, "transition", None)
        if not callable(transition):
            return {
                "ok": False,
                "status": "skipped",
                "error": "selector_mode_transition_service_missing",
            }
        result = self._transition_selector_mode(previous_selector_mode)
        result_dict = _transition_result_dict(result)
        if not result_dict.get("ok"):
            logger.error(
                "ProgramModeTransitionService: selector mode rollback failed "
                "previous=%s error=%s",
                previous_selector_mode,
                result_dict.get("error", ""),
            )
        return result_dict

    def _rollback_cv_mode(self, previous_cv_mode: str) -> dict[str, object]:
        if not previous_cv_mode:
            return {
                "ok": False,
                "status": "skipped",
                "error": "previous_cv_mode_missing",
            }
        result = self._transition_cv_mode(previous_cv_mode)
        if not result.ok:
            logger.error(
                "ProgramModeTransitionService: CV app mode rollback failed "
                "previous=%s error=%s",
                previous_cv_mode,
                result.error,
            )
        return result.as_dict()

    def _current_state_result(self) -> ProgramModeTransitionResult:
        mode_runtime, program_runtime, warnings = self._runtime_snapshots()
        effective_mode = self._effective_mode_from_runtime(
            mode_runtime,
            program_runtime,
        )
        error = ""
        ok = True
        if self.projection_error:
            ok = False
            error = self.projection_error
        elif not effective_mode:
            ok = False
            error = (
                _runtime_snapshot_warning_error(warnings)
                or _primary_program_runtime_blocker(program_runtime)
                or "program_mode_unresolved"
            )
        return ProgramModeTransitionResult(
            ok=ok,
            status="ready" if ok else "blocked",
            requested_mode=effective_mode,
            effective_mode=effective_mode,
            error=error,
            mode_profile=self._profile_from_effective_mode(effective_mode),
            mode_runtime=mode_runtime,
            program_runtime=program_runtime,
            mode_runtime_warnings=warnings,
            projection_revision=self.projection_revision,
        )

    def _result(
        self,
        *,
        ok: bool,
        status: str,
        requested_mode: str,
        effective_mode: str,
        error: str = "",
        cv_result: dict[str, object] | None = None,
        selector_result: dict[str, object] | None = None,
        rollback_result: dict[str, object] | None = None,
        mode_profile: ProgramModeProfile | None = None,
    ) -> ProgramModeTransitionResult:
        mode_runtime, program_runtime, warnings = self._runtime_snapshots()
        resolved_effective_mode = (
            effective_mode
            or self._effective_mode_from_runtime(mode_runtime, program_runtime)
        )
        return ProgramModeTransitionResult(
            ok=ok,
            status=status,
            requested_mode=requested_mode,
            effective_mode=resolved_effective_mode,
            error=error,
            mode_profile=(
                mode_profile.to_dict()
                if mode_profile is not None
                else self._profile_from_effective_mode(resolved_effective_mode)
            ),
            cv_result=dict(cv_result or {}),
            selector_result=dict(selector_result or {}),
            rollback_result=dict(rollback_result or {}),
            mode_runtime=mode_runtime,
            program_runtime=program_runtime,
            mode_runtime_warnings=warnings,
            projection_revision=self.projection_revision,
        )

    def _runtime_owner(self) -> object:
        return SimpleNamespace(
            settings_manager=self.settings_manager,
            mode_transition_service=self.selector_transition_service,
            main_window=self.owner,
            program_mode_transition_service=self,
        )

    def _runtime_snapshots(
        self,
    ) -> tuple[dict[str, object], dict[str, object], tuple[str, ...]]:
        warnings: list[str] = []
        try:
            mode_runtime = build_mode_runtime_snapshot(
                self._runtime_owner(),
                warnings=warnings,
                context="ProgramModeTransitionService.result",
            )
            program_runtime = build_program_mode_runtime_snapshot(
                self._runtime_owner(),
                mode_runtime=mode_runtime,
                warnings=warnings,
                context="ProgramModeTransitionService.result",
            )
            return mode_runtime, program_runtime, tuple(warnings)
        except Exception:
            logger.exception(
                "ProgramModeTransitionService: runtime snapshots failed."
            )
            return {}, {}, ("program.runtime.snapshot_failed",)

    def _effective_mode_from_runtime(
        self,
        mode_runtime: dict[str, object],
        program_runtime: dict[str, object] | None = None,
    ) -> str:
        program_mode = str(
            (program_runtime or {}).get("program_mode") or ""
        ).strip()
        if program_mode:
            return program_mode
        cv_mode = str(mode_runtime.get("cv_mode") or "").strip()
        selector_mode = str(mode_runtime.get("selector_mode") or "").strip()
        if cv_mode and cv_mode == selector_mode:
            return cv_mode
        return ""

    def _profile_from_effective_mode(self, effective_mode: str) -> dict[str, object]:
        if not effective_mode:
            return {}
        try:
            return program_mode_profile(effective_mode).to_dict()
        except ValueError:
            logger.exception(
                "ProgramModeTransitionService: effective program mode profile "
                "resolution failed mode=%r.",
                effective_mode,
            )
            return {}

    def _publish(
        self,
        result: ProgramModeTransitionResult,
    ) -> ProgramModeTransitionResult:
        try:
            effective_submode = program_submode_from_settings(self.settings_manager, result.effective_mode) if result.effective_mode else ""
            result = replace(result, effective_submode=effective_submode,
                             mode_profile=({**result.mode_profile, "submode": effective_submode}
                                           if result.mode_profile else {}))
        except (ValueError, RuntimeError) as exc:
            result = replace(result, ok=False, error=f"program_submode_invalid:{exc}", effective_submode="")
        self.last_result = result
        if self.projection_error and self.workspace_projection is not None:
            try:
                self.workspace_projection.refresh_action_admission()
            except Exception:
                # The persistent latch still blocks owner commands even if a
                # failed/deleted view cannot present its final disabled state.
                logger.exception("Program mode failure admission refresh failed")
        return result


def _transition_result_dict(result: object) -> dict[str, object]:
    as_dict = getattr(result, "as_dict", None)
    if callable(as_dict):
        return dict(as_dict())
    if isinstance(result, (ModeTransitionResult, CVAppModeTransitionResult)):
        return result.as_dict()
    payload: dict[str, object] = {}
    for attr in (
        "ok",
        "status",
        "previous_mode",
        "requested_mode",
        "effective_mode",
        "error",
    ):
        if hasattr(result, attr):
            payload[attr] = getattr(result, attr)
    return payload


def _rollback_error(
    *,
    cv_result: dict[str, object],
    selector_result: dict[str, object],
) -> str:
    errors: list[str] = []
    if not bool(selector_result.get("ok")):
        errors.append(
            "selector:"
            + str(selector_result.get("error") or "selector_rollback_failed")
        )
    if not bool(cv_result.get("ok")):
        errors.append(
            "cv:" + str(cv_result.get("error") or "cv_rollback_failed")
        )
    return ";".join(errors) or "program_mode_rollback_failed"


def _primary_program_runtime_blocker(program_runtime: dict[str, object]) -> str:
    raw_reasons = program_runtime.get("blocking_reasons")
    if not isinstance(raw_reasons, (list, tuple)):
        return ""
    for item in raw_reasons:
        if isinstance(item, dict):
            code = str(item.get("code") or "").strip()
            if code:
                return code
    return ""


def _primary_mode_runtime_blocker(mode_runtime: dict[str, object]) -> str:
    raw_reasons = mode_runtime.get("blocking_reasons")
    if not isinstance(raw_reasons, (list, tuple)):
        return ""
    for item in raw_reasons:
        if isinstance(item, dict):
            code = str(item.get("code") or "").strip()
            if code:
                return code
    return ""


def _program_transition_runtime_error(
    *,
    requested_mode: str,
    effective_mode: str,
    program_runtime: dict[str, object],
    mode_runtime: dict[str, object],
    warnings: tuple[str, ...] = (),
) -> str:
    requested = str(requested_mode or "").strip()
    effective = str(effective_mode or "").strip()
    if not effective:
        return (
            _runtime_snapshot_warning_error(warnings)
            or _primary_program_runtime_blocker(program_runtime)
            or _primary_mode_runtime_blocker(mode_runtime)
            or "program_runtime_unresolved_after_transition"
        )
    if requested and effective != requested:
        return (
            _runtime_snapshot_warning_error(warnings)
            or _primary_program_runtime_blocker(program_runtime)
            or _primary_mode_runtime_blocker(mode_runtime)
            or "program_runtime_mismatch_after_transition"
        )
    return ""


def _runtime_snapshot_warning_error(warnings: tuple[str, ...]) -> str:
    if "program.runtime.snapshot_failed" in warnings:
        return "program_runtime_snapshot_failed"
    if "cv.app_mode_runtime.snapshot_failed" in warnings:
        return "cv_mode_runtime_snapshot_failed"
    if "selector.mode_runtime.snapshot_failed" in warnings:
        return "selector_mode_runtime_snapshot_failed"
    return ""
