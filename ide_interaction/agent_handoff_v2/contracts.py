"""Strict transport-neutral DTOs for agent handoff v2."""

from __future__ import annotations

import json
import re
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Mapping

from .capabilities import normalize_capabilities
from .errors import InvalidContractError, SchemaVersionUnsupportedError
from .project_file_policy import all_project_file_policy

AGENT_HANDOFF_SCHEMA_VERSION = "2.0.0"
TASK_SCHEMA_VERSION = "3.0.0"
SELECTION_CONTEXT_SCHEMA_VERSION = "3.0.0"
GENERATION_SCHEMA_URI = (
    "https://screph.local/schemas/screph-agent-generation-2.0.0.schema.json"
)
INDEX_SCHEMA_URI = "https://screph.local/schemas/screph-agent-index-2.1.0.schema.json"
TASK_SCHEMA_URI = "https://screph.local/schemas/screph-agent-task-3.0.0.schema.json"
TRANSPORT_SCHEMA_VERSION = "2.1.0"
TRANSPORT_SCHEMA_URI = (
    "https://screph.local/schemas/screph-agent-transport-2.1.0.schema.json"
)
SELECTION_CONTEXT_SCHEMA_URI = (
    "https://screph.local/schemas/screph-agent-selection-context-3.0.0.schema.json"
)
POINTER_SCHEMA_URI = (
    "https://screph.local/schemas/screph-agent-current-2.0.0.schema.json"
)

_DIGEST_RE = re.compile(r"^sha256:[0-9a-f]{64}$")
_OPAQUE_ID_RE = re.compile(r"^[0-9A-HJKMNP-TV-Z]{26}$")
_RESOURCE_ID_RE = re.compile(r"^res_[0-9a-f]{24}$")
_OBJECT_REF_RE = re.compile(r"^objects/sha256/[0-9a-f]{2}/[0-9a-f]{64}\.[A-Za-z0-9]+$")
_MANIFEST_REF_RE = re.compile(r"^generations/[0-9A-HJKMNP-TV-Z]{26}/manifest\.json$")
MAX_SELECTION_CONTEXT_BYTES = 64 * 1024
MAX_SELECTION_DESCRIPTION_BYTES = 16 * 1024
MAX_SELECTION_CHILDREN = 256
MAX_SELECTION_VISUAL_REASON_BYTES = 2048
_MAX_SELECTION_COORDINATE = 2**31 - 1


def _strict_object(
    value: Any,
    *,
    name: str,
    required: set[str],
    optional: set[str] = frozenset(),
) -> dict[str, Any]:
    if not isinstance(value, Mapping):
        raise InvalidContractError(f"{name} must be an object")
    payload = dict(value)
    missing = required - payload.keys()
    unknown = payload.keys() - required - optional
    if missing:
        raise InvalidContractError(
            f"{name} is missing fields: {', '.join(sorted(missing))}"
        )
    if unknown:
        raise InvalidContractError(
            f"{name} contains unknown fields: {', '.join(sorted(unknown))}"
        )
    return payload


def _require_schema(
    payload: Mapping[str, Any],
    *,
    schema: str,
    role: str,
    version: str = AGENT_HANDOFF_SCHEMA_VERSION,
) -> None:
    if payload.get("$schema") != schema or payload.get("json_role") != role:
        raise InvalidContractError(f"invalid {role} schema identity")
    if payload.get("schema_version") != version:
        raise SchemaVersionUnsupportedError(
            f"{role} requires schema_version {version}"
        )


def _require_digest(value: Any, *, name: str) -> str:
    normalized = str(value or "").strip().lower()
    if not _DIGEST_RE.fullmatch(normalized):
        raise InvalidContractError(f"{name} must be sha256:<64 lowercase hex>")
    return normalized


def _require_opaque_id(value: Any, *, name: str) -> str:
    normalized = str(value or "").strip().upper()
    if not _OPAQUE_ID_RE.fullmatch(normalized):
        raise InvalidContractError(f"{name} must be an opaque ULID")
    return normalized


def _require_uuid(value: Any, *, name: str) -> str:
    try:
        return str(uuid.UUID(str(value or "").strip()))
    except (ValueError, AttributeError) as exc:
        raise InvalidContractError(f"{name} must be a UUID") from exc


def _require_resource_id(value: Any, *, name: str) -> str:
    normalized = str(value or "").strip()
    if not _RESOURCE_ID_RE.fullmatch(normalized):
        raise InvalidContractError(f"{name} must be a resource ID")
    return normalized


def _bounded_utf8_string(
    value: Any,
    *,
    name: str,
    maximum_bytes: int,
    required: bool = False,
) -> str:
    if not isinstance(value, str):
        raise InvalidContractError(f"{name} must be a string")
    if required and not value:
        raise InvalidContractError(f"{name} must not be empty")
    size = len(value.encode("utf-8"))
    if size > maximum_bytes:
        raise InvalidContractError(f"{name} exceeds {maximum_bytes} UTF-8 bytes")
    return value


def _reject_removed_fields(value: Any, *, path: str = "") -> None:
    removed = {"voice_annotation_text", "main_annotation", "legacy_runs"}
    if isinstance(value, Mapping):
        for key, child in value.items():
            location = f"{path}.{key}" if path else str(key)
            if key in removed:
                raise InvalidContractError(
                    f"removed field is not accepted by v2: {location}"
                )
            _reject_removed_fields(child, path=location)
    elif isinstance(value, list):
        for index, child in enumerate(value):
            _reject_removed_fields(child, path=f"{path}[{index}]")


@dataclass(frozen=True)
class ResourceDescriptor:
    resource_id: str
    kind: str
    media_type: str
    semantic_role: str
    source_ref: dict[str, str]
    object_ref: str
    sha256_bytes: str
    size_bytes: int
    necessity: str
    availability: str
    representation: str
    original_name: str = ""
    project_ref: str = ""

    def to_dict(self) -> dict[str, Any]:
        result: dict[str, Any] = {
            "resource_id": self.resource_id,
            "kind": self.kind,
            "media_type": self.media_type,
            "semantic_role": self.semantic_role,
            "source_ref": dict(self.source_ref),
            "object_ref": self.object_ref,
            "sha256_bytes": self.sha256_bytes,
            "size_bytes": self.size_bytes,
            "necessity": self.necessity,
            "availability": self.availability,
            "representation": self.representation,
        }
        if self.original_name:
            result["original_name"] = self.original_name
        if self.project_ref:
            result["project_ref"] = self.project_ref
        return result

    @classmethod
    def from_dict(cls, value: Any) -> "ResourceDescriptor":
        payload = _strict_object(
            value,
            name="resource",
            required={
                "resource_id",
                "kind",
                "media_type",
                "semantic_role",
                "source_ref",
                "object_ref",
                "sha256_bytes",
                "size_bytes",
                "necessity",
                "availability",
                "representation",
            },
            optional={"original_name", "project_ref"},
        )
        source_ref = _strict_object(
            payload["source_ref"],
            name="resource.source_ref",
            required={"entity_kind", "entity_id"},
        )
        size = payload["size_bytes"]
        if not isinstance(size, int) or isinstance(size, bool) or size < 0:
            raise InvalidContractError("resource.size_bytes must be non-negative")
        if payload["necessity"] not in {"required", "optional"}:
            raise InvalidContractError("invalid resource necessity")
        if payload["availability"] not in {"startup", "on_demand"}:
            raise InvalidContractError("invalid resource availability")
        if payload["representation"] not in {
            "inline",
            "reference",
            "never_inline",
        }:
            raise InvalidContractError("invalid resource representation")
        object_ref = str(payload["object_ref"] or "").strip()
        if not _OBJECT_REF_RE.fullmatch(object_ref):
            raise InvalidContractError(
                "resource.object_ref must be a content-addressed portable ref"
            )
        kind = str(payload["kind"] or "").strip()
        media_type = str(payload["media_type"] or "").strip().lower()
        semantic_role = str(payload["semantic_role"] or "").strip()
        entity_kind = str(source_ref["entity_kind"] or "").strip()
        if kind not in {"image", "document", "binary"}:
            raise InvalidContractError("invalid resource kind")
        if not media_type or not semantic_role or not entity_kind:
            raise InvalidContractError(
                "resource media_type, semantic_role and entity_kind are required"
            )
        project_ref = payload.get("project_ref", "")
        if (not isinstance(project_ref, str) or "\\" in project_ref or ":" in project_ref
                or Path(project_ref).is_absolute() or ".." in Path(project_ref).parts):
            raise InvalidContractError("resource project_ref must be canonical-relative")
        return cls(
            resource_id=_require_resource_id(
                payload["resource_id"],
                name="resource.resource_id",
            ),
            kind=kind,
            media_type=media_type,
            semantic_role=semantic_role,
            source_ref={
                "entity_kind": entity_kind,
                "entity_id": str(source_ref["entity_id"] or "").strip(),
            },
            object_ref=object_ref,
            sha256_bytes=_require_digest(
                payload["sha256_bytes"],
                name="resource.sha256_bytes",
            ),
            size_bytes=size,
            necessity=str(payload["necessity"]),
            availability=str(payload["availability"]),
            representation=str(payload["representation"]),
            original_name=str(payload.get("original_name") or "").strip(),
            project_ref=project_ref,
        )


@dataclass(frozen=True)
class GenerationManifest:
    generation_id: str
    project_id: str
    created_at: str
    producer: dict[str, str]
    canonical: dict[str, str]
    agent_index: dict[str, str]
    resources: tuple[ResourceDescriptor, ...]
    validation: dict[str, str]
    project_files: dict[str, Any] = field(default_factory=lambda: {"policy": all_project_file_policy(), "roots": [], "refs": {}})

    def to_dict(self) -> dict[str, Any]:
        return {
            "$schema": GENERATION_SCHEMA_URI,
            "json_role": "agent_generation",
            "schema_version": AGENT_HANDOFF_SCHEMA_VERSION,
            "generation_id": self.generation_id,
            "project_id": self.project_id,
            "created_at": self.created_at,
            "producer": dict(self.producer),
            "canonical": dict(self.canonical),
            "agent_index": dict(self.agent_index),
            "resources": [item.to_dict() for item in self.resources],
            "validation": dict(self.validation),
            "project_files": self.project_files,
        }

    @classmethod
    def from_dict(cls, value: Any) -> "GenerationManifest":
        payload = _strict_object(
            value,
            name="generation",
            required={
                "$schema",
                "json_role",
                "schema_version",
                "generation_id",
                "project_id",
                "created_at",
                "producer",
                "canonical",
                "agent_index",
                "resources",
                "validation",
                "project_files",
            },
        )
        _require_schema(
            payload,
            schema=GENERATION_SCHEMA_URI,
            role="agent_generation",
        )
        _reject_removed_fields(payload)
        producer = _strict_object(
            payload["producer"],
            name="generation.producer",
            required={"name", "version"},
        )
        canonical = _strict_object(
            payload["canonical"],
            name="generation.canonical",
            required={"ref", "sha256_bytes", "schema_version"},
        )
        index = _strict_object(
            payload["agent_index"],
            name="generation.agent_index",
            required={"ref", "sha256_bytes"},
        )
        validation = _strict_object(
            payload["validation"],
            name="generation.validation",
            required={"schema", "artifact_integrity", "path_containment"},
        )
        resources_raw = payload["resources"]
        if not isinstance(resources_raw, list):
            raise InvalidContractError("generation.resources must be an array")
        resources = tuple(ResourceDescriptor.from_dict(item) for item in resources_raw)
        from .project_files import validate_project_files
        project_files = validate_project_files(payload["project_files"])
        if set(project_files["refs"]) - {"canonical", *(item.resource_id for item in resources)}:
            raise InvalidContractError("original project reference has no resource descriptor")
        ids = [item.resource_id for item in resources]
        if ids != sorted(ids) or len(ids) != len(set(ids)):
            raise InvalidContractError(
                "generation.resources must be uniquely sorted by resource_id"
            )
        for name, document in (("canonical", canonical), ("agent_index", index)):
            ref = str(document["ref"] or "").strip()
            if not ref or "\\" in ref or ref.startswith("/") or ".." in ref.split("/"):
                raise InvalidContractError(f"invalid generation.{name}.ref")
            _require_digest(
                document["sha256_bytes"],
                name=f"generation.{name}.sha256_bytes",
            )
        if canonical["ref"] != "documents/canonical.json":
            raise InvalidContractError("generation canonical ref is not exact")
        if index["ref"] != "documents/agent_index.json":
            raise InvalidContractError("generation agent index ref is not exact")
        if not str(canonical["schema_version"] or "").strip():
            raise InvalidContractError(
                "generation canonical schema_version is required"
            )
        if (
            not str(producer["name"] or "").strip()
            or not str(producer["version"] or "").strip()
        ):
            raise InvalidContractError("generation producer identity is required")
        if any(value != "passed" for value in validation.values()):
            raise InvalidContractError(
                "generation validation markers must all be passed"
            )
        return cls(
            generation_id=_require_opaque_id(
                payload["generation_id"],
                name="generation_id",
            ),
            project_id=_require_uuid(payload["project_id"], name="project_id"),
            created_at=str(payload["created_at"] or "").strip(),
            producer={
                "name": str(producer["name"]),
                "version": str(producer["version"]),
            },
            canonical={key: str(value) for key, value in canonical.items()},
            agent_index={key: str(value) for key, value in index.items()},
            resources=resources,
            validation={key: str(value) for key, value in validation.items()},
            project_files=project_files,
        )


@dataclass(frozen=True)
class GenerationPointer:
    project_id: str
    generation_id: str
    manifest_ref: str
    manifest_sha256_bytes: str
    canonical_sha256_bytes: str
    published_at: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "$schema": POINTER_SCHEMA_URI,
            "json_role": "agent_generation_pointer",
            "schema_version": AGENT_HANDOFF_SCHEMA_VERSION,
            "project_id": self.project_id,
            "generation_id": self.generation_id,
            "manifest_ref": self.manifest_ref,
            "manifest_sha256_bytes": self.manifest_sha256_bytes,
            "canonical_sha256_bytes": self.canonical_sha256_bytes,
            "published_at": self.published_at,
        }

    @classmethod
    def from_dict(cls, value: Any) -> "GenerationPointer":
        payload = _strict_object(
            value,
            name="generation pointer",
            required={
                "$schema",
                "json_role",
                "schema_version",
                "project_id",
                "generation_id",
                "manifest_ref",
                "manifest_sha256_bytes",
                "canonical_sha256_bytes",
                "published_at",
            },
        )
        _require_schema(
            payload,
            schema=POINTER_SCHEMA_URI,
            role="agent_generation_pointer",
        )
        manifest_ref = str(payload["manifest_ref"] or "").strip()
        if not _MANIFEST_REF_RE.fullmatch(manifest_ref):
            raise InvalidContractError("invalid pointer manifest_ref")
        return cls(
            project_id=_require_uuid(payload["project_id"], name="project_id"),
            generation_id=_require_opaque_id(
                payload["generation_id"],
                name="generation_id",
            ),
            manifest_ref=manifest_ref,
            manifest_sha256_bytes=_require_digest(
                payload["manifest_sha256_bytes"],
                name="manifest_sha256_bytes",
            ),
            canonical_sha256_bytes=_require_digest(
                payload["canonical_sha256_bytes"],
                name="canonical_sha256_bytes",
            ),
            published_at=str(payload["published_at"] or "").strip(),
        )


@dataclass(frozen=True)
class SelectionContext:
    selection_id: str
    project_id: str
    project_epoch: int
    base_generation: dict[str, str]
    coordinate_contract: dict[str, str]
    element: dict[str, Any]
    visual_evidence: dict[str, Any]
    created_at: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "$schema": SELECTION_CONTEXT_SCHEMA_URI,
            "json_role": "agent_selection_context",
            "schema_version": SELECTION_CONTEXT_SCHEMA_VERSION,
            "selection_id": self.selection_id,
            "project_id": self.project_id,
            "project_epoch": self.project_epoch,
            "base_generation": dict(self.base_generation),
            "staged_not_canonical": True,
            "coordinate_contract": dict(self.coordinate_contract),
            "element": {
                **self.element,
                "geometry": dict(self.element["geometry"]),
                "children_ids": list(self.element["children_ids"]),
            },
            "visual_evidence": dict(self.visual_evidence),
            "created_at": self.created_at,
        }

    @classmethod
    def from_dict(cls, value: Any) -> "SelectionContext":
        payload = _strict_object(
            value,
            name="selection context",
            required={
                "$schema",
                "json_role",
                "schema_version",
                "selection_id",
                "project_id",
                "project_epoch",
                "base_generation",
                "staged_not_canonical",
                "coordinate_contract",
                "element",
                "visual_evidence",
                "created_at",
            },
        )
        _require_schema(
            payload,
            schema=SELECTION_CONTEXT_SCHEMA_URI,
            role="agent_selection_context",
            version=SELECTION_CONTEXT_SCHEMA_VERSION,
        )
        serialized_size = len(
            json.dumps(
                payload,
                ensure_ascii=False,
                sort_keys=True,
                separators=(",", ":"),
            ).encode("utf-8")
        )
        if serialized_size > MAX_SELECTION_CONTEXT_BYTES:
            raise InvalidContractError("selection context exceeds the total byte limit")
        if payload["staged_not_canonical"] is not True:
            raise InvalidContractError("selection context must be staged_not_canonical")
        project_epoch = payload["project_epoch"]
        if (
            type(project_epoch) is not int
            or project_epoch < 0
            or project_epoch > _MAX_SELECTION_COORDINATE
        ):
            raise InvalidContractError(
                "selection context project_epoch must be non-negative"
            )
        base = _strict_object(
            payload["base_generation"],
            name="selection context base_generation",
            required={"generation_id", "manifest_sha256_bytes"},
        )
        coordinate = _strict_object(
            payload["coordinate_contract"],
            name="selection context coordinate_contract",
            required={"space", "units", "origin"},
        )
        normalized_coordinate = {
            key: _bounded_utf8_string(
                coordinate[key],
                name=f"selection coordinate {key}",
                maximum_bytes=64,
                required=True,
            )
            for key in ("space", "units", "origin")
        }
        element = _strict_object(
            payload["element"],
            name="selection context element",
            required={
                "id",
                "uuid",
                "name",
                "element_type",
                "description_human",
                "geometry",
                "parent_id",
                "children_ids",
            },
        )
        from .selection_shape import validate_selection_geometry, validate_selection_pixels
        geometry = validate_selection_geometry(element["geometry"], normalized_coordinate)
        if not isinstance(element["children_ids"], list) or any(
            not isinstance(item, str) for item in element["children_ids"]
        ):
            raise InvalidContractError("selection context children_ids must be strings")
        if len(element["children_ids"]) > MAX_SELECTION_CHILDREN or len(
            element["children_ids"]
        ) != len(set(element["children_ids"])):
            raise InvalidContractError(
                "selection context children_ids must be bounded and unique"
            )
        normalized_children = [
            _bounded_utf8_string(
                item,
                name="selection child id",
                maximum_bytes=256,
                required=True,
            )
            for item in element["children_ids"]
        ]
        normalized_element_strings = {
            "id": _bounded_utf8_string(
                element["id"],
                name="selection element id",
                maximum_bytes=256,
                required=True,
            ),
            "uuid": _bounded_utf8_string(
                element["uuid"],
                name="selection element uuid",
                maximum_bytes=128,
            ),
            "name": _bounded_utf8_string(
                element["name"],
                name="selection element name",
                maximum_bytes=512,
            ),
            "element_type": _bounded_utf8_string(
                element["element_type"],
                name="selection element type",
                maximum_bytes=128,
            ),
            "description_human": _bounded_utf8_string(
                element["description_human"],
                name="selection description_human",
                maximum_bytes=MAX_SELECTION_DESCRIPTION_BYTES,
            ),
            "parent_id": _bounded_utf8_string(
                element["parent_id"],
                name="selection parent id",
                maximum_bytes=256,
            ),
        }
        visual = _strict_object(
            payload["visual_evidence"],
            name="selection context visual_evidence",
            required={
                "policy",
                "availability",
                "resource_id",
                "sha256_bytes",
                "size_bytes",
                "reason", "source", "roi_window_px", "mask_encoding",
            },
        )
        validate_selection_pixels(visual)
        if visual["policy"] != "inspect_when_needed":
            raise InvalidContractError(
                "selection visual evidence policy is unsupported"
            )
        if not isinstance(visual["availability"], str):
            raise InvalidContractError(
                "selection visual evidence availability must be a string"
            )
        availability = visual["availability"]
        if availability not in {"attached", "not_available"}:
            raise InvalidContractError(
                "selection visual evidence availability is invalid"
            )
        if availability == "attached":
            _require_resource_id(
                visual["resource_id"],
                name="selection visual resource_id",
            )
            _require_digest(
                visual["sha256_bytes"],
                name="selection visual sha256_bytes",
            )
            if (
                type(visual["size_bytes"]) is not int
                or visual["size_bytes"] < 0
                or visual["size_bytes"] > 8 * 1024 * 1024
            ):
                raise InvalidContractError("selection visual size_bytes is invalid")
        elif any(
            visual[key] is not None
            for key in ("resource_id", "sha256_bytes", "size_bytes")
        ):
            raise InvalidContractError(
                "unavailable selection visual evidence has resource metadata"
            )
        visual_reason = _bounded_utf8_string(
            visual["reason"],
            name="selection visual evidence reason",
            maximum_bytes=MAX_SELECTION_VISUAL_REASON_BYTES,
        )
        created_at = _bounded_utf8_string(
            payload["created_at"],
            name="selection created_at",
            maximum_bytes=64,
            required=True,
        )
        normalized = cls(
            selection_id=_require_opaque_id(
                payload["selection_id"],
                name="selection_id",
            ),
            project_id=_require_uuid(
                payload["project_id"],
                name="selection context project_id",
            ),
            project_epoch=project_epoch,
            base_generation={
                "generation_id": _require_opaque_id(
                    base["generation_id"],
                    name="selection base generation_id",
                ),
                "manifest_sha256_bytes": _require_digest(
                    base["manifest_sha256_bytes"],
                    name="selection base manifest_sha256_bytes",
                ),
            },
            coordinate_contract=normalized_coordinate,
            element={
                **normalized_element_strings,
                "geometry": geometry,
                "children_ids": normalized_children,
            },
            visual_evidence={**visual, "reason": visual_reason},
            created_at=created_at,
        )
        return normalized


@dataclass(frozen=True)
class AgentTask:
    task_id: str
    project_id: str
    generation_id: str
    manifest_sha256_bytes: str
    objective: str
    target: dict[str, Any]
    write_policy: dict[str, Any]
    verification: tuple[dict[str, Any], ...]
    capabilities: dict[str, tuple[str, ...]]
    task_context: dict[str, Any] | None
    live_editor_context: dict[str, Any] | None
    created_at: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "$schema": TASK_SCHEMA_URI,
            "json_role": "agent_task",
            "schema_version": TASK_SCHEMA_VERSION,
            "task_id": self.task_id,
            "project_id": self.project_id,
            "generation_id": self.generation_id,
            "manifest_sha256_bytes": self.manifest_sha256_bytes,
            "objective": self.objective,
            "target": dict(self.target),
            "write_policy": {
                key: list(value) if isinstance(value, tuple) else value
                for key, value in self.write_policy.items()
            },
            "verification": [dict(item) for item in self.verification],
            "capabilities": {
                key: list(value) for key, value in self.capabilities.items()
            },
            "task_context": (
                dict(self.task_context) if self.task_context is not None else None
            ),
            "live_editor_context": (
                dict(self.live_editor_context)
                if self.live_editor_context is not None
                else None
            ),
            "created_at": self.created_at,
        }

    @classmethod
    def from_dict(cls, value: Any) -> "AgentTask":
        payload = _strict_object(
            value,
            name="agent task",
            required={
                "$schema",
                "json_role",
                "schema_version",
                "task_id",
                "project_id",
                "generation_id",
                "manifest_sha256_bytes",
                "objective",
                "target",
                "write_policy",
                "verification",
                "capabilities",
                "task_context",
                "live_editor_context",
                "created_at",
            },
        )
        _require_schema(payload, schema=TASK_SCHEMA_URI, role="agent_task", version=TASK_SCHEMA_VERSION)
        _reject_removed_fields(payload)
        target = _strict_object(
            payload["target"],
            name="task.target",
            required={
                "target_id",
                "primary_file",
                "language",
                "guide_resource_ids",
            },
        )
        if not isinstance(target["guide_resource_ids"], list):
            raise InvalidContractError("target.guide_resource_ids must be an array")
        target_id = str(target["target_id"] or "").strip()
        language = str(target["language"] or "").strip()
        if not target_id or not language:
            raise InvalidContractError(
                "task.target target_id and language must be non-empty"
            )
        guide_resource_ids = [
            _require_resource_id(item, name="task.target.guide_resource_id")
            for item in target["guide_resource_ids"]
        ]
        if len(guide_resource_ids) != len(set(guide_resource_ids)):
            raise InvalidContractError("task.target.guide_resource_ids must be unique")
        raw_primary_file = str(target["primary_file"] or "").strip()
        if "\\" in raw_primary_file:
            raise InvalidContractError(
                "task.target.primary_file must use portable separators"
            )
        primary_file = raw_primary_file
        if (
            not primary_file
            or primary_file.startswith("/")
            or ":" in primary_file.split("/", 1)[0]
            or ".." in primary_file.split("/")
        ):
            raise InvalidContractError(
                "task.target.primary_file must be workspace-relative"
            )
        write_policy = _strict_object(
            payload["write_policy"],
            name="task.write_policy",
            required={"roots", "allow", "deny", "enforcement_required"},
            optional={"project_files", "read_files"},
        )
        if "project_files" in write_policy:
            originals = write_policy["project_files"]
            if (not isinstance(originals, list)
                    or any(not isinstance(path, str) or not Path(path).is_absolute() for path in originals)
                    or len(originals) != len(set(originals))):
                raise InvalidContractError("write_policy.project_files must be unique absolute owner paths")
        if "read_files" in write_policy:
            originals = write_policy["read_files"]
            if (not isinstance(originals, list)
                    or any(not isinstance(path, str) or not Path(path).is_absolute() for path in originals)
                    or len(originals) != len(set(originals))):
                raise InvalidContractError("write_policy.read_files must be unique absolute owner paths")
        for key in ("roots", "allow", "deny"):
            if (
                not isinstance(write_policy[key], list)
                or any(
                    not isinstance(item, str) or not item for item in write_policy[key]
                )
                or len(write_policy[key]) != len(set(write_policy[key]))
            ):
                raise InvalidContractError(
                    f"write_policy.{key} must be unique non-empty strings"
                )
        if write_policy["roots"] != ["workspace://"]:
            raise InvalidContractError(
                "write_policy.roots must be exactly workspace://"
            )
        if write_policy["enforcement_required"] not in {
            "adapter_or_sandbox",
            "manual_observation",
        }:
            raise InvalidContractError("invalid write policy enforcement")
        verification_raw = payload["verification"]
        if not isinstance(verification_raw, list):
            raise InvalidContractError("task.verification must be an array")
        verification: list[dict[str, Any]] = []
        for item in verification_raw:
            if not isinstance(item, Mapping):
                raise InvalidContractError("verification must be an object")
            if item.get("kind") == "command":
                command = _strict_object(
                    item,
                    name="verification command",
                    required={
                        "kind",
                        "purpose",
                        "argv",
                        "cwd",
                        "timeout_seconds",
                        "required",
                    },
                )
                if (
                    command["purpose"] != "python_syntax_compile"
                    or command["cwd"] != "workspace://"
                    or not isinstance(command["argv"], list)
                    or len(command["argv"]) != 7
                    or any(
                        not isinstance(part, str) or not part
                        for part in command["argv"]
                    )
                    or command["argv"][1:5] != ["-I", "-S", "-B", "-c"]
                    or not isinstance(command["required"], bool)
                    or not isinstance(command["timeout_seconds"], int)
                    or not 1 <= command["timeout_seconds"] <= 300
                ):
                    raise InvalidContractError("invalid verification command")
                verification.append(command)
                continue
            unavailable = _strict_object(
                item,
                name="unavailable verification",
                required={"kind", "code", "reason", "required"},
            )
            if (
                unavailable["kind"] != "unavailable"
                or unavailable["code"] != "verification_unavailable"
                or not isinstance(unavailable["reason"], str)
                or not unavailable["reason"]
                or len(unavailable["reason"].encode("utf-8")) > 2048
                or unavailable["required"] is not False
            ):
                raise InvalidContractError("invalid unavailable verification")
            verification.append(unavailable)
        capabilities = _strict_object(
            payload["capabilities"],
            name="task.capabilities",
            required={"required_to_prepare", "required_to_execute", "desired"},
        )
        normalized_capabilities: dict[str, tuple[str, ...]] = {}
        for key, values in capabilities.items():
            if not isinstance(values, list):
                raise InvalidContractError(f"task.capabilities.{key} must be an array")
            normalized_capabilities[key] = tuple(
                item.value for item in normalize_capabilities(values)
            )
        objective = str(payload["objective"] or "").strip()
        if not objective or len(objective.encode("utf-8")) > 16_384:
            raise InvalidContractError("task objective is empty or too large")
        live_editor_context = payload["live_editor_context"]
        if live_editor_context is not None and not isinstance(
            live_editor_context,
            Mapping,
        ):
            raise InvalidContractError(
                "task.live_editor_context must be object or null"
            )
        task_context = payload["task_context"]
        if task_context is not None:
            task_context = SelectionContext.from_dict(task_context).to_dict()
        project_id = _require_uuid(payload["project_id"], name="project_id")
        generation_id = _require_opaque_id(
            payload["generation_id"],
            name="generation_id",
        )
        manifest_sha256_bytes = _require_digest(
            payload["manifest_sha256_bytes"],
            name="task.manifest_sha256_bytes",
        )
        if task_context is not None and (
            task_context["project_id"] != project_id
            or task_context["base_generation"]["generation_id"] != generation_id
            or task_context["base_generation"]["manifest_sha256_bytes"]
            != manifest_sha256_bytes
        ):
            raise InvalidContractError(
                "task_context identity differs from task generation"
            )
        return cls(
            task_id=_require_opaque_id(payload["task_id"], name="task_id"),
            project_id=project_id,
            generation_id=generation_id,
            manifest_sha256_bytes=manifest_sha256_bytes,
            objective=objective,
            target={
                "target_id": target_id,
                "primary_file": primary_file,
                "language": language,
                "guide_resource_ids": guide_resource_ids,
            },
            write_policy={
                "roots": tuple(write_policy["roots"]),
                "allow": tuple(write_policy["allow"]),
                "deny": tuple(write_policy["deny"]),
                "enforcement_required": str(write_policy["enforcement_required"]),
                **({"project_files": tuple(write_policy["project_files"])} if "project_files" in write_policy else {}),
                **({"read_files": tuple(write_policy["read_files"])} if "read_files" in write_policy else {}),
            },
            verification=tuple(verification),
            capabilities=normalized_capabilities,
            task_context=(dict(task_context) if task_context is not None else None),
            live_editor_context=(
                dict(live_editor_context) if live_editor_context is not None else None
            ),
            created_at=str(payload["created_at"] or "").strip(),
        )


__all__ = [
    "AGENT_HANDOFF_SCHEMA_VERSION",
    "GENERATION_SCHEMA_URI",
    "INDEX_SCHEMA_URI",
    "POINTER_SCHEMA_URI",
    "SELECTION_CONTEXT_SCHEMA_URI",
    "TASK_SCHEMA_URI",
    "TRANSPORT_SCHEMA_URI",
    "TRANSPORT_SCHEMA_VERSION",
    "AgentTask",
    "SelectionContext",
    "GenerationManifest",
    "GenerationPointer",
    "ResourceDescriptor",
]
