"""Run and inspect adapter for one exact durable training run."""

from __future__ import annotations

import logging
import threading
import uuid
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from project_core import ArtifactStore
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
from training_experiments.run_control import (
    RunControlSnapshot,
    RunControlStore,
    RunState,
)
from training_experiments.training_mode_policy import SUPPORTED_TRAINING_PROGRAM_MODE_IDS


logger = logging.getLogger("runtime.ml.training_observer_target")

TRAINING_OBSERVER_PROVIDER_ID = "screph.ml.training"
TRAINING_OBSERVER_TARGET_ID = "screph.ml.training_run_observer"
TRAINING_OBSERVER_TARGET_VERSION = "1.0"
TRAINING_OBSERVER_CANCEL = "ml.training.run.cancel"
TRAINING_OBSERVER_CAPABILITY_VERSION = "1.0"
TRAINING_OBSERVER_STATE_SCHEMA = "screph.ml.training-observer.state.v1"

TRAINING_SUMMARY_CHANNEL = "training.run.summary"
TRAINING_PROGRESS_CHANNEL = "training.run.progress"
TRAINING_METRICS_CHANNEL = "training.run.metrics"
TRAINING_EVENTS_CHANNEL = "training.run.events"
TRAINING_LOGS_CHANNEL = "training.run.logs"
TRAINING_ARTIFACTS_CHANNEL = "training.run.artifacts"
TRAINING_ISSUES_CHANNEL = "training.run.issues"
TRAINING_SPEC_CHANNEL = "training.run.experiment_spec"
TRAINING_CHECKPOINT_CHANNEL = "training.run.checkpoint"
TRAINING_RESULT_CHANNEL = "training.run.result"

_EVENT_WINDOW_LIMIT = 500
_LOG_TAIL_LIMIT_BYTES = 64 * 1024
_POLL_SECONDS = 0.25
_TERMINAL_STATES = frozenset(
    {RunState.COMPLETED, RunState.FAILED, RunState.CANCELLED}
)


def _required_text(value: object, field_name: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{field_name} must be a non-empty string")
    return value.strip()


def _absolute_path(value: object, field_name: str) -> str:
    text = _required_text(value, field_name)
    path = Path(text).expanduser()
    if not path.is_absolute():
        raise ValueError(f"{field_name} must be absolute")
    return str(path.resolve(strict=False))


@dataclass(frozen=True, slots=True)
class TrainingRunObserverRef:
    """Exact stable identity of a mutable owner-controlled run journal."""

    control_database_path: str
    artifact_root: str
    run_id: str
    experiment_id: str
    spec_ref: str
    spec_digest: str
    project_id: str
    project_revision: str

    def __post_init__(self) -> None:
        object.__setattr__(
            self,
            "control_database_path",
            _absolute_path(self.control_database_path, "control_database_path"),
        )
        object.__setattr__(
            self,
            "artifact_root",
            _absolute_path(self.artifact_root, "artifact_root"),
        )
        for field_name in (
            "run_id",
            "experiment_id",
            "spec_ref",
            "spec_digest",
            "project_id",
            "project_revision",
        ):
            object.__setattr__(
                self,
                field_name,
                _required_text(getattr(self, field_name), field_name),
            )


def build_training_run_observer_ref(
    *,
    control_database_path: str | Path,
    artifact_root: str | Path,
    project_id: str,
    project_revision: str,
) -> TrainingRunObserverRef:
    """Capture stable run identity while leaving live state with its owner."""

    control_path = Path(control_database_path).expanduser().resolve(strict=True)
    if not control_path.is_file():
        raise FileNotFoundError(str(control_path))
    artifact_path = Path(artifact_root).expanduser().resolve(strict=True)
    if not artifact_path.is_dir():
        raise NotADirectoryError(str(artifact_path))
    snapshot = RunControlStore.open(control_path).snapshot()
    artifacts = ArtifactStore(artifact_path)
    if artifacts.current_digest(snapshot.spec_ref) != snapshot.spec_digest:
        raise RuntimeError("training experiment spec digest changed or is unavailable")
    return TrainingRunObserverRef(
        control_database_path=str(control_path),
        artifact_root=str(artifact_path),
        run_id=snapshot.run_id,
        experiment_id=snapshot.experiment_id,
        spec_ref=snapshot.spec_ref,
        spec_digest=snapshot.spec_digest,
        project_id=project_id,
        project_revision=project_revision,
    )


@dataclass(frozen=True, slots=True)
class _ResolvedTrainingRun:
    observer_ref: TrainingRunObserverRef
    store: RunControlStore
    artifacts: ArtifactStore
    experiment: Mapping[str, Any]
    task_ref: str
    total_epochs: int


def _resolve_training_run(
    observer_ref: TrainingRunObserverRef,
) -> _ResolvedTrainingRun:
    if not isinstance(observer_ref, TrainingRunObserverRef):
        raise TypeError("observer_ref must be a TrainingRunObserverRef")
    control_path = Path(observer_ref.control_database_path).resolve(strict=True)
    artifact_root = Path(observer_ref.artifact_root).resolve(strict=True)
    if not control_path.is_file():
        raise WorkbenchContractError("training run control database is unavailable")
    if not artifact_root.is_dir():
        raise WorkbenchContractError("training artifact root is unavailable")
    store = RunControlStore.open(control_path)
    snapshot = store.snapshot()
    for field_name in ("run_id", "experiment_id", "spec_ref", "spec_digest"):
        if getattr(snapshot, field_name) != getattr(observer_ref, field_name):
            raise WorkbenchContractError(
                f"training run {field_name} differs from the exact observer ref"
            )
    artifacts = ArtifactStore(artifact_root)
    if artifacts.current_digest(snapshot.spec_ref) != snapshot.spec_digest:
        raise WorkbenchContractError(
            "training experiment spec digest changed or is unavailable"
        )
    experiment = artifacts.load_json(snapshot.spec_ref)
    if not isinstance(experiment, Mapping):
        raise WorkbenchContractError("training experiment spec must be an object")
    if (
        experiment.get("run_id") != snapshot.run_id
        or experiment.get("experiment_id") != snapshot.experiment_id
    ):
        raise WorkbenchContractError(
            "training experiment identity differs from run control"
        )
    task_ref = _required_text(experiment.get("task_ref"), "task_ref")
    recipe = experiment.get("recipe")
    if not isinstance(recipe, Mapping):
        raise WorkbenchContractError("training experiment recipe is unavailable")
    total_epochs = recipe.get("epochs")
    if (
        isinstance(total_epochs, bool)
        or not isinstance(total_epochs, int)
        or total_epochs < 1
    ):
        raise WorkbenchContractError("training experiment epochs are invalid")
    return _ResolvedTrainingRun(
        observer_ref=observer_ref,
        store=store,
        artifacts=artifacts,
        experiment=experiment,
        task_ref=task_ref,
        total_epochs=total_epochs,
    )


def _channels() -> tuple[RuntimeChannelDescriptor, ...]:
    return (
        RuntimeChannelDescriptor(
            channel_id=TRAINING_SUMMARY_CHANNEL,
            owner_id=TRAINING_OBSERVER_PROVIDER_ID,
            display_name="Training run · summary",
            kind=RuntimeChannelKind.TABLE,
            schema_version="screph.ml.training-summary.v1",
            durability=RuntimePayloadDurability.INLINE,
        ),
        RuntimeChannelDescriptor(
            channel_id=TRAINING_PROGRESS_CHANNEL,
            owner_id=TRAINING_OBSERVER_PROVIDER_ID,
            display_name="Training run · progress",
            kind=RuntimeChannelKind.METRIC_SERIES,
            schema_version="screph.ml.training-progress.v1",
            durability=RuntimePayloadDurability.INLINE,
        ),
        RuntimeChannelDescriptor(
            channel_id=TRAINING_METRICS_CHANNEL,
            owner_id=TRAINING_OBSERVER_PROVIDER_ID,
            display_name="Training run · metrics",
            kind=RuntimeChannelKind.METRIC_SERIES,
            schema_version="screph.ml.training-metrics.v1",
            durability=RuntimePayloadDurability.INLINE,
        ),
        RuntimeChannelDescriptor(
            channel_id=TRAINING_EVENTS_CHANNEL,
            owner_id=TRAINING_OBSERVER_PROVIDER_ID,
            display_name="Training run · events",
            kind=RuntimeChannelKind.TIMELINE_EVENT,
            schema_version="screph.ml.training-events.v1",
            durability=RuntimePayloadDurability.INLINE,
        ),
        RuntimeChannelDescriptor(
            channel_id=TRAINING_LOGS_CHANNEL,
            owner_id=TRAINING_OBSERVER_PROVIDER_ID,
            display_name="Training run · bounded logs",
            kind=RuntimeChannelKind.TEXT,
            schema_version="screph.ml.training-logs.v1",
            durability=RuntimePayloadDurability.INLINE,
        ),
        RuntimeChannelDescriptor(
            channel_id=TRAINING_ARTIFACTS_CHANNEL,
            owner_id=TRAINING_OBSERVER_PROVIDER_ID,
            display_name="Training run · artifacts",
            kind=RuntimeChannelKind.TABLE,
            schema_version="screph.ml.training-artifacts.v1",
            durability=RuntimePayloadDurability.INLINE,
        ),
        RuntimeChannelDescriptor(
            channel_id=TRAINING_ISSUES_CHANNEL,
            owner_id=TRAINING_OBSERVER_PROVIDER_ID,
            display_name="Training run · issues",
            kind=RuntimeChannelKind.TABLE,
            schema_version="screph.ml.training-issues.v1",
            durability=RuntimePayloadDurability.INLINE,
            problem_projection=RuntimeProblemProjection(
                collection_field="items",
                default_severity="warning",
            ),
        ),
        RuntimeChannelDescriptor(
            channel_id=TRAINING_SPEC_CHANNEL,
            owner_id=TRAINING_OBSERVER_PROVIDER_ID,
            display_name="Training run · experiment spec",
            kind=RuntimeChannelKind.ARTIFACT,
            schema_version="screph.ml.training-artifact-ref.v1",
            durability=RuntimePayloadDurability.ARTIFACT,
        ),
        RuntimeChannelDescriptor(
            channel_id=TRAINING_CHECKPOINT_CHANNEL,
            owner_id=TRAINING_OBSERVER_PROVIDER_ID,
            display_name="Training run · latest checkpoint",
            kind=RuntimeChannelKind.ARTIFACT,
            schema_version="screph.ml.training-artifact-ref.v1",
            durability=RuntimePayloadDurability.ARTIFACT,
        ),
        RuntimeChannelDescriptor(
            channel_id=TRAINING_RESULT_CHANNEL,
            owner_id=TRAINING_OBSERVER_PROVIDER_ID,
            display_name="Training run · result",
            kind=RuntimeChannelKind.ARTIFACT,
            schema_version="screph.ml.training-artifact-ref.v1",
            durability=RuntimePayloadDurability.ARTIFACT,
        ),
    )


class _ControlSubscription:
    def __init__(self, backend: "TrainingRunObserverControlBackend", token: str):
        self._backend = backend
        self._token = token
        self._closed = False

    def close(self) -> None:
        if self._closed:
            return
        self._closed = True
        self._backend._unsubscribe(self._token)


class TrainingRunObserverControlBackend:
    """Poll owner projections and route Cancel back to RunControlStore."""

    def __init__(
        self,
        *,
        resolved_run: _ResolvedTrainingRun,
        inspection_hub: InProcessRuntimeInspectionHub,
        target_instance_id: str | None = None,
    ) -> None:
        if not isinstance(resolved_run, _ResolvedTrainingRun):
            raise TypeError("resolved_run must be a _ResolvedTrainingRun")
        if not isinstance(inspection_hub, InProcessRuntimeInspectionHub):
            raise TypeError("inspection_hub must be an InProcessRuntimeInspectionHub")
        self._resolved = resolved_run
        self._hub = inspection_hub
        self._target_instance_id = (
            target_instance_id or f"training-observer-{uuid.uuid4().hex}"
        )
        self._session_id: str | None = None
        self._last_detached_session_id: str | None = None
        self._latest_snapshot = resolved_run.store.snapshot()
        self._cancel_pending = bool(
            resolved_run.store.pending_commands()
            or self._latest_snapshot.attempt_state.value == "cancelling"
        )
        self._state_revision = 0
        self._event_sequence = 0
        self._inspection_sequence = 0
        self._last_signature: tuple[object, ...] | None = None
        self._error = ""
        self._observers: dict[str, Callable[[RuntimeControlEvent], None]] = {}
        self._command_cache: dict[str, tuple[tuple[object, ...], ControlAck]] = {}
        self._lock = threading.RLock()
        self._refresh_lock = threading.Lock()
        self._stop_requested = threading.Event()
        self._poller: threading.Thread | None = None
        self._closed = False

    def describe_target(self) -> RuntimeTargetDescriptor:
        with self._lock:
            snapshot = self._latest_snapshot
            cancel_available = (
                snapshot.run_state is RunState.RUNNING
                and not self._cancel_pending
                and not self._error
            )
            if self._error:
                unavailable_reason = self._error
            elif self._cancel_pending:
                unavailable_reason = "Training cancellation is already pending"
            else:
                unavailable_reason = (
                    f"Cancel is unavailable while run is {snapshot.run_state.value}"
                )
            return RuntimeTargetDescriptor(
                target_kind=TRAINING_OBSERVER_TARGET_ID,
                target_instance_id=self._target_instance_id,
                owner_id=TRAINING_OBSERVER_PROVIDER_ID,
                display_name="Training run Observer",
                state_schema_version=TRAINING_OBSERVER_STATE_SCHEMA,
                capabilities=(
                    ControlCapabilityDescriptor(
                        capability_id=TRAINING_OBSERVER_CANCEL,
                        version=TRAINING_OBSERVER_CAPABILITY_VERSION,
                        effect=CapabilityEffect.SIDE_EFFECTING,
                        command_payload_schema={
                            "type": "object",
                            "additionalProperties": False,
                        },
                        acknowledgement_statuses=(
                            AckStatus.ACCEPTED,
                            AckStatus.REJECTED,
                            AckStatus.FAILED,
                        ),
                        allowed_target_states=(RunState.RUNNING.value,),
                        safety_metadata={
                            "owner_routed": True,
                            "command": "cancel",
                            "does_not_own_training_process": True,
                        },
                        available=cancel_available,
                        unavailable_reason=(
                            None if cancel_available else unavailable_reason
                        ),
                    ),
                ),
                metadata={
                    "run_id": snapshot.run_id,
                    "experiment_id": snapshot.experiment_id,
                    "spec_digest": snapshot.spec_digest,
                    "task_ref": self._resolved.task_ref,
                    "read_only_observer": True,
                    "owner_cancel": True,
                },
            )

    def attach(self) -> tuple[RuntimeSessionRef, RuntimeStateSnapshot]:
        with self._lock:
            self._ensure_open_locked()
            if self._session_id is not None:
                raise RuntimeControlError("training observer is already attached")
            self._session_id = uuid.uuid4().hex
            self._last_detached_session_id = None
            self._state_revision = 0
            self._event_sequence = 0
            self._inspection_sequence = 0
            self._last_signature = None
            self._error = ""
            self._command_cache.clear()
            self._stop_requested.clear()
            session_id = self._session_id
        try:
            self._hub.register_session(session_id, _channels())
            self._refresh_owner(force=True, dispatch=False)
        except Exception:
            self._hub.close_session(session_id)
            with self._lock:
                self._session_id = None
            raise
        poller = threading.Thread(
            target=self._poll_owner,
            name=f"runtime-training-observer-{session_id[:8]}",
            daemon=True,
        )
        with self._lock:
            self._poller = poller
            session = self._session_ref_locked()
            state = self._state_snapshot_locked(session)
        poller.start()
        return session, state

    def get_state(self, session: RuntimeSessionRef) -> RuntimeStateSnapshot:
        with self._lock:
            self._require_session_locked(session)
            current = self._session_ref_locked()
            return self._state_snapshot_locked(current)

    def submit(
        self,
        session: RuntimeSessionRef,
        command: ControlCommandEnvelope,
    ) -> ControlAck:
        with self._lock:
            self._require_session_locked(session)
            fingerprint = self._command_fingerprint(command)
            cached = self._command_cache.get(command.command_id)
            if cached is not None:
                previous, ack = cached
                if previous != fingerprint:
                    raise RuntimeControlError(
                        "command_id was reused for another training command"
                    )
                return ack
            validate_command_route(
                self.describe_target(),
                command,
                actual_state_revision=self._state_revision,
            )
            if command.capability_id != TRAINING_OBSERVER_CANCEL:
                raise RuntimeControlError("unsupported training observer capability")
            if command.payload:
                raise RuntimeControlError("training Cancel accepts no payload")
        owner_command = self._resolved.store.request_cancel()
        self._refresh_owner(force=True, dispatch=True)
        with self._lock:
            ack = ControlAck(
                command_id=command.command_id,
                correlation_id=command.correlation_id,
                status=AckStatus.ACCEPTED,
                resulting_state_revision=self._state_revision,
                diagnostics={"owner_command_sequence": owner_command.sequence},
                owner_result_ref=owner_command.command_id,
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
            self._stop_requested.set()
            poller = self._poller
        if poller is not None and poller is not threading.current_thread():
            poller.join(timeout=7.0)
            if poller.is_alive():
                raise RuntimeControlError(
                    "training observer poller did not stop within deadline"
                )
        with self._lock:
            self._require_session_locked(session)
            detached_id = self._session_id
            self._session_id = None
            self._last_detached_session_id = detached_id
            self._poller = None
            self._observers.clear()
            self._command_cache.clear()
        self._hub.close_session(session.session_id)

    def close(self) -> None:
        with self._lock:
            if self._closed:
                return
            session = self._session_ref_locked() if self._session_id else None
        if session is not None:
            self.detach(session)
        with self._lock:
            self._closed = True

    def _poll_owner(self) -> None:
        while not self._stop_requested.wait(_POLL_SECONDS):
            try:
                self._refresh_owner(force=False, dispatch=True)
            except Exception as exc:
                logger.exception("Training Runtime observer refresh failed")
                with self._lock:
                    if self._session_id is None:
                        return
                    self._error = f"{type(exc).__name__}: {exc}"
                    self._state_revision += 1
                    event, observers = self._new_event_locked(
                        "training.observer_error"
                    )
                self._dispatch(event, observers)
                return

    def _refresh_owner(self, *, force: bool, dispatch: bool) -> None:
        with self._refresh_lock:
            snapshot = self._resolved.store.snapshot()
            self._require_exact_snapshot(snapshot)
            if (
                self._resolved.artifacts.current_digest(snapshot.spec_ref)
                != snapshot.spec_digest
            ):
                raise RuntimeControlError("training experiment spec digest changed")
            events = self._resolved.store.latest_events(
                limit=_EVENT_WINDOW_LIMIT
            )
            pending = bool(
                self._resolved.store.pending_commands()
                or snapshot.attempt_state.value == "cancelling"
            )
            log_signature = self._log_signature()
            signature = (
                snapshot.run_revision,
                snapshot.attempt_revision,
                snapshot.last_event_sequence,
                snapshot.last_command_sequence,
                snapshot.resume_checkpoint_ref,
                snapshot.resume_checkpoint_digest,
                log_signature,
                pending,
            )
            with self._lock:
                session_id = self._session_id
                if session_id is None:
                    return
                if not force and signature == self._last_signature:
                    return
                self._latest_snapshot = snapshot
                self._cancel_pending = pending
                self._last_signature = signature
                self._error = ""
            self._publish_projection(session_id, snapshot, events)
            with self._lock:
                if self._session_id != session_id:
                    return
                self._state_revision += 1
                event_and_observers = (
                    self._new_event_locked("training.owner_state_changed")
                    if dispatch
                    else None
                )
            if dispatch:
                assert event_and_observers is not None
                event, observers = event_and_observers
                self._dispatch(event, observers)

    def _publish_projection(
        self,
        session_id: str,
        snapshot: RunControlSnapshot,
        events: tuple[dict[str, object], ...],
    ) -> None:
        truncated = bool(events and int(events[0]["sequence"]) > 1)
        progress = self._progress_projection(events)
        metrics = self._metrics_projection(events)
        artifacts, issues, checkpoint, result = self._artifact_projection(
            snapshot,
            events,
        )
        self._publish_inline(
            session_id,
            TRAINING_SUMMARY_CHANNEL,
            {
                "run_id": snapshot.run_id,
                "experiment_id": snapshot.experiment_id,
                "task_ref": self._resolved.task_ref,
                "state": snapshot.run_state.value,
                "attempt_state": snapshot.attempt_state.value,
                "attempt_id": snapshot.attempt_id,
                "attempt_number": snapshot.attempt_number,
                "run_revision": snapshot.run_revision,
                "run_updated_at": snapshot.run_updated_at,
                "event_count": snapshot.last_event_sequence,
                "command_count": snapshot.last_command_sequence,
                "cancel_pending": self._cancel_pending,
                "terminal": snapshot.run_state in _TERMINAL_STATES,
            },
        )
        self._publish_inline(
            session_id,
            TRAINING_PROGRESS_CHANNEL,
            {
                **progress,
                "total_epochs": self._resolved.total_epochs,
                "history_truncated": truncated,
            },
        )
        self._publish_inline(
            session_id,
            TRAINING_METRICS_CHANNEL,
            {
                "series": metrics,
                "history_truncated": truncated,
                "event_window_count": len(events),
            },
        )
        self._publish_inline(
            session_id,
            TRAINING_EVENTS_CHANNEL,
            {
                "items": [self._event_projection(item) for item in events],
                "shown_count": len(events),
                "total_count": snapshot.last_event_sequence,
                "truncated": truncated,
            },
        )
        self._publish_inline(
            session_id,
            TRAINING_LOGS_CHANNEL,
            self._logs_projection(),
        )
        self._publish_inline(
            session_id,
            TRAINING_ARTIFACTS_CHANNEL,
            {
                "items": artifacts,
                "shown_count": len(artifacts),
                "truncated": truncated,
            },
        )
        self._publish_inline(
            session_id,
            TRAINING_ISSUES_CHANNEL,
            {
                "items": issues,
                "shown_count": len(issues),
                "truncated": truncated,
            },
        )
        self._publish_artifact(
            session_id,
            TRAINING_SPEC_CHANNEL,
            snapshot.spec_ref,
            snapshot.spec_digest,
            "experiment_spec",
        )
        if checkpoint is not None:
            self._publish_artifact(
                session_id,
                TRAINING_CHECKPOINT_CHANNEL,
                checkpoint[0],
                checkpoint[1],
                "checkpoint",
            )
        if result is not None:
            self._publish_artifact(
                session_id,
                TRAINING_RESULT_CHANNEL,
                result[0],
                result[1],
                "run_result",
            )

    def _publish_inline(
        self,
        session_id: str,
        channel_id: str,
        payload: Mapping[str, object],
    ) -> None:
        self._hub.publish(
            RuntimeChannelSample(
                session_id=session_id,
                channel_id=channel_id,
                sequence=self._next_inspection_sequence(),
                inline_payload=dict(payload),
            )
        )

    def _publish_artifact(
        self,
        session_id: str,
        channel_id: str,
        artifact_ref: str,
        digest: str,
        kind: str,
    ) -> None:
        if self._resolved.artifacts.current_digest(artifact_ref) != digest:
            return
        media_type = (
            "application/json"
            if artifact_ref.endswith(".json")
            else "application/octet-stream"
        )
        self._hub.publish(
            RuntimeChannelSample(
                session_id=session_id,
                channel_id=channel_id,
                sequence=self._next_inspection_sequence(),
                payload_ref=ArtifactPayloadRef(
                    owner_id=TRAINING_OBSERVER_PROVIDER_ID,
                    artifact_id=artifact_ref,
                    artifact_revision=digest,
                    digest=digest,
                    schema_version="1.0",
                    media_type=media_type,
                    metadata={"kind": kind, "run_id": self._resolved.observer_ref.run_id},
                ),
                inline_payload={"kind": kind, "run_id": self._resolved.observer_ref.run_id},
            )
        )

    @staticmethod
    def _progress_projection(
        events: tuple[dict[str, object], ...],
    ) -> dict[str, object]:
        for event in reversed(events):
            if event.get("event_type") != "progress_reported":
                continue
            payload = event.get("payload")
            if isinstance(payload, Mapping):
                return {
                    "completed_epochs": int(payload.get("completed_units") or 0),
                    "eta_seconds": payload.get("eta_seconds"),
                    "updated_at": event.get("occurred_at"),
                }
        return {"completed_epochs": 0, "eta_seconds": None, "updated_at": None}

    @staticmethod
    def _metrics_projection(
        events: tuple[dict[str, object], ...],
    ) -> list[dict[str, object]]:
        by_metric: dict[str, dict[str, object]] = {}
        for event in events:
            if event.get("event_type") != "metric_reported":
                continue
            payload = event.get("payload")
            if not isinstance(payload, Mapping):
                continue
            metric_ref = str(payload.get("metric_ref") or "").strip()
            if not metric_ref:
                continue
            series = by_metric.setdefault(
                metric_ref,
                {
                    "metric_ref": metric_ref,
                    "metric_version": payload.get("metric_version"),
                    "scope": payload.get("scope"),
                    "points": [],
                },
            )
            points = series["points"]
            assert isinstance(points, list)
            points.append(
                {
                    "step": payload.get("step"),
                    "value": payload.get("value"),
                    "occurred_at": event.get("occurred_at"),
                }
            )
        return [by_metric[key] for key in sorted(by_metric)]

    def _artifact_projection(
        self,
        snapshot: RunControlSnapshot,
        events: tuple[dict[str, object], ...],
    ) -> tuple[
        list[dict[str, object]],
        list[dict[str, object]],
        tuple[str, str] | None,
        tuple[str, str] | None,
    ]:
        candidates: list[tuple[str, str, str]] = [
            (snapshot.spec_ref, snapshot.spec_digest, "experiment_spec")
        ]
        if snapshot.resume_checkpoint_ref and snapshot.resume_checkpoint_digest:
            candidates.append(
                (
                    snapshot.resume_checkpoint_ref,
                    snapshot.resume_checkpoint_digest,
                    "resume_checkpoint",
                )
            )
        issues: list[dict[str, object]] = []
        checkpoint: tuple[str, str] | None = None
        result: tuple[str, str] | None = None
        for event in events:
            payload = event.get("payload")
            if not isinstance(payload, Mapping):
                continue
            event_type = str(event.get("event_type") or "")
            if event_type == "checkpoint_published":
                pair = self._payload_pair(payload, "artifact_ref", "content_sha256")
                if pair is not None:
                    checkpoint = pair
                    candidates.append((*pair, "checkpoint"))
            elif event_type == "run_completed":
                pair = self._payload_pair(
                    payload,
                    "output_manifest_ref",
                    "output_manifest_digest",
                )
                if pair is not None:
                    result = pair
                    candidates.append((*pair, "run_result"))
            elif event_type == "run_failed":
                failure_code = str(payload.get("failure_code") or "training.failed")
                issues.append(
                    {
                        "severity": "error",
                        "code": failure_code,
                        "message": f"Training run failed: {failure_code}",
                    }
                )
                pair = self._payload_pair(
                    payload,
                    "diagnostic_ref",
                    "diagnostic_digest",
                )
                if pair is not None:
                    candidates.append((*pair, "diagnostic"))
            elif event_type == "run_interrupted":
                reason = str(payload.get("reason") or "interrupted")
                issues.append(
                    {
                        "severity": "warning",
                        "code": "training.interrupted",
                        "message": f"Training run interrupted: {reason}",
                    }
                )
        by_ref: dict[str, dict[str, object]] = {}
        for artifact_ref, digest, kind in candidates:
            current = self._resolved.artifacts.current_digest(artifact_ref)
            status = (
                "available"
                if current == digest
                else "missing" if current is None else "digest_mismatch"
            )
            by_ref[artifact_ref] = {
                "artifact_ref": artifact_ref,
                "content_sha256": digest,
                "kind": kind,
                "status": status,
            }
            if status != "available":
                issues.append(
                    {
                        "severity": "error",
                        "code": "training.artifact_unresolved",
                        "message": (
                            f"Training artifact is {status}: {artifact_ref}"
                        ),
                    }
                )
        return (
            [by_ref[key] for key in sorted(by_ref)],
            issues,
            checkpoint,
            result,
        )

    @staticmethod
    def _payload_pair(
        payload: Mapping[str, object],
        ref_field: str,
        digest_field: str,
    ) -> tuple[str, str] | None:
        artifact_ref = payload.get(ref_field)
        digest = payload.get(digest_field)
        if artifact_ref is None and digest is None:
            return None
        if not isinstance(artifact_ref, str) or not isinstance(digest, str):
            return None
        return artifact_ref, digest

    @staticmethod
    def _event_projection(event: Mapping[str, object]) -> dict[str, object]:
        return {
            "sequence": event.get("sequence"),
            "event_type": event.get("event_type"),
            "occurred_at": event.get("occurred_at"),
            "run_revision": event.get("run_revision"),
            "attempt_id": event.get("attempt_id"),
            "payload": dict(event.get("payload") or {}),
        }

    def _logs_projection(self) -> dict[str, object]:
        work_dir = Path(self._resolved.observer_ref.control_database_path).parent
        items = []
        for name, filename in (
            ("supervisor", "supervisor.log"),
            ("worker_stderr", "worker-stderr.log"),
        ):
            items.append({"name": name, **self._bounded_log_tail(work_dir / filename)})
        return {"items": items, "limit_bytes_per_log": _LOG_TAIL_LIMIT_BYTES}

    @staticmethod
    def _bounded_log_tail(path: Path) -> dict[str, object]:
        if not path.is_file():
            return {"available": False, "size_bytes": 0, "truncated": False, "tail": ""}
        size = path.stat().st_size
        with path.open("rb") as stream:
            if size > _LOG_TAIL_LIMIT_BYTES:
                stream.seek(-_LOG_TAIL_LIMIT_BYTES, 2)
            payload = stream.read(_LOG_TAIL_LIMIT_BYTES)
        return {
            "available": True,
            "size_bytes": size,
            "truncated": size > len(payload),
            "tail": payload.decode("utf-8", errors="replace"),
        }

    def _log_signature(self) -> tuple[tuple[str, int, int], ...]:
        work_dir = Path(self._resolved.observer_ref.control_database_path).parent
        values = []
        for filename in ("supervisor.log", "worker-stderr.log"):
            path = work_dir / filename
            if path.is_file():
                stat = path.stat()
                values.append((filename, stat.st_size, stat.st_mtime_ns))
            else:
                values.append((filename, -1, -1))
        return tuple(values)

    def _require_exact_snapshot(self, snapshot: RunControlSnapshot) -> None:
        expected = self._resolved.observer_ref
        for field_name in ("run_id", "experiment_id", "spec_ref", "spec_digest"):
            if getattr(snapshot, field_name) != getattr(expected, field_name):
                raise RuntimeControlError(
                    f"training owner changed exact {field_name}"
                )

    def _state_snapshot_locked(
        self,
        session: RuntimeSessionRef,
    ) -> RuntimeStateSnapshot:
        snapshot = self._latest_snapshot
        return RuntimeStateSnapshot(
            session=session,
            state_schema_version=TRAINING_OBSERVER_STATE_SCHEMA,
            state={
                "state": snapshot.run_state.value,
                "run_id": snapshot.run_id,
                "experiment_id": snapshot.experiment_id,
                "run_revision": snapshot.run_revision,
                "attempt_id": snapshot.attempt_id,
                "attempt_number": snapshot.attempt_number,
                "attempt_state": snapshot.attempt_state.value,
                "last_event_sequence": snapshot.last_event_sequence,
                "last_command_sequence": snapshot.last_command_sequence,
                "cancel_pending": self._cancel_pending,
                "terminal": snapshot.run_state in _TERMINAL_STATES,
                "error": self._error,
            },
            diagnostics={"observer_error": self._error},
        )

    def _session_ref_locked(self) -> RuntimeSessionRef:
        if self._session_id is None:
            raise RuntimeControlError("training observer has no active session")
        return RuntimeSessionRef(
            target_instance_id=self._target_instance_id,
            session_id=self._session_id,
            state_revision=self._state_revision,
            backend_contract_version=CORE_CONTRACT_VERSION,
        )

    def _new_event_locked(
        self,
        event_type: str,
    ) -> tuple[
        RuntimeControlEvent,
        tuple[Callable[[RuntimeControlEvent], None], ...],
    ]:
        self._event_sequence += 1
        snapshot = self._latest_snapshot
        return (
            RuntimeControlEvent(
                target_instance_id=self._target_instance_id,
                session_id=str(self._session_id),
                sequence=self._event_sequence,
                event_type=event_type,
                payload={
                    "state": snapshot.run_state.value,
                    "run_revision": snapshot.run_revision,
                    "last_event_sequence": snapshot.last_event_sequence,
                    "cancel_pending": self._cancel_pending,
                    "error": self._error,
                },
            ),
            tuple(self._observers.values()),
        )

    @staticmethod
    def _dispatch(
        event: RuntimeControlEvent,
        observers: tuple[Callable[[RuntimeControlEvent], None], ...],
    ) -> None:
        for observer in observers:
            try:
                observer(event)
            except Exception:
                logger.exception("Training Runtime control observer failed")

    def _next_inspection_sequence(self) -> int:
        with self._lock:
            self._inspection_sequence += 1
            return self._inspection_sequence

    @staticmethod
    def _command_fingerprint(
        command: ControlCommandEnvelope,
    ) -> tuple[object, ...]:
        return (
            command.session.target_instance_id,
            command.session.session_id,
            command.capability_id,
            command.capability_version,
            command.expected_state_revision,
            command.correlation_id,
            tuple(sorted(dict(command.payload).items())),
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
                "session is stale or belongs to another training observer"
            )

    def _unsubscribe(self, token: str) -> None:
        with self._lock:
            self._observers.pop(token, None)

    def _ensure_open_locked(self) -> None:
        if self._closed:
            raise RuntimeControlError("training observer is closed")


class TrainingRunObserverRuntimeTargetProvider:
    def __init__(
        self,
        observer_ref: TrainingRunObserverRef | None = None,
    ) -> None:
        if observer_ref is not None and not isinstance(
            observer_ref,
            TrainingRunObserverRef,
        ):
            raise TypeError("observer_ref must be a TrainingRunObserverRef")
        self._observer_ref = observer_ref

    @property
    def provider_id(self) -> str:
        return TRAINING_OBSERVER_PROVIDER_ID

    def descriptors(
        self,
        context: RuntimeCatalogContext,
    ) -> tuple[RunInspectionTargetDescriptor, ...]:
        mode_ids = SUPPORTED_TRAINING_PROGRAM_MODE_IDS
        # Observation and owner cancellation are subject operations. Current
        # projection, including an unresolved one, cannot hide an exact run.
        mode_supported = True
        resolved = None
        resolution_error = ""
        if self._observer_ref is not None:
            try:
                resolved = _resolve_training_run(self._observer_ref)
            except Exception as exc:
                resolution_error = f"{type(exc).__name__}: {exc}"
        project_matches = bool(
            self._observer_ref is not None
            and context.project_id == self._observer_ref.project_id
            and context.project_revision == self._observer_ref.project_revision
        )
        ready = bool(
            mode_supported
            and resolved is not None
            and project_matches
            and not resolution_error
        )
        if not mode_supported:
            blocking_reason = (
                f"Training Observer is unavailable in mode {context.program_mode}"
            )
        elif self._observer_ref is None:
            blocking_reason = "Open Run and inspect from one exact training run"
        elif not project_matches:
            blocking_reason = (
                "Training run project binding does not match Runtime context"
            )
        elif resolution_error:
            blocking_reason = resolution_error
        else:
            blocking_reason = None
        metadata: dict[str, object] = {
            "read_only_observer": True,
            "owner_cancel": True,
        }
        if resolved is not None:
            snapshot = resolved.store.snapshot()
            metadata.update(
                {
                    "run_id": snapshot.run_id,
                    "experiment_id": snapshot.experiment_id,
                    "run_state": snapshot.run_state.value,
                    "run_revision": snapshot.run_revision,
                    "attempt_number": snapshot.attempt_number,
                    "task_ref": resolved.task_ref,
                    "spec_ref": snapshot.spec_ref,
                    "spec_digest": snapshot.spec_digest,
                }
            )
        return (
            RunInspectionTargetDescriptor(
                target_id=TRAINING_OBSERVER_TARGET_ID,
                provider_id=self.provider_id,
                target_version=TRAINING_OBSERVER_TARGET_VERSION,
                display_name="Training run",
                description=(
                    "Observe one exact owner-controlled training run, its metrics, "
                    "logs, checkpoints and artifacts."
                ),
                mode_ids=mode_ids,
                risk_class=RuntimeRiskClass.COMPUTE,
                channel_kinds=(
                    RuntimeChannelKind.TABLE,
                    RuntimeChannelKind.METRIC_SERIES,
                    RuntimeChannelKind.TIMELINE_EVENT,
                    RuntimeChannelKind.TEXT,
                    RuntimeChannelKind.ARTIFACT,
                ),
                actions=(
                    RuntimeCapabilityRef(
                        "stop",
                        TRAINING_OBSERVER_CANCEL,
                        TRAINING_OBSERVER_CAPABILITY_VERSION,
                    ),
                ),
                available=mode_supported,
                ready=ready,
                blocking_reason=blocking_reason,
                display_order=35,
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
            request.target_id != TRAINING_OBSERVER_TARGET_ID
            or request.provider_id != self.provider_id
            or request.target_version != TRAINING_OBSERVER_TARGET_VERSION
        ):
            raise WorkbenchContractError("training observer target identity mismatch")
        if request.configuration or request.source is not None or request.subjects:
            raise WorkbenchContractError(
                "training observer accepts no source, subjects or configuration"
            )
        if (
            not descriptor.available
            or not descriptor.ready
            or self._observer_ref is None
        ):
            raise WorkbenchTargetUnavailableError(
                descriptor.blocking_reason or "training observer is unavailable"
            )
        resolved = _resolve_training_run(self._observer_ref)
        hub = InProcessRuntimeInspectionHub()
        backend = TrainingRunObserverControlBackend(
            resolved_run=resolved,
            inspection_hub=hub,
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


__all__ = [
    "TRAINING_ARTIFACTS_CHANNEL",
    "TRAINING_CHECKPOINT_CHANNEL",
    "TRAINING_EVENTS_CHANNEL",
    "TRAINING_ISSUES_CHANNEL",
    "TRAINING_LOGS_CHANNEL",
    "TRAINING_METRICS_CHANNEL",
    "TRAINING_OBSERVER_PROVIDER_ID",
    "TRAINING_OBSERVER_TARGET_ID",
    "TRAINING_PROGRESS_CHANNEL",
    "TRAINING_RESULT_CHANNEL",
    "TRAINING_SPEC_CHANNEL",
    "TRAINING_SUMMARY_CHANNEL",
    "TrainingRunObserverControlBackend",
    "TrainingRunObserverRef",
    "TrainingRunObserverRuntimeTargetProvider",
    "build_training_run_observer_ref",
]
