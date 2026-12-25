"""Candidate/promoted image-model adapter for Run and inspect sources."""

from __future__ import annotations

import json
import logging
import threading
import uuid
from collections import deque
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
    InProcessRuntimeInspectionHub,
    RuntimeChannelDescriptor,
    RuntimeChannelKind,
    RuntimeChannelSample,
    RuntimePayloadDurability,
)
from runtime.sources import (
    SourceFrame,
    SourceGap,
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
from screen_selector.capture.application.source_provider import (
    CaptureSourceProvider,
)
from training_experiments.candidate_runtime import CANDIDATE_FORMAT
from training_experiments.model_promotion import PROMOTED_MODEL_FORMAT
from training_experiments.training_mode_policy import (
    TrainingModelExposure,
    training_mode_policies,
    training_mode_policy,
)
from runtime.ml.streaming_inference.contracts import (
    SUPPORTED_MODEL_TASKS,
    ModelFramePrediction,
    ImageModelRuntimeConfig,
    StreamingInferenceCancelledError,
    StreamingInferenceSession,
)

logger = logging.getLogger("runtime.ml.model_target")

MODEL_RUNTIME_PROVIDER_ID = "screph.ml"
MODEL_RUNTIME_TARGET_ID = "screph.ml.image_model_preview"
MODEL_RUNTIME_TARGET_VERSION = "2.0"
MODEL_RUNTIME_START = "ml.runtime.preview.start"
MODEL_RUNTIME_STOP = "ml.runtime.preview.stop"
MODEL_RUNTIME_CAPABILITY_VERSION = "1.0"
MODEL_RUNTIME_STATE_SCHEMA = "screph.ml.runtime-preview.state.v1"
MODEL_RUNTIME_CONFIGURATION_SCHEMA = "screph.ml.runtime-preview.configuration.v1"

MODEL_BASE_FRAME_CHANNEL = "ml.source.base_frame"
MODEL_CLASSIFICATION_CHANNEL = "ml.prediction.classification"
MODEL_DETECTIONS_CHANNEL = "ml.prediction.detections"
MODEL_MASKS_CHANNEL = "ml.prediction.masks"
MODEL_TELEMETRY_CHANNEL = "ml.runtime.telemetry"

_MODEL_CONFIGURATION_FIELDS = frozenset(
    {
        "artifact_root",
        "model_manifest_ref",
        "model_manifest_digest",
        "device",
        "confidence_threshold",
    }
)
_START_STATES = frozenset({"idle", "stopped", "finished", "error"})
_STOP_STATES = frozenset({"starting", "running", "stopping"})
_ACTIVE_STATES = frozenset({"starting", "running", "stopping"})
PREVIEW_DETACH_TIMEOUT = 10.0


@dataclass(frozen=True, slots=True)
class _ResolvedModelConfiguration:
    runtime: ImageModelRuntimeConfig
    model_id: str
    task_ref: str
    model_kind: str


@dataclass(frozen=True, slots=True)
class ImageModelRuntimeRef:
    """Exact project-bound candidate or promoted-model identity."""

    artifact_root: str
    model_manifest_ref: str
    model_manifest_digest: str
    model_id: str
    task_ref: str
    model_kind: str
    project_id: str
    project_revision: str

    def __post_init__(self) -> None:
        root = Path(str(self.artifact_root or "").strip()).expanduser()
        if not root.is_absolute():
            raise ValueError("artifact_root must be absolute")
        object.__setattr__(
            self,
            "artifact_root",
            str(root.resolve(strict=False)),
        )
        for field_name in (
            "model_manifest_ref",
            "model_manifest_digest",
            "model_id",
            "task_ref",
            "model_kind",
            "project_id",
            "project_revision",
        ):
            value = getattr(self, field_name)
            if not isinstance(value, str) or not value.strip():
                raise ValueError(f"{field_name} must be a non-empty string")
            object.__setattr__(self, field_name, value.strip())
        if self.model_kind not in {"candidate", "promoted"}:
            raise ValueError("model_kind must be candidate or promoted")


def _resolve_model_configuration(
    configuration: Mapping[str, Any],
) -> _ResolvedModelConfiguration:
    if not isinstance(configuration, Mapping) or set(configuration) != (
        _MODEL_CONFIGURATION_FIELDS
    ):
        raise WorkbenchContractError(
            "configure the exact image model, digest, device and threshold"
        )
    runtime = ImageModelRuntimeConfig(
        artifact_root=str(configuration["artifact_root"]),
        model_manifest_ref=str(configuration["model_manifest_ref"]),
        model_manifest_digest=str(configuration["model_manifest_digest"]),
        device=str(configuration["device"]),
        confidence_threshold=configuration["confidence_threshold"],
    )
    from project_core import ArtifactStore

    artifact_root = Path(runtime.artifact_root).resolve(strict=True)
    if not artifact_root.is_dir():
        raise WorkbenchContractError("artifact_root must be an existing directory")
    artifacts = ArtifactStore(artifact_root)
    if artifacts.current_digest(runtime.model_manifest_ref) != (
        runtime.model_manifest_digest
    ):
        raise WorkbenchContractError("image model manifest digest changed")
    try:
        manifest = json.loads(
            artifacts.resolve_ref(runtime.model_manifest_ref).read_text("utf-8")
        )
    except (OSError, UnicodeError, json.JSONDecodeError) as exc:
        raise WorkbenchContractError(
            "image model manifest cannot be read"
        ) from exc
    if (
        not isinstance(manifest, dict)
        or manifest.get("format") not in {CANDIDATE_FORMAT, PROMOTED_MODEL_FORMAT}
    ):
        raise WorkbenchContractError(
            "only Screph candidate or promoted-model manifests are supported"
        )
    model_kind = (
        "promoted"
        if manifest.get("format") == PROMOTED_MODEL_FORMAT
        else "candidate"
    )
    model_id = str(
        (
            manifest.get("model_id")
            if model_kind == "promoted"
            else manifest.get("run_id")
        )
        or ""
    ).strip()
    task_ref = str(manifest.get("task_ref") or "").strip()
    if not model_id or task_ref not in SUPPORTED_MODEL_TASKS:
        raise WorkbenchContractError(
            "image model manifest identity or task is unsupported"
        )
    return _ResolvedModelConfiguration(
        runtime=ImageModelRuntimeConfig(
            artifact_root=str(artifact_root),
            model_manifest_ref=runtime.model_manifest_ref,
            model_manifest_digest=runtime.model_manifest_digest,
            device=runtime.device,
            confidence_threshold=runtime.confidence_threshold,
        ),
        model_id=model_id,
        task_ref=task_ref,
        model_kind=model_kind,
    )


def build_image_model_runtime_ref(
    *,
    artifact_root: str | Path,
    model_manifest_ref: str,
    model_manifest_digest: str,
    model_id: str | None = None,
    task_ref: str | None = None,
    project_id: str,
    project_revision: str,
) -> ImageModelRuntimeRef:
    """Verify and capture one selected candidate/promoted model for Runtime."""

    resolved = _resolve_model_configuration(
        {
            "artifact_root": str(
                Path(artifact_root).expanduser().resolve(strict=True)
            ),
            "model_manifest_ref": model_manifest_ref,
            "model_manifest_digest": model_manifest_digest,
            "device": "cpu",
            "confidence_threshold": 0.5,
        }
    )
    if model_id is not None and resolved.model_id != str(model_id).strip():
        raise WorkbenchContractError(
            "selected model ID differs from its exact manifest"
        )
    if task_ref is not None and resolved.task_ref != str(task_ref).strip():
        raise WorkbenchContractError(
            "selected model task differs from its exact manifest"
        )
    return ImageModelRuntimeRef(
        artifact_root=resolved.runtime.artifact_root,
        model_manifest_ref=resolved.runtime.model_manifest_ref,
        model_manifest_digest=resolved.runtime.model_manifest_digest,
        model_id=resolved.model_id,
        task_ref=resolved.task_ref,
        model_kind=resolved.model_kind,
        project_id=project_id,
        project_revision=project_revision,
    )


def image_model_runtime_configuration(
    runtime_ref: ImageModelRuntimeRef,
    *,
    device: str,
    confidence_threshold: float,
) -> dict[str, object]:
    """Build editable runtime parameters around an immutable model identity."""

    if not isinstance(runtime_ref, ImageModelRuntimeRef):
        raise TypeError("runtime_ref must be an ImageModelRuntimeRef")
    configuration: dict[str, object] = {
        "artifact_root": runtime_ref.artifact_root,
        "model_manifest_ref": runtime_ref.model_manifest_ref,
        "model_manifest_digest": runtime_ref.model_manifest_digest,
        "device": str(device),
        "confidence_threshold": confidence_threshold,
    }
    resolved = _resolve_model_configuration(configuration)
    if (
        resolved.model_id != runtime_ref.model_id
        or resolved.task_ref != runtime_ref.task_ref
    ):
        raise WorkbenchContractError(
            "image model configuration differs from the exact runtime ref"
        )
    return configuration


def _configuration_matches_runtime_ref(
    configuration: Mapping[str, Any],
    runtime_ref: ImageModelRuntimeRef,
) -> bool:
    if not isinstance(configuration, Mapping):
        return False
    try:
        artifact_root = str(
            Path(str(configuration.get("artifact_root") or ""))
            .expanduser()
            .resolve(strict=False)
        )
    except (OSError, RuntimeError):
        return False
    return (
        artifact_root == runtime_ref.artifact_root
        and str(configuration.get("model_manifest_ref") or "").strip()
        == runtime_ref.model_manifest_ref
        and str(configuration.get("model_manifest_digest") or "").strip()
        == runtime_ref.model_manifest_digest
    )


def persistent_inference_session_factory(
    python_executable: str | Path,
) -> Callable[..., StreamingInferenceSession]:
    """Bind the ML worker to the explicitly selected managed Python runtime."""

    executable = Path(python_executable).expanduser().absolute()
    executable.stat()
    if not executable.is_file():
        raise ValueError("python_executable must be an existing file")

    def create_session(
        config: ImageModelRuntimeConfig,
        *,
        frame_capacity: int,
    ) -> StreamingInferenceSession:
        from runtime.ml.streaming_inference.session import (
            PersistentStreamingInferenceSession,
        )

        return PersistentStreamingInferenceSession(
            config,
            frame_capacity=frame_capacity,
            python_executable=executable,
        )

    return create_session


class _ControlSubscription:
    def __init__(self, backend: "ImageModelRuntimeControlBackend", token: str):
        self._backend = backend
        self._token = token
        self._closed = False

    def close(self) -> None:
        if self._closed:
            return
        self._closed = True
        self._backend._unsubscribe(self._token)


class ImageModelRuntimeControlBackend:
    """Own one source and one model-resident worker for a preview session."""

    def __init__(
        self,
        *,
        source_provider: SourceProvider,
        source_spec: SourceSpec,
        model_configuration: _ResolvedModelConfiguration,
        inference_session_factory: Callable[..., StreamingInferenceSession],
        inspection_hub: InProcessRuntimeInspectionHub,
        target_instance_id: str | None = None,
    ) -> None:
        if not isinstance(source_provider, SourceProvider):
            raise TypeError("source_provider must implement SourceProvider")
        if not isinstance(source_spec, SourceSpec):
            raise TypeError("source_spec must be a SourceSpec")
        if not callable(inference_session_factory):
            raise TypeError("inference_session_factory must be callable")
        self._source_provider = source_provider
        self._source_spec = source_spec
        self._model_configuration = model_configuration
        self._inference_session_factory = inference_session_factory
        self._inspection_hub = inspection_hub
        self._target_instance_id = (
            target_instance_id or f"model-preview-{uuid.uuid4().hex}"
        )
        self._session_id: str | None = None
        self._last_detached_session_id: str | None = None
        self._state = "idle"
        self._state_revision = 0
        self._event_sequence = 0
        self._inspection_sequence = 0
        self._error = ""
        self._frames_processed = 0
        self._frames_dropped = 0
        self._source_gaps = 0
        self._last_latency_ms = 0.0
        self._mean_latency_ms = 0.0
        self._terminal_receipt = False
        self._worker: threading.Thread | None = None
        self._source_session = None
        self._inference_session: StreamingInferenceSession | None = None
        self._stop_requested = threading.Event()
        self._cleanup_retry = threading.Event()
        self._pending_completion: tuple[str, str, bool] | None = None
        self._detaching = False
        self._closing = False
        self._pending_events = deque()
        self._dispatching_events = False
        self._observers: dict[str, Callable[[RuntimeControlEvent], None]] = {}
        self._command_cache: dict[str, tuple[tuple[Any, ...], ControlAck]] = {}
        self._lock = threading.RLock()
        self._closed = False

    def describe_target(self) -> RuntimeTargetDescriptor:
        with self._lock:
            self._finalize_worker_locked()
            state = self._state
            start_available = (state in _START_STATES and self._worker is None
                               and not self._detaching and not self._closing and not self._closed)
            stop_available = state in _STOP_STATES and self._worker is not None
            descriptor = RuntimeTargetDescriptor(
                target_kind=MODEL_RUNTIME_TARGET_ID,
                target_instance_id=self._target_instance_id,
                owner_id=MODEL_RUNTIME_PROVIDER_ID,
                display_name="Image model Preview",
                state_schema_version=MODEL_RUNTIME_STATE_SCHEMA,
                capabilities=(
                    ControlCapabilityDescriptor(
                        capability_id=MODEL_RUNTIME_START,
                        version=MODEL_RUNTIME_CAPABILITY_VERSION,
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
                            "emits_input": False,
                            "loads_image_model": True,
                        },
                        available=start_available,
                        unavailable_reason=(
                            None
                            if start_available
                            else f"start is unavailable while target is {state}"
                        ),
                    ),
                    ControlCapabilityDescriptor(
                        capability_id=MODEL_RUNTIME_STOP,
                        version=MODEL_RUNTIME_CAPABILITY_VERSION,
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
                            "stops_model_worker": True,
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
                    "source_id": self._source_spec.source_id,
                    "source_revision": self._source_spec.source_revision,
                    "model_id": self._model_configuration.model_id,
                    "model_manifest_digest": (
                        self._model_configuration.runtime.model_manifest_digest
                    ),
                    "task_ref": self._model_configuration.task_ref,
                    "device": self._model_configuration.runtime.device,
                },
            )
        self._dispatch_pending_events()
        return descriptor

    def attach(self) -> tuple[RuntimeSessionRef, RuntimeStateSnapshot]:
        with self._lock:
            self._ensure_open_locked()
            if self._closing or self._detaching or self._worker is not None:
                raise RuntimeControlError("model Preview cleanup is still pending")
            if self._session_id is not None:
                raise RuntimeControlError("model Preview is already attached")
            self._session_id = uuid.uuid4().hex
            self._last_detached_session_id = None
            self._state = "idle"
            self._state_revision = 0
            self._event_sequence = 0
            self._inspection_sequence = 0
            self._error = ""
            self._frames_processed = 0
            self._frames_dropped = 0
            self._source_gaps = 0
            self._last_latency_ms = 0.0
            self._mean_latency_ms = 0.0
            self._terminal_receipt = False
            self._command_cache.clear()
            self._stop_requested.clear()
            self._cleanup_retry.clear()
            self._pending_completion = None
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
            self._finalize_worker_locked()
            snapshot = self._snapshot_locked(self._session_ref_locked())
        self._dispatch_pending_events()
        return snapshot

    def submit(
        self,
        session: RuntimeSessionRef,
        command: ControlCommandEnvelope,
    ) -> ControlAck:
        thread_to_start = None
        owners_to_stop = ()
        with self._lock:
            self._require_session_locked(session)
            self._finalize_worker_locked()
            fingerprint = self._command_fingerprint(command)
            cached = self._command_cache.get(command.command_id)
            if cached is not None:
                cached_fingerprint, ack = cached
                if cached_fingerprint != fingerprint:
                    raise RuntimeControlError(
                        "command_id was reused for another model Preview command"
                    )
                return ack
            validate_command_route(
                self.describe_target(),
                command,
                actual_state_revision=self._state_revision,
            )
            if command.payload:
                raise RuntimeControlError("model Preview commands accept no payload")
            if command.capability_id == MODEL_RUNTIME_START:
                if self._detaching or self._closing or self._worker is not None:
                    raise RuntimeControlError("model Preview cleanup is still pending")
                self._stop_requested.clear()
                self._cleanup_retry.clear()
                self._pending_completion = None
                self._error = ""
                self._terminal_receipt = False
                try:
                    thread_to_start = threading.Thread(
                        target=self._run_preview,
                        name=f"runtime-model-preview-{session.session_id[:8]}",
                        daemon=True,
                    )
                except Exception as exc:
                    self._state = "error"
                    self._error = f"{type(exc).__name__}: {exc}"
                else:
                    self._state = "starting"
                    self._worker = thread_to_start
                self._state_revision += 1
                self._queue_event_locked("state.changed")
                ack = ControlAck(
                    command_id=command.command_id,
                    correlation_id=command.correlation_id,
                    status=AckStatus.ACCEPTED if thread_to_start is not None else AckStatus.FAILED,
                    resulting_state_revision=self._state_revision,
                )
            elif command.capability_id == MODEL_RUNTIME_STOP:
                self._stop_requested.set()
                self._cleanup_retry.set()
                if self._state != "stopping":
                    self._state = "stopping"
                    self._state_revision += 1
                    self._queue_event_locked("state.changed")
                owners_to_stop = (self._source_session, self._inference_session)
                ack = ControlAck(
                    command_id=command.command_id,
                    correlation_id=command.correlation_id,
                    status=AckStatus.ACCEPTED,
                    resulting_state_revision=self._state_revision,
                )
            else:
                raise RuntimeControlError(
                    f"unsupported model Preview capability: {command.capability_id}"
                )
            self._command_cache[command.command_id] = (fingerprint, ack)
        self._request_owner_stops(owners_to_stop, "user_stop")
        self._dispatch_pending_events()
        if thread_to_start is not None:
            # Admission and launch share the same state lock. A racing detach
            # can retire an unstarted reservation but cannot erase a live one.
            with self._lock:
                if (self._worker is thread_to_start and self._session_id == session.session_id
                        and not self._detaching and not self._closing):
                    try:
                        thread_to_start.start()
                    except Exception as exc:
                        self._record_error_locked(exc)
                        if thread_to_start.ident is None and not thread_to_start.is_alive():
                            self._worker = None
                            self._state = "error"
                        else:
                            self._stop_requested.set()
                            self._cleanup_retry.set()
                            self._state = "stopping"
                        self._state_revision += 1
                        self._queue_event_locked("state.changed")
                        ack = ControlAck(
                            command_id=command.command_id, correlation_id=command.correlation_id,
                            status=AckStatus.FAILED, resulting_state_revision=self._state_revision)
                        self._command_cache[command.command_id] = (fingerprint, ack)
            self._dispatch_pending_events()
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
            self._detaching = True  # Close admission precedes any worker snapshot.
            self._stop_requested.set()
            self._cleanup_retry.set()
            owners = (self._source_session, self._inference_session)
            worker = self._worker
            if worker is not None and self._state != "stopping":
                self._state = "stopping"
                self._state_revision += 1
                self._queue_event_locked("state.changed")
            if worker is not None and worker.ident is None:
                self._worker = None  # submit cannot launch this retired reservation.
                worker = None
            if worker is threading.current_thread():
                raise RuntimeControlError("model Preview cannot detach from its reader callback")
        self._request_owner_stops(owners, "session_detach")
        if worker is not None and worker is not threading.current_thread():
            worker.join(timeout=PREVIEW_DETACH_TIMEOUT)
            if worker.is_alive():
                raise RuntimeControlError(
                    "model Preview worker did not stop within detach deadline"
                )
        with self._lock:
            self._require_session_locked(session)
            self._finalize_worker_locked()
            if self._worker is not None or not self._owners_released_locked():
                raise RuntimeControlError("model Preview cleanup is not proven")
            self._queue_event_locked("session.detached")
            detached_id = self._session_id
            self._session_id = None
            self._last_detached_session_id = detached_id
            self._observers.clear()
            self._command_cache.clear()
            self._detaching = False
        self._dispatch_pending_events()
        self._inspection_hub.close_session(session.session_id)

    def close(self) -> None:
        with self._lock:
            if self._closed:
                return
            self._closing = True
            session = self._session_ref_locked() if self._session_id else None
        if session is not None:
            self.detach(session)
        with self._lock:
            if self._worker is not None or not self._owners_released_locked():
                raise RuntimeControlError("model Preview cleanup is not proven")
            self._closed = True

    def _run_preview(self) -> None:
        session_id = ""
        source_session = None
        inference_session = None
        terminal_state = "finished"
        error = ""
        try:
            with self._lock:
                if self._session_id is None:
                    return
                session_id = self._session_id
            if self._stop_requested.is_set():
                terminal_state = "stopped"
                return
            source_session = self._source_provider.open_source(
                self._source_spec,
                session_id=session_id,
            )
            with self._lock:
                if self._session_id != session_id:
                    raise RuntimeControlError("model Preview source belongs to a retired session")
                self._source_session = source_session
            if self._stop_requested.is_set():
                terminal_state = "stopped"
                return
            inference_session = self._inference_session_factory(
                self._model_configuration.runtime,
                frame_capacity=(
                    self._source_spec.coordinate_space.width
                    * self._source_spec.coordinate_space.height
                    * 4
                ),
            )
            with self._lock:
                # Construction is inert. Publish its owner before open can
                # block on model startup; cancellation never takes its I/O lock.
                if self._session_id != session_id:
                    raise RuntimeControlError("model Preview worker belongs to a retired session")
                self._inference_session = inference_session
            if self._stop_requested.is_set():
                self._request_owner_stops((source_session, inference_session), "user_stop")
                terminal_state = "stopped"
                return
            inference_session.open()
            if (
                inference_session.model_id != self._model_configuration.model_id
                or inference_session.task_ref != self._model_configuration.task_ref
                or inference_session.device
                != self._model_configuration.runtime.device
            ):
                raise RuntimeControlError(
                    "loaded worker identity differs from the exact model configuration"
                )
            with self._lock:
                if self._session_id != session_id:
                    terminal_state = "stopped"
                    return
                if self._stop_requested.is_set():
                    terminal_state = "stopped"
                else:
                    self._state = "running"
                    self._state_revision += 1
                    self._queue_event_locked("state.changed")
            if terminal_state == "finished":
                self._dispatch_pending_events()
                while not self._stop_requested.is_set():
                    packet = source_session.read_next(timeout=0.5)
                    if packet is None:
                        break
                    if isinstance(packet, SourceGap):
                        with self._lock:
                            if self._stop_requested.is_set() or self._session_id != session_id:
                                break
                            self._publish_gap(packet)
                        continue
                    if not isinstance(packet, SourceFrame):
                        raise RuntimeControlError(
                            f"source returned unsupported packet {type(packet)}"
                        )
                    with self._lock:
                        if self._stop_requested.is_set() or self._session_id != session_id:
                            break
                        self._publish_base_frame(packet)
                    prediction = inference_session.infer(packet)
                    if prediction.frame_ref != packet.frame_ref:
                        raise RuntimeControlError(
                            "prediction belongs to another source frame"
                        )
                    with self._lock:
                        if self._stop_requested.is_set() or self._session_id != session_id:
                            break
                        self._publish_prediction(prediction)
                        if not self._stop_requested.is_set():
                            self._publish_telemetry(packet, prediction)
                if self._stop_requested.is_set():
                    terminal_state = "stopped"
        except StreamingInferenceCancelledError as exc:
            if self._stop_requested.is_set():
                terminal_state = "stopped"
            else:
                terminal_state = "error"
                error = f"{type(exc).__name__}: {exc}"
        except Exception as exc:
            # Cancellation intent never erases a real protocol/native failure.
            terminal_state = "error"
            error = f"{type(exc).__name__}: {exc}"
            logger.exception("Image model Runtime Preview failed")
        finally:
            self._finish_preview(session_id, source_session, inference_session, terminal_state, error)

    def _request_owner_stops(self, owners, reason: str) -> None:
        for owner in owners:
            if owner is not None:
                try:
                    owner.request_stop(reason)
                except Exception as exc:
                    with self._lock:
                        self._record_error_locked(exc)
        self._dispatch_pending_events()

    def _record_error_locked(self, error: Exception | str) -> None:
        if not self._error:
            self._error = error if isinstance(error, str) else f"{type(error).__name__}: {error}"

    @staticmethod
    def _owners_released(owners) -> bool:
        try:
            return all(owner is None or owner.cleanup_complete is True
                       for owner in owners)
        except Exception:
            return False

    def _owners_released_locked(self) -> bool:
        return self._owners_released((self._source_session, self._inference_session))

    def _finish_preview(self, session_id, source, inference, terminal_state, error) -> None:
        with self._lock:
            if self._session_id == session_id:
                self._record_error_locked(error)
                self._state = "stopping"
                self._state_revision += 1
                self._queue_event_locked("state.changed")
        self._dispatch_pending_events()
        while True:
            self._cleanup_retry.clear()
            for owner in (source, inference):
                if owner is None:
                    continue
                try:
                    if owner.cleanup_complete is not True:
                        owner.close(terminal_state)
                    if owner.cleanup_complete is not True:
                        raise RuntimeControlError("model Preview resource cleanup is not proven")
                except StreamingInferenceCancelledError as exc:
                    if not self._stop_requested.is_set():
                        with self._lock:
                            self._record_error_locked(exc)
                except Exception as exc:
                    logger.exception("Failed to release model Preview resource")
                    with self._lock:
                        self._record_error_locked(exc)
            if inference is not None:
                try:
                    codes = (inference.error_code, inference.cleanup_error_code)
                except Exception as exc:
                    with self._lock:
                        self._record_error_locked(exc)
                    codes = ()
                with self._lock:
                    for code in codes:
                        if code and code != "streaming_cancelled":
                            self._record_error_locked(f"Model worker failure: {code}")
            with self._lock:
                if self._owners_released((source, inference)):
                    try:
                        receipt = inference is not None and inference.terminal_receipt is True
                    except Exception as exc:
                        self._record_error_locked(exc)
                        receipt = False
                    if terminal_state == "finished" and not self._stop_requested.is_set() and not receipt:
                        self._record_error_locked("model worker returned no terminal receipt")
                    if self._error:
                        terminal_state = "error"
                    elif self._stop_requested.is_set():
                        terminal_state = "stopped"
                    if self._session_id == session_id and self._worker is threading.current_thread():
                        self._pending_completion = (terminal_state, self._error,
                                                   receipt and terminal_state == "finished")
                    return
                if self._session_id == session_id:
                    self._state_revision += 1
                    self._queue_event_locked("state.changed")
            self._dispatch_pending_events()
            # Only this original reader may retry thread-affine native close.
            # No periodic cleanup/restart and no second reader are created.
            self._cleanup_retry.wait()

    def _finalize_worker_locked(self) -> None:
        if (self._pending_completion is None or self._worker is None
                or self._worker.is_alive() or not self._owners_released_locked()):
            return
        state, error, receipt = self._pending_completion
        self._pending_completion = None
        self._source_session = None
        self._inference_session = None
        self._worker = None
        self._state, self._error, self._terminal_receipt = state, error, receipt
        self._state_revision += 1
        if self._session_id is not None:
            self._queue_event_locked("state.changed")

    def _publish_base_frame(self, frame: SourceFrame) -> None:
        handle = self._inspection_hub.payload_registry.publish(
            session_id=frame.frame_ref.session_id,
            channel_id=MODEL_BASE_FRAME_CHANNEL,
            payload=frame.pixels,
            media_type="application/x-screph-bgra8",
            frame_ref=frame.frame_ref,
        )
        self._inspection_hub.publish(
            RuntimeChannelSample(
                session_id=frame.frame_ref.session_id,
                channel_id=MODEL_BASE_FRAME_CHANNEL,
                sequence=self._next_inspection_sequence(),
                frame_ref=frame.frame_ref,
                payload_ref=handle,
                inline_payload={
                    "width": frame.width,
                    "height": frame.height,
                    "stride": frame.stride,
                    "pixel_format": frame.pixel_format,
                },
            )
        )

    def _publish_prediction(self, prediction: ModelFramePrediction) -> None:
        channel_id = self._prediction_channel_id()
        self._inspection_hub.publish(
            RuntimeChannelSample(
                session_id=prediction.frame_ref.session_id,
                channel_id=channel_id,
                sequence=self._next_inspection_sequence(),
                frame_ref=prediction.frame_ref,
                inline_payload={
                    "schema_version": prediction.schema_version,
                    "model_id": prediction.model_id,
                    "model_manifest_digest": prediction.model_manifest_digest,
                    "task_ref": prediction.task_ref,
                    "device": prediction.device,
                    "latency_ms": prediction.latency_ms,
                    "predictions": [dict(item) for item in prediction.predictions],
                    "metadata": dict(prediction.metadata),
                    "preview_only": True,
                },
            )
        )

    def _publish_telemetry(
        self,
        frame: SourceFrame,
        prediction: ModelFramePrediction,
    ) -> None:
        with self._lock:
            self._frames_processed += 1
            count = self._frames_processed
            self._last_latency_ms = prediction.latency_ms
            self._mean_latency_ms += (
                prediction.latency_ms - self._mean_latency_ms
            ) / count
            payload = {
                "frames_processed": count,
                "frames_dropped": self._frames_dropped,
                "source_gaps": self._source_gaps,
                "last_latency_ms": self._last_latency_ms,
                "mean_latency_ms": self._mean_latency_ms,
                "queue_depth": 0,
                "preview_only": True,
            }
        self._inspection_hub.publish(
            RuntimeChannelSample(
                session_id=frame.frame_ref.session_id,
                channel_id=MODEL_TELEMETRY_CHANNEL,
                sequence=self._next_inspection_sequence(),
                frame_ref=frame.frame_ref,
                inline_payload=payload,
            )
        )

    def _publish_gap(self, gap: SourceGap) -> None:
        with self._lock:
            self._source_gaps += 1
            gap_count = self._source_gaps
        self._inspection_hub.publish(
            RuntimeChannelSample(
                session_id=gap.session_id,
                channel_id=MODEL_TELEMETRY_CHANNEL,
                sequence=self._next_inspection_sequence(),
                inline_payload={
                    "source_gaps": gap_count,
                    "gap_sequence": gap.sequence,
                    "gap_reason": gap.reason,
                    "gap_detail": gap.detail,
                    "preview_only": True,
                },
            )
        )

    def _inspection_channels(self) -> tuple[RuntimeChannelDescriptor, ...]:
        task_ref = self._model_configuration.task_ref
        if task_ref == "classification.single_label.v1":
            prediction_channel = RuntimeChannelDescriptor(
                channel_id=MODEL_CLASSIFICATION_CHANNEL,
                owner_id=MODEL_RUNTIME_PROVIDER_ID,
                display_name="Ranked classification",
                kind=RuntimeChannelKind.CLASSIFICATION,
                schema_version="screph.ml.classification-preview.v1",
                durability=RuntimePayloadDurability.INLINE,
                coordinate_space=(
                    self._source_spec.coordinate_space.coordinate_space_id
                ),
            )
        elif task_ref == "detection.axis_aligned_boxes.v1":
            prediction_channel = RuntimeChannelDescriptor(
                channel_id=MODEL_DETECTIONS_CHANNEL,
                owner_id=MODEL_RUNTIME_PROVIDER_ID,
                display_name="Detection overlay",
                kind=RuntimeChannelKind.DETECTIONS,
                schema_version="screph.ml.detection-preview.v1",
                durability=RuntimePayloadDurability.INLINE,
                coordinate_space=(
                    self._source_spec.coordinate_space.coordinate_space_id
                ),
            )
        else:
            prediction_channel = RuntimeChannelDescriptor(
                channel_id=MODEL_MASKS_CHANNEL,
                owner_id=MODEL_RUNTIME_PROVIDER_ID,
                display_name="Instance mask overlay",
                kind=RuntimeChannelKind.MASK,
                schema_version="screph.ml.instance-mask-preview.v1",
                durability=RuntimePayloadDurability.INLINE,
                coordinate_space=(
                    self._source_spec.coordinate_space.coordinate_space_id
                ),
            )
        return (
            RuntimeChannelDescriptor(
                channel_id=MODEL_BASE_FRAME_CHANNEL,
                owner_id=MODEL_RUNTIME_PROVIDER_ID,
                display_name="Model input frame",
                kind=RuntimeChannelKind.BASE_FRAME,
                schema_version="screph.bgra-frame.v1",
                durability=RuntimePayloadDurability.EPHEMERAL,
                coordinate_space=(
                    self._source_spec.coordinate_space.coordinate_space_id
                ),
            ),
            prediction_channel,
            RuntimeChannelDescriptor(
                channel_id=MODEL_TELEMETRY_CHANNEL,
                owner_id=MODEL_RUNTIME_PROVIDER_ID,
                display_name="Inference telemetry",
                kind=RuntimeChannelKind.METRIC_SERIES,
                schema_version="screph.ml.inference-telemetry.v1",
                durability=RuntimePayloadDurability.INLINE,
            ),
        )

    def _prediction_channel_id(self) -> str:
        task_ref = self._model_configuration.task_ref
        if task_ref == "classification.single_label.v1":
            return MODEL_CLASSIFICATION_CHANNEL
        if task_ref == "detection.axis_aligned_boxes.v1":
            return MODEL_DETECTIONS_CHANNEL
        return MODEL_MASKS_CHANNEL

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
            state_schema_version=MODEL_RUNTIME_STATE_SCHEMA,
            state={
                "state": self._state,
                "running": self._state in _ACTIVE_STATES,
                "preview_only": True,
                "model_id": self._model_configuration.model_id,
                "model_manifest_digest": (
                    self._model_configuration.runtime.model_manifest_digest
                ),
                "task_ref": self._model_configuration.task_ref,
                "device": self._model_configuration.runtime.device,
                "source_id": self._source_spec.source_id,
                "source_revision": self._source_spec.source_revision,
                "frames_processed": self._frames_processed,
                "frames_dropped": self._frames_dropped,
                "source_gaps": self._source_gaps,
                "last_latency_ms": self._last_latency_ms,
                "mean_latency_ms": self._mean_latency_ms,
                "terminal_receipt": self._terminal_receipt,
                "cleanup_pending": self._state == "stopping" and self._worker is not None,
                "error": self._error,
            },
        )

    def _session_ref_locked(self) -> RuntimeSessionRef:
        if self._session_id is None:
            raise RuntimeControlError("model Preview has no attached session")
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
                "session is stale or belongs to another model Preview"
            )

    def _queue_event_locked(
        self,
        event_type: str,
    ) -> None:
        self._event_sequence += 1
        event = RuntimeControlEvent(
            target_instance_id=self._target_instance_id,
            session_id=str(self._session_id),
            sequence=self._event_sequence,
            event_type=event_type,
            payload={
                "state": self._state,
                "state_revision": self._state_revision,
                "preview_only": True,
            },
        )
        self._pending_events.append((event, tuple(self._observers.values())))

    def _dispatch_pending_events(self) -> None:
        with self._lock:
            if self._dispatching_events:
                return
            self._dispatching_events = True
        claimed = True
        try:
            while True:
                with self._lock:
                    if not self._pending_events:
                        self._dispatching_events = False
                        claimed = False
                        return
                    event, observers = self._pending_events.popleft()
                for observer in observers:
                    try:
                        observer(event)
                    except Exception:
                        logger.exception("Model Runtime control observer failed")
        finally:
            if claimed:
                with self._lock:
                    self._dispatching_events = False

    def _unsubscribe(self, token: str) -> None:
        with self._lock:
            self._observers.pop(token, None)

    def _ensure_open_locked(self) -> None:
        if self._closed:
            raise RuntimeControlError("model Preview backend is closed")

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


class ImageModelRuntimeTargetProvider:
    def __init__(
        self,
        *,
        runtime_ref: ImageModelRuntimeRef | None = None,
        source_provider: SourceProvider | None = None,
        inference_session_factory: Callable[..., StreamingInferenceSession] | None = None,
    ) -> None:
        if runtime_ref is not None and not isinstance(
            runtime_ref,
            ImageModelRuntimeRef,
        ):
            raise TypeError("runtime_ref must be an ImageModelRuntimeRef")
        if inference_session_factory is not None and not callable(inference_session_factory):
            raise TypeError("inference_session_factory must be callable")
        self._runtime_ref = runtime_ref
        self._source_provider = source_provider or CaptureSourceProvider()
        # Catalog browsing remains available without a selected ML runtime.
        # Only an explicitly bound factory can authorize worker construction.
        self._inference_session_factory = inference_session_factory

    @property
    def provider_id(self) -> str:
        return MODEL_RUNTIME_PROVIDER_ID

    def descriptors(
        self,
        context: RuntimeCatalogContext,
    ) -> tuple[RunInspectionTargetDescriptor, ...]:
        mode_ids = tuple(policy.program_mode for policy in training_mode_policies() if any(task.exposure is not TrainingModelExposure.UNAVAILABLE for task in policy.task_policies))
        mode_supported = context.program_mode in mode_ids
        source = context.source
        source_supported = bool(
            source is not None
            and source.kind in self._source_provider.supported_kinds()
        )
        project_matches = bool(
            self._runtime_ref is None
            or (
                context.project_id == self._runtime_ref.project_id
                and context.project_revision == self._runtime_ref.project_revision
            )
        )
        configuration = context.configuration_for(MODEL_RUNTIME_TARGET_ID)
        identity_matches = bool(
            self._runtime_ref is None
            or _configuration_matches_runtime_ref(
                configuration,
                self._runtime_ref,
            )
        )
        resolved = None
        configuration_error = ""
        if (
            mode_supported
            and source_supported
            and project_matches
            and identity_matches
        ):
            try:
                resolved = _resolve_model_configuration(configuration)
                task_policy = training_mode_policy(context.program_mode).task_policy(resolved.task_ref)
                if task_policy.exposure is TrainingModelExposure.UNAVAILABLE:
                    raise WorkbenchContractError(task_policy.reason_code)
                if self._runtime_ref is not None and (
                    resolved.model_id != self._runtime_ref.model_id
                    or resolved.task_ref != self._runtime_ref.task_ref
                ):
                    raise WorkbenchContractError(
                        "image model manifest identity differs from the exact runtime ref"
                    )
            except Exception as exc:
                configuration_error = str(exc)
                resolved = None
        ready = bool(
            mode_supported
            and source_supported
            and project_matches
            and identity_matches
            and resolved is not None
            and self._inference_session_factory is not None
        )
        if not mode_supported:
            blocking_reason = (
                f"Image model Preview is unavailable in mode {context.program_mode}"
            )
        elif not project_matches:
            blocking_reason = (
                "Image model project binding does not match Runtime context"
            )
        elif not identity_matches:
            blocking_reason = (
                "Image model configuration differs from the selected exact model"
            )
        elif source is None:
            blocking_reason = "Select an exact SourceSpec"
        elif not source_supported:
            blocking_reason = f"ML Preview does not support {source.kind.value} source"
        elif resolved is None:
            blocking_reason = configuration_error or (
                "Configure the exact image model and device"
            )
        elif self._inference_session_factory is None:
            blocking_reason = "image_model_runtime_not_configured"
        else:
            blocking_reason = None
        metadata: dict[str, object] = {"preview_only": True, "actuation": False}
        if self._runtime_ref is not None:
            metadata.update(
                {
                    "model_id": self._runtime_ref.model_id,
                    "model_manifest_digest": self._runtime_ref.model_manifest_digest,
                    "task_ref": self._runtime_ref.task_ref,
                    "model_kind": self._runtime_ref.model_kind,
                    "project_bound": True,
                }
            )
        if resolved is not None:
            metadata.update(
                {
                    "model_id": resolved.model_id,
                    "model_manifest_digest": resolved.runtime.model_manifest_digest,
                    "task_ref": resolved.task_ref,
                    "model_kind": resolved.model_kind,
                    "device": resolved.runtime.device,
                }
            )
        return (
            RunInspectionTargetDescriptor(
                target_id=MODEL_RUNTIME_TARGET_ID,
                provider_id=self.provider_id,
                target_version=MODEL_RUNTIME_TARGET_VERSION,
                display_name="Image model Preview",
                description=(
                    "Preview a digest-bound training candidate or promoted model on image, video or live "
                    "Capture frames. This is not an EvaluationRun."
                ),
                mode_ids=mode_ids,
                risk_class=RuntimeRiskClass.COMPUTE,
                source_kinds=self._source_provider.supported_kinds(),
                channel_kinds=(
                    RuntimeChannelKind.BASE_FRAME,
                    RuntimeChannelKind.CLASSIFICATION,
                    RuntimeChannelKind.DETECTIONS,
                    RuntimeChannelKind.MASK,
                    RuntimeChannelKind.METRIC_SERIES,
                ),
                actions=(
                    RuntimeCapabilityRef(
                        "start",
                        MODEL_RUNTIME_START,
                        MODEL_RUNTIME_CAPABILITY_VERSION,
                    ),
                    RuntimeCapabilityRef(
                        "stop",
                        MODEL_RUNTIME_STOP,
                        MODEL_RUNTIME_CAPABILITY_VERSION,
                    ),
                ),
                configuration_schema_ref=MODEL_RUNTIME_CONFIGURATION_SCHEMA,
                configuration_schema={
                    "type": "object",
                    "additionalProperties": False,
                    "required": sorted(_MODEL_CONFIGURATION_FIELDS),
                    "properties": {
                        "artifact_root": {
                            "type": "string",
                            "format": "directory",
                            "title": "Artifact root",
                            "readOnly": self._runtime_ref is not None,
                        },
                        "model_manifest_ref": {
                            "type": "string",
                            "title": "Candidate/promoted manifest ref",
                            "readOnly": self._runtime_ref is not None,
                        },
                        "model_manifest_digest": {
                            "type": "string",
                            "title": "Manifest sha256",
                            "readOnly": self._runtime_ref is not None,
                        },
                        "device": {
                            "type": "string",
                            "enum": ["cpu", "cuda"],
                            "default": "cpu",
                            "title": "Exact device",
                        },
                        "confidence_threshold": {
                            "type": "number",
                            "minimum": 0.0,
                            "maximum": 1.0,
                            "default": 0.5,
                            "multipleOf": 0.01,
                            "title": "Confidence threshold",
                        },
                    },
                },
                available=mode_supported,
                ready=ready,
                blocking_reason=blocking_reason,
                display_order=20,
                metadata=metadata,
            ),
        )

    def open_target(
        self,
        request: RuntimeOpenRequest,
        context: RuntimeCatalogContext,
    ) -> OwnedRuntimeTargetHandle:
        descriptor = self.descriptors(context)[0]
        if (
            request.target_id != MODEL_RUNTIME_TARGET_ID
            or request.provider_id != self.provider_id
            or request.target_version != MODEL_RUNTIME_TARGET_VERSION
        ):
            raise WorkbenchContractError("model Preview target identity mismatch")
        if request.subjects:
            raise WorkbenchContractError(
                "model Preview identity must use its exact configuration fields"
            )
        if request.source is None or request.source != context.source:
            raise WorkbenchContractError(
                "model Preview requires the exact catalog SourceSpec"
            )
        expected_configuration = context.configuration_for(MODEL_RUNTIME_TARGET_ID)
        if dict(request.configuration) != dict(expected_configuration):
            raise WorkbenchContractError(
                "model Preview request configuration differs from the catalog"
            )
        if not descriptor.available or not descriptor.ready:
            raise WorkbenchTargetUnavailableError(
                descriptor.blocking_reason or "model Preview is unavailable"
            )
        resolved = _resolve_model_configuration(request.configuration)
        hub = InProcessRuntimeInspectionHub()
        backend = ImageModelRuntimeControlBackend(
            source_provider=self._source_provider,
            source_spec=request.source,
            model_configuration=resolved,
            inference_session_factory=self._inference_session_factory,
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
    "MODEL_BASE_FRAME_CHANNEL",
    "MODEL_CLASSIFICATION_CHANNEL",
    "MODEL_DETECTIONS_CHANNEL",
    "MODEL_MASKS_CHANNEL",
    "MODEL_RUNTIME_CAPABILITY_VERSION",
    "MODEL_RUNTIME_CONFIGURATION_SCHEMA",
    "MODEL_RUNTIME_PROVIDER_ID",
    "MODEL_RUNTIME_START",
    "MODEL_RUNTIME_STOP",
    "MODEL_RUNTIME_TARGET_ID",
    "MODEL_RUNTIME_TARGET_VERSION",
    "MODEL_TELEMETRY_CHANNEL",
    "ImageModelRuntimeControlBackend",
    "ImageModelRuntimeRef",
    "ImageModelRuntimeTargetProvider",
    "build_image_model_runtime_ref",
    "image_model_runtime_configuration",
    "persistent_inference_session_factory",
]
