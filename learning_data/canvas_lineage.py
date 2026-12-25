"""Read exact membership of Canvas imports in immutable DatasetVersions."""

from __future__ import annotations

from collections.abc import Callable, Mapping
from contextlib import closing
from dataclasses import dataclass
import sqlite3

from project_core import ArtifactReader, MAX_CANONICAL_JSON_BYTES, sha256_bytes
from project_core.serialization import parse_canonical_json_bytes

from .contracts import require_valid_dataset_version
from .dataset_version import read_verified_jsonl
from .source_evidence import parse_source_evidence_link


@dataclass(frozen=True, slots=True)
class CanvasImportReference:
    element_id: str
    dataset_id: str
    sample_id: str
    annotation_id: str
    annotation_revision: int
    materialized_revision: int
    evidence_ref: str
    evidence_digest: str
    source_ref: str
    source_digest: str
    reused_sample: bool

    @classmethod
    def from_receipt(cls, row: Mapping[str, object], *, element_id: str) -> CanvasImportReference:
        """Copy only the fields needed from a validated Canvas receipt."""
        return cls(element_id, row["dataset_id"], row["sample_id"], row["annotation_id"],
                   row["annotation_revision"], row["materialized_revision"],
                   row["evidence_ref"], row["evidence_digest"], row["source_ref"],
                   row["source_digest"], row["reused_sample"])


@dataclass(frozen=True, slots=True)
class CanvasDatasetVersion:
    dataset_id: str
    version_id: str
    version_ref: str
    version_digest: str
    draft_revision: int
    task_ref: str


@dataclass(frozen=True, slots=True)
class CanvasVersionMembership:
    element_id: str
    dataset_id: str
    sample_id: str
    annotation_id: str
    version_ref: str
    version_digest: str
    role: str
    annotation_revision: int
    materialized_revision: int
    receipt_annotation_revision: int


@dataclass(frozen=True, slots=True)
class _ImportEvidence:
    receipt: CanvasImportReference
    media_ref: str
    media_digest: str
    entry_id: str
    split_group_id: str


def read_lineage_document(artifacts: ArtifactReader, ref: str, digest: str) -> dict:
    """Validate the same bytes used for a dataset, experiment or model identity."""
    encoded = artifacts.read_bytes(ref, max_bytes=MAX_CANONICAL_JSON_BYTES)
    if sha256_bytes(encoded) != digest:
        raise ValueError("Immutable artifact changed")
    payload = parse_canonical_json_bytes(encoded, max_bytes=MAX_CANONICAL_JSON_BYTES)
    if not isinstance(payload, dict):
        raise ValueError("Immutable artifact is not an object")
    return payload


def _import_evidence(artifacts: ArtifactReader, receipt: CanvasImportReference) -> _ImportEvidence:
    receipt_payload = read_lineage_document(artifacts, receipt.evidence_ref, receipt.evidence_digest)
    if (receipt_payload["format"] != "screph.selector-dataset-import.v1"
            or receipt_payload["source_kind"] != "selector"
            or receipt_payload["dataset_id"] != receipt.dataset_id):
        raise ValueError("Import evidence belongs to another dataset")
    entry = receipt_payload["entry"]
    provenance = receipt_payload["provenance"]
    route = provenance["route"]
    if route == "canvas_source":
        source_digest = receipt_payload["source_image_sha256"]
        source_ref = receipt_payload["source_image_ref"]
    elif route == "roi_result_to_dataset":
        if provenance["element_id"] != receipt.element_id:
            raise ValueError("CV import evidence belongs to another element")
        geometry = provenance["selection_geometry"]
        # A CV result's media hash describes the derived output. Its selection
        # geometry binds the original Canvas image revision used by the receipt.
        source_digest = geometry["source"]["revision"]
        source_ref = provenance["canonical_source_identity_ref"]
    else:
        raise ValueError("Unknown Canvas import route")
    if (source_digest.removeprefix("sha256:") != receipt.source_digest.removeprefix("sha256:")
            or (source_ref and receipt.source_ref and source_ref != receipt.source_ref)):
        raise ValueError("Import evidence does not describe the receipted source")
    media_ref, media_digest = entry["media_ref"], entry["media_digest"]
    if artifacts.current_digest(media_ref) != media_digest:
        raise ValueError("Imported media changed")
    return _ImportEvidence(receipt, media_ref, media_digest, entry["entry_id"], entry["split_group_id"])


def _receipt_source_matches(source_ref: str, evidence: _ImportEvidence) -> bool:
    link = parse_source_evidence_link(source_ref)
    return link is not None and (
        link.artifact_ref, link.content_sha256, link.entry_id, link.split_group_id
    ) == (
        evidence.receipt.evidence_ref, evidence.receipt.evidence_digest,
        evidence.entry_id, evidence.split_group_id,
    )


def _index(rows, key):
    result = {row[key]: row for row in rows}
    if len(result) != len(rows):
        raise ValueError("Duplicate frozen index identity")
    return result


def _membership_data(artifacts, manifest):
    def rows(name):
        return read_verified_jsonl(artifacts, manifest[f"{name}_ref"], manifest[f"{name}_digest"])

    samples = _index(rows("sample_index"), "sample_id")
    media = _index(rows("media_manifest"), "sample_id")
    splits = _index(rows("split"), "sample_id")
    if (samples.keys() != media.keys() or samples.keys() != splits.keys()
            or len(samples) != manifest["sample_count"]
            or any(row["role"] not in {"train", "validation", "test"} for row in splits.values())):
        raise ValueError("Frozen membership and split disagree")
    groups = {}
    for row in splits.values():
        if groups.setdefault(row["group_id"], row["role"]) != row["role"]:
            raise ValueError("Frozen split group crosses roles")
    if (any(row["role"] == "test" for row in splits.values())) != (manifest["test_policy"] == "locked"):
        raise ValueError("Frozen test membership disagrees with policy")
    task = manifest["task_ref"].split(".", 1)[0]
    transforms = _index(manifest["materialized_transforms"], "transform_ref")
    transform = transforms[f"transform:{task}-training-view-v1"]
    training = _index(read_verified_jsonl(artifacts, transform["artifact_ref"], transform["content_sha256"]), "sample_id")
    expected_training = {sample_id for sample_id, row in splits.items() if row["role"] != "test"}
    if training.keys() != expected_training or any(
        (row["split"], row["group_id"], row["artifact_ref"], row["content_sha256"]) != (
            splits[sample_id]["role"], splits[sample_id]["group_id"], media[sample_id]["artifact_ref"],
            media[sample_id]["content_sha256"],
        ) for sample_id, row in training.items()
    ):
        raise ValueError("Frozen training materialization disagrees with its split")
    if manifest["test_policy"] == "locked":
        transform = transforms[f"transform:{task}-locked-test-view-v1"]
        # The split contains test membership. Verify the immutable locked test
        # dependency without loading its annotations or projecting its rows.
        if artifacts.current_digest(transform["artifact_ref"]) != transform["content_sha256"]:
            raise ValueError("Locked test materialization changed")
    return samples, media, splits


def _matching_memberships(artifacts, version, manifest, provenance, sources, evidence_rows, samples, media, splits,
                          check_cancelled):
    task_ref = version.task_ref
    annotation_schema = {
        "detection.axis_aligned_boxes.v1": ("objects", "object_id", "geometry_revision"),
        "segmentation.instance_masks.v1": ("instances", "instance_id", "mask_revision"),
    }.get(task_ref)
    annotation_rows = read_verified_jsonl(
        artifacts, manifest["annotation_index_ref"], manifest["annotation_index_digest"],
    )
    annotations = _index(annotation_rows, annotation_schema[1] if annotation_schema else "sample_id")
    if any(row["sample_id"] not in samples for row in annotations.values()):
        raise ValueError("Frozen annotation is outside the sample index")
    if annotation_schema is not None:
        annotation_sources = _index(provenance["annotations"], "annotation_id")
        if annotations.keys() != annotation_sources.keys() or any(
            (row["source_ref"], row["source_kind"]) != (annotation_sources[annotation_id]["source_ref"],
                                                       annotation_sources[annotation_id]["source_kind"])
            for annotation_id, row in annotations.items()
        ):
            raise ValueError("Frozen annotation index and provenance disagree")
    elif annotations.keys() != samples.keys():
        raise ValueError("Frozen classification labels disagree with sample membership")
    snapshot_ref = manifest["draft_snapshot_ref"]
    if artifacts.current_digest(snapshot_ref) != manifest["draft_snapshot_digest"]:
        raise ValueError("Frozen draft snapshot changed")
    snapshot = artifacts.resolve_ref(snapshot_ref)
    result = []
    # This database is the immutable published snapshot. It has no connection
    # to the mutable GUI draft or its thread-bound stores.
    with closing(sqlite3.connect(f"{snapshot.as_uri()}?mode=ro&immutable=1", uri=True)) as connection:
        connection.row_factory = sqlite3.Row
        draft = connection.execute("SELECT draft_id, task_ref, revision FROM draft WHERE singleton=1").fetchone()
        if draft is None or tuple(draft) != (version.dataset_id, task_ref, version.draft_revision):
            raise ValueError("Frozen draft identity disagrees with DatasetVersion")
        for evidence in evidence_rows:
            check_cancelled()
            receipt = evidence.receipt
            sample_id = receipt.sample_id
            if sample_id not in samples:
                continue
            media_row = media[sample_id]
            source = sources[sample_id]
            if (media_row["artifact_ref"], media_row["content_sha256"]) != (evidence.media_ref, evidence.media_digest):
                continue
            sample = connection.execute(
                "SELECT artifact_ref, content_sha256, source_ref, excluded FROM samples WHERE sample_id=?",
                (sample_id,),
            ).fetchone()
            if (sample is None or sample["excluded"] != 0
                    or (sample["artifact_ref"], sample["content_sha256"], sample["source_ref"])
                    != (evidence.media_ref, evidence.media_digest, source["source_ref"])):
                raise ValueError("Frozen sample index disagrees with its draft snapshot")
            if not receipt.reused_sample and not _receipt_source_matches(source["source_ref"], evidence):
                continue
            # A reused import deliberately retains the original sample's source
            # link. The exact sample ID and media ref+digest still prove sample
            # membership. Annotation identity requires its own import link.
            role = splits[sample_id]["role"]

            def membership(annotation_id="", annotation_revision=0):
                return CanvasVersionMembership(receipt.element_id, receipt.dataset_id, sample_id,
                    annotation_id, version.version_ref, version.version_digest, role,
                    annotation_revision, receipt.materialized_revision, receipt.annotation_revision)

            result.append(membership())
            if not receipt.annotation_id or annotation_schema is None:
                continue
            annotation = annotations.get(receipt.annotation_id)
            if (annotation is None or annotation["sample_id"] != sample_id
                    or not annotation["source_ref"]
                    or not _receipt_source_matches(annotation["source_ref"], evidence)):
                continue
            table, id_field, revision_field = annotation_schema
            frozen = connection.execute(
                f"SELECT {revision_field}, sample_id, source_ref FROM {table} WHERE {id_field}=?",
                (receipt.annotation_id,),
            ).fetchone()
            if (frozen is None or frozen["sample_id"] != sample_id
                    or frozen["source_ref"] != annotation["source_ref"]):
                raise ValueError("Frozen annotation identity disagrees with import evidence")
            result.append(membership(receipt.annotation_id, frozen[revision_field]))
    if artifacts.current_digest(snapshot_ref) != manifest["draft_snapshot_digest"]:
        raise ValueError("Frozen draft snapshot changed while reading membership")
    return tuple(result)


def read_canvas_dataset_lineage(
    artifacts: ArtifactReader,
    receipts: tuple[CanvasImportReference, ...],
    *, check_cancelled: Callable[[], None],
) -> tuple[tuple[CanvasDatasetVersion, ...], tuple[CanvasVersionMembership, ...], tuple[str, ...]]:
    """Publish only verified positive membership; absent samples have no role."""
    issues = []
    evidence_by_dataset = {}
    for receipt in receipts:
        check_cancelled()
        try:
            evidence = _import_evidence(artifacts, receipt)
        except (OSError, ValueError, TypeError, KeyError, RuntimeError, AttributeError):
            issues.append("invalid_import_evidence")
            continue
        evidence_by_dataset.setdefault(receipt.dataset_id, []).append(evidence)
    versions, memberships = [], []
    seen_versions, duplicate_versions = set(), set()
    for path in sorted(artifacts.root_dir.glob("datasets/*/versions/*/manifest.json")):
        check_cancelled()
        try:
            ref = path.relative_to(artifacts.root_dir).as_posix()
            digest = artifacts.current_digest(ref)
            if digest is None:
                raise ValueError("DatasetVersion disappeared during inspection")
            manifest = read_lineage_document(artifacts, ref, digest)
            require_valid_dataset_version(manifest)
            provenance = read_lineage_document(artifacts, manifest["source_provenance_ref"],
                                               manifest["source_provenance_digest"])
            provenance_format = f"screph.{manifest['task_ref'].split('.', 1)[0]}-source-provenance.v1"
            if (provenance["format"] != provenance_format or provenance["draft_id"] != manifest["dataset_id"]
                    or type(provenance["draft_revision"]) is not int):
                raise ValueError("DatasetVersion provenance belongs to another draft")
            version = CanvasDatasetVersion(manifest["dataset_id"], manifest["version_id"], ref, digest,
                                           provenance["draft_revision"], manifest["task_ref"])
            samples, media, splits = _membership_data(artifacts, manifest)
            sources = _index(provenance["sources"], "sample_id")
            if samples.keys() != sources.keys():
                raise ValueError("Frozen source provenance and sample index disagree")
            evidence = evidence_by_dataset.get(version.dataset_id, ())
            check_cancelled()
            version_memberships = _matching_memberships(artifacts, version, manifest, provenance, sources,
                                                        evidence, samples, media, splits, check_cancelled)
        except (OSError, ValueError, TypeError, KeyError, RuntimeError, sqlite3.Error):
            issues.append("invalid_dataset_version")
            continue
        versions.append(version)
        memberships.extend(version_memberships)
        key = version.dataset_id, version.version_id
        if key in seen_versions:
            duplicate_versions.add(key)
            issues.append("conflicting_dataset_version")
        seen_versions.add(key)
    versions = tuple(row for row in versions if (row.dataset_id, row.version_id) not in duplicate_versions)
    refs = {row.version_ref for row in versions}
    memberships = tuple(row for row in memberships if row.version_ref in refs)
    return versions, memberships, tuple(sorted(set(issues)))
