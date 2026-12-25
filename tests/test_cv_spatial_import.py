"""A nonzero live ROI must remain executable after runtime artifacts move."""
import cv2
import numpy as np
import pytest

from project_core.storage import ArtifactStore
from screen_selector.cv.artifacts_2d import FrameTransform2D
from screen_selector.cv.code_export import capture_project_subjects, generate_bundle
from screen_selector.cv.methods.core.registry import get_method, get_method_descriptor_by_step_type
from screen_selector.cv.pipeline.registry import merge_params_with_defaults
from screen_selector.cv.result_store.contracts import ArtifactEnvelope, ResultManifest, cv_output_coordinate_contract
from screen_selector.cv.result_store.execution_recipe import (
    CVExecutionRecipeBuilder, CVExecutionLineage, CVExecutionRecipeInput, CVRecipeInputSource,
)
from screen_selector.cv.results.run_snapshot_builder import build_config_snapshot
from screen_selector.selector.domain.models import ImageAnnotationEntry, ScreenElement
from screen_selector.selector.persistence.artifact_refs import build_run_artifact_layout
from screen_selector.selector.persistence.cv_artifact_importer import CvArtifactImporter, CvArtifactImportContext


@pytest.mark.parametrize("source_fault", ["", "missing", "changed"])
def test_project_import_keeps_roi_source_evidence_and_executable_binding(tmp_path, source_fault):
    runtime = ArtifactStore(tmp_path / "runtime")
    project_store = ArtifactStore(tmp_path / "project" / "artifacts")
    layout = build_run_artifact_layout(
        selection_id="selection", run_id="run", source_kind="element_view",
        element_id="element", run_kind="single_method", method_key="Edges",
    )
    image = np.zeros((48, 64, 3), dtype=np.uint8)
    image[10:35, 14:48] = (240, 180, 250)
    x, y, w, h = 5, 7, 50, 33
    roi = image[y:y+h, x:x+w].copy()
    params = merge_params_with_defaults("canny", {"threshold1": 32, "threshold2": 110})
    result = get_method("Edges").run(None, roi, params)

    def write_image(ref, pixels):
        ok, encoded = cv2.imencode(".png", pixels)
        assert ok
        return runtime.write_bytes(ref, encoded.tobytes(), media_type="image/png")

    canonical = write_image(layout.canonical_source_image_ref, image)
    write_image(layout.source_image_ref, roi)
    mask = write_image(layout.mask_ref, result.mask)
    transform = FrameTransform2D(
        matrix=np.array([[1., 0., x], [0., 1., y], [0., 0., 1.]]),
        model="affine", direction="source_to_target", source_space="cv_output_px",
        target_space="canonical_source_px", source_frame_ref=layout.mask_ref,
        target_frame_ref=layout.canonical_source_image_ref, source_size=(w, h),
        target_size=(64, 48), valid=True,
    )
    contract = cv_output_coordinate_contract(
        output_kind="mask", image_size_px={"w": w, "h": h},
        source_image_artifact_ref=layout.source_image_ref,
        source_window_px=dict(x=x, y=y, w=w, h=h), roi_window_px=dict(x=x, y=y, w=w, h=h),
        output_to_source_transform=transform.to_data(),
        canonical_source_ref=layout.canonical_source_image_ref,
        canonical_source_sha256=canonical.content_sha256,
        canonical_source_size_px={"w": 64, "h": 48},
    )
    asset = ArtifactEnvelope.from_record(mask, kind="mask", role="standard_output",
        size_px={"w": w, "h": h}, coordinate_contract=contract)
    builder = CVExecutionRecipeBuilder(
        descriptor_resolver=get_method_descriptor_by_step_type, params_normalizer=merge_params_with_defaults,
    )
    recipe = builder.build_single(
        recipe_id="applied", cv_mode="general", lineage=CVExecutionLineage("source.png", 3, 2),
        input_contract=CVExecutionRecipeInput(
            "input", CVRecipeInputSource.CANONICAL_SOURCE, "image", "source.png", 3, 2,
            pixel_format="uint8x3", color_space="bgr", shape=roi.shape, dtype="uint8",
            coordinate_space="source_image_px",
        ), method_key="canny", params=params,
    )
    metadata = {
        "run_id": "run", "selection_id": "selection", "run_kind": "single_method",
        "method_key": "Edges", "source_kind": "element_view", "artifact_root": str(tmp_path / "runtime"),
        "source_image_path": str(runtime.resolve_ref(layout.source_image_ref)),
        "config_snapshot": build_config_snapshot(mode="Edges", applied_config={
            **params, "execution_recipe_graph": recipe.to_dict(),
        }).to_dict(), "metrics": result.metrics, "assets": [asset.to_dict()],
    }
    element = ScreenElement(x, y, x+w, y+h, id="element")
    entry = ImageAnnotationEntry(
        image_path=str(runtime.resolve_ref(layout.mask_ref)), annotation="cv_result",
        output_kind="mask", cv_run_id="run", cv_metadata=metadata,
    )
    manifest = ResultManifest()
    importer = CvArtifactImporter(CvArtifactImportContext(
        "artifacts", project_store, manifest, set(), set(), {},
    ))
    if source_fault == "missing":
        runtime.resolve_ref(layout.canonical_source_image_ref).unlink()
    elif source_fault == "changed":
        runtime.resolve_ref(layout.canonical_source_image_ref).unlink()
        write_image(layout.canonical_source_image_ref, np.full_like(image, 99))
    if source_fault:
        with pytest.raises(ValueError, match="CV (spatial source is unavailable|canonical source hash)"):
            importer.import_entry(entry, {"cv_metadata": metadata}, element, 0)
        assert not manifest.cv_runs
        return

    saved_entry = importer.import_entry(entry, {"cv_metadata": metadata}, element, 0)
    project_store.write_json("manifest.json", manifest.to_dict())
    runtime.root_dir.rename(tmp_path / "unavailable-runtime")
    payload = {"artifact_root": "artifacts", "cv_result_manifest_path": "artifacts/manifest.json",
               "gui_elements": [{"id": element.id, "image_series": [saved_entry]}]}
    subjects = capture_project_subjects(payload, project_dir=tmp_path / "project")
    assert len(subjects) == 1
    assert subjects[0].source_binding["shape"] == list(image.shape)
    assert subjects[0].source_binding["roi"] == [x, y, w, h]
    assert generate_bundle(subjects[0]).ready
    persisted = manifest.cv_runs[0].outputs.assets[0]
    assert persisted.coordinate_contract == contract
    copied_image = cv2.imread(str(project_store.resolve_ref(contract["canonical_source_ref"])))
    np.testing.assert_array_equal(copied_image, image)
    # Export works after the old runtime directory has become unavailable.
    assert not persisted.path
