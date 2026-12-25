"""Capture-owned Run and inspect target for image/video/live source preview."""

from __future__ import annotations

import logging
import threading
import uuid
from collections import deque
from collections.abc import Callable, Mapping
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

from .source_provider import CaptureSourceProvider

logger = logging.getLogger("screen_selector.capture.runtime_preview")

SOURCE_PREVIEW_PROVIDER_ID = "screph.capture"
SOURCE_PREVIEW_TARGET_ID = "screph.capture.source_preview"
SOURCE_PREVIEW_TARGET_VERSION = "1.0"
SOURCE_PREVIEW_START = "capture.runtime.preview.start"
SOURCE_PREVIEW_STOP = "capture.runtime.preview.stop"
SOURCE_PREVIEW_CAPABILITY_VERSION = "1.0"
SOURCE_PREVIEW_STATE_SCHEMA = "screph.capture.source-preview.state.v1"
SOURCE_BASE_FRAME_CHANNEL = "source.base_frame"
SOURCE_TELEMETRY_CHANNEL = "source.telemetry"

_START_STATES = frozenset({"idle", "stopped", "finished", "error"})
_STOP_STATES = frozenset({"starting", "running", "error"})
_ACTIVE_STATES = frozenset({"starting", "running", "stopping"})


class _ControlSubscription:
    def __init__(self, backend: "SourcePreviewControlBackend", subscription_id: str):
        self._backend = backend
        self._subscription_id = subscription_id
        self._closed = False

    def close(self) -> None:
        if self._closed:
            return
        self._closed = True
        self._backend._unsubscribe(self._subscription_id)


class SourcePreviewControlBackend:
    """One bounded source reader session with base-frame inspection output."""

    def __init__(
        self,
        *,
        source_provider: SourceProvider,
        source_spec: SourceSpec,
        inspection_hub: InProcessRuntimeInspectionHub,
        target_instance_id: str | None = None,
    ) -> None:
        if not isinstance(source_provider, SourceProvider):
            raise TypeError("source_provider must implement SourceProvider")
        if not isinstance(source_spec, SourceSpec):
            raise TypeError("source_spec must be a SourceSpec")
        self._source_provider = source_provider
        self._source_spec = source_spec
        self._inspection_hub = inspection_hub
        self._target_instance_id = target_instance_id or f"source-preview-{uuid.uuid4().hex}"
        self._session_id: str | None = None
        self._last_detached_session_id: str | None = None
        self._state = "idle"
        self._state_revision = 0
        self._event_sequence = 0
        self._inspection_sequence = 0
        self._error = ""
        self._frames_published = 0
        self._gaps_published = 0
        self._worker: threading.Thread | None = None
        self._source_session = None
        self._stop_requested = threading.Event()
        self._cleanup_retry = threading.Event()
        self._observers: dict[str, Callable[[RuntimeControlEvent], None]] = {}
        self._pending_events: deque[tuple[RuntimeControlEvent, tuple[Callable[[RuntimeControlEvent], None], ...]]] = deque()
        self._dispatching_events = False
        self._command_cache: dict[str, tuple[tuple[Any, ...], ControlAck]] = {}
        self._lock = threading.RLock()
        self._closed = False

    def describe_target(self) -> RuntimeTargetDescriptor:
        with self._lock:
            state = self._state
            start_available = state in _START_STATES and self._worker is None and self._source_session is None
            stop_available = state in _STOP_STATES and self._worker is not None
            return RuntimeTargetDescriptor(
                target_kind=SOURCE_PREVIEW_TARGET_ID,
                target_instance_id=self._target_instance_id,
                owner_id=SOURCE_PREVIEW_PROVIDER_ID,
                display_name="Capture source preview",
                state_schema_version=SOURCE_PREVIEW_STATE_SCHEMA,
                capabilities=(
                    ControlCapabilityDescriptor(
                        capability_id=SOURCE_PREVIEW_START,
                        version=SOURCE_PREVIEW_CAPABILITY_VERSION,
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
                            "emits_input": False,
                            "source_owner": self._source_provider.provider_id,
                        },
                        available=start_available,
                        unavailable_reason=(
                            None
                            if start_available
                            else f"start is unavailable while target is {state}"
                        ),
                    ),
                    ControlCapabilityDescriptor(
                        capability_id=SOURCE_PREVIEW_STOP,
                        version=SOURCE_PREVIEW_CAPABILITY_VERSION,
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
                        safety_metadata={"closes_source": True},
                        available=stop_available,
                        unavailable_reason=(
                            None
                            if stop_available
                            else f"stop is unavailable while target is {state}"
                        ),
                    ),
                ),
                metadata={
                    "source_id": self._source_spec.source_id,
                    "source_kind": self._source_spec.kind.value,
                    "source_revision": self._source_spec.source_revision,
                },
            )

    def attach(self) -> tuple[RuntimeSessionRef, RuntimeStateSnapshot]:
        with self._lock:
            self._ensure_open_locked()
            if self._session_id is not None:
                raise RuntimeControlError("source preview is already attached")
            self._session_id = uuid.uuid4().hex
            self._last_detached_session_id = None
            self._state = "idle"
            self._state_revision = 0
            self._event_sequence = 0
            self._inspection_sequence = 0
            self._error = ""
            self._frames_published = 0
            self._gaps_published = 0
            self._command_cache.clear()
            self._stop_requested.clear()
            session = self._session_ref_locked()
            channels = self._inspection_channels()
        self._inspection_hub.register_session(session.session_id, channels)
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
        source_to_close = None
        with self._lock:
            self._require_session_locked(session)
            fingerprint = self._command_fingerprint(command)
            cached = self._command_cache.get(command.command_id)
            if cached is not None:
                cached_fingerprint, ack = cached
                if cached_fingerprint != fingerprint:
                    raise RuntimeControlError(
                        "command_id was reused for a different source preview command"
                    )
                return ack
            validate_command_route(
                self.describe_target(),
                command,
                actual_state_revision=self._state_revision,
            )
            if command.payload:
                raise RuntimeControlError("source preview commands accept no payload")
            if command.capability_id == SOURCE_PREVIEW_START:
                self._stop_requested.clear()
                self._cleanup_retry.clear()
                self._state = "starting"
                self._error = ""
                self._state_revision += 1
                self._queue_event_locked("state.changed")
                thread_to_start = threading.Thread(
                    target=self._run_source,
                    name=f"runtime-source-preview-{session.session_id[:8]}",
                    daemon=True,
                )
                self._worker = thread_to_start
                ack = ControlAck(
                    command_id=command.command_id,
                    correlation_id=command.correlation_id,
                    status=AckStatus.ACCEPTED,
                    resulting_state_revision=self._state_revision,
                )
            elif command.capability_id == SOURCE_PREVIEW_STOP:
                self._stop_requested.set()
                self._cleanup_retry.set()
                self._state = "stopping"
                self._state_revision += 1
                self._queue_event_locked("state.changed")
                source_to_close = self._source_session
                ack = ControlAck(
                    command_id=command.command_id,
                    correlation_id=command.correlation_id,
                    status=AckStatus.ACCEPTED,
                    resulting_state_revision=self._state_revision,
                )
            else:
                raise RuntimeControlError(
                    f"unsupported source preview capability: {command.capability_id}"
                )
            self._command_cache[command.command_id] = (fingerprint, ack)
        self._dispatch_pending_events()
        if source_to_close is not None:
            source_to_close.close("user_stop")
        if thread_to_start is not None:
            with self._lock:
                # A synchronous starting observer may already have detached.
                if self._worker is not thread_to_start or self._session_id != session.session_id:
                    return ack
                try:
                    thread_to_start.start()
                except Exception as exc:
                    self._worker = None
                    self._state = "error"
                    self._error = f"Source worker start failed: {type(exc).__name__}: {exc}"
                    self._state_revision += 1
                    ack = ControlAck(
                        command_id=command.command_id,
                        correlation_id=command.correlation_id,
                        status=AckStatus.FAILED,
                        resulting_state_revision=self._state_revision,
                        diagnostics={"error": self._error},
                    )
                    self._command_cache[command.command_id] = (fingerprint, ack)
                    self._queue_event_locked("state.changed")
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
            subscription_id = uuid.uuid4().hex
            self._observers[subscription_id] = observer
        return _ControlSubscription(self, subscription_id)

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
            source = self._source_session
            worker = self._worker
            if worker is not None and worker.ident is None:
                # Cancel an unstarted reservation before submit can launch it.
                self._worker = None
                worker = None
            if worker is threading.current_thread():
                raise RuntimeControlError("source preview cannot synchronously detach from its reader callback")
        if source is not None:
            source.close("session_detach")
        if worker is not None and worker is not threading.current_thread():
            worker.join(timeout=5.0)
            if worker.is_alive():
                raise RuntimeControlError(
                    "source preview worker did not stop within detach deadline"
                )
        with self._lock:
            self._require_session_locked(session)
            self._queue_event_locked("session.detached")
            detached_id = self._session_id
            self._session_id = None
            self._last_detached_session_id = detached_id
            self._observers.clear()
            self._command_cache.clear()
            self._worker = None
            self._source_session = None
        self._dispatch_pending_events()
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

    def _run_source(self) -> None:
        session_id = ""
        source_session = None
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
                    source_session.close("stale_session")
                    return
                self._source_session = source_session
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
                        self._publish_gap(packet)
                    elif isinstance(packet, SourceFrame):
                        self._publish_frame(packet)
                    else:
                        raise RuntimeError(
                            f"source provider returned unsupported packet {type(packet)}"
                        )
                if self._stop_requested.is_set():
                    terminal_state = "stopped"
        except Exception as exc:
            if self._stop_requested.is_set():
                terminal_state = "stopped"
            else:
                terminal_state = "error"
                error = f"{type(exc).__name__}: {exc}"
                logger.exception("Source preview failed")
        finally:
            if source_session is not None:
                source_error = error
                while True:
                    self._cleanup_retry.clear()
                    try:
                        source_session.close(terminal_state)
                        break
                    except Exception as exc:
                        logger.exception("Failed to close source session")
                        close_error = f"Source close failed: {type(exc).__name__}: {exc}"
                        error = f"{source_error}; {close_error}" if source_error else close_error
                        with self._lock:
                            self._source_session = source_session
                            self._state = "error"
                            self._error = error
                            self._state_revision += 1
                            self._queue_event_locked("state.changed")
                        self._dispatch_pending_events()
                        # Retain the native owner thread until an explicit stop
                        # or detach requests another cleanup attempt.
                        self._cleanup_retry.wait()
                        terminal_state = "stopped" if self._stop_requested.is_set() else terminal_state
                        error = source_error
            with self._lock:
                if self._session_id != session_id:
                    return
                self._source_session = None
                self._worker = None
                self._state = terminal_state
                self._error = error
                self._state_revision += 1
                self._queue_event_locked("state.changed")
            self._dispatch_pending_events()

    def _publish_frame(self, frame: SourceFrame) -> None:
        handle = self._inspection_hub.payload_registry.publish(
            session_id=frame.frame_ref.session_id,
            channel_id=SOURCE_BASE_FRAME_CHANNEL,
            payload=frame.pixels,
            media_type="application/x-screph-bgra8",
            frame_ref=frame.frame_ref,
        )
        with self._lock:
            self._inspection_sequence += 1
            frame_sequence = self._inspection_sequence
            self._frames_published += 1
            frame_count = self._frames_published
            gap_count = self._gaps_published
        self._inspection_hub.publish(
            RuntimeChannelSample(
                session_id=frame.frame_ref.session_id,
                channel_id=SOURCE_BASE_FRAME_CHANNEL,
                sequence=frame_sequence,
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
        with self._lock:
            self._inspection_sequence += 1
            telemetry_sequence = self._inspection_sequence
        self._inspection_hub.publish(
            RuntimeChannelSample(
                session_id=frame.frame_ref.session_id,
                channel_id=SOURCE_TELEMETRY_CHANNEL,
                sequence=telemetry_sequence,
                frame_ref=frame.frame_ref,
                inline_payload={
                    "frames_published": frame_count,
                    "gaps_published": gap_count,
                },
            )
        )

    def _publish_gap(self, gap: SourceGap) -> None:
        with self._lock:
            self._inspection_sequence += 1
            sequence = self._inspection_sequence
            self._gaps_published += 1
            gap_count = self._gaps_published
        self._inspection_hub.publish(
            RuntimeChannelSample(
                session_id=gap.session_id,
                channel_id=SOURCE_TELEMETRY_CHANNEL,
                sequence=sequence,
                inline_payload={
                    "gap_sequence": gap.sequence,
                    "gap_reason": gap.reason,
                    "gap_detail": gap.detail,
                    "gaps_published": gap_count,
                },
            )
        )

    def _inspection_channels(self) -> tuple[RuntimeChannelDescriptor, ...]:
        return (
            RuntimeChannelDescriptor(
                channel_id=SOURCE_BASE_FRAME_CHANNEL,
                owner_id=SOURCE_PREVIEW_PROVIDER_ID,
                display_name="Source frame",
                kind=RuntimeChannelKind.BASE_FRAME,
                schema_version="screph.bgra-frame.v1",
                durability=RuntimePayloadDurability.EPHEMERAL,
                coordinate_space=self._source_spec.coordinate_space.coordinate_space_id,
            ),
            RuntimeChannelDescriptor(
                channel_id=SOURCE_TELEMETRY_CHANNEL,
                owner_id=SOURCE_PREVIEW_PROVIDER_ID,
                display_name="Source telemetry",
                kind=RuntimeChannelKind.METRIC_SERIES,
                schema_version="screph.source-telemetry.v1",
                durability=RuntimePayloadDurability.INLINE,
            ),
        )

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
            state_schema_version=SOURCE_PREVIEW_STATE_SCHEMA,
            state={
                "state": self._state,
                "running": self._state in _ACTIVE_STATES,
                "source_id": self._source_spec.source_id,
                "source_kind": self._source_spec.kind.value,
                "source_revision": self._source_spec.source_revision,
                "frames_published": self._frames_published,
                "gaps_published": self._gaps_published,
                "error": self._error,
            },
        )

    def _session_ref_locked(self) -> RuntimeSessionRef:
        if self._session_id is None:
            raise RuntimeControlError("source preview has no attached session")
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
                "session is stale or belongs to another source preview"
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
            },
        )
        observers = tuple(self._observers.values())
        self._pending_events.append((event, observers))

    def _dispatch_pending_events(self) -> None:
        with self._lock:
            if self._dispatching_events:
                return
            self._dispatching_events = True
        try:
            while True:
                with self._lock:
                    if not self._pending_events:
                        self._dispatching_events = False
                        return
                    event, observers = self._pending_events.popleft()
                for observer in observers:
                    try:
                        observer(event)
                    except Exception:
                        logger.exception("Source preview control observer failed")
        except BaseException:
            with self._lock:
                self._dispatching_events = False
            raise

    def _unsubscribe(self, subscription_id: str) -> None:
        with self._lock:
            self._observers.pop(subscription_id, None)

    def _ensure_open_locked(self) -> None:
        if self._closed:
            raise RuntimeControlError("source preview backend is closed")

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


class CaptureSourcePreviewRuntimeTargetProvider:
    def __init__(
        self,
        source_provider: SourceProvider | None = None,
    ) -> None:
        self._source_provider = source_provider or CaptureSourceProvider()

    @property
    def provider_id(self) -> str:
        return SOURCE_PREVIEW_PROVIDER_ID

    def descriptors(
        self,
        context: RuntimeCatalogContext,
    ) -> tuple[RunInspectionTargetDescriptor, ...]:
        mode_ids = ("general", "gui_automation", "industrial", "uav")
        mode_supported = context.program_mode in mode_ids
        source = context.source
        source_supported = bool(
            source is not None
            and source.kind in self._source_provider.supported_kinds()
        )
        ready = mode_supported and source_supported
        if not mode_supported:
            blocking_reason = (
                f"Source preview is unavailable in mode {context.program_mode}"
            )
        elif source is None:
            blocking_reason = "Select an exact SourceSpec"
        elif not source_supported:
            blocking_reason = (
                f"Capture provider does not support {source.kind.value} source"
            )
        else:
            blocking_reason = None
        return (
            RunInspectionTargetDescriptor(
                target_id=SOURCE_PREVIEW_TARGET_ID,
                provider_id=self.provider_id,
                target_version=SOURCE_PREVIEW_TARGET_VERSION,
                display_name="Source preview",
                description="Exact image, video or live Capture source preview.",
                mode_ids=mode_ids,
                risk_class=RuntimeRiskClass.READ_ONLY,
                source_kinds=self._source_provider.supported_kinds(),
                channel_kinds=(
                    RuntimeChannelKind.BASE_FRAME,
                    RuntimeChannelKind.METRIC_SERIES,
                ),
                actions=(
                    RuntimeCapabilityRef(
                        "start",
                        SOURCE_PREVIEW_START,
                        SOURCE_PREVIEW_CAPABILITY_VERSION,
                    ),
                    RuntimeCapabilityRef(
                        "stop",
                        SOURCE_PREVIEW_STOP,
                        SOURCE_PREVIEW_CAPABILITY_VERSION,
                    ),
                ),
                available=mode_supported,
                ready=ready,
                blocking_reason=blocking_reason,
                display_order=10,
                metadata={
                    "source_owner": self._source_provider.provider_id,
                    "actuation": False,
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
            request.target_id != SOURCE_PREVIEW_TARGET_ID
            or request.provider_id != self.provider_id
            or request.target_version != SOURCE_PREVIEW_TARGET_VERSION
        ):
            raise WorkbenchContractError("source preview target identity mismatch")
        if request.configuration:
            raise WorkbenchContractError(
                "source preview target accepts SourceSpec, not configuration"
            )
        if request.subjects:
            raise WorkbenchContractError("source preview target accepts no subjects")
        if request.source is None or request.source != context.source:
            raise WorkbenchContractError(
                "source preview requires the exact catalog SourceSpec"
            )
        if not descriptor.available or not descriptor.ready:
            raise WorkbenchTargetUnavailableError(
                descriptor.blocking_reason or "source preview is unavailable"
            )
        hub = InProcessRuntimeInspectionHub()
        backend = SourcePreviewControlBackend(
            source_provider=self._source_provider,
            source_spec=request.source,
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
    "CaptureSourcePreviewRuntimeTargetProvider",
    "SOURCE_BASE_FRAME_CHANNEL",
    "SOURCE_PREVIEW_CAPABILITY_VERSION",
    "SOURCE_PREVIEW_PROVIDER_ID",
    "SOURCE_PREVIEW_START",
    "SOURCE_PREVIEW_STOP",
    "SOURCE_PREVIEW_TARGET_ID",
    "SOURCE_PREVIEW_TARGET_VERSION",
    "SOURCE_TELEMETRY_CHANNEL",
    "SourcePreviewControlBackend",
]
