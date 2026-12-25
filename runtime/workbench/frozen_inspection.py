"""Reusable Qt-free control boundary for immutable inspection snapshots."""

from __future__ import annotations

import threading
import uuid
from collections.abc import Callable, Mapping
from math import isfinite
from types import MappingProxyType
from typing import Any

from runtime.control import (
    CORE_CONTRACT_VERSION,
    ControlCommandEnvelope,
    RuntimeControlError,
    RuntimeSessionRef,
    RuntimeStateSnapshot,
    RuntimeTargetDescriptor,
    TargetIdentityMismatchError,
    UnsupportedCapabilityError,
)
from runtime.inspection import (
    InProcessRuntimeInspectionHub,
    RuntimeChannelDescriptor,
)


def _freeze_portable_state(
    value: object,
    *,
    path: str = "state",
    depth: int = 0,
) -> object:
    """Validate and recursively freeze owner-published control state."""

    if depth > 16:
        raise ValueError(f"{path} exceeds the maximum nesting depth")
    if value is None or isinstance(value, (str, bool, int)):
        return value
    if isinstance(value, float):
        if not isfinite(value):
            raise ValueError(f"{path} contains a non-finite number")
        return value
    if isinstance(value, Mapping):
        if any(not isinstance(key, str) for key in value):
            raise TypeError(f"{path} mapping keys must be strings")
        return MappingProxyType(
            {
                key: _freeze_portable_state(
                    item,
                    path=f"{path}.{key}",
                    depth=depth + 1,
                )
                for key, item in value.items()
            }
        )
    if isinstance(value, (tuple, list)):
        return tuple(
            _freeze_portable_state(
                item,
                path=f"{path}[{index}]",
                depth=depth + 1,
            )
            for index, item in enumerate(value)
        )
    raise TypeError(f"{path} contains unsupported {type(value).__name__}")


class _FrozenControlSubscription:
    def __init__(
        self,
        backend: "FrozenInspectionControlBackend",
        token: str,
    ) -> None:
        self._backend = backend
        self._token = token
        self._closed = False

    def close(self) -> None:
        if self._closed:
            return
        self._closed = True
        self._backend._unsubscribe(self._token)


class FrozenInspectionControlBackend:
    """Attach one immutable owner snapshot and reject every command.

    Owners supply exact channel descriptors and a publisher.  This class owns
    only the generic attach/detach control lifecycle; it never resolves or
    executes domain work.
    """

    def __init__(
        self,
        *,
        target: RuntimeTargetDescriptor,
        state: Mapping[str, Any],
        inspection_hub: InProcessRuntimeInspectionHub,
        channels: tuple[RuntimeChannelDescriptor, ...],
        publish_snapshot: Callable[[str], None],
    ) -> None:
        if not isinstance(target, RuntimeTargetDescriptor):
            raise TypeError("target must be a RuntimeTargetDescriptor")
        if target.capabilities:
            raise ValueError("a frozen inspection target cannot publish capabilities")
        if not isinstance(inspection_hub, InProcessRuntimeInspectionHub):
            raise TypeError("inspection_hub must be an InProcessRuntimeInspectionHub")
        if not isinstance(state, Mapping):
            raise TypeError("state must be a mapping")
        if not callable(publish_snapshot):
            raise TypeError("publish_snapshot must be callable")
        owned_channels = tuple(channels)
        if not owned_channels:
            raise ValueError("a frozen inspection target requires channels")
        if any(
            not isinstance(channel, RuntimeChannelDescriptor)
            for channel in owned_channels
        ):
            raise TypeError("channels contain an invalid descriptor")
        self._target = target
        frozen_state = _freeze_portable_state(state)
        assert isinstance(frozen_state, Mapping)
        self._state_value = frozen_state
        self._inspection_hub = inspection_hub
        self._channels = owned_channels
        self._publish_snapshot = publish_snapshot
        self._session_id: str | None = None
        self._last_detached_session_id: str | None = None
        self._state_revision = 0
        self._observers: dict[str, Callable] = {}
        self._lock = threading.RLock()
        self._closed = False

    def describe_target(self) -> RuntimeTargetDescriptor:
        return self._target

    def attach(self) -> tuple[RuntimeSessionRef, RuntimeStateSnapshot]:
        with self._lock:
            self._ensure_open_locked()
            if self._session_id is not None:
                raise RuntimeControlError("frozen inspection target is already attached")
            self._session_id = uuid.uuid4().hex
            self._last_detached_session_id = None
            self._state_revision = 0
            session = self._session_ref_locked()
        try:
            self._inspection_hub.register_session(
                session.session_id,
                self._channels,
            )
            self._publish_snapshot(session.session_id)
        except Exception:
            self._inspection_hub.close_session(session.session_id)
            with self._lock:
                self._session_id = None
            raise
        with self._lock:
            self._state_revision = 1
            current = self._session_ref_locked()
            return current, self._state_snapshot_locked(current)

    def get_state(self, session: RuntimeSessionRef) -> RuntimeStateSnapshot:
        with self._lock:
            self._require_session_locked(session)
            current = self._session_ref_locked()
            return self._state_snapshot_locked(current)

    def submit(
        self,
        session: RuntimeSessionRef,
        command: ControlCommandEnvelope,
    ):
        del command
        with self._lock:
            self._require_session_locked(session)
        raise UnsupportedCapabilityError(
            "frozen inspection targets are read-only and publish no commands"
        )

    def subscribe(self, session: RuntimeSessionRef, observer: Callable):
        if not callable(observer):
            raise TypeError("observer must be callable")
        with self._lock:
            self._require_session_locked(session)
            token = uuid.uuid4().hex
            self._observers[token] = observer
        return _FrozenControlSubscription(self, token)

    def detach(self, session: RuntimeSessionRef) -> None:
        with self._lock:
            if (
                self._session_id is None
                and session.session_id == self._last_detached_session_id
            ):
                return
            self._require_session_locked(session)
            detached_id = self._session_id
            self._session_id = None
            self._last_detached_session_id = detached_id
            self._observers.clear()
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

    def _state_snapshot_locked(
        self,
        session: RuntimeSessionRef,
    ) -> RuntimeStateSnapshot:
        return RuntimeStateSnapshot(
            session=session,
            state_schema_version=self._target.state_schema_version,
            state=self._state_value,
        )

    def _session_ref_locked(self) -> RuntimeSessionRef:
        if self._session_id is None:
            raise RuntimeControlError("frozen inspection target has no session")
        return RuntimeSessionRef(
            target_instance_id=self._target.target_instance_id,
            session_id=self._session_id,
            state_revision=self._state_revision,
            backend_contract_version=CORE_CONTRACT_VERSION,
        )

    def _require_session_locked(self, session: RuntimeSessionRef) -> None:
        self._ensure_open_locked()
        if (
            self._session_id is None
            or session.session_id != self._session_id
            or session.target_instance_id != self._target.target_instance_id
            or session.backend_contract_version != CORE_CONTRACT_VERSION
        ):
            raise TargetIdentityMismatchError(
                "session is stale or belongs to another frozen inspection target"
            )

    def _unsubscribe(self, token: str) -> None:
        with self._lock:
            self._observers.pop(token, None)

    def _ensure_open_locked(self) -> None:
        if self._closed:
            raise RuntimeControlError("frozen inspection target is closed")


__all__ = ["FrozenInspectionControlBackend"]
