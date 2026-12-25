"""Portable, bounded evidence for one attempt's original process-tree owner.

These documents bind observations to an attempt; none grants native signalling
authority. Only the run-control store admits execution and finalization.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum

from screph_process.linux_scope_contracts import LinuxScopeTargetExitReceipt, LinuxScopeTargetIdentity
from screph_process.linux_scope_recovery import LinuxScopeRecoveryIdentity, LinuxScopeRecoveryResult
from screph_process.windows_process_tree_contracts import (
    WINDOWS_PROCESS_TREE_ERROR_CODES,
    WindowsProcessTreeExitReceipt,
    WindowsProcessTreeIdentity,
)
from project_core import canonical_json_bytes, validate_sha256_digest
from project_core.serialization import MAX_SIGNED_64

from .contracts import LinuxProcessBirth, ProcessIdentity, WindowsProcessBirth, validate_stable_identifier


MAX_EXECUTION_DOCUMENT_BYTES = 8192
ContainmentIdentity = LinuxScopeRecoveryIdentity | WindowsProcessTreeIdentity
TargetIdentity = LinuxScopeTargetIdentity | WindowsProcessTreeIdentity
TargetExitReceipt = LinuxScopeTargetExitReceipt | WindowsProcessTreeExitReceipt
TARGET_STATUS_ERROR_CODES = WINDOWS_PROCESS_TREE_ERROR_CODES | frozenset({
    "target_status_protocol_error", "target_status_transport_failed",
    "target_status_drain_incomplete", "target_status_unknown",
})
EXECUTION_CLEANUP_PENDING_REASONS = frozenset({
    "tree_pending", "reader_pending", "stdio_pending", "stdio_close_unconfirmed",
})


def _document(value: object, fields: set[str]) -> dict:
    if type(value) is not dict or any(type(key) is not str for key in value) or set(value) != fields:
        raise ValueError("Execution evidence has an inexact document shape")
    return value


def _optional_digest(value: object) -> None:
    if value is not None:
        validate_sha256_digest(value)


def _positive(value: object) -> bool:
    return type(value) is int and 0 < value <= MAX_SIGNED_64


def bounded_execution_bytes(document: dict) -> bytes:
    encoded = canonical_json_bytes(document)
    if len(encoded) > MAX_EXECUTION_DOCUMENT_BYTES:
        raise ValueError("Execution evidence exceeds its bounded canonical payload")
    return encoded


def containment_to_document(identity: ContainmentIdentity) -> dict:
    if type(identity) is LinuxScopeRecoveryIdentity:
        # The native codec supports uint64. The durable canonical profile does
        # not, so admission must reject the unsupported range before ACT2.
        if identity.root_mount_id_unique > MAX_SIGNED_64 or identity.group_inode > MAX_SIGNED_64:
            raise ValueError("Linux containment identity exceeds the canonical signed64 profile")
        platform = "linux"
    elif type(identity) is WindowsProcessTreeIdentity:
        platform = "windows"
    else:
        raise TypeError("Containment identity must be an exact portable native identity")
    document = {"platform": platform, "identity": identity.to_document()}
    bounded_execution_bytes(document)
    return document


def containment_from_document(document: object) -> ContainmentIdentity:
    value = _document(document, {"platform", "identity"})
    if type(value["platform"]) is not str:
        raise ValueError("Invalid containment platform")
    if value["platform"] == "linux":
        identity = LinuxScopeRecoveryIdentity.from_document(value["identity"])
    elif value["platform"] == "windows":
        identity = WindowsProcessTreeIdentity.from_document(value["identity"])
    else:
        raise ValueError("Invalid containment platform")
    containment_to_document(identity)
    return identity


def _target_to_document(identity: TargetIdentity) -> dict:
    if type(identity) is LinuxScopeTargetIdentity:
        platform = "linux"
    elif type(identity) is WindowsProcessTreeIdentity:
        platform = "windows"
    else:
        raise TypeError("Invalid native target identity")
    return {"platform": platform, "identity": identity.to_document()}


def _target_from_document(document: object) -> TargetIdentity:
    value = _document(document, {"platform", "identity"})
    if type(value["platform"]) is not str:
        raise ValueError("Invalid target platform")
    if value["platform"] == "linux":
        return LinuxScopeTargetIdentity.from_document(value["identity"])
    if value["platform"] == "windows":
        return WindowsProcessTreeIdentity.from_document(value["identity"])
    raise ValueError("Invalid target platform")


def _exit_to_document(receipt: TargetExitReceipt | None) -> dict | None:
    if receipt is None:
        return None
    if type(receipt) is LinuxScopeTargetExitReceipt:
        platform = "linux"
    elif type(receipt) is WindowsProcessTreeExitReceipt:
        platform = "windows"
    else:
        raise TypeError("Invalid native target exit receipt")
    return {"platform": platform, "receipt": receipt.to_document()}


def _exit_from_document(document: object) -> TargetExitReceipt | None:
    if document is None:
        return None
    value = _document(document, {"platform", "receipt"})
    if type(value["platform"]) is not str:
        raise ValueError("Invalid target receipt platform")
    if value["platform"] == "linux":
        return LinuxScopeTargetExitReceipt.from_document(value["receipt"])
    if value["platform"] == "windows":
        return WindowsProcessTreeExitReceipt.from_document(value["receipt"])
    raise ValueError("Invalid target receipt platform")


@dataclass(frozen=True, slots=True)
class ExecutionActivation:
    containment_digest: str
    native_identity: TargetIdentity
    worker_identity: ProcessIdentity

    def __post_init__(self) -> None:
        validate_sha256_digest(self.containment_digest)
        if type(self.worker_identity) is not ProcessIdentity:
            raise TypeError("Activation requires an exact worker identity")
        target = self.native_identity
        worker = self.worker_identity.birth
        if type(target) is LinuxScopeTargetIdentity:
            if type(worker) is not LinuxProcessBirth or (target.pid, target.start_ticks) != (worker.pid, worker.start_ticks):
                raise ValueError("Linux activation does not bind the worker birth")
        elif type(target) is WindowsProcessTreeIdentity:
            if type(worker) is not WindowsProcessBirth or target.birth.pid != worker.pid:
                raise ValueError("Windows activation does not bind the worker projection")
        else:
            raise TypeError("Activation requires exact native target identity")

    def to_document(self) -> dict:
        return {"containment_digest": self.containment_digest,
                "native_identity": _target_to_document(self.native_identity),
                "worker_identity": self.worker_identity.to_document()}

    @classmethod
    def from_document(cls, document: object) -> ExecutionActivation:
        value = _document(document, {"containment_digest", "native_identity", "worker_identity"})
        return cls(value["containment_digest"], _target_from_document(value["native_identity"]),
                   ProcessIdentity.from_document(value["worker_identity"]))


@dataclass(frozen=True, slots=True)
class ExecutionCleanupEvidence:
    containment_digest: str | None
    activation_digest: str | None
    target_exit: TargetExitReceipt | None
    target_status_error_code: str | None
    cleanup_complete: bool
    stdio_released: bool
    reader_stopped: bool
    primary_failure_code: str | None

    def __post_init__(self) -> None:
        _optional_digest(self.containment_digest)
        _optional_digest(self.activation_digest)
        _exit_to_document(self.target_exit)
        if self.target_status_error_code is not None and (
            type(self.target_status_error_code) is not str
            or self.target_status_error_code not in TARGET_STATUS_ERROR_CODES
        ):
            raise ValueError("Invalid finite target status error")
        if any(type(value) is not bool or value is not True for value in (
            self.cleanup_complete, self.stdio_released, self.reader_stopped
        )):
            raise ValueError("Final cleanup evidence requires exact owner, stdio and reader proof")
        if self.primary_failure_code is not None:
            validate_stable_identifier(self.primary_failure_code, field_name="primary_failure_code")
        if self.activation_digest is not None and self.containment_digest is None:
            raise ValueError("Activation evidence lacks containment")
        if self.target_exit is not None and self.containment_digest is None:
            raise ValueError("A target exit receipt lacks original containment")
        if self.target_exit is None and self.target_status_error_code is None and self.activation_digest is not None:
            raise ValueError("Activated target lacks an exit receipt or explicit status error")

    def to_document(self) -> dict:
        return {"containment_digest": self.containment_digest, "activation_digest": self.activation_digest,
                "target_exit": _exit_to_document(self.target_exit),
                "target_status_error_code": self.target_status_error_code,
                "cleanup_complete": self.cleanup_complete, "stdio_released": self.stdio_released,
                "reader_stopped": self.reader_stopped, "primary_failure_code": self.primary_failure_code}

    @classmethod
    def from_document(cls, document: object) -> ExecutionCleanupEvidence:
        value = _document(document, set(cls.__dataclass_fields__))
        return cls(**{**value, "target_exit": _exit_from_document(value["target_exit"])})


@dataclass(frozen=True, slots=True)
class ExecutionRecoveryEvidence:
    supervisor_identity: ProcessIdentity
    supervisor_absent: bool
    containment_digest: str | None
    scope_result: LinuxScopeRecoveryResult | None

    def __post_init__(self) -> None:
        if type(self.supervisor_identity) is not ProcessIdentity or type(self.supervisor_absent) is not bool or self.supervisor_absent is not True:
            raise ValueError("Recovery requires exact supervisor absence evidence")
        _optional_digest(self.containment_digest)
        if self.scope_result is not None and (
            type(self.scope_result) is not LinuxScopeRecoveryResult
            or self.scope_result.cleanup_complete is not True
            or self.supervisor_identity.platform != "linux"
            or self.containment_digest is None
        ):
            raise ValueError("Recovery requires an exact positive Linux scope observation")

    def to_document(self) -> dict:
        return {"supervisor_identity": self.supervisor_identity.to_document(),
                "supervisor_absent": self.supervisor_absent, "containment_digest": self.containment_digest,
                "scope_result": None if self.scope_result is None else self.scope_result.to_document()}

    @classmethod
    def from_document(cls, document: object) -> ExecutionRecoveryEvidence:
        value = _document(document, set(cls.__dataclass_fields__))
        return cls(ProcessIdentity.from_document(value["supervisor_identity"]), value["supervisor_absent"],
                   value["containment_digest"], None if value["scope_result"] is None
                   else LinuxScopeRecoveryResult.from_document(value["scope_result"]))


class FinalizationKind(StrEnum):
    COMPLETED = "completed"
    FAILED = "failed"
    CANCELLED = "cancelled"
    INTERRUPTED = "interrupted"


@dataclass(frozen=True, slots=True)
class FinalizationReservation:
    database_path: str
    run_id: str
    attempt_id: str
    nonce: str
    kind: FinalizationKind
    lease_nonce: str
    containment_digest: str | None
    evidence_digest: str | None

    def __post_init__(self) -> None:
        if type(self.database_path) is not str or not self.database_path or len(self.database_path) > 32768:
            raise ValueError("Invalid finalization store path")
        for field in ("run_id", "attempt_id", "nonce", "lease_nonce"):
            validate_stable_identifier(getattr(self, field), field_name=field)
        if type(self.kind) is not FinalizationKind:
            raise TypeError("Finalization kind must be an exact enum")
        _optional_digest(self.containment_digest)
        _optional_digest(self.evidence_digest)

    def to_document(self) -> dict:
        return {"database_path": self.database_path, "run_id": self.run_id,
                "attempt_id": self.attempt_id, "nonce": self.nonce, "kind": self.kind.value,
                "lease_nonce": self.lease_nonce, "containment_digest": self.containment_digest,
                "evidence_digest": self.evidence_digest}

    @classmethod
    def from_document(cls, document: object) -> FinalizationReservation:
        value = _document(document, set(cls.__dataclass_fields__))
        if type(value["kind"]) is not str:
            raise ValueError("Invalid finalization kind document")
        return cls(**{**value, "kind": FinalizationKind(value["kind"])})


@dataclass(frozen=True, slots=True)
class ExecutionOwnershipSnapshot:
    attempt_id: str
    revision: int
    containment: ContainmentIdentity | None
    containment_digest: str | None
    activation: ExecutionActivation | None
    activation_digest: str | None
    cleanup: ExecutionCleanupEvidence | None
    cleanup_digest: str | None
    recovery: ExecutionRecoveryEvidence | None
    recovery_digest: str | None
    finalization_failure_code: str | None
    reservation: FinalizationReservation | None

    def __post_init__(self) -> None:
        validate_stable_identifier(self.attempt_id, field_name="attempt_id")
        if not _positive(self.revision):
            raise ValueError("Invalid execution ownership revision")
        if self.finalization_failure_code is not None:
            validate_stable_identifier(self.finalization_failure_code, field_name="finalization_failure_code")
        pairs = ((self.containment, self.containment_digest), (self.activation, self.activation_digest),
                 (self.cleanup, self.cleanup_digest), (self.recovery, self.recovery_digest))
        for value, digest in pairs:
            if (value is None) != (digest is None):
                raise ValueError("Execution evidence payload/digest pair is incomplete")
            _optional_digest(digest)
        if self.containment is not None:
            containment_to_document(self.containment)
        if self.activation is not None and (type(self.activation) is not ExecutionActivation
                or self.activation.containment_digest != self.containment_digest
                or self.activation.worker_identity.attempt_id != self.attempt_id):
            raise ValueError("Activation does not bind its ownership record")
        if self.cleanup is not None and (type(self.cleanup) is not ExecutionCleanupEvidence
                or self.cleanup.containment_digest != self.containment_digest
                or self.cleanup.activation_digest != self.activation_digest):
            raise ValueError("Cleanup does not bind its ownership record")
        if self.recovery is not None and (type(self.recovery) is not ExecutionRecoveryEvidence
                or self.recovery.containment_digest != self.containment_digest
                or self.recovery.supervisor_identity.attempt_id != self.attempt_id):
            raise ValueError("Recovery does not bind its ownership record")
        if self.reservation is not None and (type(self.reservation) is not FinalizationReservation
                or self.reservation.attempt_id != self.attempt_id
                or self.reservation.containment_digest != self.containment_digest
                or self.reservation.evidence_digest != (self.recovery_digest or self.cleanup_digest)):
            raise ValueError("Reservation does not bind its ownership evidence")

    @property
    def cleanup_proven(self) -> bool:
        return self.cleanup is not None or (
            self.recovery is not None and self.recovery.scope_result is not None
            and self.recovery.scope_result.cleanup_complete is True
        )

    @property
    def primary_failure_code(self) -> str | None:
        if self.cleanup is not None and self.cleanup.primary_failure_code is not None:
            return self.cleanup.primary_failure_code
        if self.finalization_failure_code is not None:
            return self.finalization_failure_code
        if self.cleanup is not None and self.cleanup.target_status_error_code not in {None, "target_status_unknown"}:
            return self.cleanup.target_status_error_code
        return None


__all__ = ["MAX_EXECUTION_DOCUMENT_BYTES", "ContainmentIdentity", "TargetIdentity", "TargetExitReceipt",
           "ExecutionActivation", "ExecutionCleanupEvidence", "ExecutionRecoveryEvidence",
           "ExecutionOwnershipSnapshot", "FinalizationKind", "FinalizationReservation",
           "bounded_execution_bytes", "containment_from_document", "containment_to_document"]
