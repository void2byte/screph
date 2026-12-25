"""Run and inspect target for one exact final-code launch request."""

from __future__ import annotations

import logging
import threading
import uuid
from collections.abc import Callable
from typing import Any

from runtime.control import (
    CORE_CONTRACT_VERSION,
    AckStatus,
    CapabilityEffect,
    ControlAck,
    ControlCapabilityDescriptor,
    ControlCommandEnvelope,
    InProcessRuntimeControlClient,
    RuntimeControlError,
    RuntimeControlEvent,
    RuntimeSessionRef,
    RuntimeStateSnapshot,
    RuntimeTargetDescriptor,
    TargetIdentityMismatchError,
    validate_command_route,
)
from runtime.inspection import (
    ArtifactPayloadRef,
    InProcessRuntimeInspectionHub,
    RuntimeChannelDescriptor,
    RuntimeChannelKind,
    RuntimeChannelSample,
    RuntimePayloadDurability,
    RuntimeProblemProjection,
)
from runtime.process_host import (
    ControlledProcessHost,
    ProcessLaunchSpec,
    ProcessStream,
    ProcessTerminalReceipt,
    ProcessTerminalState,
)
from runtime.workbench import (
    OwnedRuntimeTargetHandle,
    RuntimeCapabilityRef,
    RuntimeCatalogContext,
    RuntimeOpenRequest,
    RuntimeRiskClass,
    RunInspectionTargetDescriptor,
    WorkbenchContractError,
    WorkbenchTargetUnavailableError,
)

from .final_code_execution import (
    FinalCodeExecutionEvent,
    FinalCodeExecutionEventKind,
    FinalCodeExecutionService,
    FinalCodeExecutionSnapshot,
    final_code_receipt_error,
)
from .final_code_reporting import (
    FinalCodeReportPublisher,
    final_code_report_projection,
)
from .final_code_scenarios import FinalCodeScenarioProjectService
from screph_process.messages import translate

logger = logging.getLogger("ide_interaction.codegen.runtime_target")

FINAL_CODE_PROVIDER_ID = "screph.codegen"
FINAL_CODE_TARGET_ID = "screph.codegen.final_code"
FINAL_CODE_TARGET_VERSION = "1.0"
FINAL_CODE_START = "codegen.final_code.start"
FINAL_CODE_STOP = "codegen.final_code.stop"
FINAL_CODE_CAPABILITY_VERSION = "1.0"
FINAL_CODE_STATE_SCHEMA = "screph.codegen.final-code.state.v1"

FINAL_CODE_STDOUT_CHANNEL = "final_code.stdout"
FINAL_CODE_STDERR_CHANNEL = "final_code.stderr"
FINAL_CODE_PROTOCOL_CHANNEL = "final_code.protocol"
FINAL_CODE_RECEIPT_CHANNEL = "final_code.receipt"
FINAL_CODE_REPORT_CHANNEL = "final_code.report"

_START_STATES = frozenset(
    {
        "idle",
        ProcessTerminalState.COMPLETED.value,
        ProcessTerminalState.FAILED.value,
        ProcessTerminalState.CANCELLED.value,
        ProcessTerminalState.TIMED_OUT.value,
        ProcessTerminalState.PROTOCOL_ERROR.value,
    }
)
_STOP_STATES = frozenset({"starting", "running"})
_ACTIVE_STATES = frozenset({"starting", "running", "stopping"})
class _ControlSubscription:
    def __init__(self, backend: "FinalCodeControlBackend", token: str) -> None:
        self._backend = backend
        self._token = token
        self._closed = False

    def close(self) -> None:
        if self._closed:
            return
        self._closed = True
        self._backend._unsubscribe(self._token)


class FinalCodeControlBackend:
    """Project-bound Runtime Control adapter over FinalCodeExecutionService."""

    def __init__(
        self,
        *,
        launch_spec: ProcessLaunchSpec,
        project_id: str,
        project_revision: str,
        inspection_hub: InProcessRuntimeInspectionHub,
        process_host: ControlledProcessHost | None = None,
        report_publisher: FinalCodeReportPublisher | None = None,
        scenario_service: FinalCodeScenarioProjectService | None = None,
        target_instance_id: str | None = None,
        start_guard: Callable[[], None] | None = None,
    ) -> None:
        if not isinstance(launch_spec, ProcessLaunchSpec):
            raise TypeError("launch_spec must be a ProcessLaunchSpec")
        if not isinstance(inspection_hub, InProcessRuntimeInspectionHub):
            raise TypeError("inspection_hub must be an InProcessRuntimeInspectionHub")
        self._launch_spec = launch_spec
        self._start_guard = start_guard
        self._project_id = _required_text(project_id, "project_id")
        self._project_revision = _required_text(
            project_revision,
            "project_revision",
        )
        self._inspection_hub = inspection_hub
        self._process_host = process_host or ControlledProcessHost()
        if report_publisher is not None and not isinstance(
            report_publisher,
            FinalCodeReportPublisher,
        ):
            raise TypeError("report_publisher must be a FinalCodeReportPublisher")
        self._report_publisher = report_publisher
        self._target_instance_id = (
            target_instance_id or f"final-code-{uuid.uuid4().hex}"
        )
        self._session_id: str | None = None
        self._last_detached_session_id: str | None = None
        self._state = "idle"
        self._state_revision = 0
        self._event_sequence = 0
        self._inspection_sequence = 0
        self._run_generation = 0
        self._error = ""
        self._receipt: ProcessTerminalReceipt | None = None
        self._protocol_event_count = 0
        self._reported_generation = 0
        self._report_status = ""
        self._report_id = ""
        self._report_artifact_id = ""
        self._report_error = ""
        self._execution: FinalCodeExecutionService | None = None
        self._execution_subscription = None
        self._observers: dict[str, Callable[[RuntimeControlEvent], None]] = {}
        self._command_cache: dict[str, tuple[tuple[Any, ...], ControlAck]] = {}
        self._lock = threading.RLock()
        self._command_lock = threading.Lock()
        self._inspection_publish_lock = threading.Lock()
        self._closed = False

    def describe_target(self) -> RuntimeTargetDescriptor:
        with self._lock:
            state = self._state
            start_available = (
                state in _START_STATES
                and self._execution is not None
            )
            stop_available = state in _STOP_STATES
            return RuntimeTargetDescriptor(
                target_kind=FINAL_CODE_TARGET_ID,
                target_instance_id=self._target_instance_id,
                owner_id=FINAL_CODE_PROVIDER_ID,
                display_name="Final code process",
                state_schema_version=FINAL_CODE_STATE_SCHEMA,
                capabilities=(
                    ControlCapabilityDescriptor(
                        capability_id=FINAL_CODE_START,
                        version=FINAL_CODE_CAPABILITY_VERSION,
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
                        allowed_target_states=tuple(sorted(_START_STATES)),
                        safety_metadata={
                            "actuation": self._launch_spec.subject.subject_id.startswith("industrial-package:"),
                            "exact_subject_digest": self._launch_spec.subject.digest,
                        },
                        available=start_available,
                        unavailable_reason=(
                            None
                            if start_available
                            else f"start is unavailable while target is {state}"
                        ),
                    ),
                    ControlCapabilityDescriptor(
                        capability_id=FINAL_CODE_STOP,
                        version=FINAL_CODE_CAPABILITY_VERSION,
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
                        safety_metadata={"process_tree_cleanup": True},
                        available=stop_available,
                        unavailable_reason=(
                            None
                            if stop_available
                            else f"stop is unavailable while target is {state}"
                        ),
                    ),
                ),
                metadata=self._identity_metadata(),
            )

    def attach(self) -> tuple[RuntimeSessionRef, RuntimeStateSnapshot]:
        with self._lock:
            self._ensure_open_locked()
            if self._session_id is not None:
                raise RuntimeControlError("final-code target is already attached")
            self._session_id = uuid.uuid4().hex
            self._last_detached_session_id = None
            self._state = "idle"
            self._state_revision = 0
            self._event_sequence = 0
            self._inspection_sequence = 0
            self._run_generation = 0
            self._error = ""
            self._receipt = None
            self._protocol_event_count = 0
            self._reported_generation = 0
            self._report_status = ""
            self._report_id = ""
            self._report_artifact_id = ""
            self._report_error = ""
            self._command_cache.clear()
            session = self._session_ref_locked()
            execution = FinalCodeExecutionService(
                self._launch_spec,
                process_host=self._process_host,
            )
            self._execution = execution
            self._execution_subscription = execution.subscribe(
                lambda event: self._on_execution_event(
                    session.session_id,
                    execution,
                    event,
                )
            )
        self._inspection_hub.register_session(
            session.session_id,
            self._inspection_channels(),
        )
        return session, self._snapshot(session)

    def get_state(self, session: RuntimeSessionRef) -> RuntimeStateSnapshot:
        with self._lock:
            self._require_session_locked(session)
            return self._snapshot_locked(self._session_ref_locked())

    def submit(
        self,
        session: RuntimeSessionRef,
        command: ControlCommandEnvelope,
    ) -> ControlAck:
        with self._command_lock:
            with self._lock:
                self._require_session_locked(session)
                fingerprint = self._command_fingerprint(command)
                cached = self._command_cache.get(command.command_id)
                if cached is not None:
                    cached_fingerprint, cached_ack = cached
                    if cached_fingerprint != fingerprint:
                        raise RuntimeControlError(
                            "command_id was reused for a different final-code command"
                        )
                    return cached_ack
                validate_command_route(
                    self.describe_target(),
                    command,
                    actual_state_revision=self._state_revision,
                )
                if command.payload:
                    raise RuntimeControlError("final-code commands accept no payload")
                execution = self._execution
                if execution is None:
                    raise RuntimeControlError("final-code execution is not attached")
                if command.capability_id == FINAL_CODE_START:
                    if self._start_guard is not None:
                        self._start_guard()
                    self._run_generation += 1
                    self._state = "starting"
                    self._error = ""
                    self._receipt = None
                    self._protocol_event_count = 0
                    self._report_status = ""
                    self._report_id = ""
                    self._report_artifact_id = ""
                    self._report_error = ""
                    operation = "start"
                elif command.capability_id == FINAL_CODE_STOP:
                    self._state = "stopping"
                    operation = "stop"
                else:
                    raise RuntimeControlError(
                        f"unsupported final-code capability: {command.capability_id}"
                    )
                self._state_revision += 1
                event, observers = self._new_event_locked("state.changed")
            self._dispatch_event(event, observers)
            try:
                if operation == "start":
                    execution.start()
                elif not execution.stop("workbench stop"):
                    raise RuntimeControlError(
                        "Final Code execution rejected a validated stop"
                    )
            except Exception as exc:
                self._record_operation_failure(session.session_id, exc)
                raise RuntimeControlError(str(exc)) from exc
            with self._lock:
                ack = ControlAck(
                    command_id=command.command_id,
                    correlation_id=command.correlation_id,
                    status=AckStatus.ACCEPTED,
                    resulting_state_revision=self._state_revision,
                )
                self._command_cache[command.command_id] = (fingerprint, ack)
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
            token = uuid.uuid4().hex
            self._observers[token] = observer
        return _ControlSubscription(self, token)

    def detach(self, session: RuntimeSessionRef) -> None:
        with self._lock:
            if (
                self._session_id is None
                and session.session_id == self._last_detached_session_id
            ):
                return
            self._require_session_locked(session)
            execution = self._execution
            subscription = self._execution_subscription
        if execution is not None:
            execution.close(timeout_seconds=30.0)
        if subscription is not None:
            subscription.close()
        with self._lock:
            self._require_session_locked(session)
            event, observers = self._new_event_locked("session.detached")
            detached_id = self._session_id
            self._session_id = None
            self._last_detached_session_id = detached_id
            self._observers.clear()
            self._command_cache.clear()
            self._execution = None
            self._execution_subscription = None
        self._dispatch_event(event, observers)
        self._inspection_hub.close_session(session.session_id)

    def close(self) -> None:
        with self._lock:
            if self._closed:
                return
            session = self._session_ref_locked() if self._session_id else None
        if session is not None:
            self.detach(session)
        with self._lock:
            self._closed = True

    def _on_execution_event(
        self,
        session_id: str,
        execution: FinalCodeExecutionService,
        event: FinalCodeExecutionEvent,
    ) -> None:
        with self._lock:
            if self._session_id != session_id or self._execution is not execution:
                return
        if event.kind is FinalCodeExecutionEventKind.OUTPUT:
            stream = event.stream
            if stream is None:
                return
            tail = (
                event.snapshot.stdout
                if stream is ProcessStream.STDOUT
                else event.snapshot.stderr
            )
            self._publish_inline(
                session_id,
                (
                    FINAL_CODE_STDOUT_CHANNEL
                    if stream is ProcessStream.STDOUT
                    else FINAL_CODE_STDERR_CHANNEL
                ),
                tail.to_document(),
            )
            return
        if event.kind is FinalCodeExecutionEventKind.PROTOCOL:
            message = event.protocol_message
            if message is None:
                return
            self._publish_inline(
                session_id,
                FINAL_CODE_PROTOCOL_CHANNEL,
                {
                    "event_count": event.snapshot.protocol_event_count,
                    "message_type": message.message_type,
                    "payload": dict(message.payload),
                },
            )
            self._apply_execution_state(session_id, event.snapshot)
            return
        self._apply_execution_state(session_id, event.snapshot)

    def _apply_execution_state(
        self,
        session_id: str,
        snapshot: FinalCodeExecutionSnapshot,
    ) -> None:
        with self._lock:
            if self._session_id != session_id:
                return
            changed = (
                snapshot.state != self._state
                or snapshot.run_generation != self._run_generation
                or snapshot.error != self._error
                or snapshot.receipt is not self._receipt
                or snapshot.protocol_event_count != self._protocol_event_count
            )
            self._state = snapshot.state
            self._run_generation = snapshot.run_generation
            self._error = snapshot.error
            self._receipt = snapshot.receipt
            self._protocol_event_count = snapshot.protocol_event_count
            if not changed:
                return
            self._state_revision += 1
            event, observers = self._new_event_locked("state.changed")
        receipt = snapshot.receipt
        if receipt is not None:
            self._publish_inline(
                session_id,
                FINAL_CODE_STDOUT_CHANNEL,
                snapshot.stdout.to_document(),
            )
            self._publish_inline(
                session_id,
                FINAL_CODE_STDERR_CHANNEL,
                snapshot.stderr.to_document(),
            )
            self._publish_inline(
                session_id,
                FINAL_CODE_RECEIPT_CHANNEL,
                _receipt_payload(receipt),
            )
        elif snapshot.state == ProcessTerminalState.FAILED.value and snapshot.error:
            self._publish_launch_failure(session_id, snapshot.error)
        self._dispatch_event(event, observers)
        self._publish_terminal_report(session_id, snapshot)

    def _publish_terminal_report(
        self,
        session_id: str,
        snapshot: FinalCodeExecutionSnapshot,
    ) -> None:
        publisher = self._report_publisher
        if publisher is None or snapshot.state in _ACTIVE_STATES or snapshot.state == "idle":
            return
        with self._lock:
            if (
                self._session_id != session_id
                or snapshot.run_generation <= self._reported_generation
            ):
                return
            self._reported_generation = snapshot.run_generation
        try:
            report, ref = publisher.publish(
                session_id=session_id,
                launch_spec=self._launch_spec,
                snapshot=snapshot,
            )
            payload = final_code_report_projection(report)
            self._publish_artifact(
                session_id,
                FINAL_CODE_REPORT_CHANNEL,
                ref,
                payload,
            )
        except Exception as exc:
            message = f"{type(exc).__name__}: {exc}"
            logger.exception("Final-code report publication failed")
            with self._lock:
                if self._session_id != session_id:
                    return
                self._report_error = message
                self._state_revision += 1
                event, observers = self._new_event_locked("report.failed")
            self._dispatch_event(event, observers)
            return
        with self._lock:
            if self._session_id != session_id:
                return
            self._report_status = report.status.value
            self._report_id = report.report_id
            self._report_artifact_id = ref.artifact_id
            self._report_error = ""
            self._state_revision += 1
            event, observers = self._new_event_locked("report.published")
        self._dispatch_event(event, observers)

    def _record_operation_failure(self, session_id: str, error: Exception) -> None:
        message = f"{type(error).__name__}: {error}"
        with self._lock:
            if self._session_id != session_id:
                return
            self._state = ProcessTerminalState.FAILED.value
            self._error = message
            self._state_revision += 1
            event, observers = self._new_event_locked("state.changed")
        self._publish_launch_failure(session_id, message)
        self._dispatch_event(event, observers)

    def _publish_launch_failure(self, session_id: str, message: str) -> None:
        self._publish_inline(
            session_id,
            FINAL_CODE_RECEIPT_CHANNEL,
            {
                "receipt": {},
                "issues": [
                    {
                        "severity": "error",
                        "code": "process.launch_failed",
                        "message": message,
                    }
                ],
            },
        )

    def _publish_inline(
        self,
        session_id: str,
        channel_id: str,
        payload: dict[str, object],
    ) -> None:
        with self._inspection_publish_lock:
            with self._lock:
                if self._session_id != session_id:
                    return
                sequence = self._inspection_sequence + 1
            try:
                self._inspection_hub.publish(
                    RuntimeChannelSample(
                        session_id=session_id,
                        channel_id=channel_id,
                        sequence=sequence,
                        inline_payload=payload,
                    )
                )
            except Exception:
                logger.exception(
                    "Final-code inspection publication failed for %s",
                    channel_id,
                )
            else:
                with self._lock:
                    if self._session_id == session_id:
                        self._inspection_sequence = sequence

    def _publish_artifact(
        self,
        session_id: str,
        channel_id: str,
        payload_ref: ArtifactPayloadRef,
        payload: dict[str, object],
    ) -> None:
        with self._inspection_publish_lock:
            with self._lock:
                if self._session_id != session_id:
                    return
                sequence = self._inspection_sequence + 1
            self._inspection_hub.publish(
                RuntimeChannelSample(
                    session_id=session_id,
                    channel_id=channel_id,
                    sequence=sequence,
                    payload_ref=payload_ref,
                    inline_payload=payload,
                )
            )
            with self._lock:
                if self._session_id == session_id:
                    self._inspection_sequence = sequence

    def _inspection_channels(self) -> tuple[RuntimeChannelDescriptor, ...]:
        channels = [
            RuntimeChannelDescriptor(
                channel_id=FINAL_CODE_STDOUT_CHANNEL,
                owner_id=FINAL_CODE_PROVIDER_ID,
                display_name="Final code · stdout",
                kind=RuntimeChannelKind.TEXT,
                schema_version="screph.process.text-tail.v1",
                durability=RuntimePayloadDurability.INLINE,
            ),
            RuntimeChannelDescriptor(
                channel_id=FINAL_CODE_STDERR_CHANNEL,
                owner_id=FINAL_CODE_PROVIDER_ID,
                display_name="Final code · stderr",
                kind=RuntimeChannelKind.TEXT,
                schema_version="screph.process.text-tail.v1",
                durability=RuntimePayloadDurability.INLINE,
            ),
            RuntimeChannelDescriptor(
                channel_id=FINAL_CODE_PROTOCOL_CHANNEL,
                owner_id=FINAL_CODE_PROVIDER_ID,
                display_name="Final code · protocol",
                kind=RuntimeChannelKind.TIMELINE_EVENT,
                schema_version="screph.process.protocol-event.v1",
                durability=RuntimePayloadDurability.INLINE,
            ),
            RuntimeChannelDescriptor(
                channel_id=FINAL_CODE_RECEIPT_CHANNEL,
                owner_id=FINAL_CODE_PROVIDER_ID,
                display_name="Final code · terminal receipt",
                kind=RuntimeChannelKind.TABLE,
                schema_version="screph.process.receipt.v1",
                durability=RuntimePayloadDurability.INLINE,
                problem_projection=RuntimeProblemProjection(
                    collection_field="issues",
                    default_severity="error",
                ),
            ),
        ]
        if self._report_publisher is not None:
            channels.append(
                RuntimeChannelDescriptor(
                    channel_id=FINAL_CODE_REPORT_CHANNEL,
                    owner_id=FINAL_CODE_PROVIDER_ID,
                    display_name="Final code · report",
                    kind=RuntimeChannelKind.TABLE,
                    schema_version="screph.runtime-session-report.v1",
                    durability=RuntimePayloadDurability.ARTIFACT,
                    problem_projection=RuntimeProblemProjection(
                        collection_field="issues",
                        default_severity="error",
                    ),
                )
            )
        return tuple(channels)

    def _snapshot(self, session: RuntimeSessionRef) -> RuntimeStateSnapshot:
        with self._lock:
            return self._snapshot_locked(session)

    def _snapshot_locked(self, session: RuntimeSessionRef) -> RuntimeStateSnapshot:
        receipt = self._receipt
        return RuntimeStateSnapshot(
            session=RuntimeSessionRef(
                target_instance_id=session.target_instance_id,
                session_id=session.session_id,
                state_revision=self._state_revision,
                backend_contract_version=session.backend_contract_version,
            ),
            state_schema_version=FINAL_CODE_STATE_SCHEMA,
            state={
                "state": self._state,
                "running": self._state in _ACTIVE_STATES,
                **self._identity_metadata(),
                "run_generation": self._run_generation,
                "protocol_event_count": self._protocol_event_count,
                "error": self._error,
                "terminal_state": receipt.state.value if receipt else "",
                "exit_code": receipt.exit_code if receipt else None,
                "duration_ms": receipt.duration_ms if receipt else None,
                "forced_termination": (
                    receipt.forced_termination if receipt else False
                ),
                "report_status": self._report_status,
                "report_id": self._report_id,
                "report_artifact_id": self._report_artifact_id,
                "report_error": self._report_error,
            },
        )

    def _identity_metadata(self) -> dict[str, object]:
        return {
            "project_id": self._project_id,
            "project_revision": self._project_revision,
            "subject_id": self._launch_spec.subject.subject_id,
            "subject_revision": self._launch_spec.subject.subject_revision,
            "subject_digest": self._launch_spec.subject.digest,
            "subject_path": self._launch_spec.subject.file_path,
            "executable": self._launch_spec.executable,
            "argv": self._launch_spec.argv,
            "cwd": self._launch_spec.cwd,
            "protocol_mode": self._launch_spec.protocol_mode.value,
            "inherited_environment": self._launch_spec.inherited_environment,
            "explicit_environment_keys": tuple(self._launch_spec.environment),
        }

    def _session_ref_locked(self) -> RuntimeSessionRef:
        if self._session_id is None:
            raise RuntimeControlError("final-code target has no attached session")
        return RuntimeSessionRef(
            target_instance_id=self._target_instance_id,
            session_id=self._session_id,
            state_revision=self._state_revision,
            backend_contract_version=CORE_CONTRACT_VERSION,
        )

    def _require_session_locked(self, session: RuntimeSessionRef) -> None:
        self._ensure_open_locked()
        if (
            self._session_id is None
            or session.session_id != self._session_id
            or session.target_instance_id != self._target_instance_id
            or session.backend_contract_version != CORE_CONTRACT_VERSION
        ):
            raise TargetIdentityMismatchError(
                "session is stale or belongs to another final-code target"
            )

    def _new_event_locked(
        self,
        event_type: str,
    ) -> tuple[RuntimeControlEvent, tuple[Callable, ...]]:
        self._event_sequence += 1
        event = RuntimeControlEvent(
            target_instance_id=self._target_instance_id,
            session_id=str(self._session_id),
            sequence=self._event_sequence,
            event_type=event_type,
            payload={
                "state": self._state,
                "state_revision": self._state_revision,
                "run_generation": self._run_generation,
            },
        )
        return event, tuple(self._observers.values())

    @staticmethod
    def _dispatch_event(event, observers) -> None:
        for observer in observers:
            try:
                observer(event)
            except Exception:
                logger.exception("Final-code control observer failed")

    def _unsubscribe(self, token: str) -> None:
        with self._lock:
            self._observers.pop(token, None)

    def _ensure_open_locked(self) -> None:
        if self._closed:
            raise RuntimeControlError("final-code backend is closed")

    @staticmethod
    def _command_fingerprint(command: ControlCommandEnvelope) -> tuple[Any, ...]:
        return (
            command.session.target_instance_id,
            command.session.session_id,
            command.capability_id,
            command.capability_version,
            command.expected_state_revision,
            command.correlation_id,
            tuple(sorted(dict(command.payload).items())),
        )


class FinalCodeRuntimeTargetProvider:
    def __init__(
        self,
        launch_spec: ProcessLaunchSpec | None = None,
        *,
        project_id: str | None = None,
        project_revision: str | None = None,
        blocking_reason: str | None = None,
        process_host: ControlledProcessHost | None = None,
        report_publisher: FinalCodeReportPublisher | None = None,
        scenario_service: FinalCodeScenarioProjectService | None = None,
        start_guard: Callable[[], None] | None = None,
    ) -> None:
        self._start_guard = start_guard
        if launch_spec is not None and not isinstance(launch_spec, ProcessLaunchSpec):
            raise TypeError("launch_spec must be a ProcessLaunchSpec")
        if launch_spec is not None:
            self._project_id = _required_text(project_id, "project_id")
            self._project_revision = _required_text(
                project_revision,
                "project_revision",
            )
        elif project_id is not None or project_revision is not None:
            raise ValueError(
                "project binding cannot be provided without a launch_spec"
            )
        else:
            self._project_id = ""
            self._project_revision = ""
        if launch_spec is not None and blocking_reason is not None:
            raise ValueError("blocking_reason cannot accompany a launch_spec")
        self._blocking_reason = (
            _required_text(blocking_reason, "blocking_reason")
            if blocking_reason is not None
            else ""
        )
        self._launch_spec = launch_spec
        self._process_host = process_host
        if report_publisher is not None and not isinstance(
            report_publisher,
            FinalCodeReportPublisher,
        ):
            raise TypeError("report_publisher must be a FinalCodeReportPublisher")
        if report_publisher is not None and launch_spec is None:
            raise ValueError("report_publisher requires a launch_spec")
        if scenario_service is not None and not isinstance(
            scenario_service,
            FinalCodeScenarioProjectService,
        ):
            raise TypeError(
                "scenario_service must be a FinalCodeScenarioProjectService"
            )
        if scenario_service is not None and launch_spec is None:
            raise ValueError("scenario_service requires a launch_spec")
        if scenario_service is not None and report_publisher is not None:
            raise ValueError(
                "scenario_service and report_publisher are mutually exclusive"
            )
        self._report_publisher = report_publisher
        self._scenario_service = scenario_service

    @property
    def provider_id(self) -> str:
        return FINAL_CODE_PROVIDER_ID

    def descriptors(
        self,
        context: RuntimeCatalogContext,
    ) -> tuple[RunInspectionTargetDescriptor, ...]:
        industrial = bool(self._launch_spec and self._launch_spec.subject.subject_id.startswith("industrial-package:"))
        mode_ids = ("industrial",) if industrial else ("general", "gui_automation", "industrial", "uav")
        mode_supported = context.program_mode in mode_ids
        bound = self._launch_spec is not None
        project_matches = bool(
            bound
            and context.project_id == self._project_id
            and context.project_revision == self._project_revision
        )
        selected_scenario_id = str(
            context.configuration_for(FINAL_CODE_TARGET_ID).get("scenario_id")
            or ""
        ).strip()
        scenario_ids: tuple[str, ...] = ()
        scenario_error = ""
        if self._scenario_service is not None:
            try:
                scenario_ids = tuple(
                    str(ref.metadata["scenario_id"])
                    for ref in self._scenario_service.list_refs(
                        project_id=self._project_id,
                        project_revision=self._project_revision,
                    )
                )
                if selected_scenario_id:
                    self._scenario_service.require_resolved(
                        self._scenario_service.ref_for_scenario_id(
                            selected_scenario_id
                        ),
                        launch_spec=self._launch_spec,
                        project_id=self._project_id,
                        project_revision=self._project_revision,
                    )
            except Exception as exc:
                scenario_error = f"{type(exc).__name__}: {exc}"
        elif selected_scenario_id:
            scenario_error = "Final Code scenario storage is unavailable"
        configured_scenario_ids = scenario_ids
        configured_scenario_labels = scenario_ids
        if (
            selected_scenario_id
            and selected_scenario_id not in scenario_ids
        ):
            configured_scenario_ids = (*scenario_ids, selected_scenario_id)
            configured_scenario_labels = (
                *scenario_ids,
                f"Unresolved — {selected_scenario_id}",
            )
        ready = (
            mode_supported
            and bound
            and project_matches
            and not scenario_error
        )
        if not mode_supported:
            blocking_reason = (
                f"Final code is unavailable in mode {context.program_mode}"
            )
        elif not bound:
            blocking_reason = self._blocking_reason or (
                "Open Runtime from one exact generated code artifact"
            )
        elif not project_matches:
            blocking_reason = (
                "Final-code project binding does not match the Runtime context"
            )
        elif scenario_error:
            blocking_reason = scenario_error
        else:
            blocking_reason = None
        metadata: dict[str, object] = {
            "actuation": industrial,
            "process_tree_containment": True,
            "durable_reporting": (
                self._report_publisher is not None
                or self._scenario_service is not None
            ),
            "scenario_authoring": self._scenario_service is not None,
            "scenario_id": selected_scenario_id,
            "scenario_count": len(scenario_ids),
        }
        if self._launch_spec is not None:
            metadata.update(
                {
                    "project_id": self._project_id,
                    "project_revision": self._project_revision,
                    "subject_id": self._launch_spec.subject.subject_id,
                    "subject_revision": self._launch_spec.subject.subject_revision,
                    "subject_digest": self._launch_spec.subject.digest,
                    "executable": self._launch_spec.executable,
                    "argv": self._launch_spec.argv,
                    "cwd": self._launch_spec.cwd,
                    "protocol_mode": self._launch_spec.protocol_mode.value,
                }
            )
        return (
            RunInspectionTargetDescriptor(
                target_id=FINAL_CODE_TARGET_ID,
                provider_id=self.provider_id,
                target_version=FINAL_CODE_TARGET_VERSION,
                display_name=translate("CodeIntegrationMessages", "Промышленная программа") if industrial else "Final code",
                description=(
                    "Run one exact generated code revision in a bounded "
                    "controlled process."
                ),
                mode_ids=mode_ids,
                risk_class=RuntimeRiskClass.PHYSICAL_CONTROL if industrial else RuntimeRiskClass.COMPUTE,
                channel_kinds=(
                    RuntimeChannelKind.TEXT,
                    RuntimeChannelKind.TIMELINE_EVENT,
                    RuntimeChannelKind.TABLE,
                ),
                actions=(
                    RuntimeCapabilityRef(
                        "start",
                        FINAL_CODE_START,
                        FINAL_CODE_CAPABILITY_VERSION,
                    ),
                    RuntimeCapabilityRef(
                        "stop",
                        FINAL_CODE_STOP,
                        FINAL_CODE_CAPABILITY_VERSION,
                    ),
                ),
                available=mode_supported,
                ready=ready,
                blocking_reason=blocking_reason,
                display_order=45,
                metadata=metadata,
                configuration_schema_ref=(
                    "screph.codegen.final-code.configuration.v1"
                    if self._scenario_service is not None
                    else ""
                ),
                configuration_schema=(
                    {
                        "type": "object",
                        "additionalProperties": False,
                        "properties": {
                            "scenario_id": {
                                "type": "string",
                                "title": translate("CodeIntegrationMessages", "Сценарий"),
                                "enum": ("", *configured_scenario_ids),
                                "x-enum-labels": (
                                    translate("CodeIntegrationMessages", "Preview — без assertions"),
                                    *configured_scenario_labels,
                                ),
                                "default": "",
                            }
                        },
                    }
                    if self._scenario_service is not None
                    else {}
                ),
            ),
        )

    def open_target(
        self,
        request: RuntimeOpenRequest,
        context: RuntimeCatalogContext,
    ) -> OwnedRuntimeTargetHandle:
        descriptor = self.descriptors(context)[0]
        if (
            request.target_id != FINAL_CODE_TARGET_ID
            or request.provider_id != self.provider_id
            or request.target_version != FINAL_CODE_TARGET_VERSION
        ):
            raise WorkbenchContractError("final-code target identity mismatch")
        if request.source is not None or request.subjects:
            raise WorkbenchContractError(
                "final-code target accepts only its owner-bound exact launch request"
            )
        configuration = dict(request.configuration)
        if set(configuration) - {"scenario_id"}:
            raise WorkbenchContractError(
                "final-code configuration contains unsupported fields"
            )
        scenario_id = str(configuration.get("scenario_id") or "").strip()
        if scenario_id and self._scenario_service is None:
            raise WorkbenchContractError(
                "Final Code scenario storage is unavailable"
            )
        if not descriptor.available or not descriptor.ready or self._launch_spec is None:
            raise WorkbenchTargetUnavailableError(
                descriptor.blocking_reason or "final-code target is unavailable"
            )
        if self._start_guard is not None:
            self._start_guard()
        hub = InProcessRuntimeInspectionHub()
        report_publisher = self._report_publisher
        if self._scenario_service is not None:
            if scenario_id:
                report_publisher = self._scenario_service.publisher_for(
                    self._scenario_service.ref_for_scenario_id(scenario_id),
                    launch_spec=self._launch_spec,
                    project_id=self._project_id,
                    project_revision=self._project_revision,
                )
            else:
                report_publisher = self._scenario_service.preview_publisher()
        backend = FinalCodeControlBackend(
            launch_spec=self._launch_spec,
            project_id=self._project_id,
            project_revision=self._project_revision,
            inspection_hub=hub,
            process_host=self._process_host,
            report_publisher=report_publisher,
            start_guard=self._start_guard,
        )
        client = InProcessRuntimeControlClient(backend, close_backend=True)

        def close_target() -> None:
            try:
                client.close()
            finally:
                hub.close()

        return OwnedRuntimeTargetHandle(
            descriptor=descriptor,
            control_client=client,
            inspection_port=hub,
            close_callback=close_target,
        )


def _receipt_payload(receipt: ProcessTerminalReceipt) -> dict[str, object]:
    document = receipt.to_document()
    document.pop("stdout_tail", None)
    document.pop("stderr_tail", None)
    issues = []
    if receipt.state is not ProcessTerminalState.COMPLETED:
        severity = (
            "info"
            if receipt.state is ProcessTerminalState.CANCELLED
            else "error"
        )
        issues.append(
            {
                "severity": severity,
                "code": f"process.{receipt.state.value}",
                "message": final_code_receipt_error(receipt) or receipt.state.value,
            }
        )
    return {"receipt": document, "issues": issues}


def _required_text(value: object, field_name: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{field_name} must be a non-empty string")
    return value.strip()


__all__ = [
    "FINAL_CODE_CAPABILITY_VERSION",
    "FINAL_CODE_PROTOCOL_CHANNEL",
    "FINAL_CODE_PROVIDER_ID",
    "FINAL_CODE_RECEIPT_CHANNEL",
    "FINAL_CODE_REPORT_CHANNEL",
    "FINAL_CODE_START",
    "FINAL_CODE_STDERR_CHANNEL",
    "FINAL_CODE_STDOUT_CHANNEL",
    "FINAL_CODE_STOP",
    "FINAL_CODE_TARGET_ID",
    "FINAL_CODE_TARGET_VERSION",
    "FinalCodeControlBackend",
    "FinalCodeRuntimeTargetProvider",
]
