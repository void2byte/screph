"""Materialize an immutable Screph detection view for Ultralytics training."""

from __future__ import annotations

from dataclasses import dataclass
import json
from pathlib import Path
import shutil

from PIL import Image, UnidentifiedImageError

from project_core import ArtifactStore, canonical_json_bytes

MATERIALIZATION_FORMAT = "screph.ultralytics-detection-materialization.v1"


class UltralyticsDetectionMaterializationError(RuntimeError):
    pass


@dataclass(frozen=True, slots=True)
class UltralyticsDetectionMaterialization:
    root: Path
    dataset_path: Path
    manifest_path: Path
    train_count: int
    validation_count: int


def _read_verified_training_view(
    artifacts: ArtifactStore,
    *,
    artifact_ref: str,
    expected_digest: str,
) -> tuple[dict[str, object], ...]:
    if artifacts.current_digest(artifact_ref) != expected_digest:
        raise UltralyticsDetectionMaterializationError(
            "Frozen detection training-view digest changed"
        )
    rows: list[dict[str, object]] = []
    with artifacts.resolve_ref(artifact_ref).open("r", encoding="utf-8") as stream:
        for line_number, line in enumerate(stream, start=1):
            if not line.strip():
                continue
            row = json.loads(line)
            if not isinstance(row, dict):
                raise UltralyticsDetectionMaterializationError(
                    f"Training-view row {line_number} is not an object"
                )
            if row.get("split") not in {"train", "validation"}:
                raise UltralyticsDetectionMaterializationError(
                    "Ultralytics materialization accepts train and validation rows only"
                )
            rows.append(row)
    if not rows:
        raise UltralyticsDetectionMaterializationError("Frozen detection view is empty")
    return tuple(rows)


def _label_line(
    item: object,
    *,
    width: int,
    height: int,
    class_count: int,
) -> str:
    if not isinstance(item, dict):
        raise UltralyticsDetectionMaterializationError(
            "Detection object is not an object"
        )
    bbox = item.get("bbox")
    if not isinstance(bbox, dict):
        raise UltralyticsDetectionMaterializationError("Detection object has no bbox")
    class_index = item.get("class_index")
    if type(class_index) is not int or not 0 <= class_index < class_count:
        raise UltralyticsDetectionMaterializationError(
            "Detection class index is invalid"
        )
    try:
        x = float(bbox["x"])
        y = float(bbox["y"])
        box_width = float(bbox["w"])
        box_height = float(bbox["h"])
    except (KeyError, TypeError, ValueError) as error:
        raise UltralyticsDetectionMaterializationError(
            "Detection bounding box is invalid"
        ) from error
    if (
        box_width <= 0
        or box_height <= 0
        or x < 0
        or y < 0
        or x + box_width > width
        or y + box_height > height
    ):
        raise UltralyticsDetectionMaterializationError(
            "Detection bounding box falls outside its immutable image"
        )
    x_center = (x + box_width / 2.0) / width
    y_center = (y + box_height / 2.0) / height
    normalized_width = box_width / width
    normalized_height = box_height / height
    return (
        f"{class_index} {x_center:.12f} {y_center:.12f} "
        f"{normalized_width:.12f} {normalized_height:.12f}"
    )


def materialize_ultralytics_detection_dataset(
    *,
    artifact_root: str | Path,
    training_view_ref: str,
    training_view_digest: str,
    class_names: tuple[str, ...],
    output_dir: str | Path,
) -> UltralyticsDetectionMaterialization:
    """Create an isolated Ultralytics layout from the exact frozen training view."""

    if not class_names or any(
        type(name) is not str or not name for name in class_names
    ):
        raise UltralyticsDetectionMaterializationError("Class names are invalid")
    artifacts = ArtifactStore(Path(artifact_root).resolve(strict=True))
    rows = _read_verified_training_view(
        artifacts,
        artifact_ref=training_view_ref,
        expected_digest=training_view_digest,
    )
    root = Path(output_dir).resolve(strict=True) / "ultralytics-detection-dataset"
    if root.exists():
        raise UltralyticsDetectionMaterializationError(
            "Ultralytics materialization directory already exists"
        )
    for role in ("train", "validation"):
        (root / "images" / role).mkdir(parents=True, exist_ok=False)
        (root / "labels" / role).mkdir(parents=True, exist_ok=False)

    manifest_rows: list[dict[str, object]] = []
    counts = {"train": 0, "validation": 0}
    for ordinal, row in enumerate(rows):
        role = str(row["split"])
        width = int(row.get("width") or 0)
        height = int(row.get("height") or 0)
        if width < 1 or height < 1:
            raise UltralyticsDetectionMaterializationError(
                "Image dimensions are invalid"
            )
        artifact_ref = str(row.get("artifact_ref") or "")
        content_sha256 = str(row.get("content_sha256") or "")
        if artifacts.current_digest(artifact_ref) != content_sha256:
            raise UltralyticsDetectionMaterializationError(
                f"Frozen image digest changed: {row.get('sample_id')}"
            )
        source = artifacts.resolve_ref(artifact_ref)
        extension = source.suffix.lower()
        if extension not in {".bmp", ".jpeg", ".jpg", ".png", ".tif", ".tiff", ".webp"}:
            raise UltralyticsDetectionMaterializationError(
                f"Unsupported frozen image extension: {extension or '<none>'}"
            )
        try:
            with Image.open(source) as image:
                decoded_size = image.size
                image.verify()
        except (OSError, UnidentifiedImageError) as error:
            raise UltralyticsDetectionMaterializationError(
                f"Frozen image cannot be decoded: {row.get('sample_id')}"
            ) from error
        if decoded_size != (width, height):
            raise UltralyticsDetectionMaterializationError(
                f"Frozen image dimensions changed: {row.get('sample_id')}"
            )
        stem = f"sample-{ordinal:08d}"
        image_path = root / "images" / role / f"{stem}{extension}"
        label_path = root / "labels" / role / f"{stem}.txt"
        shutil.copyfile(source, image_path)
        label_lines = [
            _label_line(
                item,
                width=width,
                height=height,
                class_count=len(class_names),
            )
            for item in row.get("objects", ())
        ]
        label_path.write_text(
            "\n".join(label_lines) + ("\n" if label_lines else ""),
            encoding="utf-8",
        )
        counts[role] += 1
        manifest_rows.append(
            {
                "sample_id": str(row.get("sample_id") or ""),
                "split": role,
                "artifact_ref": artifact_ref,
                "content_sha256": content_sha256,
                "image": image_path.relative_to(root).as_posix(),
                "labels": label_path.relative_to(root).as_posix(),
            }
        )

    if counts["train"] < 1 or counts["validation"] < 1:
        raise UltralyticsDetectionMaterializationError(
            "Ultralytics training requires both train and validation samples"
        )
    dataset_path = root / "dataset.yaml"
    dataset_path.write_text(
        json.dumps(
            {
                "path": str(root),
                "train": "images/train",
                "val": "images/validation",
                "names": list(class_names),
            },
            ensure_ascii=False,
            sort_keys=True,
            separators=(",", ":"),
        ),
        encoding="utf-8",
    )
    manifest_path = root / "materialization.json"
    manifest_path.write_bytes(
        canonical_json_bytes(
            {
                "format": MATERIALIZATION_FORMAT,
                "training_view_ref": training_view_ref,
                "training_view_digest": training_view_digest,
                "class_names": list(class_names),
                "samples": manifest_rows,
            }
        )
    )
    return UltralyticsDetectionMaterialization(
        root=root,
        dataset_path=dataset_path,
        manifest_path=manifest_path,
        train_count=counts["train"],
        validation_count=counts["validation"],
    )


__all__ = [
    "MATERIALIZATION_FORMAT",
    "UltralyticsDetectionMaterialization",
    "UltralyticsDetectionMaterializationError",
    "materialize_ultralytics_detection_dataset",
]
