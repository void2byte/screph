from __future__ import annotations

import json
from pathlib import Path

import pytest

from learning_data import (
    DetectionDraftStore,
    DetectionFormatError,
    ImageClassDefinition,
    ImageSampleImport,
    MediaSourceKind,
    NewDetectionObject,
    SceneDisposition,
    detection_to_coco,
    export_detection_yolo,
    import_detection_coco,
    import_detection_yolo,
)
from project_core import ArtifactRecord, ArtifactStore
from visual_authoring import GeometryBounds


def _sample(index: int, artifact: ArtifactRecord) -> ImageSampleImport:
    return ImageSampleImport(
        sample_id=f"sample:{index}",
        artifact=artifact,
        width=640,
        height=480,
        original_name=f"scene-{index}.png",
        source_kind=MediaSourceKind.FILE,
        source_ref=f"file:scene-{index}",
    )


def _ready_source(tmp_path: Path):
    artifacts = ArtifactStore(tmp_path / "artifacts")
    records = tuple(
        artifacts.write_bytes(
            f"datasets/format-test/media/{index}.png",
            b"fake-png-" + str(index).encode("ascii"),
            media_type="image/png",
            file_ext="png",
            producer="test.learning_detection_formats",
        )
        for index in range(1, 4)
    )
    store = DetectionDraftStore.create(
        tmp_path / "source.sqlite3",
        draft_id="dataset:format-source",
        name="Format source",
    )
    store.add_classes(
        (
            ImageClassDefinition("class:cat", "Cat", "#ef4444"),
            ImageClassDefinition("class:dog", "Dog", "#3b82f6"),
        ),
        expected_revision=store.revision,
    )
    samples = tuple(_sample(index, record) for index, record in enumerate(records, 1))
    store.add_samples(samples, expected_revision=store.revision)
    store.add_object(
        NewDetectionObject(
            object_id="object:cat-1",
            sample_id="sample:1",
            class_id="class:cat",
            bounds=GeometryBounds.from_xywh(10.5, 20.25, 100.75, 80.5),
        ),
        expected_revision=store.revision,
    )
    store.add_object(
        NewDetectionObject(
            object_id="object:dog-1",
            sample_id="sample:1",
            class_id="class:dog",
            bounds=GeometryBounds.from_xywh(300, 200, 40, 50),
        ),
        expected_revision=store.revision,
    )
    store.set_scene_disposition(
        "sample:2",
        SceneDisposition.EMPTY,
        expected_revision=store.revision,
    )
    return store, artifacts, samples


def _empty_target(tmp_path: Path, name: str, samples) -> DetectionDraftStore:
    store = DetectionDraftStore.create(
        tmp_path / f"{name}.sqlite3",
        draft_id=f"dataset:{name}",
        name=name,
    )
    store.add_samples(samples, expected_revision=store.revision)
    return store


def _assert_round_trip(source: DetectionDraftStore, target: DetectionDraftStore) -> None:
    assert [
        (item.class_id, item.name, item.color) for item in target.list_classes()
    ] == [
        (item.class_id, item.name, item.color) for item in source.list_classes()
    ]
    source_objects = source.list_objects("sample:1")
    target_objects = target.list_objects("sample:1")
    assert [item.object_id for item in target_objects] == [
        item.object_id for item in source_objects
    ]
    assert [item.class_id for item in target_objects] == [
        item.class_id for item in source_objects
    ]
    for expected, actual in zip(source_objects, target_objects):
        assert actual.bounds.as_tuple() == pytest.approx(expected.bounds.as_tuple())
    assert target.get_sample("sample:2").state.disposition is SceneDisposition.EMPTY
    assert (
        target.get_sample("sample:3").state.disposition
        is SceneDisposition.UNANNOTATED
    )


def test_coco_round_trip_preserves_screph_ids_and_empty_scenes(tmp_path: Path) -> None:
    source, _artifacts, samples = _ready_source(tmp_path)
    target = _empty_target(tmp_path, "coco-target", samples)
    try:
        import_detection_coco(
            target,
            detection_to_coco(source),
            expected_revision=target.revision,
        )
        _assert_round_trip(source, target)
    finally:
        source.close()
        target.close()


def test_yolo_round_trip_preserves_screph_sidecar_identity(tmp_path: Path) -> None:
    source, artifacts, samples = _ready_source(tmp_path)
    target = _empty_target(tmp_path, "yolo-target", samples)
    try:
        exported = export_detection_yolo(source, artifacts, tmp_path / "yolo")
        assert exported.image_count == 3
        assert exported.object_count == 2
        import_detection_yolo(
            target,
            exported.directory,
            expected_revision=target.revision,
        )
        _assert_round_trip(source, target)
    finally:
        source.close()
        target.close()


def test_yolo_import_rejects_escape_and_out_of_range_boxes(tmp_path: Path) -> None:
    source, artifacts, samples = _ready_source(tmp_path)
    try:
        exported = export_detection_yolo(source, artifacts, tmp_path / "yolo")
        root = Path(exported.directory)
        manifest_path = Path(exported.manifest_path)
        manifest = json.loads(manifest_path.read_text("utf-8"))
        original_label = manifest["samples"][0]["label_file"]
        outside = tmp_path / "outside.txt"
        outside.write_text("0 0.5 0.5 0.2 0.2\n", encoding="utf-8")
        manifest["samples"][0]["label_file"] = "../outside.txt"
        manifest_path.write_text(json.dumps(manifest), encoding="utf-8")

        escaped_target = _empty_target(tmp_path, "escaped-target", samples)
        try:
            with pytest.raises(DetectionFormatError, match="escapes"):
                import_detection_yolo(
                    escaped_target,
                    root,
                    expected_revision=escaped_target.revision,
                )
        finally:
            escaped_target.close()

        manifest["samples"][0]["label_file"] = original_label
        manifest_path.write_text(json.dumps(manifest), encoding="utf-8")
        (root / original_label).write_text(
            "0 1.2 0.5 0.2 0.2\n1 0.5 0.5 0.1 0.1\n",
            encoding="utf-8",
        )
        invalid_target = _empty_target(tmp_path, "invalid-target", samples)
        try:
            with pytest.raises(DetectionFormatError, match="Out-of-range"):
                import_detection_yolo(
                    invalid_target,
                    root,
                    expected_revision=invalid_target.revision,
                )
        finally:
            invalid_target.close()
    finally:
        source.close()


def test_coco_import_rejects_ambiguous_sample_mapping(tmp_path: Path) -> None:
    source, _artifacts, samples = _ready_source(tmp_path)
    target = _empty_target(tmp_path, "duplicate-target", samples)
    try:
        payload = detection_to_coco(source)
        duplicate = dict(payload["images"][0])
        duplicate["id"] = 999
        payload["images"].append(duplicate)
        with pytest.raises(DetectionFormatError, match="more than one image"):
            import_detection_coco(
                target,
                payload,
                expected_revision=target.revision,
            )
    finally:
        source.close()
        target.close()
