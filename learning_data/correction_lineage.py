"""Create an editable correction draft from one evaluated DatasetVersion."""

from __future__ import annotations

from contextlib import ExitStack, closing
from dataclasses import dataclass
import json
import logging
import os
from pathlib import Path
import sqlite3
import tempfile

from project_core import ArtifactStore, validate_artifact_ref
from project_core.validation import validate_sha256_digest

from .contracts import require_valid_dataset_version
from .dataset_version import utc_now
from .image_draft import require_display_name, require_stable_id
from screph_process.messages import translate


class CorrectionDraftError(RuntimeError):
    pass


logger = logging.getLogger(__name__)


@dataclass(frozen=True, slots=True)
class CorrectionDraftLineage:
    parent_version_ref: str
    parent_version_digest: str
    evaluation_run_id: str
    evaluation_metrics_ref: str
    evaluation_metrics_digest: str
    correction_sample_ids: tuple[str, ...]

    def __post_init__(self) -> None:
        validate_artifact_ref(self.parent_version_ref)
        validate_sha256_digest(self.parent_version_digest)
        require_stable_id(self.evaluation_run_id, "evaluation_run_id")
        validate_artifact_ref(self.evaluation_metrics_ref)
        validate_sha256_digest(self.evaluation_metrics_digest)
        sample_ids = tuple(
            require_stable_id(value, "correction_sample_id")
            for value in self.correction_sample_ids
        )
        if not sample_ids or len(sample_ids) != len(set(sample_ids)):
            raise ValueError("correction_sample_ids must be non-empty and unique")
        object.__setattr__(self, "correction_sample_ids", sample_ids)


@dataclass(frozen=True, slots=True)
class CorrectionDraftForkRequest:
    source_database_path: str
    destination_database_path: str
    artifact_root: str
    new_draft_id: str
    new_name: str
    lineage: CorrectionDraftLineage

    def __post_init__(self) -> None:
        if not self.source_database_path:
            raise ValueError("source_database_path is required")
        if not self.destination_database_path:
            raise ValueError("destination_database_path is required")
        if not self.artifact_root:
            raise ValueError("artifact_root is required")
        require_stable_id(self.new_draft_id, "new_draft_id")
        require_display_name(self.new_name, "new draft name")
        if not isinstance(self.lineage, CorrectionDraftLineage):
            raise TypeError("lineage must be CorrectionDraftLineage")


@dataclass(frozen=True, slots=True)
class ForkedCorrectionDraft:
    database_path: str
    draft_id: str
    name: str
    task_ref: str
    revision: int
    lineage: CorrectionDraftLineage


def _read_json_artifact(
    artifacts: ArtifactStore,
    artifact_ref: str,
    expected_digest: str,
) -> dict[str, object]:
    if artifacts.current_digest(artifact_ref) != expected_digest:
        raise CorrectionDraftError(f"Artifact digest changed: {artifact_ref}")
    payload = json.loads(artifacts.resolve_ref(artifact_ref).read_text("utf-8"))
    if not isinstance(payload, dict):
        raise CorrectionDraftError(f"Artifact is not a JSON object: {artifact_ref}")
    return payload


def fork_correction_draft(
    request: CorrectionDraftForkRequest,
) -> ForkedCorrectionDraft:
    if not isinstance(request, CorrectionDraftForkRequest):
        raise TypeError("request must be CorrectionDraftForkRequest")

    active_path = Path(request.source_database_path).resolve(strict=True)
    destination_path = Path(request.destination_database_path).resolve(strict=False)
    if destination_path.exists():
        raise FileExistsError(destination_path)
    artifacts = ArtifactStore(Path(request.artifact_root).resolve(strict=True))
    lineage = request.lineage
    parent = _read_json_artifact(
        artifacts,
        lineage.parent_version_ref,
        lineage.parent_version_digest,
    )
    require_valid_dataset_version(parent)
    provenance = _read_json_artifact(
        artifacts,
        str(parent["source_provenance_ref"]),
        str(parent["source_provenance_digest"]),
    )
    if (
        artifacts.current_digest(lineage.evaluation_metrics_ref)
        != lineage.evaluation_metrics_digest
    ):
        raise CorrectionDraftError("Evaluation metrics digest changed")
    snapshot_ref = str(parent["draft_snapshot_ref"])
    snapshot_digest = str(parent["draft_snapshot_digest"])
    if artifacts.current_digest(snapshot_ref) != snapshot_digest:
        raise CorrectionDraftError("DatasetVersion draft snapshot digest changed")
    snapshot_path = artifacts.resolve_ref(snapshot_ref)

    sources = ExitStack()
    try:
        active = sources.enter_context(closing(sqlite3.connect(
            f"{active_path.as_uri()}?mode=ro", uri=True, isolation_level=None,
        )))
        active.row_factory = sqlite3.Row
        source = sources.enter_context(closing(sqlite3.connect(
            f"{snapshot_path.as_uri()}?mode=ro", uri=True, isolation_level=None,
        )))
        source.row_factory = sqlite3.Row
    except BaseException:
        sources.close()
        raise
    staging: Path | None = None
    published = False
    try:
        active_draft = active.execute(
            "SELECT draft_id, task_ref FROM draft WHERE singleton = 1"
        ).fetchone()
        snapshot_draft = source.execute(
            "SELECT draft_id, name, task_ref, revision FROM draft WHERE singleton = 1"
        ).fetchone()
        if active_draft is None or snapshot_draft is None:
            raise CorrectionDraftError("Dataset draft metadata is missing")
        if str(parent["dataset_id"]) != str(active_draft["draft_id"]) or str(
            parent["task_ref"]
        ) != str(active_draft["task_ref"]):
            raise CorrectionDraftError(
                translate(
                    "LearningMessages",
                    "Кандидат модели относится к другому черновику датасета",
                )
            )
        if (
            str(parent["dataset_id"]) != str(snapshot_draft["draft_id"])
            or str(parent["task_ref"]) != str(snapshot_draft["task_ref"])
            or str(provenance.get("draft_id")) != str(snapshot_draft["draft_id"])
            or int(provenance.get("draft_revision", -1))
            != int(snapshot_draft["revision"])
        ):
            raise CorrectionDraftError(
                "DatasetVersion draft snapshot does not match its provenance"
            )
        if request.new_draft_id == str(active_draft["draft_id"]):
            raise CorrectionDraftError("Correction draft requires a new draft ID")
        existing_sample_ids = {
            str(row[0]) for row in source.execute("SELECT sample_id FROM samples")
        }
        missing = tuple(
            sample_id
            for sample_id in lineage.correction_sample_ids
            if sample_id not in existing_sample_ids
        )
        if missing:
            raise CorrectionDraftError(
                "Evaluation errors reference missing samples: " + ", ".join(missing)
            )

        destination_path.parent.mkdir(parents=True, exist_ok=True)
        staging = Path(tempfile.mkdtemp(
            prefix=".screph-correction-", dir=destination_path.parent
        ))
        staged_path = staging / "draft.sqlite3"
        destination = sqlite3.connect(staged_path, isolation_level=None)
        try:
            source.backup(destination)
            destination.execute("PRAGMA journal_mode = DELETE")
            destination.execute("PRAGMA synchronous = FULL")
            destination.execute("PRAGMA foreign_keys = ON")
            destination.execute("BEGIN IMMEDIATE")
            _write_correction_metadata(destination, request)
            destination.commit()
            if tuple(destination.execute("PRAGMA quick_check")) != (("ok",),):
                raise CorrectionDraftError("Correction draft failed SQLite quick_check")
        finally:
            destination.close()
        with staged_path.open("r+b") as stream:
            os.fsync(stream.fileno())
        # Construct the receipt before commit; no fallible destination read or
        # cleanup is allowed to turn a published draft into an apparent failure.
        result = ForkedCorrectionDraft(
            database_path=str(destination_path),
            draft_id=request.new_draft_id,
            name=require_display_name(request.new_name, "new draft name"),
            task_ref=str(parent["task_ref"]),
            revision=1,
            lineage=lineage,
        )
        # A hard link publishes the completed SQLite file atomically and fails
        # if another owner claimed the destination. Never clean up that name.
        sources.close()
        os.link(staged_path, destination_path)
        published = True
        return result
    finally:
        try:
            sources.close()
        finally:
            _cleanup_staging(staging, published=published)


def _cleanup_staging(staging: Path | None, *, published: bool) -> None:
    if staging is not None:
        try:
            (staging / "draft.sqlite3").unlink(missing_ok=True)
            staging.rmdir()
        except OSError:
            # Keep the committed receipt (or original preparation error).
            # The private retained staging path is available for recovery.
            logger.warning(
                "Correction draft staging cleanup failed: %s (published=%s)",
                staging, published, exc_info=True,
            )


def _write_correction_metadata(
    destination: sqlite3.Connection, request: CorrectionDraftForkRequest,
) -> None:
    lineage = request.lineage
    now = utc_now()
    destination.execute(
        """
        UPDATE draft
        SET draft_id = ?, name = ?, revision = 1,
            parent_version_ref = ?, parent_version_digest = ?,
            correction_run_id = ?, correction_metrics_ref = ?,
            correction_metrics_digest = ?, created_at = ?, updated_at = ?
        WHERE singleton = 1
        """,
        (
            request.new_draft_id,
            require_display_name(request.new_name, "new draft name"),
            lineage.parent_version_ref,
            lineage.parent_version_digest,
            lineage.evaluation_run_id,
            lineage.evaluation_metrics_ref,
            lineage.evaluation_metrics_digest,
            now,
            now,
        ),
    )
    destination.execute("DELETE FROM correction_samples")
    destination.executemany(
        """
        INSERT INTO correction_samples(sample_id, ordinal)
        VALUES (?, ?)
        """,
        tuple(
            (sample_id, ordinal)
            for ordinal, sample_id in enumerate(lineage.correction_sample_ids)
        ),
    )


__all__ = [
    "CorrectionDraftError",
    "CorrectionDraftForkRequest",
    "CorrectionDraftLineage",
    "ForkedCorrectionDraft",
    "fork_correction_draft",
]
