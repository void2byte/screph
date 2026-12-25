"""Portable, immutable hand-off for external image-training executors.

The directory is deliberately a one-way protocol: a complete job bundle is
published atomically, and an executor later publishes one terminal result
bundle atomically.  It contains no leases, queue state, PIDs, or SQLite files.
"""

from __future__ import annotations

from dataclasses import dataclass, replace
from datetime import UTC, datetime
import hashlib
import json
import os
from pathlib import Path
import shutil
from typing import Mapping
from uuid import uuid4

from project_core import (
    ArtifactStore,
    canonical_json_bytes,
    parse_canonical_json_bytes,
    validate_artifact_ref,
    validate_sha256_digest,
)
from training_experiments.result_publication import (
    PublishedTrainingResult,
    TrainingResultPublicationRequest,
    TrainingRunResult,
    load_training_run_result,
    training_result_publication_request_from_document,
    training_result_publication_request_to_document,
)
from training_experiments.execution import TrainingExecutionEvidence

TRAINING_JOB_BUNDLE_FORMAT = "screph.training-job-bundle.v1"
TRAINING_RESULT_MANIFEST_FORMAT = "screph.training-result-manifest.v1"
TRAINING_JOB_MANIFEST_NAME = "training-job.json"
TRAINING_RESULT_MANIFEST_NAME = "training-result.json"
MAX_PORTABLE_MANIFEST_BYTES = 4 * 1024 * 1024
MAX_DISCOVERABLE_DOCUMENT_BYTES = 64 * 1024 * 1024
_CLASSIFICATION_TASK_REF = "classification.single_label.v1"
_TERMINAL_STATES = frozenset({"completed", "failed", "cancelled"})


@dataclass(frozen=True, slots=True)
class PortableTrainingJob:
    root: Path
    bundle_id: str
    run_id: str
    attempt_id: str
    task_ref: str
    worker_spec: dict[str, object]
    publication: TrainingResultPublicationRequest
    artifacts: tuple[tuple[str, str, int], ...]


@dataclass(frozen=True, slots=True)
class MaterializedTrainingJob:
    bundle: PortableTrainingJob
    execution_root: Path
    worker_spec_path: Path
    publication: TrainingResultPublicationRequest


@dataclass(frozen=True, slots=True)
class PortableTrainingResult:
    root: Path
    bundle_id: str
    run_id: str
    attempt_id: str
    status: str
    output_manifest_ref: str | None
    output_manifest_digest: str | None
    diagnostic: str | None
    artifacts: tuple[tuple[str, str, int], ...]
    execution: TrainingExecutionEvidence


def export_training_job_bundle(
    *,
    worker_spec_path: str | Path,
    publication: TrainingResultPublicationRequest,
    destination: str | Path,
) -> PortableTrainingJob:
    """Publish the exact classification input closure as one atomic directory."""

    if publication.task_ref != _CLASSIFICATION_TASK_REF:
        raise ValueError(
            "Portable distributed training currently supports classification only"
        )
    source_spec_path = Path(worker_spec_path).resolve(strict=True)
    worker_spec = parse_canonical_json_bytes(
        source_spec_path.read_bytes(), max_bytes=MAX_PORTABLE_MANIFEST_BYTES
    )
    if not isinstance(worker_spec, dict):
        raise ValueError("Training worker spec must be an object")
    if worker_spec.get("run_id") != publication.run_id:
        raise ValueError("Worker spec and publication run identities differ")
    attempt_id = _required_text(worker_spec, "attempt_id")
    if worker_spec.get("format") != "screph.classification-training-worker.v1":
        raise ValueError("Portable worker must be a classification training spec")
    if worker_spec.get("resume_checkpoint_ref") is not None:
        raise ValueError("Distributed classification resume is not supported")

    artifact_root = Path(publication.artifact_root).resolve(strict=True)
    artifacts = ArtifactStore(artifact_root)
    closure = _collect_artifact_closure(
        artifacts,
        initial=(
            (
                _required_text(worker_spec, "experiment_spec_ref"),
                _required_digest(worker_spec, "experiment_spec_digest"),
            ),
            (
                _required_text(worker_spec, "dataset_version_ref"),
                _required_digest(worker_spec, "dataset_version_digest"),
            ),
            (
                _required_text(worker_spec, "training_view_ref"),
                _required_digest(worker_spec, "training_view_digest"),
            ),
            (
                _required_text(worker_spec, "base_model_ref"),
                _required_digest(worker_spec, "base_model_digest"),
            ),
        ),
    )
    portable_spec = dict(worker_spec)
    portable_spec["artifact_root"] = "artifacts"
    portable_spec["output_dir"] = "work"
    publication_document = training_result_publication_request_to_document(publication)
    publication_document["artifact_root"] = "artifacts"
    publication_document["work_dir"] = "work"
    identity = {
        "run_id": publication.run_id,
        "attempt_id": attempt_id,
        "task_ref": publication.task_ref,
        "worker_spec": portable_spec,
        "publication": publication_document,
        "artifacts": [
            {
                "artifact_ref": ref,
                "content_sha256": digest,
                "size_bytes": size,
                "path": f"artifacts/{ref}",
            }
            for ref, digest, size in closure
        ],
    }
    bundle_digest = hashlib.sha256(canonical_json_bytes(identity)).hexdigest()
    bundle_id = f"training-job:{bundle_digest}"
    manifest = {
        "format": TRAINING_JOB_BUNDLE_FORMAT,
        "bundle_id": bundle_id,
        **identity,
        "created_at": _utc_now(),
        "protocol": {
            "input_mutability": "immutable",
            "result_manifest": TRAINING_RESULT_MANIFEST_FORMAT,
            "control_database_included": False,
            "resume_supported": False,
        },
    }

    target = _new_directory_target(destination)
    stage = target.parent / f".{target.name}.tmp-{uuid4().hex}"
    try:
        stage.mkdir()
        artifact_destination = stage / "artifacts"
        artifact_destination.mkdir()
        for artifact_ref, expected_digest, _size in closure:
            source = artifacts.resolve_ref(artifact_ref)
            copied = artifact_destination.joinpath(*artifact_ref.split("/"))
            copied.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(source, copied)
            if _file_digest(copied) != expected_digest:
                raise RuntimeError(f"Artifact changed while exporting: {artifact_ref}")
        (stage / TRAINING_JOB_MANIFEST_NAME).write_bytes(canonical_json_bytes(manifest))
        os.replace(stage, target)
    except Exception:
        if stage.exists():
            shutil.rmtree(stage)
        raise
    return read_training_job_bundle(target)


def read_training_job_bundle(root: str | Path) -> PortableTrainingJob:
    bundle_root = Path(root).resolve(strict=True)
    if not bundle_root.is_dir():
        raise NotADirectoryError(str(bundle_root))
    document = parse_canonical_json_bytes(
        (bundle_root / TRAINING_JOB_MANIFEST_NAME).read_bytes(),
        max_bytes=MAX_PORTABLE_MANIFEST_BYTES,
    )
    if not isinstance(document, Mapping):
        raise ValueError("Training job manifest must be an object")
    expected = {
        "format",
        "bundle_id",
        "run_id",
        "attempt_id",
        "task_ref",
        "worker_spec",
        "publication",
        "artifacts",
        "created_at",
        "protocol",
    }
    if (
        set(document) != expected
        or document.get("format") != TRAINING_JOB_BUNDLE_FORMAT
    ):
        raise ValueError("Unsupported or malformed training job manifest")
    task_ref = _required_text(document, "task_ref")
    if task_ref != _CLASSIFICATION_TASK_REF:
        raise ValueError("Only classification job bundles are supported")
    worker_spec = document.get("worker_spec")
    publication_document = document.get("publication")
    if not isinstance(worker_spec, dict) or not isinstance(
        publication_document, Mapping
    ):
        raise ValueError("Training job payload is incomplete")
    if (
        worker_spec.get("artifact_root") != "artifacts"
        or worker_spec.get("output_dir") != "work"
    ):
        raise ValueError("Training job worker paths are not portable")
    if publication_document.get("artifact_root") != "artifacts" or (
        publication_document.get("work_dir") != "work"
    ):
        raise ValueError("Training job publication paths are not portable")
    publication = training_result_publication_request_from_document(
        publication_document
    )
    artifacts = _validate_artifact_entries(
        bundle_root, document.get("artifacts"), subtree="artifacts"
    )
    bundle_id = _required_text(document, "bundle_id")
    identity = {
        "run_id": _required_text(document, "run_id"),
        "attempt_id": _required_text(document, "attempt_id"),
        "task_ref": task_ref,
        "worker_spec": worker_spec,
        "publication": dict(publication_document),
        "artifacts": [
            {
                "artifact_ref": ref,
                "content_sha256": digest,
                "size_bytes": size,
                "path": f"artifacts/{ref}",
            }
            for ref, digest, size in artifacts
        ],
    }
    expected_id = (
        "training-job:" + hashlib.sha256(canonical_json_bytes(identity)).hexdigest()
    )
    if bundle_id != expected_id:
        raise ValueError("Training job bundle identity is invalid")
    if (
        publication.run_id != identity["run_id"]
        or publication.task_ref != task_ref
        or worker_spec.get("attempt_id") != identity["attempt_id"]
        or worker_spec.get("run_id") != identity["run_id"]
    ):
        raise ValueError("Training job identities disagree")
    return PortableTrainingJob(
        root=bundle_root,
        bundle_id=bundle_id,
        run_id=str(identity["run_id"]),
        attempt_id=str(identity["attempt_id"]),
        task_ref=task_ref,
        worker_spec=dict(worker_spec),
        publication=publication,
        artifacts=artifacts,
    )


def materialize_training_job(
    bundle_root: str | Path,
    execution_root: str | Path,
    *,
    execution: TrainingExecutionEvidence,
) -> MaterializedTrainingJob:
    """Create a private writable execution tree from an immutable bundle."""

    bundle = read_training_job_bundle(bundle_root)
    target = _new_directory_target(execution_root)
    stage = target.parent / f".{target.name}.tmp-{uuid4().hex}"
    try:
        stage.mkdir()
        shutil.copytree(bundle.root / "artifacts", stage / "artifacts")
        work = stage / "work"
        work.mkdir()
        spec = dict(bundle.worker_spec)
        spec["artifact_root"] = str((target / "artifacts").resolve(strict=False))
        spec["output_dir"] = str((target / "work").resolve(strict=False))
        spec_path = stage / "worker-spec.json"
        spec_path.write_bytes(canonical_json_bytes(spec))
        os.replace(stage, target)
    except Exception:
        if stage.exists():
            shutil.rmtree(stage)
        raise
    final_spec_path = target / "worker-spec.json"
    publication = replace(
        bundle.publication,
        artifact_root=str((target / "artifacts").resolve(strict=True)),
        work_dir=str((target / "work").resolve(strict=True)),
        execution=execution,
    )
    return MaterializedTrainingJob(
        bundle=bundle,
        execution_root=target,
        worker_spec_path=final_spec_path.resolve(strict=True),
        publication=publication,
    )


def publish_training_result_manifest(
    *,
    job: PortableTrainingJob,
    destination: str | Path,
    execution: TrainingExecutionEvidence,
    status: str,
    artifact_root: str | Path | None = None,
    published: PublishedTrainingResult | None = None,
    diagnostic: str | None = None,
) -> PortableTrainingResult:
    """Publish one terminal result. The canonical run-output remains authoritative."""

    if status not in _TERMINAL_STATES:
        raise ValueError("Training result status must be terminal")
    if job.publication.execution != execution:
        raise ValueError("Training result execution differs from the job bundle")
    if status == "completed":
        if artifact_root is None or published is None or diagnostic is not None:
            raise ValueError("Completed result publication is incomplete")
        refs = (
            (published.result.checkpoint_ref, published.result.checkpoint_digest),
            (published.result.metrics_ref, published.result.metrics_digest),
            (
                published.result.candidate_manifest_ref,
                published.result.candidate_manifest_digest,
            ),
            (published.output_manifest_ref, published.output_manifest_digest),
        )
        source_store = ArtifactStore(Path(artifact_root).resolve(strict=True))
        artifacts = tuple(
            (
                validate_artifact_ref(ref),
                validate_sha256_digest(digest),
                source_store.resolve_ref(ref).stat().st_size,
            )
            for ref, digest in refs
        )
        output_ref: str | None = published.output_manifest_ref
        output_digest: str | None = published.output_manifest_digest
    else:
        if published is not None or artifact_root is not None:
            raise ValueError("Non-completed result cannot contain output artifacts")
        artifacts = ()
        output_ref = None
        output_digest = None
        diagnostic = _bounded_diagnostic(diagnostic)

    manifest = {
        "format": TRAINING_RESULT_MANIFEST_FORMAT,
        "bundle_id": job.bundle_id,
        "run_id": job.run_id,
        "attempt_id": job.attempt_id,
        "status": status,
        "output_manifest_ref": output_ref,
        "output_manifest_digest": output_digest,
        "diagnostic": diagnostic,
        "execution": execution.to_document(),
        "artifacts": [
            {
                "artifact_ref": ref,
                "content_sha256": digest,
                "size_bytes": size,
                "path": f"artifacts/{ref}",
            }
            for ref, digest, size in artifacts
        ],
        "completed_at": _utc_now(),
    }
    target = _new_directory_target(destination)
    stage = target.parent / f".{target.name}.tmp-{uuid4().hex}"
    try:
        stage.mkdir()
        if artifacts:
            destination_store = stage / "artifacts"
            destination_store.mkdir()
            for ref, digest, _size in artifacts:
                copied = destination_store.joinpath(*ref.split("/"))
                copied.parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(source_store.resolve_ref(ref), copied)
                if _file_digest(copied) != digest:
                    raise RuntimeError(
                        f"Result artifact changed while exporting: {ref}"
                    )
        (stage / TRAINING_RESULT_MANIFEST_NAME).write_bytes(
            canonical_json_bytes(manifest)
        )
        os.replace(stage, target)
    except Exception:
        if stage.exists():
            shutil.rmtree(stage)
        raise
    return read_training_result_manifest(target, expected_job=job)


def read_training_result_manifest(
    root: str | Path,
    *,
    expected_job: PortableTrainingJob | None = None,
) -> PortableTrainingResult:
    result_root = Path(root).resolve(strict=True)
    document = parse_canonical_json_bytes(
        (result_root / TRAINING_RESULT_MANIFEST_NAME).read_bytes(),
        max_bytes=MAX_PORTABLE_MANIFEST_BYTES,
    )
    if not isinstance(document, Mapping):
        raise ValueError("Training result manifest must be an object")
    expected = {
        "format",
        "bundle_id",
        "run_id",
        "attempt_id",
        "status",
        "output_manifest_ref",
        "output_manifest_digest",
        "diagnostic",
        "execution",
        "artifacts",
        "completed_at",
    }
    if set(document) != expected or document.get("format") != (
        TRAINING_RESULT_MANIFEST_FORMAT
    ):
        raise ValueError("Unsupported or malformed training result manifest")
    status = _required_text(document, "status")
    if status not in _TERMINAL_STATES:
        raise ValueError("Training result is not terminal")
    execution = TrainingExecutionEvidence.from_document(document.get("execution"))
    artifacts = _validate_artifact_entries(
        result_root, document.get("artifacts"), subtree="artifacts"
    )
    output_ref = _optional_text(document.get("output_manifest_ref"))
    output_digest = _optional_digest(document.get("output_manifest_digest"))
    diagnostic = _optional_text(document.get("diagnostic"))
    if status == "completed":
        if output_ref is None or output_digest is None or diagnostic is not None:
            raise ValueError("Completed result manifest is incomplete")
        if (output_ref, output_digest) not in {
            (ref, digest) for ref, digest, _size in artifacts
        }:
            raise ValueError("Output manifest is absent from the result closure")
    elif artifacts or output_ref is not None or output_digest is not None:
        raise ValueError("Failed or cancelled result contains output artifacts")
    bundle_id = _required_text(document, "bundle_id")
    run_id = _required_text(document, "run_id")
    attempt_id = _required_text(document, "attempt_id")
    if expected_job is not None and (
        bundle_id,
        run_id,
        attempt_id,
    ) != (
        expected_job.bundle_id,
        expected_job.run_id,
        expected_job.attempt_id,
    ):
        raise ValueError("Training result does not belong to the expected job")
    if expected_job is not None and expected_job.publication.execution != execution:
        raise ValueError("Training result execution differs from the expected job")
    return PortableTrainingResult(
        root=result_root,
        bundle_id=bundle_id,
        run_id=run_id,
        attempt_id=attempt_id,
        status=status,
        output_manifest_ref=output_ref,
        output_manifest_digest=output_digest,
        diagnostic=diagnostic,
        artifacts=artifacts,
        execution=execution,
    )


def import_training_result(
    result_root: str | Path,
    *,
    expected_job: PortableTrainingJob,
    artifact_root: str | Path,
) -> TrainingRunResult:
    """Import generated artifacts, publishing run-output into the store last."""

    portable = read_training_result_manifest(result_root, expected_job=expected_job)
    if portable.status != "completed":
        raise RuntimeError(portable.diagnostic or f"Training {portable.status}")
    if portable.output_manifest_ref is None or portable.output_manifest_digest is None:
        raise RuntimeError("Completed portable result has no output manifest")
    destination = ArtifactStore(Path(artifact_root).resolve(strict=True))
    ordered = sorted(
        portable.artifacts,
        key=lambda item: item[0] == portable.output_manifest_ref,
    )
    for ref, digest, size in ordered:
        current = destination.current_digest(ref)
        if current is not None:
            if current != digest:
                raise RuntimeError(f"Local artifact conflicts with result: {ref}")
            continue
        destination.write_file(
            ref,
            portable.root.joinpath("artifacts", *ref.split("/")),
            expected_source_digest=digest,
            max_bytes=size,
            producer="training_experiments.portable_training",
        )
    result = load_training_run_result(
        artifact_root=destination.root_dir,
        output_manifest_ref=portable.output_manifest_ref,
        output_manifest_digest=portable.output_manifest_digest,
    )
    if dict(result.execution) != portable.execution.to_document():
        raise RuntimeError("Imported run output execution differs from its manifest")
    return result


def _collect_artifact_closure(
    artifacts: ArtifactStore,
    *,
    initial: tuple[tuple[str, str], ...],
) -> tuple[tuple[str, str, int], ...]:
    expected: dict[str, str] = {}
    queue = list(initial)
    while queue:
        ref, digest = queue.pop()
        ref = validate_artifact_ref(ref)
        digest = validate_sha256_digest(digest)
        previous = expected.get(ref)
        if previous is not None:
            if previous != digest:
                raise ValueError(f"Artifact closure has conflicting digests: {ref}")
            continue
        if artifacts.current_digest(ref) != digest:
            raise RuntimeError(f"Artifact closure input changed: {ref}")
        expected[ref] = digest
        source = artifacts.resolve_ref(ref)
        if source.stat().st_size > MAX_DISCOVERABLE_DOCUMENT_BYTES:
            continue
        for child_ref, child_digest in _discover_artifact_links(source, artifacts):
            queue.append((child_ref, child_digest))
    return tuple(
        sorted(
            (
                ref,
                digest,
                artifacts.resolve_ref(ref).stat().st_size,
            )
            for ref, digest in expected.items()
        )
    )


def _discover_artifact_links(
    path: Path,
    artifacts: ArtifactStore,
) -> tuple[tuple[str, str], ...]:
    name = path.name.lower()
    documents: list[object] = []
    try:
        if name.endswith(".json"):
            documents.append(json.loads(path.read_text(encoding="utf-8")))
        elif name.endswith(".jsonl"):
            with path.open("r", encoding="utf-8") as stream:
                documents.extend(json.loads(line) for line in stream if line.strip())
    except (UnicodeDecodeError, json.JSONDecodeError):
        return ()
    discovered: dict[str, str] = {}

    def visit(value: object) -> None:
        if isinstance(value, Mapping):
            for key, candidate in value.items():
                if isinstance(candidate, str) and str(key).endswith("_ref"):
                    try:
                        ref = validate_artifact_ref(candidate)
                    except (TypeError, ValueError):
                        continue
                    prefix = str(key)[: -len("_ref")]
                    paired = value.get(
                        "content_sha256"
                        if key == "artifact_ref"
                        else f"{prefix}_digest"
                    )
                    actual = artifacts.current_digest(ref)
                    if actual is None:
                        if paired is not None:
                            validate_sha256_digest(paired)
                            raise RuntimeError(f"Referenced artifact is missing: {ref}")
                        continue
                    digest = (
                        actual if paired is None else validate_sha256_digest(paired)
                    )
                    if digest != actual:
                        raise RuntimeError(f"Referenced artifact digest changed: {ref}")
                    previous = discovered.get(ref)
                    if previous is not None and previous != digest:
                        raise ValueError(f"Referenced artifact digests conflict: {ref}")
                    discovered[ref] = digest
                visit(candidate)
        elif isinstance(value, list):
            for item in value:
                visit(item)

    for document in documents:
        visit(document)
    return tuple(sorted(discovered.items()))


def _validate_artifact_entries(
    root: Path,
    value: object,
    *,
    subtree: str,
) -> tuple[tuple[str, str, int], ...]:
    if not isinstance(value, list):
        raise ValueError("Portable artifact manifest must be a list")
    result: list[tuple[str, str, int]] = []
    seen: set[str] = set()
    for entry in value:
        if not isinstance(entry, Mapping) or set(entry) != {
            "artifact_ref",
            "content_sha256",
            "size_bytes",
            "path",
        }:
            raise ValueError("Portable artifact entry is malformed")
        ref = validate_artifact_ref(entry["artifact_ref"])
        digest = validate_sha256_digest(entry["content_sha256"])
        size_value = entry["size_bytes"]
        if type(size_value) is not int:
            raise ValueError("Portable artifact size must be int")
        size = size_value
        if size < 0 or ref in seen:
            raise ValueError("Portable artifact entry identity is invalid")
        expected_path = f"{subtree}/{ref}"
        if entry["path"] != expected_path:
            raise ValueError("Portable artifact path differs from its reference")
        path = root.joinpath(subtree, *ref.split("/"))
        if not path.is_file() or path.is_symlink() or path.stat().st_size != size:
            raise ValueError(f"Portable artifact file is invalid: {ref}")
        if _file_digest(path) != digest:
            raise ValueError(f"Portable artifact digest differs: {ref}")
        seen.add(ref)
        result.append((ref, digest, size))
    return tuple(result)


def _new_directory_target(value: str | Path) -> Path:
    target = Path(value).expanduser().resolve(strict=False)
    parent = target.parent.resolve(strict=True)
    if not parent.is_dir():
        raise NotADirectoryError(str(parent))
    if target.exists():
        raise FileExistsError(str(target))
    return target


def _file_digest(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return f"sha256:{digest.hexdigest()}"


def _required_text(source: Mapping[str, object], field: str) -> str:
    value = source.get(field)
    if type(value) is not str or not value:
        raise ValueError(f"Portable training document is missing {field}")
    return value


def _required_digest(source: Mapping[str, object], field: str) -> str:
    return validate_sha256_digest(_required_text(source, field))


def _optional_text(value: object) -> str | None:
    if value is None:
        return None
    if type(value) is not str or not value:
        raise ValueError("Portable training document has invalid optional text")
    return value


def _optional_digest(value: object) -> str | None:
    text = _optional_text(value)
    return None if text is None else validate_sha256_digest(text)


def _bounded_diagnostic(value: str | None) -> str:
    diagnostic = str(value or "Training executor ended without a diagnostic").strip()
    return diagnostic[:8000]


def _utc_now() -> str:
    return datetime.now(UTC).isoformat().replace("+00:00", "Z")


__all__ = [
    "MaterializedTrainingJob",
    "PortableTrainingJob",
    "PortableTrainingResult",
    "TRAINING_JOB_BUNDLE_FORMAT",
    "TRAINING_JOB_MANIFEST_NAME",
    "TRAINING_RESULT_MANIFEST_FORMAT",
    "TRAINING_RESULT_MANIFEST_NAME",
    "export_training_job_bundle",
    "import_training_result",
    "materialize_training_job",
    "publish_training_result_manifest",
    "read_training_job_bundle",
    "read_training_result_manifest",
]
