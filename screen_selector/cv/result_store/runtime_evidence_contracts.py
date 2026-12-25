"""Qt-free exact references and projections for Temporal Result Store runs."""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path
from types import MappingProxyType
from typing import Any, Mapping

TEMPORAL_RUNTIME_EVIDENCE_SCHEMA = "screph.cv.temporal-runtime-evidence.v1"
TEMPORAL_RUNTIME_CATALOG_PAGE_LIMIT = 200
TEMPORAL_RESULT_STORE_OWNER_ID = "screph.cv.temporal_store"
_SHA256_PATTERN = re.compile(r"sha256:[0-9a-f]{64}")


class TemporalRuntimeEvidenceError(ValueError):
    """An exact durable temporal evidence reference cannot be represented."""


def _required_text(value: object, field_name: str, *, limit: int = 4096) -> str:
    normalized = str(value or "").strip()
    if not normalized:
        raise TemporalRuntimeEvidenceError(f"{field_name} must not be empty")
    if "\0" in normalized or len(normalized) > limit:
        raise TemporalRuntimeEvidenceError(f"{field_name} is invalid")
    return normalized


def _sha256(value: object, field_name: str) -> str:
    normalized = _required_text(value, field_name, limit=71)
    if _SHA256_PATTERN.fullmatch(normalized) is None:
        raise TemporalRuntimeEvidenceError(
            f"{field_name} must be an exact sha256 digest"
        )
    return normalized


def _portable(value: object, field_name: str, *, depth: int = 0) -> object:
    if depth > 12:
        raise TemporalRuntimeEvidenceError(f"{field_name} exceeds nesting limit")
    if value is None or isinstance(value, (str, bool, int)):
        return value
    if isinstance(value, float):
        if value != value or value in {float("inf"), float("-inf")}:
            raise TemporalRuntimeEvidenceError(
                f"{field_name} contains a non-finite number"
            )
        return value
    if isinstance(value, Mapping):
        if any(not isinstance(key, str) for key in value):
            raise TemporalRuntimeEvidenceError(
                f"{field_name} mapping keys must be strings"
            )
        return MappingProxyType(
            {
                key: _portable(item, f"{field_name}.{key}", depth=depth + 1)
                for key, item in value.items()
            }
        )
    if isinstance(value, (tuple, list)):
        return tuple(
            _portable(item, f"{field_name}[{index}]", depth=depth + 1)
            for index, item in enumerate(value)
        )
    item = getattr(value, "item", None)
    if callable(item):
        scalar = item()
        if scalar is not value:
            return _portable(scalar, field_name, depth=depth + 1)
    raise TemporalRuntimeEvidenceError(
        f"{field_name} contains unsupported {type(value).__name__}"
    )


def _portable_mapping(
    value: Mapping[str, Any],
    field_name: str,
) -> Mapping[str, Any]:
    if not isinstance(value, Mapping):
        raise TemporalRuntimeEvidenceError(f"{field_name} must be a mapping")
    normalized = _portable(value, field_name)
    assert isinstance(normalized, Mapping)
    return normalized


@dataclass(frozen=True, slots=True)
class TemporalRunEvidenceRef:
    store_root: str
    run_id: str
    commit_revision: str
    owner_id: str = TEMPORAL_RESULT_STORE_OWNER_ID

    def __post_init__(self) -> None:
        root_value = _required_text(self.store_root, "store_root")
        root = Path(root_value)
        if not root.is_absolute():
            raise TemporalRuntimeEvidenceError("store_root must be absolute")
        object.__setattr__(self, "store_root", str(root.resolve(strict=False)))
        object.__setattr__(self, "run_id", _required_text(self.run_id, "run_id"))
        object.__setattr__(
            self,
            "commit_revision",
            _sha256(self.commit_revision, "commit_revision"),
        )
        object.__setattr__(
            self,
            "owner_id",
            _required_text(self.owner_id, "owner_id", limit=256),
        )


@dataclass(frozen=True, slots=True)
class TemporalEvidenceCatalogPage:
    section: str
    items: tuple[Mapping[str, Any], ...]
    next_cursor: str
    total_count: int

    def __post_init__(self) -> None:
        section = _required_text(self.section, "section", limit=64)
        if section not in {"outputs", "entities", "issues"}:
            raise TemporalRuntimeEvidenceError(
                f"unsupported temporal catalog section: {section}"
            )
        items = tuple(
            _portable_mapping(item, f"{section}[{index}]")
            for index, item in enumerate(self.items)
        )
        if len(items) > TEMPORAL_RUNTIME_CATALOG_PAGE_LIMIT:
            raise TemporalRuntimeEvidenceError("temporal catalog page is unbounded")
        if (
            isinstance(self.total_count, bool)
            or not isinstance(self.total_count, int)
            or self.total_count < len(items)
        ):
            raise TemporalRuntimeEvidenceError("catalog total_count is invalid")
        object.__setattr__(self, "section", section)
        object.__setattr__(self, "items", items)
        object.__setattr__(self, "next_cursor", str(self.next_cursor or "").strip())

    @property
    def truncated(self) -> bool:
        return bool(self.next_cursor) or len(self.items) < self.total_count


@dataclass(frozen=True, slots=True)
class TemporalRunEvidenceSnapshot:
    evidence_ref: TemporalRunEvidenceRef
    evidence_revision: str
    status: str
    summary: Mapping[str, Any]
    document_revisions: Mapping[str, Any]
    catalogs: tuple[TemporalEvidenceCatalogPage, ...]
    schema_version: str = TEMPORAL_RUNTIME_EVIDENCE_SCHEMA

    def __post_init__(self) -> None:
        if not isinstance(self.evidence_ref, TemporalRunEvidenceRef):
            raise TemporalRuntimeEvidenceError(
                "evidence_ref must be a TemporalRunEvidenceRef"
            )
        evidence_revision = _sha256(
            self.evidence_revision,
            "evidence_revision",
        )
        if evidence_revision != self.evidence_ref.commit_revision:
            raise TemporalRuntimeEvidenceError(
                "evidence revision does not match the exact owner reference"
            )
        catalogs = tuple(self.catalogs)
        sections = [catalog.section for catalog in catalogs]
        if sections != ["outputs", "entities", "issues"]:
            raise TemporalRuntimeEvidenceError(
                "temporal evidence requires ordered outputs/entities/issues catalogs"
            )
        object.__setattr__(self, "evidence_revision", evidence_revision)
        object.__setattr__(self, "status", _required_text(self.status, "status"))
        object.__setattr__(
            self,
            "summary",
            _portable_mapping(self.summary, "summary"),
        )
        object.__setattr__(
            self,
            "document_revisions",
            _portable_mapping(self.document_revisions, "document_revisions"),
        )
        object.__setattr__(self, "catalogs", catalogs)
        object.__setattr__(
            self,
            "schema_version",
            _required_text(self.schema_version, "schema_version", limit=256),
        )


__all__ = [
    "TEMPORAL_RUNTIME_CATALOG_PAGE_LIMIT",
    "TEMPORAL_RUNTIME_EVIDENCE_SCHEMA",
    "TEMPORAL_RESULT_STORE_OWNER_ID",
    "TemporalEvidenceCatalogPage",
    "TemporalRunEvidenceRef",
    "TemporalRunEvidenceSnapshot",
    "TemporalRuntimeEvidenceError",
]
