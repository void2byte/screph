from __future__ import annotations

import json
from types import SimpleNamespace

import numpy as np
import pytest
from PySide6.QtCore import QBuffer, QIODevice, QPoint
from PySide6.QtGui import QColor, QImage

from learning_data import (
    ClassificationDraftStore,
    DetectionDraftStore,
    DetectionReviewState,
    ImageSampleImport,
    ImageClassDefinition,
    MediaSourceKind,
    SegmentationDraftStore,
    SegmentationReviewState,
    parse_source_evidence_link,
)
from learning_data.split_groups import source_split_group_id
from learning_workspace.selector_import import (
    CvResultDatasetRepresentation,
    SELECTOR_DATASET_IMPORT_FORMAT,
    SelectorDatasetImportError,
    materialize_selector_import,
    prepare_cv_result_import,
    prepare_selector_import,
)
from learning_workspace.canvas_adapter import LearningCanvasAdapter
from project_core import ArtifactStore
from screen_selector.cv.artifacts_2d import FrameTransform2D
from screen_selector.cv.methods.core.types import CVFrame
from screen_selector.cv.result_store.contracts import (
    ArtifactEnvelope,
    cv_output_coordinate_contract,
)
from screen_selector.selector.domain.geometry import GeometryV1
from screen_selector.selector.domain.image_coordinates import CanvasImageContext
from screen_selector.selector.domain.image_source import CanvasImageSource
from screen_selector.selector.domain.models import ScreenElement
from screen_selector.shared.selection_context import SelectionContextToken
from visual_authoring import GeometryBounds


def test_selected_canvas_markup_materializes_classification_crop_and_label(
    tmp_path,
) -> None:
    image = QImage(20, 12, QImage.Format.Format_RGBA8888)
    image.fill(QColor("#111827"))
    image.setPixelColor(QPoint(5, 4), QColor("#ef4444"))
    context = CanvasImageContext.from_image_size(
        width=20,
        height=12,
        capture_context={
            "source_image_ref": "project/sources/source.png",
            "source_image_sha256": "sha256:" + "a" * 64,
        },
    )
    source = CanvasImageSource.from_qimage(
        image,
        context=context,
        source_ref=context.source_image_ref,
    )
    geometry = GeometryV1.rect(
        GeometryBounds(3.2, 2.1, 9.8, 7.4),
        source_size=(20, 12),
        source_revision=context.source_image_sha256,
    )
    artifacts = ArtifactStore(tmp_path / "artifacts")
    with ClassificationDraftStore.create(
        tmp_path / "draft.sqlite3",
        draft_id="dataset:selector-import",
        name="Selector import",
    ) as store:
        store.add_classes(
            (ImageClassDefinition("class:defect", "Defect", "#ef4444"),),
            expected_revision=store.revision,
        )
        plan = prepare_selector_import(
            source,
            dataset_id=store.draft_id,
            geometry=geometry,
            split_group_id="source:original-scene",
            initial_class_id="class:defect",
            task_ref="classification.single_label.v1",
        )

        result = materialize_selector_import(
            plan,
            artifacts=artifacts,
            store=store,
        )

        sample = store.get_sample(result.sample.sample_id)
        assert sample.source_kind is MediaSourceKind.SELECTOR
        assert (sample.width, sample.height) == (7, 6)
        assert sample.state.label_id == "class:defect"
        assert source_split_group_id(
            sample_id=sample.sample_id,
            source_ref=sample.source_ref,
        ) == "source:original-scene"
        imported = QImage(str(artifacts.resolve_ref(sample.artifact_ref)))
        assert imported.pixelColor(QPoint(2, 2)).name() == "#ef4444"

        evidence_link = parse_source_evidence_link(sample.source_ref)
        assert evidence_link is not None
        evidence = json.loads(
            artifacts.read_bytes(evidence_link.artifact_ref).decode("utf-8")
        )
        assert evidence["format"] == SELECTOR_DATASET_IMPORT_FORMAT
        assert evidence["source_window_px"] == {
            "x": 3,
            "y": 2,
            "w": 7,
            "h": 6,
        }
        transform = FrameTransform2D.from_data(
            evidence["output_to_source_transform"]
        )
        assert transform.map_points(((2.0, 2.0),)) == ((5.0, 4.0),)
        assert evidence["annotation"]["representation"] == (
            "derived_selection_crop"
        )
        assert evidence["geometry_snapshot"] == geometry.to_payload()


def test_two_classification_regions_from_one_source_become_independent_samples(
    tmp_path,
) -> None:
    image = QImage(24, 12, QImage.Format.Format_RGBA8888)
    image.fill(QColor("#111827"))
    image.setPixelColor(QPoint(3, 3), QColor("#ef4444"))
    image.setPixelColor(QPoint(17, 3), QColor("#22c55e"))
    context = CanvasImageContext.from_image_size(
        width=24,
        height=12,
        capture_context={
            "source_image_ref": "project/sources/two-parts.png",
            "source_image_sha256": "sha256:" + "b" * 64,
        },
    )
    source = CanvasImageSource.from_qimage(
        image,
        context=context,
        source_ref=context.source_image_ref,
    )
    artifacts = ArtifactStore(tmp_path / "artifacts")
    with ClassificationDraftStore.create(
        tmp_path / "two-regions.sqlite3",
        draft_id="dataset:two-regions",
        name="Two regions",
    ) as store:
        store.add_classes(
            (
                ImageClassDefinition("class:red", "Red", "#ef4444"),
                ImageClassDefinition("class:green", "Green", "#22c55e"),
            ),
            expected_revision=store.revision,
        )
        for class_id, bounds in (
            ("class:red", GeometryBounds(1, 1, 9, 9)),
            ("class:green", GeometryBounds(15, 1, 23, 9)),
        ):
            materialize_selector_import(
                prepare_selector_import(
                    source,
                    dataset_id=store.draft_id,
                    geometry=GeometryV1.rect(
                        bounds,
                        source_size=(24, 12),
                        source_revision=context.source_image_sha256,
                    ),
                    initial_class_id=class_id,
                    task_ref="classification.single_label.v1",
                ),
                artifacts=artifacts,
                store=store,
            )

        samples = store.list_samples(limit=10)
        assert len(samples) == 2
        assert {sample.state.label_id for sample in samples} == {
            "class:red",
            "class:green",
        }
        assert len({sample.content_sha256 for sample in samples}) == 2
        assert len(
            {
                source_split_group_id(
                    sample_id=sample.sample_id,
                    source_ref=sample.source_ref,
                )
                for sample in samples
            }
        ) == 1


def test_learning_canvas_open_sample_preserves_import_split_lineage(tmp_path) -> None:
    image = QImage(12, 8, QImage.Format.Format_RGBA8888)
    image.fill(QColor("#0f172a"))
    context = CanvasImageContext.from_image_size(
        width=12,
        height=8,
        capture_context={
            "source_image_ref": "capture/frame-42.png",
            "source_image_sha256": "sha256:" + "4" * 64,
        },
    )
    source = CanvasImageSource.from_qimage(
        image,
        context=context,
        source_ref=context.source_image_ref,
    )
    artifacts = ArtifactStore(tmp_path / "artifacts")

    class CanvasController:
        image_source = None

        def set_image_source(self, value):
            self.image_source = value

    with ClassificationDraftStore.create(
        tmp_path / "canvas-lineage.sqlite3",
        draft_id="dataset:canvas-lineage",
        name="Canvas lineage",
    ) as store:
        imported = materialize_selector_import(
            prepare_selector_import(
                source,
                dataset_id=store.draft_id,
                split_group_id="capture:recording-7",
            ),
            artifacts=artifacts,
            store=store,
        )
        controller = CanvasController()
        adapter = LearningCanvasAdapter(controller)
        adapter.bind(store, artifacts)
        adapter.activate()

        opened = adapter.open_sample(imported.sample.sample_id)

        assert opened.context.metadata["source_split_group_id"] == (
            "capture:recording-7"
        )


def test_learning_canvas_uses_sample_identity_for_an_ordinary_file_source(
    tmp_path,
) -> None:
    image = QImage(9, 6, QImage.Format.Format_RGBA8888)
    image.fill(QColor("#334155"))
    artifacts = ArtifactStore(tmp_path / "artifacts")
    record = artifacts.write_bytes(
        "datasets/plain/media/source.png",
        _png_bytes(image),
        media_type="image/png",
        file_ext="png",
        producer="test",
    )

    class CanvasController:
        image_source = None

        def set_image_source(self, value):
            self.image_source = value

    with ClassificationDraftStore.create(
        tmp_path / "ordinary-source.sqlite3",
        draft_id="dataset:ordinary-source",
        name="Ordinary source",
    ) as store:
        store.import_batch(
            classes=(),
            samples=(
                ImageSampleImport(
                    sample_id="sample:ordinary-source",
                    artifact=record,
                    width=9,
                    height=6,
                    original_name="source.png",
                    source_kind=MediaSourceKind.FILE,
                    source_ref="file-import:source",
                ),
            ),
            expected_revision=store.revision,
        )
        controller = CanvasController()
        adapter = LearningCanvasAdapter(controller)
        adapter.bind(store, artifacts)
        adapter.activate()

        opened = adapter.open_sample("sample:ordinary-source")

        assert (
            opened.context.metadata["source_split_group_id"]
            == "sample:ordinary-source"
        )
        assert prepare_selector_import(
            opened,
            dataset_id=store.draft_id,
        ).split_group_id == "sample:ordinary-source"


def test_canvas_lineage_cannot_be_overridden_by_a_conflicting_split_group() -> None:
    image = QImage(8, 5, QImage.Format.Format_RGBA8888)
    image.fill(QColor("#475569"))
    context = CanvasImageContext.from_image_size(
        width=8,
        height=5,
        capture_context={
            "source_image_ref": "capture/frame.png",
            "source_split_group_id": "capture:recording-a",
        },
    )

    with pytest.raises(SelectorDatasetImportError, match="conflicts"):
        prepare_selector_import(
            CanvasImageSource.from_qimage(
                image,
                context=context,
                source_ref=context.source_image_ref,
            ),
            dataset_id="dataset:lineage-conflict",
            split_group_id="capture:recording-b",
        )


def test_repeated_detection_markup_reuses_full_source_sample(tmp_path) -> None:
    image = QImage(24, 16, QImage.Format.Format_RGBA8888)
    image.fill(QColor("#0f172a"))
    context = CanvasImageContext.from_image_size(
        width=24,
        height=16,
        capture_context={
            "source_image_ref": "project/sources/detection.png",
            "source_image_sha256": "sha256:" + "b" * 64,
        },
    )
    source = CanvasImageSource.from_qimage(
        image,
        context=context,
        source_ref=context.source_image_ref,
    )
    artifacts = ArtifactStore(tmp_path / "artifacts")
    with DetectionDraftStore.create(
        tmp_path / "detection.sqlite3",
        draft_id="dataset:selector-detection",
        name="Selector detection",
    ) as store:
        store.add_classes(
            (ImageClassDefinition("class:defect", "Defect", "#ef4444"),),
            expected_revision=store.revision,
        )
        for bounds in (
            GeometryBounds(2, 3, 8, 10),
            GeometryBounds(12, 4, 20, 13),
        ):
            result = materialize_selector_import(
                prepare_selector_import(
                    source,
                    dataset_id=store.draft_id,
                    geometry=GeometryV1.rect(
                        bounds,
                        source_size=(24, 16),
                        source_revision=context.source_image_sha256,
                    ),
                    initial_class_id="class:defect",
                ),
                artifacts=artifacts,
                store=store,
            )

        samples = store.list_samples(limit=10)
        assert len(samples) == 1
        assert (samples[0].width, samples[0].height) == (24, 16)
        assert len(store.list_objects(samples[0].sample_id)) == 2
        assert result.reused_sample is True


def test_segmentation_markup_becomes_mask_on_full_source(tmp_path) -> None:
    image = QImage(10, 8, QImage.Format.Format_RGBA8888)
    image.fill(QColor("#111827"))
    context = CanvasImageContext.from_image_size(
        width=10,
        height=8,
        capture_context={
            "source_image_ref": "project/sources/segmentation.png",
            "source_image_sha256": "sha256:" + "c" * 64,
        },
    )
    source = CanvasImageSource.from_qimage(
        image,
        context=context,
        source_ref=context.source_image_ref,
    )
    artifacts = ArtifactStore(tmp_path / "artifacts")
    with SegmentationDraftStore.create(
        tmp_path / "segmentation.sqlite3",
        draft_id="dataset:selector-segmentation",
        name="Selector segmentation",
    ) as store:
        store.add_classes(
            (ImageClassDefinition("class:area", "Area", "#22c55e"),),
            expected_revision=store.revision,
        )
        result = materialize_selector_import(
            prepare_selector_import(
                source,
                dataset_id=store.draft_id,
                geometry=GeometryV1.rect(
                    GeometryBounds(2, 1, 7, 6),
                    source_size=(10, 8),
                    source_revision=context.source_image_sha256,
                ),
                initial_class_id="class:area",
            ),
            artifacts=artifacts,
            store=store,
        )

        instances = store.list_instances(result.sample.sample_id)
        assert len(instances) == 1
        assert (result.sample.width, result.sample.height) == (10, 8)
        assert instances[0].mask.contains_pixel(2, 1)
        assert instances[0].mask.contains_pixel(6, 5)
        assert not instances[0].mask.contains_pixel(7, 5)


def _png_bytes(image: QImage) -> bytes:
    buffer = QBuffer()
    assert buffer.open(QIODevice.OpenModeFlag.WriteOnly)
    assert image.save(buffer, "PNG")
    return bytes(buffer.data())


def _strict_cv_bundle(
    tmp_path,
    *,
    suffix: str = "1",
    source_split_group_id: str = "",
) -> dict[str, object]:
    canonical = QImage(24, 16, QImage.Format.Format_RGBA8888)
    canonical.fill(QColor("#1e3a8a"))
    roi = QImage(10, 8, QImage.Format.Format_RGBA8888)
    roi.fill(QColor("#334155"))
    output = QImage(5, 4, QImage.Format.Format_RGBA8888)
    output.fill(QColor(34, 197, 94, 160))
    mask = QImage(5, 4, QImage.Format.Format_Grayscale8)
    mask.fill(0)
    for y in range(1, 3):
        for x in range(1, 4):
            mask.setPixelColor(x, y, QColor("white"))

    cv_artifacts = ArtifactStore(tmp_path / "cv_artifacts")
    canonical_record = cv_artifacts.write_bytes(
        f"selections/sel-{suffix}/source/canonical.png",
        _png_bytes(canonical),
        media_type="image/png",
        file_ext="png",
        producer="test",
    )
    roi_record = cv_artifacts.write_bytes(
        f"selections/sel-{suffix}/source/roi.png",
        _png_bytes(roi),
        media_type="image/png",
        file_ext="png",
        producer="test",
    )
    output_record = cv_artifacts.write_bytes(
        f"selections/sel-{suffix}/runs/run-{suffix}/cutout.png",
        _png_bytes(output),
        media_type="image/png",
        file_ext="png",
        producer="test",
    )
    mask_record = cv_artifacts.write_bytes(
        f"selections/sel-{suffix}/runs/run-{suffix}/mask.png",
        _png_bytes(mask),
        media_type="image/png",
        file_ext="png",
        producer="test",
    )
    transform = FrameTransform2D(
        matrix=((1.0, 0.0, 7.0), (0.0, 1.0, 6.0), (0.0, 0.0, 1.0)),
        model="translation",
        direction="source_to_target",
        source_space="cv_output_px",
        target_space="canonical_source_px",
        source_frame_ref=output_record.artifact_ref,
        target_frame_ref=canonical_record.artifact_ref,
        source_size=(5, 4),
        target_size=(24, 16),
        valid=True,
    )
    common_contract = {
        "output_kind": "cutout",
        "image_size_px": {"w": 5, "h": 4},
        "source_image_artifact_ref": roi_record.artifact_ref,
        "source_window_px": {"x": 7, "y": 6, "w": 5, "h": 4},
        "roi_window_px": {"x": 5, "y": 4, "w": 10, "h": 8},
        "canonical_source_ref": canonical_record.artifact_ref,
        "canonical_source_sha256": canonical_record.content_sha256,
        "canonical_source_size_px": {"w": 24, "h": 16},
        "selection_geometry": GeometryV1.rect(
            GeometryBounds(5, 4, 15, 12),
            source_size=(24, 16),
            source_revision=canonical_record.content_sha256,
        ).to_payload(),
        "selection_context": {"project_ref": "project:test", "element_id": "7"},
    }
    output_contract = cv_output_coordinate_contract(
        **common_contract,
        output_to_source_transform=transform.to_data(),
    )
    mask_transform = FrameTransform2D(
        matrix=transform.matrix,
        model=transform.model,
        direction=transform.direction,
        source_space=transform.source_space,
        target_space=transform.target_space,
        source_frame_ref=mask_record.artifact_ref,
        target_frame_ref=transform.target_frame_ref,
        source_size=transform.source_size,
        target_size=transform.target_size,
        valid=True,
    )
    mask_contract = cv_output_coordinate_contract(
        **{**common_contract, "output_kind": "mask"},
        output_to_source_transform=mask_transform.to_data(),
    )
    canonical_metadata = {
        "source_identity_ref": "project/source/shared.png",
        "source_identity_sha256": "sha256:" + "d" * 64,
    }
    if source_split_group_id:
        canonical_metadata["source_split_group_id"] = source_split_group_id
    canonical_asset = ArtifactEnvelope.from_record(
        canonical_record,
        kind="canonical_source",
        role="source",
        size_px={"w": 24, "h": 16},
        metadata=canonical_metadata,
    ).to_dict()
    roi_asset = ArtifactEnvelope.from_record(
        roi_record,
        kind="roi_input",
        role="source",
        size_px={"w": 10, "h": 8},
    ).to_dict()
    output_asset = ArtifactEnvelope.from_record(
        output_record,
        kind="cutout",
        role="standard_output",
        size_px={"w": 5, "h": 4},
        coordinate_contract=output_contract,
    ).to_dict()
    mask_asset = ArtifactEnvelope.from_record(
        mask_record,
        kind="mask",
        role="spatial_evidence",
        size_px={"w": 5, "h": 4},
        coordinate_contract=mask_contract,
    ).to_dict()
    return {
        "artifact_root": str(cv_artifacts.root_dir),
        "run_id": f"run-{suffix}",
        "selection_id": f"sel-{suffix}",
        "element_id": "element-7",
        "primary_output_kind": "cutout",
        "primary_output_artifact_ref": output_record.artifact_ref,
        "canonical_source_asset": canonical_asset,
        "roi_source_asset": roi_asset,
        "assets": [output_asset, mask_asset],
    }


def test_actual_cv_saver_bundle_imports_with_crop_offset_and_bare_digest(
    tmp_path,
) -> None:
    from screen_selector.cv.results.cv_saver import _persist_cv_bundle_for_panel

    class ModeBox:
        def currentData(self, *_args):
            return "Seg-GrabCut"

        def currentText(self):
            return "Seg-GrabCut"

    class ParamsEditor:
        def set_mode(self, _mode):
            pass

        def get_params(self):
            return {"iterations": 5, "output_mode": ["binary", "cutout"]}

    canonical = QImage(24, 16, QImage.Format.Format_RGBA8888)
    canonical.fill(QColor("#1e3a8a"))
    source = CanvasImageSource.from_qimage(
        canonical,
        context=CanvasImageContext.from_image_size(
            width=24,
            height=16,
            capture_context={
                "source_image_ref": "test:actual-canonical",
                "source_split_group_id": "capture:actual-source",
            },
        ),
        source_ref="test:actual-canonical",
    )
    element = ScreenElement(5, 4, 15, 12, id="element-actual", name="ROI")
    selection_manager = SimpleNamespace(
        get_element_by_id=lambda element_id: (
            element if element_id == element.id else None
        )
    )
    roi = np.zeros((8, 10, 3), dtype=np.uint8)
    roi[:, :] = (20, 90, 150)
    mask = np.zeros((8, 10), dtype=np.uint8)
    mask[1:6, 2:8] = 255
    context = SelectionContextToken(
        project_ref="project:test",
        element_id=element.id,
    )
    panel = SimpleNamespace(
        _allow_legacy_cv_recipe_adapter=True,
        mode_box=ModeBox(),
        method_params_editor=ParamsEditor(),
        last_metrics={},
        last_roi=roi,
        last_mask=mask,
        last_contours=None,
        _last_roi_shape_mask=np.full((8, 10), 255, dtype=np.uint8),
        _last_roi_input_token={
            "canonical_source_ref": source.source_ref,
            "canonical_source_split_group_id": "capture:actual-source",
            "geometry": [24, 16],
            "roi_window_px": {"x": 5, "y": 4, "w": 10, "h": 8},
            "selection_geometry": element.geometry_v1.to_payload(),
            "selection_context": context.to_dict(),
        },
        _selection_context_status="current",
        current_selection_context_token=lambda: context,
        mw=SimpleNamespace(
            screenshot_manager=SimpleNamespace(session_data_path=str(tmp_path)),
            selection_manager=selection_manager,
            canvas_controller=SimpleNamespace(
                image_source=source,
                selection_subject=SimpleNamespace(id=element.id),
            ),
        ),
    )
    frame = CVFrame(image=roi, base_image=roi, mask=mask)

    metadata = _persist_cv_bundle_for_panel(
        panel,
        series_kind="cv_result",
        primary_output_kind="cutout",
        result_frame=frame,
    )

    assert metadata is not None
    assert metadata["canonical_source_asset"]["metadata"][
        "source_split_group_id"
    ] == "capture:actual-source"
    primary = next(
        asset
        for asset in metadata["assets"]
        if asset["artifact_ref"] == metadata["primary_output_artifact_ref"]
    )
    assert len(primary["sha256"]) == 64
    assert not primary["sha256"].startswith("sha256:")
    contract = primary["coordinate_contract"]
    assert contract["source_window_px"] == {"x": 7, "y": 5, "w": 6, "h": 5}
    transform = FrameTransform2D.from_data(contract["output_to_source_transform"])
    assert transform.map_points(((0.0, 0.0),)) == ((7.0, 5.0),)

    plan = prepare_cv_result_import(
        metadata,
        dataset_id="dataset:actual-cv-lineage",
    )
    assert plan.split_group_id == "capture:actual-source"

    learning_artifacts = ArtifactStore(tmp_path / "learning_artifacts")
    with ClassificationDraftStore.create(
        tmp_path / "actual-cv.sqlite3",
        draft_id="dataset:actual-cv",
        name="Actual CV",
    ) as store:
        store.add_classes(
            (ImageClassDefinition("class:object", "Object", "#22c55e"),),
            expected_revision=store.revision,
        )
        materialized = materialize_selector_import(
            prepare_cv_result_import(
                metadata,
                dataset_id=store.draft_id,
                initial_class_id="class:object",
            ),
            artifacts=learning_artifacts,
            store=store,
        )
        assert (materialized.sample.width, materialized.sample.height) == (6, 5)


def test_canonical_cv_output_materializes_with_run_provenance(tmp_path) -> None:
    metadata = _strict_cv_bundle(tmp_path)
    learning_artifacts = ArtifactStore(tmp_path / "learning_artifacts")
    with ClassificationDraftStore.create(
        tmp_path / "cv-draft.sqlite3",
        draft_id="dataset:cv-import",
        name="CV import",
    ) as store:
        store.add_classes(
            (ImageClassDefinition("class:green", "Green", "#22c55e"),),
            expected_revision=store.revision,
        )
        plan = prepare_cv_result_import(
            metadata,
            dataset_id=store.draft_id,
            initial_class_id="class:green",
        )
        result = materialize_selector_import(
            plan,
            artifacts=learning_artifacts,
            store=store,
        )

        evidence_link = parse_source_evidence_link(result.sample.source_ref)
        assert evidence_link is not None
        evidence = json.loads(
            learning_artifacts.read_bytes(evidence_link.artifact_ref).decode("utf-8")
        )
        assert evidence["provenance"]["route"] == "roi_result_to_dataset"
        assert evidence["provenance"]["artifact_sha256"] == metadata["assets"][0]["sha256"]
        assert evidence["provenance"]["canonical_source_sha256"] == metadata[
            "canonical_source_asset"
        ]["sha256"]
        assert evidence["provenance"]["alpha_composite_policy"] == "flatten_alpha:#000000"
        assert source_split_group_id(
            sample_id=result.sample.sample_id,
            source_ref=result.sample.source_ref,
        ).startswith("source:")
        assert (result.sample.width, result.sample.height) == (5, 4)
        mapped = FrameTransform2D.from_data(
            evidence["output_to_source_transform"]
        ).map_points(((0.0, 0.0),))
        assert mapped == ((7.0, 6.0),)


def test_cv_result_mask_maps_to_full_source_segmentation_and_needs_review(
    tmp_path,
) -> None:
    metadata = _strict_cv_bundle(tmp_path)
    learning_artifacts = ArtifactStore(tmp_path / "learning_artifacts")
    with SegmentationDraftStore.create(
        tmp_path / "segmentation-cv.sqlite3",
        draft_id="dataset:cv-segmentation",
        name="CV segmentation",
    ) as store:
        store.add_classes(
            (ImageClassDefinition("class:object", "Object", "#22c55e"),),
            expected_revision=store.revision,
        )
        result = materialize_selector_import(
            prepare_cv_result_import(
                metadata,
                dataset_id=store.draft_id,
                initial_class_id="class:object",
                representation=(
                    CvResultDatasetRepresentation.CANONICAL_SOURCE_WITH_MASK
                ),
            ),
            artifacts=learning_artifacts,
            store=store,
        )

        sample = store.get_sample(result.sample.sample_id)
        instance = store.list_instances(sample.sample_id)[0]
        assert (sample.width, sample.height) == (24, 16)
        assert instance.mask.bounds == GeometryBounds(8, 7, 11, 9)
        assert sample.state.review_state is SegmentationReviewState.NEEDS_REVIEW
        assert parse_source_evidence_link(instance.source_ref) is not None


def test_cv_result_mask_maps_to_derived_detection_coordinates(tmp_path) -> None:
    metadata = _strict_cv_bundle(tmp_path)
    learning_artifacts = ArtifactStore(tmp_path / "learning_artifacts")
    with DetectionDraftStore.create(
        tmp_path / "detection-cv.sqlite3",
        draft_id="dataset:cv-detection",
        name="CV detection",
    ) as store:
        store.add_classes(
            (ImageClassDefinition("class:object", "Object", "#22c55e"),),
            expected_revision=store.revision,
        )
        result = materialize_selector_import(
            prepare_cv_result_import(
                metadata,
                dataset_id=store.draft_id,
                initial_class_id="class:object",
                representation=(
                    CvResultDatasetRepresentation.DERIVED_OUTPUT_WITH_MASK
                ),
            ),
            artifacts=learning_artifacts,
            store=store,
        )

        sample = store.get_sample(result.sample.sample_id)
        detected = store.list_objects(sample.sample_id)[0]
        assert (sample.width, sample.height) == (5, 4)
        assert detected.bounds == GeometryBounds(1, 1, 4, 3)
        assert sample.state.review_state is DetectionReviewState.NEEDS_REVIEW
        assert parse_source_evidence_link(detected.source_ref) is not None


def test_cv_rois_from_same_canonical_source_share_one_split_group(tmp_path) -> None:
    first = prepare_cv_result_import(
        _strict_cv_bundle(tmp_path, suffix="first"),
        dataset_id="dataset:grouping",
    )
    second = prepare_cv_result_import(
        _strict_cv_bundle(tmp_path, suffix="second"),
        dataset_id="dataset:grouping",
    )

    assert first.split_group_id == second.split_group_id
    assert first.split_group_id.startswith("source:")


def test_direct_and_cv_derivatives_share_canonical_source_split_group(
    tmp_path,
) -> None:
    image = QImage(24, 16, QImage.Format.Format_RGBA8888)
    image.fill(QColor("#1e3a8a"))
    context = CanvasImageContext.from_image_size(
        width=24,
        height=16,
        capture_context={
            "source_image_ref": "project/source/shared.png",
            "source_image_sha256": "sha256:" + "d" * 64,
        },
    )
    direct = prepare_selector_import(
        CanvasImageSource.from_qimage(
            image,
            context=context,
            source_ref=context.source_image_ref,
        ),
        dataset_id="dataset:shared-source",
    )
    derived = prepare_cv_result_import(
        _strict_cv_bundle(tmp_path),
        dataset_id="dataset:shared-source",
    )

    assert direct.split_group_id == derived.split_group_id


def test_cv_derivative_inherits_ultimate_source_split_group(tmp_path) -> None:
    plan = prepare_cv_result_import(
        _strict_cv_bundle(
            tmp_path,
            source_split_group_id="capture:recording-7",
        ),
        dataset_id="dataset:inherited-lineage",
    )

    assert plan.split_group_id == "capture:recording-7"
    assert plan.provenance["source_split_group_id"] == "capture:recording-7"


def test_identical_cv_media_cannot_merge_conflicting_source_split_groups(
    tmp_path,
) -> None:
    first = prepare_cv_result_import(
        _strict_cv_bundle(
            tmp_path,
            suffix="group-a",
            source_split_group_id="capture:recording-a",
        ),
        dataset_id="dataset:conflicting-lineage",
        initial_class_id="class:a",
        representation=CvResultDatasetRepresentation.DERIVED_OUTPUT_WITH_MASK,
    )
    second = prepare_cv_result_import(
        _strict_cv_bundle(
            tmp_path,
            suffix="group-b",
            source_split_group_id="capture:recording-b",
        ),
        dataset_id="dataset:conflicting-lineage",
        initial_class_id="class:b",
        representation=CvResultDatasetRepresentation.DERIVED_OUTPUT_WITH_MASK,
    )
    artifacts = ArtifactStore(tmp_path / "learning_artifacts")
    with DetectionDraftStore.create(
        tmp_path / "conflicting-lineage.sqlite3",
        draft_id="dataset:conflicting-lineage",
        name="Conflicting lineage",
    ) as store:
        store.add_classes(
            (
                ImageClassDefinition("class:a", "A", "#ef4444"),
                ImageClassDefinition("class:b", "B", "#22c55e"),
            ),
            expected_revision=store.revision,
        )
        materialize_selector_import(first, artifacts=artifacts, store=store)

        with pytest.raises(
            SelectorDatasetImportError,
            match="different source split group",
        ):
            materialize_selector_import(second, artifacts=artifacts, store=store)

        assert len(store.list_samples(limit=10)) == 1
        assert len(store.list_objects(store.list_samples(limit=10)[0].sample_id)) == 1


def test_cv_manifest_rejects_prefixed_envelope_digest(tmp_path) -> None:
    metadata = _strict_cv_bundle(tmp_path)
    metadata["assets"][0]["sha256"] = "sha256:" + metadata["assets"][0]["sha256"]

    with pytest.raises(SelectorDatasetImportError, match="64-character"):
        prepare_cv_result_import(metadata, dataset_id="dataset:invalid-digest")


def test_cv_manifest_rejects_source_window_that_disagrees_with_transform(
    tmp_path,
) -> None:
    metadata = _strict_cv_bundle(tmp_path)
    primary_ref = metadata["primary_output_artifact_ref"]
    primary = next(
        asset
        for asset in metadata["assets"]
        if asset["artifact_ref"] == primary_ref
    )
    primary["coordinate_contract"]["source_window_px"]["x"] += 1

    with pytest.raises(SelectorDatasetImportError, match="does not match its transform"):
        prepare_cv_result_import(metadata, dataset_id="dataset:invalid-window")


def test_annotated_cv_import_rolls_back_new_sample_when_annotation_fails(
    monkeypatch,
    tmp_path,
) -> None:
    metadata = _strict_cv_bundle(tmp_path)
    learning_artifacts = ArtifactStore(tmp_path / "learning_artifacts")
    with SegmentationDraftStore.create(
        tmp_path / "atomic-cv.sqlite3",
        draft_id="dataset:atomic-cv",
        name="Atomic CV",
    ) as store:
        store.add_classes(
            (ImageClassDefinition("class:object", "Object", "#22c55e"),),
            expected_revision=store.revision,
        )
        plan = prepare_cv_result_import(
            metadata,
            dataset_id=store.draft_id,
            initial_class_id="class:object",
            representation=CvResultDatasetRepresentation.CANONICAL_SOURCE_WITH_MASK,
        )

        def fail_add_instance(*_args, **_kwargs):
            raise RuntimeError("injected annotation failure")

        monkeypatch.setattr(store, "add_instance", fail_add_instance)
        with pytest.raises(RuntimeError, match="injected annotation failure"):
            materialize_selector_import(
                plan,
                artifacts=learning_artifacts,
                store=store,
            )

        assert store.list_samples(limit=10) == ()
