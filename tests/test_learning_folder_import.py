from __future__ import annotations

from pathlib import Path

from PySide6.QtGui import QColor, QImage

from learning_data import (
    ClassificationDraftStore,
    DetectionDraftStore,
    SegmentationDraftStore,
    MediaSourceKind,
    ImageClassDefinition,
)
from learning_workspace.folder_import import (
    materialize_image_import,
    plan_folder_import,
    plan_image_file_import,
)


def _write_png(path: Path, color: str) -> bytes:
    path.parent.mkdir(parents=True, exist_ok=True)
    image = QImage(13, 7, QImage.Format.Format_RGB32)
    image.fill(QColor(color))
    assert image.save(str(path), "PNG")
    return path.read_bytes()


def test_folder_import_plans_classes_deduplicates_media_and_reports_rejections(
    tmp_path: Path,
) -> None:
    source = tmp_path / "source"
    first_bytes = _write_png(source / "Cats" / "first.png", "#ff0000")
    (source / "Cats" / "duplicate.png").write_bytes(first_bytes)
    _write_png(source / "Dogs" / "second.png", "#00ff00")
    (source / "broken.png").write_bytes(b"not an image")

    database = tmp_path / "draft.sqlite3"
    with ClassificationDraftStore.create(
        database,
        draft_id="draft:folder-plan",
        name="Folder plan",
    ) as draft:
        draft.add_classes(
            (
                ImageClassDefinition(
                    class_id="class:dogs",
                    name="DOGS",
                    color="#2563eb",
                ),
            ),
            expected_revision=draft.revision,
        )

    plan = plan_folder_import(
        source,
        draft_database_path=database,
        draft_id="draft:folder-plan",
        existing_classes=(("DOGS", "class:dogs"),),
    )

    assert len(plan.images) == 2
    assert plan.duplicate_count == 1
    assert len(plan.rejections) == 1
    assert plan.rejections[0].relative_path == "broken.png"
    assert tuple(item.name for item in plan.new_classes) == ("Cats",)
    class_ids = dict(plan.class_ids_by_name_key)
    assert class_ids["dogs"] == "class:dogs"
    assert class_ids["cats"].startswith("class:")


def test_folder_import_materializes_managed_media_and_initial_labels(
    tmp_path: Path,
) -> None:
    source = tmp_path / "source"
    expected_bytes = _write_png(source / "Cats" / "cat.png", "#336699")
    _write_png(source / "unlabeled.png", "#663399")
    database = tmp_path / "draft.sqlite3"
    artifact_root = tmp_path / "artifacts"
    artifact_root.mkdir()

    with ClassificationDraftStore.create(
        database,
        draft_id="draft:materialize",
        name="Materialize",
    ):
        pass
    plan = plan_folder_import(
        source,
        draft_database_path=database,
        draft_id="draft:materialize",
        existing_classes=(),
    )
    materialized = materialize_image_import(
        plan,
        artifact_root=artifact_root,
        dataset_token="draft-materialize",
    )

    with ClassificationDraftStore.open(database) as draft:
        revision = draft.add_classes(
            plan.new_classes,
            expected_revision=draft.revision,
        )
        draft.add_samples(materialized.samples, expected_revision=revision)
        summary = draft.summary()
        samples = draft.list_samples(limit=10)

    assert summary.sample_count == 2
    assert summary.labeled_sample_count == 1
    labeled = next(item for item in samples if item.original_name == "cat.png")
    unlabeled = next(item for item in samples if item.original_name == "unlabeled.png")
    assert labeled.state.label_id == plan.new_classes[0].class_id
    assert unlabeled.state.label_id is None
    assert (artifact_root / Path(labeled.artifact_ref)).read_bytes() == expected_bytes

    reused = materialize_image_import(
        plan,
        artifact_root=artifact_root,
        dataset_token="draft-materialize",
    )
    assert reused.reused_artifact_count == 2


def test_selected_file_import_reuses_planner_without_inferring_folder_classes(
    tmp_path: Path,
) -> None:
    first = tmp_path / "one" / "first.png"
    second = tmp_path / "two" / "second.png"
    duplicate = tmp_path / "two" / "duplicate.png"
    expected = _write_png(first, "#112233")
    _write_png(second, "#445566")
    duplicate.write_bytes(expected)
    unsupported = tmp_path / "notes.txt"
    unsupported.write_text("not an image", encoding="utf-8")
    database = tmp_path / "draft.sqlite3"
    artifact_root = tmp_path / "artifacts"
    artifact_root.mkdir()
    with ClassificationDraftStore.create(
        database,
        draft_id="draft:file-import",
        name="Selected files",
    ):
        pass

    plan = plan_image_file_import(
        (first, second, duplicate, unsupported),
        draft_database_path=database,
        draft_id="draft:file-import",
        existing_classes=(),
    )

    assert plan.source_kind is MediaSourceKind.FILE
    assert len(plan.images) == 2
    assert plan.duplicate_count == 1
    assert len(plan.rejections) == 1
    assert plan.new_classes == ()
    materialized = materialize_image_import(
        plan,
        artifact_root=artifact_root,
        dataset_token="file-import",
    )
    assert all(
        sample.source_kind is MediaSourceKind.FILE and sample.initial_class_id is None
        for sample in materialized.samples
    )


def test_selected_file_import_uses_detection_draft_inventory(tmp_path: Path) -> None:
    source = tmp_path / "detection.png"
    _write_png(source, "#224466")
    database = tmp_path / "detection.sqlite3"
    artifact_root = tmp_path / "artifacts"
    artifact_root.mkdir()
    with DetectionDraftStore.create(
        database,
        draft_id="dataset:detection-file-import",
        name="Detection files",
    ):
        pass

    plan = plan_image_file_import(
        (source,),
        draft_database_path=database,
        draft_id="dataset:detection-file-import",
        existing_classes=(),
    )
    materialized = materialize_image_import(
        plan,
        artifact_root=artifact_root,
        dataset_token="detection-file-import",
        assign_initial_classes=False,
    )
    with DetectionDraftStore.open(database) as draft:
        draft.import_batch(
            classes=(),
            samples=materialized.samples,
            expected_revision=draft.revision,
        )
        assert draft.summary().sample_count == 1


def test_selected_file_import_uses_segmentation_draft_inventory(tmp_path: Path) -> None:
    source = tmp_path / "segmentation.png"
    _write_png(source, "#446688")
    database = tmp_path / "segmentation.sqlite3"
    artifact_root = tmp_path / "artifacts"
    artifact_root.mkdir()
    with SegmentationDraftStore.create(
        database,
        draft_id="dataset:segmentation-file-import",
        name="Segmentation files",
    ):
        pass

    plan = plan_image_file_import(
        (source,),
        draft_database_path=database,
        draft_id="dataset:segmentation-file-import",
        existing_classes=(),
    )
    materialized = materialize_image_import(
        plan,
        artifact_root=artifact_root,
        dataset_token="segmentation-file-import",
        assign_initial_classes=False,
    )
    with SegmentationDraftStore.open(database) as draft:
        draft.import_batch(
            classes=(),
            samples=materialized.samples,
            expected_revision=draft.revision,
        )
        assert draft.summary().sample_count == 1
