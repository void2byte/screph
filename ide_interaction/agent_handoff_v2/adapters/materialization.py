"""Adapter-neutral immutable delivery bundle materialization."""

from __future__ import annotations

import json
import re
import shutil
import uuid
from functools import lru_cache
from pathlib import Path
from typing import Any, Mapping

from jsonschema import Draft202012Validator, FormatChecker

from utils.app_paths import get_resource_file

from ..contracts import (
    TRANSPORT_SCHEMA_VERSION,
    TRANSPORT_SCHEMA_URI,
    AgentTask,
    GenerationManifest,
)
from ..errors import (
    InvalidContractError,
    ResourceHashMismatchError,
    ResourceOutOfRootError,
)
from ..readable_documents import (
    READABLE_DOCUMENT_ROLE,
)
from ..snapshot import PublishedGeneration, validate_published_generation
from ..snapshot.publisher import (
    MAX_CANONICAL_BYTES,
    MAX_RESOURCE_BYTES,
)
from ..storage_budget import require_disk_space
from ..project_files import resolve_original_reference, resolve_delivery_ref, delivery_file_plan, validate_project_files
from .profiles import AdapterProfile, get_adapter_profile
from ..strategies import get_projection_strategy
from ..strategies.base import HandoffProjectionStrategy
from ..cv_resources import (
    CV_DELIVERY_ROLES,
    MAX_CV_RESOURCE_BYTES, validate_frozen_cv_delivery,
)

from .delivery_resources import (
    DeliveryBundle, DeliveryResource, MAX_TRANSPORT_BYTES, MAX_TASK_BYTES,
    MAX_MANIFEST_BYTES, MAX_INDEX_BYTES, MAX_MODEL_RESOURCE_BYTES,
)
from .bundle_io import (
    _replace_with_bounded_retry, _json_bytes, _digest, _atomic_write, _safe_workspace,
    _secure_file_within, _read_bounded_regular, _copy_verified, _stable_file_digest,
    _copy_verified_streaming, cleanup_orphan_delivery_temporaries,
)
from .readable_projection import _materialize_readable_documents, _validate_readable_documents


def _adapter_profile_payload(profile: AdapterProfile) -> dict[str, Any]:
    return {
        "id": profile.profile_id,
        "version": profile.version,
        "transport_capabilities": [
            capability.value for capability in profile.transport_capabilities
        ],
        "agent_environment_capabilities": [
            capability.value for capability in profile.agent_environment_capabilities
        ],
        "host_enforced_guarantees": list(profile.host_enforced_guarantees),
        "observable_events": list(profile.observable_events),
        "maximum_state": profile.maximum_state,
        "write_enforcement": profile.write_enforcement,
        "result_observability": profile.result_observability,
    }


@lru_cache(maxsize=1)
def _transport_schema_validator() -> Draft202012Validator:
    schema_path = get_resource_file(
        "schemas",
        "screph-agent-transport-2.1.0.schema.json",
    )
    try:
        schema = json.loads(schema_path.read_text(encoding="utf-8"))
        Draft202012Validator.check_schema(schema)
    except Exception as exc:
        raise InvalidContractError(
            "agent transport schema is unavailable or invalid"
        ) from exc
    return Draft202012Validator(
        schema,
        format_checker=FormatChecker(),
    )


def _validate_transport_schema(payload: Mapping[str, Any]) -> None:
    errors = sorted(
        _transport_schema_validator().iter_errors(dict(payload)),
        key=lambda error: tuple(str(part) for part in error.absolute_path),
    )
    if not errors:
        return
    first = errors[0]
    location = ".".join(str(part) for part in first.absolute_path) or "<root>"
    raise InvalidContractError(
        f"transport schema validation failed at {location}: {first.message}"
    )


def load_and_validate_delivery_bundle(
    *,
    transport_path: Path,
    workspace: Path,
    expected_task: AgentTask | None = None,
    expected_transport: Mapping[str, Any] | None = None,
    validate_project_baseline: bool = True,
) -> tuple[dict[str, Any], AgentTask, tuple[Path, ...]]:
    """Independently validate a mailbox delivery before a consumer uses it."""

    root_workspace = _safe_workspace(Path(workspace))
    transport_file = _secure_file_within(
        root_workspace,
        Path(transport_path),
        label="transport file",
    )
    transport_bytes = _read_bounded_regular(
        transport_file,
        limit=MAX_TRANSPORT_BYTES,
        label="transport document",
    )
    try:
        transport = json.loads(transport_bytes.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise InvalidContractError("transport document is invalid JSON") from exc
    if not isinstance(transport, dict):
        raise InvalidContractError("transport document must be an object")
    _validate_transport_schema(transport)
    required = {
        "$schema",
        "json_role",
        "schema_version",
        "delivery_id",
        "task_id",
        "task_sha256_bytes",
        "generation_id",
        "manifest_sha256_bytes",
        "adapter_profile",
        "documents",
        "resources",
        "startup_attachment_refs",
        "visual_evidence_policy",
        "projection_strategy",
        "project_file_policy",
        "project_files",
    }
    if set(transport) != required:
        raise InvalidContractError("transport document fields are not exact")
    if (
        transport["$schema"] != TRANSPORT_SCHEMA_URI
        or transport["json_role"] != "agent_transport_bundle"
        or transport["schema_version"] != TRANSPORT_SCHEMA_VERSION
        or transport["visual_evidence_policy"] != "inspect_when_needed"
    ):
        raise InvalidContractError("unsupported transport document identity")
    raw_profile = transport.get("adapter_profile")
    if not isinstance(raw_profile, dict):
        raise InvalidContractError("transport adapter profile is not an object")
    registered_profile = get_adapter_profile(str(raw_profile.get("id") or ""))
    if raw_profile != _adapter_profile_payload(registered_profile):
        raise InvalidContractError(
            "transport adapter profile differs from the registered snapshot"
        )
    projection_strategy = transport.get("projection_strategy")
    if (
        not isinstance(projection_strategy, dict)
        or set(projection_strategy) != {"id", "version", "prompt_style"}
        or not all(
            isinstance(projection_strategy.get(key), str)
            and projection_strategy.get(key)
            for key in ("id", "version", "prompt_style")
        )
    ):
        raise InvalidContractError("invalid projection strategy identity")
    strategy = get_projection_strategy(str(projection_strategy["id"]))
    if (
        projection_strategy["version"] != strategy.version
        or projection_strategy["prompt_style"] != strategy.prompt_style
    ):
        raise InvalidContractError("projection strategy metadata is inconsistent")
    if expected_transport is not None and transport != dict(expected_transport):
        raise InvalidContractError("mailbox and disk transport documents differ")
    bundle_root = transport_file.parent
    documents = transport.get("documents")
    if not isinstance(documents, dict) or set(documents) != {
        "task_ref",
        "generation_manifest_ref",
        "agent_index_ref",
        "canonical_ref",
    }:
        raise InvalidContractError("transport documents map is invalid")

    def resolve_ref(raw: Any, *, label: str) -> Path:
        if isinstance(raw, str) and raw.startswith("sources/"):
            return resolve_original_reference(transport["project_files"], raw.removeprefix("sources/"))
        ref = Path(str(raw or ""))
        if ref.is_absolute() or ref.drive or ".." in ref.parts:
            raise ResourceOutOfRootError(f"unsafe {label} ref")
        return _secure_file_within(
            bundle_root,
            bundle_root / ref,
            label=label,
        )

    task_path = resolve_ref(documents["task_ref"], label="task")
    task_bytes = _read_bounded_regular(
        task_path,
        limit=MAX_TASK_BYTES,
        label="task document",
    )
    if _digest(task_bytes) != transport["task_sha256_bytes"]:
        raise ResourceHashMismatchError("delivery task document changed")
    task = AgentTask.from_dict(json.loads(task_bytes.decode("utf-8")))
    if expected_task is not None and task != expected_task:
        raise InvalidContractError("mailbox and disk task documents differ")
    if (
        task.task_id != transport["task_id"]
        or task.generation_id != transport["generation_id"]
        or task.manifest_sha256_bytes != transport["manifest_sha256_bytes"]
    ):
        raise InvalidContractError("task and transport identities differ")
    manifest_path = resolve_ref(
        documents["generation_manifest_ref"],
        label="generation manifest",
    )
    manifest_bytes = _read_bounded_regular(
        manifest_path,
        limit=MAX_MANIFEST_BYTES,
        label="generation manifest",
    )
    if _digest(manifest_bytes) != task.manifest_sha256_bytes:
        raise ResourceHashMismatchError("delivery generation manifest changed")
    manifest = GenerationManifest.from_dict(json.loads(manifest_bytes.decode("utf-8")))
    if transport["project_file_policy"] != manifest.project_files["policy"]:
        raise InvalidContractError("transport project file policy differs from manifest")
    source_contract = validate_project_files(transport["project_files"])
    if source_contract["policy"] != manifest.project_files["policy"]:
        raise InvalidContractError("delivery source policy differs from generation")
    for key in manifest.project_files["refs"]:
        if resolve_original_reference(source_contract, key) != resolve_original_reference(manifest.project_files, key):
            raise InvalidContractError("delivery replaced a generation source")
    if (
        manifest.generation_id != task.generation_id
        or manifest.project_id != task.project_id
    ):
        raise InvalidContractError("generation and task identities differ")
    canonical_path = resolve_ref(documents["canonical_ref"], label="canonical")
    index_path = resolve_ref(documents["agent_index_ref"], label="agent index")
    canonical_bytes = _read_bounded_regular(
        canonical_path,
        limit=MAX_CANONICAL_BYTES,
        label="canonical document",
    )
    if validate_project_baseline and _digest(canonical_bytes) != manifest.canonical["sha256_bytes"]:
        raise ResourceHashMismatchError("delivery canonical changed")
    from ..snapshot.publisher import CanonicalProjectRevision
    if CanonicalProjectRevision.capture(canonical_path).project_id != manifest.project_id:
        raise InvalidContractError("current project identity differs from delivery")
    index_bytes = _read_bounded_regular(
        index_path,
        limit=MAX_INDEX_BYTES,
        label="agent index",
    )
    if _digest(index_bytes) != manifest.agent_index["sha256_bytes"]:
        raise ResourceHashMismatchError("delivery agent index changed")
    index_payload = json.loads(index_bytes)
    if (
        index_payload.get("schema_version") != "2.1.0"
        or index_payload.get("authoring_hints", {}).get("canonical_source")
        != ("sources/canonical" if "canonical" in manifest.project_files["refs"] else "canonical.json")
    ):
        raise InvalidContractError("Unsupported agent index; reprepare the bundle")

    resource_entries = transport.get("resources")
    if not isinstance(resource_entries, list):
        raise InvalidContractError("transport resources must be an array")
    resource_by_ref: dict[str, dict[str, Any]] = {}
    resource_ids: set[str] = set()
    for raw in resource_entries:
        if not isinstance(raw, dict):
            raise InvalidContractError("transport resource must be an object")
        path_ref = str(raw.get("path_ref") or "")
        resource_id = str(raw.get("resource_id") or "")
        if resource_id in resource_ids or (path_ref in resource_by_ref and any(raw.get(key) != resource_by_ref[path_ref].get(key) for key in ("sha256_bytes", "size_bytes"))):
            raise InvalidContractError(
                "transport resources contain duplicate refs or IDs"
            )
        resource_path = resolve_ref(path_ref, label="resource")
        expected_size = raw.get("size_bytes")
        if not isinstance(expected_size, int) or expected_size < 0:
            raise InvalidContractError("transport resource size is invalid")
        semantic_role = str(raw.get("semantic_role") or "")
        is_model_resource = semantic_role.startswith("ml_model_")
        if is_model_resource:
            resource_limit = MAX_MODEL_RESOURCE_BYTES
        else:
            resource_limit = MAX_CV_RESOURCE_BYTES if semantic_role in CV_DELIVERY_ROLES else MAX_RESOURCE_BYTES
        mutable = not validate_project_baseline and str(resource_path) in set(task.write_policy.get("project_files") or ())
        actual_digest, _actual_size = _stable_file_digest(
            resource_path,
            limit=resource_limit,
            label=f"resource {resource_id}",
            expected_size=None if mutable else expected_size,
        )
        if not mutable and actual_digest != raw.get("sha256_bytes"):
            raise ResourceHashMismatchError(
                f"delivery resource changed: {raw.get('resource_id')}"
            )
        resource_by_ref[path_ref] = raw
        resource_ids.add(resource_id)
    by_id = {item["resource_id"]: item for item in resource_entries}
    for descriptor in manifest.resources:
        item = by_id.get(descriptor.resource_id)
        if item is None or any(item[key] != getattr(descriptor, key) for key in
                               ("semantic_role", "media_type", "sha256_bytes", "size_bytes", "necessity")):
            raise InvalidContractError("delivery resource differs from generation descriptor")
        original = descriptor.resource_id in manifest.project_files["refs"]
        if (descriptor.resource_id in source_contract["refs"]) != original:
            raise InvalidContractError("delivery changed the generation copy selection")
        expected_ref = ("sources/" + descriptor.resource_id if original else
                        "project/" + descriptor.project_ref if descriptor.project_ref else
                        "resources/" + descriptor.resource_id + (Path(descriptor.object_ref).suffix or ".bin"))
        if item["path_ref"] != expected_ref:
            raise InvalidContractError("delivery changed the generation file mapping")
    for item in resource_entries:
        logical = item.get("project_ref")
        if logical and (Path(logical).is_absolute() or "\\" in logical or ":" in logical or any(part in {"", ".", ".."} for part in logical.split("/"))):
            raise InvalidContractError("invalid delivery project reference")
    generation_ids = {item.resource_id for item in manifest.resources}
    if set(source_contract["refs"]) - {"canonical", *resource_ids}:
        raise InvalidContractError("undeclared original project file")
    generation_by_id = {item.resource_id: item for item in manifest.resources}
    selected_files = {str(canonical_path)}
    for item in resource_entries:
        descriptor = generation_by_id.get(item["resource_id"])
        if (descriptor is not None and (descriptor.project_ref or descriptor.semantic_role == "authoring_guide" and not item["path_ref"].startswith("sources/"))) or item.get("source_file", False) and ((item.get("project_ref") and not item["semantic_role"].startswith("ml_model_")) or not item["path_ref"].startswith("sources/")):
            selected_files.add(str(resolve_ref(item["path_ref"], label="selected project file")))
    if set(task.write_policy.get("project_files") or ()) != selected_files:
        raise InvalidContractError("task selected project file authority differs from delivery")
    readonly_files = {str(resolve_original_reference(source_contract, key)) for key in source_contract["refs"]} - selected_files
    if set(task.write_policy.get("read_files") or ()) != readonly_files:
        raise InvalidContractError("task read-only authority differs from delivery sources")
    if validate_project_baseline:
        validate_frozen_cv_delivery(
            canonical_bytes=canonical_bytes, generation_resources=manifest.resources,
            resources=resource_entries,
            read_resource=lambda item: _read_bounded_regular(
                resolve_ref(item["path_ref"], label="CV delivery index"),
                limit=MAX_RESOURCE_BYTES, expected_size=item["size_bytes"], label="CV delivery index",
            ),
        )
    task_context = task.task_context
    if task_context is not None:
        selection_context = task_context
        visual = selection_context.get("visual_evidence")
        if isinstance(visual, Mapping) and visual.get("availability") == "attached":
            matching = next(
                (
                    resource
                    for resource in resource_entries
                    if resource.get("resource_id") == visual.get("resource_id")
                ),
                None,
            )
            if (
                matching is None
                or matching.get("sha256_bytes") != visual.get("sha256_bytes")
                or matching.get("size_bytes") != visual.get("size_bytes")
                or matching.get("semantic_role") != "selection_visual_evidence"
            ):
                raise InvalidContractError(
                    "selection visual context does not match transport resource"
                )
    startup_raw = transport.get("startup_attachment_refs")
    if (
        not isinstance(startup_raw, list)
        or not startup_raw
        or len(startup_raw) != len(set(startup_raw))
    ):
        raise InvalidContractError("startup attachment refs are invalid")
    startup = tuple(resolve_ref(raw, label="startup attachment") for raw in startup_raw)
    allowed_startup = {
        *strategy.startup_documents,
        *[
            path_ref
            for path_ref, raw in resource_by_ref.items()
            if raw.get("availability") == "startup"
        ],
    }
    if "canonical" in manifest.project_files["refs"] and "canonical.json" in allowed_startup:
        allowed_startup.remove("canonical.json")
        allowed_startup.add("sources/canonical")
    if set(str(item) for item in startup_raw) != allowed_startup:
        raise InvalidContractError(
            "startup attachment refs do not match required documents/resources"
        )
    if validate_project_baseline:
        _validate_readable_documents(bundle_root, resource_entries, startup_raw)
    if strategy.strategy_id == "simplified_documents":
        projections = [
            resource
            for resource in resource_entries
            if resource.get("semantic_role") == "agent_document_projection"
            and resource.get("availability") == "startup"
            and resource.get("necessity") == "required"
            and resource.get("media_type") == "application/json"
        ]
        if len(projections) != 1:
            raise InvalidContractError(
                "simplified document delivery requires one startup projection"
            )
    return transport, task, startup


def materialize_delivery_bundle(
    *,
    workspace: Path,
    delivery_id: str,
    task: AgentTask,
    published: PublishedGeneration,
    profile: AdapterProfile,
    strategy: HandoffProjectionStrategy,
    delivery_resources: tuple[DeliveryResource, ...] = (),
) -> DeliveryBundle:
    if any(
        resource.semantic_role in {READABLE_DOCUMENT_ROLE, "project_navigation"}
        for resource in (*published.manifest.resources, *delivery_resources)
    ):
        raise InvalidContractError(
            "human-readable documents are owned by materialization"
        )
    validate_published_generation(published)
    if (
        task.project_id != published.manifest.project_id
        or task.generation_id != published.manifest.generation_id
        or task.manifest_sha256_bytes != published.manifest_sha256_bytes
    ):
        raise InvalidContractError(
            "task identity does not match the published generation"
        )
    root_workspace = _safe_workspace(Path(workspace))
    deliveries_root = root_workspace / "screph_agent_handoff" / "v2" / "deliveries"
    cleanup_orphan_delivery_temporaries(root_workspace)
    final_root = deliveries_root / delivery_id
    temporary = deliveries_root / f".t-{uuid.uuid4().hex[:8]}"
    project_files, planned_refs, selected_files = delivery_file_plan(published, delivery_resources, final_root)
    if final_root.exists():
        task_path = final_root / "task.json"
        transport_path = final_root / "transport.json"
        try:
            validated_transport, existing_task, attachment_paths = (
                load_and_validate_delivery_bundle(
                    transport_path=transport_path,
                    workspace=root_workspace,
                    expected_task=task,
                )
            )
        except Exception as exc:
            raise InvalidContractError("existing delivery bundle is invalid") from exc
        if existing_task != task:
            raise InvalidContractError(
                "delivery ID already belongs to a different task"
            )
        adapter_profile = validated_transport.get("adapter_profile")
        if (
            not isinstance(adapter_profile, dict)
            or adapter_profile.get("id") != profile.profile_id
            or adapter_profile.get("version") != profile.version
        ):
            raise InvalidContractError(
                "existing delivery uses a different adapter profile"
            )
        if (
            validated_transport.get("projection_strategy", {}).get("id")
            != strategy.strategy_id
        ):
            raise InvalidContractError(
                "existing delivery uses a different projection strategy"
            )
        expected_delivery_resources = {
            resource.resource_id: resource for resource in delivery_resources
        }
        if len(expected_delivery_resources) != len(delivery_resources):
            raise InvalidContractError("delivery-specific resource IDs must be unique")
        existing_projection = strategy.plan(
            task=task,
            resources=(
                *published.manifest.resources,
                *delivery_resources,
            ),
        )
        expected_availability = {
            item.resource_id: item.availability
            for item in existing_projection.resources
        }
        actual_resources = {
            str(resource["resource_id"]): resource
            for resource in validated_transport.get("resources", [])
        }
        for resource_id, expected in expected_delivery_resources.items():
            actual = actual_resources.get(resource_id)
            if (
                actual is None
                or actual.get("sha256_bytes") != expected.sha256_bytes
                or actual.get("size_bytes") != expected.size_bytes
                or actual.get("semantic_role") != expected.semantic_role
                or actual.get("media_type") != expected.media_type
                or actual.get("necessity") != expected.necessity
                or actual.get("availability") != expected_availability.get(resource_id)
            ):
                raise InvalidContractError(
                    "existing delivery-specific resource differs"
                )
        generation_resource_ids = {
            resource.resource_id for resource in published.manifest.resources
        }
        actual_delivery_ids = (
            set(actual_resources)
            .difference(generation_resource_ids)
            .difference(
                resource_id
                for resource_id, resource in actual_resources.items()
                if resource["semantic_role"]
                in {READABLE_DOCUMENT_ROLE, "project_navigation"}
            )
        )
        if actual_delivery_ids != set(expected_delivery_resources):
            raise InvalidContractError(
                "existing delivery-specific resource set differs"
            )
        return DeliveryBundle(
            root=final_root,
            task_path=task_path,
            transport_path=transport_path,
            generation_manifest_path=final_root / "generation_manifest.json",
            agent_index_path=final_root / "agent_index.json",
            canonical_path=resolve_delivery_ref(final_root, validated_transport["documents"]["canonical_ref"],
                                                project_files),
            attachment_paths=attachment_paths,
            transport=validated_transport,
            project_files=project_files,
        )

    deliveries_root.mkdir(parents=True, exist_ok=True)
    task_bytes = _json_bytes(task.to_dict())
    # Charge each physical destination once; semantic descriptors may alias it.
    physical_resources = {}
    for item in (*published.manifest.resources, *delivery_resources):
        ref = planned_refs[item.resource_id]
        if ref.startswith("sources/"):
            continue
        identity = (item.sha256_bytes, item.size_bytes)
        if ref in physical_resources and physical_resources[ref] != identity:
            raise InvalidContractError("conflicting bytes for one selected project file")
        physical_resources[ref] = identity
    required_bytes = (len(task_bytes) + published.manifest_path.stat().st_size
                      + published.agent_index_path.stat().st_size
                      + (published.canonical_path.stat().st_size if "canonical" not in published.manifest.project_files["refs"] else 0)
                      + sum(size for _digest, size in physical_resources.values()))
    require_disk_space(deliveries_root, required_bytes, stage="Handoff delivery")
    temporary.mkdir(parents=False, exist_ok=False)
    try:
        _atomic_write(temporary / "task.json", task_bytes)
        _copy_verified(
            published.manifest_path,
            temporary / "generation_manifest.json",
            published.manifest_sha256_bytes,
            limit=MAX_MANIFEST_BYTES,
        )
        _copy_verified(
            published.agent_index_path,
            temporary / "agent_index.json",
            published.manifest.agent_index["sha256_bytes"],
            limit=MAX_INDEX_BYTES,
        )
        if "canonical" not in published.manifest.project_files["refs"]:
            _copy_verified(published.canonical_path, temporary / "canonical.json",
                published.manifest.canonical["sha256_bytes"], limit=MAX_CANONICAL_BYTES)

        all_projection_resources = (
            *published.manifest.resources,
            *delivery_resources,
        )
        projection = strategy.plan(
            task=task,
            resources=all_projection_resources,
        )
        availability_by_id = {
            item.resource_id: item.availability for item in projection.resources
        }
        if set(availability_by_id) != {
            item.resource_id for item in all_projection_resources
        }:
            raise InvalidContractError(
                "projection strategy did not plan every immutable resource"
            )
        materialized_resources: list[dict[str, Any]] = []
        startup_refs = list(projection.startup_documents)
        if "canonical" in published.manifest.project_files["refs"]:
            startup_refs = ["sources/canonical" if ref == "canonical.json" else ref for ref in startup_refs]
        for resource in published.manifest.resources:
            source = published.root.joinpath(*Path(resource.object_ref).parts)
            suffix = Path(resource.object_ref).suffix or ".bin"
            relative = Path(planned_refs[resource.resource_id])
            target = temporary / relative
            if not relative.as_posix().startswith("sources/") and not target.exists():
                _copy_verified(source, target, resource.sha256_bytes,
                    limit=MAX_CV_RESOURCE_BYTES if resource.semantic_role in CV_DELIVERY_ROLES else MAX_RESOURCE_BYTES,
                    expected_size=resource.size_bytes)
            materialized_resources.append(
                {
                    "resource_id": resource.resource_id,
                    "semantic_role": resource.semantic_role,
                    "media_type": resource.media_type,
                    "availability": availability_by_id[resource.resource_id],
                    "necessity": resource.necessity,
                    "path_ref": relative.as_posix(),
                    "sha256_bytes": resource.sha256_bytes,
                    "size_bytes": resource.size_bytes,
                }
            )
            if availability_by_id[resource.resource_id] == "startup":
                startup_refs.append(relative.as_posix())
        for resource in delivery_resources:
            if any(
                item["resource_id"] == resource.resource_id
                for item in materialized_resources
            ):
                raise InvalidContractError(
                    "delivery-specific resource ID collides with generation"
                )
            suffix = Path(resource.original_name).suffix
            if not suffix or len(suffix) > 16 or not suffix[1:].isalnum():
                suffix = ".bin"
            relative = Path(planned_refs[resource.resource_id])
            if relative.as_posix().startswith("sources/"):
                pass
            elif resource.data is not None:
                _atomic_write(temporary / relative, resource.data)
            elif resource.source_path is not None and not (temporary / relative).exists():
                _copy_verified_streaming(
                    resource.source_path,
                    temporary / relative,
                    resource.sha256_bytes,
                    limit=MAX_MODEL_RESOURCE_BYTES,
                    expected_size=resource.size_bytes,
                )
            elif resource.source_path is None:
                raise InvalidContractError("delivery-specific resource has no source")
            materialized_resources.append(
                {
                    "resource_id": resource.resource_id,
                    "semantic_role": resource.semantic_role,
                    "media_type": resource.media_type,
                    "availability": availability_by_id[resource.resource_id],
                    "necessity": resource.necessity,
                    "path_ref": relative.as_posix(),
                    **({"source_file": True} if resource.source_path is not None else {}),
                    **({"project_ref": resource.project_ref} if resource.project_ref else {}),
                    "sha256_bytes": resource.sha256_bytes,
                    "size_bytes": resource.size_bytes,
                }
            )
            if availability_by_id[resource.resource_id] == "startup":
                startup_refs.append(relative.as_posix())

        startup_refs = list(dict.fromkeys(startup_refs))
        _materialize_readable_documents(temporary, materialized_resources, startup_refs,
            include_canonical="canonical" not in published.manifest.project_files["refs"])

        transport = {
            "$schema": TRANSPORT_SCHEMA_URI,
            "json_role": "agent_transport_bundle",
            "schema_version": TRANSPORT_SCHEMA_VERSION,
            "delivery_id": delivery_id,
            "task_id": task.task_id,
            "task_sha256_bytes": _digest(task_bytes),
            "generation_id": task.generation_id,
            "manifest_sha256_bytes": task.manifest_sha256_bytes,
            "adapter_profile": _adapter_profile_payload(profile),
            "projection_strategy": {
                "id": projection.strategy_id,
                "version": projection.strategy_version,
                "prompt_style": projection.prompt_style,
            },
            "documents": {
                "task_ref": "task.json",
                "generation_manifest_ref": "generation_manifest.json",
                "agent_index_ref": "agent_index.json",
                "canonical_ref": "canonical.json",
            },
            "resources": materialized_resources,
            "startup_attachment_refs": startup_refs,
            "visual_evidence_policy": "inspect_when_needed",
            "project_file_policy": published.manifest.project_files["policy"],
            "project_files": project_files,
        }
        if "canonical" in published.manifest.project_files["refs"]:
            transport["documents"]["canonical_ref"] = "sources/canonical"
        # transport.json refers to itself as a startup attachment but never
        # contains its own digest, so the document remains hashable.
        _atomic_write(temporary / "transport.json", _json_bytes(transport))
        _replace_with_bounded_retry(temporary, final_root)
    finally:
        if temporary.exists():
            shutil.rmtree(temporary, ignore_errors=True)

    attachment_paths = tuple(resolve_delivery_ref(final_root, ref, project_files)
                             for ref in startup_refs)
    original_paths = {resolve_original_reference(project_files, key)
                      for key in project_files["refs"]}
    for attachment in attachment_paths:
        resolved = attachment.resolve(strict=True)
        if not resolved.is_relative_to(root_workspace) and resolved not in original_paths:
            raise ResourceOutOfRootError(
                f"materialized attachment escapes workspace: {resolved}"
            )
    validated_transport, validated_task, validated_attachments = (
        load_and_validate_delivery_bundle(
            transport_path=final_root / "transport.json",
            workspace=root_workspace,
            expected_task=task,
            expected_transport=transport,
        )
    )
    if validated_task != task or validated_attachments != attachment_paths:
        raise InvalidContractError("materialized delivery did not round-trip exactly")
    return DeliveryBundle(
        root=final_root,
        task_path=final_root / "task.json",
        transport_path=final_root / "transport.json",
        generation_manifest_path=final_root / "generation_manifest.json",
        agent_index_path=final_root / "agent_index.json",
        canonical_path=resolve_delivery_ref(final_root, validated_transport["documents"]["canonical_ref"],
                                                project_files),
        attachment_paths=attachment_paths,
        transport=validated_transport,
            project_files=project_files,
    )
