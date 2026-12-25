"""Contracts for data surfaces, inventory, retention, and cleanup receipts."""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from enum import Enum
import re
from typing import Any, Protocol, runtime_checkable


DATA_PRIVACY_SCHEMA_VERSION = "0.1.0"
_ID_PATTERN = re.compile(r"^[a-z0-9][a-z0-9._:-]*$")


class DataClass(str, Enum):
    USER_OWNED_SOURCE = "user_owned_source"
    CANONICAL_PROJECT_DATA = "canonical_project_data"
    DERIVED_RESULT = "derived_result"
    REVIEWED_EVIDENCE = "reviewed_evidence"
    USER_EXPORT = "user_export"
    AGENT_HISTORY = "agent_history"
    SETTINGS_HISTORY = "settings_history"
    DIAGNOSTICS = "diagnostics"
    USAGE_METADATA = "usage_metadata"
    HANDOFF_DELIVERY = "handoff_delivery"
    CACHE = "cache"
    MANAGED_RUNTIME = "managed_runtime"
    CREDENTIAL_METADATA = "credential_metadata"


class DataScope(str, Enum):
    GLOBAL = "global"
    PROJECT = "project"
    RECORDING = "recording"
    SESSION = "session"
    MANAGED_ASSET = "managed_asset"
    EXTERNAL = "external"


class CleanupCapability(str, Enum):
    UNSUPPORTED = "unsupported"
    INVENTORY_ONLY = "inventory_only"
    PREVIEW = "preview"
    MANUAL_CLEANUP = "manual_cleanup"
    SCHEDULED_CLEANUP = "scheduled_cleanup"


class EnforcementSource(str, Enum):
    OWNER_MANAGED = "owner_managed"
    CENTER_OVERRIDE = "center_override"
    ADVISORY_ONLY = "advisory_only"


class InventoryStatus(str, Enum):
    READY = "ready"
    EMPTY = "empty"
    INCOMPLETE = "incomplete"
    CANCELLED = "cancelled"
    ERROR = "error"
    UNAVAILABLE = "unavailable"


class CleanupAction(str, Enum):
    KEEP = "keep"
    QUARANTINE = "quarantine"
    DELETE = "delete"


@dataclass(frozen=True, slots=True)
class DataSurfaceDescriptor:
    area_id: str
    title: str
    owner_id: str
    data_class: DataClass
    scope: DataScope
    cleanup_capability: CleanupCapability
    enforcement_source: EnforcementSource
    coverage_key: str
    description: str = ""
    sensitivity: str = "internal"
    authoritative: bool = False
    rebuildable: bool = False
    parent_area_id: str = ""
    default_policy_id: str = ""
    # Where the age control of a manual cleanup starts, and the smallest age it accepts.
    cleanup_age_days: int = 90
    minimum_age_days: int = 1
    schema_version: str = DATA_PRIVACY_SCHEMA_VERSION

    def __post_init__(self) -> None:
        _validate_id(self.area_id, field_name="area_id")
        _validate_id(self.owner_id, field_name="owner_id")
        _validate_id(self.coverage_key, field_name="coverage_key")
        if self.parent_area_id:
            _validate_id(self.parent_area_id, field_name="parent_area_id")
        if not str(self.title or "").strip():
            raise ValueError("Data surface title must not be empty.")

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema_version": self.schema_version,
            "area_id": self.area_id,
            "title": self.title,
            "description": self.description,
            "owner_id": self.owner_id,
            "data_class": self.data_class.value,
            "scope": self.scope.value,
            "cleanup_capability": self.cleanup_capability.value,
            "enforcement_source": self.enforcement_source.value,
            "coverage_key": self.coverage_key,
            "sensitivity": self.sensitivity,
            "authoritative": self.authoritative,
            "rebuildable": self.rebuildable,
            "parent_area_id": self.parent_area_id,
            "default_policy_id": self.default_policy_id,
            "cleanup_age_days": self.cleanup_age_days,
            "minimum_age_days": self.minimum_age_days,
        }


@dataclass(frozen=True, slots=True)
class InventoryRequest:
    area_ids: tuple[str, ...] = ()
    max_entries: int = 100_000
    max_seconds: float = 5.0
    is_cancelled: Callable[[], bool] = field(
        default=lambda: False,
        repr=False,
        compare=False,
    )

    def __post_init__(self) -> None:
        object.__setattr__(self, "max_entries", max(1, int(self.max_entries)))
        object.__setattr__(self, "max_seconds", max(0.05, float(self.max_seconds)))


@dataclass(frozen=True, slots=True)
class InventorySnapshot:
    area_id: str
    provider_id: str
    status: InventoryStatus
    captured_at: str
    file_count: int = 0
    directory_count: int = 0
    byte_count: int = 0
    oldest_at: str = ""
    newest_at: str = ""
    scanned_root_count: int = 0
    skipped_unsafe_count: int = 0
    incomplete_reasons: tuple[str, ...] = ()
    generation: str = ""
    duration_ms: float = 0.0
    schema_version: str = DATA_PRIVACY_SCHEMA_VERSION

    def __post_init__(self) -> None:
        _validate_id(self.area_id, field_name="area_id")
        _validate_id(self.provider_id, field_name="provider_id")
        status = (
            self.status
            if isinstance(self.status, InventoryStatus)
            else InventoryStatus(str(self.status))
        )
        object.__setattr__(self, "status", status)
        for field_name in (
            "file_count",
            "directory_count",
            "byte_count",
            "scanned_root_count",
            "skipped_unsafe_count",
        ):
            object.__setattr__(
                self,
                field_name,
                max(0, int(getattr(self, field_name))),
            )
        object.__setattr__(self, "duration_ms", max(0.0, float(self.duration_ms)))

    @classmethod
    def error(
        cls,
        area_id: str,
        provider_id: str,
        *,
        reason: str,
    ) -> "InventorySnapshot":
        return cls(
            area_id=area_id,
            provider_id=provider_id,
            status=InventoryStatus.ERROR,
            captured_at=utc_now_iso(),
            incomplete_reasons=(reason,),
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema_version": self.schema_version,
            "area_id": self.area_id,
            "provider_id": self.provider_id,
            "status": self.status.value,
            "captured_at": self.captured_at,
            "file_count": self.file_count,
            "directory_count": self.directory_count,
            "byte_count": self.byte_count,
            "oldest_at": self.oldest_at,
            "newest_at": self.newest_at,
            "scanned_root_count": self.scanned_root_count,
            "skipped_unsafe_count": self.skipped_unsafe_count,
            "incomplete_reasons": list(self.incomplete_reasons),
            "generation": self.generation,
            "duration_ms": self.duration_ms,
        }


@dataclass(frozen=True, slots=True)
class RetentionPolicy:
    policy_id: str
    area_id: str
    revision: int = 1
    action: CleanupAction = CleanupAction.KEEP
    max_age_days: int | None = None
    max_items: int | None = None
    max_bytes: int | None = None
    minimum_retained_items: int = 0
    grace_period_hours: int = 24
    include_project_scopes: bool = False
    triggers: tuple[str, ...] = ("manual",)
    schema_version: str = DATA_PRIVACY_SCHEMA_VERSION

    def __post_init__(self) -> None:
        _validate_id(self.policy_id, field_name="policy_id")
        _validate_id(self.area_id, field_name="area_id")
        object.__setattr__(self, "revision", max(1, int(self.revision)))
        action = (
            self.action
            if isinstance(self.action, CleanupAction)
            else CleanupAction(str(self.action))
        )
        object.__setattr__(self, "action", action)
        for field_name in ("max_age_days", "max_items", "max_bytes"):
            value = getattr(self, field_name)
            if value is not None and int(value) < 0:
                raise ValueError(f"{field_name} must be non-negative or None.")
        object.__setattr__(
            self,
            "minimum_retained_items",
            max(0, int(self.minimum_retained_items)),
        )
        object.__setattr__(
            self,
            "grace_period_hours",
            max(0, int(self.grace_period_hours)),
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema_version": self.schema_version,
            "policy_id": self.policy_id,
            "area_id": self.area_id,
            "revision": self.revision,
            "action": self.action.value,
            "max_age_days": self.max_age_days,
            "max_items": self.max_items,
            "max_bytes": self.max_bytes,
            "minimum_retained_items": self.minimum_retained_items,
            "grace_period_hours": self.grace_period_hours,
            "include_project_scopes": self.include_project_scopes,
            "triggers": list(self.triggers),
        }

    @classmethod
    def from_dict(cls, payload: Mapping[str, Any]) -> "RetentionPolicy":
        return cls(
            schema_version=str(
                payload.get("schema_version") or DATA_PRIVACY_SCHEMA_VERSION
            ),
            policy_id=str(payload.get("policy_id") or ""),
            area_id=str(payload.get("area_id") or ""),
            revision=int(payload.get("revision") or 1),
            action=CleanupAction(str(payload.get("action") or "keep")),
            max_age_days=_optional_int(payload.get("max_age_days")),
            max_items=_optional_int(payload.get("max_items")),
            max_bytes=_optional_int(payload.get("max_bytes")),
            minimum_retained_items=int(
                payload.get("minimum_retained_items") or 0
            ),
            grace_period_hours=int(payload.get("grace_period_hours") or 0),
            include_project_scopes=bool(
                payload.get("include_project_scopes", False)
            ),
            triggers=tuple(
                str(item)
                for item in payload.get("triggers", ("manual",))
                if str(item or "").strip()
            ),
        )


@dataclass(frozen=True, slots=True)
class CleanupPlanItem:
    """One object of a plan, for owners whose objects a person can tell apart by date and size."""
    title: str
    created_at: str
    byte_count: int


@dataclass(frozen=True, slots=True)
class CleanupPlan:
    plan_id: str
    provider_id: str
    area_id: str
    policy_id: str
    policy_revision: int
    inventory_generation: str
    digest: str
    expires_at: str
    candidate_count: int = 0
    candidate_bytes: int = 0
    protected_count: int = 0
    warnings: tuple[str, ...] = ()
    items: tuple[CleanupPlanItem, ...] = ()

    def __post_init__(self) -> None:
        for field_name in (
            "plan_id",
            "provider_id",
            "area_id",
            "policy_id",
        ):
            _validate_id(getattr(self, field_name), field_name=field_name)
        object.__setattr__(
            self,
            "policy_revision",
            max(1, int(self.policy_revision)),
        )
        for field_name in (
            "candidate_count",
            "candidate_bytes",
            "protected_count",
        ):
            object.__setattr__(
                self,
                field_name,
                max(0, int(getattr(self, field_name))),
            )
        if not str(self.inventory_generation or "").strip():
            raise ValueError("Cleanup plan inventory_generation is required.")
        if not str(self.digest or "").strip():
            raise ValueError("Cleanup plan digest is required.")
        if not str(self.expires_at or "").strip():
            raise ValueError("Cleanup plan expires_at is required.")

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema_version": DATA_PRIVACY_SCHEMA_VERSION,
            "plan_id": self.plan_id,
            "provider_id": self.provider_id,
            "area_id": self.area_id,
            "policy_id": self.policy_id,
            "policy_revision": self.policy_revision,
            "inventory_generation": self.inventory_generation,
            "digest": self.digest,
            "expires_at": self.expires_at,
            "candidate_count": self.candidate_count,
            "candidate_bytes": self.candidate_bytes,
            "protected_count": self.protected_count,
            "warnings": list(self.warnings),
            "items": [asdict(item) for item in self.items],
        }


@dataclass(frozen=True, slots=True)
class CleanupReceipt:
    receipt_id: str
    plan_id: str
    provider_id: str
    area_id: str
    started_at: str
    completed_at: str
    removed_count: int = 0
    removed_bytes: int = 0
    quarantined_count: int = 0
    skipped_count: int = 0
    failed_count: int = 0
    reason_codes: tuple[str, ...] = ()
    recovery_token: str = ""

    def __post_init__(self) -> None:
        for field_name in (
            "receipt_id",
            "plan_id",
            "provider_id",
            "area_id",
        ):
            _validate_id(getattr(self, field_name), field_name=field_name)
        for field_name in (
            "removed_count",
            "removed_bytes",
            "quarantined_count",
            "skipped_count",
            "failed_count",
        ):
            object.__setattr__(
                self,
                field_name,
                max(0, int(getattr(self, field_name))),
            )

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema_version": DATA_PRIVACY_SCHEMA_VERSION,
            "receipt_id": self.receipt_id,
            "plan_id": self.plan_id,
            "provider_id": self.provider_id,
            "area_id": self.area_id,
            "started_at": self.started_at,
            "completed_at": self.completed_at,
            "removed_count": self.removed_count,
            "removed_bytes": self.removed_bytes,
            "quarantined_count": self.quarantined_count,
            "skipped_count": self.skipped_count,
            "failed_count": self.failed_count,
            "reason_codes": list(self.reason_codes),
            "recovery_token": self.recovery_token,
        }


@runtime_checkable
class DataInventoryProvider(Protocol):
    provider_id: str

    def descriptors(self) -> Sequence[DataSurfaceDescriptor]:
        ...

    def inventory(self, request: InventoryRequest) -> Sequence[InventorySnapshot]:
        ...


@runtime_checkable
class DataCleanupProvider(Protocol):
    provider_id: str

    def preview_cleanup(
        self,
        area_id: str,
        policy: RetentionPolicy,
    ) -> CleanupPlan:
        ...

    def execute_cleanup(self, plan: CleanupPlan) -> CleanupReceipt:
        ...


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _validate_id(value: object, *, field_name: str) -> None:
    text = str(value or "").strip()
    if not text or _ID_PATTERN.fullmatch(text) is None:
        raise ValueError(
            f"{field_name} must use lowercase namespaced characters: {value!r}."
        )


def _optional_int(value: object) -> int | None:
    if value is None:
        return None
    return int(value)
