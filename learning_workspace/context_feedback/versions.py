"""Read published version headers in the existing catalog worker, with its scope."""

from dataclasses import dataclass, asdict
from itertools import islice
from pathlib import Path

from feedback.learning_entity_policy import SCHEMA, learning_entity_identity


@dataclass(frozen=True, slots=True)
class PublishedDatasetVersion:
    version_id: str
    dataset_id: str
    version_digest: str
    task_ref: str

    def metadata(self):
        return asdict(self)


def read_published_versions(artifact_root, checkpoint):
    from project_core import ArtifactStore
    from learning_data.contracts import require_valid_dataset_version

    root = Path(artifact_root)
    if not (root / "datasets").is_dir():
        return ()
    artifacts = ArtifactStore(root)
    result = []
    seen = set()
    for path in sorted(islice((root / "datasets").glob("*/versions/*/manifest.json"), 4097)):
        checkpoint()
        if len(result) >= 4096:
            raise ValueError("Published dataset version catalog exceeds limit")
        if path.stat().st_size > 2 * 1024 * 1024:
            raise ValueError("Published dataset manifest exceeds limit")
        relative = path.relative_to(root).as_posix()
        digest = artifacts.current_digest(relative)
        payload = artifacts.load_json(relative)
        if artifacts.current_digest(relative) != digest:
            raise ValueError("Published dataset version changed during refresh")
        require_valid_dataset_version(payload)
        item = PublishedDatasetVersion(payload["version_id"], payload["dataset_id"], digest, payload["task_ref"])
        key, _ = learning_entity_identity({"schema": SCHEMA, "source": "version_catalog", "entity_kind": "dataset_version", "data": item.metadata()})
        if key in seen:
            raise ValueError("Duplicate published dataset version identity")
        seen.add(key)
        result.append(item)
    return tuple(result)


def populate_versions(panel, versions):
    combo = panel.dataset_version_combo
    selected = combo.currentData()
    combo.clear()
    for item in versions:
        combo.addItem(item.version_id, item)
        if selected == item:
            combo.setCurrentIndex(combo.count() - 1)
    combo.setEnabled(bool(versions))
