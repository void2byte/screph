"""Preserve addressed feature material when the displayed frame cannot recreate it."""
from __future__ import annotations

from pathlib import Path
import hashlib
from datetime import datetime, timezone

from project_core.paths import resolve_project_artifact_root
from project_core.storage import ArtifactRecord, ArtifactStore


def preserve_feature_artifacts(
    feature_data, *, source_project_dir, source_artifact_root_rel,
    artifact_dir_name, artifact_store, write_report,
):
    assets = feature_data.get("assets") or []
    if not assets:
        return
    source_root = resolve_project_artifact_root(
        source_project_dir, source_artifact_root_rel, require_exists=True,
    )
    source_store = ArtifactStore(source_root)
    for asset in assets:
        ref = asset["artifact_ref"]
        source = source_store.resolve_ref(ref)
        digest = str(asset.get("sha256") or "").removeprefix("sha256:")
        media_type = asset.get("mime") or "application/octet-stream"
        extension = Path(ref).suffix.lstrip(".")
        try:
            record = artifact_store.write_file(
                ref, source,
                expected_source_digest=f"sha256:{digest}" if digest else None,
                media_type=media_type, file_ext=extension,
                producer="data_manager.feature.preserve",
            )
        except FileExistsError:
            # Import retention may already have published this immutable
            # material into the same save staging. Reuse only exact bytes.
            encoded = source_store.read_bytes(ref)
            actual = hashlib.sha256(encoded).hexdigest()
            if ((digest and digest != actual)
                    or artifact_store.read_bytes(ref) != encoded):
                raise ValueError(f"Preserved feature artifact conflicts with its bytes: {ref}")
            record = ArtifactRecord(ref, "sha256:" + actual, len(encoded),
                media_type=media_type, file_ext=extension,
                created_at=datetime.now(timezone.utc).isoformat().replace("+00:00", "Z"),
                producer="data_manager.feature.preserve")
        asset["path"] = f"{artifact_dir_name}/{ref}"
        asset["sha256"] = record.content_sha256.removeprefix("sha256:")
        write_report.add_artifact(
            "feature_" + str(asset.get("kind") or "asset"), record,
            path=asset["path"], role=asset.get("role") or "",
        )
