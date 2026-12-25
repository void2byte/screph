"""Qt-free catalog and application contracts for Run and inspect."""

from __future__ import annotations

import threading
from dataclasses import dataclass, field
from enum import Enum
from types import MappingProxyType
from typing import Any, Callable, Mapping, Protocol, runtime_checkable

from runtime.control import RuntimeControlClient
from runtime.portable_values import freeze_portable_mapping
from runtime.inspection import RuntimeChannelKind, RuntimeInspectionPort
from runtime.scenarios import RuntimeSubjectRef
from runtime.sources import SourceKind, SourceSpec

WORKBENCH_CONTRACT_VERSION = "1.0"


class RunInspectionError(RuntimeError):
    """Base error for catalog and Workbench application boundaries."""


class WorkbenchContractError(RunInspectionError, ValueError):
    """A Workbench descriptor or request is malformed."""


class DuplicateRuntimeProviderError(RunInspectionError):
    """Two explicitly composed providers publish the same provider ID."""


class DuplicateRuntimeTargetError(RunInspectionError):
    """Two providers publish the same target ID in one catalog context."""


class UnknownRuntimeTargetError(RunInspectionError):
    """No exact target ID exists in the current catalog context."""


class WorkbenchTargetUnavailableError(RunInspectionError):
    """The exact target exists but cannot currently be opened."""


class RuntimeRiskClass(str, Enum):
    READ_ONLY = "read_only"
    COMPUTE = "compute"
    GUI_ACTUATION = "gui_actuation"
    PHYSICAL_CONTROL = "physical_control"


def _required_text(value: object, field_name: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise WorkbenchContractError(f"{field_name} must be a non-empty string")
    return value.strip()


def _optional_text(value: object | None, field_name: str) -> str | None:
    if value is None:
        return None
    return _required_text(value, field_name)


def _mapping_copy(value: Mapping[str, Any], field_name: str) -> Mapping[str, Any]:
    return freeze_portable_mapping(value, field_name, error_type=WorkbenchContractError)


@dataclass(frozen=True, slots=True)
class RuntimeCapabilityRef:
    """Workbench action role bound to one exact control capability."""

    action_id: str
    capability_id: str
    capability_version: str

    def __post_init__(self) -> None:
        for field_name in ("action_id", "capability_id", "capability_version"):
            object.__setattr__(
                self,
                field_name,
                _required_text(getattr(self, field_name), field_name),
            )


@dataclass(frozen=True, slots=True)
class RunInspectionTargetDescriptor:
    """Catalog card published before a target backend is opened."""

    target_id: str
    provider_id: str
    target_version: str
    display_name: str
    description: str
    mode_ids: tuple[str, ...]
    risk_class: RuntimeRiskClass
    source_kinds: tuple[SourceKind, ...] = ()
    channel_kinds: tuple[RuntimeChannelKind, ...] = ()
    actions: tuple[RuntimeCapabilityRef, ...] = ()
    configuration_schema_ref: str = ""
    configuration_schema: Mapping[str, Any] = field(default_factory=dict)
    available: bool = True
    ready: bool = True
    blocking_reason: str | None = None
    display_order: int = 100
    metadata: Mapping[str, Any] = field(default_factory=dict)
    contract_version: str = WORKBENCH_CONTRACT_VERSION

    def __post_init__(self) -> None:
        for field_name in (
            "target_id",
            "provider_id",
            "target_version",
            "display_name",
            "description",
            "contract_version",
        ):
            object.__setattr__(
                self,
                field_name,
                _required_text(getattr(self, field_name), field_name),
            )
        mode_ids = tuple(_required_text(mode, "mode_id") for mode in self.mode_ids)
        if not mode_ids:
            raise WorkbenchContractError("mode_ids must not be empty")
        if len(mode_ids) != len(set(mode_ids)):
            raise WorkbenchContractError("mode_ids contains duplicates")
        try:
            risk_class = RuntimeRiskClass(self.risk_class)
        except (TypeError, ValueError) as exc:
            raise WorkbenchContractError(
                f"unknown risk class: {self.risk_class}"
            ) from exc
        source_kinds: list[SourceKind] = []
        for source_kind in self.source_kinds:
            try:
                normalized_source = SourceKind(source_kind)
            except (TypeError, ValueError) as exc:
                raise WorkbenchContractError(
                    f"unknown source kind: {source_kind}"
                ) from exc
            if normalized_source in source_kinds:
                raise WorkbenchContractError("source_kinds contains duplicates")
            source_kinds.append(normalized_source)
        channel_kinds: list[RuntimeChannelKind] = []
        for channel_kind in self.channel_kinds:
            try:
                normalized_channel = RuntimeChannelKind(channel_kind)
            except (TypeError, ValueError) as exc:
                raise WorkbenchContractError(
                    f"unknown channel kind: {channel_kind}"
                ) from exc
            if normalized_channel in channel_kinds:
                raise WorkbenchContractError("channel_kinds contains duplicates")
            channel_kinds.append(normalized_channel)
        actions = tuple(self.actions)
        action_ids = [action.action_id for action in actions]
        if len(action_ids) != len(set(action_ids)):
            raise WorkbenchContractError("actions contains duplicate action_id")
        schema_ref = _optional_text(
            self.configuration_schema_ref or None,
            "configuration_schema_ref",
        )
        if self.configuration_schema and schema_ref is None:
            raise WorkbenchContractError(
                "configuration_schema requires configuration_schema_ref"
            )
        if isinstance(self.display_order, bool) or not isinstance(
            self.display_order, int
        ):
            raise WorkbenchContractError("display_order must be an integer")
        reason = _optional_text(self.blocking_reason, "blocking_reason")
        if self.ready and not self.available:
            raise WorkbenchContractError("an unavailable target cannot be ready")
        if (not self.available or not self.ready) and reason is None:
            raise WorkbenchContractError(
                "an unavailable or unready target requires blocking_reason"
            )
        if self.available and self.ready and reason is not None:
            raise WorkbenchContractError(
                "a ready target cannot have blocking_reason"
            )
        object.__setattr__(self, "mode_ids", mode_ids)
        object.__setattr__(self, "risk_class", risk_class)
        object.__setattr__(self, "source_kinds", tuple(source_kinds))
        object.__setattr__(self, "channel_kinds", tuple(channel_kinds))
        object.__setattr__(self, "actions", actions)
        object.__setattr__(self, "configuration_schema_ref", schema_ref or "")
        object.__setattr__(
            self,
            "configuration_schema",
            _mapping_copy(self.configuration_schema, "configuration_schema"),
        )
        object.__setattr__(self, "blocking_reason", reason)
        object.__setattr__(self, "metadata", _mapping_copy(self.metadata, "metadata"))

    def action(self, action_id: str) -> RuntimeCapabilityRef:
        requested = _required_text(action_id, "action_id")
        for action in self.actions:
            if action.action_id == requested:
                return action
        raise WorkbenchContractError(
            f"target {self.target_id} does not publish action {requested}"
        )


@dataclass(frozen=True, slots=True)
class RuntimeCatalogContext:
    program_mode: str
    project_id: str | None = None
    project_revision: str | None = None
    source: SourceSpec | None = None
    target_configurations: Mapping[str, Mapping[str, Any]] = field(
        default_factory=dict
    )

    def __post_init__(self) -> None:
        object.__setattr__(
            self, "program_mode", _required_text(self.program_mode, "program_mode")
        )
        project_id = _optional_text(self.project_id, "project_id")
        project_revision = _optional_text(self.project_revision, "project_revision")
        if (project_id is None) != (project_revision is None):
            raise WorkbenchContractError(
                "project_id and project_revision must be provided together"
            )
        if self.source is not None and not isinstance(self.source, SourceSpec):
            raise WorkbenchContractError("source must be a SourceSpec")
        if not isinstance(self.target_configurations, Mapping):
            raise WorkbenchContractError("target_configurations must be a mapping")
        configurations: dict[str, Mapping[str, Any]] = {}
        for target_id, configuration in self.target_configurations.items():
            normalized_id = _required_text(target_id, "target configuration ID")
            configurations[normalized_id] = _mapping_copy(
                configuration,
                f"target_configurations[{normalized_id}]",
            )
        object.__setattr__(self, "project_id", project_id)
        object.__setattr__(self, "project_revision", project_revision)
        object.__setattr__(
            self,
            "target_configurations",
            MappingProxyType(configurations),
        )

    def configuration_for(self, target_id: str) -> Mapping[str, Any]:
        return self.target_configurations.get(str(target_id), MappingProxyType({}))

    def with_target_configuration(
        self,
        target_id: str,
        configuration: Mapping[str, Any],
    ) -> "RuntimeCatalogContext":
        normalized_id = _required_text(target_id, "target_id")
        updated = {key: dict(value) for key, value in self.target_configurations.items()}
        updated[normalized_id] = dict(configuration)
        return RuntimeCatalogContext(
            program_mode=self.program_mode,
            project_id=self.project_id,
            project_revision=self.project_revision,
            source=self.source,
            target_configurations=updated,
        )

    def with_source(self, source: SourceSpec) -> "RuntimeCatalogContext":
        if not isinstance(source, SourceSpec):
            raise TypeError("source must be a SourceSpec")
        return RuntimeCatalogContext(
            program_mode=self.program_mode,
            project_id=self.project_id,
            project_revision=self.project_revision,
            source=source,
            target_configurations=self.target_configurations,
        )


@dataclass(frozen=True, slots=True)
class RuntimeOpenRequest:
    target_id: str
    provider_id: str
    target_version: str
    configuration: Mapping[str, Any] = field(default_factory=dict)
    source: SourceSpec | None = None
    subjects: tuple[RuntimeSubjectRef, ...] = ()

    def __post_init__(self) -> None:
        for field_name in ("target_id", "provider_id", "target_version"):
            object.__setattr__(
                self,
                field_name,
                _required_text(getattr(self, field_name), field_name),
            )
        object.__setattr__(
            self,
            "configuration",
            _mapping_copy(self.configuration, "configuration"),
        )
        if self.source is not None and not isinstance(self.source, SourceSpec):
            raise WorkbenchContractError("source must be a SourceSpec")
        subjects = tuple(self.subjects)
        if any(not isinstance(subject, RuntimeSubjectRef) for subject in subjects):
            raise WorkbenchContractError("subjects contains an invalid value")
        object.__setattr__(self, "subjects", subjects)


@runtime_checkable
class RuntimeTargetHandle(Protocol):
    @property
    def descriptor(self) -> RunInspectionTargetDescriptor: ...

    @property
    def control_client(self) -> RuntimeControlClient: ...

    @property
    def inspection_port(self) -> RuntimeInspectionPort | None: ...

    def close(self) -> None:
        """Success proves release; failure retains this exact retry owner.

        Unknown native disposal must remain pending, rather than become proof
        through a subsequent no-op. No new attachment may replace this owner.
        """
        ...


@runtime_checkable
class RuntimeTargetAdoption(Protocol):
    """Opening owner receives a raw resource before its descriptor is inspected.

    A failed close retains its resource. Only successful close is release proof;
    adapters with unknown native disposal must continue reporting pending/error.
    """

    def require_open_admission(self) -> None: ...

    def adopt_handle(self, handle: object) -> None: ...


@runtime_checkable
class RuntimeTargetProvider(Protocol):
    @property
    def provider_id(self) -> str: ...

    def descriptors(
        self,
        context: RuntimeCatalogContext,
    ) -> tuple[RunInspectionTargetDescriptor, ...]: ...

    def open_target(
        self,
        request: RuntimeOpenRequest,
        context: RuntimeCatalogContext,
    ) -> RuntimeTargetHandle: ...


class OwnedRuntimeTargetHandle:
    """Idempotent ownership wrapper returned by local first-party providers."""

    def __init__(
        self,
        *,
        descriptor: RunInspectionTargetDescriptor,
        control_client: RuntimeControlClient,
        inspection_port: RuntimeInspectionPort | None = None,
        close_callback: Callable[[], None],
        command_operations=None,
    ) -> None:
        if not isinstance(descriptor, RunInspectionTargetDescriptor):
            raise TypeError("descriptor must be a RunInspectionTargetDescriptor")
        if not isinstance(control_client, RuntimeControlClient):
            raise TypeError("control_client must implement RuntimeControlClient")
        if inspection_port is not None and not isinstance(
            inspection_port, RuntimeInspectionPort
        ):
            raise TypeError("inspection_port must implement RuntimeInspectionPort")
        if not callable(close_callback):
            raise TypeError("close_callback must be callable")
        if command_operations is not None:
            from .command_operations import RuntimeCommandOperations
            if not isinstance(command_operations, RuntimeCommandOperations):
                raise TypeError("command_operations must implement RuntimeCommandOperations")
        self._descriptor = descriptor
        self._control_client = control_client
        self._inspection_port = inspection_port
        self._close_callback = close_callback
        self._command_operations = command_operations
        self._closed = False
        self._lock = threading.RLock()

    @property
    def descriptor(self) -> RunInspectionTargetDescriptor:
        return self._descriptor

    @property
    def control_client(self) -> RuntimeControlClient:
        return self._control_client

    @property
    def inspection_port(self) -> RuntimeInspectionPort | None:
        return self._inspection_port

    @property
    def command_operations(self):
        return self._command_operations

    def close(self) -> None:
        with self._lock:
            if self._closed:
                return
            self._close_callback()
            self._closed = True


__all__ = [
    "WORKBENCH_CONTRACT_VERSION",
    "DuplicateRuntimeProviderError",
    "DuplicateRuntimeTargetError",
    "OwnedRuntimeTargetHandle",
    "RuntimeCapabilityRef",
    "RuntimeCatalogContext",
    "RuntimeOpenRequest",
    "RuntimeRiskClass",
    "RuntimeTargetHandle",
    "RuntimeTargetAdoption",
    "RuntimeTargetProvider",
    "RunInspectionError",
    "RunInspectionTargetDescriptor",
    "UnknownRuntimeTargetError",
    "WorkbenchContractError",
    "WorkbenchTargetUnavailableError",
]
