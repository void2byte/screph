"""Execution control adapter owned by GUI Automation Manager."""

from __future__ import annotations

import logging
import threading
import uuid
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Optional

from PySide6.QtCore import QObject, Signal

from runtime.control import (
    CORE_CONTRACT_VERSION,
    AckStatus,
    CapabilityEffect,
    ContractValidationError,
    ControlAck,
    ControlCapabilityDescriptor,
    ControlCommandEnvelope,
    RuntimeControlError,
    RuntimeControlEvent,
    RuntimeSessionRef,
    RuntimeStateSnapshot,
    RuntimeTargetDescriptor,
    TargetIdentityMismatchError,
    validate_command_route,
)

from screph_input.actuation import ActuationMode
from screph_input.preflight import (
    GuiActuationPreflight,
)

from .launch_readiness import (
    GuiLaunchReadinessIssue,
    GuiLaunchReadinessReport,
    unchecked_gui_launch_readiness,
)
from .runner import ScriptRunner
from .target_contract import (
    CAPABILITY_VERSION,
    LAUNCH_READINESS_CAPABILITY,
    READINESS_CAPABILITY,
    START_CAPABILITY,
    STATE_SCHEMA_VERSION,
    STOP_CAPABILITY,
)

logger = logging.getLogger("automation_manager.control_backend")

_ACTIVE_STATES = frozenset({"starting", "running", "stopping"})
_START_STATES = frozenset({"idle", "stopped", "finished", "error"})
_STOP_STATES = frozenset({"starting", "running"})


@dataclass(frozen=True, slots=True)
class _PendingCommand:
    command_id: str
    correlation_id: str


class _ControlSubscription:
    def __init__(
        self,
        backend: "GuiAutomationControlBackend",
        subscription_id: str,
    ):
        self._backend = backend
        self._subscription_id = subscription_id
        self._closed = False

    def close(self) -> None:
        if self._closed:
            return
        self._backend._unsubscribe(self._subscription_id)
        self._closed = True


class GuiAutomationControlBackend(QObject):
    """Revisioned control adapter over exactly one ``ScriptRunner``."""

    control_event = Signal(object)

    def __init__(
        self,
        runner: ScriptRunner,
        parent: Optional[QObject] = None,
        *,
        target_instance_id: Optional[str] = None,
        actuation_readiness_probe: Optional[
            Callable[[ActuationMode], GuiActuationPreflight]
        ] = None,
        launch_readiness_probe: Optional[
            Callable[[Mapping[str, Any]], GuiLaunchReadinessReport]
        ] = None,
    ):
        super().__init__(parent)
        self._runner = runner
        self._target_instance_id = (
            target_instance_id or f"gui-runner-{uuid.uuid4().hex}"
        )
        self._state = "idle"
        self._state_revision = 0
        self._event_sequence = 0
        self._active_session_id: Optional[str] = None
        self._last_detached_session_id: Optional[str] = None
        self._observers: dict[str, Callable[[RuntimeControlEvent], None]] = {}
        self._command_cache: dict[str, tuple[tuple[Any, ...], ControlAck]] = {}
        self._pending_start: Optional[_PendingCommand] = None
        self._pending_stop: Optional[_PendingCommand] = None
        self._actuation_mode = ActuationMode.DISABLED
        self._requested_actuation_mode = ActuationMode.DISABLED
        self._actuation_readiness = self._safe_actuation_readiness()
        self._actuation_readiness_probe = (
            actuation_readiness_probe or self._probe_actuation_readiness
        )
        self._launch_readiness = unchecked_gui_launch_readiness(
            str(self._runner.script_path)
        )
        self._launch_readiness_key: Optional[tuple[str, str, str, bool]] = None
        self._launch_readiness_probe = (
            launch_readiness_probe or self._runner.inspect_launch_readiness
        )
        self._current_run_id: Optional[str] = None
        self._lock = threading.RLock()
        self._closed = False
        self._runner.state_changed.connect(self._on_runner_state_changed)

    @property
    def runner(self) -> ScriptRunner:
        return self._runner

    def describe_target(self) -> RuntimeTargetDescriptor:
        with self._lock:
            script_available = self._runner.script_path.is_file()
            state = self._state
            runner_running = self._runner.is_running()
            actuation_ready = bool(self._actuation_readiness.get("ready"))
            launch_ready = bool(self._launch_readiness.get("ready"))
            start_available = (
                script_available
                and state in _START_STATES
                and not runner_running
                and actuation_ready
                and launch_ready
            )
            stop_available = state in _STOP_STATES and runner_running
            readiness_available = state in _START_STATES and not runner_running
            capabilities = (
                ControlCapabilityDescriptor(
                    capability_id=START_CAPABILITY,
                    version=CAPABILITY_VERSION,
                    effect=CapabilityEffect.SIDE_EFFECTING,
                    command_payload_schema={
                        "type": "object",
                        "properties": {
                            "params": {"type": "object"},
                        },
                        "additionalProperties": False,
                    },
                    acknowledgement_statuses=(
                        AckStatus.ACCEPTED,
                        AckStatus.APPLIED,
                        AckStatus.REJECTED,
                        AckStatus.FAILED,
                    ),
                    allowed_target_states=tuple(sorted(_START_STATES)),
                    safety_metadata={
                        "execution_trust": "trusted_local_unrestricted",
                        "actuation_modes": tuple(mode.value for mode in ActuationMode),
                        "default_actuation_mode": ActuationMode.DISABLED.value,
                        "live_requires_approval_and_preflight": True,
                    },
                    available=start_available,
                    unavailable_reason=(
                        None
                        if start_available
                        else (
                            "script file is unavailable"
                            if not script_available
                            else (
                                "runner is still active"
                                if runner_running
                                else (
                                    str(
                                        self._actuation_readiness.get("detail")
                                        or "selected actuation mode is not ready"
                                    )
                                    if not actuation_ready
                                    else (
                                        self._launch_unavailable_reason_locked()
                                        if not launch_ready
                                        else f"start is unavailable while target is {state}"
                                    )
                                )
                            )
                        )
                    ),
                ),
                ControlCapabilityDescriptor(
                    capability_id=LAUNCH_READINESS_CAPABILITY,
                    version=CAPABILITY_VERSION,
                    effect=CapabilityEffect.READ_ONLY,
                    command_payload_schema={
                        "type": "object",
                        "properties": {
                            "actuation_mode": {
                                "type": "string",
                                "enum": tuple(mode.value for mode in ActuationMode),
                            },
                            "recording_path": {"type": "string"},
                            "recording_loop": {"type": "boolean"},
                            "ocr_lang": {"type": "string"},
                            "ocr_required": {"type": "boolean"},
                        },
                        "required": ("actuation_mode",),
                        "additionalProperties": False,
                    },
                    acknowledgement_statuses=(
                        AckStatus.APPLIED,
                        AckStatus.REJECTED,
                        AckStatus.FAILED,
                    ),
                    allowed_target_states=tuple(sorted(_START_STATES)),
                    safety_metadata={
                        "passive": True,
                        "executes_user_script": False,
                        "emits_input": False,
                        "owner_scope": "gui_automation",
                    },
                    available=readiness_available,
                    unavailable_reason=(
                        None
                        if readiness_available
                        else f"readiness is unavailable while target is {state}"
                    ),
                ),
                ControlCapabilityDescriptor(
                    capability_id=READINESS_CAPABILITY,
                    version=CAPABILITY_VERSION,
                    effect=CapabilityEffect.READ_ONLY,
                    command_payload_schema={
                        "type": "object",
                        "properties": {
                            "actuation_mode": {
                                "type": "string",
                                "enum": tuple(mode.value for mode in ActuationMode),
                            },
                        },
                        "required": ("actuation_mode",),
                        "additionalProperties": False,
                    },
                    acknowledgement_statuses=(
                        AckStatus.APPLIED,
                        AckStatus.REJECTED,
                        AckStatus.FAILED,
                    ),
                    allowed_target_states=tuple(sorted(_START_STATES)),
                    safety_metadata={
                        "passive": True,
                        "emits_input": False,
                        "grants_live_approval": False,
                    },
                    available=readiness_available,
                    unavailable_reason=(
                        None
                        if readiness_available
                        else f"readiness is unavailable while target is {state}"
                    ),
                ),
                ControlCapabilityDescriptor(
                    capability_id=STOP_CAPABILITY,
                    version=CAPABILITY_VERSION,
                    effect=CapabilityEffect.SIDE_EFFECTING,
                    command_payload_schema={
                        "type": "object",
                        "additionalProperties": False,
                    },
                    acknowledgement_statuses=(
                        AckStatus.ACCEPTED,
                        AckStatus.APPLIED,
                        AckStatus.REJECTED,
                        AckStatus.FAILED,
                    ),
                    allowed_target_states=tuple(sorted(_STOP_STATES)),
                    safety_metadata={
                        "terminates_process_tree": True,
                    },
                    available=stop_available,
                    unavailable_reason=(
                        None
                        if stop_available
                        else f"stop is unavailable while target is {state}"
                    ),
                ),
            )
            return RuntimeTargetDescriptor(
                target_kind="screph.gui_automation.script_runner",
                target_instance_id=self._target_instance_id,
                owner_id="automation_runtime.manager_gui.automation_manager",
                display_name=self._runner.script_path.name,
                state_schema_version=STATE_SCHEMA_VERSION,
                capabilities=capabilities,
                metadata={
                    "script_path": str(self._runner.script_path),
                    "execution_trust": "trusted_local_unrestricted",
                },
                available=script_available,
                ready=script_available,
                unavailable_reason=(
                    None if script_available else "script file is unavailable"
                ),
            )

    def attach(self) -> tuple[RuntimeSessionRef, RuntimeStateSnapshot]:
        with self._lock:
            self._ensure_open_locked()
            if self._active_session_id is not None:
                raise RuntimeControlError(
                    "GUI automation target already has an attached control session"
                )
            self._active_session_id = uuid.uuid4().hex
            self._last_detached_session_id = None
            self._event_sequence = 0
            self._command_cache.clear()
            self._current_run_id = None
            self._actuation_mode = ActuationMode.DISABLED
            self._requested_actuation_mode = ActuationMode.DISABLED
            self._actuation_readiness = self._safe_actuation_readiness()
            self._launch_readiness = unchecked_gui_launch_readiness(
                str(self._runner.script_path)
            )
            self._launch_readiness_key = None
            session = self._session_ref_locked()
            snapshot = self._snapshot_locked(session)
        return session, snapshot

    def get_state(self, session: RuntimeSessionRef) -> RuntimeStateSnapshot:
        with self._lock:
            self._require_session_locked(session)
            return self._snapshot_locked(self._session_ref_locked())

    def submit(
        self,
        session: RuntimeSessionRef,
        command: ControlCommandEnvelope,
    ) -> ControlAck:
        event: Optional[RuntimeControlEvent] = None
        observers: tuple[Callable[[RuntimeControlEvent], None], ...] = ()
        with self._lock:
            self._ensure_open_locked()
            self._require_session_locked(session)
            if command.session.session_id != session.session_id:
                raise TargetIdentityMismatchError(
                    "command belongs to another control session"
                )
            fingerprint = self._command_fingerprint(command)
            cached = self._command_cache.get(command.command_id)
            if cached is not None:
                cached_fingerprint, cached_ack = cached
                if cached_fingerprint != fingerprint:
                    raise ContractValidationError(
                        "command_id was reused for a different command"
                    )
                return cached_ack

            validate_command_route(
                self.describe_target(),
                command,
                actual_state_revision=self._state_revision,
            )
            if command.capability_id == START_CAPABILITY:
                ack = self._submit_start_locked(command)
            elif command.capability_id == LAUNCH_READINESS_CAPABILITY:
                ack, event, observers = self._submit_launch_readiness_locked(command)
            elif command.capability_id == READINESS_CAPABILITY:
                ack, event, observers = self._submit_readiness_locked(command)
            elif command.capability_id == STOP_CAPABILITY:
                ack = self._submit_stop_locked(command)
            else:
                raise ContractValidationError(
                    f"unsupported GUI capability: {command.capability_id}"
                )
            self._command_cache[command.command_id] = (fingerprint, ack)
        self._dispatch_event(event, observers)
        return ack

    def subscribe(
        self,
        session: RuntimeSessionRef,
        observer: Callable[[RuntimeControlEvent], None],
    ) -> _ControlSubscription:
        if not callable(observer):
            raise TypeError("observer must be callable")
        with self._lock:
            self._require_session_locked(session)
            subscription_id = uuid.uuid4().hex
            self._observers[subscription_id] = observer
        return _ControlSubscription(self, subscription_id)

    def detach(self, session: RuntimeSessionRef) -> None:
        with self._lock:
            if (
                self._active_session_id is None
                and session.session_id == self._last_detached_session_id
            ):
                return
            self._require_session_locked(session)
            active_state = self._state in _ACTIVE_STATES

        runner_was_running = self._runner.is_running()
        if active_state or runner_was_running:
            stopped = self._runner.stop() if runner_was_running else True
            finished = self._runner.wait_for_finished(timeout=5.0) if stopped else False
            if not stopped or not finished:
                raise RuntimeControlError(
                    "cannot detach while GUI automation process remains active"
                )
            if self._state in _ACTIVE_STATES:
                self._on_runner_state_changed("stopped")

        event: Optional[RuntimeControlEvent]
        observers: tuple[Callable[[RuntimeControlEvent], None], ...]
        with self._lock:
            self._require_session_locked(session)
            event, observers = self._new_event_locked(
                "session.detached",
                {"state_revision": self._state_revision},
            )
            detached_id = self._active_session_id
            self._active_session_id = None
            self._last_detached_session_id = detached_id
            self._observers.clear()
            self._command_cache.clear()
            self._pending_start = None
            self._pending_stop = None
        self._dispatch_event(event, observers)

    def close(self) -> None:
        with self._lock:
            if self._closed:
                return
            active_session = (
                self._session_ref_locked()
                if self._active_session_id is not None
                else None
            )
        if active_session is not None:
            self.detach(active_session)
        with self._lock:
            self._closed = True
        try:
            self._runner.state_changed.disconnect(self._on_runner_state_changed)
        except (RuntimeError, TypeError):
            pass

    def _submit_start_locked(
        self,
        command: ControlCommandEnvelope,
    ) -> ControlAck:
        payload = dict(command.payload)
        unknown_keys = set(payload) - {"params"}
        if unknown_keys:
            raise ContractValidationError(
                f"unknown start payload fields: {sorted(unknown_keys)}"
            )
        params = payload.get("params", {})
        if not isinstance(params, Mapping):
            raise ContractValidationError("start params must be a mapping")
        if any(not isinstance(key, str) for key in params):
            raise ContractValidationError("start param keys must be strings")
        normalized_param_keys = {key.strip().lower() for key in params}
        reserved_keys = {
            "actuation_preflight_passed",
            "gui_run_id",
            "gui_session_id",
            "gui_output_dir",
        }
        if normalized_param_keys & reserved_keys:
            raise ContractValidationError(
                "GUI-owned run identity/output fields cannot be supplied by "
                "the caller"
            )

        runner_params = dict(params)
        requested_mode = runner_params.get(
            "actuation_mode",
            ActuationMode.DISABLED.value,
        )
        try:
            actuation_mode = ActuationMode(str(requested_mode).strip().lower())
        except ValueError as exc:
            raise ContractValidationError(
                f"unknown GUI actuation mode: {requested_mode!r}"
            ) from exc
        live_approved = str(
            runner_params.get("allow_live_actuation", "")
        ).strip().lower() in {"1", "true", "yes", "on"}
        if actuation_mode is ActuationMode.LIVE and not live_approved:
            return ControlAck(
                command_id=command.command_id,
                correlation_id=command.correlation_id,
                status=AckStatus.REJECTED,
                resulting_state_revision=self._state_revision,
                diagnostics={
                    "error": ("live GUI actuation requires explicit caller approval")
                },
            )
        if actuation_mode is not self._requested_actuation_mode:
            return ControlAck(
                command_id=command.command_id,
                correlation_id=command.correlation_id,
                status=AckStatus.REJECTED,
                resulting_state_revision=self._state_revision,
                diagnostics={
                    "error": (
                        "inspect readiness for the requested GUI actuation mode "
                        "before start"
                    )
                },
            )
        if not bool(self._actuation_readiness.get("ready")):
            return ControlAck(
                command_id=command.command_id,
                correlation_id=command.correlation_id,
                status=AckStatus.REJECTED,
                resulting_state_revision=self._state_revision,
                diagnostics={
                    "error": str(
                        self._actuation_readiness.get("detail")
                        or "selected GUI actuation mode is not ready"
                    ),
                    "repair_hint": self._actuation_readiness.get("repair_hint"),
                },
            )
        launch_key = self._launch_configuration_key(runner_params)
        if launch_key != self._launch_readiness_key:
            return ControlAck(
                command_id=command.command_id,
                correlation_id=command.correlation_id,
                status=AckStatus.REJECTED,
                resulting_state_revision=self._state_revision,
                diagnostics={
                    "error": (
                        "inspect launch readiness for the exact GUI source, OCR, "
                        "and actuation configuration before start"
                    )
                },
            )
        if not bool(self._launch_readiness.get("ready")):
            return ControlAck(
                command_id=command.command_id,
                correlation_id=command.correlation_id,
                status=AckStatus.REJECTED,
                resulting_state_revision=self._state_revision,
                diagnostics={
                    "error": self._launch_unavailable_reason_locked(),
                    "launch_readiness": dict(self._launch_readiness),
                },
            )
        runner_params["actuation_mode"] = actuation_mode.value
        if actuation_mode is not ActuationMode.LIVE:
            runner_params.pop("allow_live_actuation", None)
        run_id = f"gui-run-{uuid.uuid4().hex}"
        runner_params["gui_run_id"] = run_id
        runner_params["gui_session_id"] = self._active_session_id

        self._pending_start = _PendingCommand(
            command.command_id,
            command.correlation_id,
        )
        previous_actuation_mode = self._actuation_mode
        previous_run_id = self._current_run_id
        self._actuation_mode = actuation_mode
        self._current_run_id = run_id
        try:
            self._runner.start(runner_params)
        except Exception as exc:
            self._pending_start = None
            self._actuation_mode = previous_actuation_mode
            self._current_run_id = previous_run_id
            return ControlAck(
                command_id=command.command_id,
                correlation_id=command.correlation_id,
                status=AckStatus.FAILED,
                resulting_state_revision=self._state_revision,
                diagnostics={"error": str(exc)},
            )
        return ControlAck(
            command_id=command.command_id,
            correlation_id=command.correlation_id,
            status=AckStatus.ACCEPTED,
            resulting_state_revision=self._state_revision,
            diagnostics={"state": self._state},
        )

    def _submit_launch_readiness_locked(
        self,
        command: ControlCommandEnvelope,
    ) -> tuple[
        ControlAck,
        Optional[RuntimeControlEvent],
        tuple[Callable[[RuntimeControlEvent], None], ...],
    ]:
        payload = dict(command.payload)
        allowed_keys = {
            "actuation_mode",
            "recording_path",
            "recording_loop",
            "ocr_lang",
            "ocr_required",
        }
        if "actuation_mode" not in payload or set(payload) - allowed_keys:
            raise ContractValidationError(
                "launch readiness requires actuation_mode and accepts only "
                "recording_path/recording_loop/ocr_lang/ocr_required"
            )
        if "recording_path" in payload and not isinstance(
            payload["recording_path"], str
        ):
            raise ContractValidationError("recording_path must be a string")
        if "recording_loop" in payload and not isinstance(
            payload["recording_loop"], bool
        ):
            raise ContractValidationError("recording_loop must be a boolean")
        requested = payload["actuation_mode"]
        try:
            mode = ActuationMode(str(requested).strip().lower())
        except ValueError as exc:
            raise ContractValidationError(
                f"unknown GUI actuation mode: {requested!r}"
            ) from exc
        normalized_payload = dict(payload)
        normalized_payload["actuation_mode"] = mode.value

        try:
            report = self._launch_readiness_probe(normalized_payload)
            if not isinstance(report, GuiLaunchReadinessReport):
                raise TypeError("launch readiness probe returned an invalid report")
            if report.actuation_mode is not mode:
                raise ValueError("launch readiness report belongs to another mode")
        except Exception as exc:
            logger.exception("GUI launch readiness inspection failed")
            report = GuiLaunchReadinessReport(
                script_path=str(self._runner.script_path),
                actuation_mode=mode,
                actuation_readiness=GuiActuationPreflight(
                    mode=mode,
                    ready=False,
                    backend=None,
                    detail=f"launch readiness inspection failed: {exc}",
                    repair_hint="Review Automation Manager runtime diagnostics.",
                ),
                issues=(
                    GuiLaunchReadinessIssue(
                        code="launch_readiness_failed",
                        component="automation_manager",
                        detail=f"launch readiness inspection failed: {exc}",
                        repair_hint="Review Automation Manager runtime diagnostics.",
                    ),
                ),
            )

        projection = report.as_dict()
        launch_key = self._launch_configuration_key(normalized_payload)
        changed = (
            projection != self._launch_readiness
            or launch_key != self._launch_readiness_key
        )
        self._requested_actuation_mode = mode
        self._actuation_readiness = dict(projection["actuation_readiness"])
        self._launch_readiness = projection
        self._launch_readiness_key = launch_key
        event: Optional[RuntimeControlEvent] = None
        observers: tuple[Callable[[RuntimeControlEvent], None], ...] = ()
        if changed:
            self._state_revision += 1
            event, observers = self._new_event_locked(
                "launch_readiness.changed",
                {
                    "state_revision": self._state_revision,
                    "launch_readiness": dict(projection),
                },
            )
        ack = ControlAck(
            command_id=command.command_id,
            correlation_id=command.correlation_id,
            status=AckStatus.APPLIED,
            resulting_state_revision=self._state_revision,
            diagnostics={"launch_readiness": dict(projection)},
        )
        return ack, event, observers

    def _submit_readiness_locked(
        self,
        command: ControlCommandEnvelope,
    ) -> tuple[
        ControlAck,
        Optional[RuntimeControlEvent],
        tuple[Callable[[RuntimeControlEvent], None], ...],
    ]:
        payload = dict(command.payload)
        if set(payload) != {"actuation_mode"}:
            raise ContractValidationError(
                "readiness payload must contain only actuation_mode"
            )
        requested = payload["actuation_mode"]
        try:
            mode = ActuationMode(str(requested).strip().lower())
        except ValueError as exc:
            raise ContractValidationError(
                f"unknown GUI actuation mode: {requested!r}"
            ) from exc

        try:
            report = self._actuation_readiness_probe(mode)
            if not isinstance(report, GuiActuationPreflight):
                raise TypeError("readiness probe returned an invalid report")
        except Exception as exc:
            logger.exception("GUI actuation readiness inspection failed")
            report = GuiActuationPreflight(
                mode=mode,
                ready=False,
                backend=None,
                detail=f"input backend readiness inspection failed: {exc}",
                repair_hint=(
                    "Review Input Emulation settings and backend diagnostics."
                ),
            )

        projection = self._project_actuation_readiness(report)
        launch_invalidated = self._launch_readiness_key is not None
        changed = (
            mode is not self._requested_actuation_mode
            or projection != self._actuation_readiness
            or launch_invalidated
        )
        self._requested_actuation_mode = mode
        self._actuation_readiness = projection
        self._launch_readiness = unchecked_gui_launch_readiness(
            str(self._runner.script_path)
        )
        self._launch_readiness_key = None
        event: Optional[RuntimeControlEvent] = None
        observers: tuple[Callable[[RuntimeControlEvent], None], ...] = ()
        if changed:
            self._state_revision += 1
            event, observers = self._new_event_locked(
                "readiness.changed",
                {
                    "state_revision": self._state_revision,
                    "actuation_readiness": dict(projection),
                },
            )
        ack = ControlAck(
            command_id=command.command_id,
            correlation_id=command.correlation_id,
            status=AckStatus.APPLIED,
            resulting_state_revision=self._state_revision,
            diagnostics={"actuation_readiness": dict(projection)},
        )
        return ack, event, observers

    def _submit_stop_locked(
        self,
        command: ControlCommandEnvelope,
    ) -> ControlAck:
        if command.payload:
            raise ContractValidationError("stop payload must be empty")
        interrupted_start = self._pending_start
        self._pending_start = None
        if interrupted_start is not None:
            event, observers = self._new_event_locked(
                "command.failed",
                {
                    "status": AckStatus.FAILED.value,
                    "state": self._state,
                    "resulting_state_revision": self._state_revision,
                    "reason": "start was interrupted by stop",
                },
                pending=interrupted_start,
            )
            self._dispatch_event(event, observers)
        self._pending_stop = _PendingCommand(
            command.command_id,
            command.correlation_id,
        )
        stopped = self._runner.stop()
        if not stopped:
            self._pending_stop = None
            return ControlAck(
                command_id=command.command_id,
                correlation_id=command.correlation_id,
                status=AckStatus.FAILED,
                resulting_state_revision=self._state_revision,
                diagnostics={"error": "runner failed to terminate process tree"},
            )
        return ControlAck(
            command_id=command.command_id,
            correlation_id=command.correlation_id,
            status=AckStatus.ACCEPTED,
            resulting_state_revision=self._state_revision,
            diagnostics={"state": self._state},
        )

    def _on_runner_state_changed(self, raw_state: str) -> None:
        state = str(raw_state or "").strip().lower() or "error"
        pending_event: Optional[RuntimeControlEvent] = None
        pending_observers: tuple[Callable[[RuntimeControlEvent], None], ...] = ()
        with self._lock:
            if state == self._state:
                return
            self._state = state
            self._state_revision += 1
            state_event, state_observers = self._new_event_locked(
                "state.changed",
                {
                    "state": state,
                    "state_revision": self._state_revision,
                    "running": state in _ACTIVE_STATES,
                    "run_id": self._current_run_id,
                },
                pending=self._pending_for_state_locked(state),
            )
            pending = self._pending_for_terminal_state_locked(state)
            if pending is not None:
                event_type = "command.failed" if state == "error" else "command.applied"
                pending_event, pending_observers = self._new_event_locked(
                    event_type,
                    {
                        "status": (
                            AckStatus.FAILED.value
                            if state == "error"
                            else AckStatus.APPLIED.value
                        ),
                        "state": state,
                        "resulting_state_revision": self._state_revision,
                    },
                    pending=pending,
                )
                if pending is self._pending_start:
                    self._pending_start = None
                if pending is self._pending_stop:
                    self._pending_stop = None
        self._dispatch_event(state_event, state_observers)
        self._dispatch_event(pending_event, pending_observers)

    def _pending_for_state_locked(
        self,
        state: str,
    ) -> Optional[_PendingCommand]:
        if state in {"starting", "running"}:
            return self._pending_start
        if state in {"stopping", "stopped"}:
            return self._pending_stop
        if state == "error":
            return self._pending_stop or self._pending_start
        return None

    def _pending_for_terminal_state_locked(
        self,
        state: str,
    ) -> Optional[_PendingCommand]:
        if state == "running":
            return self._pending_start
        if state == "stopped":
            return self._pending_stop
        if state == "error":
            return self._pending_stop or self._pending_start
        return None

    def _session_ref_locked(self) -> RuntimeSessionRef:
        if self._active_session_id is None:
            raise RuntimeControlError("GUI automation target is not attached")
        return RuntimeSessionRef(
            target_instance_id=self._target_instance_id,
            session_id=self._active_session_id,
            state_revision=self._state_revision,
            backend_contract_version=CORE_CONTRACT_VERSION,
        )

    def _snapshot_locked(
        self,
        session: RuntimeSessionRef,
    ) -> RuntimeStateSnapshot:
        output_dir = getattr(self._runner, "current_output_dir", None)
        manifest_path = getattr(self._runner, "current_manifest_path", None)
        stop_mode = getattr(self._runner, "current_stop_mode", None)
        return RuntimeStateSnapshot(
            session=session,
            state_schema_version=STATE_SCHEMA_VERSION,
            state={
                "state": self._state,
                "running": self._state in _ACTIVE_STATES,
                "script_path": str(self._runner.script_path),
                "actuation_mode": self._actuation_mode.value,
                "requested_actuation_mode": self._requested_actuation_mode.value,
                "actuation_readiness": dict(self._actuation_readiness),
                "launch_readiness": dict(self._launch_readiness),
                "run_id": self._current_run_id,
                "output_dir": None if output_dir is None else str(output_dir),
                "manifest_path": (
                    None if manifest_path is None else str(manifest_path)
                ),
                "stop_mode": stop_mode,
                "event_sequence": self._event_sequence,
            },
            available=self._runner.script_path.is_file(),
        )

    @staticmethod
    def _project_actuation_readiness(
        report: GuiActuationPreflight,
    ) -> dict[str, Any]:
        projection = report.as_dict()
        projection["approval_required"] = report.mode is ActuationMode.LIVE
        return projection

    @classmethod
    def _safe_actuation_readiness(cls) -> dict[str, Any]:
        return cls._project_actuation_readiness(
            GuiActuationPreflight(
                mode=ActuationMode.DISABLED,
                ready=True,
                backend=None,
                detail="disabled mode does not use an input backend",
            )
        )

    def _probe_actuation_readiness(
        self,
        mode: ActuationMode,
    ) -> GuiActuationPreflight:
        return self._runner.inspect_launch_readiness(
            {"actuation_mode": mode.value}
        ).actuation_readiness

    @staticmethod
    def _launch_configuration_key(
        params: Mapping[str, Any],
    ) -> tuple[str, str, str, bool]:
        mode = ActuationMode(
            str(params.get("actuation_mode") or ActuationMode.DISABLED.value)
            .strip()
            .lower()
        )
        raw_recording = str(params.get("recording_path") or "").strip()
        if raw_recording:
            recording = str(Path(raw_recording).expanduser().resolve(strict=False))
        else:
            recording = ""
        ocr_language = str(params.get("ocr_lang") or "eng").strip() or "eng"
        ocr_required = str(params.get("ocr_required") or "").strip().lower() in {
            "1",
            "true",
            "yes",
            "on",
        }
        return mode.value, recording, ocr_language, ocr_required

    def _launch_unavailable_reason_locked(self) -> str:
        if self._launch_readiness.get("status") == "unchecked":
            return "GUI launch readiness has not been inspected"
        issues = self._launch_readiness.get("issues")
        if isinstance(issues, list):
            for issue in issues:
                if isinstance(issue, Mapping) and bool(issue.get("blocking", True)):
                    detail = str(issue.get("detail") or "").strip()
                    if detail:
                        return detail
        return "GUI launch configuration is not ready"

    def _require_session_locked(self, session: RuntimeSessionRef) -> None:
        self._ensure_open_locked()
        if session.target_instance_id != self._target_instance_id:
            raise TargetIdentityMismatchError(
                "session belongs to another GUI automation target"
            )
        if session.backend_contract_version != CORE_CONTRACT_VERSION:
            raise TargetIdentityMismatchError(
                "session uses another backend contract version"
            )
        if (
            self._active_session_id is None
            or session.session_id != self._active_session_id
        ):
            raise TargetIdentityMismatchError("session is stale or no longer attached")

    def _new_event_locked(
        self,
        event_type: str,
        payload: Mapping[str, Any],
        *,
        pending: Optional[_PendingCommand] = None,
    ) -> tuple[
        Optional[RuntimeControlEvent],
        tuple[Callable[[RuntimeControlEvent], None], ...],
    ]:
        if self._active_session_id is None:
            return None, ()
        self._event_sequence += 1
        event = RuntimeControlEvent(
            target_instance_id=self._target_instance_id,
            session_id=self._active_session_id,
            sequence=self._event_sequence,
            event_type=event_type,
            payload=dict(payload),
            command_id=None if pending is None else pending.command_id,
            correlation_id=None if pending is None else pending.correlation_id,
        )
        return event, tuple(self._observers.values())

    def _dispatch_event(
        self,
        event: Optional[RuntimeControlEvent],
        observers: tuple[Callable[[RuntimeControlEvent], None], ...],
    ) -> None:
        if event is None:
            return
        self.control_event.emit(event)
        for observer in observers:
            try:
                observer(event)
            except Exception:
                logger.exception("Runtime control observer failed")

    def _unsubscribe(self, subscription_id: str) -> None:
        with self._lock:
            self._observers.pop(subscription_id, None)

    def _ensure_open_locked(self) -> None:
        if self._closed:
            raise RuntimeControlError("GUI automation control backend is closed")

    @staticmethod
    def _command_fingerprint(
        command: ControlCommandEnvelope,
    ) -> tuple[Any, ...]:
        return (
            command.session.target_instance_id,
            command.session.session_id,
            command.capability_id,
            command.capability_version,
            command.expected_state_revision,
            command.correlation_id,
            dict(command.payload),
        )
