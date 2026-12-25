"""In-process bounded inspection hub for first-party runtime targets."""

from __future__ import annotations

import logging
import threading
import uuid
from dataclasses import dataclass, field
from typing import Callable

from .contracts import (
    ArtifactPayloadRef,
    EphemeralPayloadHandle,
    RuntimeChannelDescriptor,
    RuntimeChannelSample,
    RuntimeInspectionSnapshot,
    RuntimePayloadDurability,
    UnknownInspectionSessionError,
    UnknownRuntimeChannelError,
)
from .payloads import BoundedEphemeralPayloadRegistry

logger = logging.getLogger("runtime.inspection.hub")


class InspectionSequenceError(RuntimeError):
    """A publisher skipped, duplicated or reordered a session sample."""


class _HubSubscription:
    def __init__(
        self,
        hub: "InProcessRuntimeInspectionHub",
        session_id: str,
        subscription_id: str,
    ) -> None:
        self._hub = hub
        self._session_id = session_id
        self._subscription_id = subscription_id
        self._closed = False

    def close(self) -> None:
        if self._closed:
            return
        self._hub._unsubscribe(self._session_id, self._subscription_id)
        self._closed = True


@dataclass(slots=True)
class _SessionState:
    channels: tuple[RuntimeChannelDescriptor, ...]
    channels_by_id: dict[str, RuntimeChannelDescriptor]
    revision: int = 0
    last_sequence: int = 0
    latest_by_channel: dict[str, RuntimeChannelSample] = field(default_factory=dict)
    observers: dict[str, Callable[[RuntimeInspectionSnapshot], None]] = field(
        default_factory=dict
    )


class InProcessRuntimeInspectionHub:
    """Owner publisher and Workbench read port for local targets.

    The hub retains only the latest sample per channel. Large data stays in the
    bounded payload registry and is addressed by an ephemeral handle.
    """

    def __init__(
        self,
        payload_registry: BoundedEphemeralPayloadRegistry | None = None,
    ) -> None:
        self._payload_registry = (
            payload_registry or BoundedEphemeralPayloadRegistry()
        )
        self._sessions: dict[str, _SessionState] = {}
        self._lock = threading.RLock()

    @property
    def payload_registry(self) -> BoundedEphemeralPayloadRegistry:
        return self._payload_registry

    def register_session(
        self,
        session_id: str,
        channels: tuple[RuntimeChannelDescriptor, ...],
    ) -> RuntimeInspectionSnapshot:
        normalized = str(session_id or "").strip()
        if not normalized:
            raise ValueError("session_id must be a non-empty string")
        owned_channels = tuple(channels)
        channel_ids = [channel.channel_id for channel in owned_channels]
        if not owned_channels:
            raise ValueError("an inspection session requires at least one channel")
        if len(channel_ids) != len(set(channel_ids)):
            raise ValueError("channels contain duplicate channel_id")
        with self._lock:
            if normalized in self._sessions:
                raise ValueError(f"inspection session is already registered: {normalized}")
            self._sessions[normalized] = _SessionState(
                channels=owned_channels,
                channels_by_id={channel.channel_id: channel for channel in owned_channels},
            )
            return self._snapshot_locked(normalized, self._sessions[normalized])

    def publish(self, sample: RuntimeChannelSample) -> RuntimeInspectionSnapshot:
        with self._lock:
            state = self._require_session_locked(sample.session_id)
            descriptor = state.channels_by_id.get(sample.channel_id)
            if descriptor is None:
                raise UnknownRuntimeChannelError(sample.channel_id)
            expected = state.last_sequence + 1
            if sample.sequence != expected:
                raise InspectionSequenceError(
                    f"expected inspection sequence {expected}, got {sample.sequence}"
                )
            self._validate_payload_kind(descriptor, sample)
            state.last_sequence = sample.sequence
            state.revision += 1
            state.latest_by_channel[sample.channel_id] = sample
            snapshot = self._snapshot_locked(sample.session_id, state)
            observers = tuple(state.observers.values())
        for observer in observers:
            try:
                observer(snapshot)
            except Exception:
                logger.exception("Runtime inspection observer failed")
        return snapshot

    def snapshot(self, session_id: str) -> RuntimeInspectionSnapshot:
        with self._lock:
            state = self._require_session_locked(session_id)
            return self._snapshot_locked(session_id, state)

    def subscribe(
        self,
        session_id: str,
        observer: Callable[[RuntimeInspectionSnapshot], None],
    ) -> _HubSubscription:
        if not callable(observer):
            raise TypeError("observer must be callable")
        with self._lock:
            state = self._require_session_locked(session_id)
            subscription_id = uuid.uuid4().hex
            state.observers[subscription_id] = observer
        return _HubSubscription(self, session_id, subscription_id)

    def resolve_payload(self, handle: EphemeralPayloadHandle) -> bytes:
        return self._payload_registry.resolve(handle)

    def close_session(self, session_id: str) -> None:
        normalized = str(session_id or "").strip()
        if not normalized:
            raise ValueError("session_id must be a non-empty string")
        with self._lock:
            state = self._sessions.pop(normalized, None)
            if state is None:
                return
            state.observers.clear()
        self._payload_registry.release_session(normalized)

    def close(self) -> None:
        with self._lock:
            session_ids = tuple(self._sessions)
        for session_id in session_ids:
            self.close_session(session_id)
        self._payload_registry.clear()

    def _unsubscribe(self, session_id: str, subscription_id: str) -> None:
        with self._lock:
            state = self._sessions.get(session_id)
            if state is not None:
                state.observers.pop(subscription_id, None)

    def _require_session_locked(self, session_id: str) -> _SessionState:
        normalized = str(session_id or "").strip()
        state = self._sessions.get(normalized)
        if state is None:
            raise UnknownInspectionSessionError(normalized or "<empty>")
        return state

    @staticmethod
    def _validate_payload_kind(
        descriptor: RuntimeChannelDescriptor,
        sample: RuntimeChannelSample,
    ) -> None:
        if descriptor.durability is RuntimePayloadDurability.EPHEMERAL:
            if not isinstance(sample.payload_ref, EphemeralPayloadHandle):
                raise ValueError(
                    f"channel {descriptor.channel_id} requires an ephemeral payload"
                )
        elif descriptor.durability is RuntimePayloadDurability.ARTIFACT:
            if not isinstance(sample.payload_ref, ArtifactPayloadRef):
                raise ValueError(
                    f"channel {descriptor.channel_id} requires an artifact payload"
                )
        elif sample.payload_ref is not None:
            raise ValueError(
                f"inline channel {descriptor.channel_id} must not publish a payload ref"
            )

    @staticmethod
    def _snapshot_locked(
        session_id: str,
        state: _SessionState,
    ) -> RuntimeInspectionSnapshot:
        latest = tuple(
            state.latest_by_channel[channel.channel_id]
            for channel in state.channels
            if channel.channel_id in state.latest_by_channel
        )
        return RuntimeInspectionSnapshot(
            session_id=session_id,
            revision=state.revision,
            channels=state.channels,
            latest_samples=latest,
            diagnostics={"last_sequence": state.last_sequence},
        )


__all__ = ["InProcessRuntimeInspectionHub", "InspectionSequenceError"]
