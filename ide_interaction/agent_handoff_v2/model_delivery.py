"""Optional promoted-model resources for an agent-owned final program."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from uuid import UUID

from project_core import ArtifactStore, ProjectPathService, canonical_json_bytes
from schemas.contract_validation import contract_schema_errors
from training_experiments.model_deployment import (
    MODEL_DEPLOYMENT_INDEX_SEMANTIC_ROLE,
    inspect_active_model_deployments,
)
from training_experiments.project_catalog import require_valid_experiment_catalog
from training_experiments.dataset_model_resolution import resolve_dataset_model
from screen_selector.selector.domain.dataset_relations import project_dataset_model_relation
from utils.app_paths import get_runtime_file

from .adapters import DeliveryResource

MODEL_DELIVERY_INDEX_FORMAT = "screph.image-model-delivery-index.v1"
MODEL_DELIVERY_INDEX_SCHEMA_RESOURCE = (
    "screph-image-model-delivery-index-1.0.0.schema.json"
)
MODEL_ASSET_OWNERSHIP_FORMAT = "screph.model-asset-ownership.v1"
MODEL_ASSET_OWNERSHIP_SCHEMA_RESOURCE = (
    "screph-model-asset-ownership-1.0.0.schema.json"
)
_MAX_OWNERSHIP_MANIFEST_BYTES = 1024 * 1024


def build_active_model_delivery_resources(
    *,
    workspace: Path,
    canonical_project_path: Path,
) -> tuple[DeliveryResource, ...]:
    """Inspect opted-in original inputs; the shared file policy owns copying."""

    canonical = Path(canonical_project_path).resolve(strict=True)
    payload = json.loads(canonical.read_text(encoding="utf-8"))
    if not isinstance(payload, dict):
        raise ValueError("Canonical project must be an object")
    project_info = payload.get("project_info")
    raw_project_id = (
        project_info.get("project_id")
        if isinstance(project_info, dict)
        else payload.get("project_id")
    )
    project_id = str(UUID(str(raw_project_id or "")))

    workspace_root = Path(workspace).resolve(strict=False)
    workspace_root.mkdir(parents=True, exist_ok=True)
    if not workspace_root.is_dir() or workspace_root.is_symlink():
        raise ValueError("Agent workspace must be a regular directory")
    ownership_manifest = _ownership_manifest_snapshot(
        workspace_root,
        project_id=project_id,
    )
    ownership_resource = (
        _ownership_manifest_resource(ownership_manifest[0], project_id=project_id)
        if ownership_manifest is not None
        else None
    )
    ownership_manifest_digest = (
        ownership_manifest[1] if ownership_manifest is not None else None
    )

    managed_projects_root = ProjectPathService(get_runtime_file()).managed_projects_root
    relation_payload = payload
    if (payload.get("schema_version") == "1.0.0" and isinstance(payload.get("modules"), list)
            and isinstance(payload.get("artifact_root"), str)):
        relative = Path(payload["artifact_root"])
        if relative.is_absolute() or relative.drive or ".." in relative.parts:
            raise ValueError("Frozen project artifact root is unsafe")
        from screen_selector.selector.persistence.project_location import safe_project_path
        artifact_root = safe_project_path(canonical.parent / relative)
        if not artifact_root.is_relative_to(canonical.parent):
            raise ValueError("Frozen project artifact root escapes its project")
        relation_payload = _frozen_selector_payload(canonical, payload, artifact_root, project_id)
        verified_root = _verify_frozen_model_source(canonical=canonical, canonical_payload=payload,
            source_artifact_root=artifact_root, project_id=project_id,
            include_dataset_sources=any(edge.get("edge_type") == "dataset_model" for edge in relation_payload.get("edges", ())))
        if verified_root is None:
            return (
                *_dataset_relation_resources(relation_payload, None, project_id, ()),
                *_opt_out_reconciliation_resource(
                    project_id, ownership_manifest_digest=ownership_manifest_digest,
                    ownership_resource=ownership_resource,
                ),
            )
    else:
        artifact_root = managed_projects_root / f"project-{project_id}" / "learning" / "artifacts"
    inspected = inspect_active_model_deployments(artifact_root=artifact_root) if artifact_root.is_dir() else ()
    relation_resources = _dataset_relation_resources(relation_payload, artifact_root, project_id,
                                                    tuple(model.model_id for model, _prepared, _entry in inspected))
    if not inspected:
        return (*relation_resources, *_opt_out_reconciliation_resource(project_id,
            ownership_manifest_digest=ownership_manifest_digest, ownership_resource=ownership_resource))
    file_resources: list[DeliveryResource] = []
    delivery_models: list[dict[str, object]] = []
    for model, prepared, model_entry in inspected:
        resources_by_name: dict[str, DeliveryResource] = {}
        for name, source, expected_digest, expected_size in prepared.files:
            role = "ml_model_checkpoint" if name == "model.pt" else "ml_model_provenance"
            resource = DeliveryResource.from_file(source_path=source, semantic_role=role,
                media_type="application/json" if source.suffix.casefold() == ".json" else "application/octet-stream",
                entity_kind="promoted_model_file", entity_id=f"{model.model_id}:{name}",
                original_name=name, availability="on_demand", necessity="required")
            if resource.sha256_bytes != expected_digest or resource.size_bytes != expected_size:
                raise ValueError("Promoted model input changed during handoff")
            resources_by_name[name] = resource
            file_resources.append(resource)
        adapter = DeliveryResource.from_bytes(data=prepared.deployment_bytes,
            semantic_role="ml_model_runtime_contract", media_type="application/json",
            entity_kind="promoted_model_file", entity_id=f"{model.model_id}:deployment.json",
            original_name="deployment.json", availability="on_demand", necessity="required")
        resources_by_name["deployment.json"] = adapter
        file_resources.append(adapter)
        deployment_resource = resources_by_name["deployment.json"]
        checkpoint_resource = resources_by_name["model.pt"]
        model_entry.pop("deployment_ref", None)
        model_entry.pop("checkpoint_ref", None)
        model_entry["deployment_resource_id"] = deployment_resource.resource_id
        model_entry["checkpoint_resource_id"] = checkpoint_resource.resource_id
        model_entry["resources"] = [
            {
                "name": name,
                "resource_id": resource.resource_id,
                "sha256_bytes": resource.sha256_bytes,
                "size_bytes": resource.size_bytes,
            }
            for name, resource in sorted(resources_by_name.items())
        ]
        delivery_models.append(model_entry)

    index_document = {
        "format": MODEL_DELIVERY_INDEX_FORMAT,
        "project_id": project_id,
        "model_count": len(delivery_models),
        "resource_resolution": {
            "transport_ref": "transport.json",
            "join_key": "resource_id",
            "path_field": "path_ref",
        },
        "integration_ownership": {
            "agent_manifest_name": "screph-model-assets.json",
            "manifest_format": MODEL_ASSET_OWNERSHIP_FORMAT,
            "project_id": project_id,
            "previous_manifest_sha256": ownership_manifest_digest,
            "previous_manifest_resource_id": (
                ownership_resource.resource_id
                if ownership_resource is not None
                else None
            ),
            "rule": (
                "Resolve selected resources using transport project_files and path_ref. "
                "Use original immutable input paths directly unless the models category requests copies. "
                "Record hashes only for app-owned copied assets. Remove an obsolete recorded asset only while its bytes "
                "still match the recorded hash; preserve and report conflicts."
            ),
        },
        "models": delivery_models,
    }
    index_bytes = _delivery_index_bytes(index_document)
    index_resource = DeliveryResource.from_bytes(
        data=index_bytes,
        semantic_role=MODEL_DEPLOYMENT_INDEX_SEMANTIC_ROLE,
        media_type="application/json",
        entity_kind="project",
        entity_id=project_id,
        original_name="model-delivery-index.json",
        availability="startup",
        necessity="required",
    )
    delivery = (
        index_resource,
        *((ownership_resource,) if ownership_resource is not None else ()),
        *file_resources,
    )
    _validate_delivery_resource_closure(index_document, delivery)
    return (*delivery, *relation_resources)


def _frozen_selector_payload(canonical, payload, artifact_root, project_id):
    module = next((item for item in payload.get("modules", ())
                   if item.get("module_id") == "selector.markup"), None)
    if module is None:
        return {}
    manifest = json.loads((canonical.parent / "snapshot-manifest.json").read_text("utf-8"))
    if manifest.get("project_id") != project_id or manifest["project"]["content_sha256"] != _sha256_file(canonical):
        raise ValueError("Frozen dataset relation project digest changed")
    inventory = {item["artifact_ref"]: item for item in manifest["artifacts"]}
    markup = _snapshot_document(artifact_root, inventory, module["artifact_ref"], module["content_sha256"])
    return _snapshot_document(artifact_root, inventory, markup["project_ref"], markup["project_digest"])


def _dataset_relation_resources(payload, artifact_root, project_id, delivered_model_ids):
    relations = []
    resolutions = {}
    for edge in payload.get("edges", ()):
        if edge.get("edge_type") != "dataset_model":
            continue
        relation = project_dataset_model_relation(edge)
        for role in ("source", "target"):
            endpoint = relation[role]
            if endpoint.get("kind") != "dataset_model":
                continue
            key = endpoint["dataset_id"], endpoint["task_ref"]
            if key not in resolutions:
                resolutions[key] = resolve_dataset_model(
                    artifact_root=artifact_root, dataset_id=key[0], task_ref=key[1],
                )
            resolution = dict(resolutions[key])
            if resolution["status"] == "model_selected" and resolution["model_id"] not in delivered_model_ids:
                raise ValueError("Primary dataset model changed during handoff")
            endpoint["resolution"] = resolution
        relations.append(relation)
    if not relations:
        return ()
    document = {
            "format": "screph.dataset-model-relation-index.v1",
            "project_id": project_id, "relations": relations,
            "rule": "Dataset endpoints identify training sources, not individual images. "
                    "Use only the selected primary model trained on that exact dataset and task. "
                    "Never substitute a model from another dataset. Unresolved relations are "
                    "design intent, not an executable model. Model assets require explicit opt-in.",
    }
    errors = contract_schema_errors("screph-dataset-model-relation-index-1.0.0.schema.json", document)
    if errors:
        raise ValueError("Invalid dataset-model relation index: " + "; ".join(errors))
    return (DeliveryResource.from_bytes(
        data=canonical_json_bytes(document),
        semantic_role="dataset_model_relation_index", media_type="application/json",
        entity_kind="project", entity_id=project_id,
        original_name="dataset-model-relations.json", availability="startup", necessity="required",
    ),)


def _opt_out_reconciliation_resource(
    project_id: str,
    *,
    ownership_manifest_digest: str | None,
    ownership_resource: DeliveryResource | None,
) -> tuple[DeliveryResource, ...]:
    """Tell the agent to remove only assets it recorded during an earlier handoff."""

    if ownership_manifest_digest is None:
        return ()
    if ownership_resource is None:
        raise ValueError("Ownership manifest digest has no immutable resource")
    index_document = {
        "format": MODEL_DELIVERY_INDEX_FORMAT,
        "project_id": project_id,
        "model_count": 0,
        "reconciliation": "remove_assets_recorded_by_agent_manifest",
        "resource_resolution": {
            "transport_ref": "transport.json",
            "join_key": "resource_id",
            "path_field": "path_ref",
        },
        "integration_ownership": {
            "agent_manifest_name": "screph-model-assets.json",
            "manifest_format": MODEL_ASSET_OWNERSHIP_FORMAT,
            "project_id": project_id,
            "previous_manifest_sha256": ownership_manifest_digest,
            "previous_manifest_resource_id": ownership_resource.resource_id,
            "rule": (
                "Remove a recorded model asset only if its current bytes match "
                "the manifest hash. Preserve and report changed, user-owned, or "
                "unrecorded files."
            ),
        },
        "models": [],
    }
    index_bytes = _delivery_index_bytes(index_document)
    delivery = (
        DeliveryResource.from_bytes(
            data=index_bytes,
            semantic_role=MODEL_DEPLOYMENT_INDEX_SEMANTIC_ROLE,
            media_type="application/json",
            entity_kind="project",
            entity_id=project_id,
            original_name="model-delivery-index.json",
            availability="startup",
            necessity="required",
        ),
        ownership_resource,
    )
    _validate_delivery_resource_closure(index_document, delivery)
    return delivery


def _ownership_manifest_snapshot(
    workspace_root: Path,
    *,
    project_id: str,
) -> tuple[bytes, str] | None:
    path = workspace_root / "screph-model-assets.json"
    if not path.exists():
        return None
    if not path.is_file() or path.is_symlink():
        raise ValueError("Model asset ownership manifest must be a regular file")
    if path.stat().st_size > _MAX_OWNERSHIP_MANIFEST_BYTES:
        raise ValueError("Model asset ownership manifest exceeds 1 MiB")
    raw = path.read_bytes()
    try:
        document = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as error:
        raise ValueError("Model asset ownership manifest is not valid UTF-8 JSON") from error
    errors = contract_schema_errors(
        MODEL_ASSET_OWNERSHIP_SCHEMA_RESOURCE,
        document,
    )
    if errors:
        raise ValueError(
            "Model asset ownership manifest is invalid: " + "; ".join(errors)
        )
    if document.get("project_id") != project_id:
        raise ValueError("Model asset ownership manifest belongs to another project")
    paths = [str(item["path"]) for item in document["assets"]]
    if len(paths) != len(set(paths)):
        raise ValueError("Model asset ownership manifest contains duplicate paths")
    return raw, "sha256:" + hashlib.sha256(raw).hexdigest()


def _ownership_manifest_resource(
    raw: bytes,
    *,
    project_id: str,
) -> DeliveryResource:
    return DeliveryResource.from_bytes(
        data=raw,
        semantic_role="ml_model_asset_ownership",
        media_type="application/json",
        entity_kind="project",
        entity_id=project_id,
        original_name="screph-model-assets.json",
        availability="on_demand",
        necessity="required",
    )


def _delivery_index_bytes(document: dict[str, object]) -> bytes:
    models = document.get("models")
    if not isinstance(models, list) or document.get("model_count") != len(models):
        raise ValueError("Model delivery index count differs from its model list")
    errors = contract_schema_errors(
        MODEL_DELIVERY_INDEX_SCHEMA_RESOURCE,
        document,
    )
    if errors:
        raise ValueError(
            "Model delivery index contract is invalid: " + "; ".join(errors)
        )
    _validate_delivery_index_semantics(document)
    return canonical_json_bytes(document)


def _validate_delivery_index_semantics(document: dict[str, object]) -> None:
    project_id = str(document["project_id"])
    ownership = dict(document["integration_ownership"])
    if ownership.get("project_id") != project_id:
        raise ValueError("Model delivery ownership belongs to another project")
    previous_digest = ownership.get("previous_manifest_sha256")
    previous_resource_id = ownership.get("previous_manifest_resource_id")
    if (previous_digest is None) != (previous_resource_id is None):
        raise ValueError(
            "Model delivery ownership digest and resource must be present together"
        )

    model_ids: set[str] = set()
    task_refs: set[str] = set()
    resource_ids: set[str] = set()
    required_names = {
        "candidate-model.json",
        "deployment.json",
        "evaluation-evidence.json",
        "model-card.json",
        "model.pt",
        "promoted-manifest.json",
    }
    for raw_model in document["models"]:
        model = dict(raw_model)
        model_id = str(model["model_id"])
        task_ref = str(model["task_ref"])
        if model_id in model_ids:
            raise ValueError("Model delivery index contains duplicate model ids")
        if task_ref in task_refs:
            raise ValueError("Model delivery index contains duplicate task slots")
        model_ids.add(model_id)
        task_refs.add(task_ref)

        by_name: dict[str, dict[str, object]] = {}
        by_id: dict[str, dict[str, object]] = {}
        for raw_resource in model["resources"]:
            resource = dict(raw_resource)
            name = str(resource["name"])
            resource_id = str(resource["resource_id"])
            if name in by_name:
                raise ValueError(
                    f"Model delivery contains duplicate resource name: {name}"
                )
            if resource_id in resource_ids:
                raise ValueError(
                    "Model delivery resource id is reused across model entries"
                )
            by_name[name] = resource
            by_id[resource_id] = resource
            resource_ids.add(resource_id)
        missing_names = sorted(required_names.difference(by_name))
        if missing_names:
            raise ValueError(
                "Model delivery closure is incomplete: " + ", ".join(missing_names)
            )
        deployment = by_id.get(str(model["deployment_resource_id"]))
        checkpoint = by_id.get(str(model["checkpoint_resource_id"]))
        if deployment is not by_name["deployment.json"]:
            raise ValueError(
                "Model deployment_resource_id does not identify deployment.json"
            )
        if checkpoint is not by_name["model.pt"]:
            raise ValueError(
                "Model checkpoint_resource_id does not identify model.pt"
            )
        if deployment["sha256_bytes"] != model["deployment_digest"]:
            raise ValueError("Model deployment resource digest linkage is invalid")
        if checkpoint["sha256_bytes"] != model["checkpoint_digest"]:
            raise ValueError("Model checkpoint resource digest linkage is invalid")


def _validate_delivery_resource_closure(
    index: dict[str, object],
    delivery: tuple[DeliveryResource, ...],
) -> None:
    actual = {resource.resource_id: resource for resource in delivery}
    if len(actual) != len(delivery):
        raise ValueError("Model delivery contains duplicate transport resources")
    index_resources = [
        resource
        for resource in delivery
        if resource.semantic_role == MODEL_DEPLOYMENT_INDEX_SEMANTIC_ROLE
    ]
    if len(index_resources) != 1:
        raise ValueError("Model delivery must contain exactly one index resource")

    expected: dict[str, tuple[str, int]] = {}
    for raw_model in index["models"]:
        for raw_resource in raw_model["resources"]:
            expected[str(raw_resource["resource_id"])] = (
                str(raw_resource["sha256_bytes"]),
                int(raw_resource["size_bytes"]),
            )
    ownership_id = index["integration_ownership"].get(
        "previous_manifest_resource_id"
    )
    if ownership_id is not None:
        ownership_resource = actual.get(str(ownership_id))
        if ownership_resource is None:
            raise ValueError("Model ownership resource is absent from transport")
        expected[str(ownership_id)] = (
            ownership_resource.sha256_bytes,
            ownership_resource.size_bytes,
        )
    actual_payload_ids = set(actual).difference(
        {index_resources[0].resource_id}
    )
    if actual_payload_ids != set(expected):
        raise ValueError("Model delivery index and transport resource sets differ")
    for resource_id, (digest, size) in expected.items():
        resource = actual[resource_id]
        if resource.sha256_bytes != digest or resource.size_bytes != size:
            raise ValueError(
                f"Model delivery resource metadata differs: {resource_id}"
            )


def _verify_frozen_model_source(
    *,
    canonical: Path,
    canonical_payload: dict[str, object],
    source_artifact_root: Path,
    project_id: str,
    include_dataset_sources: bool = False,
) -> Path | None:
    """Verify model closure directly in the frozen project, without staging."""

    snapshot_manifest_path = canonical.parent / "snapshot-manifest.json"
    snapshot_manifest = json.loads(snapshot_manifest_path.read_text("utf-8"))
    if (
        not isinstance(snapshot_manifest, dict)
        or snapshot_manifest.get("project_id") != project_id
        or not isinstance(snapshot_manifest.get("project"), dict)
        or not isinstance(snapshot_manifest.get("artifacts"), list)
    ):
        raise ValueError("Frozen project snapshot manifest is invalid")
    canonical_digest = _sha256_file(canonical)
    if snapshot_manifest["project"].get("content_sha256") != canonical_digest:
        raise ValueError("Frozen project document digest changed")
    inventory = {
        str(item.get("artifact_ref") or ""): dict(item)
        for item in snapshot_manifest["artifacts"]
        if isinstance(item, dict)
    }
    experiment_module = next(
        (
            item
            for item in canonical_payload.get("modules", ())
            if isinstance(item, dict)
            and item.get("module_id") == "experiments.catalog"
        ),
        None,
    )
    if experiment_module is None:
        return None
    catalog_ref = str(experiment_module.get("artifact_ref") or "")
    catalog_digest = str(experiment_module.get("content_sha256") or "")
    catalog = _snapshot_document(
        source_artifact_root,
        inventory,
        catalog_ref,
        catalog_digest,
    )
    require_valid_experiment_catalog(catalog)
    model_by_id = {
        str(item["model_id"]): item for item in catalog["models"]
    }
    selected: list[dict[str, object]] = []
    refs: dict[str, str] = {}
    for active in catalog["active_models"]:
        registration = model_by_id.get(str(active["model_id"]))
        if registration is None or (not include_dataset_sources and not registration["include_in_final_program"]):
            continue
        selected.append(registration)
        refs[str(active["pointer_ref"])] = str(active["pointer_digest"])
        refs[str(registration["manifest_ref"])] = str(
            registration["manifest_digest"]
        )
        refs[str(registration["application_profile_ref"])] = str(
            registration["application_profile_digest"]
        )
        registration_ref = Path(str(registration["manifest_ref"])).with_name(
            "registration.json"
        ).as_posix()
        registration_inventory = inventory.get(registration_ref)
        if registration_inventory is None:
            raise ValueError("Frozen model registration is absent")
        refs[registration_ref] = str(
            registration_inventory.get("content_sha256") or ""
        )
    if include_dataset_sources:
        # The resolver also needs inactive models to distinguish an untrained
        # dataset from one whose model is not currently primary.
        selected_ids = {item["model_id"] for item in selected}
        for registration in catalog["models"]:
            if registration["model_id"] in selected_ids:
                continue
            selected.append(registration)
            for ref_field, digest_field in (
                ("manifest_ref", "manifest_digest"),
                ("application_profile_ref", "application_profile_digest"),
            ):
                refs[str(registration[ref_field])] = str(registration[digest_field])
            registration_ref = Path(str(registration["manifest_ref"])).with_name("registration.json").as_posix()
            refs[registration_ref] = str(inventory[registration_ref]["content_sha256"])
    if not selected:
        return None

    declared_controls = {str(item["pointer_ref"]) for item in catalog["active_models"]}
    for registration in catalog["models"]:
        registration_ref = Path(str(registration["manifest_ref"])).with_name("registration.json").as_posix()
        declared_controls.add(registration_ref)
        for ref_field, digest_field in (
            ("manifest_ref", "manifest_digest"),
            ("application_profile_ref", "application_profile_digest"),
        ):
            refs[str(registration[ref_field])] = str(registration[digest_field])
    for active in catalog["active_models"]:
        pointer = _snapshot_document(
            source_artifact_root, inventory, str(active["pointer_ref"]), str(active["pointer_digest"]),
        )
        if pointer.get("model_id") != active["model_id"] or pointer.get("task_ref") != active["task_ref"]:
            raise ValueError("Frozen active model pointer disagrees with its catalog")

    for registration in selected:
        manifest = _snapshot_document(
            source_artifact_root,
            inventory,
            str(registration["manifest_ref"]),
            str(registration["manifest_digest"]),
        )
        for ref_field, digest_field in (
            ("model_card_ref", "model_card_digest"),
            ("checkpoint_ref", "checkpoint_digest"),
            ("evaluation_evidence_ref", "evaluation_evidence_digest"),
            ("source_candidate_ref", "source_candidate_digest"),
        ):
            refs[str(manifest[ref_field])] = str(manifest[digest_field])
        candidate = _snapshot_document(
            source_artifact_root,
            inventory,
            str(manifest["source_candidate_ref"]),
            str(manifest["source_candidate_digest"]),
        )
        refs[str(candidate["metrics_ref"])] = str(candidate["metrics_digest"])
        if include_dataset_sources:
            card = _snapshot_document(source_artifact_root, inventory,
                str(manifest["model_card_ref"]), str(manifest["model_card_digest"]))
            refs[str(card["dataset_version_ref"])] = str(card["dataset_version_digest"])

    for artifact_ref, expected_digest in sorted(refs.items()):
        _snapshot_file(source_artifact_root, inventory, artifact_ref, expected_digest)
    # The catalog reader scans registrations/pointers. Every such control input
    # must be present in the frozen inventory, including inactive models.
    controls = [*(source_artifact_root / "models" / "promoted").glob("*/registration.json"),
                *(source_artifact_root / "models").glob("active-*.json")]
    for control in controls:
        ref = control.relative_to(source_artifact_root).as_posix()
        if ref not in declared_controls:
            raise ValueError("Frozen model control input was not declared by its catalog")
        entry = inventory.get(ref)
        if entry is None:
            raise ValueError("Frozen model control input is absent from snapshot inventory")
        _snapshot_file(source_artifact_root, inventory, ref, str(entry.get("content_sha256") or ""))
    return source_artifact_root


def _snapshot_document(
    source_root: Path,
    inventory: dict[str, dict[str, object]],
    artifact_ref: str,
    expected_digest: str,
) -> dict[str, object]:
    source = _snapshot_file(
        source_root,
        inventory,
        artifact_ref,
        expected_digest,
    )
    document = json.loads(source.read_text("utf-8"))
    if not isinstance(document, dict):
        raise ValueError(f"Frozen artifact is not an object: {artifact_ref}")
    return document


def _snapshot_file(
    source_root: Path,
    inventory: dict[str, dict[str, object]],
    artifact_ref: str,
    expected_digest: str,
) -> Path:
    relative = Path(str(artifact_ref))
    if relative.is_absolute() or relative.drive or ".." in relative.parts:
        raise ValueError("Frozen artifact ref is unsafe")
    entry = inventory.get(relative.as_posix())
    if (
        entry is None
        or entry.get("content_sha256") != expected_digest
        or entry.get("snapshot_path") != f"artifacts/{relative.as_posix()}"
    ):
        raise ValueError(f"Frozen artifact inventory differs: {artifact_ref}")
    source = (source_root / relative).resolve(strict=True)
    if (
        not source.is_relative_to(source_root)
        or not source.is_file()
        or source.is_symlink()
        or source.stat().st_size != entry.get("size_bytes")
        or _sha256_file(source) != expected_digest
    ):
        raise ValueError(f"Frozen artifact changed: {artifact_ref}")
    return source


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with Path(path).open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return "sha256:" + digest.hexdigest()


__all__ = [
    "MODEL_DELIVERY_INDEX_FORMAT",
    "MODEL_DELIVERY_INDEX_SCHEMA_RESOURCE",
    "MODEL_ASSET_OWNERSHIP_FORMAT",
    "MODEL_ASSET_OWNERSHIP_SCHEMA_RESOURCE",
    "build_active_model_delivery_resources",
]
