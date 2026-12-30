"""Crash-safe immutable snapshot publication for agent handoff v2."""

from __future__ import annotations

import hashlib
import json
import mimetypes
import os
import shutil
import stat
import tempfile
import time
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Callable, Iterable, Mapping

from project_core.paths import project_artifact_dir
from schemas.project_validation import validate_canonical_project_schema

from utils.screph_version import __version__ as SCREPH_VERSION

from ..contracts import (
    INDEX_SCHEMA_URI,
    GenerationManifest,
    GenerationPointer,
    ResourceDescriptor,
)
from ..errors import (
    CanonicalRevisionChangedError,
    InvalidContractError,
    ManifestHashMismatchError,
    ResourceHashMismatchError,
    ResourceMissingError,
    ResourceOutOfRootError,
    SnapshotNotPublishedError,
)
from ..ids import new_opaque_id
from ..cv_resources import CV_DELIVERY_ROLES, CV_INDEX_ROLE, MAX_CV_RESOURCE_BYTES
from ..storage_budget import require_disk_space
from ..project_file_policy import normalize_project_file_policy, all_project_file_policy, project_resource_category
from ..project_files import project_file_contract, add_original_reference, resolve_original_reference

MAX_CANONICAL_BYTES = 32 * 1024 * 1024
MAX_RESOURCE_BYTES = 16 * 1024 * 1024
_REMOVED_FIELDS = {"voice_annotation_text", "main_annotation", "legacy_runs"}
_VISUAL_SUFFIXES = {".png", ".jpg", ".jpeg", ".webp", ".bmp"}
_TEXT_SUFFIXES = {
    ".py",
    ".json",
    ".md",
    ".txt",
    ".yaml",
    ".yml",
    ".toml",
    ".ini",
    ".csv",
}
_ATOMIC_REPLACE_ATTEMPTS = 5


def _utc_now() -> str:
    return datetime.now(UTC).isoformat().replace("+00:00", "Z")


def _digest_bytes(data: bytes) -> str:
    return "sha256:" + hashlib.sha256(data).hexdigest()


def _json_bytes(value: Mapping[str, Any]) -> bytes:
    return (
        json.dumps(
            value,
            ensure_ascii=False,
            indent=2,
            sort_keys=True,
        )
        + "\n"
    ).encode("utf-8")


def _is_reparse_point(path: Path) -> bool:
    try:
        info = path.lstat()
    except OSError:
        return False
    if stat.S_ISLNK(info.st_mode):
        return True
    attributes = int(getattr(info, "st_file_attributes", 0) or 0)
    reparse_flag = int(getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0) or 0)
    return bool(reparse_flag and attributes & reparse_flag)


def _regular_file(path: Path, *, label: str) -> Path:
    candidate = Path(path)
    try:
        if _is_reparse_point(candidate) or not candidate.is_file():
            raise OSError("not a regular non-reparse file")
        return candidate.resolve(strict=True)
    except OSError as exc:
        raise ResourceMissingError(f"{label} is unavailable: {candidate}") from exc


def _ensure_inside(root: Path, candidate: Path, *, label: str) -> Path:
    try:
        resolved_root = root.resolve(strict=True)
        resolved = candidate.resolve(strict=True)
    except OSError as exc:
        raise ResourceMissingError(f"{label} is unavailable") from exc
    if not resolved.is_relative_to(resolved_root):
        raise ResourceOutOfRootError(f"{label} escapes {resolved_root}")
    current = resolved_root
    for component in resolved.relative_to(resolved_root).parts:
        current = current / component
        if _is_reparse_point(current):
            raise ResourceOutOfRootError(
                f"{label} traverses a reparse point: {current}"
            )
    return resolved


def _read_bounded(path: Path, *, limit: int, label: str) -> bytes:
    regular = _regular_file(path, label=label)
    size = regular.stat().st_size
    if size < 0 or size > limit:
        raise InvalidContractError(f"{label} exceeds the byte limit: {size} > {limit}")
    with regular.open("rb") as stream:
        data = stream.read(limit + 1)
    if len(data) != size or len(data) > limit:
        raise CanonicalRevisionChangedError(f"{label} changed while reading")
    return data


def _validate_no_removed_fields(value: Any, *, path: str = "") -> None:
    if isinstance(value, Mapping):
        for key, child in value.items():
            location = f"{path}.{key}" if path else str(key)
            if key in _REMOVED_FIELDS:
                raise InvalidContractError(
                    f"canonical project contains removed field: {location}"
                )
            _validate_no_removed_fields(child, path=location)
    elif isinstance(value, list):
        for index, child in enumerate(value):
            _validate_no_removed_fields(child, path=f"{path}[{index}]")


def _project_id(payload: Mapping[str, Any]) -> str:
    project_info = payload.get("project_info")
    if not isinstance(project_info, Mapping):
        raise InvalidContractError("canonical project has no project_info")
    raw = str(project_info.get("project_id") or "").strip()
    try:
        return str(uuid.UUID(raw))
    except (ValueError, AttributeError) as exc:
        raise InvalidContractError(
            "canonical project project_info.project_id must be a UUID"
        ) from exc


@dataclass(frozen=True)
class CanonicalProjectRevision:
    path: Path
    exact_bytes: bytes
    sha256_bytes: str
    schema_version: str
    project_id: str
    payload: dict[str, Any]

    @classmethod
    def capture(cls, path: Path) -> "CanonicalProjectRevision":
        resolved = _regular_file(Path(path), label="canonical project")
        exact = _read_bounded(
            resolved,
            limit=MAX_CANONICAL_BYTES,
            label="canonical project",
        )
        try:
            payload = json.loads(exact.decode("utf-8"))
        except Exception as exc:
            raise InvalidContractError(
                "canonical project must be one UTF-8 JSON object"
            ) from exc
        if not isinstance(payload, dict):
            raise InvalidContractError("canonical project must be an object")
        if str(payload.get("json_role") or "") != "canonical_project":
            raise InvalidContractError(
                "project handoff accepts only canonical_project documents"
            )
        errors = validate_canonical_project_schema(payload)
        if errors:
            raise InvalidContractError(
                f"canonical project schema validation failed: {errors[0]}"
            )
        _validate_no_removed_fields(payload)
        schema_version = str(payload.get("schema_version") or "").strip()
        if not schema_version:
            raise InvalidContractError("canonical project schema_version is required")
        return cls(
            path=resolved,
            exact_bytes=exact,
            sha256_bytes=_digest_bytes(exact),
            schema_version=schema_version,
            project_id=_project_id(payload),
            payload=payload,
        )

    def assert_unchanged(self) -> None:
        current = _read_bounded(
            self.path,
            limit=MAX_CANONICAL_BYTES,
            label="canonical project",
        )
        if _digest_bytes(current) != self.sha256_bytes:
            raise CanonicalRevisionChangedError(
                "canonical project changed during generation publication"
            )


@dataclass(frozen=True)
class PublishedGeneration:
    root: Path
    generation_dir: Path
    manifest_path: Path
    manifest_sha256_bytes: str
    manifest: GenerationManifest
    pointer_path: Path
    canonical_path: Path
    agent_index_path: Path


def generation_root_for_project(canonical_path: Path) -> Path:
    from screen_selector.selector.persistence.project_location import (
        resolve_project_location,
    )

    location = resolve_project_location(canonical_path)
    canonical = location.canonical_path
    if location.source_root != location.workspace_root:
        return location.workspace_root / ".screph" / "agent_handoff_v2"
    return project_artifact_dir(canonical) / "agent_handoff" / "v2"


def _atomic_write(path: Path, data: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    require_disk_space(path.parent, len(data), stage="Handoff snapshot")
    fd, raw_temp = tempfile.mkstemp(
        prefix=".w-",
        dir=str(path.parent),
    )
    temporary = Path(raw_temp)
    try:
        with os.fdopen(fd, "wb") as stream:
            stream.write(data)
            stream.flush()
            os.fsync(stream.fileno())
        _replace_with_bounded_retry(temporary, path)
    finally:
        temporary.unlink(missing_ok=True)


def _extended_windows_path(path: Path) -> str:
    raw = os.fspath(path.resolve())
    if os.name != "nt" or raw.startswith("\\\\?\\"):
        return raw
    if raw.startswith("\\\\"):
        return "\\\\?\\UNC\\" + raw[2:]
    return "\\\\?\\" + raw


def _replace_with_bounded_retry(source: Path, target: Path) -> None:
    """Tolerate short-lived Windows scanner locks without hiding ACL errors."""

    for attempt in range(_ATOMIC_REPLACE_ATTEMPTS):
        try:
            os.replace(
                _extended_windows_path(source),
                _extended_windows_path(target),
            )
            return
        except PermissionError:
            if attempt + 1 >= _ATOMIC_REPLACE_ATTEMPTS:
                raise
            time.sleep(0.02 * (attempt + 1))


def _copy_object(
    *,
    source: Path,
    root: Path,
    data: bytes,
    digest: str,
) -> str:
    relative = Path(_object_ref(source, digest))
    target = root / relative
    if target.exists():
        existing = _read_bounded(
            target,
            limit=max(MAX_RESOURCE_BYTES, len(data)),
            label="CAS object",
        )
        if _digest_bytes(existing) != digest:
            raise ResourceHashMismatchError(
                f"CAS object hash collision: {relative.as_posix()}"
            )
    else:
        _atomic_write(target, data)
    return relative.as_posix()


def _object_ref(source: Path, digest: str) -> str:
    hex_digest = digest.removeprefix("sha256:")
    suffix = source.suffix.lower()
    if suffix not in _VISUAL_SUFFIXES | _TEXT_SUFFIXES:
        suffix = ".bin"
    return f"objects/sha256/{hex_digest[:2]}/{hex_digest}{suffix}"


def _media_type(path: Path) -> str:
    if path.name.endswith(".image.json"):
        return "application/vnd.screph.image-view+json"
    if path.suffix.lower() == ".py":
        return "text/x-python"
    guessed = mimetypes.guess_type(path.name)[0]
    if guessed:
        return guessed.lower()
    return (
        "application/octet-stream"
        if path.suffix.lower() not in _TEXT_SUFFIXES
        else "text/plain"
    )


def _resource_descriptor(
    *,
    source: Path,
    root: Path,
    semantic_role: str,
    entity_kind: str,
    entity_id: str,
    necessity: str,
    availability: str,
    media_type: str | None = None,
    original_name: str | None = None,
    data: bytes | None = None,
    project_files: dict[str, Any] | None = None,
    project_root: Path | None = None,
) -> ResourceDescriptor:
    limit = MAX_CV_RESOURCE_BYTES if semantic_role in CV_DELIVERY_ROLES else MAX_RESOURCE_BYTES
    if data is None:
        data = _read_bounded(source, limit=limit, label=f"resource {source.name}")
    else:
        data = bytes(data)
        if len(data) > limit:
            raise InvalidContractError("generated resource exceeds the byte limit")
    digest = _digest_bytes(data)
    media_type = media_type or _media_type(source)
    category = project_resource_category(semantic_role, media_type)
    original_source = (project_files is not None and category not in project_files["policy"]["copy_categories"]
                       and source.is_absolute() and source.is_file())
    object_name = Path(original_name) if original_name else source
    if original_source:
        if _digest_bytes(_read_bounded(source, limit=limit, label="original project resource")) != digest:
            raise ResourceHashMismatchError("original project resource changed during preparation")
        object_ref = _object_ref(object_name, digest)
    else:
        object_ref = _copy_object(source=object_name, root=root, data=data, digest=digest)
    media_type = media_type or _media_type(source)
    descriptor = ResourceDescriptor(
        resource_id="res_"
        + hashlib.sha256(
            (digest + "|" + semantic_role + "|" + entity_kind + "|" + entity_id).encode(
                "utf-8"
            )
        ).hexdigest()[:24],
        kind=(
            "image"
            if media_type.startswith("image/")
            else "document"
            if media_type.startswith("text/") or media_type == "application/json"
            else "binary"
        ),
        media_type=media_type,
        semantic_role=semantic_role,
        source_ref={
            "entity_kind": entity_kind,
            "entity_id": entity_id,
        },
        object_ref=object_ref,
        sha256_bytes=digest,
        size_bytes=len(data),
        necessity=necessity,
        availability=availability,
        representation=(
            "never_inline" if media_type.startswith("image/") else "reference"
        ),
        original_name=original_name or source.name,
        project_ref=(source.relative_to(project_root).as_posix()
                     if project_root is not None and source.is_absolute() and source.is_relative_to(project_root) else ""),
    )
    if original_source:
        add_original_reference(project_files, descriptor.resource_id, source)
    return descriptor


def _candidate_ref_values(
    payload: Mapping[str, Any],
) -> Iterable[tuple[str, str, str]]:
    for source in payload.get("source_images") or []:
        if not isinstance(source, Mapping):
            continue
        entity_id = str(source.get("id") or "source_image")
        for key in ("path", "artifact_ref", "ref"):
            raw = str(source.get(key) or "").strip()
            if raw:
                yield raw, "source_visual_evidence", entity_id
                break
    for element in payload.get("gui_elements") or []:
        if not isinstance(element, Mapping):
            continue
        entity_id = str(element.get("id") or "")
        for asset in element.get("assets") or []:
            if not isinstance(asset, Mapping):
                continue
            raw = str(
                asset.get("artifact_ref") or asset.get("ref") or asset.get("path") or ""
            ).strip()
            if raw:
                yield raw, "element_visual_evidence", entity_id
    for feature in payload.get("image_features") or []:
        if not isinstance(feature, Mapping):
            continue
        entity_id = str(feature.get("id") or "")
        for asset in feature.get("assets") or []:
            if not isinstance(asset, Mapping):
                continue
            raw = str(
                asset.get("artifact_ref") or asset.get("ref") or asset.get("path") or ""
            ).strip()
            if raw:
                yield raw, "cv_artifact", entity_id


def _resolve_project_resource(
    revision: CanonicalProjectRevision,
    raw_ref: str,
) -> Path | None:
    candidate = Path(raw_ref)
    if candidate.is_absolute() or candidate.drive or ".." in candidate.parts:
        return None
    root = revision.path.parent.resolve()
    direct = root / candidate
    artifact_root = str(revision.payload.get("artifact_root") or "").strip()
    alternatives = [direct]
    if artifact_root and candidate.parts[:1] != (artifact_root,):
        alternatives.append(root / artifact_root / candidate)
    for item in alternatives:
        try:
            resolved = _ensure_inside(root, item, label="project resource")
        except (ResourceMissingError, ResourceOutOfRootError):
            continue
        if resolved.is_file() and not _is_reparse_point(resolved):
            return resolved
    return None


def _compact_entity(
    value: Mapping[str, Any],
    *,
    kind: str,
) -> dict[str, Any]:
    result: dict[str, Any] = {
        "source_ref": {
            "entity_kind": kind,
            "entity_id": str(value.get("id") or ""),
        },
        "id": str(value.get("id") or ""),
    }
    if kind in {"relation", "markup_group"}:
        if kind == "relation" and value.get("edge_type") == "dataset_model":
            from screen_selector.selector.domain.dataset_relations import project_dataset_model_relation
            value = project_dataset_model_relation(value)
        result["details"] = {
            key: raw for key, raw in value.items() if raw not in (None, "", [], {})
        }
    else:
        membership = {
            key: value[key]
            for key in ("parent_id", "children_ids", "group_id", "members")
            if value.get(key) not in (None, "", [], {})
        }
        if membership:
            result["details"] = membership
    for key in ("name", "label", "element_type", "description_human"):
        raw = value.get(key)
        if raw not in (None, "", [], {}):
            result[key] = raw
    geometry = value.get("geometry")
    if isinstance(geometry, Mapping):
        result["geometry"] = dict(geometry)
    else:
        coords = {
            key: value[key]
            for key in ("x1", "y1", "x2", "y2", "width", "height")
            if key in value
        }
        if coords:
            result["geometry"] = coords
    return result


def _agent_index(
    revision: CanonicalProjectRevision,
    resources: Iterable[ResourceDescriptor],
) -> dict[str, Any]:
    payload = revision.payload
    project_info = payload.get("project_info")
    project_info = dict(project_info) if isinstance(project_info, Mapping) else {}
    save_profile = payload.get("save_profile")
    save_profile = dict(save_profile) if isinstance(save_profile, Mapping) else {}
    entities: dict[str, list[dict[str, Any]]] = {}
    for source_key, kind, target_key in (
        ("gui_elements", "gui_element", "elements"),
        ("image_features", "image_feature", "features"),
        ("markup_groups", "markup_group", "groups"),
        ("edges", "relation", "relations"),
    ):
        values = payload.get(source_key)
        if not isinstance(values, list):
            values = []
        entities[target_key] = [
            _compact_entity(item, kind=kind)
            for item in values
            if isinstance(item, Mapping)
        ]
    return {
        "$schema": INDEX_SCHEMA_URI,
        "json_role": "agent_index",
        "schema_version": "2.1.0",
        "project_id": revision.project_id,
        "canonical_sha256_bytes": revision.sha256_bytes,
        "project": {
            "name": str(project_info.get("name") or revision.path.stem),
            "program_mode": str(
                save_profile.get("target_id")
                or payload.get("program_mode")
                or "generic"
            ),
            "summary": str(
                project_info.get("description")
                or payload.get("description_human")
                or ""
            ),
        },
        "entities": entities,
        "resources": [
            {
                "resource_id": item.resource_id,
                "kind": item.kind,
                "semantic_role": item.semantic_role,
                "source_ref": dict(item.source_ref),
                "availability": item.availability,
                "necessity": item.necessity,
            }
            for item in resources
        ],
        "authoring_hints": {
            "canonical_source": "canonical.json",
            "human_annotation_field": "description_human",
            "visual_evidence_policy": "inspect_when_needed",
        },
        "omissions": {
            "truncated": False,
            "omitted_sections": [
                f"{role}:{entity_id}:{ref}:unavailable_optional_resource"
                for ref, role, entity_id in _candidate_ref_values(payload)
                if _resolve_project_resource(revision, ref) is None
            ],
        },
    }


def _collect_resources(
    revision: CanonicalProjectRevision,
    root: Path,
    guide_paths: Iterable[Path],
    *,
    retained_guides: Iterable[ResourceDescriptor] = (),
    project_files: dict[str, Any] | None = None,
) -> tuple[ResourceDescriptor, ...]:
    resources = {item.resource_id: item for item in retained_guides}
    def describe(**kwargs):
        return _resource_descriptor(**kwargs, project_files=project_files, project_root=revision.path.parent)
    from ros_integration.handoff import (
        PROGRAM_CONTRACT_NAME, PROGRAM_CONTRACT_ROLE, capture_project_program_binding,
    )

    ros_binding = capture_project_program_binding(revision.path, project_id=revision.project_id)
    if ros_binding is not None:
        descriptor = describe(
            source=Path(PROGRAM_CONTRACT_NAME), root=root, data=ros_binding,
            semantic_role=PROGRAM_CONTRACT_ROLE, entity_kind="project",
            entity_id=revision.project_id, necessity="required", availability="startup",
            media_type="application/json",
        )
        resources[descriptor.resource_id] = descriptor
    from ..project_cv_runtime_guide import (
        PROJECT_CV_RUNTIME_GUIDE_NAME, PROJECT_CV_RUNTIME_GUIDE_ROLE,
        has_saved_project_cv_binding, render_project_cv_runtime_guide,
    )
    if has_saved_project_cv_binding(revision.payload):
        descriptor = describe(
            source=Path(PROJECT_CV_RUNTIME_GUIDE_NAME), root=root,
            data=render_project_cv_runtime_guide(), semantic_role=PROJECT_CV_RUNTIME_GUIDE_ROLE,
            entity_kind="public_runtime_contract", entity_id="evaluate_project_cv",
            necessity="required", availability="startup", media_type="text/markdown",
        )
        resources[descriptor.resource_id] = descriptor
    for index, raw_guide in enumerate(guide_paths):
        guide = _regular_file(Path(raw_guide), label="guide")
        descriptor = describe(
            source=guide,
            root=root,
            semantic_role="authoring_guide",
            entity_kind="guide",
            entity_id=str(index),
            necessity="required",
            availability="startup",
        )
        resources[descriptor.resource_id] = descriptor
    for raw_ref, semantic_role, entity_id in _candidate_ref_values(revision.payload):
        source = _resolve_project_resource(revision, raw_ref)
        if source is None:
            continue
        data = None
        if semantic_role in {"element_visual_evidence", "cv_artifact"}:
            from .cv_result_resources import verify_envelope_bytes

            section = "gui_elements" if semantic_role == "element_visual_evidence" else "image_features"
            envelopes = (
                asset for entity in revision.payload.get(section, [])
                if str(entity.get("id") or "") == entity_id
                for asset in entity.get("assets", [])
                if isinstance(asset, Mapping)
                and (asset.get("artifact_ref") or asset.get("ref") or asset.get("path")) == raw_ref
            )
            data = _read_bounded(source, limit=MAX_RESOURCE_BYTES, label="canonical artifact")
            for envelope in envelopes:
                verify_envelope_bytes(envelope, data)
        descriptor = describe(
            source=source,
            data=data,
            root=root,
            semantic_role=semantic_role,
            entity_kind=(
                "gui_element"
                if semantic_role == "element_visual_evidence"
                else "image_feature"
                if semantic_role == "cv_artifact"
                else "source_image"
            ),
            entity_id=entity_id,
            necessity="optional",
            availability="on_demand",
        )
        resources[descriptor.resource_id] = descriptor
    from .cv_result_resources import capture_cv_result_resources
    from screen_selector.cv.reference_assets import project_reference_resources

    for uri, project_ref, data in project_reference_resources(revision.payload, revision.path.parent):
        descriptor = describe(
            source=revision.path.parent / project_ref, data=data, root=root, semantic_role="cv_reference_image",
            entity_kind="cv_reference_image", entity_id=uri, necessity="required",
            availability="on_demand", media_type="image/png")
        resources[descriptor.resource_id] = descriptor

    for item in capture_cv_result_resources(
        revision.payload, revision.path.parent,
        byte_limit=MAX_RESOURCE_BYTES,
    ):
        descriptor = describe(
            source=revision.path.parent / item.project_ref, data=item.data, root=root,
            semantic_role=item.semantic_role, entity_kind="cv_result_artifact",
            entity_id=item.project_ref, necessity="required", availability="on_demand",
            media_type=item.media_type,
        )
        resources[descriptor.resource_id] = descriptor
    from screen_selector.cv.delivery_contracts import project_cv_delivery_profile

    if project_cv_delivery_profile(revision.payload).mode == "code":
        from screen_selector.selector.persistence.agent_document_adapter import ensure_agent_document_projection
        from screen_selector.selector.persistence.cv_code_delivery import load_cv_project_delivery

        # This archive is mandatory even when optional AI simplification is off.
        ensure_agent_document_projection(revision.path)
        delivery = load_cv_project_delivery(revision.path)
        if delivery.index["canonical_sha256"] != revision.sha256_bytes.removeprefix("sha256:"):
            raise CanonicalRevisionChangedError("CV delivery and frozen project revisions differ")
        index_descriptor = describe(
            source=delivery.index_path, root=root, semantic_role=CV_INDEX_ROLE,
            entity_kind="project", entity_id=revision.project_id,
            necessity="required", availability="startup",
        )
        frozen_index = _read_bounded(
            (resolve_original_reference(project_files, index_descriptor.resource_id)
             if project_files is not None and index_descriptor.resource_id in project_files["refs"] else root / index_descriptor.object_ref),
            limit=MAX_RESOURCE_BYTES,
            label="frozen CV delivery index",
        )
        if json.loads(frozen_index) != delivery.index:
            raise CanonicalRevisionChangedError("CV delivery index changed during handoff capture")
        resources[index_descriptor.resource_id] = index_descriptor
        for file in delivery.files:
            descriptor = describe(
                source=file.source, root=root, semantic_role=file.semantic_role,
                entity_kind="cv_code_file", entity_id=file.target_ref,
                necessity="required", availability="on_demand",
                media_type=file.media_type, original_name=Path(file.target_ref).name,
            )
            if (descriptor.sha256_bytes != "sha256:" + file.sha256
                    or descriptor.size_bytes != file.size_bytes
                    or descriptor.media_type != file.media_type
                    or descriptor.kind != ("binary" if file.semantic_role == "cv_dependencies" else "document")):
                raise ResourceHashMismatchError("CV source changed during handoff capture")
            resources[descriptor.resource_id] = descriptor
    # Image views are descriptors plus a bounded sibling dependency closure.
    # Keep every dependency in the same category and preserve project_ref layout.
    from screen_selector.cv.image_artifacts.contracts import ImageView, MAX_DEPTH, MAX_DESCRIPTOR_BYTES
    pending = [(item, 0) for item in resources.values() if item.project_ref.endswith(".image.json")]
    captured = set()
    while pending:
        item, depth = pending.pop()
        if item.project_ref in captured:
            continue
        if depth >= MAX_DEPTH:
            raise InvalidContractError("image-view dependency depth exceeded")
        captured.add(item.project_ref)
        source = _resolve_project_resource(revision, item.project_ref)
        if source is None:
            raise InvalidContractError("image-view source is missing")
        view = ImageView.from_dict(json.loads(_read_bounded(source, limit=MAX_DESCRIPTOR_BYTES, label="image view")))
        for dependency in (view.source, view.alpha):
            if dependency is None:
                continue
            path = source.parent / dependency.file
            descriptor = describe(source=path, root=root, semantic_role="source_visual_evidence",
                entity_kind="image_dependency", entity_id=path.relative_to(revision.path.parent).as_posix(),
                necessity="required", availability="on_demand",
                media_type="application/vnd.screph.image-view+json" if dependency.file.endswith(".image.json") else "image/png")
            if descriptor.sha256_bytes != dependency.sha256:
                raise ResourceHashMismatchError("image-view dependency digest differs")
            resources[descriptor.resource_id] = descriptor
            if dependency.file.endswith(".image.json"):
                pending.append((descriptor, depth + 1))
    # One physical source may serve multiple roles. A requested copy wins for
    # that source so every alias resolves to the same selected physical file.
    if project_files is not None:
        copied_refs = {item.project_ref for item in resources.values() if item.project_ref and item.resource_id not in project_files["refs"]}
        for item in resources.values():
            if item.project_ref in copied_refs and item.resource_id in project_files["refs"]:
                source = resolve_original_reference(project_files, item.resource_id)
                _copy_object(source=Path(item.original_name), root=root, digest=item.sha256_bytes, data=_read_bounded(source, limit=MAX_CV_RESOURCE_BYTES if item.semantic_role in CV_DELIVERY_ROLES else MAX_RESOURCE_BYTES, label="shared project resource"))
                del project_files["refs"][item.resource_id]
    return tuple(sorted(resources.values(), key=lambda item: item.resource_id))


def _inject(
    failure_injector: Callable[[str], None] | None,
    stage: str,
) -> None:
    if failure_injector is not None:
        failure_injector(stage)


def publish_generation(
    canonical_project_path: Path,
    *,
    guide_paths: Iterable[Path] = (),
    failure_injector: Callable[[str], None] | None = None,
    project_file_policy: dict[str, Any] | None = None,
) -> PublishedGeneration:
    revision = CanonicalProjectRevision.capture(Path(canonical_project_path))
    return _publish_revision(
        revision,
        guide_paths=guide_paths,
        failure_injector=failure_injector,
        project_files=_project_file_contract(revision, project_file_policy),
    )


def _publish_revision(
    revision: CanonicalProjectRevision,
    *,
    guide_paths: Iterable[Path] = (),
    resources: tuple[ResourceDescriptor, ...] | None = None,
    failure_injector: Callable[[str], None] | None = None,
    project_files: dict[str, Any] | None = None,
) -> PublishedGeneration:
    from project_core.locking import AdvisoryFileLock

    root = generation_root_for_project(revision.path).resolve()
    root.mkdir(parents=True, exist_ok=True)
    # Save-side preparation and explicit delivery may publish concurrently.
    # Keep pointer replacement and its read-back within one OS-held authority.
    with AdvisoryFileLock(root / "publish.lock", timeout_seconds=10):
        return _publish_revision_locked(revision, guide_paths=guide_paths,
            resources=resources, failure_injector=failure_injector,
            project_files=project_files or project_file_contract(all_project_file_policy()))


def _publish_revision_locked(
    revision: CanonicalProjectRevision,
    *,
    guide_paths: Iterable[Path],
    resources: tuple[ResourceDescriptor, ...] | None,
    failure_injector: Callable[[str], None] | None,
    project_files: dict[str, Any],
) -> PublishedGeneration:
    root = generation_root_for_project(revision.path)
    root.mkdir(parents=True, exist_ok=True)
    (root / "generations").mkdir(parents=True, exist_ok=True)
    (root / "objects" / "sha256").mkdir(parents=True, exist_ok=True)
    generation_id = new_opaque_id()
    final_dir = root / "generations" / generation_id
    temporary_dir = root / "generations" / f".t-{uuid.uuid4().hex[:8]}"
    try:
        temporary_dir.mkdir(parents=False, exist_ok=False)
        documents = temporary_dir / "documents"
        diagnostics = temporary_dir / "diagnostics"
        documents.mkdir()
        diagnostics.mkdir()

        if "canonical" not in project_files["refs"]:
            _atomic_write(documents / "canonical.json", revision.exact_bytes)
        _inject(failure_injector, "after_canonical_write")
        if resources is None:
            resources = _collect_resources(revision, root, guide_paths,
                project_files=project_files)
        _inject(failure_injector, "after_cas_write")
        index_payload = _agent_index(revision, resources)
        if "canonical" in project_files["refs"]:
            index_payload["authoring_hints"]["canonical_source"] = "sources/canonical"
        index_bytes = _json_bytes(index_payload)
        _atomic_write(documents / "agent_index.json", index_bytes)

        manifest = GenerationManifest(
            generation_id=generation_id,
            project_id=revision.project_id,
            created_at=_utc_now(),
            producer={
                "name": "screph-desktop",
                "version": str(SCREPH_VERSION),
            },
            canonical={
                "ref": "documents/canonical.json",
                "sha256_bytes": revision.sha256_bytes,
                "schema_version": revision.schema_version,
            },
            agent_index={
                "ref": "documents/agent_index.json",
                "sha256_bytes": _digest_bytes(index_bytes),
            },
            resources=resources,
            validation={
                "schema": "passed",
                "artifact_integrity": "passed",
                "path_containment": "passed",
            },
            project_files=project_files,
        )
        manifest_bytes = _json_bytes(manifest.to_dict())
        _atomic_write(temporary_dir / "manifest.json", manifest_bytes)
        _atomic_write(
            diagnostics / "build_report.json",
            _json_bytes(
                {
                    "generation_id": generation_id,
                    "canonical_sha256_bytes": revision.sha256_bytes,
                    "resource_count": len(resources),
                    "resource_bytes": sum(item.size_bytes for item in resources),
                    "status": "passed",
                }
            ),
        )
        revision.assert_unchanged()
        _inject(failure_injector, "before_generation_rename")
        _replace_with_bounded_retry(temporary_dir, final_dir)
        _inject(failure_injector, "after_generation_rename")

        manifest_digest = _digest_bytes(manifest_bytes)
        pointer = GenerationPointer(
            project_id=revision.project_id,
            generation_id=generation_id,
            manifest_ref=f"generations/{generation_id}/manifest.json",
            manifest_sha256_bytes=manifest_digest,
            canonical_sha256_bytes=revision.sha256_bytes,
            published_at=_utc_now(),
        )
        _inject(failure_injector, "before_pointer_replace")
        _atomic_write(root / "current.json", _json_bytes(pointer.to_dict()))
        _inject(failure_injector, "after_pointer_replace")
        published = load_current_generation(revision.path)
        if published.manifest.generation_id != generation_id:
            raise SnapshotNotPublishedError(
                "published pointer does not select the new generation"
            )
        return published
    finally:
        if temporary_dir.exists():
            shutil.rmtree(temporary_dir, ignore_errors=True)


def _safe_generation_ref(root: Path, ref: str, *, label: str) -> Path:
    candidate = Path(ref)
    if (
        candidate.is_absolute()
        or candidate.drive
        or "\\" in ref
        or ".." in candidate.parts
    ):
        raise ResourceOutOfRootError(f"unsafe {label} ref: {ref}")
    target = root.joinpath(*candidate.parts)
    return _ensure_inside(root, target, label=label)


def load_current_generation(canonical_project_path: Path) -> PublishedGeneration:
    root = generation_root_for_project(Path(canonical_project_path))
    pointer_path = root / "current.json"
    if not pointer_path.is_file():
        raise SnapshotNotPublishedError("agent generation pointer is absent")
    try:
        pointer = GenerationPointer.from_dict(
            json.loads(pointer_path.read_text(encoding="utf-8"))
        )
    except AgentHandoffBaseException:
        raise
    except Exception as exc:
        raise SnapshotNotPublishedError("agent generation pointer is invalid") from exc
    manifest_path = _safe_generation_ref(
        root,
        pointer.manifest_ref,
        label="generation manifest",
    )
    manifest_bytes = _read_bounded(
        manifest_path,
        limit=4 * 1024 * 1024,
        label="generation manifest",
    )
    if _digest_bytes(manifest_bytes) != pointer.manifest_sha256_bytes:
        raise ManifestHashMismatchError("generation manifest hash mismatch")
    try:
        manifest = GenerationManifest.from_dict(
            json.loads(manifest_bytes.decode("utf-8"))
        )
    except Exception as exc:
        if isinstance(exc, InvalidContractError):
            raise
        raise InvalidContractError("generation manifest is invalid JSON") from exc
    if (
        manifest.generation_id != pointer.generation_id
        or manifest.project_id != pointer.project_id
        or manifest.canonical["sha256_bytes"] != pointer.canonical_sha256_bytes
    ):
        raise ManifestHashMismatchError(
            "generation pointer identity does not match manifest"
        )
    generation_dir = manifest_path.parent
    canonical_path = (resolve_original_reference(manifest.project_files, "canonical")
        if "canonical" in manifest.project_files["refs"] else
        _safe_generation_ref(generation_dir, manifest.canonical["ref"], label="frozen canonical"))
    index_path = _safe_generation_ref(
        generation_dir,
        manifest.agent_index["ref"],
        label="agent index",
    )
    return PublishedGeneration(
        root=root.resolve(),
        generation_dir=generation_dir.resolve(),
        manifest_path=manifest_path,
        manifest_sha256_bytes=pointer.manifest_sha256_bytes,
        manifest=manifest,
        pointer_path=pointer_path.resolve(),
        canonical_path=canonical_path,
        agent_index_path=index_path,
    )


# Narrow alias used only to keep exception handling readable without importing
# every typed subclass into this module's pointer parser.
AgentHandoffBaseException = (
    InvalidContractError,
    SnapshotNotPublishedError,
    ManifestHashMismatchError,
    ResourceMissingError,
    ResourceHashMismatchError,
    ResourceOutOfRootError,
)


def validate_published_generation(
    published: PublishedGeneration,
) -> PublishedGeneration:
    manifest_bytes = _read_bounded(
        published.manifest_path,
        limit=4 * 1024 * 1024,
        label="generation manifest",
    )
    if _digest_bytes(manifest_bytes) != published.manifest_sha256_bytes:
        raise ManifestHashMismatchError("generation manifest changed")
    for label, path, expected in (
        (
            "frozen canonical",
            published.canonical_path,
            published.manifest.canonical["sha256_bytes"],
        ),
        (
            "agent index",
            published.agent_index_path,
            published.manifest.agent_index["sha256_bytes"],
        ),
    ):
        actual = _digest_bytes(
            _read_bounded(path, limit=MAX_CANONICAL_BYTES, label=label)
        )
        if actual != expected:
            raise ResourceHashMismatchError(f"{label} hash mismatch")
    for resource in published.manifest.resources:
        path = (resolve_original_reference(published.manifest.project_files, resource.resource_id)
            if resource.resource_id in published.manifest.project_files["refs"] else
            _safe_generation_ref(published.root, resource.object_ref, label=f"resource {resource.resource_id}"))
        data = _read_bounded(
            path,
            limit=MAX_CV_RESOURCE_BYTES if resource.semantic_role in CV_DELIVERY_ROLES else MAX_RESOURCE_BYTES,
            label=f"resource {resource.resource_id}",
        )
        if len(data) != resource.size_bytes:
            raise ResourceHashMismatchError(
                f"resource size mismatch: {resource.resource_id}"
            )
        if _digest_bytes(data) != resource.sha256_bytes:
            raise ResourceHashMismatchError(
                f"resource hash mismatch: {resource.resource_id}"
            )
    return published


def ensure_current_generation(
    canonical_project_path: Path,
    *,
    guide_paths: Iterable[Path] | None = None,
    project_file_policy: dict[str, Any] | None = None,
) -> PublishedGeneration:
    """Refresh source resources; omitted guides retain the verified frozen set.

    Explicit guides replace that set (including an empty iterable). Materialize
    iterators once so comparing inputs cannot consume the publication inputs.
    """

    guides = None if guide_paths is None else tuple(guide_paths)
    revision = CanonicalProjectRevision.capture(Path(canonical_project_path))
    project_files = _project_file_contract(revision, project_file_policy)
    current = None
    try:
        current = load_current_generation(revision.path)
        validate_published_generation(current)
    except AgentHandoffBaseException:
        current = None
    retained_guides = (
        tuple(
            item
            for item in current.manifest.resources
            if item.semantic_role == "authoring_guide"
        )
        if guides is None
        and current is not None
        and current.manifest.project_id == revision.project_id
        and current.manifest.project_files["policy"] == project_files["policy"]
        else ()
    )
    if retained_guides:
        for item in retained_guides:
            if item.resource_id in current.manifest.project_files["refs"]:
                add_original_reference(project_files, item.resource_id,
                    resolve_original_reference(current.manifest.project_files, item.resource_id))
    resources = _collect_resources(
        revision,
        generation_root_for_project(revision.path),
        guides or (),
        retained_guides=retained_guides,
        project_files=project_files,
    )
    if (
        current is not None
        and current.manifest.project_id == revision.project_id
        and current.manifest.canonical["sha256_bytes"] == revision.sha256_bytes
        and current.manifest.resources == resources
        and current.manifest.project_files == project_files
    ):
        revision.assert_unchanged()
        return current
    return _publish_revision(
        revision,
        resources=resources,
        project_files=project_files,
    )


def _project_file_contract(revision: CanonicalProjectRevision, policy) -> dict[str, Any]:
    contract = project_file_contract(policy if policy is not None else all_project_file_policy())
    if "project_document" not in contract["policy"]["copy_categories"]:
        add_original_reference(contract, "canonical", revision.path)
    return contract
