from __future__ import annotations

from copy import deepcopy
from pathlib import Path

import pytest

from learning_data import (
    BinaryInstanceMask,
    CocoMaskError,
    ImageClassDefinition,
    ImageSampleImport,
    MediaSourceKind,
    NewSegmentationInstance,
    SegmentationDraftStore,
    SegmentationFormatError,
    SegmentationSceneDisposition,
    binary_mask_from_coco_rle,
    binary_mask_to_coco_counts,
    binary_mask_to_coco_rle,
    compress_coco_counts,
    decompress_coco_counts,
    import_segmentation_coco,
    segmentation_to_coco,
)
from project_core import ArtifactRecord


def _artifact(index: int) -> ArtifactRecord:
    return ArtifactRecord(
        artifact_ref=f"datasets/segmentation-formats/media/{index}.png",
        content_sha256=f"sha256:{index:064x}",
        size_bytes=100 + index,
        media_type="image/png",
        file_ext="png",
        created_at="2026-08-24T10:00:00Z",
        producer="test.learning_segmentation_formats",
    )


def _samples() -> tuple[ImageSampleImport, ...]:
    return tuple(
        ImageSampleImport(
            sample_id=f"sample:{index}",
            artifact=_artifact(index),
            width=7,
            height=5,
            original_name=f"scene-{index}.png",
            source_kind=MediaSourceKind.FILE,
            source_ref=f"file:scene-{index}",
        )
        for index in range(1, 4)
    )


def _mask(*indices: int) -> BinaryInstanceMask:
    return BinaryInstanceMask.from_foreground_indices(
        width=7,
        height=5,
        indices=indices,
    )


def _source(tmp_path: Path) -> tuple[SegmentationDraftStore, tuple]:
    samples = _samples()
    store = SegmentationDraftStore.create(
        tmp_path / "source.sqlite3",
        draft_id="dataset:seg-format-source",
        name="Segmentation format source",
    )
    store.add_classes(
        (
            ImageClassDefinition("class:part", "Part", "#ef4444"),
            ImageClassDefinition("class:defect", "Defect", "#3b82f6"),
        ),
        expected_revision=store.revision,
    )
    store.add_samples(samples, expected_revision=store.revision)
    store.add_instance(
        NewSegmentationInstance(
            instance_id="instance:holes-and-islands",
            sample_id="sample:1",
            class_id="class:part",
            mask=_mask(0, 1, 2, 7, 9, 14, 15, 16, 27, 34),
        ),
        expected_revision=store.revision,
    )
    store.add_instance(
        NewSegmentationInstance(
            instance_id="instance:single-pixel",
            sample_id="sample:1",
            class_id="class:defect",
            mask=_mask(24),
        ),
        expected_revision=store.revision,
    )
    store.set_scene_disposition(
        "sample:2",
        SegmentationSceneDisposition.EMPTY,
        expected_revision=store.revision,
    )
    return store, samples


def _target(
    tmp_path: Path,
    samples: tuple,
    name: str = "target",
) -> SegmentationDraftStore:
    store = SegmentationDraftStore.create(
        tmp_path / f"{name}.sqlite3",
        draft_id=f"dataset:{name}",
        name=name,
    )
    store.add_samples(samples, expected_revision=store.revision)
    return store


def test_coco_rle_matches_fortran_order_and_round_trips_compressed_counts() -> None:
    mask = BinaryInstanceMask.from_rows(
        (
            (False, True, False),
            (True, True, False),
            (False, False, True),
        )
    )

    counts = binary_mask_to_coco_counts(mask)
    compressed = compress_coco_counts(counts)

    assert counts == (1, 1, 1, 2, 3, 1)
    assert decompress_coco_counts(compressed) == counts
    assert binary_mask_from_coco_rle(
        {"size": [3, 3], "counts": compressed}
    ) == mask
    assert binary_mask_from_coco_rle(
        {"size": [3, 3], "counts": list(counts)}
    ) == mask


def test_compressed_rle_bytes_match_official_pycocotools_when_available() -> None:
    numpy = pytest.importorskip("numpy")
    coco_mask = pytest.importorskip("pycocotools.mask")
    cases = (
        (3, 3, (1, 3, 4, 8)),
        (7, 5, (0, 1, 2, 7, 9, 14, 15, 16, 27, 34)),
        (13, 9, (0, 12, 13, 55, 56, 57, 103, 116)),
    )
    for width, height, indices in cases:
        mask = BinaryInstanceMask.from_foreground_indices(
            width=width,
            height=height,
            indices=indices,
        )
        pixels = numpy.zeros((height, width), dtype=numpy.uint8, order="F")
        for index in indices:
            y, x = divmod(index, width)
            pixels[y, x] = 1
        reference = coco_mask.encode(numpy.asfortranarray(pixels))
        encoded = binary_mask_to_coco_rle(mask)

        assert encoded["counts"] == reference["counts"].decode("ascii")
        decoded = coco_mask.decode(
            {
                "size": encoded["size"],
                "counts": encoded["counts"].encode("ascii"),
            }
        )
        assert numpy.array_equal(decoded, pixels)


def test_coco_rle_rejects_truncated_or_wrong_size_counts() -> None:
    with pytest.raises(CocoMaskError, match="truncated"):
        decompress_coco_counts("P")
    with pytest.raises(CocoMaskError, match="do not cover"):
        binary_mask_from_coco_rle({"size": [2, 2], "counts": [0, 1]})


def test_segmentation_coco_round_trip_preserves_exact_masks_and_scene_state(
    tmp_path: Path,
) -> None:
    source, samples = _source(tmp_path)
    target = _target(tmp_path, samples)
    try:
        payload = segmentation_to_coco(source)
        import_segmentation_coco(
            target,
            payload,
            expected_revision=target.revision,
        )

        assert [
            (item.class_id, item.name, item.color) for item in target.list_classes()
        ] == [
            (item.class_id, item.name, item.color) for item in source.list_classes()
        ]
        assert [
            (item.instance_id, item.class_id, item.mask)
            for item in target.list_instances("sample:1")
        ] == [
            (item.instance_id, item.class_id, item.mask)
            for item in source.list_instances("sample:1")
        ]
        assert (
            target.get_sample("sample:2").state.disposition
            is SegmentationSceneDisposition.EMPTY
        )
        assert (
            target.get_sample("sample:3").state.disposition
            is SegmentationSceneDisposition.UNANNOTATED
        )
        assert all(
            isinstance(row["segmentation"]["counts"], str)
            for row in payload["annotations"]
        )
    finally:
        source.close()
        target.close()


def test_segmentation_coco_polygon_conversion_requires_explicit_policy(
    tmp_path: Path,
) -> None:
    source, samples = _source(tmp_path)
    try:
        payload = segmentation_to_coco(source)
        polygon_payload = deepcopy(payload)
        polygon_payload["annotations"] = [
            {
                "id": 91,
                "image_id": 1,
                "category_id": 1,
                "segmentation": [[0, 0, 4, 0, 4, 3, 0, 3]],
                "iscrowd": 0,
            }
        ]
        target = _target(tmp_path, samples, "polygon-reject")
        try:
            revision = target.revision
            with pytest.raises(SegmentationFormatError, match="lossy"):
                import_segmentation_coco(
                    target,
                    polygon_payload,
                    expected_revision=revision,
                )
            assert target.revision == revision
            assert target.list_classes() == ()
        finally:
            target.close()

        converted = _target(tmp_path, samples, "polygon-convert")
        try:
            import_segmentation_coco(
                converted,
                polygon_payload,
                expected_revision=converted.revision,
                polygon_policy="rasterize",
            )
            instance = converted.list_instances("sample:1")[0]
            assert instance.mask.area == 12
            assert instance.mask.bounds.as_tuple() == (0.0, 0.0, 4.0, 3.0)
        finally:
            converted.close()
    finally:
        source.close()


def test_segmentation_coco_digest_mismatch_is_atomic(tmp_path: Path) -> None:
    source, samples = _source(tmp_path)
    target = _target(tmp_path, samples, "digest-target")
    try:
        payload = segmentation_to_coco(source)
        payload["annotations"][0]["screph_mask_sha256"] = f"sha256:{0:064x}"
        revision = target.revision
        with pytest.raises(SegmentationFormatError, match="digest"):
            import_segmentation_coco(
                target,
                payload,
                expected_revision=revision,
            )
        assert target.revision == revision
        assert target.list_classes() == ()
        assert target.list_instances("sample:1") == ()
    finally:
        source.close()
        target.close()


def test_segmentation_coco_rle_helper_exports_exact_size() -> None:
    mask = _mask(0, 6, 7, 34)

    payload = binary_mask_to_coco_rle(mask)

    assert payload["size"] == [5, 7]
    assert binary_mask_from_coco_rle(payload) == mask
