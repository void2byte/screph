from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Generic, Mapping, TypeVar


TSpec = TypeVar("TSpec")


@dataclass(frozen=True)
class CVSpecMigrationDiagnostic:
    code: str
    path: str = ""
    message: str = ""
    details: Mapping[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "code": str(self.code or ""),
            "path": str(self.path or ""),
            "message": str(self.message or ""),
            "details": dict(self.details or {}),
        }


@dataclass(frozen=True)
class CVSpecMigrationReport:
    spec_kind: str
    schema_version_from: str
    schema_version_to: str
    status: str
    diagnostics: tuple[CVSpecMigrationDiagnostic, ...] = ()

    @property
    def migrated(self) -> bool:
        return self.status == "migrated"

    def to_dict(self) -> dict[str, Any]:
        return {
            "spec_kind": str(self.spec_kind or ""),
            "schema_version_from": str(self.schema_version_from or ""),
            "schema_version_to": str(self.schema_version_to or ""),
            "status": str(self.status or ""),
            "diagnostics": [
                diagnostic.to_dict() for diagnostic in self.diagnostics
            ],
        }


@dataclass(frozen=True)
class CVSpecDecodeResult(Generic[TSpec]):
    spec: TSpec
    migration_report: CVSpecMigrationReport


def require_supported_schema_version(
    payload: Mapping[str, Any],
    *,
    current_version: str,
    strict: bool,
    error_type: type[ValueError],
    spec_label: str,
    supported_legacy_versions: tuple[str, ...] = (),
    supported_legacy_format_versions: tuple[str, ...] = (),
) -> str:
    """Return source version or reject unsupported/future schema versions."""

    explicit_semver = payload.get("schema_version_semver")
    if explicit_semver not in (None, ""):
        source = str(explicit_semver).strip()
        if source == current_version:
            return source
        if not strict and source in set(supported_legacy_versions or ()):
            return source
        if source != current_version:
            raise error_type(
                f"{spec_label} schema_version_semver {source!r} is unsupported; "
                f"expected {current_version!r}."
            )

    legacy_schema = payload.get("schema_version")
    if legacy_schema not in (None, ""):
        source = str(legacy_schema).strip()
        if source == current_version and not strict:
            return source
        if _looks_like_semver(source):
            raise error_type(
                f"{spec_label} legacy schema_version {source!r} is unsupported; "
                f"expected {current_version!r}."
            )

    if strict:
        raise error_type(
            f"{spec_label} schema_version_semver is required."
        )
    legacy_version = payload.get("version")
    if legacy_version in (None, ""):
        return "legacy"
    source = str(legacy_version).strip()
    if source in set(supported_legacy_format_versions or ()):
        return source
    raise error_type(
        f"{spec_label} legacy format version {source!r} is unsupported."
    )


def reject_unknown_fields(
    payload: Mapping[str, Any],
    *,
    allowed_fields: set[str] | frozenset[str],
    error_type: type[ValueError],
    path: str,
) -> None:
    unknown = sorted(str(key) for key in payload if str(key) not in allowed_fields)
    if unknown:
        raise error_type(
            f"{path} contains unknown fields: {', '.join(unknown)}."
        )


def build_migration_report(
    *,
    spec_kind: str,
    schema_version_from: str,
    schema_version_to: str,
    metadata: Mapping[str, Any] | None,
) -> CVSpecMigrationReport:
    diagnostics = []
    metadata_map = dict(metadata or {})
    for raw in tuple(metadata_map.get("migration_warnings") or ()):
        if not isinstance(raw, Mapping):
            continue
        details = dict(raw)
        code = str(details.pop("message", "") or "migration_warning")
        diagnostics.append(
            CVSpecMigrationDiagnostic(
                code=code,
                path=_diagnostic_path(details),
                message=code.replace("_", " "),
                details=details,
            )
        )
    for raw in tuple(metadata_map.get("legacy_fields_removed") or ()):
        if not isinstance(raw, Mapping):
            continue
        details = dict(raw)
        path = str(details.get("field") or "")
        step_id = str(details.get("step_id") or "")
        if step_id and path:
            path = f"steps[{step_id}].{path}"
        diagnostics.append(
            CVSpecMigrationDiagnostic(
                code="legacy_field_removed",
                path=path,
                message="Legacy field was removed during canonicalization.",
                details=details,
            )
        )
    target = str(schema_version_to or "")
    source = str(schema_version_from or "legacy")
    stored_source = str(metadata_map.get("schema_version_from") or "").strip()
    stored_target = str(metadata_map.get("schema_version_to") or "").strip()
    if (
        diagnostics
        and source == target
        and stored_source
        and stored_target == target
    ):
        source = stored_source
    if source != target:
        diagnostics.insert(
            0,
            CVSpecMigrationDiagnostic(
                code="schema_migrated",
                path="schema_version_semver",
                message=f"Schema {source!r} was migrated to {target!r}.",
                details={"from": source, "to": target},
            ),
        )
    return CVSpecMigrationReport(
        spec_kind=str(spec_kind or ""),
        schema_version_from=source,
        schema_version_to=target,
        status="migrated" if diagnostics else "current",
        diagnostics=tuple(diagnostics),
    )


def _diagnostic_path(details: Mapping[str, Any]) -> str:
    if details.get("step_id"):
        return f"steps[{details['step_id']}]"
    collection = str(details.get("collection") or "").strip()
    if collection and details.get("index") not in (None, ""):
        return f"{collection}[{details['index']}]"
    if details.get("index") not in (None, ""):
        return f"items[{details['index']}]"
    return ""


def _looks_like_semver(value: str) -> bool:
    parts = str(value or "").split(".")
    return len(parts) == 3 and all(part.isdigit() for part in parts)


__all__ = [
    "CVSpecDecodeResult",
    "CVSpecMigrationDiagnostic",
    "CVSpecMigrationReport",
    "build_migration_report",
    "reject_unknown_fields",
    "require_supported_schema_version",
]
