"""In-process client for one execution control backend.

The adapter is deliberately transport-free.  It gives local tools the same
client boundary that a future transport must implement, owns one attachment,
and validates the ordered event stream before notifying UI consumers.
"""

from __future__ import annotations

import logging
import threading
import uuid
from contextlib import contextmanager
from collections.abc import Iterator

from .contracts import (
    ControlAck,
    ControlCommandEnvelope,
    RuntimeControlEvent,
    RuntimeSessionRef,
    RuntimeStateSnapshot,
    RuntimeTargetDescriptor,
    RuntimeControlError,
    TargetIdentityMismatchError,
    validate_next_event,
)
from .ports import AttachResult, ControlSubscription, RuntimeControlBackend, RuntimeControlObserver

logger = logging.getLogger("runtime.control.client")


class _LocalSubscription:
    def __init__(
        self,
        client: "InProcessRuntimeControlClient",
        subscription_id: str,
    ):
        self._client = client
        self._subscription_id = subscription_id
        self._closed = False

    def close(self) -> None:
        if self._closed:
            return
        self._client._unsubscribe(self._subscription_id)
        self._closed = True


class InProcessRuntimeControlClient:
    """One retained backend attachment; successful cleanup alone releases it."""

    def __init__(self, backend: RuntimeControlBackend, *, close_backend: bool = False) -> None:
        if not isinstance(backend, RuntimeControlBackend):
            raise TypeError("backend must implement RuntimeControlBackend")
        self._backend = backend
        self._close_backend = bool(close_backend)
        self._session: RuntimeSessionRef | None = None
        self._last_detached_session_id: str | None = None
        self._last_event_sequence = 0
        self._upstream_subscription: ControlSubscription | None = None
        self._observers: dict[str, RuntimeControlObserver] = {}
        self._lock = threading.RLock()
        self._closed = False
        self._closing = False
        self._attaching = False
        self._detaching = False
        self._inflight = 0
        self._epoch = 0
        self._cleanup_running = False
        self._backend_detached = False
        self._backend_closed = False

    @property
    def current_session(self) -> RuntimeSessionRef | None:
        with self._lock:
            return self._session

    @property
    def last_event_sequence(self) -> int:
        with self._lock:
            return self._last_event_sequence

    @contextmanager
    def _io(self, session: RuntimeSessionRef | None = None) -> Iterator[int]:
        with self._lock:
            self._ensure_open_locked()
            if self._attaching or self._detaching or self._cleanup_running:
                raise RuntimeControlError("runtime control attachment is busy or awaiting cleanup")
            if session is not None:
                self._require_session_locked(session)
            epoch = self._epoch
            self._inflight += 1
        try:
            yield epoch
        finally:
            with self._lock:
                self._inflight -= 1

    def describe_target(self) -> RuntimeTargetDescriptor:
        with self._io():
            return self._backend.describe_target()

    def attach(self) -> AttachResult:
        with self._lock:
            self._ensure_open_locked()
            if self._session is not None or self._attaching or self._detaching or self._inflight or self._cleanup_running:
                raise RuntimeControlError("runtime control client is already attached or awaiting cleanup")
            self._attaching = True
            self._epoch += 1
            epoch = self._epoch
            self._inflight += 1
            self._backend_detached = False
        try:
            session, initial = self._backend.attach()
            # Adopt the exact returned attachment before reading followup state.
            with self._lock:
                self._session = session
                self._last_detached_session_id = None
                self._last_event_sequence = 0
                self._observers.clear()
                self._ensure_attach_current_locked(epoch)
                self._require_session_locked(initial.session)
                self._session = initial.session
            upstream = self._backend.subscribe(session, lambda event: self._on_backend_event(epoch, event))
            with self._lock:
                self._upstream_subscription = upstream
                self._ensure_attach_current_locked(epoch)
            current = self._backend.get_state(session)
            with self._lock:
                self._ensure_attach_current_locked(epoch)
                self._require_session_locked(current.session)
                self._session = current.session
        except BaseException as error:
            with self._lock:
                self._inflight -= 1
                self._attaching = False
                self._detaching = True
            try:
                self._finish_cleanup(include_backend=False)
            except BaseException as cleanup_error:
                error.cleanup_owner = self
                error.cleanup_error = cleanup_error
                error.add_note("Runtime-control attachment rollback remains pending on its original client.")
            raise
        else:
            with self._lock:
                self._inflight -= 1
                self._attaching = False
            return current.session, current

    def _ensure_attach_current_locked(self, epoch: int) -> None:
        self._ensure_open_locked()
        if epoch != self._epoch or self._detaching:
            raise RuntimeControlError("runtime control attach was revoked")

    def get_state(self, session: RuntimeSessionRef) -> RuntimeStateSnapshot:
        with self._io(session) as epoch:
            snapshot = self._backend.get_state(session)
            with self._lock:
                self._require_session_locked(snapshot.session)
                if epoch != self._epoch or self._detaching:
                    raise RuntimeControlError("runtime control observation was revoked")
                if snapshot.session.state_revision >= self._session.state_revision:
                    self._session = snapshot.session
            return snapshot

    def submit(self, session: RuntimeSessionRef, command: ControlCommandEnvelope) -> ControlAck:
        with self._io(session):
            if command.session.session_id != session.session_id:
                raise TargetIdentityMismatchError("command belongs to another runtime-control session")
            # An acknowledged command still belongs to the caller if close was
            # requested during backend execution. Never replace it with a read.
            return self._backend.submit(session, command)

    def subscribe(self, session: RuntimeSessionRef, observer: RuntimeControlObserver) -> ControlSubscription:
        if not callable(observer):
            raise TypeError("observer must be callable")
        with self._lock:
            self._require_session_locked(session)
            if self._attaching or self._detaching or self._cleanup_running:
                raise RuntimeControlError("runtime control attachment is busy or awaiting cleanup")
            key = uuid.uuid4().hex
            self._observers[key] = observer
        return _LocalSubscription(self, key)

    def detach(self, session: RuntimeSessionRef) -> None:
        with self._lock:
            if self._session is None and session.session_id == self._last_detached_session_id:
                return
            self._require_session_identity_locked(session)
            self._detaching = True
        self._finish_cleanup(include_backend=False)

    def close(self) -> None:
        with self._lock:
            if self._closed:
                return
            self._closing = True
            self._detaching = True
        self._finish_cleanup(include_backend=self._close_backend)
        with self._lock:
            self._closed = True

    def _finish_cleanup(self, *, include_backend: bool) -> None:
        with self._lock:
            if self._inflight or self._attaching or self._cleanup_running:
                raise RuntimeControlError("runtime control cleanup is pending while owner I/O is active")
            self._cleanup_running = True
            session, upstream = self._session, self._upstream_subscription
        errors = []
        try:
            if session is not None and not self._backend_detached:
                try:
                    self._backend.detach(session)
                except Exception as error:
                    errors.append(error)
                else:
                    with self._lock:
                        self._backend_detached = True
            if upstream is not None:
                try:
                    upstream.close()
                except Exception as error:
                    errors.append(error)
                else:
                    with self._lock:
                        self._upstream_subscription = None
            if not errors:
                with self._lock:
                    if session is not None:
                        self._last_detached_session_id = session.session_id
                    self._session = None
                    self._observers.clear()
                    self._detaching = False
                if include_backend and not self._backend_closed:
                    close = getattr(self._backend, "close", None)
                    if not callable(close):
                        raise RuntimeControlError("owned runtime backend does not publish close proof")
                    close()
                    self._backend_closed = True
            if errors:
                raise RuntimeControlError("runtime control cleanup failed: " + "; ".join(map(str, errors))) from errors[0]
        finally:
            with self._lock:
                self._cleanup_running = False

    def _on_backend_event(self, epoch: int, event: RuntimeControlEvent) -> None:
        with self._lock:
            session = self._session
            if (session is None or epoch != self._epoch or self._closing or self._closed or self._detaching):
                return
            try:
                validate_next_event(session, self._last_event_sequence, event)
            except RuntimeControlError:
                logger.exception("Rejected invalid runtime-control event")
                return
            self._last_event_sequence = event.sequence
            observers = tuple(self._observers.items())
        for key, observer in observers:
            with self._lock:
                if epoch != self._epoch or self._closing or self._closed or self._detaching:
                    return
                if self._observers.get(key) is not observer:
                    continue
            try:
                observer(event)
            except Exception:
                logger.exception("Runtime-control client observer failed")

    def _unsubscribe(self, subscription_id: str) -> None:
        with self._lock:
            self._observers.pop(subscription_id, None)

    def _require_session_identity_locked(self, session: RuntimeSessionRef) -> None:
        active = self._session
        if active is None:
            raise TargetIdentityMismatchError("runtime control client is not attached")
        if (session.target_instance_id != active.target_instance_id or session.session_id != active.session_id
                or session.backend_contract_version != active.backend_contract_version):
            raise TargetIdentityMismatchError("session is stale or belongs to another runtime-control target")

    def _require_session_locked(self, session: RuntimeSessionRef) -> None:
        self._ensure_open_locked()
        self._require_session_identity_locked(session)

    def _ensure_open_locked(self) -> None:
        if self._closed or self._closing:
            raise RuntimeControlError("runtime control client is closed or closing")


__all__ = ["InProcessRuntimeControlClient"]
