"""Temporal video/live Run and inspect target owned by Screph CV."""

from __future__ import annotations

import hashlib
import json
import logging
import math
import threading
import uuid
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from pathlib import Path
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
    BoundedEphemeralPayloadRegistry,
    InProcessRuntimeInspectionHub,
    RuntimeChannelDescriptor,
    RuntimeChannelKind,
    RuntimeChannelSample,
    RuntimePayloadDurability,
    RuntimeProblemProjection,
)
from runtime.sources import (
    SourceFrame,
    SourceGap,
    SourceKind,
    SourceProvider,
    SourceSpec,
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

logger = logging.getLogger("screen_selector.cv.temporal.runtime_target")

TEMPORAL_STREAM_PROVIDER_ID = "screph.cv.temporal"
TEMPORAL_STREAM_TARGET_ID = "screph.cv.temporal_stream_preview"
TEMPORAL_STREAM_TARGET_VERSION = "1.0"
TEMPORAL_STREAM_START = "cv.temporal.stream.start"
TEMPORAL_STREAM_STOP = "cv.temporal.stream.stop"
TEMPORAL_STREAM_CAPABILITY_VERSION = "1.0"
TEMPORAL_STREAM_STATE_SCHEMA = "screph.cv.temporal-stream.state.v1"
TEMPORAL_STREAM_CONFIGURATION_SCHEMA = (
    "screph.cv.temporal-stream.configuration.v1"
)

TEMPORAL_STREAM_BASE_FRAME_CHANNEL = "temporal.stream.base_frame"
TEMPORAL_STREAM_TELEMETRY_CHANNEL = "temporal.stream.telemetry"
TEMPORAL_STREAM_ISSUES_CHANNEL = "temporal.stream.issues"
TEMPORAL_STREAM_EVIDENCE_CHANNEL = "temporal.stream.evidence"

MAX_TEMPORAL_RUNTIME_FRAME_BYTES = 64 * 1024 * 1024
MAX_TEMPORAL_INLINE_BYTES = 256 * 1024
_CONFIGURATION_FIELDS = frozenset(
    {"processor_id", "gap_policy", "processing_scale", "parameter_revision"}
)
_SUPPORTED_SOURCE_KINDS = (
    SourceKind.VIDEO,
    SourceKind.MONITOR,
    SourceKind.REGION,
    SourceKind.WINDOW,
)
_START_STATES = frozenset({"idle", "stopped", "finished", "error"})
_STOP_STATES = frozenset({"starting", "running", "stopping", "error"})
_ACTIVE_STATES = frozenset({"starting", "running", "stopping"})
_DETACH_TIMEOUT_SECONDS = 10.0


@dataclass(frozen=True, slots=True)
class _ResolvedTemporalConfiguration:
    processor_id: str
    gap_policy: str
    processing_scale: float
    parameter_revision: int
    descriptor: object


def _eligible_descriptors(registry: object | None) -> tuple[object, ...]:
    if registry is None:
        return ()
    getter = getattr(registry, "descriptors", None)
    if not callable(getter):
        raise TypeError("processor_registry must publish descriptors()")
    eligible = []
    for descriptor in tuple(getter()):
        capability = getattr(descriptor, "capability", None)
        if capability is None:
            continue
        if not bool(getattr(capability, "ready", False)):
            continue
        if "live" not in tuple(getattr(capability, "supported_scopes", ())):
            continue
        if tuple(getattr(capability, "required_seed_kinds", ())):
            continue
        processor_id = str(getattr(descriptor, "provider_id", "") or "").strip()
        if processor_id:
            eligible.append(descriptor)
    return tuple(
        sorted(
            eligible,
            key=lambda item: str(getattr(item, "provider_id", "")),
        )
    )


def _configuration_schema(registry: object | None) -> Mapping[str, Any]:
    processor_ids = tuple(
        str(getattr(item, "provider_id"))
        for item in _eligible_descriptors(registry)
    )
    return {
        "type": "object",
        "additionalProperties": False,
        "required": sorted(_CONFIGURATION_FIELDS),
        "properties": {
            "processor_id": {
                "type": "string",
                "title": "Temporal processor",
                "enum": list(processor_ids),
            },
            "gap_policy": {
                "type": "string",
                "title": "Gap policy",
                "enum": ["reset", "explicit_gap", "fail"],
                "default": "reset",
            },
            "processing_scale": {
                "type": "number",
                "title": "Processing scale",
                "minimum": 0.05,
                "maximum": 1.0,
                "multipleOf": 0.05,
                "default": 1.0,
            },
            "parameter_revision": {
                "type": "integer",
                "title": "Parameter revision",
                "minimum": 0,
                "maximum": 2_147_483_647,
                "default": 0,
            },
        },
    }


def _resolve_configuration(
    configuration: Mapping[str, Any],
    registry: object | None,
) -> _ResolvedTemporalConfiguration:
    if not isinstance(configuration, Mapping) or set(configuration) != (
        _CONFIGURATION_FIELDS
    ):
        raise WorkbenchContractError(
            "configure the exact Temporal processor, gap policy, scale and "
            "parameter revision"
        )
    processor_id = str(configuration["processor_id"] or "").strip()
    descriptors = {
        str(getattr(item, "provider_id")): item
        for item in _eligible_descriptors(registry)
    }
    descriptor = descriptors.get(processor_id)
    if descriptor is None:
        raise WorkbenchContractError(
            f"Temporal processor is unavailable for streaming: {processor_id!r}"
        )
    gap_policy = str(configuration["gap_policy"] or "").strip()
    capability = descriptor.capability
    if gap_policy not in tuple(capability.supported_gap_policies):
        raise WorkbenchContractError(
            f"Temporal processor does not support gap policy {gap_policy!r}"
        )
    processing_scale = configuration["processing_scale"]
    if (
        isinstance(processing_scale, bool)
        or not isinstance(processing_scale, (int, float))
        or not math.isfinite(float(processing_scale))
        or not 0.05 <= float(processing_scale) <= 1.0
    ):
        raise WorkbenchContractError("processing_scale must be in [0.05, 1.0]")
    parameter_revision = configuration["parameter_revision"]
    if (
        isinstance(parameter_revision, bool)
        or not isinstance(parameter_revision, int)
        or parameter_revision < 0
    ):
        raise WorkbenchContractError(
            "parameter_revision must be a non-negative integer"
        )
    capability.validate_request(
        params={},
        gap_policy=gap_policy,
        direction="forward",
        scope="live",
    )
    return _ResolvedTemporalConfiguration(
        processor_id=processor_id,
        gap_policy=gap_policy,
        processing_scale=float(processing_scale),
        parameter_revision=parameter_revision,
        descriptor=descriptor,
    )


def _output_channel_id(output_kind: str) -> str:
    digest = hashlib.sha256(str(output_kind).encode("utf-8")).hexdigest()[:24]
    return f"temporal.stream.output.{digest}"


def _output_channel_kind(schema: object) -> RuntimeChannelKind:
    preferred = str(
        getattr(getattr(schema, "preferred_presentation", ""), "value", "")
        or getattr(schema, "preferred_presentation", "")
    )
    if preferred == "plot":
        return RuntimeChannelKind.METRIC_SERIES
    if preferred in {"canvas", "trajectory"}:
        return RuntimeChannelKind.OVERLAY
    return RuntimeChannelKind.TABLE


def _portable_document(value: object, *, path: str, depth: int = 0) -> object:
    if depth > 16:
        raise ValueError(f"{path} exceeds the nesting limit")
    if value is None or isinstance(value, (str, bool, int)):
        return value
    if isinstance(value, float):
        if not math.isfinite(value):
            raise ValueError(f"{path} contains a non-finite number")
        return value
    if isinstance(value, Mapping):
        if any(not isinstance(key, str) for key in value):
            raise ValueError(f"{path} mapping keys must be strings")
        return {
            key: _portable_document(
                item,
                path=f"{path}.{key}",
                depth=depth + 1,
            )
            for key, item in value.items()
        }
    if isinstance(value, (tuple, list)):
        return [
            _portable_document(
                item,
                path=f"{path}[{index}]",
                depth=depth + 1,
            )
            for index, item in enumerate(value)
        ]
    scalar = getattr(value, "item", None)
    if callable(scalar):
        converted = scalar()
        if converted is not value:
            return _portable_document(converted, path=path, depth=depth + 1)
    raise ValueError(f"{path} contains unsupported {type(value).__name__}")


def _bounded_inline(value: Mapping[str, Any], *, path: str) -> Mapping[str, Any]:
    portable = _portable_document(value, path=path)
    if not isinstance(portable, Mapping):
        raise ValueError(f"{path} must be a mapping")
    encoded = json.dumps(
        portable,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    ).encode("utf-8")
    if len(encoded) > MAX_TEMPORAL_INLINE_BYTES:
        raise ValueError(
            f"{path} exceeds inline budget: {len(encoded)} > "
            f"{MAX_TEMPORAL_INLINE_BYTES}"
        )
    return portable


def _terminal_issue_payload(outcome: object) -> Mapping[str, Any]:
    """Project as many owner issues as fit without hiding durable evidence."""

    issues = tuple(getattr(outcome, "issues", ()) or ())
    run_id = str(getattr(outcome, "run_id", "") or "")
    status_value = getattr(getattr(outcome, "status", None), "value", "")
    rows: list[dict[str, Any]] = []
    for issue in issues:
        row = {
            "code": str(issue.code),
            "message": str(issue.message),
            "sequence_number": issue.sequence_number,
            "severity": str(issue.severity),
            "evidence_ref": str(issue.evidence_ref),
        }
        candidate = {
            "run_id": run_id,
            "status": str(status_value),
            "issue_count": len(issues),
            "published_issue_count": len(rows) + 1,
            "truncated": len(rows) + 1 < len(issues),
            "issues": [*rows, row],
        }
        try:
            _bounded_inline(candidate, path="terminal_issues")
        except ValueError:
            break
        rows.append(row)
    return _bounded_inline(
        {
            "run_id": run_id,
            "status": str(status_value),
            "issue_count": len(issues),
            "published_issue_count": len(rows),
            "truncated": len(rows) < len(issues),
            "issues": rows,
        },
        path="terminal_issues",
    )


def _observation_inline_payload(
    observation: object,
    *,
    output_kind: str,
    observation_count: int,
) -> tuple[Mapping[str, Any], bool]:
    source_frame_ref = observation.source_frame_ref.to_dict()
    payload = dict(getattr(observation, "payload", {}) or {})
    document = {
        "sequence_number": int(getattr(observation, "sequence_number")),
        "source_frame_ref": source_frame_ref,
        "output_kind": output_kind,
        "empty": bool(getattr(observation, "empty", False)),
        "payload": payload,
        "observations_published": observation_count,
        "projection": {
            "truncated": False,
            "durable_owner": "screph.cv.temporal_store",
        },
    }
    try:
        return (
            _bounded_inline(
                document,
                path=f"observation[{document['sequence_number']}]",
            ),
            False,
        )
    except ValueError as exc:
        keys = tuple(
            sorted(str(key) for key in payload if isinstance(key, str))
        )
        summary = {
            "sequence_number": document["sequence_number"],
            "source_frame_ref": source_frame_ref,
            "output_kind": output_kind,
            "empty": document["empty"],
            "payload": {},
            "observations_published": observation_count,
            "projection": {
                "truncated": True,
                "reason": str(exc)[:1024],
                "payload_keys": keys,
                "durable_owner": "screph.cv.temporal_store",
            },
        }
        return (
            _bounded_inline(
                summary,
                path=f"observation[{document['sequence_number']}].summary",
            ),
            True,
        )


def _validated_run_service_store_root(run_service: object) -> Path:
    if not callable(getattr(run_service, "execute", None)):
        raise TypeError("run_service must publish execute()")
    try:
        raw_root = run_service.store_root
    except Exception as exc:
        raise ValueError(
            "Temporal Result Store service must publish store_root"
        ) from exc
    root = Path(raw_root)
    if not root.is_absolute():
        raise ValueError("Temporal Result Store root must be absolute")
    return root.resolve(strict=False)


def _validated_project_binding(project_binding: object) -> object:
    from screen_selector.cv.temporal.contracts import TemporalProjectBinding

    if not isinstance(project_binding, TemporalProjectBinding):
        raise TypeError(
            "project_binding must be an exact TemporalProjectBinding"
        )
    return project_binding


class _ControlSubscription:
    def __init__(self, backend: "TemporalStreamControlBackend", token: str):
        self._backend = backend
        self._token = token
        self._closed = False

    def close(self) -> None:
        if self._closed:
            return
        self._closed = True
        self._backend._unsubscribe(self._token)


class TemporalStreamControlBackend:
    """Own one source-to-SequentialTemporalRunner preview session."""

    def __init__(
        self,
        *,
        source_provider: SourceProvider,
        source_spec: SourceSpec,
        processor_registry: object,
        run_service: object,
        project_binding: object,
        configuration: _ResolvedTemporalConfiguration,
        inspection_hub: InProcessRuntimeInspectionHub,
        target_instance_id: str | None = None,
    ) -> None:
        if not isinstance(source_provider, SourceProvider):
            raise TypeError("source_provider must implement SourceProvider")
        if not isinstance(source_spec, SourceSpec):
            raise TypeError("source_spec must be a SourceSpec")
        if not isinstance(configuration, _ResolvedTemporalConfiguration):
            raise TypeError("configuration is invalid")
        if not callable(getattr(processor_registry, "create", None)):
            raise TypeError("processor_registry must publish create()")
        store_root = _validated_run_service_store_root(run_service)
        project_binding = _validated_project_binding(project_binding)
        if not isinstance(inspection_hub, InProcessRuntimeInspectionHub):
            raise TypeError("inspection_hub must be an inspection hub")
        self._source_provider = source_provider
        self._source_spec = source_spec
        self._processor_registry = processor_registry
        self._run_service = run_service
        self._store_root = store_root
        self._project_binding = project_binding
        self._configuration = configuration
        self._inspection_hub = inspection_hub
        self._target_instance_id = (
            target_instance_id or f"temporal-stream-{uuid.uuid4().hex}"
        )
        self._session_id: str | None = None
        self._last_detached_session_id: str | None = None
        self._state = "idle"
        self._state_revision = 0
        self._event_sequence = 0
        self._inspection_sequence = 0
        self._error = ""
        self._run_id = ""
        self._outcome_status = ""
        self._frames_published = 0
        self._observations_published = 0
        self._observation_projections_truncated = 0
        self._source_gaps = 0
        self._visited_count = 0
        self._requested_count = 0
        self._issue_count = 0
        self._terminal_receipt = False
        self._evidence_revision = ""
        self._runtime_frame_refs: dict[int, object] = {}
        self._worker: threading.Thread | None = None
        self._reader = None
        self._cancellation = None
        self._stop_requested = threading.Event()
        self._cleanup_retry = threading.Event()
        self._observers: dict[str, Callable[[RuntimeControlEvent], None]] = {}
        self._command_cache: dict[str, tuple[tuple[Any, ...], ControlAck]] = {}
        self._lock = threading.RLock()
        self._closed = False
        self._output_schemas = {
            str(schema.output_kind): schema
            for schema in tuple(configuration.descriptor.output_schemas)
        }

    def describe_target(self) -> RuntimeTargetDescriptor:
        with self._lock:
            state = self._state
            start_available = (
                state in _START_STATES
                and self._worker is None
                and self._reader is None
            )
            stop_available = state in _STOP_STATES and self._worker is not None
            return RuntimeTargetDescriptor(
                target_kind=TEMPORAL_STREAM_TARGET_ID,
                target_instance_id=self._target_instance_id,
                owner_id=TEMPORAL_STREAM_PROVIDER_ID,
                display_name="Temporal video/live Preview",
                state_schema_version=TEMPORAL_STREAM_STATE_SCHEMA,
                capabilities=(
                    ControlCapabilityDescriptor(
                        capability_id=TEMPORAL_STREAM_START,
                        version=TEMPORAL_STREAM_CAPABILITY_VERSION,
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
                            "preview_only": True,
                            "actuation": False,
                            "persists_owner_result": True,
                        },
                        available=start_available,
                        unavailable_reason=(
                            None
                            if start_available
                            else f"start is unavailable while target is {state}"
                        ),
                    ),
                    ControlCapabilityDescriptor(
                        capability_id=TEMPORAL_STREAM_STOP,
                        version=TEMPORAL_STREAM_CAPABILITY_VERSION,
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
                            "closes_source": True,
                            "cancels_temporal_runner": True,
                        },
                        available=stop_available,
                        unavailable_reason=(
                            None
                            if stop_available
                            else f"stop is unavailable while target is {state}"
                        ),
                    ),
                ),
                metadata={
                    "preview_only": True,
                    "runner_owner": "screph.cv.temporal.sequential.v1",
                    "result_owner": "screph.cv.temporal_store",
                    "source_id": self._source_spec.source_id,
                    "source_revision": self._source_spec.source_revision,
                    "processor_id": self._configuration.processor_id,
                },
            )

    def attach(self) -> tuple[RuntimeSessionRef, RuntimeStateSnapshot]:
        with self._lock:
            self._ensure_open_locked()
            if self._session_id is not None:
                raise RuntimeControlError("Temporal stream target is already attached")
            self._session_id = uuid.uuid4().hex
            self._last_detached_session_id = None
            self._state = "idle"
            self._state_revision = 0
            self._event_sequence = 0
            self._inspection_sequence = 0
            self._reset_result_state_locked()
            self._command_cache.clear()
            self._stop_requested.clear()
            session = self._session_ref_locked()
            channels = self._inspection_channels()
        try:
            self._inspection_hub.register_session(session.session_id, channels)
        except Exception:
            with self._lock:
                self._session_id = None
            raise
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
        thread_to_start = None
        cancellation = None
        reader_to_stop = None
        event = None
        observers: tuple[Callable[[RuntimeControlEvent], None], ...] = ()
        with self._lock:
            self._require_session_locked(session)
            fingerprint = self._command_fingerprint(command)
            cached = self._command_cache.get(command.command_id)
            if cached is not None:
                cached_fingerprint, ack = cached
                if cached_fingerprint != fingerprint:
                    raise RuntimeControlError(
                        "command_id was reused for another Temporal stream command"
                    )
                return ack
            validate_command_route(
                self.describe_target(),
                command,
                actual_state_revision=self._state_revision,
            )
            if command.payload:
                raise RuntimeControlError("Temporal stream commands accept no payload")
            if command.capability_id == TEMPORAL_STREAM_START:
                from screen_selector.cv.temporal.runner import (
                    TemporalCancellationToken,
                )

                self._stop_requested.clear()
                self._cleanup_retry.clear()
                self._reset_result_state_locked()
                self._run_id = f"runtime_{uuid.uuid4().hex}"
                self._cancellation = TemporalCancellationToken()
                self._state = "starting"
                self._state_revision += 1
                event, observers = self._new_event_locked("state.changed")
                thread_to_start = threading.Thread(
                    target=self._run_temporal_stream,
                    name=f"runtime-temporal-{session.session_id[:8]}",
                    daemon=True,
                )
                self._worker = thread_to_start
                ack = ControlAck(
                    command_id=command.command_id,
                    correlation_id=command.correlation_id,
                    status=AckStatus.ACCEPTED,
                    resulting_state_revision=self._state_revision,
                )
            elif command.capability_id == TEMPORAL_STREAM_STOP:
                self._stop_requested.set()
                self._cleanup_retry.set()
                self._state = "stopping"
                self._state_revision += 1
                event, observers = self._new_event_locked("state.changed")
                cancellation = self._cancellation
                reader_to_stop = self._reader
                ack = ControlAck(
                    command_id=command.command_id,
                    correlation_id=command.correlation_id,
                    status=AckStatus.ACCEPTED,
                    resulting_state_revision=self._state_revision,
                )
            else:
                raise RuntimeControlError(
                    f"unsupported Temporal stream capability: {command.capability_id}"
                )
            self._command_cache[command.command_id] = (fingerprint, ack)
        self._dispatch_event(event, observers)
        if reader_to_stop is not None:
            reader_to_stop.request_stop("user_stop")
        if cancellation is not None:
            cancellation.cancel()
        if thread_to_start is not None:
            with self._lock:
                # A synchronous starting observer can detach the reservation.
                if (
                    self._worker is not thread_to_start
                    or self._session_id != session.session_id
                ):
                    return ack
                try:
                    thread_to_start.start()
                except Exception as exc:
                    if thread_to_start.ident is None and not thread_to_start.is_alive():
                        self._worker = None
                        self._cancellation = None
                    self._stop_requested.set()
                    self._cleanup_retry.set()
                    self._state = "error"
                    self._error = (
                        f"Temporal worker start failed: {type(exc).__name__}: {exc}"
                    )
                    self._state_revision += 1
                    event, observers = self._new_event_locked("state.changed")
                    ack = ControlAck(
                        command_id=command.command_id,
                        correlation_id=command.correlation_id,
                        status=AckStatus.FAILED,
                        resulting_state_revision=self._state_revision,
                        diagnostics={"error": self._error},
                    )
                    self._command_cache[command.command_id] = (fingerprint, ack)
                else:
                    event = None
            if event is not None:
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
            self._stop_requested.set()
            self._cleanup_retry.set()
            cancellation = self._cancellation
            reader = self._reader
            worker = self._worker
            if worker is not None and worker.ident is None:
                self._worker = None
                worker = None
            on_owner = worker is threading.current_thread()
        if reader is not None:
            reader.request_stop("session_detach")
        if cancellation is not None:
            cancellation.cancel()
        if on_owner:
            raise RuntimeControlError(
                "Temporal stream cannot synchronously detach from its reader callback"
            )
        if worker is not None and worker is not threading.current_thread():
            worker.join(timeout=_DETACH_TIMEOUT_SECONDS)
            if worker.is_alive():
                raise RuntimeControlError(
                    "Temporal stream worker did not stop within detach deadline"
                )
        with self._lock:
            self._require_session_locked(session)
            if self._worker is not None or (
                self._reader is not None and not self._reader.cleanup_complete
            ):
                raise RuntimeControlError("Temporal stream source cleanup is incomplete")
            event, observers = self._new_event_locked("session.detached")
            detached_id = self._session_id
            self._session_id = None
            self._last_detached_session_id = detached_id
            self._observers.clear()
            self._command_cache.clear()
            self._worker = None
            self._reader = None
            self._cancellation = None
            self._runtime_frame_refs.clear()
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

    @property
    def cleanup_complete(self) -> bool:
        with self._lock:
            return self._worker is None and self._reader is None

    def _run_temporal_stream(self) -> None:
        session_id = ""
        reader = None
        terminal_state = "finished"
        error = ""
        outcome = None
        try:
            with self._lock:
                if self._session_id is None:
                    return
                session_id = self._session_id
                run_id = self._run_id
                cancellation = self._cancellation
            if cancellation is None:
                raise RuntimeError("Temporal cancellation boundary is unavailable")
            from screen_selector.capture.application.source_temporal_reader import (
                SourceTemporalFrameReader,
            )
            from screen_selector.capture.application.temporal_reader import (
                TemporalInputSnapshot,
                TemporalReadSpec,
            )
            from screen_selector.cv.temporal.contracts import TemporalRunSpec

            snapshot = TemporalInputSnapshot(
                f"runtime_stream_{run_id}",
                (),
            )
            reader = SourceTemporalFrameReader(
                source_provider=self._source_provider,
                source_spec=self._source_spec,
                session_id=session_id,
                frame_callback=self._publish_source_frame,
                gap_callback=self._publish_source_gap,
            )
            read_spec = TemporalReadSpec(snapshot, reader.implementation_id)
            run_spec = TemporalRunSpec(
                run_id=run_id,
                processor_id=self._configuration.processor_id,
                input_snapshot=snapshot,
                params={},
                gap_policy=self._configuration.gap_policy,
                scope="live",
                parameter_revision=self._configuration.parameter_revision,
                direction="forward",
                source_verification={
                    "source_id": self._source_spec.source_id,
                    "source_kind": self._source_spec.kind.value,
                    "source_ref": self._source_spec.source_ref,
                    "source_revision": self._source_spec.source_revision,
                    "coordinate_space_revision": (
                        self._source_spec.coordinate_space.revision
                    ),
                    "verification_level": "runtime_source_per_packet_identity",
                },
                processing_scale=self._configuration.processing_scale,
                execution_definition={
                    "kind": "runtime_workbench_temporal_stream",
                    "target_version": TEMPORAL_STREAM_TARGET_VERSION,
                },
                project_binding=self._project_binding,
                capability_plan=self._configuration.descriptor.capability.to_dict(),
            )
            with self._lock:
                if self._session_id != session_id:
                    return
                self._reader = reader
                if self._stop_requested.is_set():
                    cancellation.cancel()
                    terminal_state = "stopped"
                else:
                    self._state = "running"
                    self._state_revision += 1
                    event, observers = self._new_event_locked("state.changed")
            if terminal_state == "finished":
                self._dispatch_event(event, observers)
                if self._stop_requested.is_set():
                    terminal_state = "stopped"
                else:
                    processor = self._processor_registry.create(
                        self._configuration.processor_id
                    )
                    outcome = self._run_service.execute(
                        run_spec=run_spec,
                        reader=reader,
                        read_spec=read_spec,
                        processor=processor,
                        cancellation=cancellation,
                        progress_callback=self._publish_progress,
                        observation_callback=self._publish_observation,
                    )
                    self._publish_terminal_evidence(outcome)
                    outcome_status = str(outcome.status.value)
                    if outcome_status == "cancelled" or self._stop_requested.is_set():
                        terminal_state = "stopped"
                    elif outcome_status == "failed":
                        terminal_state = "error"
                        error = self._outcome_error(outcome)
        except Exception as exc:
            if self._stop_requested.is_set():
                terminal_state = "stopped"
            else:
                terminal_state = "error"
                error = f"{type(exc).__name__}: {exc}"
                logger.exception("Temporal Runtime stream failed")
        finally:
            if reader is not None:
                source_error = error
                while True:
                    # Requests received during close remain set for the next
                    # attempt. Never clear a retry after the failed close.
                    self._cleanup_retry.clear()
                    try:
                        reader.close(terminal_state)
                        if reader.cleanup_complete is not True:
                            raise RuntimeError("Temporal source cleanup is incomplete")
                        break
                    except Exception as exc:
                        logger.exception("Failed to close Temporal Runtime source reader")
                        close_error = f"Source close failed: {type(exc).__name__}: {exc}"
                        error = (
                            f"{source_error}; {close_error}"
                            if source_error else close_error
                        )
                        with self._lock:
                            self._reader = reader
                            self._state = "error"
                            self._error = error
                            self._state_revision += 1
                            event, observers = self._new_event_locked("state.changed")
                        self._dispatch_event(event, observers)
                        self._cleanup_retry.wait()
                        if self._stop_requested.is_set():
                            terminal_state = "stopped"
                        error = source_error
            with self._lock:
                if self._session_id != session_id:
                    return
                if outcome is not None:
                    self._outcome_status = str(outcome.status.value)
                    self._visited_count = int(outcome.visited_count)
                    self._requested_count = int(outcome.requested_count)
                    self._issue_count = len(tuple(outcome.issues))
                    self._terminal_receipt = True
                self._reader = None
                self._worker = None
                self._cancellation = None
                self._state = terminal_state
                self._error = error
                self._state_revision += 1
                event, observers = self._new_event_locked("state.changed")
            self._dispatch_event(event, observers)

    def _publish_source_frame(self, frame: SourceFrame) -> None:
        handle = self._inspection_hub.payload_registry.publish(
            session_id=frame.frame_ref.session_id,
            channel_id=TEMPORAL_STREAM_BASE_FRAME_CHANNEL,
            payload=frame.pixels,
            media_type="application/x-screph-bgra8",
            frame_ref=frame.frame_ref,
        )
        with self._lock:
            self._runtime_frame_refs[frame.frame_ref.sequence] = frame.frame_ref
            self._frames_published += 1
            frame_count = self._frames_published
        self._inspection_hub.publish(
            RuntimeChannelSample(
                session_id=frame.frame_ref.session_id,
                channel_id=TEMPORAL_STREAM_BASE_FRAME_CHANNEL,
                sequence=self._next_inspection_sequence(),
                frame_ref=frame.frame_ref,
                payload_ref=handle,
                inline_payload={
                    "width": frame.width,
                    "height": frame.height,
                    "stride": frame.stride,
                    "pixel_format": frame.pixel_format,
                    "frame_count": frame_count,
                },
            )
        )

    def _publish_source_gap(self, gap: SourceGap) -> None:
        with self._lock:
            self._source_gaps += 1
            gap_count = self._source_gaps
        self._inspection_hub.publish(
            RuntimeChannelSample(
                session_id=gap.session_id,
                channel_id=TEMPORAL_STREAM_TELEMETRY_CHANNEL,
                sequence=self._next_inspection_sequence(),
                inline_payload={
                    "gap_sequence": gap.sequence,
                    "gap_reason": gap.reason,
                    "gap_detail": gap.detail,
                    "source_gaps": gap_count,
                },
            )
        )

    def _publish_observation(self, observation: object) -> None:
        output_kind = str(getattr(observation, "output_kind", "") or "")
        schema = self._output_schemas.get(output_kind)
        if schema is None:
            raise RuntimeError(
                f"Temporal processor emitted undeclared output kind {output_kind!r}"
            )
        sequence_number = int(getattr(observation, "sequence_number"))
        with self._lock:
            frame_ref = self._runtime_frame_refs.get(sequence_number)
            observation_count = self._observations_published + 1
        if frame_ref is None:
            raise RuntimeError(
                "Temporal observation has no exact Runtime frame alignment: "
                f"sequence={sequence_number}"
            )
        payload, truncated = _observation_inline_payload(
            observation,
            output_kind=output_kind,
            observation_count=observation_count,
        )
        self._inspection_hub.publish(
            RuntimeChannelSample(
                session_id=frame_ref.session_id,
                channel_id=_output_channel_id(output_kind),
                sequence=self._next_inspection_sequence(),
                frame_ref=frame_ref,
                inline_payload=payload,
            )
        )
        with self._lock:
            self._observations_published = observation_count
            if truncated:
                self._observation_projections_truncated += 1

    def _publish_progress(self, visited: int, requested: int) -> None:
        with self._lock:
            session_id = self._session_id
            frames = self._frames_published
            observations = self._observations_published
            gaps = self._source_gaps
            self._visited_count = int(visited)
            self._requested_count = int(requested)
        if session_id is None:
            return
        self._inspection_hub.publish(
            RuntimeChannelSample(
                session_id=session_id,
                channel_id=TEMPORAL_STREAM_TELEMETRY_CHANNEL,
                sequence=self._next_inspection_sequence(),
                inline_payload={
                    "visited_count": int(visited),
                    "requested_count": int(requested),
                    "frames_published": frames,
                    "observations_published": observations,
                    "source_gaps": gaps,
                },
            )
        )

    def _publish_terminal_evidence(self, outcome: object) -> None:
        from screen_selector.cv.result_store.runtime_evidence_adapter import (
            build_temporal_run_evidence_ref,
        )

        evidence_ref = build_temporal_run_evidence_ref(
            self._store_root,
            str(outcome.run_id),
        )
        issue_payload = _terminal_issue_payload(outcome)
        session_id = self._required_session_id()
        try:
            self._inspection_hub.publish(
                RuntimeChannelSample(
                    session_id=session_id,
                    channel_id=TEMPORAL_STREAM_ISSUES_CHANNEL,
                    sequence=self._next_inspection_sequence(),
                    inline_payload=issue_payload,
                )
            )
        except Exception:
            logger.exception(
                "Temporal Runtime issue projection failed; durable owner "
                "evidence remains authoritative"
            )
        artifact_ref = ArtifactPayloadRef(
            owner_id=evidence_ref.owner_id,
            artifact_id=evidence_ref.run_id,
            artifact_revision=evidence_ref.commit_revision,
            digest=evidence_ref.commit_revision,
            schema_version="screph.cv.temporal-run.v1",
            media_type="application/vnd.screph.temporal-run+json",
            metadata={
                "store_root": evidence_ref.store_root,
                "preview_only": True,
            },
        )
        self._inspection_hub.publish(
            RuntimeChannelSample(
                session_id=session_id,
                channel_id=TEMPORAL_STREAM_EVIDENCE_CHANNEL,
                sequence=self._next_inspection_sequence(),
                payload_ref=artifact_ref,
                inline_payload={
                    "run_id": evidence_ref.run_id,
                    "commit_revision": evidence_ref.commit_revision,
                    "owner_id": evidence_ref.owner_id,
                },
            )
        )
        with self._lock:
            self._evidence_revision = evidence_ref.commit_revision

    def _inspection_channels(self) -> tuple[RuntimeChannelDescriptor, ...]:
        channels = [
            RuntimeChannelDescriptor(
                channel_id=TEMPORAL_STREAM_BASE_FRAME_CHANNEL,
                owner_id=TEMPORAL_STREAM_PROVIDER_ID,
                display_name="Temporal source frame",
                kind=RuntimeChannelKind.BASE_FRAME,
                schema_version="screph.bgra-frame.v1",
                durability=RuntimePayloadDurability.EPHEMERAL,
                coordinate_space=(
                    self._source_spec.coordinate_space.coordinate_space_id
                ),
            )
        ]
        for output_kind, schema in self._output_schemas.items():
            schema_coordinate_space = str(
                getattr(schema, "coordinate_space", "") or ""
            )
            channels.append(
                RuntimeChannelDescriptor(
                    channel_id=_output_channel_id(output_kind),
                    owner_id=TEMPORAL_STREAM_PROVIDER_ID,
                    display_name=output_kind,
                    kind=_output_channel_kind(schema),
                    schema_version=str(schema.schema_version),
                    durability=RuntimePayloadDurability.INLINE,
                    stage_id=self._configuration.processor_id,
                    coordinate_space=(
                        self._source_spec.coordinate_space.coordinate_space_id
                        if schema_coordinate_space == "source_image_px"
                        else schema_coordinate_space
                    ),
                    metadata={
                        "output_kind": output_kind,
                        "alignment": str(schema.alignment.value),
                        "clock_domain": str(schema.clock_domain),
                        "owner_coordinate_space": schema_coordinate_space,
                    },
                )
            )
        channels.extend(
            (
                RuntimeChannelDescriptor(
                    channel_id=TEMPORAL_STREAM_TELEMETRY_CHANNEL,
                    owner_id=TEMPORAL_STREAM_PROVIDER_ID,
                    display_name="Temporal stream telemetry",
                    kind=RuntimeChannelKind.METRIC_SERIES,
                    schema_version="screph.cv.temporal-stream.telemetry.v1",
                    durability=RuntimePayloadDurability.INLINE,
                ),
                RuntimeChannelDescriptor(
                    channel_id=TEMPORAL_STREAM_ISSUES_CHANNEL,
                    owner_id=TEMPORAL_STREAM_PROVIDER_ID,
                    display_name="Temporal run issues",
                    kind=RuntimeChannelKind.TABLE,
                    schema_version="screph.cv.temporal-stream.issues.v1",
                    durability=RuntimePayloadDurability.INLINE,
                    problem_projection=RuntimeProblemProjection(
                        collection_field="issues",
                    ),
                ),
                RuntimeChannelDescriptor(
                    channel_id=TEMPORAL_STREAM_EVIDENCE_CHANNEL,
                    owner_id=TEMPORAL_STREAM_PROVIDER_ID,
                    display_name="Temporal Result Store evidence",
                    kind=RuntimeChannelKind.ARTIFACT,
                    schema_version="screph.cv.temporal-run-ref.v1",
                    durability=RuntimePayloadDurability.ARTIFACT,
                ),
            )
        )
        return tuple(channels)

    def _next_inspection_sequence(self) -> int:
        with self._lock:
            self._inspection_sequence += 1
            return self._inspection_sequence

    def _snapshot(self, session: RuntimeSessionRef) -> RuntimeStateSnapshot:
        with self._lock:
            return self._snapshot_locked(session)

    def _snapshot_locked(self, session: RuntimeSessionRef) -> RuntimeStateSnapshot:
        return RuntimeStateSnapshot(
            session=RuntimeSessionRef(
                target_instance_id=session.target_instance_id,
                session_id=session.session_id,
                state_revision=self._state_revision,
                backend_contract_version=session.backend_contract_version,
            ),
            state_schema_version=TEMPORAL_STREAM_STATE_SCHEMA,
            state={
                "state": self._state,
                "running": self._state in _ACTIVE_STATES,
                "cleanup_complete": self._worker is None and self._reader is None,
                "preview_only": True,
                "run_id": self._run_id,
                "outcome_status": self._outcome_status,
                "source_id": self._source_spec.source_id,
                "source_kind": self._source_spec.kind.value,
                "source_revision": self._source_spec.source_revision,
                "processor_id": self._configuration.processor_id,
                "gap_policy": self._configuration.gap_policy,
                "processing_scale": self._configuration.processing_scale,
                "frames_published": self._frames_published,
                "observations_published": self._observations_published,
                "observation_projections_truncated": (
                    self._observation_projections_truncated
                ),
                "source_gaps": self._source_gaps,
                "visited_count": self._visited_count,
                "requested_count": self._requested_count,
                "issue_count": self._issue_count,
                "terminal_receipt": self._terminal_receipt,
                "evidence_revision": self._evidence_revision,
                "error": self._error,
            },
        )

    def _session_ref_locked(self) -> RuntimeSessionRef:
        if self._session_id is None:
            raise RuntimeControlError("Temporal stream target has no session")
        return RuntimeSessionRef(
            target_instance_id=self._target_instance_id,
            session_id=self._session_id,
            state_revision=self._state_revision,
            backend_contract_version=CORE_CONTRACT_VERSION,
        )

    def _required_session_id(self) -> str:
        with self._lock:
            if self._session_id is None:
                raise RuntimeControlError("Temporal stream target has no session")
            return self._session_id

    def _require_session_locked(self, session: RuntimeSessionRef) -> None:
        self._ensure_open_locked()
        if (
            self._session_id is None
            or session.session_id != self._session_id
            or session.target_instance_id != self._target_instance_id
            or session.backend_contract_version != CORE_CONTRACT_VERSION
        ):
            raise TargetIdentityMismatchError(
                "session is stale or belongs to another Temporal stream target"
            )

    def _new_event_locked(
        self,
        event_type: str,
    ) -> tuple[RuntimeControlEvent, tuple[Callable[[RuntimeControlEvent], None], ...]]:
        self._event_sequence += 1
        event = RuntimeControlEvent(
            target_instance_id=self._target_instance_id,
            session_id=str(self._session_id),
            sequence=self._event_sequence,
            event_type=event_type,
            payload={
                "state": self._state,
                "state_revision": self._state_revision,
                "run_id": self._run_id,
            },
        )
        return event, tuple(self._observers.values())

    @staticmethod
    def _dispatch_event(event, observers) -> None:
        for observer in observers:
            try:
                observer(event)
            except Exception:
                logger.exception("Temporal Runtime control observer failed")

    def _unsubscribe(self, token: str) -> None:
        with self._lock:
            self._observers.pop(token, None)

    def _ensure_open_locked(self) -> None:
        if self._closed:
            raise RuntimeControlError("Temporal stream backend is closed")

    def _reset_result_state_locked(self) -> None:
        self._error = ""
        self._run_id = ""
        self._outcome_status = ""
        self._frames_published = 0
        self._observations_published = 0
        self._observation_projections_truncated = 0
        self._source_gaps = 0
        self._visited_count = 0
        self._requested_count = 0
        self._issue_count = 0
        self._terminal_receipt = False
        self._evidence_revision = ""
        self._runtime_frame_refs.clear()

    @staticmethod
    def _outcome_error(outcome: object) -> str:
        issues = tuple(getattr(outcome, "issues", ()) or ())
        if not issues:
            return "Temporal Runner returned failed without an issue"
        issue = issues[-1]
        return f"{issue.code}: {issue.message}"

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


class TemporalStreamRuntimeTargetProvider:
    """Publish one exact Sequential Temporal Runner target."""

    def __init__(
        self,
        *,
        source_provider: SourceProvider | None = None,
        processor_registry: object | None = None,
        run_service: object | None = None,
        project_binding: object | None = None,
    ) -> None:
        if source_provider is None:
            from screen_selector.capture.application.source_provider import (
                CaptureSourceProvider,
            )

            source_provider = CaptureSourceProvider()
        self._source_provider = source_provider
        self._processor_registry = processor_registry
        self._run_service = run_service
        self._project_binding = project_binding

    @property
    def provider_id(self) -> str:
        return TEMPORAL_STREAM_PROVIDER_ID

    def descriptors(
        self,
        context: RuntimeCatalogContext,
    ) -> tuple[RunInspectionTargetDescriptor, ...]:
        mode_ids = ("general", "gui_automation", "uav")
        mode_supported = context.program_mode in mode_ids
        eligible_descriptors = _eligible_descriptors(self._processor_registry)
        run_service_error = ""
        if self._run_service is not None:
            try:
                _validated_run_service_store_root(self._run_service)
            except (TypeError, ValueError) as exc:
                run_service_error = str(exc)
        project_binding_error = ""
        if self._project_binding is not None:
            try:
                _validated_project_binding(self._project_binding)
            except TypeError as exc:
                project_binding_error = str(exc)
        source = context.source
        source_supported = bool(
            source is not None
            and source.kind in _SUPPORTED_SOURCE_KINDS
            and source.kind in self._source_provider.supported_kinds()
        )
        frame_bytes = (
            source.coordinate_space.width * source.coordinate_space.height * 4
            if source is not None
            else 0
        )
        configuration = context.configuration_for(TEMPORAL_STREAM_TARGET_ID)
        configuration_error = ""
        if self._processor_registry is not None and configuration:
            try:
                _resolve_configuration(
                    configuration,
                    self._processor_registry,
                )
            except Exception as exc:
                configuration_error = str(exc)
        if not mode_supported:
            blocking_reason = (
                f"Temporal stream is unavailable in mode {context.program_mode}"
            )
        elif self._processor_registry is None:
            blocking_reason = "Temporal processor registry is unavailable"
        elif not eligible_descriptors:
            blocking_reason = (
                "No ready seedless Temporal processor supports live execution"
            )
        elif self._run_service is None:
            blocking_reason = "Temporal Result Store service is unavailable"
        elif run_service_error:
            blocking_reason = run_service_error
        elif self._project_binding is None:
            blocking_reason = "Exact Temporal project binding is unavailable"
        elif project_binding_error:
            blocking_reason = project_binding_error
        elif source is None:
            blocking_reason = "Select an exact video or live SourceSpec"
        elif not source_supported:
            blocking_reason = (
                f"Temporal stream does not support {source.kind.value} source"
            )
        elif frame_bytes > MAX_TEMPORAL_RUNTIME_FRAME_BYTES:
            blocking_reason = (
                "Temporal source frame exceeds the bounded runtime budget: "
                f"{frame_bytes} > {MAX_TEMPORAL_RUNTIME_FRAME_BYTES}"
            )
        elif not configuration:
            blocking_reason = "Select an exact Temporal processor configuration"
        elif configuration_error:
            blocking_reason = configuration_error
        else:
            blocking_reason = None
        ready = mode_supported and blocking_reason is None
        schemas = tuple(
            schema
            for descriptor in eligible_descriptors
            for schema in tuple(descriptor.output_schemas)
        )
        channel_kinds = tuple(
            dict.fromkeys(
                (
                    RuntimeChannelKind.BASE_FRAME,
                    *(_output_channel_kind(schema) for schema in schemas),
                    RuntimeChannelKind.METRIC_SERIES,
                    RuntimeChannelKind.TABLE,
                    RuntimeChannelKind.ARTIFACT,
                )
            )
        )
        return (
            RunInspectionTargetDescriptor(
                target_id=TEMPORAL_STREAM_TARGET_ID,
                provider_id=self.provider_id,
                target_version=TEMPORAL_STREAM_TARGET_VERSION,
                display_name="Temporal video/live Preview",
                description=(
                    "Sequential Temporal Runner on an exact video or live source "
                    "with aligned stages and durable Result Store evidence."
                ),
                mode_ids=mode_ids,
                risk_class=RuntimeRiskClass.COMPUTE,
                source_kinds=_SUPPORTED_SOURCE_KINDS,
                channel_kinds=channel_kinds,
                actions=(
                    RuntimeCapabilityRef(
                        "start",
                        TEMPORAL_STREAM_START,
                        TEMPORAL_STREAM_CAPABILITY_VERSION,
                    ),
                    RuntimeCapabilityRef(
                        "stop",
                        TEMPORAL_STREAM_STOP,
                        TEMPORAL_STREAM_CAPABILITY_VERSION,
                    ),
                ),
                configuration_schema_ref=TEMPORAL_STREAM_CONFIGURATION_SCHEMA,
                configuration_schema=_configuration_schema(
                    self._processor_registry
                ),
                available=mode_supported,
                ready=ready,
                blocking_reason=blocking_reason,
                display_order=35,
                metadata={
                    "preview_only": True,
                    "actuation": False,
                    "runner_owner": "screph.cv.temporal.sequential.v1",
                    "result_owner": "screph.cv.temporal_store",
                    "eligible_processors": tuple(
                        str(getattr(item, "provider_id"))
                        for item in eligible_descriptors
                    ),
                },
            ),
        )

    def open_target(
        self,
        request: RuntimeOpenRequest,
        context: RuntimeCatalogContext,
    ) -> OwnedRuntimeTargetHandle:
        descriptor = self.descriptors(context)[0]
        if (
            request.target_id != TEMPORAL_STREAM_TARGET_ID
            or request.provider_id != self.provider_id
            or request.target_version != TEMPORAL_STREAM_TARGET_VERSION
        ):
            raise WorkbenchContractError("Temporal stream target identity mismatch")
        if request.subjects:
            raise WorkbenchContractError("Temporal stream target accepts no subjects")
        if request.source is None or request.source != context.source:
            raise WorkbenchContractError(
                "Temporal stream requires the exact catalog SourceSpec"
            )
        if not descriptor.available or not descriptor.ready:
            raise WorkbenchTargetUnavailableError(
                descriptor.blocking_reason or "Temporal stream is unavailable"
            )
        configuration = _resolve_configuration(
            request.configuration,
            self._processor_registry,
        )
        registry = BoundedEphemeralPayloadRegistry(
            max_payloads=4,
            max_total_bytes=MAX_TEMPORAL_RUNTIME_FRAME_BYTES * 2,
        )
        hub = InProcessRuntimeInspectionHub(registry)
        backend = TemporalStreamControlBackend(
            source_provider=self._source_provider,
            source_spec=request.source,
            processor_registry=self._processor_registry,
            run_service=self._run_service,
            project_binding=self._project_binding,
            configuration=configuration,
            inspection_hub=hub,
        )
        client = InProcessRuntimeControlClient(backend, close_backend=True)

        def close_target() -> None:
            client.close()
            hub.close()

        return OwnedRuntimeTargetHandle(
            descriptor=descriptor,
            control_client=client,
            inspection_port=hub,
            close_callback=close_target,
        )


__all__ = [
    "MAX_TEMPORAL_INLINE_BYTES",
    "MAX_TEMPORAL_RUNTIME_FRAME_BYTES",
    "TEMPORAL_STREAM_BASE_FRAME_CHANNEL",
    "TEMPORAL_STREAM_CAPABILITY_VERSION",
    "TEMPORAL_STREAM_CONFIGURATION_SCHEMA",
    "TEMPORAL_STREAM_EVIDENCE_CHANNEL",
    "TEMPORAL_STREAM_ISSUES_CHANNEL",
    "TEMPORAL_STREAM_PROVIDER_ID",
    "TEMPORAL_STREAM_START",
    "TEMPORAL_STREAM_STATE_SCHEMA",
    "TEMPORAL_STREAM_STOP",
    "TEMPORAL_STREAM_TARGET_ID",
    "TEMPORAL_STREAM_TARGET_VERSION",
    "TEMPORAL_STREAM_TELEMETRY_CHANNEL",
    "TemporalStreamControlBackend",
    "TemporalStreamRuntimeTargetProvider",
]
