"""Fail-closed persistence and codegen handoff for applied CV recipes.

This module is deliberately Qt-free.  Runtime/UI code may create a recipe, but
result persistence, project round-tripping and code generation all consume the
same immutable graph defined in :mod:`execution_recipe`.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
import hashlib
from typing import Any, Mapping

from screen_selector.cv.result_store.contracts import ConfigSnapshot
from screen_selector.cv.result_store.execution_recipe import CVExecutionRecipeEdge, CVExecutionRecipeGraph


class CVRecipePersistenceError(RuntimeError):
    """Raised when a result cannot prove which recipe produced its pixels."""


class CVReproducibilityStatus(StrEnum):
    REPRODUCIBLE = "reproducible"
    RECONSTRUCTED_LEGACY = "reconstructed_legacy"
    LINEAGE_UNKNOWN = "lineage_unknown"
    NON_REPRODUCIBLE = "non_reproducible"


def _validated_recipe(payload: Mapping[str, Any] | None) -> CVExecutionRecipeGraph:
    if not isinstance(payload, Mapping) or not payload:
        raise CVRecipePersistenceError("execution recipe graph is missing")
    try:
        return CVExecutionRecipeGraph.from_dict(payload)
    except Exception as exc:
        raise CVRecipePersistenceError(f"invalid execution recipe graph: {exc}") from exc


def _verify_recipe_resource_artifacts(store: Any, recipe: CVExecutionRecipeGraph) -> None:
    resources = {
        item.artifact_ref: item
        for item in (
            *recipe.resources,
            *(
                resource
                for node in recipe.nodes
                for step in node.steps
                for resource in step.resources
            ),
        )
        if item.artifact_ref
    }
    for artifact_ref, resource in resources.items():
        try:
            payload = store.read_bytes(artifact_ref)
        except Exception as exc:
            raise CVRecipePersistenceError(
                f"execution recipe resource is unavailable: {artifact_ref}"
            ) from exc
        actual = hashlib.sha256(payload).hexdigest()
        expected = str(resource.content_hash).removeprefix("sha256:")
        if expected and actual != expected:
            raise CVRecipePersistenceError(
                f"execution recipe resource hash mismatch: {artifact_ref}"
            )


def _node_dependencies(recipe: CVExecutionRecipeGraph) -> dict[str, set[str]]:
    node_ids = {node.node_id for node in recipe.nodes}
    dependencies = {
        node.node_id: {item for item in node.input_ids if item in node_ids}
        for node in recipe.nodes
    }
    for edge in recipe.edges:
        dependencies[edge.target_node_id].add(edge.source_node_id)
    return dependencies


def topological_recipe_node_ids(recipe: CVExecutionRecipeGraph) -> tuple[str, ...]:
    """Return a stable topological order, preserving recipe order on ties."""

    dependencies = _node_dependencies(recipe)
    ordered: list[str] = []
    pending = [node.node_id for node in recipe.nodes]
    while pending:
        ready = [
            node_id
            for node_id in pending
            if dependencies[node_id].issubset(ordered)
        ]
        if not ready:
            raise CVRecipePersistenceError("execution recipe graph contains a cycle")
        for node_id in ready:
            ordered.append(node_id)
            pending.remove(node_id)
    return tuple(ordered)


def terminal_recipe_node_id(recipe: CVExecutionRecipeGraph) -> str:
    dependencies = _node_dependencies(recipe)
    referenced = {item for values in dependencies.values() for item in values}
    terminals = [node.node_id for node in recipe.nodes if node.node_id not in referenced]
    if len(terminals) != 1:
        raise CVRecipePersistenceError(
            "execution recipe must have exactly one terminal output node"
        )
    if recipe.root_node_id and recipe.root_node_id != terminals[0]:
        raise CVRecipePersistenceError(
            "execution recipe root_node_id does not match graph topology"
        )
    return terminals[0]


def prepare_config_snapshot_for_persistence(
    payload: Mapping[str, Any] | ConfigSnapshot | None,
    *,
    legacy_reason: str = "",
) -> ConfigSnapshot:
    """Validate and normalize the snapshot before any completed run is published.

    Recipe-bearing snapshots become schema v2 and are reproducible.  Recipe-less
    inputs remain readable as explicit schema-v1 legacy records; a caller cannot
    label such a record reproducible or schema-v2.
    """

    if isinstance(payload, ConfigSnapshot):
        snapshot = ConfigSnapshot.from_dict(payload.to_dict())
    else:
        snapshot = ConfigSnapshot.from_dict(dict(payload or {}))

    recipe_payload = dict(snapshot.execution_recipe_graph or {})
    if not recipe_payload:
        if (
            str(snapshot.reproducibility_status or "")
            == CVReproducibilityStatus.REPRODUCIBLE.value
            or int(snapshot.schema_version or 1) >= 2
        ):
            raise CVRecipePersistenceError(
                "new-schema/reproducible CV result is missing its execution recipe"
            )
        snapshot.schema_version = 1
        snapshot.execution_recipe_hash = ""
        snapshot.root_recipe_node_id = ""
        snapshot.lineage_refs = {}
        legacy_status = str(snapshot.reproducibility_status or "")
        if legacy_status not in {
            CVReproducibilityStatus.RECONSTRUCTED_LEGACY.value,
            CVReproducibilityStatus.LINEAGE_UNKNOWN.value,
            CVReproducibilityStatus.NON_REPRODUCIBLE.value,
        }:
            legacy_status = CVReproducibilityStatus.LINEAGE_UNKNOWN.value
        snapshot.reproducibility_status = legacy_status
        if legacy_reason:
            metadata = dict(snapshot.metadata or {})
            metadata["reproducibility_reason"] = str(legacy_reason)
            snapshot.metadata = metadata
        return snapshot

    recipe = _validated_recipe(recipe_payload)
    declared_hash = str(snapshot.execution_recipe_hash or "")
    if declared_hash and declared_hash != recipe.recipe_hash:
        raise CVRecipePersistenceError(
            "config snapshot execution_recipe_hash does not match its recipe"
        )
    snapshot.schema_version = max(2, int(snapshot.schema_version or 1))
    snapshot.execution_recipe_graph = recipe.to_dict()
    snapshot.execution_recipe_hash = recipe.recipe_hash
    recipe_status = str(
        dict(recipe.reproducibility or {}).get("status")
        or "non_reproducible"
    )
    if recipe_status not in {
        CVReproducibilityStatus.REPRODUCIBLE.value,
        CVReproducibilityStatus.NON_REPRODUCIBLE.value,
    }:
        raise CVRecipePersistenceError(
            f"unsupported recipe reproducibility status: {recipe_status}"
        )
    snapshot.reproducibility_status = recipe_status
    snapshot.root_recipe_node_id = terminal_recipe_node_id(recipe)
    snapshot.lineage_refs = recipe.lineage.to_dict()
    return snapshot


def write_verified_recipe_artifact(
    store: Any,
    artifact_ref: str,
    snapshot: Mapping[str, Any] | ConfigSnapshot,
    *,
    producer: str,
):
    """Write an exact recipe artifact and verify the stored bytes by reading it back."""

    prepared = prepare_config_snapshot_for_persistence(snapshot)
    if not prepared.execution_recipe_graph:
        return prepared, None
    recipe = _validated_recipe(prepared.execution_recipe_graph)
    _verify_recipe_resource_artifacts(store, recipe)
    record = store.write_json(
        artifact_ref,
        recipe.to_dict(),
        producer=producer,
        metadata={
            "json_role": "cv_execution_recipe",
            "recipe_hash": recipe.recipe_hash,
            "schema_version": int(recipe.schema_version),
        },
    )
    try:
        restored = _validated_recipe(store.load_json(artifact_ref))
    except Exception as exc:
        raise CVRecipePersistenceError(
            f"execution recipe artifact readback failed: {exc}"
        ) from exc
    if restored.recipe_hash != recipe.recipe_hash:
        raise CVRecipePersistenceError(
            "execution recipe artifact changed during write/readback"
        )
    return prepared, record


def write_verified_config_snapshot(
    store: Any,
    artifact_ref: str,
    snapshot: Mapping[str, Any] | ConfigSnapshot,
    *,
    producer: str,
):
    """Write/read a config snapshot and verify its recipe binding fields."""

    prepared = prepare_config_snapshot_for_persistence(snapshot)
    record = store.write_json(
        artifact_ref,
        prepared.to_dict(),
        producer=producer,
        metadata={
            "json_role": "cv_config_snapshot",
            "execution_recipe_hash": prepared.execution_recipe_hash,
            "reproducibility_status": prepared.reproducibility_status,
        },
    )
    try:
        restored = prepare_config_snapshot_for_persistence(
            store.load_json(artifact_ref)
        )
    except Exception as exc:
        raise CVRecipePersistenceError(
            f"config snapshot readback failed: {exc}"
        ) from exc
    binding = (
        int(prepared.schema_version),
        prepared.execution_recipe_hash,
        prepared.reproducibility_status,
        prepared.root_recipe_node_id,
        prepared.lineage_refs,
        prepared.execution_recipe_graph,
    )
    restored_binding = (
        int(restored.schema_version),
        restored.execution_recipe_hash,
        restored.reproducibility_status,
        restored.root_recipe_node_id,
        restored.lineage_refs,
        restored.execution_recipe_graph,
    )
    if restored_binding != binding:
        raise CVRecipePersistenceError(
            "config snapshot changed during write/readback"
        )
    return prepared, record


def load_verified_recipe_artifact(
    store: Any,
    artifact_ref: str,
    *,
    expected_hash: str = "",
) -> CVExecutionRecipeGraph:
    try:
        recipe = _validated_recipe(store.load_json(artifact_ref))
    except Exception as exc:
        if isinstance(exc, CVRecipePersistenceError):
            raise
        raise CVRecipePersistenceError(
            f"execution recipe artifact could not be loaded: {exc}"
        ) from exc
    if expected_hash and recipe.recipe_hash != str(expected_hash):
        raise CVRecipePersistenceError("execution recipe artifact hash mismatch")
    _verify_recipe_resource_artifacts(store, recipe)
    return recipe


def _verify_compiled_result_outcome(
    store: Any,
    run: Any,
    recipe: CVExecutionRecipeGraph,
) -> None:
    declared = dict(
        recipe.declared_output_contract.get(
            "compiled_result_binding"
        )
        or {}
    )
    if not declared:
        return
    metrics_ref = str(getattr(run, "metrics_ref", "") or "").strip()
    if not metrics_ref:
        raise CVRecipePersistenceError(
            "CV run with compiled result binding has no metrics_ref"
        )
    try:
        metrics = store.load_json(metrics_ref)
    except Exception as exc:
        raise CVRecipePersistenceError(
            f"CV result metrics could not be loaded: {exc}"
        ) from exc
    if not isinstance(metrics, Mapping):
        raise CVRecipePersistenceError("CV result metrics root is not an object")
    actual_binding = dict(metrics.get("compiled_result_binding") or {})
    if actual_binding != declared:
        raise CVRecipePersistenceError(
            "persisted compiled result binding does not match the recipe"
        )
    outcome = dict(metrics.get("compiled_result_outcome") or {})
    if not outcome:
        raise CVRecipePersistenceError(
            "CV run with compiled result binding has no result outcome"
        )
    for field_name in (
        "schema_version",
        "result_sink_id",
        "terminal_operation_id",
        "preview_sink_id",
    ):
        if str(outcome.get(field_name) or "") != str(
            declared.get(field_name) or ""
        ):
            raise CVRecipePersistenceError(
                "persisted compiled result outcome does not match the "
                f"recipe field {field_name}"
            )
    declared_keys = {
        str(item.get("key") or "")
        for item in tuple(declared.get("payloads") or ())
        if isinstance(item, Mapping)
    }
    outcome_payloads = [
        dict(item)
        for item in tuple(outcome.get("payloads") or ())
        if isinstance(item, Mapping)
    ]
    declared_by_key = {
        str(item.get("key") or ""): dict(item)
        for item in tuple(declared.get("payloads") or ())
        if isinstance(item, Mapping)
    }
    outcome_by_key = {
        str(item.get("key") or ""): dict(item)
        for item in outcome_payloads
    }
    if (
        set(outcome_by_key) != declared_keys
        or len(outcome_by_key) != len(outcome_payloads)
    ):
        raise CVRecipePersistenceError(
            "persisted compiled result outcome payload keys do not match "
            "the recipe"
        )
    for key, outcome_payload in outcome_by_key.items():
        issues = outcome_payload.get("issues", [])
        if not isinstance(issues, list) or not all(isinstance(issue, Mapping) for issue in issues):
            raise CVRecipePersistenceError("persisted compiled result issues are invalid")
        contract = {k: v for k, v in outcome_payload.items() if k not in {"state", "issues"}}
        if contract != declared_by_key[key]:
            raise CVRecipePersistenceError(
                "persisted compiled result outcome payload does not match "
                f"the recipe binding {key}"
            )
    allowed_states = {"present", "empty", "absent", "error"}
    if any(outcome.get(key) not in allowed_states for key in ("state", "preview_state")) or any(
        str(item.get("state") or "") not in allowed_states
        for item in outcome_payloads
    ):
        raise CVRecipePersistenceError(
            "persisted compiled result outcome has an invalid payload state"
        )


def load_verified_recipe_for_run(store: Any, run: Any) -> CVExecutionRecipeGraph:
    """Validate the manifest -> snapshot -> recipe binding for one run."""

    metadata = dict(getattr(run, "metadata", {}) or {})
    status = str(metadata.get("reproducibility_status") or "lineage_unknown")
    artifact_ref = str(getattr(run, "execution_recipe_ref", "") or "").strip()
    expected_hash = str(
        metadata.get("execution_recipe_hash") or metadata.get("recipe_hash") or ""
    ).strip()
    snapshot_ref = str(getattr(run, "config_snapshot_ref", "") or "").strip()
    if status == CVReproducibilityStatus.REPRODUCIBLE.value and not all(
        (artifact_ref, expected_hash, snapshot_ref)
    ):
        raise CVRecipePersistenceError(
            "reproducible CV run is missing recipe/hash/config binding"
        )
    if not artifact_ref:
        raise CVRecipePersistenceError("CV run has no execution_recipe_ref")
    recipe = load_verified_recipe_artifact(
        store,
        artifact_ref,
        expected_hash=expected_hash,
    )
    _verify_compiled_result_outcome(store, run, recipe)
    expected_root = str(metadata.get("root_recipe_node_id") or "").strip()
    actual_root = terminal_recipe_node_id(recipe)
    outcome = dict(metadata.get("root_recipe_outcome") or {})
    if status == CVReproducibilityStatus.REPRODUCIBLE.value:
        if not expected_root or not outcome:
            raise CVRecipePersistenceError(
                "reproducible CV run is missing its root outcome binding"
            )
        if str(outcome.get("root_node_id") or "") != actual_root:
            raise CVRecipePersistenceError(
                "root recipe outcome points to a different node"
            )
        outcome_assets = [
            dict(item)
            for item in list(outcome.get("assets") or [])
            if isinstance(item, Mapping)
        ]
        if not outcome_assets:
            raise CVRecipePersistenceError(
                "reproducible CV run has no root outcome artifacts"
            )
        for asset in outcome_assets:
            artifact_ref = str(asset.get("artifact_ref") or "").strip()
            expected_asset_hash = str(asset.get("sha256") or "").strip()
            if not artifact_ref or not expected_asset_hash:
                raise CVRecipePersistenceError(
                    "root outcome artifact is missing ref/hash"
                )
            try:
                actual_asset_hash = hashlib.sha256(
                    store.read_bytes(artifact_ref)
                ).hexdigest()
            except Exception as exc:
                raise CVRecipePersistenceError(
                    f"root outcome artifact is unavailable: {artifact_ref}"
                ) from exc
            if actual_asset_hash != expected_asset_hash:
                raise CVRecipePersistenceError(
                    f"root outcome artifact hash mismatch: {artifact_ref}"
                )
    if expected_root and expected_root != actual_root:
        raise CVRecipePersistenceError(
            "run record root recipe node does not match artifact"
        )
    if snapshot_ref:
        try:
            raw_snapshot = store.load_json(snapshot_ref)
        except Exception as exc:
            raise CVRecipePersistenceError(
                f"CV config snapshot could not be loaded: {exc}"
            ) from exc
        snapshot = prepare_config_snapshot_for_persistence(raw_snapshot)
        if snapshot.execution_recipe_hash != recipe.recipe_hash:
            raise CVRecipePersistenceError(
                "config snapshot and execution recipe artifact hashes differ"
            )
        if snapshot.root_recipe_node_id != actual_root:
            raise CVRecipePersistenceError(
                "config snapshot root recipe node does not match artifact"
            )
    return recipe


@dataclass(frozen=True, slots=True)
class CVCodegenRecipeStepIR:
    step_id: str
    method_key: str
    params: Mapping[str, Any]
    settings: Mapping[str, Any]
    resources: tuple[Mapping[str, Any], ...]
    seed: int | None
    settings_dependency_keys: tuple[str, ...]
    settings_scope: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "step_id": self.step_id,
            "method_key": self.method_key,
            "params": dict(self.params),
            "settings": dict(self.settings),
            "resources": [dict(item) for item in self.resources],
            "seed": self.seed,
            "settings_dependency_keys": list(self.settings_dependency_keys),
            "settings_scope": self.settings_scope,
        }


@dataclass(frozen=True, slots=True)
class CVCodegenRecipeNodeIR:
    node_id: str
    kind: str
    depends_on: tuple[str, ...]
    input_ids: tuple[str, ...]
    output_kind: str
    params: Mapping[str, Any]
    steps: tuple[CVCodegenRecipeStepIR, ...]

    def to_dict(self) -> dict[str, Any]:
        return {
            "node_id": self.node_id,
            "kind": self.kind,
            "depends_on": list(self.depends_on),
            "input_ids": list(self.input_ids),
            "output_kind": self.output_kind,
            "params": dict(self.params),
            "steps": [step.to_dict() for step in self.steps],
        }


@dataclass(frozen=True, slots=True)
class CVCodegenRecipeIR:
    recipe_id: str
    recipe_hash: str
    cv_mode: str
    root_node_id: str
    lineage: Mapping[str, Any]
    inputs: tuple[Mapping[str, Any], ...]
    execution_settings: Mapping[str, Any]
    implementation_provenance: Mapping[str, Any]
    declared_output_contract: Mapping[str, Any]
    reproducibility: Mapping[str, Any]
    nodes: tuple[CVCodegenRecipeNodeIR, ...]
    edges: tuple[CVExecutionRecipeEdge, ...]

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema_version": 2,
            "recipe_id": self.recipe_id,
            "recipe_hash": self.recipe_hash,
            "cv_mode": self.cv_mode,
            "root_node_id": self.root_node_id,
            "lineage": dict(self.lineage),
            "inputs": [dict(item) for item in self.inputs],
            "execution_settings": dict(self.execution_settings),
            "implementation_provenance": dict(self.implementation_provenance),
            "declared_output_contract": dict(self.declared_output_contract),
            "reproducibility": dict(self.reproducibility),
            "nodes": [node.to_dict() for node in self.nodes],
            "edges": [edge.to_dict() for edge in self.edges],
        }


def build_codegen_recipe_ir(
    payload: Mapping[str, Any] | CVExecutionRecipeGraph,
) -> CVCodegenRecipeIR:
    """Build typed codegen input solely from the persisted immutable recipe."""

    recipe = payload if isinstance(payload, CVExecutionRecipeGraph) else _validated_recipe(payload)
    dependencies = _node_dependencies(recipe)
    nodes_by_id = {node.node_id: node for node in recipe.nodes}
    ordered_nodes: list[CVCodegenRecipeNodeIR] = []
    ordered_ids = topological_recipe_node_ids(recipe)
    for node_id in ordered_ids:
        node = nodes_by_id[node_id]
        ordered_nodes.append(
            CVCodegenRecipeNodeIR(
                node_id=node.node_id,
                kind=node.kind.value,
                depends_on=tuple(
                    candidate
                    for candidate in ordered_ids
                    if candidate in dependencies[node.node_id]
                ),
                input_ids=tuple(node.input_ids),
                output_kind=str(node.output_kind or ""),
                params=dict(node.params),
                steps=tuple(
                    CVCodegenRecipeStepIR(
                        step_id=step.step_id,
                        method_key=step.method_key,
                        params=dict(step.params),
                        settings=dict(step.settings),
                        resources=tuple(item.to_dict() for item in step.resources),
                        seed=step.seed,
                        settings_dependency_keys=tuple(
                            step.settings_dependency_keys
                        ),
                        settings_scope=step.settings_scope,
                    )
                    for step in node.steps
                ),
            )
        )
    return CVCodegenRecipeIR(
        recipe_id=recipe.recipe_id,
        recipe_hash=recipe.recipe_hash,
        cv_mode=recipe.cv_mode,
        root_node_id=terminal_recipe_node_id(recipe),
        lineage=recipe.lineage.to_dict(),
        inputs=tuple(item.to_dict() for item in recipe.inputs),
        execution_settings=dict(recipe.execution_settings),
        implementation_provenance=dict(recipe.implementation_provenance),
        declared_output_contract=dict(recipe.declared_output_contract),
        reproducibility=dict(recipe.reproducibility),
        nodes=tuple(ordered_nodes),
        edges=recipe.edges,
    )


def load_codegen_recipe_ir_from_run(store: Any, run: Any) -> CVCodegenRecipeIR:
    """Resolve codegen IR through ``CvRunRecord.execution_recipe_ref`` only."""

    metadata = dict(getattr(run, "metadata", {}) or {})
    status = str(metadata.get("reproducibility_status") or "lineage_unknown")
    if status != CVReproducibilityStatus.REPRODUCIBLE.value:
        raise CVRecipePersistenceError(
            f"CV run is not codegen-ready (reproducibility_status={status})"
        )
    recipe = load_verified_recipe_for_run(store, run)
    # A manifest claim cannot override the immutable recipe's qualification.
    # Older catalog-bound runs could claim reproducible while still carrying
    # unresolved implementation evidence. Keep those artifacts readable, but
    # do not admit them through the codegen qualification gate.
    recipe_status = str(recipe.reproducibility.get("status") or "lineage_unknown")
    issues = recipe.reproducibility.get("issues") or ()
    if recipe_status != CVReproducibilityStatus.REPRODUCIBLE.value or issues:
        raise CVRecipePersistenceError(
            f"CV recipe is not codegen-ready (reproducibility_status={recipe_status}, "
            f"issues={issues})"
        )
    return build_codegen_recipe_ir(recipe)
