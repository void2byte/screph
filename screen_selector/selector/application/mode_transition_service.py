from __future__ import annotations

import logging
from dataclasses import dataclass, field
from types import SimpleNamespace

from PySide6.QtCore import QObject, Signal

from .selector_mode import (
    DEFERRED_SELECTOR_MODES,
    SelectorCapability,
    SelectorMode,
    is_deferred_selector_mode,
    parse_selector_mode,
    selector_mode_profile,
)
from .selector_mode_settings import (
    persist_selector_mode,
    selector_mode_from_settings,
)
from screen_selector.selector.domain.selection_subject import SelectionSubject

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class ModeTransitionResult:
    ok: bool
    status: str
    previous_mode: str
    requested_mode: str
    effective_mode: str
    capabilities: tuple[str, ...]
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
            "capabilities": list(self.capabilities),
            "profile": dict(self.profile),
            "error": self.error,
            "mode_runtime": dict(self.mode_runtime),
            "mode_runtime_warnings": list(self.mode_runtime_warnings),
        }


class ModeTransitionService(QObject):
    transition_completed = Signal(object)

    def __init__(self, owner, settings_manager, parent=None) -> None:
        super().__init__(parent)
        self.owner = owner
        self.settings_manager = settings_manager
        startup_error = ""
        try:
            self.current_mode = selector_mode_from_settings(
                settings_manager,
                context="ModeTransitionService.startup",
            )
        except (RuntimeError, ValueError) as exc:
            logger.exception(
                "ModeTransitionService: selector mode startup resolution "
                "failed closed."
            )
            self.current_mode = SelectorMode.GROUND_ROBOTICS
            startup_error = (
                str(exc)
                if isinstance(exc, RuntimeError)
                else "selector_mode_startup_invalid"
            )
        if is_deferred_selector_mode(self.current_mode):
            logger.error(
                "ModeTransitionService: deferred selector mode loaded "
                "fail-closed: %s",
                self.current_mode.value,
            )
        self.last_result = self._result(
            ok=not is_deferred_selector_mode(self.current_mode),
            status=(
                "ready"
                if not is_deferred_selector_mode(self.current_mode)
                else "blocked"
            ),
            previous=self.current_mode,
            requested=self.current_mode.value,
            error=(
                startup_error
                or (
                    ""
                    if not is_deferred_selector_mode(self.current_mode)
                    else "selector_mode_deferred"
                )
            ),
        )

    def transition(self, requested_mode: object) -> ModeTransitionResult:
        previous = self.current_mode
        requested_text = str(
            getattr(requested_mode, "value", requested_mode) or ""
        ).strip()
        try:
            requested = parse_selector_mode(requested_mode)
        except ValueError:
            logger.exception(
                "ModeTransitionService: invalid selector mode requested: %r",
                requested_mode,
            )
            return self._publish(
                self._result(
                    ok=False,
                    status="rejected",
                    previous=previous,
                    requested=requested_text,
                    error="selector_mode_invalid",
                )
            )
        if requested in DEFERRED_SELECTOR_MODES:
            logger.error(
                "ModeTransitionService: deferred selector mode rejected: "
                "%s reason=%s",
                requested.value,
                DEFERRED_SELECTOR_MODES[requested],
            )
            return self._publish(
                self._result(
                    ok=False,
                    status="rejected",
                    previous=previous,
                    requested=requested.value,
                    error="selector_mode_deferred",
                )
            )
        blocker = self.program_mode_transition_blocker()
        if blocker:
            return self._publish(self._result(
                ok=False, status="busy", previous=previous,
                requested=requested.value, error=blocker,
            ))
        if requested == previous:
            self._refresh_consumers()
            return self._publish(
                self._result(
                    ok=True,
                    status="unchanged",
                    previous=previous,
                    requested=requested.value,
                )
            )

        try:
            self.current_mode = requested
            persist_selector_mode(self.settings_manager, requested)
            self._refresh_consumers()
        except Exception as exc:
            logger.exception(
                "ModeTransitionService: selector mode transition failed; "
                "rolling back."
            )
            self.current_mode = previous
            try:
                persist_selector_mode(self.settings_manager, previous)
                self._refresh_consumers()
            except Exception:
                logger.exception(
                    "ModeTransitionService: selector mode rollback refresh "
                    "failed."
                )
            return self._publish(
                self._result(
                    ok=False,
                    status="failed",
                    previous=previous,
                    requested=requested.value,
                    error=f"selector_mode_apply_failed:{exc}",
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

    def capability_enabled(self, capability: SelectorCapability | str) -> bool:
        return selector_mode_profile(self.current_mode).allows(capability)

    def refresh_current_mode_consumers(self) -> None:
        """Apply the current capability profile after UI construction."""
        self._refresh_consumers()

    def publish_current_state(self) -> ModeTransitionResult:
        """Publish startup state after status-bar construction."""
        return self._publish(self.last_result)

    def program_mode_transition_blocker(self) -> str | None:
        from .industrial_program_service import transition_blocker
        industrial_blocker = transition_blocker(self.owner)
        if industrial_blocker:
            return industrial_blocker
        canvas = getattr(self.owner, "canvas_controller", None)
        blocker = getattr(canvas, "program_mode_transition_blocker", None)
        return blocker() if callable(blocker) else None

    def _refresh_consumers(self) -> None:
        profile = selector_mode_profile(self.current_mode)
        canvas = getattr(self.owner, "canvas_controller", None)
        if (
            not profile.allows(SelectorCapability.FEATURE_VIEW)
            and str(getattr(canvas, "selected_feature_id", "") or "")
        ):
            clear_subject = getattr(canvas, "set_selection_subject", None)
            if not callable(clear_subject):
                raise RuntimeError("canvas_selection_subject_api_missing")
            logger.info(
                "ModeTransitionService: clearing feature selection disabled "
                "by mode=%s feature=%s",
                self.current_mode.value,
                canvas.selected_feature_id,
            )
            clear_subject(SelectionSubject.none())
        update_canvas = getattr(canvas, "update_view", None)
        if callable(update_canvas):
            update_canvas()
        tools = getattr(self.owner, "tools_panel", None)
        refresh_tools = getattr(tools, "refresh_mode_feature_profile", None)
        if callable(refresh_tools):
            refresh_tools()
        refresh_header = getattr(self.owner, "refresh_program_mode_header", None)
        if callable(refresh_header):
            refresh_header()
        action_handler = getattr(self.owner, "action_handler", None)
        refresh_save_profile = getattr(
            action_handler,
            "refresh_save_profile_ui",
            None,
        )
        if callable(refresh_save_profile):
            refresh_save_profile()
        info_controller = getattr(self.owner, "info_panel_controller", None)
        refresh_tree = getattr(info_controller, "refresh_element_tree", None)
        if callable(refresh_tree):
            refresh_tree()
        elif info_controller is not None:
            raise RuntimeError("info_panel_subject_tree_refresh_api_missing")
        cv_panel = getattr(self.owner, "cv_panel_widget", None)
        if cv_panel is not None:
            cv_enabled = profile.allows(SelectorCapability.CV_WORKSPACE)
            cv_panel.setEnabled(cv_enabled)

    def _result(
        self,
        *,
        ok: bool,
        status: str,
        previous: SelectorMode,
        requested: str,
        error: str = "",
    ) -> ModeTransitionResult:
        profile = selector_mode_profile(self.current_mode)
        mode_runtime, mode_runtime_warnings = self._mode_runtime_snapshot()
        return ModeTransitionResult(
            ok=ok,
            status=status,
            previous_mode=previous.value,
            requested_mode=requested,
            effective_mode=(
                ""
                if is_deferred_selector_mode(self.current_mode)
                else self.current_mode.value
            ),
            capabilities=tuple(
                sorted(item.value for item in profile.capabilities)
            ),
            profile=profile.to_dict(),
            error=error,
            mode_runtime=mode_runtime,
            mode_runtime_warnings=mode_runtime_warnings,
        )

    def _mode_runtime_snapshot(self) -> tuple[dict[str, object], tuple[str, ...]]:
        warnings: list[str] = []
        try:
            from screen_selector.cv.mode_runtime import build_mode_runtime_snapshot

            runtime_owner = SimpleNamespace(
                settings_manager=self.settings_manager,
                mode_transition_service=self,
                main_window=self.owner,
            )
            snapshot = build_mode_runtime_snapshot(
                runtime_owner,
                warnings=warnings,
                context="ModeTransitionService.result",
            )
            return snapshot, tuple(warnings)
        except Exception:
            logger.exception(
                "ModeTransitionService: mode runtime snapshot failed."
            )
            return {}, ("selector.mode_runtime.snapshot_failed",)

    def _publish(self, result: ModeTransitionResult) -> ModeTransitionResult:
        self.last_result = result
        self.transition_completed.emit(result)
        if result.ok:
            runtime_ready = _mode_runtime_ready(result.mode_runtime)
            runtime_reason = _mode_runtime_reason(result.mode_runtime)
            if runtime_ready:
                message = self.tr(
                    "Режим селектора: {mode} ({status})"
                ).format(
                    mode=result.effective_mode,
                    status=result.status,
                )
            else:
                message = self.tr(
                    "Режим селектора: {mode} ({status}); runtime не готов: "
                    "{reason}"
                ).format(
                    mode=result.effective_mode,
                    status=result.status,
                    reason=runtime_reason or "not_ready",
                )
        else:
            message = self.tr(
                "Переход режима селектора отклонён: запрошен={requested}, "
                "активен={effective}, ошибка={error}"
            ).format(
                requested=result.requested_mode,
                effective=result.effective_mode,
                error=result.error,
            )
        status = getattr(self.owner, "update_status_bar", None)
        if callable(status):
            status(message)
        return result


def _mode_runtime_ready(mode_runtime: dict[str, object]) -> bool:
    from screen_selector.cv.mode_runtime import mode_runtime_ready

    return mode_runtime_ready(mode_runtime)


def _mode_runtime_reason(mode_runtime: dict[str, object]) -> str:
    from screen_selector.cv.mode_runtime import mode_runtime_primary_blocking_code

    return mode_runtime_primary_blocking_code(mode_runtime)
