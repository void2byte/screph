"""Common, Qt-free CV payload contracts owned by Plan 38B.

The contract is deliberately small.  It describes one typed payload and its
spatial/temporal identity; it does not persist the value, allocate a result
store, or choose a viewer.  Sequence-specific alignment and run lineage live
in :mod:`screen_selector.cv.sequences.contracts`.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum
import hashlib
import json
import math
import re
from types import MappingProxyType
from typing import Any, Mapping


CV_PAYLOAD_ENVELOPE_SCHEMA_VERSION = "cv-payload-envelope.v1"
CV_PAYLOAD_ENVELOPE_MAX_BYTES = 256 * 1024
CV_PAYLOAD_MAX_DEPTH = 8
CV_PAYLOAD_MAX_ITEMS = 512
CV_PAYLOAD_MAX_ISSUES = 32
CV_PAYLOAD_REF_PREFIX = "cvp:sha256:"

_CONTROL_CHARACTER_RE = re.compile(r"[\x00-\x1f\x7f]")
_PAYLOAD_REF_RE = re.compile(r"cvp:sha256:[0-9a-f]{64}\Z")

# These kinds are spatial by their declared semantics.  Unknown kinds are
# still accepted, but their producer must explicitly provide a space when it
# wants a spatial presentation.
_SPATIAL_KINDS = frozenset(
    {
        "frame_raster",
        "mask",
        "depth_map",
        "frame_geometry",
        "detections",
        "keypoints",
        "descriptors",
        "frame_pair_matches",
        "optical_flow",
        "pair_transform",
        "camera_pose",
        "pose_trajectory",
        "motion_increment",
        "object_observation",
        "object_track",
        "point_cloud",
    }
)


class CVPayloadStatus(str, Enum):
    """Publication state of one payload value or bounded artifact reference."""

    PRESENT = "present"
    EMPTY = "empty"
    ABSENT = "absent"
    PARTIAL = "partial"
    UNAVAILABLE = "unavailable"
    FAILED = "failed"


# ``CVPayloadState`` is a readable compatibility spelling for consumers that
# used the state terminology before the envelope name was fixed.
CVPayloadState = CVPayloadStatus

_STATUS_ALIASES = {
    "ok": CVPayloadStatus.PRESENT,
    "ok_empty": CVPayloadStatus.EMPTY,
    "preview_only": CVPayloadStatus.PARTIAL,
    "runtime_error": CVPayloadStatus.FAILED,
    "developer_bug": CVPayloadStatus.FAILED,
    "user_config_error": CVPayloadStatus.UNAVAILABLE,
    "error": CVPayloadStatus.FAILED,
}


def _text(
    value: object,
    field_name: str,
    *,
    required: bool = False,
    max_length: int = 512,
) -> str:
    normalized = str(value or "").strip()
    if required and not normalized:
        raise ValueError(f"{field_name} must not be empty.")
    if len(normalized) > max_length:
        raise ValueError(f"{field_name} exceeds its bounded contract.")
    if _CONTROL_CHARACTER_RE.search(normalized):
        raise ValueError(f"{field_name} contains a control character.")
    return normalized


def _normalize_units(value: object) -> str | Mapping[str, str]:
    if value is None:
        return ""
    if isinstance(value, Mapping):
        normalized: dict[str, str] = {}
        if len(value) > 128:
            raise ValueError("units mapping exceeds its bounded contract.")
        for raw_key, raw_value in value.items():
            key = _text(raw_key, "units key", required=True, max_length=128)
            unit = _text(raw_value, f"units[{key}]", required=True, max_length=128)
            normalized[key] = unit
        return MappingProxyType(dict(sorted(normalized.items())))
    if isinstance(value, str):
        return _text(value, "units", max_length=128)
    raise TypeError("units must be a string, mapping, or empty.")


def _freeze_json_value(value: Any, *, depth: int = 0) -> Any:
    if depth > CV_PAYLOAD_MAX_DEPTH:
        raise ValueError("payload value exceeds the maximum nesting depth.")
    if value is None or isinstance(value, (bool, int, str)):
        if isinstance(value, str) and len(value) > 4096:
            raise ValueError("payload string exceeds its bounded contract.")
        return value
    if isinstance(value, float):
        if not math.isfinite(value):
            raise ValueError("payload numeric values must be finite.")
        return value
    if isinstance(value, Mapping):
        if len(value) > CV_PAYLOAD_MAX_ITEMS:
            raise ValueError("payload mapping exceeds its bounded contract.")
        normalized: dict[str, Any] = {}
        for raw_key, raw_item in value.items():
            key = _text(raw_key, "payload mapping key", required=True, max_length=256)
            normalized[key] = _freeze_json_value(raw_item, depth=depth + 1)
        return MappingProxyType(dict(sorted(normalized.items())))
    if isinstance(value, (tuple, list)):
        if len(value) > CV_PAYLOAD_MAX_ITEMS:
            raise ValueError("payload sequence exceeds its bounded contract.")
        return tuple(
            _freeze_json_value(item, depth=depth + 1) for item in value
        )
    raise TypeError(
        "payload value must be JSON-safe (mapping, sequence, scalar, or null)."
    )


def _plain_json_value(value: Any) -> Any:
    if isinstance(value, Mapping):
        return {
            str(key): _plain_json_value(item)
            for key, item in value.items()
        }
    if isinstance(value, tuple):
        return [_plain_json_value(item) for item in value]
    return value


@dataclass(frozen=True, slots=True)
class CVPayloadIssue:
    """Bounded diagnostic attached to a payload envelope."""

    code: str
    message: str = ""
    severity: str = "error"
    source: str = ""
    details: Mapping[str, Any] = MappingProxyType({})

    def __post_init__(self) -> None:
        code = _text(self.code, "payload issue code", required=True, max_length=128)
        message = _text(self.message, "payload issue message", max_length=512)
        severity = _text(self.severity, "payload issue severity", required=True, max_length=32)
        source = _text(self.source, "payload issue source", max_length=128)
        details = _freeze_json_value(dict(self.details or {}))
        if not isinstance(details, Mapping):
            raise TypeError("payload issue details must be a mapping.")
        object.__setattr__(self, "code", code)
        object.__setattr__(self, "message", message)
        object.__setattr__(self, "severity", severity)
        object.__setattr__(self, "source", source)
        object.__setattr__(self, "details", details)

    def to_dict(self) -> dict[str, Any]:
        return {
            "code": self.code,
            "message": self.message,
            "severity": self.severity,
            "source": self.source,
            "details": _plain_json_value(self.details),
        }

    @classmethod
    def from_any(cls, value: object) -> "CVPayloadIssue":
        if isinstance(value, cls):
            return value
        if isinstance(value, Mapping):
            return cls(
                code=str(value.get("code") or value.get("message") or ""),
                message=str(value.get("message") or ""),
                severity=str(value.get("severity") or "error"),
                source=str(value.get("source") or ""),
                details=(
                    value.get("details")
                    if isinstance(value.get("details"), Mapping)
                    else {}
                ),
            )
        text = _text(value, "payload issue", required=True, max_length=512)
        return cls(code=text, message=text)


@dataclass(frozen=True, slots=True)
class CVPayloadEnvelope:
    """Versioned typed payload identity and bounded value/reference.

    ``value`` is intentionally JSON-safe and capped.  Large or non-JSON
    payloads must use ``artifact_ref``; this class does not resolve that ref.
    ``payload_ref`` is a deterministic identity derived from this immutable
    envelope and is not a persistence authority.
    """

    kind: str
    schema_version: str
    status: CVPayloadStatus | str
    issues: tuple[CVPayloadIssue | str | Mapping[str, Any], ...] = ()
    coordinate_space: str = ""
    frame_id: str = ""
    transform_ref: str = ""
    units: str | Mapping[str, str] = ""
    clock_domain: str = ""
    value: Any = None
    artifact_ref: str = ""
    source_ref: str = ""
    envelope_schema_version: str = CV_PAYLOAD_ENVELOPE_SCHEMA_VERSION

    def __post_init__(self) -> None:
        kind = _text(self.kind, "payload kind", required=True, max_length=128)
        schema_version = _text(
            self.schema_version,
            "payload schema_version",
            required=True,
            max_length=128,
        )
        try:
            raw_status = str(self.status or "").strip().lower()
            status = (
                self.status
                if isinstance(self.status, CVPayloadStatus)
                else (
                    _STATUS_ALIASES[raw_status]
                    if raw_status in _STATUS_ALIASES
                    else CVPayloadStatus(raw_status)
                )
            )
        except ValueError as exc:
            raise ValueError(
                f"Unsupported CV payload status: {self.status!r}."
            ) from exc
        envelope_schema_version = _text(
            self.envelope_schema_version,
            "envelope_schema_version",
            required=True,
            max_length=64,
        )
        if envelope_schema_version != CV_PAYLOAD_ENVELOPE_SCHEMA_VERSION:
            raise ValueError(
                "Unsupported CV payload envelope schema version."
            )
        coordinate_space = _text(
            self.coordinate_space,
            "coordinate_space",
            max_length=128,
        )
        frame_id = _text(self.frame_id, "frame_id", max_length=256)
        transform_ref = _text(self.transform_ref, "transform_ref", max_length=512)
        clock_domain = _text(self.clock_domain, "clock_domain", max_length=128)
        source_ref = _text(self.source_ref, "source_ref", max_length=512)
        artifact_ref = _text(self.artifact_ref, "artifact_ref", max_length=512)
        if self.value is not None and artifact_ref:
            raise ValueError(
                "A CV payload envelope cannot contain both value and artifact_ref."
            )
        value = _freeze_json_value(self.value)
        units = _normalize_units(self.units)
        issues: list[CVPayloadIssue] = []
        seen_codes: set[str] = set()
        for raw_issue in tuple(self.issues or ()):
            issue = CVPayloadIssue.from_any(raw_issue)
            if issue.code in seen_codes:
                continue
            seen_codes.add(issue.code)
            issues.append(issue)
        if len(issues) > CV_PAYLOAD_MAX_ISSUES:
            raise ValueError("payload issues exceed their bounded contract.")
        material = value is not None or bool(artifact_ref)
        if status is CVPayloadStatus.PRESENT and not material:
            raise ValueError("Present payloads require value or artifact_ref.")
        if status in {
            CVPayloadStatus.ABSENT,
            CVPayloadStatus.UNAVAILABLE,
            CVPayloadStatus.FAILED,
        } and material:
            raise ValueError(
                f"{status.value} payloads cannot carry a plausible value."
            )
        if status in {
            CVPayloadStatus.PARTIAL,
            CVPayloadStatus.UNAVAILABLE,
            CVPayloadStatus.FAILED,
        } and not issues:
            raise ValueError(
                f"{status.value} payloads require an explicit issue."
            )
        if kind in _SPATIAL_KINDS and material and not coordinate_space:
            raise ValueError(
                "Spatial payloads require an explicit coordinate_space."
            )
        if transform_ref and not frame_id:
            raise ValueError(
                "transform_ref requires the associated frame_id."
            )
        encoded = json.dumps(
            {
                "kind": kind,
                "schema_version": schema_version,
                "status": status.value,
                "issues": [
                    issue.to_dict()
                    for issue in issues
                ],
                "coordinate_space": coordinate_space,
                "frame_id": frame_id,
                "transform_ref": transform_ref,
                "units": _plain_json_value(units),
                "clock_domain": clock_domain,
                "value": _plain_json_value(value),
                "artifact_ref": artifact_ref,
                "source_ref": source_ref,
                "envelope_schema_version": envelope_schema_version,
            },
            ensure_ascii=False,
            sort_keys=True,
            separators=(",", ":"),
            allow_nan=False,
        ).encode("utf-8")
        if len(encoded) > CV_PAYLOAD_ENVELOPE_MAX_BYTES:
            raise ValueError(
                "CV payload envelope exceeds its bounded byte contract."
            )
        object.__setattr__(self, "kind", kind)
        object.__setattr__(self, "schema_version", schema_version)
        object.__setattr__(self, "status", status)
        object.__setattr__(self, "issues", tuple(issues))
        object.__setattr__(self, "coordinate_space", coordinate_space)
        object.__setattr__(self, "frame_id", frame_id)
        object.__setattr__(self, "transform_ref", transform_ref)
        object.__setattr__(self, "units", units)
        object.__setattr__(self, "clock_domain", clock_domain)
        object.__setattr__(self, "value", value)
        object.__setattr__(self, "artifact_ref", artifact_ref)
        object.__setattr__(self, "source_ref", source_ref)
        object.__setattr__(
            self,
            "envelope_schema_version",
            envelope_schema_version,
        )

    @property
    def payload_schema_version(self) -> str:
        """Alias used by temporal bindings."""

        return self.schema_version

    @property
    def frame_ref(self) -> str:
        return self.frame_id

    @property
    def transform(self) -> str:
        return self.transform_ref

    @property
    def payload_ref(self) -> str:
        digest = hashlib.sha256(self.canonical_bytes()).hexdigest()
        return f"{CV_PAYLOAD_REF_PREFIX}{digest}"

    @property
    def has_material(self) -> bool:
        return self.value is not None or bool(self.artifact_ref)

    @property
    def issue_codes(self) -> tuple[str, ...]:
        """Stable code-only view for lightweight consumers."""

        return tuple(issue.code for issue in self.issues)

    @property
    def is_inline(self) -> bool:
        return self.value is not None

    def canonical_bytes(self) -> bytes:
        return json.dumps(
            self.to_dict(),
            ensure_ascii=False,
            sort_keys=True,
            separators=(",", ":"),
            allow_nan=False,
        ).encode("utf-8")

    def to_dict(self) -> dict[str, Any]:
        return {
            "envelope_schema_version": self.envelope_schema_version,
            "kind": self.kind,
            "schema_version": self.schema_version,
            "status": self.status.value,
            "issues": [issue.to_dict() for issue in self.issues],
            "coordinate_space": self.coordinate_space,
            "frame_id": self.frame_id,
            "transform_ref": self.transform_ref,
            "units": _plain_json_value(self.units),
            "clock_domain": self.clock_domain,
            "value": _plain_json_value(self.value),
            "artifact_ref": self.artifact_ref,
            "source_ref": self.source_ref,
        }

    @classmethod
    def from_mapping(cls, value: Mapping[str, Any]) -> "CVPayloadEnvelope":
        if not isinstance(value, Mapping):
            raise TypeError("CV payload envelope must be a mapping.")
        envelope = cls(
            kind=str(value.get("kind") or ""),
            schema_version=str(
                value.get("schema_version")
                or value.get("payload_schema_version")
                or ""
            ),
            status=str(value.get("status") or ""),
            issues=tuple(value.get("issues") or ()),
            coordinate_space=str(value.get("coordinate_space") or ""),
            frame_id=str(value.get("frame_id") or ""),
            transform_ref=str(value.get("transform_ref") or ""),
            units=value.get("units") or "",
            clock_domain=str(value.get("clock_domain") or ""),
            value=value.get("value"),
            artifact_ref=str(value.get("artifact_ref") or ""),
            source_ref=str(value.get("source_ref") or ""),
            envelope_schema_version=str(
                value.get("envelope_schema_version")
                or value.get("contract_version")
                or CV_PAYLOAD_ENVELOPE_SCHEMA_VERSION
            ),
        )
        supplied_ref = str(value.get("payload_ref") or "").strip()
        if supplied_ref and supplied_ref != envelope.payload_ref:
            raise ValueError("CV payload_ref does not match envelope content.")
        return envelope

    @classmethod
    def unavailable(
        cls,
        *,
        kind: str,
        schema_version: str,
        code: str,
        message: str = "",
        **identity: Any,
    ) -> "CVPayloadEnvelope":
        return cls(
            kind=kind,
            schema_version=schema_version,
            status=CVPayloadStatus.UNAVAILABLE,
            issues=(CVPayloadIssue(code=code, message=message),),
            **identity,
        )


def is_payload_ref(value: object) -> bool:
    """Return whether a value is a computed CV payload reference."""

    return bool(_PAYLOAD_REF_RE.fullmatch(str(value or "").strip().lower()))


__all__ = [
    "CV_PAYLOAD_ENVELOPE_MAX_BYTES",
    "CV_PAYLOAD_ENVELOPE_SCHEMA_VERSION",
    "CV_PAYLOAD_MAX_DEPTH",
    "CV_PAYLOAD_MAX_ITEMS",
    "CV_PAYLOAD_MAX_ISSUES",
    "CV_PAYLOAD_REF_PREFIX",
    "CVPayloadEnvelope",
    "CVPayloadIssue",
    "CVPayloadState",
    "CVPayloadStatus",
    "is_payload_ref",
]
