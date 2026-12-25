from __future__ import annotations

from io import BytesIO
import json
from pathlib import Path

from PIL import Image
import pytest

from learning_data import BinaryInstanceMask, INSTANCE_MASK_FORMAT
from project_core import ArtifactStore
from training_experiments.ultralytics_segmentation_materialization import (
    MATERIALIZATION_FORMAT,
    UltralyticsSegmentationMaterializationError,
    materialize_ultralytics_segmentation_dataset,
)


def _png_bytes(*, size: tuple[int, int] = (8, 8)) -> bytes:
    stream = BytesIO()
    Image.new("RGB", size, color=(20, 30, 40)).save(stream, format="PNG")
    return stream.getvalue()


def _frozen_view(tmp_path: Path):
    artifacts = ArtifactStore(tmp_path / "artifacts")
    image = artifacts.write_bytes(
        "media/source.png",
        _png_bytes(),
        media_type="image/png",
        file_ext="png",
    )
    mask = BinaryInstanceMask.from_rows(
        tuple(tuple(2 <= x < 6 and 2 <= y < 6 for x in range(8)) for y in range(8))
    )
    mask_record = artifacts.write_bytes(
        "datasets/masks/object.scmask",
        mask.to_bytes(),
        media_type="application/vnd.screph.instance-mask",
        file_ext="scmask",
    )
    rows = []
    for index, split in enumerate(("train", "validation")):
        rows.append(
            {
                "sample_id": f"sample:{index}",
                "artifact_ref": image.artifact_ref,
                "content_sha256": image.content_sha256,
                "width": 8,
                "height": 8,
                "split": split,
                "instances": [
                    {
                        "instance_id": f"instance:{index}",
                        "class_index": 0,
                        "mask_ref": mask_record.artifact_ref,
                        "mask_digest": mask_record.content_sha256,
                        "mask_format": INSTANCE_MASK_FORMAT,
                    }
                ],
            }
        )
    training_view = artifacts.write_bytes(
        "datasets/version/segmentation-training-view.jsonl",
        "".join(
            json.dumps(row, sort_keys=True, separators=(",", ":")) + "\n"
            for row in rows
        ).encode("utf-8"),
        media_type="application/x-ndjson",
        file_ext="jsonl",
    )
    output_dir = tmp_path / "work"
    output_dir.mkdir()
    return artifacts, training_view, mask_record, output_dir


def test_materialization_preserves_frozen_inputs_and_records_polygon_loss(
    tmp_path: Path,
) -> None:
    artifacts, training_view, _mask_record, output_dir = _frozen_view(tmp_path)

    result = materialize_ultralytics_segmentation_dataset(
        artifact_root=artifacts.root_dir,
        training_view_ref=training_view.artifact_ref,
        training_view_digest=training_view.content_sha256,
        class_names=("Object",),
        output_dir=output_dir,
    )

    assert result.train_count == 1
    assert result.validation_count == 1
    assert result.source_instance_count == 2
    assert result.polygon_instance_count == 2
    assert json.loads(result.dataset_path.read_text(encoding="utf-8"))["names"] == [
        "Object"
    ]
    labels = tuple(result.root.glob("labels/*/*.txt"))
    assert len(labels) == 2
    for label in labels:
        values = label.read_text(encoding="utf-8").split()
        assert values[0] == "0"
        assert len(values[1:]) == 8

    manifest = json.loads(result.manifest_path.read_text(encoding="utf-8"))
    assert manifest["format"] == MATERIALIZATION_FORMAT
    assert manifest["mask_conversion"] == "external_contours_to_yolo_polygons.v1"
    evidence = manifest["samples"][0]["instances"][0]
    assert evidence["source_area_px"] == 16
    assert evidence["intersection_over_union"] == 1.0
    assert evidence["omitted_pixels"] == 0
    assert evidence["added_pixels"] == 0
    assert evidence["hole_count"] == 0


def test_materialization_rejects_a_mask_changed_after_freeze(tmp_path: Path) -> None:
    artifacts, training_view, mask_record, output_dir = _frozen_view(tmp_path)
    artifacts.resolve_ref(mask_record.artifact_ref).write_bytes(b"tampered")

    with pytest.raises(
        UltralyticsSegmentationMaterializationError,
        match="Frozen mask digest changed",
    ):
        materialize_ultralytics_segmentation_dataset(
            artifact_root=artifacts.root_dir,
            training_view_ref=training_view.artifact_ref,
            training_view_digest=training_view.content_sha256,
            class_names=("Object",),
            output_dir=output_dir,
        )
