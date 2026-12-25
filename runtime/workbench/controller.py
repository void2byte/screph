"""Qt-free application controller for one Run and inspect target session."""

from __future__ import annotations

import logging
import threading
import uuid
from dataclasses import dataclass, replace
from contextlib import contextmanager
from enum import Enum
from typing import Any, Callable, Iterator, Mapping, cast

from runtime.control import (
    ControlAck,
    ControlCommandEnvelope,
    RuntimeControlEvent,
    RuntimeSessionRef,
    RuntimeStateSnapshot,
    StaleStateRevisionError,
)
from runtime.inspection import EphemeralPayloadHandle, RuntimeInspectionSnapshot
from runtime.scenarios import RuntimeSubjectRef
from runtime.sources import SourceSpec

from .attachment import RuntimeTargetAttachment
from .catalog import RuntimeTargetCatalog
from .contracts import (
    RuntimeCatalogContext,
    RuntimeOpenRequest,
    RuntimeTargetHandle,
    RunInspectionError,
    RunInspectionTargetDescriptor,
    UnknownRuntimeTargetError,
)

logger = logging.getLogger("runtime.workbench.controller")


class WorkbenchLifecycle(str, Enum):
    CATALOG_READY = "catalog_ready"
    OPENING = "opening"
    ATTACHED = "attached"
    ERROR = "error"
    CLOSED = "closed"


@dataclass(frozen=True, slots=True)
class RunInspectionState:
    context: RuntimeCatalogContext
    targets: tuple[RunInspectionTargetDescriptor, ...]
    selected_target_id: str | None
    lifecycle: WorkbenchLifecycle
    active_descriptor: RunInspectionTargetDescriptor | None = None
    session: RuntimeSessionRef | None = None
    control_snapshot: RuntimeStateSnapshot | None = None
    inspection_snapshot: RuntimeInspectionSnapshot | None = None
    last_ack: ControlAck | None = None
    last_event: RuntimeControlEvent | None = None
    error: str | None = None


class _ControllerSubscription:
    def __init__(
        self,
        controller: "RunInspectionController",
        subscription_id: str,
    ) -> None:
        self._controller = controller
        self._subscription_id = subscription_id
        self._closed = False

    def close(self) -> None:
        if self._closed:
            return
        self._controller._unsubscribe(self._subscription_id)
        self._closed = True


class RunInspectionController:
    """One generation-bound attachment, with explicit close/recovery commands."""

    def __init__(self, catalog: RuntimeTargetCatalog, context: RuntimeCatalogContext) -> None:
        if not isinstance(catalog, RuntimeTargetCatalog):
            raise TypeError("catalog must be a RuntimeTargetCatalog")
        if not isinstance(context, RuntimeCatalogContext):
            raise TypeError("context must be a RuntimeCatalogContext")
        targets = catalog.descriptors(context)
        selected = next((item.target_id for item in targets if item.ready),
                        targets[0].target_id if targets else None)
        self._catalog = catalog
        self._state = RunInspectionState(context, targets, selected, WorkbenchLifecycle.CATALOG_READY)
        self._attachment: RuntimeTargetAttachment | None = None
        self._generation: int = 0
        self._catalog_revision: int = 0
        self._close_revision: int = 0
        self._full_close_requested: bool = False
        self._observers: dict[str, Callable[[RunInspectionState], None]] = {}
        self._lock = threading.RLock()

    @property
    def state(self) -> RunInspectionState:
        with self._lock:
            return self._state

    @property
    def attachment_generation(self) -> int | None:
        """Transient owner identity, including backends which reuse session IDs."""
        with self._lock:
            return self._attachment.generation if self._attachment is not None else None

    def _is_current_locked(self, attachment: RuntimeTargetAttachment, *, allow_closing: bool = False) -> bool:
        return (self._attachment is attachment and attachment.generation == self._generation
                and self._state.lifecycle is not WorkbenchLifecycle.CLOSED
                and (allow_closing or (not attachment.closing and not self._full_close_requested)))

    @contextmanager
    def _owner_io(self) -> Iterator[tuple[RuntimeTargetAttachment, RuntimeTargetHandle, RunInspectionTargetDescriptor, RuntimeSessionRef]]:
        with self._lock:
            self._ensure_not_closed_locked()
            attachment, active, session = self._attachment, self._state.active_descriptor, self._state.session
            if attachment is None or active is None or session is None:
                raise RunInspectionError("no runtime target is attached")
        with attachment.pin():
            yield attachment, cast(RuntimeTargetHandle, attachment.handle), active, session

    def action_availability(self) -> Mapping[str, tuple[bool, str]]:
        with self._lock:
            if self._attachment is None or self._attachment.closing or self._full_close_requested:
                return {}
        with self._owner_io() as (attachment, handle, active, _session):
            target = handle.control_client.describe_target()
            by_identity = {(item.capability_id, item.version): item for item in target.capabilities}
            result = {}
            for action in active.actions:
                capability = by_identity.get((action.capability_id, action.capability_version))
                result[action.action_id] = ((False, "Owner backend does not publish the exact capability")
                    if capability is None else (capability.available, "" if capability.available else str(
                        capability.unavailable_reason or "Capability is unavailable")))
            with self._lock:
                return result if self._is_current_locked(attachment) else {}

    def describe_actions(self):
        """Read the exact active control surface under the existing I/O pin."""
        with self._owner_io() as (attachment, handle, active, session):
            target = handle.control_client.describe_target()
            if target.target_instance_id != session.target_instance_id or target.contract_version != session.backend_contract_version:
                raise RunInspectionError("runtime action surface belongs to another target")
            with self._lock:
                if not self._is_current_locked(attachment):
                    raise RunInspectionError("runtime action owner changed during observation")
            operations = getattr(handle, "command_operations", None)
            return session, active, target, operations is not None, bool(
                operations is not None and operations.supports_cancel is True)

    def command_operation(self, command: ControlCommandEnvelope, *, cancel=False,
                          expected_revision: int | None = None, expected_generation: int):
        """Observe/cancel an exact previously admitted command, never global stop."""
        from .command_operations import RuntimeCommandOutcome
        with self._owner_io() as (attachment, handle, _active, session):
            if type(expected_generation) is not int or attachment.generation != expected_generation:
                raise RunInspectionError("runtime_attachment_changed")
            if not self._same_session(session, command.session):
                raise RunInspectionError("runtime command belongs to another session")
            operations = getattr(handle, "command_operations", None)
            if operations is None:
                if cancel:
                    raise RunInspectionError("runtime_command_cancel_unsupported")
                return None
            if cancel:
                if operations.supports_cancel is not True:
                    raise RunInspectionError("runtime_command_cancel_unsupported")
                current = handle.control_client.get_state(session)
                if not self._same_session(current.session, session):
                    raise RunInspectionError("runtime_session_changed")
                if type(expected_revision) is not int or expected_revision < 0:
                    raise ValueError("runtime_expected_revision_required")
                if current.session.state_revision != expected_revision:
                    raise StaleStateRevisionError(expected_revision, current.session.state_revision)
                attachment.require_open_admission()
                outcome = operations.cancel_command(current.session, command.command_id,
                    command.correlation_id, expected_revision=expected_revision)
            else:
                attachment.require_open_admission()
                outcome = operations.command_status(session, command.command_id, command.correlation_id)
            if (not isinstance(outcome, RuntimeCommandOutcome)
                    or not self._same_session(outcome.session, command.session)
                    or outcome.command_id != command.command_id
                    or outcome.correlation_id != command.correlation_id):
                raise RunInspectionError("runtime command outcome identity mismatch")
            if not cancel:
                with self._lock:
                    if not self._is_current_locked(attachment):
                        raise RunInspectionError("runtime command observation was revoked")
            # An admitted cancellation's receipt survives a reentrant close,
            # exactly like submit_action's already observed control ACK.
            return outcome

    def resolve_inspection_payload(self, payload: EphemeralPayloadHandle) -> bytes:
        with self._owner_io() as (attachment, handle, _active, session):
            port = handle.inspection_port
            if port is None or payload.session_id != session.session_id:
                raise RunInspectionError("inspection payload belongs to another or unavailable runtime session")
            data = port.resolve_payload(payload)
            with self._lock:
                if not self._is_current_locked(attachment):
                    raise RunInspectionError("inspection payload owner is no longer active")
            return data

    def subscribe(self, observer: Callable[[RunInspectionState], None]) -> _ControllerSubscription:
        if not callable(observer):
            raise TypeError("observer must be callable")
        with self._lock:
            self._ensure_not_closed_locked()
            key = uuid.uuid4().hex
            self._observers[key] = observer
        return _ControllerSubscription(self, key)

    def refresh_catalog(self, context: RuntimeCatalogContext | None = None) -> RunInspectionState:
        with self._lock:
            self._ensure_not_closed_locked()
            if self._attachment is not None:
                raise RunInspectionError("cannot refresh catalog while a target is attached or opening")
            next_context = context or self._state.context
            self._catalog_revision += 1
            revision = self._catalog_revision
        targets = self._catalog.descriptors(next_context)
        with self._lock:
            if (revision != self._catalog_revision or self._full_close_requested
                    or self._state.lifecycle is WorkbenchLifecycle.CLOSED or self._attachment is not None):
                return self._state
            selected = self._state.selected_target_id
            if selected not in {item.target_id for item in targets}:
                selected = next((item.target_id for item in targets if item.ready), targets[0].target_id if targets else None)
            self._state = RunInspectionState(next_context, targets, selected, WorkbenchLifecycle.CATALOG_READY)
            state = self._state
        self._notify(state)
        return state

    def select_target(self, target_id: str) -> RunInspectionState:
        requested = str(target_id or "").strip()
        with self._lock:
            self._ensure_not_closed_locked()
            if self._attachment is not None:
                raise RunInspectionError("cannot change target while a session is attached or opening")
            if requested not in {item.target_id for item in self._state.targets}:
                raise UnknownRuntimeTargetError(requested or "<empty>")
            self._catalog_revision += 1
            self._state = RunInspectionState(self._state.context, self._state.targets, requested, WorkbenchLifecycle.CATALOG_READY)
            state = self._state
        self._notify(state)
        return state

    def open_selected(self, *, configuration: Mapping[str, Any], source: SourceSpec | None = None,
                      subjects: tuple[RuntimeSubjectRef, ...] = ()) -> RunInspectionState:
        with self._lock:
            self._ensure_not_closed_locked()
            if self._attachment is not None:
                raise RunInspectionError("a runtime target is already attached, opening or awaiting cleanup")
            target_id, context = self._state.selected_target_id, self._state.context
            if target_id is None:
                raise UnknownRuntimeTargetError("no runtime target is selected")
            self._generation += 1
            self._catalog_revision += 1
            attachment = RuntimeTargetAttachment(self._generation)
            self._attachment = attachment
            self._state = replace(self._state, lifecycle=WorkbenchLifecycle.OPENING, error=None)
            opening = self._state
        self._notify(opening)
        try:
            attachment.require_open_admission()
            context = context.with_target_configuration(target_id, configuration)
            if source is not None:
                context = context.with_source(source)
            descriptor = self._catalog.descriptor(target_id, context)
            request = RuntimeOpenRequest(target_id=descriptor.target_id, provider_id=descriptor.provider_id,
                target_version=descriptor.target_version, configuration=configuration, source=context.source, subjects=subjects)
            handle = self._catalog.open_target(request, context, attachment=attachment)
            attachment.require_open_admission()
            control = handle.control_client
            session, snapshot = control.attach()
            attachment.require_open_admission()
            subscription = control.subscribe(session, lambda event: self._on_control_event(attachment, event))
            attachment.adopt_control_subscription(subscription)
            attachment.require_open_admission()
            inspection = None
            port = handle.inspection_port
            if port is not None:
                inspection = port.snapshot(session.session_id)
                attachment.require_open_admission()
                subscription = port.subscribe(session.session_id, lambda value: self._on_inspection_snapshot(attachment, value))
                attachment.adopt_inspection_subscription(subscription)
            attachment.require_open_admission()
            targets = self._catalog.descriptors(context)
            with self._lock:
                if not self._is_current_locked(attachment):
                    raise RunInspectionError("runtime attachment was revoked while opening")
                self._state = RunInspectionState(context, targets, target_id, WorkbenchLifecycle.ATTACHED,
                    active_descriptor=descriptor, session=session, control_snapshot=snapshot, inspection_snapshot=inspection)
                state = self._state
        except BaseException as error:
            attachment.request_close()
            attachment.finish_open()
            try:
                attachment.finish_cleanup()
            except BaseException as cleanup_error:
                error.cleanup_owner = attachment
                error.cleanup_error = cleanup_error
                error.add_note("Session attachment cleanup remains pending on its original controller.")
            with self._lock:
                # Cleanup can call owner code. Its return does not authorize an
                # old open failure to replace a subsequently accepted attachment.
                if self._is_current_locked(attachment, allow_closing=True):
                    if attachment.cleanup_complete:
                        self._attachment = None
                    self._state = replace(self._state, context=context, lifecycle=WorkbenchLifecycle.ERROR,
                                          error=f"{type(error).__name__}: {error}")
                    state = self._state
                else:
                    state = None
            if state is not None:
                self._notify(state)
            raise
        else:
            attachment.finish_open()
        self._notify(state)
        return state

    @staticmethod
    def _same_session(first: RuntimeSessionRef, second: RuntimeSessionRef) -> bool:
        return (first.session_id == second.session_id and first.target_instance_id == second.target_instance_id
                and first.backend_contract_version == second.backend_contract_version)

    def _publish_snapshot(self, attachment: RuntimeTargetAttachment, snapshot: RuntimeStateSnapshot, *,
                          inspection: RuntimeInspectionSnapshot | None = None,
                          event: RuntimeControlEvent | None = None) -> RunInspectionState:
        with self._lock:
            if not self._is_current_locked(attachment):
                return self._state
            current = self._state.session
            if not self._same_session(current, snapshot.session):
                raise RunInspectionError("owner returned another runtime session")
            if snapshot.session.state_revision < current.state_revision:
                return self._state
            self._state = replace(self._state, lifecycle=WorkbenchLifecycle.ATTACHED,
                session=snapshot.session, control_snapshot=snapshot,
                inspection_snapshot=inspection if inspection is not None else self._state.inspection_snapshot,
                last_event=event if event is not None else self._state.last_event, error=None)
            state = self._state
        self._notify(state)
        return state

    def submit_action(self, action_id: str, payload: Mapping[str, Any] | None = None, *,
                      expected_revision: int | None = None) -> ControlAck:
        return self._submit_action(action_id, payload, expected_revision=expected_revision)[1]

    def submit_scoped_action(self, action_id: str, payload: Mapping[str, Any], *,
                             expected_session: RuntimeSessionRef, expected_revision: int, expected_generation: int):
        """Return the issued envelope with its ACK for exact command ownership."""
        if not isinstance(expected_session, RuntimeSessionRef):
            raise ValueError("runtime_expected_session_required")
        return self._submit_action(action_id, payload, expected_revision=expected_revision,
                                   expected_session=expected_session, expected_generation=expected_generation)

    def _submit_action(self, action_id, payload, *, expected_revision=None, expected_session=None, expected_generation=None):
        if expected_revision is not None and (type(expected_revision) is not int or expected_revision < 0):
            raise ValueError("expected_revision must be a non-negative integer")
        with self._owner_io() as (attachment, handle, active, session):
            try:
                if expected_session is not None and (type(expected_generation) is not int or attachment.generation != expected_generation):
                    raise RunInspectionError("runtime_attachment_changed")
                if expected_session is not None and not self._same_session(session, expected_session):
                    raise RunInspectionError("runtime_session_changed")
                current = handle.control_client.get_state(session)
                if not self._same_session(current.session, session):
                    raise RunInspectionError("runtime_session_changed")
                if expected_revision is not None and current.session.state_revision != expected_revision:
                    raise StaleStateRevisionError(expected_revision, current.session.state_revision)
                action = active.action(action_id)
                command = ControlCommandEnvelope(command_id=uuid.uuid4().hex, correlation_id=uuid.uuid4().hex,
                    session=current.session, capability_id=action.capability_id, capability_version=action.capability_version,
                    expected_state_revision=current.session.state_revision, payload=payload or {})
                attachment.require_open_admission()
                ack = handle.control_client.submit(current.session, command)
            except Exception as error:
                self._set_error(error, attachment)
                raise
            attachment.record_ack(command, ack)
            with self._lock:
                if self._is_current_locked(attachment, allow_closing=True):
                    self._state = replace(self._state, last_ack=ack)
                    state = self._state
                else:
                    state = None
            if state is not None:
                self._notify(state)
            # Observing an already acknowledged command never replays or erases it.
            try:
                attachment.require_open_admission()
                snapshot = handle.control_client.get_state(current.session)
                self._publish_snapshot(attachment, snapshot)
            except Exception as error:
                self._set_error(error, attachment)
            return command, ack

    def refresh_state(self) -> RunInspectionState:
        with self._lock:
            self._ensure_not_closed_locked()
            if self._attachment is None or self._state.session is None:
                return self._state
        with self._owner_io() as (attachment, handle, _active, session):
            try:
                snapshot = handle.control_client.get_state(session)
                attachment.require_open_admission()
                port = handle.inspection_port
                inspection = port.snapshot(session.session_id) if port is not None else None
                return self._publish_snapshot(attachment, snapshot, inspection=inspection)
            except Exception as error:
                self._set_error(error, attachment)
                raise

    def _close_attachment(self, *, full: bool) -> RunInspectionState:
        with self._lock:
            if self._state.lifecycle is WorkbenchLifecycle.CLOSED:
                if full:
                    return self._state
                raise RunInspectionError("Run and inspect controller is closed")
            if full:
                self._full_close_requested = True
            self._close_revision += 1
            close_revision = self._close_revision
            self._catalog_revision += 1
            attachment = self._attachment
            if attachment is not None:
                attachment.request_close()
        if attachment is not None:
            try:
                attachment.finish_cleanup()
            except Exception as error:
                self._set_error(error, attachment, allow_closing=True)
                raise
        with self._lock:
            if self._attachment is not attachment or close_revision != self._close_revision:
                raise RunInspectionError("runtime attachment owner changed during close")
            self._attachment = None
            if not full:
                self._full_close_requested = False
            self._state = RunInspectionState(self._state.context, self._state.targets,
                self._state.selected_target_id, WorkbenchLifecycle.CLOSED if full else WorkbenchLifecycle.CATALOG_READY,
                last_ack=attachment.last_ack if attachment is not None else self._state.last_ack)
            state = self._state
        self._notify(state)
        if full:
            with self._lock:
                self._observers.clear()
        return state

    def close_active(self) -> RunInspectionState:
        """Drain the exact attachment; explicit success also cancels failed full-close intent."""
        return self._close_attachment(full=False)

    def close(self) -> None:
        self._close_attachment(full=True)

    def _on_control_event(self, attachment: RuntimeTargetAttachment, event: RuntimeControlEvent) -> None:
        with self._lock:
            session = self._state.session
            if (not self._is_current_locked(attachment) or session is None
                    or event.session_id != session.session_id or event.target_instance_id != session.target_instance_id):
                return
        try:
            with attachment.pin():
                snapshot = attachment.handle.control_client.get_state(session)
                self._publish_snapshot(attachment, snapshot, event=event)
        except Exception as error:
            self._set_error(error, attachment)

    def _on_inspection_snapshot(self, attachment: RuntimeTargetAttachment, snapshot: RuntimeInspectionSnapshot) -> None:
        with self._lock:
            if (not self._is_current_locked(attachment) or self._state.session is None
                    or snapshot.session_id != self._state.session.session_id):
                return
            self._state = replace(self._state, inspection_snapshot=snapshot)
            state = self._state
        self._notify(state)

    def _set_error(self, error: BaseException, attachment: RuntimeTargetAttachment, *, allow_closing: bool = False) -> None:
        with self._lock:
            if not self._is_current_locked(attachment, allow_closing=allow_closing):
                return
            self._state = replace(self._state, lifecycle=WorkbenchLifecycle.ERROR,
                last_ack=attachment.last_ack or self._state.last_ack, error=f"{type(error).__name__}: {error}")
            state = self._state
        self._notify(state)

    def _notify(self, state: RunInspectionState) -> None:
        with self._lock:
            observers = tuple(self._observers.items())
        for key, observer in observers:
            with self._lock:
                if self._state is not state:
                    return
                if self._observers.get(key) is not observer:
                    continue
            try:
                observer(state)
            except Exception:
                logger.exception("Run and inspect observer failed")

    def _unsubscribe(self, subscription_id: str) -> None:
        with self._lock:
            self._observers.pop(subscription_id, None)

    def _ensure_not_closed_locked(self) -> None:
        if self._state.lifecycle is WorkbenchLifecycle.CLOSED or self._full_close_requested:
            raise RunInspectionError("Run and inspect controller is closed or closing")


__all__ = ["RunInspectionController", "RunInspectionState", "WorkbenchLifecycle"]
