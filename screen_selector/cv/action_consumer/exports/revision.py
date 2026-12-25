"""Revision and integrity helpers for Action CV review exports."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any

from ..domain.manifests import ActionCvArtifactLayout
from ..review import ActionCvReviewStore


class ActionCvExportValidationError(RuntimeError):
    """Raised when an Action CV export is incomplete, stale, or inconsistent."""


def current_review_revision(layout: ActionCvArtifactLayout) -> str:
    """Return a stable digest of the latest decision for every candidate."""

    latest = ActionCvReviewStore(layout).latest_by_candidate()
    rows = [
        dict(latest[candidate_id].to_dict())
        for candidate_id in sorted(latest)
    ]
    encoded = json.dumps(
        rows,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    ).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def file_sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def read_json_object(path: Path, *, label: str) -> dict[str, Any]:
    if not path.is_file():
        raise ActionCvExportValidationError(f"{label} is missing: {path}")
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except Exception as exc:
        raise ActionCvExportValidationError(
            f"{label} is not valid JSON: {path}: {exc}"
        ) from exc
    if not isinstance(payload, dict):
        raise ActionCvExportValidationError(f"{label} must contain a JSON object")
    return payload


def validate_project_graph_export(
    layout: ActionCvArtifactLayout,
    *,
    patch_path: Path | None = None,
) -> tuple[dict[str, Any], str]:
    """Validate the committed manifest, patch digest, and current review revision."""

    manifest_path = layout.exports_dir / "export_manifest.json"
    manifest = read_json_object(manifest_path, label="Action CV export manifest")
    if str(manifest.get("commit_state") or "") != "committed":
        raise ActionCvExportValidationError("Action CV export is not committed")

    manifest_revision = str(manifest.get("review_revision") or "").strip()
    if not manifest_revision:
        raise ActionCvExportValidationError(
            "Action CV export manifest has no review revision"
        )
    current_revision = current_review_revision(layout)
    if manifest_revision != current_revision:
        raise ActionCvExportValidationError(
            "Action CV export is stale: review decisions changed after export"
        )

    artifacts = manifest.get("artifacts")
    if not isinstance(artifacts, dict):
        raise ActionCvExportValidationError(
            "Action CV export manifest has no artifact map"
        )
    expected_name = str(artifacts.get("project_graph_patch") or "").strip()
    if not expected_name:
        raise ActionCvExportValidationError(
            "Action CV export manifest has no project graph patch"
        )

    resolved_patch = (
        Path(patch_path)
        if patch_path is not None
        else layout.exports_dir / expected_name
    ).resolve()
    expected_patch = (layout.exports_dir / expected_name).resolve()
    if resolved_patch != expected_patch:
        raise ActionCvExportValidationError(
            "Requested Action CV patch does not match the committed manifest"
        )

    patch = read_json_object(resolved_patch, label="Action CV project graph patch")
    if str(patch.get("review_revision") or "").strip() != manifest_revision:
        raise ActionCvExportValidationError(
            "Action CV project graph patch revision does not match the manifest"
        )

    digests = manifest.get("artifact_sha256")
    if not isinstance(digests, dict):
        raise ActionCvExportValidationError(
            "Action CV export manifest has no artifact digests"
        )
    expected_digest = str(digests.get(expected_name) or "").strip().lower()
    if not expected_digest or file_sha256(resolved_patch).lower() != expected_digest:
        raise ActionCvExportValidationError(
            "Action CV project graph patch digest does not match the manifest"
        )
    return patch, manifest_revision
