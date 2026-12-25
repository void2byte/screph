"""Preserve CV pixel provenance when a runtime bundle becomes a project artifact."""
from __future__ import annotations

from copy import deepcopy
from typing import Any

from project_core.storage import ArtifactRecord, ArtifactStore
from screen_selector.cv.image_artifacts.reader import is_image_view
from .cv_import_image_evidence import CVImportImageEvidence
from screen_selector.selector.persistence.write_report import WriteReport


def import_coordinate_contract(
    original_asset: dict[str, Any],
    record: ArtifactRecord,
    *,
    source_root: str,
    target_store: ArtifactStore,
    write_report: WriteReport | None,
    image_evidence: CVImportImageEvidence,
) -> dict[str, Any]:
    """Copy declared source evidence unchanged and rebind the output frame reference.

    Source references also occur inside immutable recipes and structured results;
    retaining their relative paths keeps those documents valid after relocation.
    """
    expected = str(original_asset.get("sha256") or "").removeprefix("sha256:")
    if expected and record.content_sha256.removeprefix("sha256:") != expected:
        raise ValueError(f"CV output hash mismatch: {record.artifact_ref}")
    contract = deepcopy(original_asset.get("coordinate_contract") or {})
    canonical_ref = str(contract.get("canonical_source_ref") or "")
    if canonical_ref:
        if not source_root:
            raise ValueError("Mapped CV output has no source artifact root")
        source_store = ArtifactStore(source_root)
        for ref in dict.fromkeys((canonical_ref, contract.get("source_image_artifact_ref"))):
            if not ref:
                continue
            source_path = source_store.resolve_ref(ref)
            if not source_path.is_file():
                raise ValueError(f"CV spatial source is unavailable: {ref}")
            image_size = image_evidence.dimensions(source_path)
            if ref == canonical_ref:
                size = contract.get("canonical_source_size_px") or {}
                if size != image_size:
                    raise ValueError("CV canonical source size does not match its mapping")
            source_digest = source_store.current_digest(ref)
            if ref == canonical_ref:
                expected_source = str(contract.get("canonical_source_sha256") or "").removeprefix("sha256:")
                if not expected_source or str(source_digest).removeprefix("sha256:") != expected_source:
                    raise ValueError("CV canonical source hash does not match its mapping")
            existing_digest = target_store.current_digest(ref)
            if existing_digest is not None:
                if existing_digest != source_digest:
                    raise ValueError(f"CV spatial source conflicts with the project artifact: {ref}")
            if is_image_view(source_path):
                copied = image_evidence.copy(
                    source_path, target_store, expected_sha256=source_digest, producer="data_manager",
                )
                if copied.artifact_ref != ref:
                    raise ValueError("CV image dependency reference changed during import")
            elif existing_digest is None:
                target_store.write_file(
                    ref, source_path, expected_source_digest=source_digest,
                    media_type="image/png", producer="data_manager",
                )
            if write_report is not None:
                write_report.add_artifact(
                    "canonical_source" if ref == canonical_ref else "source_image",
                    artifact_ref=ref, path=str(target_store.resolve_ref(ref)), role="source",
                )
    transform = contract.get("output_to_source_transform")
    old_ref = original_asset.get("artifact_ref") or original_asset.get("ref")
    if isinstance(transform, dict) and transform.get("source_frame_ref") == old_ref:
        transform["source_frame_ref"] = record.artifact_ref
    return contract


def import_source_assets(
    metadata: dict[str, Any], *, source_root: str, target_store: ArtifactStore,
    image_evidence: CVImportImageEvidence,
) -> dict[str, Any]:
    """Keep the verified source envelopes required by Learning after a cold reload."""
    result: dict[str, Any] = {}
    for key in ("canonical_source_asset", "roi_source_asset"):
        asset = deepcopy(metadata.get(key) or {})
        if not asset:
            continue
        ref = str(asset.get("artifact_ref") or asset.get("ref") or "")
        digest = str(asset.get("sha256") or "").removeprefix("sha256:")
        if not source_root or not ref or len(digest) != 64:
            raise ValueError("CV source asset has no portable identity")
        source_store = ArtifactStore(source_root)
        path = source_store.resolve_ref(ref)
        image_size = image_evidence.dimensions(path, expected_sha256="sha256:" + digest)
        if asset.get("size_px") != image_size:
            raise ValueError("CV source asset dimensions changed")
        if is_image_view(path) or path.parent.name == "image_objects":
            record = image_evidence.copy(
                path, target_store, expected_sha256="sha256:" + digest, producer="data_manager",
            )
            if record.artifact_ref != ref:
                raise ValueError("CV source reference changed during import")
        else:
            existing = target_store.current_digest(ref)
            if existing is None:
                target_store.write_file(
                    ref, path, expected_source_digest="sha256:" + digest,
                    media_type="image/png", file_ext="png", producer="data_manager",
                )
            elif existing != "sha256:" + digest:
                raise ValueError("Conflicting CV source identity in project storage")
        asset.pop("path", None)
        result[key] = asset
    if metadata.get("spatial_provenance"):
        result["spatial_provenance"] = deepcopy(metadata["spatial_provenance"])
    return result
