"""Executable contract for the closed Screph project v1 root envelope."""

from __future__ import annotations

from dataclasses import dataclass, fields
import re
from typing import Any, Mapping

from schemas.contract_validation import contract_schema_errors

from .serialization import (
    CANONICAL_JSON_PROFILE,
    MAX_SIGNED_64,
    CanonicalJsonError,
    canonical_json_bytes,
)
from .validation import validate_sha256_digest, validate_utc_timestamp
from .paths import (
    ArtifactRefError,
    require_casefold_unique_refs,
    validate_artifact_ref,
)

CANONICAL_PROJECT_JSON_ROLE = "canonical_project"
CANONICAL_PROJECT_SCHEMA_VERSION = "1.0.0"
CANONICAL_PROJECT_SCHEMA_RESOURCE = "screph-project-1.0.0.schema.json"
CANONICAL_PROJECT_SCHEMA_URI = (
    "https://screph.local/schemas/screph-project-1.0.0.schema.json"
)

_ID_PATTERN = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:-]{0,159}$")
_SEMVER_PATTERN = re.compile(r"^[0-9]+\.[0-9]+\.[0-9]+$")


class ProjectContractError(ValueError):
    """A project root violates the accepted v1 envelope contract."""


def _safe_artifact_ref(value: object, field_name: str) -> str:
    try:
        return validate_artifact_ref(value)
    except ArtifactRefError as exc:
        raise ProjectContractError(f"{field_name}: {exc}") from exc


def _digest(value: object, field_name: str) -> str:
    try:
        return validate_sha256_digest(value)
    except ValueError as exc:
        raise ProjectContractError(f"{field_name}: {exc}") from exc


def _timestamp(value: object, field_name: str) -> str:
    try:
        return validate_utc_timestamp(value)
    except ValueError as exc:
        raise ProjectContractError(f"{field_name}: {exc}") from exc


def _project_revision(value: object) -> int:
    if type(value) is not int or not 1 <= value <= MAX_SIGNED_64:
        raise ProjectContractError(
            "project_revision must be a positive signed 64-bit integer"
        )
    return value


@dataclass(frozen=True, slots=True)
class ProjectModuleRegistration:
    module_id: str
    module_contract_version: str
    owner_id: str
    artifact_ref: str
    content_sha256: str
    materiality: str

    def __post_init__(self) -> None:
        if type(self.module_id) is not str or _ID_PATTERN.fullmatch(self.module_id) is None:
            raise ProjectContractError("module_id must be a stable identifier")
        if (
            type(self.module_contract_version) is not str
            or _SEMVER_PATTERN.fullmatch(self.module_contract_version) is None
        ):
            raise ProjectContractError("module_contract_version must be exact semver")
        if type(self.owner_id) is not str or _ID_PATTERN.fullmatch(self.owner_id) is None:
            raise ProjectContractError("owner_id must be a stable identifier")
        _safe_artifact_ref(self.artifact_ref, "artifact_ref")
        _digest(self.content_sha256, "content_sha256")
        if type(self.materiality) is not str or self.materiality not in {
            "material", "derived"
        }:
            raise ProjectContractError("materiality must be material or derived")

    @classmethod
    def from_mapping(cls, payload: Mapping[str, Any]) -> "ProjectModuleRegistration":
        if not isinstance(payload, Mapping):
            raise ProjectContractError("module registration must be an object")
        expected_fields = {field.name for field in fields(cls)}
        if set(payload) != expected_fields:
            raise ProjectContractError(
                "module registration fields must be exactly: "
                + ", ".join(sorted(expected_fields))
            )
        return cls(
            module_id=payload["module_id"],
            module_contract_version=payload["module_contract_version"],
            owner_id=payload["owner_id"],
            artifact_ref=_safe_artifact_ref(payload["artifact_ref"], "artifact_ref"),
            content_sha256=_digest(payload["content_sha256"], "content_sha256"),
            materiality=payload["materiality"],
        )


@dataclass(frozen=True, slots=True)
class ProjectEnvelope:
    project_id: str
    project_revision: int
    previous_project_digest: str | None
    artifact_root: str
    modules: tuple[ProjectModuleRegistration, ...]
    created_at: str
    updated_at: str

    def __post_init__(self) -> None:
        if type(self.project_id) is not str or _ID_PATTERN.fullmatch(self.project_id) is None:
            raise ProjectContractError("project_id must be a stable identifier")
        _project_revision(self.project_revision)
        if self.project_revision == 1 and self.previous_project_digest is not None:
            raise ProjectContractError("project revision 1 must not have a parent")
        if self.project_revision > 1 and self.previous_project_digest is None:
            raise ProjectContractError("project revision >1 requires a parent")
        if self.previous_project_digest is not None:
            _digest(self.previous_project_digest, "previous_project_digest")
        _safe_artifact_ref(self.artifact_root, "artifact_root")
        if type(self.modules) is not tuple or not all(
            isinstance(item, ProjectModuleRegistration) for item in self.modules
        ):
            raise ProjectContractError(
                "modules must be a tuple of ProjectModuleRegistration"
            )
        module_ids = tuple(item.module_id for item in self.modules)
        if not 1 <= len(module_ids) <= 64:
            raise ProjectContractError("project must contain between 1 and 64 modules")
        if module_ids != tuple(sorted(module_ids)) or len(module_ids) != len(
            set(module_ids)
        ):
            raise ProjectContractError("project modules must be sorted and unique")
        try:
            require_casefold_unique_refs(
                (self.artifact_root, *(item.artifact_ref for item in self.modules))
            )
        except ArtifactRefError as exc:
            raise ProjectContractError(str(exc)) from exc
        _timestamp(self.created_at, "created_at")
        _timestamp(self.updated_at, "updated_at")

    @classmethod
    def from_mapping(
        cls,
        payload: Mapping[str, Any],
        *,
        supported_material_modules: Mapping[str, tuple[str, ...]],
        required_module_ids: tuple[str, ...] = (),
    ) -> "ProjectEnvelope":
        errors = project_contract_errors(
            payload,
            supported_material_modules=supported_material_modules,
            required_module_ids=required_module_ids,
        )
        if errors:
            raise ProjectContractError("; ".join(errors))
        previous = payload["previous_project_digest"]
        return cls(
            project_id=payload["project_id"],
            project_revision=payload["project_revision"],
            previous_project_digest=previous,
            artifact_root=payload["artifact_root"],
            modules=tuple(
                ProjectModuleRegistration.from_mapping(item)
                for item in payload["modules"]
            ),
            created_at=payload["created_at"],
            updated_at=payload["updated_at"],
        )


def project_contract_errors(
    payload: Mapping[str, Any],
    *,
    supported_material_modules: Mapping[str, tuple[str, ...]],
    required_module_ids: tuple[str, ...] = (),
) -> tuple[str, ...]:
    """Return deterministic schema and fail-closed material-module errors."""

    if not isinstance(payload, Mapping):
        return ("$: payload must be an object",)
    try:
        canonical_json_bytes(dict(payload))
    except (CanonicalJsonError, TypeError, ValueError) as exc:
        return (f"$: not Screph Canonical JSON V1: {exc}",)
    errors = list(contract_schema_errors(CANONICAL_PROJECT_SCHEMA_RESOURCE, payload))
    if errors:
        return tuple(errors)

    if payload.get("canonical_profile") != CANONICAL_JSON_PROFILE:
        errors.append("$.canonical_profile: unsupported canonical byte profile")

    try:
        revision = _project_revision(payload["project_revision"])
    except ProjectContractError as exc:
        return (f"$.project_revision: {exc}",)
    previous = payload["previous_project_digest"]
    if revision == 1 and previous is not None:
        errors.append("$.previous_project_digest: revision 1 must not have a parent")
    if revision > 1 and previous is None:
        errors.append("$.previous_project_digest: revision >1 requires a parent digest")

    try:
        _safe_artifact_ref(payload["artifact_root"], "artifact_root")
    except ProjectContractError as exc:
        errors.append(f"$.artifact_root: {exc}")

    modules = tuple(payload["modules"])
    module_ids = tuple(str(item["module_id"]) for item in modules)
    if len(module_ids) != len(set(module_ids)):
        errors.append("$.modules: module_id values must be unique")
    if module_ids != tuple(sorted(module_ids)):
        errors.append("$.modules: registrations must be sorted by module_id")
    try:
        require_casefold_unique_refs(
            (
                payload["artifact_root"],
                *(module["artifact_ref"] for module in modules),
            )
        )
    except ArtifactRefError as exc:
        errors.append(f"$.modules: {exc}")

    supported = {
        str(module_id): tuple(str(version) for version in versions)
        for module_id, versions in supported_material_modules.items()
    }
    for index, module in enumerate(modules):
        try:
            registration = ProjectModuleRegistration.from_mapping(module)
        except ProjectContractError as exc:
            errors.append(f"$.modules[{index}]: {exc}")
            continue
        if registration.materiality != "material":
            continue
        versions = supported.get(registration.module_id)
        if versions is None:
            errors.append(
                f"$.modules[{index}]: unknown material module "
                f"{registration.module_id!r}"
            )
        elif registration.module_contract_version not in versions:
            errors.append(
                f"$.modules[{index}]: unsupported material module version "
                f"{registration.module_id}@{registration.module_contract_version}"
            )

    missing = sorted(set(required_module_ids).difference(module_ids))
    if missing:
        errors.append("$.modules: missing required modules: " + ", ".join(missing))
    return tuple(errors)


__all__ = [
    "CANONICAL_PROJECT_JSON_ROLE",
    "CANONICAL_PROJECT_SCHEMA_RESOURCE",
    "CANONICAL_PROJECT_SCHEMA_URI",
    "CANONICAL_PROJECT_SCHEMA_VERSION",
    "ProjectContractError",
    "ProjectEnvelope",
    "ProjectModuleRegistration",
    "project_contract_errors",
]
