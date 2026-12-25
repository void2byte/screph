"""Read-only catalog projection for a saved canonical Selector project."""

from __future__ import annotations

from dataclasses import replace
import json
from pathlib import Path

from ide_interaction.codegen.navigation.contracts import ObjectCatalog, ObjectNode, ObjectRef
from screen_selector.selector.application.code_navigation_projection import (
    dataset_binding_value,
    object_value,
    object_properties,
)
from screen_selector.selector.persistence.project_location import (
    read_project_document,
    resolve_project_location,
)

_LEARNING_TASKS = (
    "classification.single_label.v1",
    "detection.axis_aligned_boxes.v1",
    "segmentation.instance_masks.v1",
)


class CatalogBuilder:
    def __init__(self, project_id: str) -> None:
        self.project_id = project_id
        self.nodes: dict[str, ObjectNode] = {}
        self.issues: list[str] = []

    def ref(self, kind: str, object_id: object, revision: object = "") -> ObjectRef:
        return ObjectRef(
            self.project_id,
            kind,
            str(object_id or "").strip(),
            str(revision or "").strip(),
        )

    def add(self, node: ObjectNode) -> ObjectNode:
        previous = self.nodes.get(node.key)
        if previous is None:
            self.nodes[node.key] = node
            return node
        aliases = tuple(dict.fromkeys((*previous.aliases, *node.aliases)))
        related = tuple(dict.fromkeys((*previous.related_keys, *node.related_keys)))
        self.nodes[node.key] = replace(
            previous,
            label=(
                node.label
                if (not previous.label or previous.label == previous.ref.object_id)
                else previous.label
            ),
            parent_key=previous.parent_key or node.parent_key,
            aliases=aliases,
            detail=previous.detail or node.detail,
            can_reveal=previous.can_reveal or node.can_reveal,
            related_keys=related,
        )
        return self.nodes[node.key]

    def issue(self, text: object) -> None:
        normalized = str(text or "").strip()
        if normalized and normalized not in self.issues:
            self.issues.append(normalized)

    def catalog(self, *, revision: str) -> ObjectCatalog:
        return ObjectCatalog(
            self.project_id,
            tuple(self.nodes.values()),
            revision,
            tuple(self.issues),
        )


def load_project_catalog(entry_path: str | Path) -> ObjectCatalog:
    """Read only the current canonical project and owner-managed artifacts."""

    location = resolve_project_location(entry_path)
    payload, document_digest = read_project_document(location.canonical_path)
    project_info = payload.get("project_info")
    project_id = (
        str(project_info.get("project_id") or "").strip()
        if isinstance(project_info, dict)
        else ""
    )
    if not project_id:
        raise ValueError("Canonical Selector project has no project_id")
    builder = CatalogBuilder(project_id)
    _add_selector_nodes(builder, payload)
    _add_cv_nodes(builder, payload, location.canonical_path)
    from .code_navigation_sources import add_owned_sources
    add_owned_sources(builder, payload, location.canonical_path)
    add_learning_nodes(builder, project_id)
    return builder.catalog(revision=document_digest)


def _mapping_rows(payload: dict, key: str, builder: CatalogBuilder) -> list[dict]:
    value = payload.get(key, [])
    if not isinstance(value, list):
        builder.issue(f"{key}: expected an array")
        return []
    return [item for item in value if isinstance(item, dict)]


def _add_selector_nodes(builder: CatalogBuilder, payload: dict) -> None:
    add_selector_objects(
        builder,
        _mapping_rows(payload, "gui_elements", builder),
        _mapping_rows(payload, "image_features", builder),
        _mapping_rows(payload, "edges", builder),
    )


def _enum_text(value: object) -> str:
    return str(getattr(value, "value", value) or "").strip()


def add_selector_objects(
    builder: CatalogBuilder,
    elements,
    features,
    edges,
) -> None:
    """Project one authoritative current Selector graph without Qt dependencies."""

    elements = tuple(elements or ())
    features = tuple(features or ())
    edges = tuple(edges or ())
    element_by_numeric: dict[str, object] = {}
    uuid_by_numeric: dict[str, str] = {}
    dataset_bindings: dict[str, dict] = {}

    for item in elements:
        numeric_id = str(object_value(item, "id", "") or "").strip()
        uuid_value = str(object_value(item, "uuid_val", "") or "").strip()
        if not numeric_id or not uuid_value:
            builder.issue("gui_elements: skipped an element without id/uuid_val")
            continue
        element_by_numeric[numeric_id] = item
        uuid_by_numeric[numeric_id] = uuid_value
        try:
            binding = dataset_binding_value(item)
        except (TypeError, ValueError) as error:
            builder.issue(f"gui_elements:{numeric_id}: invalid dataset binding: {error}")
            binding = None
        if binding is not None:
            dataset_bindings[binding["dataset_id"]] = binding

    for edge in edges:
        relation = object_properties(edge).get("dataset_model", {})
        snapshots = relation.get("endpoints", {}) if isinstance(relation, dict) else {}
        if not isinstance(snapshots, dict):
            continue
        for binding in snapshots.values():
            if not isinstance(binding, dict):
                continue
            try:
                normalized = dataset_binding_value(
                    {"properties": {"learning_dataset": binding}}
                )
            except (TypeError, ValueError) as error:
                builder.issue(f"edges: invalid dataset endpoint: {error}")
                continue
            if normalized is not None:
                dataset_bindings[normalized["dataset_id"]] = normalized

    dataset_nodes: dict[str, ObjectNode] = {}
    for dataset_id, binding in sorted(dataset_bindings.items()):
        ref = builder.ref("dataset", dataset_id)
        dataset_nodes[dataset_id] = builder.add(
            ObjectNode(
                ref,
                str(binding.get("name") or dataset_id),
                aliases=(f"dataset:{dataset_id}", f"learning_dataset:{dataset_id}"),
                detail=str(binding.get("task_ref") or ""),
            )
        )

    element_nodes: dict[str, ObjectNode] = {}
    for numeric_id, item in element_by_numeric.items():
        uuid_value = uuid_by_numeric[numeric_id]
        parent_key = ""
        try:
            binding = dataset_binding_value(item)
        except (TypeError, ValueError):
            binding = None
        if binding is not None and binding["dataset_id"] in dataset_nodes:
            parent_key = dataset_nodes[binding["dataset_id"]].key
        else:
            parent_numeric = str(object_value(item, "parent_id", "") or "").strip()
            parent_uuid = uuid_by_numeric.get(parent_numeric)
            if parent_uuid:
                parent_key = builder.ref("element", parent_uuid).key
        label = str(
            object_value(item, "name", "")
            or object_value(item, "display_id", "")
            or numeric_id
        ).strip()
        ref = builder.ref("element", uuid_value)
        element_nodes[numeric_id] = builder.add(
            ObjectNode(
                ref,
                label,
                parent_key,
                aliases=(f"gui_elements:{numeric_id}", f"element:{numeric_id}"),
                detail=f"ID {numeric_id}",
            )
        )

    feature_nodes: dict[str, ObjectNode] = {}
    for item in features:
        feature_id = str(object_value(item, "id", "") or "").strip()
        if not feature_id:
            builder.issue("image_features: skipped a feature without id")
            continue
        owner_id = str(object_value(item, "owner_element_id", "") or "").strip()
        parent = element_nodes.get(owner_id)
        label = str(
            object_value(item, "name", "")
            or object_value(item, "display_id", "")
            or feature_id
        ).strip()
        ref = builder.ref("feature", feature_id)
        feature_nodes[feature_id] = builder.add(
            ObjectNode(
                ref,
                label,
                parent.key if parent else "",
                aliases=(f"image_features:{feature_id}", f"feature:{feature_id}"),
                detail=_enum_text(object_value(item, "kind", "")),
            )
        )

    for item in edges:
        edge_id = str(object_value(item, "id", "") or "").strip()
        if not edge_id:
            builder.issue("edges: skipped a relation without id")
            continue
        related = []
        for endpoint in (
            object_value(item, "source", None),
            object_value(item, "target", None),
        ):
            if endpoint is None:
                continue
            kind = _enum_text(object_value(endpoint, "kind", ""))
            identity = str(object_value(endpoint, "id", "") or "").strip()
            node = (
                element_nodes.get(identity)
                if kind == "element"
                else feature_nodes.get(identity)
                if kind == "feature"
                else dataset_nodes.get(identity)
                if kind == "dataset_model"
                else None
            )
            if node is not None:
                related.append(node.key)
        ref = builder.ref("edge", edge_id)
        builder.add(
            ObjectNode(
                ref,
                str(
                    object_value(item, "description", "")
                    or _enum_text(object_value(item, "edge_type", ""))
                    or edge_id
                ),
                aliases=(f"edges:{edge_id}", f"edge:{edge_id}"),
                detail=_enum_text(object_value(item, "edge_type", "")),
                related_keys=tuple(related),
            )
        )


def _add_cv_nodes(
    builder: CatalogBuilder,
    payload: dict,
    canonical_path: Path,
) -> None:
    manifest_ref = str(payload.get("cv_result_manifest_path") or "").strip()
    if not manifest_ref:
        return
    try:
        from screen_selector.selector.persistence.project_cv_store import (
            load_result_manifest,
        )

        manifest_index = load_result_manifest(str(canonical_path.parent), manifest_ref)
    except Exception as error:
        builder.issue(f"CV result manifest: {error}")
        return
    if manifest_index is None:
        builder.issue("CV result manifest is unavailable")
        return
    artifact_store = None
    artifact_root_ref = str(payload.get("artifact_root") or "").strip()
    if artifact_root_ref:
        try:
            from project_core import ArtifactStore
            from screen_selector.selector.persistence.project_location import (
                safe_project_path,
            )

            project_root = canonical_path.parent.resolve()
            artifact_root = safe_project_path(project_root / artifact_root_ref)
            if not artifact_root.is_relative_to(project_root) or artifact_root == project_root:
                raise ValueError("CV artifacts must belong to this project")
            artifact_store = ArtifactStore(artifact_root)
        except (OSError, ValueError, TypeError) as error:
            builder.issue(f"CV artifact root: {error}")
    selections = manifest_index.selections_by_id
    numeric_aliases = {
        alias.removeprefix("gui_elements:"): node
        for node in builder.nodes.values()
        for alias in node.aliases
        if alias.startswith("gui_elements:")
    }
    for run in manifest_index.manifest.cv_runs:
        run_id = str(run.run_id or "").strip()
        if not run_id:
            builder.issue("CV result manifest contains a run without run_id")
            continue
        selection = selections.get(run.selection_id)
        parent = (
            numeric_aliases.get(str(getattr(selection, "element_id", "") or ""))
            if selection is not None
            else None
        )
        run_ref = builder.ref("cv_run", run_id)
        run_node = builder.add(
            ObjectNode(
                run_ref,
                str(run.method_key or run.run_kind or run_id),
                parent.key if parent else "",
                aliases=(f"run:{run_id}", f"cv_run:{run_id}"),
                detail=str(run.status or "saved CV result"),
                can_reveal=False,
                related_keys=((parent.key,) if parent else ()),
            )
        )
        assets = tuple(run.outputs.assets or ())
        output_assets: dict[str, dict[tuple[str, str], object]] = {}

        def bind_output(output_key: object, asset: object) -> None:
            key = str(output_key or "").strip()
            artifact_ref = str(getattr(asset, "artifact_ref", "") or "").strip()
            kind = str(
                getattr(asset, "kind", "") or getattr(asset, "role", "") or ""
            ).strip().lower()
            if key and artifact_ref:
                output_assets.setdefault(key, {})[(artifact_ref, kind)] = asset

        for asset in assets:
            metadata = asset.metadata if isinstance(asset.metadata, dict) else {}
            bind_output(metadata.get("output_key"), asset)

        # Standard refs are reconstructed by the result-store owner from the
        # saved asset list. A compiler output key is attached only when the
        # persisted binding and outcome agree and exactly one asset owns that
        # standard ref. This is the durable result:mask -> mask.png bridge;
        # asset kind or presentation step_ref alone is not such a binding.
        compiled_keys = _compiled_standard_output_keys(
            builder,
            run,
            artifact_store,
        )
        standard = getattr(run.outputs, "standard", None)
        for kind, output_key in compiled_keys.items():
            standard_ref = str(
                getattr(standard, f"{kind}_ref", "") if standard is not None else ""
            ).strip()
            if not standard_ref:
                continue
            matches = [
                asset
                for asset in assets
                if str(getattr(asset, "artifact_ref", "") or "").strip()
                == standard_ref
                and str(
                    getattr(asset, "kind", "")
                    or getattr(asset, "role", "")
                    or ""
                ).strip().lower()
                == kind
            ]
            if len(matches) != 1:
                builder.issue(
                    f"CV run {run_id}: standard {kind!r} ref does not identify "
                    "exactly one output asset"
                )
                continue
            bind_output(output_key, matches[0])

        for output_key, candidates in sorted(output_assets.items()):
            if len(candidates) != 1:
                builder.issue(
                    f"CV run {run_id}: ambiguous exact output key {output_key!r}"
                )
                continue
            asset = next(iter(candidates.values()))
            object_id = json.dumps(
                [run_id, output_key], ensure_ascii=False, separators=(",", ":")
            )
            output_ref = builder.ref("cv_output", object_id)
            builder.add(
                ObjectNode(
                    output_ref,
                    str(asset.kind or output_key),
                    run_node.key,
                    aliases=(f"output:{run_id}:{output_key}",),
                    detail=str(asset.artifact_ref or ""),
                    can_reveal=False,
                    related_keys=(run_node.key,),
                )
            )


def _compiled_standard_output_keys(builder: CatalogBuilder, run, artifact_store) -> dict[str, str]:
    """Return standard kind -> compiler key from one verified metrics snapshot."""

    metrics_ref = str(getattr(run, "metrics_ref", "") or "").strip()
    if artifact_store is None or not metrics_ref:
        return {}
    run_id = str(getattr(run, "run_id", "") or "").strip()
    try:
        before = artifact_store.current_digest(metrics_ref)
        metrics = artifact_store.load_json(metrics_ref)
        after = artifact_store.current_digest(metrics_ref)
        if not before or before != after:
            raise ValueError("CV metrics changed during navigation indexing")
    except (OSError, ValueError, TypeError, KeyError) as error:
        builder.issue(f"CV output binding {run_id}: {error}")
        return {}
    if not isinstance(metrics, dict):
        return {}
    binding = metrics.get("compiled_result_binding")
    outcome = metrics.get("compiled_result_outcome")
    if not isinstance(binding, dict) or not isinstance(outcome, dict):
        return {}
    declared_rows = binding.get("payloads")
    outcome_rows = outcome.get("payloads")
    if not isinstance(declared_rows, list) or not isinstance(outcome_rows, list):
        return {}
    declared_by_key: dict[str, dict] = {}
    for value in declared_rows:
        if not isinstance(value, dict):
            return {}
        key = str(value.get("key") or "").strip()
        if not key or key in declared_by_key:
            builder.issue(f"CV run {run_id}: compiled output keys are ambiguous")
            return {}
        declared_by_key[key] = dict(value)
    outcome_by_key: dict[str, dict] = {}
    for value in outcome_rows:
        if not isinstance(value, dict):
            return {}
        key = str(value.get("key") or "").strip()
        if not key or key in outcome_by_key:
            builder.issue(f"CV run {run_id}: compiled output outcomes are ambiguous")
            return {}
        outcome_by_key[key] = dict(value)
    if set(declared_by_key) != set(outcome_by_key):
        builder.issue(f"CV run {run_id}: compiled output binding and outcome disagree")
        return {}
    by_kind: dict[str, list[str]] = {}
    for key, declared in declared_by_key.items():
        actual = dict(outcome_by_key[key])
        state = str(actual.pop("state", "") or "").strip()
        if actual != declared or state not in {"present", "empty"}:
            continue
        if str(declared.get("channel") or "").strip() != "result":
            continue
        kind = str(declared.get("kind") or "").strip().lower()
        if kind in {"mask", "grayscale", "cutout"}:
            by_kind.setdefault(kind, []).append(key)
    result: dict[str, str] = {}
    for kind, keys in by_kind.items():
        if len(keys) == 1:
            result[kind] = keys[0]
        else:
            builder.issue(
                f"CV run {run_id}: multiple compiled result keys claim {kind!r}"
            )
    return result


def _managed_learning_scope(project_id: str) -> Path | None:
    try:
        from project_core import ProjectPathService
        from utils.app_paths import get_runtime_file

        root = (
            ProjectPathService(get_runtime_file()).managed_projects_root
            / f"project-{project_id}"
            / "learning"
        )
        return root.resolve(strict=True) if root.is_dir() else None
    except (OSError, ValueError):
        return None


def load_dataset_version_manifest(
    project_id: str,
    object_ref: ObjectRef,
    *,
    scope_root: Path | None = None,
) -> dict:
    """Load one exact owner-managed DatasetVersion after digest validation."""

    if (
        object_ref.project_id != str(project_id or "").strip()
        or object_ref.kind != "dataset_version"
        or not object_ref.revision
    ):
        raise ValueError("DatasetVersion reference is incomplete or belongs elsewhere")
    scope = scope_root or _managed_learning_scope(project_id)
    artifacts_root = scope / "artifacts" if scope is not None else None
    if artifacts_root is None or not artifacts_root.is_dir():
        raise FileNotFoundError("Learning artifact scope is unavailable")

    from learning_data.contracts import require_valid_dataset_version
    from project_core import ArtifactStore

    artifacts = ArtifactStore(artifacts_root.resolve(strict=True))
    matches: list[tuple[str, dict, str]] = []
    for path in sorted((artifacts_root / "datasets").glob("*/versions/*/manifest.json")):
        artifact_ref = path.relative_to(artifacts_root).as_posix()
        manifest = artifacts.load_json(artifact_ref)
        if str(manifest.get("version_id") or "") != object_ref.object_id:
            continue
        require_valid_dataset_version(manifest)
        digest = str(artifacts.current_digest(artifact_ref) or "")
        matches.append((artifact_ref, manifest, digest))
    if not matches:
        raise FileNotFoundError("DatasetVersion manifest was not found")
    exact = [item for item in matches if item[2] == object_ref.revision]
    if len(exact) != 1:
        raise ValueError("DatasetVersion digest changed or identity is ambiguous")
    return exact[0][1]


def add_learning_nodes(
    builder: CatalogBuilder,
    project_id: str,
    *,
    scope_root: Path | None = None,
) -> None:
    scope = scope_root or _managed_learning_scope(project_id)
    if scope is None or not scope.is_dir():
        return
    artifacts_root = scope / "artifacts"
    datasets_root = scope / "datasets"
    dataset_nodes = {
        node.ref.object_id: node
        for node in builder.nodes.values()
        if node.ref.kind == "dataset" and not node.ref.revision
    }
    if datasets_root.is_dir():
        from learning_data import inspect_dataset_draft

        for database in sorted(datasets_root.glob("*/draft.sqlite3")):
            try:
                draft = inspect_dataset_draft(database)
                ref = builder.ref("dataset", draft.draft_id)
                dataset_nodes[draft.draft_id] = builder.add(
                    ObjectNode(
                        ref,
                        draft.name,
                        aliases=(
                            f"dataset:{draft.draft_id}",
                            f"learning_dataset:{draft.draft_id}",
                        ),
                        detail=f"{draft.task_ref} · revision {draft.revision}",
                    )
                )
            except Exception as error:
                builder.issue(f"Learning dataset {database.parent.name}: {error}")
    if not artifacts_root.is_dir():
        return
    from learning_data.contracts import require_valid_dataset_version
    from project_core import ArtifactStore

    artifacts = ArtifactStore(artifacts_root.resolve(strict=True))
    version_by_ref: dict[str, ObjectNode] = {}
    for path in sorted((artifacts_root / "datasets").glob("*/versions/*/manifest.json")):
        try:
            artifact_ref = path.relative_to(artifacts_root).as_posix()
            digest = artifacts.current_digest(artifact_ref)
            if digest is None:
                raise ValueError("version manifest disappeared")
            manifest = artifacts.load_json(artifact_ref)
            require_valid_dataset_version(manifest)
            dataset_id = str(manifest["dataset_id"])
            version_id = str(manifest["version_id"])
            dataset_node = dataset_nodes.get(dataset_id)
            ref = builder.ref("dataset_version", version_id, digest)
            node = builder.add(
                ObjectNode(
                    ref,
                    version_id,
                    dataset_node.key if dataset_node else "",
                    aliases=(
                        f"dataset_version:{version_id}",
                        f"version:{version_id}",
                        artifact_ref,
                    ),
                    detail=str(manifest.get("created_at") or artifact_ref),
                    related_keys=((dataset_node.key,) if dataset_node else ()),
                )
            )
            version_by_ref[artifact_ref] = node
        except Exception as error:
            builder.issue(f"Learning DatasetVersion {path.name}: {error}")

    from training_experiments import load_promoted_model_catalog

    for task_ref in _LEARNING_TASKS:
        try:
            catalog = load_promoted_model_catalog(artifacts_root, task_ref=task_ref)
        except Exception as error:
            builder.issue(f"Promoted models ({task_ref}): {error}")
            continue
        for model in catalog.models:
            parent = None
            try:
                manifest = artifacts.load_json(model.manifest_ref)
                parent = version_by_ref.get(
                    str(manifest.get("dataset_version_ref") or "")
                )
            except Exception as error:
                builder.issue(f"Promoted model {model.model_id}: {error}")
            detail_parts = [task_ref, model.evaluation_status]
            if model.is_active:
                detail_parts.append("active")
            ref = builder.ref("model", model.model_id, model.manifest_digest)
            builder.add(
                ObjectNode(
                    ref,
                    model.name,
                    parent.key if parent else "",
                    aliases=(
                        f"model:{model.model_id}",
                        f"promoted_model:{model.model_id}",
                    ),
                    detail=" · ".join(filter(None, detail_parts)),
                    related_keys=((parent.key,) if parent else ()),
                )
            )
__all__ = [
    "CatalogBuilder",
    "add_learning_nodes",
    "add_selector_objects",
    "load_dataset_version_manifest",
    "load_project_catalog",
]
