"""Experiment/run/model owner contribution to a frozen Screph project."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
import hashlib
from pathlib import Path
import tempfile

from project_core import (
    ArtifactSnapshotCollector,
    ArtifactStore,
    ProjectModuleSnapshotContribution,
    ProjectSnapshotContext,
)

from .final_evaluation import (
    FINAL_EVALUATION_SPEC_FORMAT,
    load_final_evaluation_result,
)
from .model_promotion import load_promoted_model_catalog
from .project_catalog import (
    EXPERIMENT_CATALOG_SCHEMA_URI,
    require_valid_experiment_catalog,
)
from .run_control import capture_run_control_snapshot

EXPERIMENT_RUN_SNAPSHOT_ROOT_FORMAT = "screph.experiment-run-snapshot-root.v3"
_TASK_TOKENS = {
    "classification.single_label.v1": "classification",
    "detection.axis_aligned_boxes.v1": "detection",
    "segmentation.instance_masks.v1": "segmentation",
}


class ExperimentProjectSnapshotError(RuntimeError):
    pass


@dataclass(frozen=True, slots=True)
class _EvaluationSnapshot:
    spec_ref: str
    spec_digest: str
    spec: dict[str, object]
    result_ref: str | None
    result_digest: str | None


def freeze_experiment_catalog(
    scope_root: str | Path,
    context: ProjectSnapshotContext,
    collector: ArtifactSnapshotCollector,
    *,
    checkpoint: Callable[[], None] | None = None,
) -> ProjectModuleSnapshotContribution:
    """Freeze run-control DBs plus evaluation/model artifact roots."""

    if not isinstance(context, ProjectSnapshotContext):
        raise TypeError("context must be ProjectSnapshotContext")
    if not isinstance(collector, ArtifactSnapshotCollector):
        raise TypeError("collector must be ArtifactSnapshotCollector")
    checkpoint = checkpoint or (lambda: None)
    scope = Path(scope_root).expanduser().resolve(strict=True)
    source_artifacts = ArtifactStore((scope / "artifacts").resolve(strict=True))
    run_root = scope / "run_work"
    run_paths_before = _run_paths(run_root)
    evaluations_before = _scan_evaluations(source_artifacts)
    evaluation_inventory_before = _evaluation_inventory(evaluations_before)
    model_inventory_before = _model_inventory(source_artifacts)

    runs: list[dict[str, object]] = []
    seen_run_ids: set[str] = set()
    for control_path in run_paths_before:
        checkpoint()
        with tempfile.TemporaryDirectory(prefix="screph-project-run-cut-") as temp:
            captured = capture_run_control_snapshot(
                control_path,
                Path(temp) / "control.sqlite3",
            )
            snapshot = captured.snapshot
            if snapshot.run_id in seen_run_ids:
                raise ExperimentProjectSnapshotError(
                    f"Duplicate training run identity: {snapshot.run_id}"
                )
            seen_run_ids.add(snapshot.run_id)
            token = _stable_token(snapshot.run_id)
            database = context.artifacts.write_file(
                f"snapshot/experiments/runs/{token}/control.sqlite3",
                captured.database_path,
                expected_source_digest=captured.database_digest,
                media_type="application/vnd.sqlite3",
                file_ext="sqlite3",
                producer="training_experiments.frozen_snapshot",
            )
        collector.include(snapshot.spec_ref, snapshot.spec_digest)
        collector.include(
            snapshot.resume_checkpoint_ref,
            snapshot.resume_checkpoint_digest,
        )
        for event in captured.events:
            collector.include_document(event)
        observed_at = _utc_now()
        run_descriptor = context.artifacts.write_json(
            f"snapshot/experiments/runs/{token}/run.json",
            {
                "format": EXPERIMENT_RUN_SNAPSHOT_ROOT_FORMAT,
                "run_id": snapshot.run_id,
                "experiment_id": snapshot.experiment_id,
                "run_state": snapshot.run_state.value,
                "run_revision": snapshot.run_revision,
                "run_updated_at": snapshot.run_updated_at,
                "attempt_id": snapshot.attempt_id,
                "attempt_number": snapshot.attempt_number,
                "attempt_state": snapshot.attempt_state.value,
                "attempt_revision": snapshot.attempt_revision,
                "attempt_created_at": snapshot.attempt_created_at,
                "spec_ref": snapshot.spec_ref,
                "spec_digest": snapshot.spec_digest,
                "resume_checkpoint_ref": snapshot.resume_checkpoint_ref,
                "resume_checkpoint_digest": snapshot.resume_checkpoint_digest,
                "supervisor_identity": _process_identity(snapshot.process_identity),
                "worker_identity": _process_identity(snapshot.worker_identity),
                "lease_nonce": snapshot.lease_nonce,
                "lease_revision": snapshot.lease_revision,
                "execution_revision": snapshot.execution.revision,
                "lease_expires_at": snapshot.lease_expires_at,
                "last_event_sequence": snapshot.last_event_sequence,
                "last_command_sequence": snapshot.last_command_sequence,
                "control_snapshot_ref": database.artifact_ref,
                "control_snapshot_digest": database.content_sha256,
                "observed_at": observed_at,
            },
            producer="training_experiments.frozen_snapshot",
        )
        runs.append(
            {
                "run_id": snapshot.run_id,
                "run_state": snapshot.run_state.value,
                "run_revision": snapshot.run_revision,
                "attempt_id": snapshot.attempt_id,
                "attempt_number": snapshot.attempt_number,
                "attempt_state": snapshot.attempt_state.value,
                "control_snapshot_ref": database.artifact_ref,
                "control_snapshot_digest": database.content_sha256,
                "run_root_ref": run_descriptor.artifact_ref,
                "run_root_digest": run_descriptor.content_sha256,
                "spec_ref": snapshot.spec_ref,
                "spec_digest": snapshot.spec_digest,
                "last_event_sequence": snapshot.last_event_sequence,
                "last_command_sequence": snapshot.last_command_sequence,
                "observed_at": observed_at,
            }
        )

    evaluations: list[dict[str, object]] = []
    for evaluation in evaluations_before:
        checkpoint()
        collector.include(evaluation.spec_ref, evaluation.spec_digest)
        collector.include(evaluation.result_ref, evaluation.result_digest)
        evaluations.append(
            {
                "evaluation_id": evaluation.spec["evaluation_id"],
                "state": (
                    "completed" if evaluation.result_ref is not None else "prepared"
                ),
                "source_run_id": evaluation.spec["source_run_id"],
                "task_ref": evaluation.spec["task_ref"],
                "evaluation_spec_ref": evaluation.spec_ref,
                "evaluation_spec_digest": evaluation.spec_digest,
                "result_ref": evaluation.result_ref,
                "result_digest": evaluation.result_digest,
                "observed_at": _utc_now(),
            }
        )

    models: list[dict[str, object]] = []
    active_models: list[dict[str, object]] = []
    seen_model_ids: set[str] = set()
    for task_ref, task_token in _TASK_TOKENS.items():
        checkpoint()
        catalog = load_promoted_model_catalog(
            source_artifacts.root_dir,
            task_ref=task_ref,
        )
        for model in catalog.models:
            if model.model_id in seen_model_ids:
                raise ExperimentProjectSnapshotError(
                    f"Duplicate promoted model identity: {model.model_id}"
                )
            seen_model_ids.add(model.model_id)
            collector.include(model.manifest_ref, model.manifest_digest)
            registration_ref = (
                Path(model.manifest_ref).with_name("registration.json").as_posix()
            )
            registration_digest = source_artifacts.current_digest(registration_ref)
            if registration_digest is None:
                raise ExperimentProjectSnapshotError(
                    f"Promoted model registration disappeared: {registration_ref}"
                )
            collector.include(registration_ref, registration_digest)
            collector.include(
                model.application_profile_ref,
                model.application_profile_digest,
            )
            models.append(
                {
                    "model_id": model.model_id,
                    "name": model.name,
                    "task_ref": model.task_ref,
                    "evaluation_status": model.evaluation_status,
                    "manifest_ref": model.manifest_ref,
                    "manifest_digest": model.manifest_digest,
                    "application_profile_ref": model.application_profile_ref,
                    "application_profile_digest": model.application_profile_digest,
                    "include_in_final_program": model.include_in_final_program,
                }
            )
        if catalog.active_model_id is not None:
            pointer_ref = f"models/active-{task_token}.json"
            pointer_digest = source_artifacts.current_digest(pointer_ref)
            if pointer_digest is None:
                raise ExperimentProjectSnapshotError(
                    f"Active model pointer disappeared: {pointer_ref}"
                )
            collector.include(pointer_ref, pointer_digest)
            active_models.append(
                {
                    "task_ref": task_ref,
                    "model_id": catalog.active_model_id,
                    "pointer_ref": pointer_ref,
                    "pointer_digest": pointer_digest,
                }
            )

    if _run_paths(run_root) != run_paths_before:
        raise ExperimentProjectSnapshotError(
            "Training-run membership changed while the snapshot was captured"
        )
    evaluations_after = _scan_evaluations(source_artifacts)
    if _evaluation_inventory(evaluations_after) != evaluation_inventory_before:
        raise ExperimentProjectSnapshotError(
            "Evaluation membership changed while the snapshot was captured"
        )
    if _model_inventory(source_artifacts) != model_inventory_before:
        raise ExperimentProjectSnapshotError(
            "Promoted-model membership changed while the snapshot was captured"
        )

    runs.sort(key=lambda item: str(item["run_id"]))
    evaluations.sort(key=lambda item: str(item["evaluation_id"]))
    models.sort(key=lambda item: str(item["model_id"]))
    active_models.sort(key=lambda item: str(item["task_ref"]))
    observed_at = _utc_now()
    catalog_payload = {
        "$schema": EXPERIMENT_CATALOG_SCHEMA_URI,
        "json_role": "experiment_catalog",
        "schema_version": "1.0.0",
        "canonical_profile": "screph.canonical-json.v1",
        "catalog_id": f"experiment-catalog:{context.snapshot_id.split(':', 1)[-1]}",
        "project_id": context.project_id,
        "revision": 1,
        "parent_catalog_ref": None,
        "parent_catalog_digest": None,
        "runs": runs,
        "evaluations": evaluations,
        "models": models,
        "active_models": active_models,
        "created_at": observed_at,
    }
    require_valid_experiment_catalog(catalog_payload)
    catalog = context.artifacts.write_json(
        "snapshot/experiments/catalog.json",
        catalog_payload,
        producer="training_experiments.frozen_snapshot",
    )
    return ProjectModuleSnapshotContribution(
        module_id="experiments.catalog",
        module_contract_version="1.0.0",
        owner_id="training_experiments",
        artifact_ref=catalog.artifact_ref,
        content_sha256=catalog.content_sha256,
        materiality="material",
        observed_at=observed_at,
        observed_generation={
            "runs": [
                {
                    "run_id": item["run_id"],
                    "run_revision": item["run_revision"],
                    "last_event_sequence": item["last_event_sequence"],
                    "last_command_sequence": item["last_command_sequence"],
                }
                for item in runs
            ],
            "evaluation_count": len(evaluations),
            "model_count": len(models),
        },
        summary={
            "run_count": len(runs),
            "evaluation_count": len(evaluations),
            "promoted_model_count": len(models),
            "active_model_count": len(active_models),
        },
    )


def _scan_evaluations(artifacts: ArtifactStore) -> tuple[_EvaluationSnapshot, ...]:
    root = artifacts.root_dir / "evaluations" / "runs"
    if not root.is_dir():
        return ()
    specs = tuple(
        sorted(root.glob("*/evaluation-spec.json"), key=lambda path: path.as_posix())
    )
    result_paths = {
        path.parent.resolve(strict=True)
        for path in root.glob("*/result.json")
    }
    spec_parents = {path.parent.resolve(strict=True) for path in specs}
    if result_paths.difference(spec_parents):
        raise ExperimentProjectSnapshotError(
            "Final evaluation result exists without its evaluation spec"
        )
    snapshots: list[_EvaluationSnapshot] = []
    for spec_path in specs:
        spec_ref = spec_path.relative_to(artifacts.root_dir).as_posix()
        spec_digest = artifacts.current_digest(spec_ref)
        spec = artifacts.load_json(spec_ref)
        if (
            spec_digest is None
            or not isinstance(spec, dict)
            or spec.get("format") != FINAL_EVALUATION_SPEC_FORMAT
            or spec.get("purpose") != "final_test"
        ):
            raise ExperimentProjectSnapshotError(
                f"Final evaluation spec is invalid: {spec_ref}"
            )
        required = ("evaluation_id", "source_run_id", "task_ref")
        if any(not str(spec.get(field) or "").strip() for field in required):
            raise ExperimentProjectSnapshotError(
                f"Final evaluation spec identity is incomplete: {spec_ref}"
            )
        result_path = spec_path.parent / "result.json"
        result_ref = None
        result_digest = None
        if result_path.is_file():
            result_ref = result_path.relative_to(artifacts.root_dir).as_posix()
            result_digest = artifacts.current_digest(result_ref)
            if result_digest is None:
                raise ExperimentProjectSnapshotError(
                    f"Final evaluation result is unavailable: {result_ref}"
                )
            loaded = load_final_evaluation_result(
                artifacts.root_dir,
                result_ref=result_ref,
                result_digest=result_digest,
            )
            if loaded.evaluation_id != spec["evaluation_id"]:
                raise ExperimentProjectSnapshotError(
                    "Final evaluation result belongs to a different spec"
                )
        snapshots.append(
            _EvaluationSnapshot(
                spec_ref=spec_ref,
                spec_digest=spec_digest,
                spec=spec,
                result_ref=result_ref,
                result_digest=result_digest,
            )
        )
    ids = tuple(str(item.spec["evaluation_id"]) for item in snapshots)
    if len(ids) != len(set(ids)):
        raise ExperimentProjectSnapshotError("Duplicate EvaluationRun identity")
    return tuple(sorted(snapshots, key=lambda item: str(item.spec["evaluation_id"])))


def _evaluation_inventory(
    evaluations: tuple[_EvaluationSnapshot, ...],
) -> tuple[tuple[str, str, str | None, str | None], ...]:
    return tuple(
        (
            item.spec_ref,
            item.spec_digest,
            item.result_ref,
            item.result_digest,
        )
        for item in evaluations
    )


def _model_inventory(artifacts: ArtifactStore) -> tuple[tuple[str, str], ...]:
    refs: list[str] = []
    promoted = artifacts.root_dir / "models" / "promoted"
    if promoted.is_dir():
        for path in promoted.glob("*/registration.json"):
            registration_ref = path.relative_to(artifacts.root_dir).as_posix()
            registration = artifacts.load_json(registration_ref)
            if not isinstance(registration, dict):
                raise ExperimentProjectSnapshotError(
                    f"Promoted model registration is invalid: {registration_ref}"
                )
            manifest_ref = str(registration.get("manifest_ref") or "")
            profile_ref = str(registration.get("application_profile_ref") or "")
            if not manifest_ref or not profile_ref:
                raise ExperimentProjectSnapshotError(
                    f"Promoted model registration is incomplete: {registration_ref}"
                )
            refs.extend(
                (
                    registration_ref,
                    manifest_ref,
                    profile_ref,
                )
            )
    refs.extend(
        ref
        for ref in (
            "models/active-classification.json",
            "models/active-detection.json",
            "models/active-segmentation.json",
        )
        if artifacts.current_digest(ref) is not None
    )
    inventory: list[tuple[str, str]] = []
    for artifact_ref in refs:
        digest = artifacts.current_digest(artifact_ref)
        if digest is None:
            raise ExperimentProjectSnapshotError(
                f"Promoted model artifact disappeared: {artifact_ref}"
            )
        inventory.append((artifact_ref, digest))
    return tuple(sorted(inventory))


def _run_paths(root: Path) -> tuple[Path, ...]:
    if not root.is_dir():
        return ()
    return tuple(
        path.resolve(strict=True)
        for path in sorted(
            root.glob("*/control.sqlite3"),
            key=lambda item: item.as_posix().casefold(),
        )
    )


def _process_identity(identity) -> dict[str, object] | None:
    if identity is None:
        return None
    return identity.to_document()


def _stable_token(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()[:24]


def _utc_now() -> str:
    from datetime import UTC, datetime

    return datetime.now(UTC).isoformat().replace("+00:00", "Z")


__all__ = [
    "EXPERIMENT_RUN_SNAPSHOT_ROOT_FORMAT",
    "ExperimentProjectSnapshotError",
    "freeze_experiment_catalog",
]
