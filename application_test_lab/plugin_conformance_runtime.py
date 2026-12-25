"""Harmless owned Runtime target for the live plugin conformance route.

Only an in-memory counter changes. Importing this module registers nothing;
the Lab explicitly creates, opens and closes its own Workbench controller.
There is no process, device, model, persistence or network integration.
"""
from __future__ import annotations

from threading import RLock
from uuid import uuid4

from runtime.control import (
    CORE_CONTRACT_VERSION, AckStatus, CapabilityEffect, ControlAck,
    ControlCapabilityDescriptor, InProcessRuntimeControlClient,
    RuntimeControlEvent, RuntimeSessionRef, RuntimeStateSnapshot,
    RuntimeTargetDescriptor, TargetIdentityMismatchError, TargetUnavailableError,
    validate_command_route,
)
from runtime.workbench import (
    OwnedRuntimeTargetHandle, RuntimeCapabilityRef, RuntimeCatalogContext,
    RuntimeRiskClass, RuntimeTargetCatalog, RunInspectionController,
    RunInspectionTargetDescriptor,
)

TARGET_ID = "lab.plugin_conformance"
CAPABILITY_ID = TARGET_ID + ".increment"
_VERSION = "1.0"
_STATE_SCHEMA = TARGET_ID + ".state.v1"


class _Subscription:
    def __init__(self, backend, identity):
        self._backend, self._identity = backend, identity

    def close(self):
        with self._backend._lock:
            self._backend._observers.pop(self._identity, None)


class _CounterBackend:
    def __init__(self):
        self._lock = RLock()
        self._instance_id = uuid4().hex
        self._session_id = None
        self._counter = 0
        self._sequence = 0
        self._closed = False
        self._observers = {}

    def describe_target(self):
        return RuntimeTargetDescriptor(
            target_kind=TARGET_ID, target_instance_id=self._instance_id,
            owner_id=TARGET_ID, display_name="Plugin conformance · memory counter",
            state_schema_version=_STATE_SCHEMA,
            capabilities=(ControlCapabilityDescriptor(
                capability_id=CAPABILITY_ID, version=_VERSION,
                effect=CapabilityEffect.SIDE_EFFECTING,
                command_payload_schema={"type": "object", "properties": {}, "additionalProperties": False},
                acknowledgement_statuses=(AckStatus.APPLIED,),
                safety_metadata={"side_effect_scope": "memory", "preview_only": True}),),
            metadata={"side_effect_scope": "memory", "preview_only": True})

    def _require_open(self):
        if self._closed:
            raise TargetUnavailableError("conformance target is closed")

    def _require_session(self, session):
        self._require_open()
        if (self._session_id is None or session.session_id != self._session_id
                or session.target_instance_id != self._instance_id
                or session.backend_contract_version != CORE_CONTRACT_VERSION):
            raise TargetIdentityMismatchError("conformance session is no longer attached")

    def _snapshot(self):
        return RuntimeStateSnapshot(
            session=RuntimeSessionRef(target_instance_id=self._instance_id,
                session_id=self._session_id, state_revision=self._counter,
                backend_contract_version=CORE_CONTRACT_VERSION),
            state_schema_version=_STATE_SCHEMA,
            state={"state": "ready", "counter": self._counter,
                   "running": False, "preview_only": True})

    def attach(self):
        with self._lock:
            self._require_open()
            if self._session_id is not None:
                raise TargetUnavailableError("conformance target is already attached")
            self._session_id = uuid4().hex
            self._sequence = 0
            snapshot = self._snapshot()
            return snapshot.session, snapshot

    def get_state(self, session):
        with self._lock:
            self._require_session(session)
            return self._snapshot()

    def submit(self, session, command):
        with self._lock:
            self._require_session(session)
            self._require_session(command.session)
            validate_command_route(self.describe_target(), command, actual_state_revision=self._counter)
            if command.payload:
                raise ValueError("conformance increment requires an empty payload")
            self._counter += 1
            self._sequence += 1
            ack = ControlAck(command_id=command.command_id, correlation_id=command.correlation_id,
                             status=AckStatus.APPLIED, resulting_state_revision=self._counter)
            event = RuntimeControlEvent(target_instance_id=self._instance_id, session_id=self._session_id,
                sequence=self._sequence, event_type="state_changed",
                command_id=command.command_id, correlation_id=command.correlation_id,
                payload={"counter": self._counter, "state_revision": self._counter})
            observers = tuple(self._observers.values())
        for observer in observers:
            observer(event)
        return ack

    def subscribe(self, session, observer):
        with self._lock:
            self._require_session(session)
            if not callable(observer):
                raise TypeError("conformance observer must be callable")
            if len(self._observers) >= 32:
                raise TargetUnavailableError("conformance observer limit reached")
            identity = uuid4().hex
            self._observers[identity] = observer
            return _Subscription(self, identity)

    def detach(self, session):
        with self._lock:
            self._require_session(session)
            self._session_id = None
            self._observers.clear()

    def close(self):
        with self._lock:
            self._closed = True
            self._session_id = None
            self._observers.clear()


class PluginConformanceRuntimeProvider:
    """An explicitly composed Lab provider, never a global runtime registration."""
    provider_id = TARGET_ID

    def descriptors(self, context):
        return (RunInspectionTargetDescriptor(
            target_id=TARGET_ID, provider_id=self.provider_id, target_version=_VERSION,
            display_name="Plugin conformance · memory counter",
            description="In-process counter only; no devices, processes, models or files.",
            mode_ids=("general",), risk_class=RuntimeRiskClass.COMPUTE,
            actions=(RuntimeCapabilityRef("increment", CAPABILITY_ID, _VERSION),),
            metadata={"side_effect_scope": "memory", "preview_only": True}),)

    def open_target(self, request, context):
        if (request.target_id != TARGET_ID or request.provider_id != self.provider_id
                or request.target_version != _VERSION or request.configuration
                or request.source is not None or request.subjects):
            raise ValueError("conformance target requires its exact empty configuration")
        client = InProcessRuntimeControlClient(_CounterBackend(), close_backend=True)
        return OwnedRuntimeTargetHandle(descriptor=self.descriptors(context)[0],
            control_client=client, close_callback=client.close)


def create_controller() -> RunInspectionController:
    """Return one owned controller already attached to the zero-valued counter.

    Invoke ``submit_action('increment', {}, expected_revision=...)`` through the
    ordinary controller or its scoped ``runtime.workspace`` port. The caller
    must close the controller (or its Workbench window) when the Lab ends.
    """
    controller = RunInspectionController(
        RuntimeTargetCatalog((PluginConformanceRuntimeProvider(),)),
        RuntimeCatalogContext(program_mode="general"))
    controller.open_selected(configuration={})
    return controller


__all__ = ["TARGET_ID", "CAPABILITY_ID", "PluginConformanceRuntimeProvider", "create_controller"]
