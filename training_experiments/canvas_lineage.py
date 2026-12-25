"""Project training and model origin from durable owner records."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
import sqlite3

from learning_data.canvas_lineage import CanvasDatasetVersion, read_lineage_document
from project_core import ArtifactReader

from .external_run_record import read_external_run_record
from .model_checkpoint_contract import CANDIDATE_FORMAT
from .model_promotion import load_promoted_model_catalog
from .portable_training import read_training_job_bundle, read_training_result_manifest
from .result_publication import load_training_run_result
from .run_control.store import RunControlStore
from .training_inputs import load_verified_training_experiment
from .training_output_verification import require_candidate_output_verification


_TASKS = ("classification.single_label.v1", "detection.axis_aligned_boxes.v1", "segmentation.instance_masks.v1")


@dataclass(frozen=True, slots=True)
class CanvasTrainingRun:
    run_id: str
    version_ref: str
    version_digest: str
    state: str
    task_ref: str
    experiment_ref: str
    experiment_digest: str
    candidate_ref: str = ""
    candidate_digest: str = ""


@dataclass(frozen=True, slots=True)
class CanvasPublishedModel:
    model_id: str
    name: str
    run_id: str
    version_ref: str
    version_digest: str
    is_active: bool
    task_ref: str
    manifest_ref: str
    manifest_digest: str


def _verify_experiment(artifacts, versions, ref, digest, run_id):
    document = read_lineage_document(artifacts, ref, digest)
    version_key = document["dataset_version_ref"], document["dataset_version_digest"]
    version = versions.get(version_key)
    if version is None:
        raise ValueError("Run is not bound to a verified DatasetVersion in this project")
    experiment = load_verified_training_experiment(artifacts, ref, digest, expected_task_ref=version.task_ref)
    if experiment["run_id"] != run_id:
        raise ValueError("ExperimentSpec belongs to another run")
    return version, experiment


def _verify_candidate(artifacts, ref, digest, run):
    candidate = read_lineage_document(artifacts, ref, digest)
    if (candidate["format"], candidate["run_id"], candidate["task_ref"],
        candidate["experiment_spec_ref"], candidate["experiment_spec_digest"],
        candidate["dataset_version_ref"], candidate["dataset_version_digest"]) != (
        CANDIDATE_FORMAT, run.run_id, run.task_ref, run.experiment_ref, run.experiment_digest,
        run.version_ref, run.version_digest,
    ):
        raise ValueError("Candidate does not belong to this exact run and DatasetVersion")
    return candidate


def _read_run(artifacts, versions, *, run_id, spec_ref, spec_digest, state, output, issues, experiment_id=None):
    version, experiment = _verify_experiment(artifacts, versions, spec_ref, spec_digest, run_id)
    if experiment_id is not None and experiment["experiment_id"] != experiment_id:
        raise ValueError("Run journal names another ExperimentSpec")
    run = CanvasTrainingRun(run_id, version.version_ref, version.version_digest, state,
                            version.task_ref, spec_ref, spec_digest)
    if output is None:
        return run
    try:
        result = load_training_run_result(artifact_root=artifacts.root_dir,
                                         output_manifest_ref=output[0], output_manifest_digest=output[1])
        if (result.run_id, result.experiment_spec_ref, result.experiment_spec_digest,
            result.dataset_version_ref, result.dataset_version_digest) != (
            run.run_id, run.experiment_ref, run.experiment_digest, run.version_ref, run.version_digest,
        ):
            raise ValueError("Run completion belongs to another origin")
        _verify_candidate(artifacts, result.candidate_manifest_ref, result.candidate_manifest_digest, run)
    except (OSError, ValueError, TypeError, RuntimeError, KeyError):
        # The verified spec and journal still establish the run's input and
        # state. A damaged output cannot establish the run-to-model relation.
        issues.add("invalid_training_output")
        return run
    return CanvasTrainingRun(run_id, run.version_ref, run.version_digest, state, run.task_ref,
                             spec_ref, spec_digest, result.candidate_manifest_ref, result.candidate_manifest_digest)


def _local_run(artifacts, versions, path, issues):
    snapshot, output = RunControlStore.inspect_lineage(path)
    return _read_run(artifacts, versions, run_id=snapshot.run_id, spec_ref=snapshot.spec_ref,
                     spec_digest=snapshot.spec_digest, state=snapshot.run_state.value,
                     output=output, issues=issues, experiment_id=snapshot.experiment_id)


def _external_run(artifacts, versions, path, issues):
    record = read_external_run_record(path)
    if Path(record.artifact_root).resolve(strict=True) != artifacts.root_dir:
        raise ValueError("External run belongs to another project artifact store")
    exchange_root = Path(record.execution.local_exchange_root).resolve(strict=True)
    name = f"{record.run_token}-{record.attempt_id.split(':', 1)[-1]}"
    if (Path(record.local_bundle_path).resolve(strict=True) != (exchange_root / "jobs" / name)
            or Path(record.local_result_path).resolve(strict=False) != (exchange_root / "results" / name)):
        raise ValueError("External runner paths disagree with their recorded execution")
    job = read_training_job_bundle(record.local_bundle_path)
    if (job.run_id, job.attempt_id, job.bundle_id, job.task_ref) != (
        record.run_id, record.attempt_id, record.bundle_id, record.task_ref,
    ):
        raise ValueError("External run and portable job disagree")
    output = None
    if record.state == "completed":
        result = read_training_result_manifest(record.local_result_path, expected_job=job)
        if result.status != "completed":
            raise ValueError("External run and portable result disagree")
        output = result.output_manifest_ref, result.output_manifest_digest
    publication = job.publication
    run = _read_run(artifacts, versions, run_id=record.run_id, spec_ref=publication.experiment_spec_ref,
                    spec_digest=publication.experiment_spec_digest, state=record.state, output=output, issues=issues)
    worker = job.worker_spec
    if (publication.dataset_version_ref, publication.dataset_version_digest, publication.task_ref,
        worker["experiment_spec_ref"], worker["experiment_spec_digest"],
        worker["dataset_version_ref"], worker["dataset_version_digest"]) != (
        run.version_ref, run.version_digest, run.task_ref, run.experiment_ref, run.experiment_digest,
        run.version_ref, run.version_digest,
    ):
        raise ValueError("External job disagrees with the verified training origin")
    closure = {(ref, digest) for ref, digest, _ in job.artifacts}
    if (run.experiment_ref, run.experiment_digest) not in closure or (run.version_ref, run.version_digest) not in closure:
        raise ValueError("External job lacks its exact project training origin")
    return run


def _model_origin(artifacts, versions, runs, model):
    manifest = read_lineage_document(artifacts, model.manifest_ref, model.manifest_digest)
    card = read_lineage_document(artifacts, model.model_card_ref, model.model_card_digest)
    run_id = card["source_run_id"]
    spec_ref, spec_digest = card["experiment_spec_ref"], card["experiment_spec_digest"]
    version, _experiment = _verify_experiment(artifacts, versions, spec_ref, spec_digest, run_id)
    if (card["dataset_version_ref"], card["dataset_version_digest"], card["task_ref"],
        manifest["experiment_spec_ref"], manifest["experiment_spec_digest"]) != (
        version.version_ref, version.version_digest, version.task_ref, spec_ref, spec_digest,
    ):
        raise ValueError("Model card and the registered manifest disagree on training origin")
    candidate_ref, candidate_digest = manifest["source_candidate_ref"], manifest["source_candidate_digest"]
    run = runs.get(run_id)
    verify_published_candidate = run is None
    if run is None:
        # A registered model carries a verified candidate publication even if
        # its execution journal is no longer available. This proves an origin
        # run, but does not prove a terminal control-plane state.
        run = CanvasTrainingRun(run_id, version.version_ref, version.version_digest, "candidate_published",
                                version.task_ref, spec_ref, spec_digest, candidate_ref, candidate_digest)
    elif (run.version_ref, run.version_digest, run.experiment_ref, run.experiment_digest,
          run.candidate_ref, run.candidate_digest) != (
        version.version_ref, version.version_digest, spec_ref, spec_digest, candidate_ref, candidate_digest,
    ):
        raise ValueError("Released model does not match the recorded run output")
    candidate = _verify_candidate(artifacts, candidate_ref, candidate_digest, run)
    if (candidate["checkpoint_ref"], candidate["checkpoint_digest"]) != (model.checkpoint_ref, model.checkpoint_digest):
        raise ValueError("Released model checkpoint differs from its candidate")
    if verify_published_candidate:
        require_candidate_output_verification(artifacts, candidate)
    published = CanvasPublishedModel(model.model_id, model.name, run_id, version.version_ref,
                                     version.version_digest, model.is_active, version.task_ref,
                                     model.manifest_ref, model.manifest_digest)
    return run, published


def read_canvas_training_runs(
    artifacts: ArtifactReader,
    run_root: Path,
    versions: tuple[CanvasDatasetVersion, ...],
    *, check_cancelled: Callable[[], None],
) -> tuple[tuple[CanvasTrainingRun, ...], tuple[CanvasPublishedModel, ...], tuple[str, ...]]:
    by_version = {(version.version_ref, version.version_digest): version for version in versions}
    runs, models = {}, []
    issues = set()
    conflicting_runs = set()
    for pattern, reader in (("*/control.sqlite3", _local_run), ("*/external-run.json", _external_run)):
        for path in sorted(run_root.glob(pattern)):
            check_cancelled()
            try:
                path.resolve(strict=True).relative_to(run_root)
                run = reader(artifacts, by_version, path, issues)
            except (OSError, ValueError, TypeError, RuntimeError, KeyError, sqlite3.Error):
                issues.add("invalid_training_run")
                continue
            previous = runs.setdefault(run.run_id, run)
            if previous != run:
                conflicting_runs.add(run.run_id)
                issues.add("conflicting_training_run")
    for run_id in conflicting_runs:
        runs.pop(run_id)
    for task in _TASKS:
        check_cancelled()
        try:
            catalog = load_promoted_model_catalog(artifacts.root_dir, task_ref=task)
        except (OSError, ValueError, TypeError, RuntimeError, KeyError):
            issues.add("invalid_model_catalog")
            continue
        for model in catalog.models:
            check_cancelled()
            try:
                run, published = _model_origin(artifacts, by_version, runs, model)
                if run.run_id in conflicting_runs:
                    raise ValueError("Model's run identity is ambiguous")
            except (OSError, ValueError, TypeError, RuntimeError, KeyError):
                issues.add("invalid_model_origin")
                continue
            runs[run.run_id] = run
            models.append(published)
    return tuple(sorted(runs.values(), key=lambda run: run.run_id)), tuple(models), tuple(sorted(issues))
