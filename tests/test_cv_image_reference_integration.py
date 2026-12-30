"""Real CV save -> project relocation -> pixels, Learning, history and cleanup."""

import json
from pathlib import Path
from types import SimpleNamespace

import cv2
import numpy as np
import pytest
from PySide6.QtCore import Qt
from PySide6.QtGui import QImage

from project_core.storage import ArtifactStore
from screen_selector.cv.image_artifacts.reader import ImageArtifactReader, is_image_view
from screen_selector.cv.image_artifacts.writer import expand_image_refs
from screen_selector.cv.methods.core.types import CVFrame
from screen_selector.cv.results.cv_saver import _persist_cv_bundle_for_panel
from screen_selector.cv.result_store.contracts import (
    ArtifactEnvelope,
    CvRunOutputs,
    CvRunRecord,
    ResultManifest,
    SourceSelection,
)
from screen_selector.selector.domain.image_source import CanvasImageSource
from screen_selector.selector.domain.models import ImageAnnotationEntry, ScreenElement
from screen_selector.selector.persistence.data_manager import DataManager
from screen_selector.selector.persistence.project_cv_store import (
    ManifestIndex,
    purge_cv_resources_for_element,
)
from screen_selector.shared.selection_context import SelectionContextToken

# Reuse the existing project-shell fixture, not a second serializer implementation.
from test_selector_cv_metadata_persistence import (
    _DummyCanvasController,
    _DummyModeBox,
    _DummyMethodParamsEditor,
)


@pytest.fixture
def saved_view(tmp_path):
    pixels = np.random.default_rng(991).integers(0, 256, (240, 320, 4), dtype=np.uint8)
    pixels[:, :, 3] = 255
    qimage = QImage(
        pixels.data, 320, 240, pixels.strides[0], QImage.Format.Format_RGBA8888
    ).copy()
    source = CanvasImageSource.from_qimage(qimage, source_ref="test:frozen-frame")
    element = ScreenElement(48, 36, 248, 196, id="region-1", name="Object")
    from screen_selector.selector.domain.geometry import GeometryV1

    element.geometry_v1 = GeometryV1.rect(
        element.geometry_v1.bounds,
        source_size=(320, 240),
        source_revision="sha256:" + "a" * 64,
    )
    roi = cv2.cvtColor(pixels[36:196, 48:248], cv2.COLOR_RGBA2BGR)
    mask = np.zeros((160, 200), dtype=np.uint8)
    mask[10:150, 20:180] = 255
    mask[40:80, 60:100] = 0
    context = SelectionContextToken(project_ref="test:project", element_id=element.id)
    panel = SimpleNamespace(
        _allow_legacy_cv_recipe_adapter=True,
        mode_box=_DummyModeBox("single_method"),
        single_method_box=_DummyModeBox("Seg-GrabCut"),
        method_params_editor=_DummyMethodParamsEditor(
            {"iterations": 5, "output_mode": ["binary", "cutout"]}
        ),
        last_metrics={},
        last_roi=roi,
        last_mask=mask,
        last_contours=None,
        _last_roi_shape_mask=np.full(mask.shape, 255, dtype=np.uint8),
        _last_roi_input_token={
            "canonical_source_ref": source.source_ref,
            "geometry": [320, 240],
            "roi_window_px": {"x": 48, "y": 36, "w": 200, "h": 160},
            "selection_geometry": element.geometry_v1.to_payload(),
            "selection_context": context.to_dict(),
        },
        _selection_context_status="current",
        current_selection_context_token=lambda: context,
        mw=SimpleNamespace(
            screenshot_manager=SimpleNamespace(
                session_data_path=str(tmp_path / "session")
            ),
            selection_manager=SimpleNamespace(get_element_by_id=lambda _id: element),
            canvas_controller=SimpleNamespace(
                image_source=source, selection_subject=SimpleNamespace(id=element.id)
            ),
        ),
    )
    metadata = _persist_cv_bundle_for_panel(
        panel,
        series_kind="cv_result",
        primary_output_kind="cutout",
        result_frame=CVFrame(image=roi, base_image=roi, mask=mask),
    )
    assert metadata is not None
    assert is_image_view(metadata["source_image_ref"])
    assert is_image_view(metadata["primary_output_path"])
    expected = pixels[46:186, 68:228].copy()
    expected[:, :, 3] = mask[10:150, 20:180]
    return element, panel, metadata, expected


def test_real_saver_deduplicates_source_and_freezes_geometry(saved_view):
    _, panel, first, expected = saved_view
    second = _persist_cv_bundle_for_panel(
        panel, series_kind="cv_result", primary_output_kind="cutout"
    )
    assert second is not None
    assert first["canonical_source_image_ref"] == second["canonical_source_image_ref"]
    assert first["source_image_ref"] == second["source_image_ref"]
    assert first["primary_output_path"] == second["primary_output_path"]
    panel._last_roi_input_token["roi_window_px"]["x"] = 3
    np.testing.assert_array_equal(
        ImageArtifactReader().rgba(first["primary_output_path"]), expected
    )


def test_save_load_save_as_preserves_closed_views_and_learning_import(
    saved_view, tmp_path
):
    from learning_workspace.selector_import import (
        prepare_cv_result_import,
        CvResultDatasetRepresentation,
    )

    element, _, metadata, expected = saved_view
    element.image_series = [
        ImageAnnotationEntry(
            image_path=metadata["primary_output_path"],
            annotation="CV result",
            cv_metadata=metadata,
            cv_run_id=metadata["run_id"],
            artifact_ref=metadata["primary_output_artifact_ref"],
            output_kind="cutout",
        )
    ]
    project = tmp_path / "first.json"
    saver = DataManager(_DummyCanvasController({element.id: element}))
    assert saver.save_annotations(str(project), project_name="Image views")
    payload = json.loads(project.read_text(encoding="utf-8"))
    assert payload["metadata"]["artifact_validation_report"]["status"] == "ok"
    from screen_selector.selector.persistence.result_export_service import (
        ResultExportService,
    )

    exported = ResultExportService().build_from_project_file(str(project))
    views = [a for a in exported["assets"] if a.get("image_view")]
    assert views
    assert any(a.get("kind") == "image_dependency" for a in exported["assets"])
    (tmp_path / "session").rename(tmp_path / "removed-session")
    loader = DataManager(_DummyCanvasController())
    assert loader.load_annotations(str(project)).elements_loaded
    loaded = next(iter(loader.graph_manager.elements.values()))
    entry = loaded.image_series[0]
    np.testing.assert_array_equal(
        ImageArtifactReader().rgba(entry.image_path, verify=True), expected
    )
    assert (
        entry.cv_metadata["canonical_source_asset"]["artifact_ref"]
        == metadata["canonical_source_image_ref"]
    )
    plan = prepare_cv_result_import(
        entry.cv_metadata,
        dataset_id="dataset:relocated",
        representation=CvResultDatasetRepresentation.CANONICAL_SOURCE_WITH_MASK,
    )
    assert (plan.width, plan.height) == (320, 240)
    assert plan.annotation_mask_rows is not None
    copied_project = tmp_path / "copy" / "copied.json"
    copied_project.parent.mkdir()
    assert DataManager(_DummyCanvasController({loaded.id: loaded})).save_annotations(
        str(copied_project), project_name="Copy"
    )
    (tmp_path / "first_artifacts").rename(tmp_path / "removed-project-artifacts")
    cold = DataManager(_DummyCanvasController())
    assert cold.load_annotations(str(copied_project)).elements_loaded
    copied = next(iter(cold.graph_manager.elements.values())).image_series[0]
    np.testing.assert_array_equal(
        ImageArtifactReader().rgba(copied.image_path, verify=True), expected
    )
    assert prepare_cv_result_import(
        copied.cv_metadata, dataset_id="dataset:copy"
    ).png_bytes


def test_runtime_loads_view_templates_without_treating_json_as_png(
    saved_view, tmp_path, monkeypatch
):
    from automation_runtime.manager_gui.gui_automation import projects
    from test_automation_project_coordinates import _project_payload
    from vision.recognition import TemplateRecognizer

    _, _, metadata, expected = saved_view
    asset = next(a for a in metadata["assets"] if a["kind"] == "cutout")
    payload = _project_payload(
        target={
            "kind": "region",
            "coordinate_space": "screen_physical_px",
            "rect": {"x": 0, "y": 0, "w": 320, "h": 240},
        },
        raw_size={"w": 320, "h": 240},
        bounding_box={"x1": 48, "y1": 36, "width": 200, "height": 160},
    )
    payload["gui_elements"][0]["image_series"] = [
        {
            "image_path": Path(asset["path"]).relative_to(tmp_path).as_posix(),
            "role": "automation_template",
            "sha256": asset["sha256"],
            "primary": True,
        }
    ]
    project = tmp_path / "runtime.json"
    project.write_text(json.dumps(payload), encoding="utf-8")
    templates = []
    recognizer = TemplateRecognizer(
        {
            "templates_dir": str(tmp_path / "runtime-templates"),
            "autoload_templates": False,
        },
        screen_capture=object(),
    )

    from automation_runtime.manager_gui.gui_automation import core

    add_template = recognizer.add_template

    def register(name, pixels):
        templates.append((name, pixels))
        return add_template(name, pixels)

    monkeypatch.setenv("AM_ACTUATION_MODE", "record")
    monkeypatch.setattr(core, "create_screen_capture", lambda config: object())
    monkeypatch.setattr(core, "TextRecognizer", lambda *args: None)
    monkeypatch.setattr(core, "TemplateRecognizer", lambda *args, **kwargs: recognizer)
    monkeypatch.setattr(recognizer, "add_template", register)
    controller, _ = projects.load_project(project, threshold=0.8)
    with controller:
        assert controller.get_template_metadata("button") is not None
    assert len(templates) == 1 and templates[0][0] == "button"
    np.testing.assert_array_equal(
        templates[0][1], cv2.cvtColor(expected, cv2.COLOR_RGBA2BGRA)
    )
    template = recognizer.templates["button"]
    np.testing.assert_array_equal(
        template["image"], cv2.cvtColor(expected, cv2.COLOR_RGBA2BGR)
    )
    np.testing.assert_array_equal(
        template["mask"], (expected[:, :, 3] > 0).astype(np.uint8) * 255
    )
    np.testing.assert_array_equal(
        cv2.imread(template["path"], cv2.IMREAD_UNCHANGED), templates[0][1]
    )
    recognizer.close()


def test_learning_materializes_owned_pixels_before_cv_session_disappears(
    saved_view, tmp_path
):
    from learning_data import ClassificationDraftStore, ImageClassDefinition
    from learning_workspace.selector_import import (
        prepare_cv_result_import,
        materialize_selector_import,
    )

    _, _, metadata, expected = saved_view
    artifacts = ArtifactStore(tmp_path / "learning-assets")
    with ClassificationDraftStore.create(
        tmp_path / "learning.sqlite3", draft_id="dataset:owned", name="Owned"
    ) as store:
        store.add_classes(
            (ImageClassDefinition("class:object", "Object", "#22c55e"),),
            expected_revision=store.revision,
        )
        result = materialize_selector_import(
            prepare_cv_result_import(
                metadata, dataset_id=store.draft_id, initial_class_id="class:object"
            ),
            artifacts=artifacts,
            store=store,
        )
        assert (result.sample.width, result.sample.height) == (
            expected.shape[1],
            expected.shape[0],
        )
        (tmp_path / "session").rename(tmp_path / "expired-session")
        sample = store.get_sample(result.sample.sample_id)
        assert sample is not None
        # Learning owns ordinary lossless media and does not retain a dependency
        # on runtime CV files for training/export.
        assert list(artifacts.root_dir.rglob("*.png"))
        for path in artifacts.root_dir.rglob("*.png"):
            assert not QImage(str(path)).isNull()


def test_view_thumbnail_history_registry_and_format_derivative(saved_view, qtbot):
    from screen_selector.cv.history.integration import _load_saved_primary_image
    from screen_selector.cv.segmentation.models import (
        register_region_from_image_file,
        get_region_for_view,
    )
    from screen_selector.cv.results.output_derivatives import derive_output_mode
    from screen_selector.selector.ui.info_panel.views.image_series_widget import (
        _OutputTile,
    )

    _, _, metadata, expected = saved_view
    path = metadata["primary_output_path"]
    tile = _OutputTile({"image_path": path, "kind": "cutout"}, {"image_path": path})
    qtbot.addWidget(tile)
    tile.show()
    assert (
        tile._preview_label.pixmap() is not None
        and not tile._preview_label.pixmap().isNull()
    )
    with qtbot.waitSignal(tile.open_requested) as signal:
        qtbot.mouseDClick(tile, Qt.MouseButton.LeftButton)
    assert signal.args == [path]
    image = _load_saved_primary_image(metadata)
    assert image is not None and (image.width(), image.height()) == (160, 140)
    view = register_region_from_image_file(path)
    assert view is not None and get_region_for_view(view) is not None
    before = Path(path).read_bytes()
    # Shared pixels do not make output coordinate contracts interchangeable.
    from copy import deepcopy

    source_asset = next(a for a in metadata["assets"] if a["kind"] == "cutout")
    other_kind = deepcopy(source_asset)
    other_kind["kind"] = "other_output"
    other_kind["coordinate_contract"]["canonical_source_ref"] = "wrong_source.png"
    metadata = {**metadata, "assets": [other_kind, *metadata["assets"]]}
    updated, asset = derive_output_mode(metadata, path, "grayscale")
    assert (
        asset["coordinate_contract"]["canonical_source_ref"]
        == source_asset["coordinate_contract"]["canonical_source_ref"]
    )
    assert Path(path).read_bytes() == before
    assert (
        updated["primary_output_artifact_ref"]
        != metadata["primary_output_artifact_ref"]
    )
    gray = expected.copy()
    gray[:, :, :3] = cv2.cvtColor(gray[:, :, :3], cv2.COLOR_RGB2GRAY)[:, :, None]
    np.testing.assert_array_equal(ImageArtifactReader().rgba(asset["path"]), gray)


@pytest.mark.parametrize("broken_retained", [False, True])
def test_purge_retains_dependencies_until_last_result_is_removed(
    saved_view, tmp_path, broken_retained
):
    from screen_selector.cv.image_artifacts.writer import (
        ImageArtifactWriter,
        encode_png,
    )

    _, _, metadata, _ = saved_view
    root = Path(metadata["artifact_root"])
    store = ArtifactStore(root)
    ref = metadata["primary_output_artifact_ref"]
    canonical_ref = metadata["canonical_source_image_ref"]
    writer = ImageArtifactWriter(store, producer="test")
    source = writer.raster(store.read_bytes(canonical_ref))
    source_pixels = ImageArtifactReader().rgba(store.resolve_ref(canonical_ref))
    expected = source_pixels[50:190, 80:240]
    retained = writer.derived(
        encode_png(expected), source=source, window_px=(80, 50, 160, 140)
    )
    assert is_image_view(retained.artifact_ref) and retained.artifact_ref != ref
    selections = [
        SourceSelection(
            selection_id="s1",
            source_kind="element_view",
            element_id="e1",
            source_image_artifact_ref=canonical_ref,
        ),
        SourceSelection(selection_id="s2", source_kind="element_view", element_id="e2"),
    ]
    runs = [
        CvRunRecord(
            run_id=f"r{i}",
            selection_id=f"s{i}",
            run_kind="single_method",
            outputs=CvRunOutputs(
                assets=[ArtifactEnvelope(kind="cutout", artifact_ref=r)],
                primary_output_kind="cutout",
            ),
        )
        for i, r in ((1, ref), (2, retained.artifact_ref))
    ]
    manifest = ResultManifest(selections=selections, cv_runs=runs)
    manifest_path = store.write_manifest(
        "result_manifest", manifest.to_dict(), expected_current_digest=None
    )
    index = ManifestIndex(
        manifest, {s.selection_id: s for s in selections}, {r.run_id: r for r in runs}
    )
    closure = expand_image_refs(store, {retained.artifact_ref})
    relative_root = root.relative_to(tmp_path).as_posix()
    if broken_retained:
        store.resolve_ref(retained.artifact_ref).write_bytes(b"damaged")
    before_manifest = manifest_path.read_bytes()
    index, report = purge_cv_resources_for_element(
        project_dir=str(tmp_path),
        artifact_root_rel=relative_root,
        manifest_index=index,
        element_id="e1",
    )
    if broken_retained:
        assert not report.success
        assert manifest_path.read_bytes() == before_manifest
        assert store.has_artifact(ref) and store.has_artifact(canonical_ref)
        return
    assert report.success
    assert not store.has_artifact(ref)
    assert all(store.has_artifact(r) for r in closure)
    np.testing.assert_array_equal(
        ImageArtifactReader().rgba(store.resolve_ref(retained.artifact_ref)), expected
    )
    _, report = purge_cv_resources_for_element(
        project_dir=str(tmp_path),
        artifact_root_rel=relative_root,
        manifest_index=index,
        element_id="e2",
    )
    assert report.success
    assert not any(store.has_artifact(r) for r in closure)


def test_shared_pixels_are_disambiguated_by_output_kind_in_learning(saved_view):
    from copy import deepcopy
    from learning_workspace.selector_import import prepare_cv_result_import

    _, _, metadata, _ = saved_view
    payload = deepcopy(metadata)
    source = next(a for a in payload["assets"] if a["kind"] == "cutout")
    same_pixels = deepcopy(source)
    same_pixels["kind"] = "grayscale"
    same_pixels["coordinate_contract"]["output_kind"] = "grayscale"
    payload["assets"].append(same_pixels)
    payload["primary_output_kind"] = "grayscale"
    assert prepare_cv_result_import(
        payload, dataset_id="dataset:shared-output"
    ).png_bytes


def test_segment_export_uses_the_same_immutable_source_owner(saved_view):
    from screen_selector.cv.results.segment_saver import (
        _persist_segment_bundle_for_panel,
    )
    from screen_selector.cv.image_artifacts.qt import load_qimage

    from screen_selector.cv.results.segment_receipt import SegmentTarget
    element, panel, metadata, _ = saved_view
    target = SegmentTarget(panel.current_selection_context_token(), 0, element.uuid_val,
                           str(Path(panel.mw.screenshot_manager.session_data_path) / "cv_artifacts"))
    source = load_qimage(metadata["source_image_path"])
    segment = source.copy()
    first = _persist_segment_bundle_for_panel(
        panel, target=target,
        image=segment,
        annotation_text="Segment",
        series_kind="cv_seg_bbox",
        primary_output_kind="cutout",
        source_image=source,
        metrics={},
    )
    second = _persist_segment_bundle_for_panel(
        panel, target=target,
        image=segment,
        annotation_text="Segment",
        series_kind="cv_seg_bbox",
        primary_output_kind="cutout",
        source_image=source,
        metrics={},
    )
    assert first and second
    assert first["source_image_ref"] == second["source_image_ref"]
    assert first["primary_output_path"] == second["primary_output_path"]


@pytest.mark.parametrize("reference_source", ["live", "snapshot", "invalid"])
def test_cv_purge_keeps_image_used_by_an_ordinary_series(
    saved_view, tmp_path, reference_source
):
    _, _, metadata, expected = saved_view
    root = Path(metadata["artifact_root"])
    store = ArtifactStore(root)
    ref = metadata["primary_output_artifact_ref"]
    selection = SourceSelection(
        selection_id="s1", source_kind="element_view", element_id="e1"
    )
    run = CvRunRecord(
        run_id="r1",
        selection_id="s1",
        run_kind="single_method",
        outputs=CvRunOutputs(
            assets=[ArtifactEnvelope(kind="cutout", artifact_ref=ref)],
            primary_output_kind="cutout",
        ),
    )
    manifest = ResultManifest(selections=[selection], cv_runs=[run])
    store.write_manifest(
        "result_manifest", manifest.to_dict(), expected_current_digest=None
    )
    ordinary = ScreenElement(0, 0, 30, 30, id="ordinary", name="Retained")
    ordinary.image_series = [
        ImageAnnotationEntry(image_path=metadata["primary_output_path"])
    ]
    manager = DataManager(_DummyCanvasController({ordinary.id: ordinary}))
    manager.current_project_dir = str(tmp_path)
    manager.current_artifact_root_rel = root.relative_to(tmp_path).as_posix()
    manager.current_manifest_index = ManifestIndex(
        manifest, {selection.selection_id: selection}, {run.run_id: run}
    )
    if reference_source == "snapshot":
        ordinary.image_series = []
        manager.current_project_payload_snapshot = {
            "gui_elements": [
                {
                    "id": ordinary.id,
                    "image_series": [
                        {"image_path": f"{manager.current_artifact_root_rel}/{ref}"}
                    ],
                }
            ]
        }
    elif reference_source == "invalid":
        ordinary.image_series[0].image_path = "image_objects/../unsafe.png"
    report = manager.purge_element_cv_resources("e1")
    if reference_source == "invalid":
        assert not report.success
        assert manager.current_manifest_index.runs_by_id
        np.testing.assert_array_equal(
            ImageArtifactReader().rgba(metadata["primary_output_path"]), expected
        )
        return
    assert report.success
    assert not manager.current_manifest_index.runs_by_id
    np.testing.assert_array_equal(
        ImageArtifactReader().rgba(metadata["primary_output_path"]), expected
    )
