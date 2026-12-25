"""Install bundled read-only examples as ordinary editable Learning drafts."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime
import hashlib
from importlib import resources
import json
import os
from pathlib import Path
from typing import Any, Mapping

from learning_data import (
    CLASSIFICATION_TASK_REF,
    ClassificationDraftStore,
    ImageClassDefinition,
    ImageSampleImport,
    MediaSourceKind,
)
from project_core import ArtifactRecord, ArtifactStore
from project_core.serialization import sha256_bytes
from screph_process.messages import QT_TRANSLATE_NOOP, translate


DEMO_DATASET_ID = "flowers-mini"
DEMO_DATASET_TOKEN = "flowers-mini"
DEMO_DRAFT_ID = "dataset:demo-flowers-mini"
DEMO_DATASET_DESCRIPTION = (
    QT_TRANSLATE_NOOP(
        "LearningMessages",
        "Учебный редактируемый набор из 300 цветных фотографий Flowers mini для первого "
        "запуска классификации: ромашки, одуванчики, розы, подсолнухи и тюльпаны.",
    )
)
DEMO_ASSET_PACKAGE = "learning_workspace.demo_assets"
DEMO_ASSET_DIRECTORY = "flowers_mini"
DEMO_PRODUCER = "screph.learning.demo_dataset.flowers_mini.v1"
DEMO_INSTALL_RECEIPT_FORMAT = "screph.demo-dataset-install-receipt.v1"
DEMO_INSTALL_RECEIPT_NAME = "install-receipt.json"


@dataclass(frozen=True, slots=True)
class DemoDatasetInstallResult:
    database_path: Path
    created: bool
    sample_count: int
    class_count: int


def _utc_now() -> str:
    return datetime.now(UTC).isoformat().replace("+00:00", "Z")


def _load_manifest() -> tuple[Mapping[str, Any], bytes]:
    root = resources.files(DEMO_ASSET_PACKAGE).joinpath(DEMO_ASSET_DIRECTORY)
    payload = root.joinpath("manifest.json").read_bytes()
    document = json.loads(payload.decode("utf-8"))
    if not isinstance(document, dict):
        raise ValueError("Bundled demo manifest must be a JSON object")
    if document.get("format") != "screph.bundled-demo-dataset.v1":
        raise ValueError("Unsupported bundled demo manifest format")
    if document.get("dataset_id") != DEMO_DATASET_ID:
        raise ValueError("Bundled demo dataset identity differs")
    if document.get("task_ref") != CLASSIFICATION_TASK_REF:
        raise ValueError("Bundled demo task differs from classification")
    classes = document.get("classes")
    samples = document.get("samples")
    if not isinstance(classes, list) or len(classes) != 5:
        raise ValueError("Bundled demo must define exactly five classes")
    if not isinstance(samples, list) or len(samples) != 300:
        raise ValueError("Bundled demo must define exactly 300 samples")
    return document, payload


def _read_sample_bytes(relative_path: str, expected_sha256: str) -> bytes:
    relative = Path(relative_path)
    if relative.is_absolute() or ".." in relative.parts or relative.suffix != ".jpg":
        raise ValueError(f"Invalid bundled demo sample path: {relative_path}")
    payload = (
        resources.files(DEMO_ASSET_PACKAGE)
        .joinpath(DEMO_ASSET_DIRECTORY)
        .joinpath(*relative.parts)
        .read_bytes()
    )
    actual = hashlib.sha256(payload).hexdigest()
    if actual != str(expected_sha256):
        raise ValueError(
            f"Bundled demo sample digest differs for {relative_path}: {actual}"
        )
    return payload


def _publish_immutable(
    artifacts: ArtifactStore,
    artifact_ref: str,
    payload: bytes,
    *,
    media_type: str,
    file_ext: str,
    metadata: Mapping[str, Any],
) -> ArtifactRecord:
    expected_digest = sha256_bytes(payload)
    current_digest = artifacts.current_digest(artifact_ref)
    if current_digest is None:
        return artifacts.write_bytes(
            artifact_ref,
            payload,
            media_type=media_type,
            file_ext=file_ext,
            producer=DEMO_PRODUCER,
            metadata=metadata,
        )
    if current_digest != expected_digest:
        raise FileExistsError(
            f"Demo artifact ref contains different bytes: {artifact_ref}"
        )
    return ArtifactRecord(
        artifact_ref=artifact_ref,
        content_sha256=expected_digest,
        size_bytes=len(payload),
        media_type=media_type,
        file_ext=file_ext,
        created_at=_utc_now(),
        producer=DEMO_PRODUCER,
        metadata=dict(metadata),
    )


def install_flowers_demo(
    workspace_root: str | Path,
    *,
    artifacts: ArtifactStore | None = None,
) -> DemoDatasetInstallResult:
    """Create once, then preserve the user's editable demo draft unchanged."""

    root = Path(workspace_root).expanduser().resolve(strict=True)
    dataset_dir = root / "datasets" / DEMO_DATASET_TOKEN
    database_path = dataset_dir / "draft.sqlite3"
    receipt_path = dataset_dir / DEMO_INSTALL_RECEIPT_NAME
    manifest, manifest_bytes = _load_manifest()
    manifest_digest = "sha256:" + hashlib.sha256(manifest_bytes).hexdigest()
    if receipt_path.exists():
        if not receipt_path.is_file() or receipt_path.is_symlink():
            raise ValueError("Demo install receipt is not a regular file")
        try:
            receipt = json.loads(receipt_path.read_text(encoding="utf-8"))
        except (OSError, UnicodeDecodeError, json.JSONDecodeError) as error:
            raise ValueError("Demo install receipt is invalid") from error
        if (
            not isinstance(receipt, dict)
            or receipt.get("format") != DEMO_INSTALL_RECEIPT_FORMAT
            or receipt.get("draft_id") != DEMO_DRAFT_ID
            or receipt.get("database_name") != database_path.name
            or receipt.get("manifest_sha256") != manifest_digest
        ):
            raise ValueError("Demo install receipt is invalid")
        if not database_path.is_file() or database_path.is_symlink():
            raise ValueError("Completed demo installation has no database")
        with ClassificationDraftStore.open(database_path) as store:
            summary = store.summary()
            if summary.draft_id != DEMO_DRAFT_ID:
                raise ValueError("The demo dataset path belongs to another draft")
            return DemoDatasetInstallResult(
                database_path=database_path.resolve(strict=True),
                created=False,
                sample_count=summary.sample_count,
                class_count=len(store.list_classes()),
            )

    artifact_store = artifacts or ArtifactStore(root / "artifacts")
    dataset_dir.mkdir(parents=True, exist_ok=True)
    if database_path.exists() and (
        not database_path.is_file() or database_path.is_symlink()
    ):
        raise ValueError("Incomplete demo database path is not a regular file")
    for suffix in ("-shm", "-wal", "-journal"):
        sidecar = Path(str(database_path) + suffix)
        if sidecar.exists():
            if not sidecar.is_file() or sidecar.is_symlink():
                raise ValueError("Incomplete demo database sidecar is unsafe")
            sidecar.unlink()
    provenance_ref = f"datasets/{DEMO_DATASET_TOKEN}/provenance/manifest.json"
    provenance = _publish_immutable(
        artifact_store,
        provenance_ref,
        manifest_bytes,
        media_type="application/json",
        file_ext="json",
        metadata={"dataset_id": DEMO_DATASET_ID, "license": "CC-BY-2.0"},
    )

    classes = tuple(
        ImageClassDefinition(
            class_id=str(item["id"]),
            name=str(item["name"]),
            color=str(item["color"]),
        )
        for item in manifest["classes"]
        if isinstance(item, dict)
    )
    samples: list[ImageSampleImport] = []
    for item in manifest["samples"]:
        if not isinstance(item, dict):
            raise ValueError("Bundled demo sample entries must be objects")
        relative_path = str(item["file"])
        payload = _read_sample_bytes(relative_path, str(item["sha256"]))
        filename = Path(relative_path).name
        record = _publish_immutable(
            artifact_store,
            f"datasets/{DEMO_DATASET_TOKEN}/media/{filename}",
            payload,
            media_type="image/jpeg",
            file_ext="jpg",
            metadata={
                "dataset_id": DEMO_DATASET_ID,
                "source_split": str(item["source_split"]),
                "source_index": int(item["source_index"]),
                "source_label": int(item["source_label"]),
                "provenance_artifact_ref": provenance.artifact_ref,
                "provenance_digest": provenance.content_sha256,
            },
        )
        samples.append(
            ImageSampleImport(
                sample_id=str(item["sample_id"]),
                artifact=record,
                width=int(item["width"]),
                height=int(item["height"]),
                original_name=filename,
                source_kind=MediaSourceKind.IMPORT,
                source_ref=(
                    str(manifest["upstream"]["url"]) + "#" + str(item["source_path"])
                ),
                initial_class_id=str(item["class_id"]),
            )
        )

    staging_path = dataset_dir / "draft.installing.sqlite3"
    for suffix in ("", "-shm", "-wal", "-journal"):
        candidate = Path(str(staging_path) + suffix)
        if candidate.exists():
            if not candidate.is_file() or candidate.is_symlink():
                raise ValueError("Demo staging path is not a regular file")
            candidate.unlink()

    store: ClassificationDraftStore | None = None
    try:
        store = ClassificationDraftStore.create(
            staging_path,
            draft_id=DEMO_DRAFT_ID,
            name=str(manifest["name"]),
            description=translate("LearningMessages", DEMO_DATASET_DESCRIPTION),
        )
        store.import_batch(
            classes=classes,
            samples=tuple(samples),
            expected_revision=store.revision,
        )
        summary = store.summary()
        sample_count = summary.sample_count
    finally:
        if store is not None:
            store.close()
    os.replace(staging_path, database_path)
    receipt_payload = {
        "format": DEMO_INSTALL_RECEIPT_FORMAT,
        "dataset_id": DEMO_DATASET_ID,
        "draft_id": DEMO_DRAFT_ID,
        "database_name": database_path.name,
        "manifest_sha256": manifest_digest,
        "sample_count": sample_count,
        "class_count": len(classes),
        "completed_at": _utc_now(),
    }
    receipt_temporary = dataset_dir / "install-receipt.json.tmp"
    if receipt_temporary.exists() and (
        not receipt_temporary.is_file() or receipt_temporary.is_symlink()
    ):
        raise ValueError("Demo receipt staging path is not a regular file")
    with receipt_temporary.open("wb") as stream:
        stream.write(
            (
                json.dumps(receipt_payload, ensure_ascii=False, sort_keys=True)
                + "\n"
            ).encode("utf-8")
        )
        stream.flush()
        os.fsync(stream.fileno())
    os.replace(receipt_temporary, receipt_path)
    return DemoDatasetInstallResult(
        database_path=database_path.resolve(strict=True),
        created=True,
        sample_count=sample_count,
        class_count=len(classes),
    )


__all__ = [
    "DEMO_DATASET_ID",
    "DEMO_DATASET_DESCRIPTION",
    "DEMO_DRAFT_ID",
    "DEMO_INSTALL_RECEIPT_FORMAT",
    "DemoDatasetInstallResult",
    "install_flowers_demo",
]
