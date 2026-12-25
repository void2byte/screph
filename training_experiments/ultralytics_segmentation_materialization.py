"""Materialize frozen Screph instance masks for Ultralytics segmentation."""

from __future__ import annotations

from dataclasses import dataclass
import json
from pathlib import Path
import shutil

from PIL import Image, UnidentifiedImageError

from learning_data import BinaryInstanceMask, INSTANCE_MASK_FORMAT
from project_core import ArtifactStore, canonical_json_bytes
from training_experiments.ultralytics_detection_materialization import (
    _read_verified_training_view,
)

MATERIALIZATION_FORMAT = "screph.ultralytics-segmentation-materialization.v1"


class UltralyticsSegmentationMaterializationError(RuntimeError):
    pass


@dataclass(frozen=True, slots=True)
class UltralyticsSegmentationMaterialization:
    root: Path
    dataset_path: Path
    manifest_path: Path
    train_count: int
    validation_count: int
    source_instance_count: int
    polygon_instance_count: int


def _mask_array(mask: BinaryInstanceMask):
    import numpy

    packed = numpy.frombuffer(mask.packed_bits, dtype=numpy.uint8)
    return numpy.unpackbits(packed, bitorder="little")[
        : mask.width * mask.height
    ].reshape(
        mask.height,
        mask.width,
    )


def _component_polygon(contour, *, width: int, height: int) -> tuple[float, ...]:
    import cv2

    perimeter = float(cv2.arcLength(contour, closed=True))
    epsilon = min(1.0, max(0.25, perimeter * 0.001))
    points = cv2.approxPolyDP(contour, epsilon=epsilon, closed=True).reshape(-1, 2)
    if len(points) < 3:
        x, y, box_width, box_height = cv2.boundingRect(contour)
        points = (
            (x, y),
            (min(width, x + max(1, box_width)), y),
            (
                min(width, x + max(1, box_width)),
                min(height, y + max(1, box_height)),
            ),
            (x, min(height, y + max(1, box_height))),
        )
    normalized: list[float] = []
    for x, y in points:
        normalized.extend(
            (
                min(1.0, max(0.0, float(x) / width)),
                min(1.0, max(0.0, float(y) / height)),
            )
        )
    return tuple(normalized)


def _instance_polygons(mask: BinaryInstanceMask):
    import cv2
    import numpy

    source = _mask_array(mask).astype(numpy.uint8)
    contours, hierarchy = cv2.findContours(
        source,
        cv2.RETR_CCOMP,
        cv2.CHAIN_APPROX_SIMPLE,
    )
    if hierarchy is None:
        raise UltralyticsSegmentationMaterializationError(
            "Instance mask produced no polygon"
        )
    external = [
        contour
        for index, contour in enumerate(contours)
        if int(hierarchy[0][index][3]) == -1
    ]
    polygons = tuple(
        _component_polygon(contour, width=mask.width, height=mask.height)
        for contour in external
    )
    if not polygons:
        raise UltralyticsSegmentationMaterializationError(
            "Instance mask produced no external polygon"
        )
    represented = numpy.zeros_like(source)
    cv2.drawContours(represented, external, -1, color=1, thickness=cv2.FILLED)
    intersection = int(numpy.logical_and(source, represented).sum())
    union = int(numpy.logical_or(source, represented).sum())
    return polygons, {
        "source_area_px": int(source.sum()),
        "polygon_area_px": int(represented.sum()),
        "intersection_over_union": intersection / max(1, union),
        "omitted_pixels": int(numpy.logical_and(source, represented == 0).sum()),
        "added_pixels": int(numpy.logical_and(source == 0, represented).sum()),
        "polygon_count": len(polygons),
        "hole_count": sum(
            1 for index in range(len(contours)) if int(hierarchy[0][index][3]) != -1
        ),
    }


def materialize_ultralytics_segmentation_dataset(
    *,
    artifact_root: str | Path,
    training_view_ref: str,
    training_view_digest: str,
    class_names: tuple[str, ...],
    output_dir: str | Path,
) -> UltralyticsSegmentationMaterialization:
    """Create an isolated polygon dataset and record its mask approximation."""

    if not class_names or any(
        type(name) is not str or not name for name in class_names
    ):
        raise UltralyticsSegmentationMaterializationError("Class names are invalid")
    artifacts = ArtifactStore(Path(artifact_root).resolve(strict=True))
    try:
        rows = _read_verified_training_view(
            artifacts,
            artifact_ref=training_view_ref,
            expected_digest=training_view_digest,
        )
    except RuntimeError as error:
        raise UltralyticsSegmentationMaterializationError(str(error)) from error
    root = Path(output_dir).resolve(strict=True) / "ultralytics-segmentation-dataset"
    if root.exists():
        raise UltralyticsSegmentationMaterializationError(
            "Ultralytics segmentation materialization already exists"
        )
    for role in ("train", "validation"):
        (root / "images" / role).mkdir(parents=True, exist_ok=False)
        (root / "labels" / role).mkdir(parents=True, exist_ok=False)

    counts = {"train": 0, "validation": 0}
    source_instances = 0
    polygon_instances = 0
    manifest_rows: list[dict[str, object]] = []
    for ordinal, row in enumerate(rows):
        role = str(row["split"])
        width = int(row.get("width") or 0)
        height = int(row.get("height") or 0)
        artifact_ref = str(row.get("artifact_ref") or "")
        content_sha256 = str(row.get("content_sha256") or "")
        if width < 1 or height < 1:
            raise UltralyticsSegmentationMaterializationError(
                "Image dimensions are invalid"
            )
        if artifacts.current_digest(artifact_ref) != content_sha256:
            raise UltralyticsSegmentationMaterializationError(
                f"Frozen image digest changed: {row.get('sample_id')}"
            )
        source = artifacts.resolve_ref(artifact_ref)
        extension = source.suffix.lower()
        if extension not in {
            ".bmp",
            ".jpeg",
            ".jpg",
            ".png",
            ".tif",
            ".tiff",
            ".webp",
        }:
            raise UltralyticsSegmentationMaterializationError(
                f"Unsupported frozen image extension: {extension or '<none>'}"
            )
        try:
            with Image.open(source) as image:
                decoded_size = image.size
                image.verify()
        except (OSError, UnidentifiedImageError) as error:
            raise UltralyticsSegmentationMaterializationError(
                f"Frozen image cannot be decoded: {row.get('sample_id')}"
            ) from error
        if decoded_size != (width, height):
            raise UltralyticsSegmentationMaterializationError(
                f"Frozen image dimensions changed: {row.get('sample_id')}"
            )

        stem = f"sample-{ordinal:08d}"
        image_path = root / "images" / role / f"{stem}{extension}"
        label_path = root / "labels" / role / f"{stem}.txt"
        shutil.copyfile(source, image_path)
        label_lines: list[str] = []
        instance_evidence: list[dict[str, object]] = []
        for item in row.get("instances", ()):
            class_index = item.get("class_index")
            if type(class_index) is not int or not 0 <= class_index < len(class_names):
                raise UltralyticsSegmentationMaterializationError(
                    "Segmentation class index is invalid"
                )
            if item.get("mask_format") != INSTANCE_MASK_FORMAT:
                raise UltralyticsSegmentationMaterializationError(
                    "Segmentation mask format is unsupported"
                )
            mask_ref = str(item.get("mask_ref") or "")
            mask_digest = str(item.get("mask_digest") or "")
            if artifacts.current_digest(mask_ref) != mask_digest:
                raise UltralyticsSegmentationMaterializationError(
                    f"Frozen mask digest changed: {item.get('instance_id')}"
                )
            mask = BinaryInstanceMask.from_bytes(
                artifacts.resolve_ref(mask_ref).read_bytes()
            )
            if (mask.width, mask.height) != (width, height):
                raise UltralyticsSegmentationMaterializationError(
                    f"Frozen mask dimensions changed: {item.get('instance_id')}"
                )
            polygons, approximation = _instance_polygons(mask)
            for polygon in polygons:
                coordinates = " ".join(f"{value:.12f}" for value in polygon)
                label_lines.append(f"{class_index} {coordinates}")
            source_instances += 1
            polygon_instances += len(polygons)
            instance_evidence.append(
                {
                    "instance_id": str(item.get("instance_id") or ""),
                    "class_index": class_index,
                    "mask_ref": mask_ref,
                    "mask_digest": mask_digest,
                    **approximation,
                }
            )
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
                "instances": instance_evidence,
            }
        )

    if counts["train"] < 1 or counts["validation"] < 1:
        raise UltralyticsSegmentationMaterializationError(
            "Ultralytics training requires train and validation samples"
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
                "mask_conversion": "external_contours_to_yolo_polygons.v1",
                "source_instance_count": source_instances,
                "polygon_instance_count": polygon_instances,
                "samples": manifest_rows,
            }
        )
    )
    return UltralyticsSegmentationMaterialization(
        root=root,
        dataset_path=dataset_path,
        manifest_path=manifest_path,
        train_count=counts["train"],
        validation_count=counts["validation"],
        source_instance_count=source_instances,
        polygon_instance_count=polygon_instances,
    )


__all__ = [
    "MATERIALIZATION_FORMAT",
    "UltralyticsSegmentationMaterialization",
    "UltralyticsSegmentationMaterializationError",
    "materialize_ultralytics_segmentation_dataset",
]
