"""Qt-free Plan 39A shadow-inventory contracts.

The inventory records what registries expose without promoting registry
presence to product support. A canonical capability key exists only after an
owner-supplied identity policy fills every Plan 39 surface dimension.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum
import hashlib
import json
from typing import Any, Mapping


CV_SUPPORTED_SURFACE_INVENTORY_SCHEMA_VERSION = 1
_MAX_ENTRIES = 8192
_MAX_MANIFEST_BYTES = 16 * 1024 * 1024


class CVSurfaceComponentKind(str, Enum):
    METHOD = "method"
    TEMPORAL_PROVIDER = "temporal_provider"
    ASSOCIATION_BACKEND = "association_backend"


class CVSurfaceInventoryStatus(str, Enum):
    AVAILABLE = "available"
    UNAVAILABLE = "unavailable"
    INCOMPLETE = "incomplete"
    FAILED = "failed"


def _text(
    value: object,
    field_name: str,
    *,
    max_length: int = 1024,
) -> str:
    normalized = str(value or "").strip()
    if not normalized:
        raise ValueError(f"{field_name} is required.")
    if len(normalized) > max_length:
        raise ValueError(f"{field_name} exceeds its bounded contract.")
    return normalized


def _optional_text(
    value: object,
    field_name: str,
    *,
    max_length: int = 4096,
) -> str:
    normalized = str(value or "").strip()
    if len(normalized) > max_length:
        raise ValueError(f"{field_name} exceeds its bounded contract.")
    return normalized


def _refs(
    values: object,
    field_name: str,
    *,
    allow_empty: bool = True,
) -> tuple[str, ...]:
    if isinstance(values, (str, bytes)):
        raise TypeError(f"{field_name} must be a sequence.")
    normalized = tuple(
        dict.fromkeys(
            _text(item, f"{field_name} item", max_length=512)
            for item in tuple(values or ())
        )
    )
    if not allow_empty and not normalized:
        raise ValueError(f"{field_name} must not be empty.")
    if len(normalized) > 128:
        raise ValueError(f"{field_name} exceeds its bounded contract.")
    return normalized


def _canonical_json_bytes(value: object) -> bytes:
    return json.dumps(
        value,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
        allow_nan=False,
    ).encode("utf-8")


def _content_ref(prefix: str, value: object) -> str:
    return f"{prefix}:sha256:{hashlib.sha256(_canonical_json_bytes(value)).hexdigest()}"


@dataclass(frozen=True, slots=True)
class CVSurfaceRegistration:
    component_kind: CVSurfaceComponentKind
    component_id: str
    app_mode: str
    input_kinds: tuple[str, ...]
    output_kind: str
    descriptor_ref: str
    registered_available: bool = True
    unavailable_reason: str = ""

    def __post_init__(self) -> None:
        kind = (
            self.component_kind
            if isinstance(self.component_kind, CVSurfaceComponentKind)
            else CVSurfaceComponentKind(str(self.component_kind))
        )
        object.__setattr__(self, "component_kind", kind)
        for name in (
            "component_id",
            "app_mode",
            "output_kind",
            "descriptor_ref",
        ):
            object.__setattr__(
                self,
                name,
                _text(getattr(self, name), name),
            )
        object.__setattr__(
            self,
            "input_kinds",
            _refs(self.input_kinds, "input_kinds"),
        )
        if not isinstance(self.registered_available, bool):
            raise TypeError("registered_available must be a boolean.")
        reason = _optional_text(
            self.unavailable_reason,
            "unavailable_reason",
        )
        if not self.registered_available and not reason:
            raise ValueError(
                "an unavailable registration requires unavailable_reason."
            )
        if self.registered_available and reason:
            raise ValueError(
                "an available registration cannot have unavailable_reason."
            )
        object.__setattr__(self, "unavailable_reason", reason)

    @property
    def selector(self) -> tuple[str, str, str, str]:
        return (
            self.component_kind.value,
            self.component_id,
            self.app_mode,
            self.output_kind,
        )

    @property
    def registration_ref(self) -> str:
        return _content_ref(
            "cv.surface.registration",
            {
                "app_mode": self.app_mode,
                "component_id": self.component_id,
                "component_kind": self.component_kind.value,
                "output_kind": self.output_kind,
            },
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "registration_ref": self.registration_ref,
            "component_kind": self.component_kind.value,
            "component_id": self.component_id,
            "app_mode": self.app_mode,
            "input_kinds": list(self.input_kinds),
            "output_kind": self.output_kind,
            "descriptor_ref": self.descriptor_ref,
            "registered_available": self.registered_available,
            "unavailable_reason": self.unavailable_reason,
        }

    @classmethod
    def from_mapping(cls, value: Mapping[str, Any]) -> "CVSurfaceRegistration":
        if not isinstance(value, Mapping):
            raise TypeError("surface registration must be a mapping.")
        payload = dict(value)
        expected = {
            "registration_ref",
            "component_kind",
            "component_id",
            "app_mode",
            "input_kinds",
            "output_kind",
            "descriptor_ref",
            "registered_available",
            "unavailable_reason",
        }
        if set(payload) != expected:
            raise ValueError(
                "surface registration keys do not match its contract."
            )
        if not isinstance(payload["input_kinds"], list):
            raise TypeError("input_kinds must be a list.")
        registration = cls(
            component_kind=payload["component_kind"],
            component_id=payload["component_id"],
            app_mode=payload["app_mode"],
            input_kinds=tuple(payload["input_kinds"]),
            output_kind=payload["output_kind"],
            descriptor_ref=payload["descriptor_ref"],
            registered_available=payload["registered_available"],
            unavailable_reason=payload["unavailable_reason"],
        )
        if payload["registration_ref"] != registration.registration_ref:
            raise ValueError("surface registration_ref does not match content.")
        return registration


@dataclass(frozen=True, slots=True)
class CVSurfaceIdentityPolicy:
    component_kind: CVSurfaceComponentKind
    component_id: str
    app_mode: str
    output_kind: str
    execution_role: str
    source_kind: str
    backend_profile: str
    output_intent: str
    platform_profile: str
    build_profile: str
    policy_ref: str

    def __post_init__(self) -> None:
        kind = (
            self.component_kind
            if isinstance(self.component_kind, CVSurfaceComponentKind)
            else CVSurfaceComponentKind(str(self.component_kind))
        )
        object.__setattr__(self, "component_kind", kind)
        for name in (
            "component_id",
            "app_mode",
            "output_kind",
            "execution_role",
            "source_kind",
            "backend_profile",
            "output_intent",
            "platform_profile",
            "build_profile",
            "policy_ref",
        ):
            object.__setattr__(
                self,
                name,
                _text(getattr(self, name), name),
            )

    @property
    def selector(self) -> tuple[str, str, str, str]:
        return (
            self.component_kind.value,
            self.component_id,
            self.app_mode,
            self.output_kind,
        )

    @property
    def policy_identity(self) -> tuple[str, ...]:
        return (
            *self.selector,
            self.execution_role,
            self.source_kind,
            self.backend_profile,
            self.output_intent,
            self.platform_profile,
            self.build_profile,
        )


@dataclass(frozen=True, slots=True)
class CVSurfaceIdentity:
    app_mode: str
    execution_role: str
    component_kind: CVSurfaceComponentKind
    component_id: str
    source_kind: str
    backend_profile: str
    output_kind: str
    output_intent: str
    platform_profile: str
    build_profile: str

    def __post_init__(self) -> None:
        kind = (
            self.component_kind
            if isinstance(self.component_kind, CVSurfaceComponentKind)
            else CVSurfaceComponentKind(str(self.component_kind))
        )
        object.__setattr__(self, "component_kind", kind)
        for name in (
            "app_mode",
            "execution_role",
            "component_id",
            "source_kind",
            "backend_profile",
            "output_kind",
            "output_intent",
            "platform_profile",
            "build_profile",
        ):
            object.__setattr__(
                self,
                name,
                _text(getattr(self, name), name),
            )

    @classmethod
    def from_policy(cls, policy: CVSurfaceIdentityPolicy) -> "CVSurfaceIdentity":
        return cls(
            app_mode=policy.app_mode,
            execution_role=policy.execution_role,
            component_kind=policy.component_kind,
            component_id=policy.component_id,
            source_kind=policy.source_kind,
            backend_profile=policy.backend_profile,
            output_kind=policy.output_kind,
            output_intent=policy.output_intent,
            platform_profile=policy.platform_profile,
            build_profile=policy.build_profile,
        )

    @property
    def capability_key(self) -> str:
        return _content_ref("cv.surface", self.to_dict())

    def to_dict(self) -> dict[str, Any]:
        return {
            "app_mode": self.app_mode,
            "execution_role": self.execution_role,
            "component_kind": self.component_kind.value,
            "component_id": self.component_id,
            "source_kind": self.source_kind,
            "backend_profile": self.backend_profile,
            "output_kind": self.output_kind,
            "output_intent": self.output_intent,
            "platform_profile": self.platform_profile,
            "build_profile": self.build_profile,
        }

    @classmethod
    def from_mapping(cls, value: Mapping[str, Any]) -> "CVSurfaceIdentity":
        if not isinstance(value, Mapping):
            raise TypeError("surface identity must be a mapping.")
        payload = dict(value)
        expected = {
            "app_mode",
            "execution_role",
            "component_kind",
            "component_id",
            "source_kind",
            "backend_profile",
            "output_kind",
            "output_intent",
            "platform_profile",
            "build_profile",
        }
        if set(payload) != expected:
            raise ValueError("surface identity keys do not match its contract.")
        return cls(**payload)


@dataclass(frozen=True, slots=True)
class CVSurfaceInventoryEntry:
    registration: CVSurfaceRegistration
    status: CVSurfaceInventoryStatus
    identity: CVSurfaceIdentity | None = None
    policy_ref: str = ""
    issue_codes: tuple[str, ...] = ()
    message: str = ""

    def __post_init__(self) -> None:
        if not isinstance(self.registration, CVSurfaceRegistration):
            raise TypeError("registration must be a CVSurfaceRegistration.")
        status = (
            self.status
            if isinstance(self.status, CVSurfaceInventoryStatus)
            else CVSurfaceInventoryStatus(str(self.status))
        )
        if self.identity is not None and not isinstance(
            self.identity,
            CVSurfaceIdentity,
        ):
            raise TypeError("identity must be a CVSurfaceIdentity.")
        if self.identity is not None and (
            self.identity.component_kind is not self.registration.component_kind
            or self.identity.component_id != self.registration.component_id
            or self.identity.app_mode != self.registration.app_mode
            or self.identity.output_kind != self.registration.output_kind
        ):
            raise ValueError(
                "surface identity does not match its registry registration."
            )
        policy_ref = _optional_text(self.policy_ref, "policy_ref")
        issues = _refs(self.issue_codes, "issue_codes")
        message = _optional_text(self.message, "message")
        if status is CVSurfaceInventoryStatus.AVAILABLE:
            if self.identity is None or not policy_ref or issues:
                raise ValueError(
                    "available inventory entry requires identity and policy."
                )
            if not self.registration.registered_available:
                raise ValueError(
                    "unavailable registration cannot produce available entry."
                )
        elif status is CVSurfaceInventoryStatus.UNAVAILABLE:
            if self.identity is None or not policy_ref or not issues:
                raise ValueError(
                    "unavailable entry requires identity, policy and issues."
                )
        else:
            if self.identity is not None or policy_ref or not issues:
                raise ValueError(
                    "incomplete/failed entry must have issues without identity."
                )
        object.__setattr__(self, "status", status)
        object.__setattr__(self, "policy_ref", policy_ref)
        object.__setattr__(self, "issue_codes", issues)
        object.__setattr__(self, "message", message)

    @property
    def capability_key(self) -> str:
        return self.identity.capability_key if self.identity is not None else ""

    @property
    def entry_ref(self) -> str:
        return _content_ref(
            "cv.surface.entry",
            {
                "capability_key": self.capability_key,
                "policy_ref": self.policy_ref,
                "registration_ref": self.registration.registration_ref,
                "status": self.status.value,
            },
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "entry_ref": self.entry_ref,
            "registration": self.registration.to_dict(),
            "status": self.status.value,
            "identity": (
                self.identity.to_dict() if self.identity is not None else None
            ),
            "capability_key": self.capability_key,
            "policy_ref": self.policy_ref,
            "issue_codes": list(self.issue_codes),
            "message": self.message,
        }

    @classmethod
    def from_mapping(cls, value: Mapping[str, Any]) -> "CVSurfaceInventoryEntry":
        if not isinstance(value, Mapping):
            raise TypeError("surface inventory entry must be a mapping.")
        payload = dict(value)
        expected = {
            "entry_ref",
            "registration",
            "status",
            "identity",
            "capability_key",
            "policy_ref",
            "issue_codes",
            "message",
        }
        if set(payload) != expected:
            raise ValueError(
                "surface inventory entry keys do not match its contract."
            )
        if not isinstance(payload["registration"], Mapping):
            raise TypeError("registration must be a mapping.")
        identity_payload = payload["identity"]
        if identity_payload is not None and not isinstance(
            identity_payload,
            Mapping,
        ):
            raise TypeError("identity must be a mapping or null.")
        if not isinstance(payload["issue_codes"], list):
            raise TypeError("issue_codes must be a list.")
        entry = cls(
            registration=CVSurfaceRegistration.from_mapping(
                payload["registration"]
            ),
            status=payload["status"],
            identity=(
                CVSurfaceIdentity.from_mapping(identity_payload)
                if identity_payload is not None
                else None
            ),
            policy_ref=payload["policy_ref"],
            issue_codes=tuple(payload["issue_codes"]),
            message=payload["message"],
        )
        if payload["entry_ref"] != entry.entry_ref:
            raise ValueError("surface entry_ref does not match content.")
        if payload["capability_key"] != entry.capability_key:
            raise ValueError("surface capability_key does not match identity.")
        return entry


@dataclass(frozen=True, slots=True)
class CVSurfaceInventoryManifest:
    inventory_revision: str
    entries: tuple[CVSurfaceInventoryEntry, ...]
    schema_version: int = CV_SUPPORTED_SURFACE_INVENTORY_SCHEMA_VERSION

    def __post_init__(self) -> None:
        if (
            isinstance(self.schema_version, bool)
            or self.schema_version
            != CV_SUPPORTED_SURFACE_INVENTORY_SCHEMA_VERSION
        ):
            raise ValueError("unsupported surface inventory schema version.")
        object.__setattr__(
            self,
            "inventory_revision",
            _text(self.inventory_revision, "inventory_revision"),
        )
        entries = tuple(self.entries or ())
        if not entries:
            raise ValueError("surface inventory must contain entries.")
        if len(entries) > _MAX_ENTRIES:
            raise ValueError("surface inventory exceeds its bounded contract.")
        if any(not isinstance(item, CVSurfaceInventoryEntry) for item in entries):
            raise TypeError("entries must be typed surface inventory entries.")
        ordered = tuple(sorted(entries, key=lambda item: item.entry_ref))
        if len({item.entry_ref for item in ordered}) != len(ordered):
            raise ValueError("surface inventory contains duplicate entries.")
        capability_keys = tuple(
            item.capability_key for item in ordered if item.capability_key
        )
        if len(set(capability_keys)) != len(capability_keys):
            raise ValueError("surface inventory contains duplicate capabilities.")
        object.__setattr__(self, "entries", ordered)
        if len(_canonical_json_bytes(self.to_dict())) > _MAX_MANIFEST_BYTES:
            raise ValueError("surface inventory exceeds its byte limit.")

    @property
    def manifest_ref(self) -> str:
        return _content_ref("cv.surface.manifest", self._content_dict())

    def _content_dict(self) -> dict[str, Any]:
        return {
            "schema_version": self.schema_version,
            "inventory_revision": self.inventory_revision,
            "entries": [item.to_dict() for item in self.entries],
        }

    def to_dict(self) -> dict[str, Any]:
        return {
            **self._content_dict(),
            "manifest_ref": self.manifest_ref,
        }

    @classmethod
    def from_mapping(cls, value: Mapping[str, Any]) -> "CVSurfaceInventoryManifest":
        if not isinstance(value, Mapping):
            raise TypeError("surface inventory manifest must be a mapping.")
        payload = dict(value)
        expected = {
            "schema_version",
            "inventory_revision",
            "entries",
            "manifest_ref",
        }
        if set(payload) != expected:
            raise ValueError(
                "surface inventory manifest keys do not match its contract."
            )
        if not isinstance(payload["entries"], list):
            raise TypeError("surface inventory entries must be a list.")
        manifest = cls(
            schema_version=payload["schema_version"],
            inventory_revision=payload["inventory_revision"],
            entries=tuple(
                CVSurfaceInventoryEntry.from_mapping(item)
                for item in payload["entries"]
            ),
        )
        if payload["manifest_ref"] != manifest.manifest_ref:
            raise ValueError("surface manifest_ref does not match content.")
        return manifest


def encode_surface_inventory_manifest(
    manifest: CVSurfaceInventoryManifest,
) -> bytes:
    if not isinstance(manifest, CVSurfaceInventoryManifest):
        raise TypeError("manifest must be a CVSurfaceInventoryManifest.")
    return _canonical_json_bytes(manifest.to_dict())


def decode_surface_inventory_manifest(
    payload: bytes,
) -> CVSurfaceInventoryManifest:
    if not isinstance(payload, bytes):
        raise TypeError("surface inventory payload must be bytes.")
    if not payload or len(payload) > _MAX_MANIFEST_BYTES:
        raise ValueError("surface inventory payload violates its byte limit.")
    try:
        decoded = json.loads(payload.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise ValueError("surface inventory payload is not valid JSON.") from exc
    if not isinstance(decoded, Mapping):
        raise TypeError("surface inventory payload must contain an object.")
    manifest = CVSurfaceInventoryManifest.from_mapping(decoded)
    if encode_surface_inventory_manifest(manifest) != payload:
        raise ValueError("surface inventory payload is not canonical.")
    return manifest


__all__ = [
    "CV_SUPPORTED_SURFACE_INVENTORY_SCHEMA_VERSION",
    "CVSurfaceComponentKind",
    "CVSurfaceIdentity",
    "CVSurfaceIdentityPolicy",
    "CVSurfaceInventoryEntry",
    "CVSurfaceInventoryManifest",
    "CVSurfaceInventoryStatus",
    "CVSurfaceRegistration",
    "decode_surface_inventory_manifest",
    "encode_surface_inventory_manifest",
]
