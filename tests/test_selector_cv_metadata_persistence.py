import json
from pathlib import Path
from types import SimpleNamespace

import cv2
import numpy as np
import pytest
from PySide6.QtGui import QColor, QImage

from screen_selector.cv.methods.core.output_modes import OUTPUT_SELECTION_METADATA_KEY
from screen_selector.cv.methods.core.types import CVFrame
from screen_selector.shared.selection_context import SelectionContextToken
from screen_selector.selector.domain.models import ImageAnnotationEntry, ScreenElement
from screen_selector.selector.domain.geometry import GeometryV1
from screen_selector.selector.domain.image_source import CanvasImageSource
from screen_selector.cv.result_store.contracts import (
    ArtifactEnvelope,
    CvRunOutputs,
    CvRunRecord,
    ResultManifest,
    SourceSelection,
)
from screen_selector.cv.result_store.execution_recipe import (
    CVExecutionLineage,
    CVExecutionRecipeGraph,
    CVExecutionRecipeInput,
    CVExecutionRecipeNode,
    CVExecutionRecipeNodeKind,
    CVExecutionRecipeStep,
    CVRecipeInputSource,
)
from screen_selector.selector.persistence.artifact_index_validator import (
    ArtifactIndexValidator,
)
from screen_selector.selector.persistence.artifact_refs import build_run_artifact_layout
from project_core.storage import ArtifactStore
from screen_selector.selector.persistence.data_manager import DataManager
from screen_selector.selector.persistence.project_cv_store import (
    ManifestIndex,
    build_cv_entry_projection_from_manifest_run,
    build_cv_metadata_from_manifest_run,
)
from screen_selector.selector.ui.info_panel.series_cards import build_image_series_cards
from screen_selector.selector.application.image_series_annotation_targets import (
    ensure_image_series_annotation_target_id,
    refresh_image_series_annotation_state,
)

# Real decodable 1x1 RGBA fixture; load preparation validates its pixels.
TEST_PNG_BYTES = bytes.fromhex(
    "89504e470d0a1a0a0000000d49484452000000010000000108060000001f15c4890000000b49444154081d630082ff00010401003cb7c6d10000000049454e44ae426082"
)


def _cv_output_asset(
    kind: str,
    artifact_ref: str,
    path: str,
    *,
    role: str = "standard_output",
    mime: str = "image/png",
    metadata: dict | None = None,
) -> dict:
    payload = {
        "kind": kind,
        "role": role,
        "artifact_ref": artifact_ref,
        "ref": artifact_ref,
        "path": path,
        "mime": mime,
    }
    if metadata:
        payload["metadata"] = dict(metadata)
    return payload


def _cv_asset_by_kind(metadata: dict, kind: str) -> dict:
    for asset in list(metadata.get("assets") or []):
        if isinstance(asset, dict) and str(asset.get("kind") or "") == kind:
            return asset
    raise AssertionError(f"Missing CV output asset kind: {kind}")


def _cv_standard_asset_kinds(metadata: dict) -> list[str]:
    return [
        str(asset.get("kind") or "")
        for asset in list(metadata.get("assets") or [])
        if isinstance(asset, dict)
        and str(asset.get("role") or "").strip() == "standard_output"
    ]


class _DummyPixmap:
    def isNull(self):
        return True


class _DummyCanvasView:
    def __init__(self):
        self.base_pixmap = _DummyPixmap()

    def screen(self):
        return None


class _DummySettingsManager:
    def get_setting(self, _key, default=None):
        return default


class _DummyMainWindowLogic:
    def __init__(self):
        self.settings_manager = _DummySettingsManager()




def _empty_canvas_object_state() -> dict:
    return {
        "hidden_ids": {
            "element": [],
            "feature": [],
            "edge": [],
        },
        "locked_objects": [],
    }


def _default_canvas_layer_state() -> dict:
    return {
        "layers": [
            {"id": layer_id, "visible": True, "opacity": 1.0}
            for layer_id in (
                "base",
                "cv",
                "annotations",
                "features",
                "agent",
                "measurements",
            )
        ]
    }


from screen_selector.selector.domain.graph import GraphManager
from tests.selector_project_load_support import ProjectLoadTestHost


class _DummyCanvasController(ProjectLoadTestHost):
    def __init__(self, elements_map=None):
        self.graph_manager = GraphManager()
        self.canvas_view = _DummyCanvasView()
        self.main_window_logic = _DummyMainWindowLogic()
        self.elements_map = dict(elements_map or {})
        self.initialize_project_load_host()

    def clear_all_data(self):
        self.graph_manager.clear_all_data()
        self.elements_map = {}

    def set_base_image(self, _pixmap):
        return None

    def project_canvas_object_state(self) -> dict:
        return _empty_canvas_object_state()

    def restore_project_canvas_object_state(self, payload) -> None:
        assert payload == _empty_canvas_object_state()

    def project_canvas_layer_state(self) -> dict:
        return _default_canvas_layer_state()

    def restore_project_canvas_layer_state(self, payload) -> None:
        assert payload == _default_canvas_layer_state()


class _DummyModeBox:
    def __init__(self, mode):
        self._mode = mode

    def currentData(self, *_args, **_kwargs):
        return self._mode

    def currentText(self):
        return self._mode


def _canonical_source_element(**kwargs) -> ScreenElement:
    """Create an element exactly as Canvas does after it binds a source image."""
    element = ScreenElement(**kwargs)
    element.geometry_v1 = GeometryV1.rect(
        element.geometry_v1.bounds,
        source_size=(128, 128),
        source_revision="sha256:" + "a" * 64,
        geometry_revision=element.geometry_revision,
    )
    return element


class _DummyMethodParamsEditor:
    def __init__(self, params):
        self._params = dict(params)
        self.last_mode = None

    def set_mode(self, mode):
        self.last_mode = mode

    def get_params(self):
        return dict(self._params)


class _DummySaverPanel:
    def __init__(self, mode, params):
        self._allow_legacy_cv_recipe_adapter = True
        # The production UI keeps its workspace mode and selected method in
        # separate controls.  Supplying a method as a workspace mode creates
        # an impossible UI state and correctly resolves as invalid.
        self.mode_box = _DummyModeBox("single_method")
        self.single_method_box = _DummyModeBox(mode)
        self.method_params_editor = _DummyMethodParamsEditor(params)
        self.last_metrics = {}
        self._selection_context_status = "current"
        self.current_selection_context_token = lambda: SelectionContextToken(
            project_ref="test-project",
        )
        self._mw = None
        self._last_roi_input_token = {}
        self._last_roi_shape_mask = None

    @property
    def mw(self):
        return self._mw

    @mw.setter
    def mw(self, value):
        roi = getattr(self, "last_roi", None)
        if isinstance(roi, np.ndarray) and roi.size:
            height, width = roi.shape[:2]
            source_image = QImage(width, height, QImage.Format.Format_RGBA8888)
            source_image.fill(QColor(20, 90, 150))
            canvas = getattr(value, "canvas_controller", None)
            if canvas is None:
                canvas = SimpleNamespace(
                    selection_subject=SimpleNamespace(id="1"),
                )
                value.canvas_controller = canvas
            canvas.image_source = CanvasImageSource.from_qimage(
                source_image,
                source_ref="test:canonical-source",
            )
            self._last_roi_input_token = {
                "canonical_source_ref": "test:canonical-source",
                "geometry": [width, height],
                "roi_window_px": {"x": 0, "y": 0, "w": width, "h": height},
                "selection_context": self.current_selection_context_token().to_dict(),
            }
        self._mw = value


def _build_sample_pipeline_cv_metadata() -> dict:
    return {
        "schema_version": 1,
        "series_kind": "cv_mask",
        "mode": "Pipeline",
        "selected_output_modes": ["binary", "cutout"],
        "annotation_full": "cv_mask; mode=Pipeline; runtime=advanced_method_flow; params={...}",
        "annotation_summary": "cv_mask; mode=Pipeline; runtime=advanced_method_flow; params=external",
        "config_text_length": 256,
        "applied_config": {
            "linear_pipeline": {
                "version": 2,
                "steps": [
                    {
                        "id": "step-1",
                        "type": "canny",
                        "enabled": True,
                        "params": {"threshold1": 50, "threshold2": 150, "blur": 3},
                    }
                ],
            },
            "advanced_runtime_selected": True,
            "advanced_method_flow": {
                "version": 1,
                "nodes": [
                    {
                        "id": "node-1",
                        "node_type": "canny",
                        "title": "Canny",
                        "role": "method",
                        "enabled": True,
                        "params": {"threshold1": 50, "threshold2": 150, "blur": 3},
                        "inputs": [],
                        "outputs": [],
                        "position": [0.0, 0.0],
                        "metadata": {},
                    }
                ],
                "edges": [],
                "metadata": {},
            },
            "runtime": "advanced_method_flow",
        },
        "runtime": "advanced_method_flow",
        "config_snapshot": {
            "schema_version": 1,
            "run_kind": "advanced_method_flow",
            "method_key": "Pipeline",
            "runtime": "advanced_method_flow",
            "linear_pipeline_spec": {
                "version": 2,
                "steps": [
                    {
                        "id": "step-1",
                        "type": "canny",
                        "params": {"threshold1": 50, "threshold2": 150, "blur": 3},
                    }
                ],
            },
            "advanced_method_flow_spec": {
                "version": 1,
                "nodes": [{"id": "node-1", "node_type": "canny"}],
                "edges": [],
            },
            "canonical_params": {
                "version": 2,
                "steps": [
                    {
                        "id": "step-1",
                        "type": "canny",
                        "params": {"threshold1": 50, "threshold2": 150, "blur": 3},
                    }
                ],
            },
        },
        "metrics": {"runtime": "advanced_method_flow", "contours_count": 1},
    }


def _build_runtime_cv_bundle(bundle_root: Path) -> dict:
    metadata = _build_sample_pipeline_cv_metadata()
    layout = build_run_artifact_layout(
        selection_id="sel_1",
        source_kind="element_region",
        element_id="1",
        run_id="run_pipeline",
        run_kind="advanced_method_flow",
        method_key="Pipeline",
        runtime="advanced_method_flow",
    )
    store = ArtifactStore(bundle_root)
    lineage = CVExecutionLineage("source:runtime-bundle", 1, 1)
    recipe = CVExecutionRecipeGraph(
        recipe_id="run_pipeline_recipe",
        cv_mode="Pipeline",
        lineage=lineage,
        inputs=(
            CVExecutionRecipeInput(
                "input",
                CVRecipeInputSource.CANONICAL_SOURCE,
                "image",
                "source:runtime-bundle",
                1,
                1,
                pixel_format="uint8x3",
                color_space="bgr",
                shape=(10, 10, 3),
                dtype="uint8",
                coordinate_space="source_image_px",
                mapping_ref="identity",
            ),
        ),
        nodes=(
            CVExecutionRecipeNode(
                "source", CVExecutionRecipeNodeKind.SOURCE, ("input",)
            ),
            CVExecutionRecipeNode(
                "main",
                CVExecutionRecipeNodeKind.MAIN_ROI_PIPELINE,
                ("source",),
                (
                    CVExecutionRecipeStep(
                        "step-1",
                        "canny",
                        {"threshold1": 50, "threshold2": 150, "blur": 3},
                        settings_scope="declared_none",
                    ),
                ),
                output_kind="mask",
            ),
        ),
    )
    metadata["config_snapshot"].update(
        {
            "schema_version": 2,
            "execution_recipe_graph": recipe.to_dict(),
            "execution_recipe_hash": recipe.recipe_hash,
            "reproducibility_status": "reproducible",
        }
    )
    store.write_bytes(
        layout.source_image_ref,
        TEST_PNG_BYTES,
        media_type="image/png",
        file_ext="png",
        producer="test",
    )
    store.write_json(
        layout.config_snapshot_ref,
        metadata["config_snapshot"],
        producer="test",
    )
    store.write_json(
        layout.execution_recipe_ref,
        recipe.to_dict(),
        producer="test",
    )
    store.write_json(
        layout.metrics_ref,
        metadata["metrics"],
        producer="test",
    )
    for ref in (layout.mask_ref, layout.grayscale_ref, layout.cutout_ref):
        store.write_bytes(
            ref,
            TEST_PNG_BYTES,
            media_type="image/png",
            file_ext="png",
            producer="test",
        )
    structured_ref = layout.extra_output_ref("runtime_trace", file_ext="json")
    store.write_json(
        structured_ref,
        {
            "json_role": "cv_structured_result",
            "schema_version": 1,
            "kind": "runtime_trace",
            "payload": [{"id": "node-1", "type": "canny"}],
        },
        producer="test",
    )
    returned_ref = layout.extra_output_ref("returned_data", file_ext="json")
    store.write_json(
        returned_ref,
        {
            "json_role": "cv_structured_result",
            "schema_version": 1,
            "kind": "returned_data",
            "payload": {
                "detections": [{"id": "det-1"}],
                "elements": [],
                "text": "canonical text",
                "canonical_payload_keys": [
                    "detections",
                    "elements",
                    "text",
                ],
            },
        },
        producer="test",
    )
    metadata.update(
        {
            "run_id": "run_pipeline",
            "selection_id": "sel_1",
            "run_kind": "advanced_method_flow",
            "method_key": "Pipeline",
            "artifact_root": str(bundle_root),
            "source_kind": "element_region",
            "region_id": "region:alpha",
            "config_snapshot_ref": layout.config_snapshot_ref,
            "config_snapshot_path": str(store.resolve_ref(layout.config_snapshot_ref)),
            "execution_recipe_ref": layout.execution_recipe_ref,
            "execution_recipe_path": str(
                store.resolve_ref(layout.execution_recipe_ref)
            ),
            "execution_recipe": recipe.to_dict(),
            "execution_recipe_hash": recipe.recipe_hash,
            "reproducibility_status": "reproducible",
            "metrics_ref": layout.metrics_ref,
            "metrics_path": str(store.resolve_ref(layout.metrics_ref)),
            "source_image_ref": layout.source_image_ref,
            "source_image_path": str(store.resolve_ref(layout.source_image_ref)),
            "assets": [
                _cv_output_asset(
                    "mask",
                    layout.mask_ref,
                    str(store.resolve_ref(layout.mask_ref)),
                ),
                _cv_output_asset(
                    "grayscale",
                    layout.grayscale_ref,
                    str(store.resolve_ref(layout.grayscale_ref)),
                ),
                _cv_output_asset(
                    "cutout",
                    layout.cutout_ref,
                    str(store.resolve_ref(layout.cutout_ref)),
                ),
                _cv_output_asset(
                    "runtime_trace",
                    structured_ref,
                    str(store.resolve_ref(structured_ref)),
                    role="structured_result",
                    mime="application/json",
                    metadata={"size_chars": 34},
                ),
                _cv_output_asset(
                    "returned_data",
                    returned_ref,
                    str(store.resolve_ref(returned_ref)),
                    role="structured_result",
                    mime="application/json",
                    metadata={"size_chars": 96},
                ),
            ],
            "structured_results": [
                {
                    "kind": "runtime_trace",
                    "role": "structured_result",
                    "storage": "artifact",
                    "ref": structured_ref,
                    "artifact_ref": structured_ref,
                    "mime": "application/json",
                    "size_chars": 34,
                },
                {
                    "kind": "returned_data",
                    "role": "structured_result",
                    "storage": "artifact",
                    "ref": returned_ref,
                    "artifact_ref": returned_ref,
                    "mime": "application/json",
                    "size_chars": 96,
                },
            ],
            "write_report": {
                "status": "ok",
                "artifacts_written": [
                    {"kind": "runtime_trace", "ref": structured_ref},
                    {"kind": "returned_data", "ref": returned_ref},
                ],
                "warnings": [],
                "errors": [],
            },
            "primary_output_kind": "cutout",
            "primary_output_artifact_ref": layout.cutout_ref,
            "primary_output_path": str(store.resolve_ref(layout.cutout_ref)),
            "annotation_summary": metadata["annotation_summary"],
            "annotation_full": metadata["annotation_full"],
        }
    )
    return metadata


def _build_runtime_custom_output_bundle(bundle_root: Path) -> dict:
    layout = build_run_artifact_layout(
        selection_id="seg_sel_1",
        source_kind="element_view",
        element_id="1",
        run_id="run_seg_fill",
        run_kind="segmentation_export",
        method_key="Seg-YOLO",
        runtime="",
    )
    store = ArtifactStore(bundle_root)
    store.write_bytes(
        layout.source_image_ref,
        TEST_PNG_BYTES,
        media_type="image/png",
        file_ext="png",
        producer="test",
    )
    store.write_json(
        layout.config_snapshot_ref,
        {
            "schema_version": 1,
            "run_kind": "segmentation_export",
            "method_key": "Seg-YOLO",
            "single_method_params": {"output_mode": "fill_color"},
            "canonical_params": {"output_mode": "fill_color"},
        },
        producer="test",
    )
    store.write_json(
        layout.metrics_ref,
        {"segment_mode_key": "fill_color", "segment_idx": 0},
        producer="test",
    )
    fill_ref = layout.extra_output_ref("fill_color", file_ext="png")
    store.write_bytes(
        fill_ref,
        TEST_PNG_BYTES,
        media_type="image/png",
        file_ext="png",
        producer="test",
    )
    return {
        "schema_version": 1,
        "series_kind": "cv_segs_fill",
        "mode": "Seg-YOLO",
        "annotation_summary": "cv_segs_fill",
        "annotation_full": "cv_segs_fill",
        "config_snapshot": {
            "schema_version": 1,
            "run_kind": "segmentation_export",
            "method_key": "Seg-YOLO",
            "single_method_params": {"output_mode": "fill_color"},
            "canonical_params": {"output_mode": "fill_color"},
        },
        "metrics": {"segment_mode_key": "fill_color", "segment_idx": 0},
        "run_id": "run_seg_fill",
        "selection_id": "seg_sel_1",
        "run_kind": "segmentation_export",
        "method_key": "Seg-YOLO",
        "artifact_root": str(bundle_root),
        "source_kind": "element_view",
        "config_snapshot_ref": layout.config_snapshot_ref,
        "config_snapshot_path": str(store.resolve_ref(layout.config_snapshot_ref)),
        "metrics_ref": layout.metrics_ref,
        "metrics_path": str(store.resolve_ref(layout.metrics_ref)),
        "source_image_ref": layout.source_image_ref,
        "source_image_path": str(store.resolve_ref(layout.source_image_ref)),
        "assets": [
            _cv_output_asset(
                "fill_color",
                fill_ref,
                str(store.resolve_ref(fill_ref)),
                role="extra_output",
                metadata={"series_kind": "cv_segs_fill"},
            )
        ],
        "primary_output_kind": "fill_color",
        "primary_output_artifact_ref": fill_ref,
        "primary_output_path": str(store.resolve_ref(fill_ref)),
    }


def test_data_manager_writes_manifest_artifacts_and_loads_cv_bundle(tmp_path):

    bundle_root = tmp_path / "session_data" / "cv_artifacts"
    cv_metadata = _build_runtime_cv_bundle(bundle_root)
    cutout_asset = _cv_asset_by_kind(cv_metadata, "cutout")

    entry = ImageAnnotationEntry(
        image_path=str(Path(cutout_asset["path"])),
        annotation="cv_mask; mode=Pipeline; runtime=advanced_method_flow; params=external",
        region_id="region:alpha",
        cv_metadata=cv_metadata,
        cv_run_id=str(cv_metadata["run_id"]),
        artifact_ref=str(cv_metadata["primary_output_artifact_ref"]),
        output_kind="cutout",
    )
    element = _canonical_source_element(
        x1=0,
        y1=0,
        x2=10,
        y2=10,
        id="1",
        name="Element",
        image_series=[entry],
        properties={},
    )

    project_path = tmp_path / "autosave_session.json"
    save_controller = _DummyCanvasController({"1": element})
    save_manager = DataManager(save_controller)

    assert save_manager.save_annotations(str(project_path), project_name="Test Project")

    saved_project = json.loads(project_path.read_text(encoding="utf-8"))
    saved_series = saved_project["gui_elements"][0]["image_series"]
    assert len(saved_series) == 1
    assert saved_series[0]["cv_run_id"] == "run_pipeline"
    assert saved_series[0]["output_kind"] == "cutout"
    assert saved_series[0]["region_id"] == "region:alpha"
    assert "artifact_ref" not in saved_series[0]
    assert "assets" not in saved_series[0]
    assert "cv_metadata" not in saved_series[0]
    assert "image_path" not in saved_series[0]
    assert saved_project["artifact_root"] == "autosave_session_artifacts"
    assert saved_project["cv_result_manifest_path"].startswith(
        "autosave_session_artifacts/manifests/result_manifest.json"
    )
    assert saved_project["regions"]["region:alpha"]["cv_run_id"] == "run_pipeline"
    assert saved_project["regions"]["region:alpha"]["output_kind"] == "cutout"
    validation_report = saved_project["metadata"]["artifact_validation_report"]
    assert validation_report["status"] == "ok"
    assert validation_report["missing_artifacts_count"] == 0
    assert validation_report["hash_mismatches_count"] == 0
    assert validation_report["artifacts_checked"] >= 8
    assert validation_report["hashes_checked"] >= 1

    manifest_path = tmp_path / saved_project["cv_result_manifest_path"]
    assert manifest_path.exists()
    saved_manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    assert saved_manifest["cv_runs"][0]["run_id"] == "run_pipeline"
    recipe_ref = saved_manifest["cv_runs"][0]["execution_recipe_ref"]
    assert recipe_ref.endswith("/execution_recipe.json")
    saved_recipe = json.loads(
        (tmp_path / saved_project["artifact_root"] / recipe_ref).read_text(
            encoding="utf-8"
        )
    )
    assert saved_recipe["recipe_hash"] == cv_metadata["execution_recipe_hash"]
    outputs = saved_manifest["cv_runs"][0]["outputs"]
    assert "standard" not in outputs
    assert "extra" not in outputs
    output_assets = {entry["kind"]: entry for entry in outputs["assets"]}
    assert output_assets["cutout"]["artifact_ref"].endswith("/outputs/cutout.png")
    assert any(
        entry["kind"] == "runtime_trace" and entry["role"] == "structured_result"
        for entry in outputs["assets"]
    )
    assert (
        saved_manifest["cv_runs"][0]["metadata"]["structured_results"][0]["kind"]
        == "runtime_trace"
    )
    write_report = saved_manifest["cv_runs"][0]["metadata"]["write_report"]
    assert write_report["status"] == "ok"
    assert (
        saved_manifest["cv_runs"][0]["metadata"]["source_write_report"]["status"]
        == "ok"
    )
    assert {entry["kind"] for entry in write_report["artifacts_written"]} >= {
        "config_snapshot",
        "execution_recipe",
        "metrics",
        "runtime_trace",
    }
    structured_ref = saved_manifest["cv_runs"][0]["metadata"]["structured_results"][0][
        "ref"
    ]
    assert (tmp_path / saved_project["artifact_root"] / structured_ref).exists()
    assert not (tmp_path / "autosave_session_cv_metadata").exists()

    load_controller = _DummyCanvasController()
    load_manager = DataManager(load_controller)

    load_result = load_manager.load_annotations(str(project_path))
    elements_loaded = load_result.elements_loaded
    edges_loaded = load_result.edges_loaded

    assert elements_loaded is True, load_result.report
    assert edges_loaded is False
    assert load_manager.graph_manager.elements

    loaded_entry = next(iter(load_manager.graph_manager.elements.values())).image_series[0]
    assert loaded_entry.cv_run_id == "run_pipeline"
    assert loaded_entry.cv_metadata_path.startswith(
        "autosave_session_artifacts/selections/"
    )
    assert loaded_entry.cv_metadata["runtime"] == "advanced_method_flow"
    assert (
        loaded_entry.cv_metadata["execution_recipe_hash"] == saved_recipe["recipe_hash"]
    )
    assert loaded_entry.cv_metadata["execution_recipe"] == saved_recipe
    assert loaded_entry.cv_metadata["primary_output_kind"] == "cutout"
    assert loaded_entry.cv_metadata["selected_output_modes"] == ["binary", "cutout"]
    assert {entry["kind"] for entry in loaded_entry.cv_metadata["assets"]} >= {
        "mask",
        "grayscale",
        "cutout",
    }
    assert (
        loaded_entry.cv_metadata["config_snapshot"]["advanced_method_flow_spec"][
            "nodes"
        ][0]["node_type"]
        == "canny"
    )
    assert loaded_entry.cv_metadata["structured_results"][0]["kind"] == "runtime_trace"
    assert loaded_entry.cv_metadata["returned_data"]["text"] == "canonical text"
    assert loaded_entry.cv_metadata["result_payloads"] == {
        "detections": [{"id": "det-1"}],
        "elements": [],
        "text": "canonical text",
    }
    assert loaded_entry.cv_metadata["write_report"]["status"] == "ok"
    assert loaded_entry.cv_metadata["source_write_report"]["status"] == "ok"
    assert loaded_entry.assets
    assert any(asset["kind"] == "cutout" for asset in loaded_entry.assets)
    assert any(
        entry["kind"] == "runtime_trace" and entry["role"] == "structured_result"
        for entry in loaded_entry.cv_metadata["assets"]
    )


def test_save_drops_unavailable_cv_paths_without_dangling_package_refs(
    tmp_path,
    monkeypatch,
):
    from screen_selector.cv.segmentation import models as segmentation_models

    monkeypatch.setattr(
        segmentation_models,
        "register_region_from_image_file_with_id",
        lambda *args, **kwargs: None,
    )

    bundle_root = tmp_path / "session_data" / "cv_artifacts"
    cv_metadata = _build_runtime_cv_bundle(bundle_root)
    entry = ImageAnnotationEntry(
        image_path=str(cv_metadata["primary_output_path"]),
        annotation="cv_result; mode=Edges; params=external",
        region_id="region:missing",
        cv_metadata=cv_metadata,
        cv_run_id=str(cv_metadata["run_id"]),
        artifact_ref=str(cv_metadata["primary_output_artifact_ref"]),
        output_kind="cutout",
    )
    element = _canonical_source_element(
        x1=20,
        y1=30,
        x2=80,
        y2=90,
        id="moved",
        name="Moved element",
        image_series=[entry],
        properties={"geometry_revision": 2},
    )
    for asset in cv_metadata["assets"]:
        if asset.get("role") == "standard_output":
            Path(asset["path"]).unlink()

    project_path = tmp_path / "missing_cv_project.json"
    manager = DataManager(_DummyCanvasController({"moved": element}))
    assert manager.save_annotations(str(project_path), project_name="Missing CV")

    project = json.loads(project_path.read_text(encoding="utf-8"))
    saved_element = project["gui_elements"][0]
    assert saved_element["geometry"]["bbox"] == {
        "x": 20,
        "y": 30,
        "w": 60,
        "h": 60,
    }
    assert saved_element["geometry"]["geometry_revision"] == 2
    saved_entry = saved_element["image_series"][0]
    assert "image_path" not in saved_entry
    assert "output_kind" not in saved_entry

    region = project["regions"]["region:missing"]
    assert "image_path" not in region
    assert "output_kind" not in region

    manifest = json.loads(
        (tmp_path / project["cv_result_manifest_path"]).read_text(encoding="utf-8")
    )
    run = manifest["cv_runs"][0]
    outputs = run["outputs"]
    assert "primary_output_kind" not in outputs
    assert {item["kind"] for item in outputs["assets"]} == {
        "runtime_trace",
        "returned_data",
    }
    assert {item["kind"] for item in run["metadata"]["structured_results"]} == {
        "runtime_trace",
        "returned_data",
    }

    validation = project["metadata"]["artifact_validation_report"]
    assert validation["missing_artifacts_count"] == 0
    assert validation["absolute_paths_count"] == 0
    assert validation["consistency_errors_count"] == 0
    domain_report = project["metadata"]["domain_write_report"]
    warning_messages = {
        str(item.get("message") or "") for item in domain_report["warnings"]
    }
    assert "artifact_source_missing" in warning_messages
    assert "primary_output_missing" in warning_messages


def test_cv_manifest_metadata_uses_assets_without_standard_aliases(tmp_path):
    selection = SourceSelection(
        selection_id="sel_assets",
        source_kind="element_view",
        element_id="1",
    )
    run = CvRunRecord(
        run_id="run_assets",
        selection_id="sel_assets",
        run_kind="segmentation",
        outputs=CvRunOutputs(
            assets=[
                ArtifactEnvelope(
                    kind="mask",
                    role="standard_output",
                    artifact_ref="cv/run_assets/outputs/mask.png",
                ),
                ArtifactEnvelope(
                    kind="cutout",
                    role="standard_output",
                    artifact_ref="cv/run_assets/outputs/cutout.png",
                ),
            ],
            primary_output_kind="cutout",
        ),
        metadata={"annotation_summary": "assets-only run"},
    )
    manifest = ResultManifest(selections=[selection], cv_runs=[run])
    manifest_index = ManifestIndex(
        manifest=manifest,
        selections_by_id={"sel_assets": selection},
        runs_by_id={"run_assets": run},
    )

    metadata = build_cv_metadata_from_manifest_run(
        project_dir=str(tmp_path),
        artifact_root_rel="asset_project_artifacts",
        manifest_index=manifest_index,
        run_id="run_assets",
    )
    entry = build_cv_entry_projection_from_manifest_run(
        project_dir=str(tmp_path),
        artifact_root_rel="asset_project_artifacts",
        manifest_index=manifest_index,
        run_id="run_assets",
    )

    assert metadata["primary_output_kind"] == "cutout"
    assert metadata["primary_output_artifact_ref"] == _cv_asset_by_kind(metadata, "cutout")["artifact_ref"]
    assert "standard_outputs" not in metadata
    assert _cv_asset_by_kind(metadata, "mask")["artifact_ref"].endswith(
        "/outputs/mask.png"
    )
    assert _cv_asset_by_kind(metadata, "cutout")["artifact_ref"].endswith(
        "/outputs/cutout.png"
    )
    assert entry is not None
    assert entry.artifact_ref.endswith("/outputs/cutout.png")
    assert entry.image_path.replace("\\", "/").endswith(
        "asset_project_artifacts/cv/run_assets/outputs/cutout.png"
    )
    assert len(entry.assets) == 2

    cards = build_image_series_cards([entry], resolve_path=lambda value: value)
    assert cards[0]["entry_ref"]["artifact_ref"].endswith("/outputs/cutout.png")
    assert cards[0]["outputs"][0]["artifact_ref"].endswith("/outputs/mask.png")


@pytest.mark.parametrize("canonical_keys", [["detections"], "detections"])
def test_cv_manifest_reader_rejects_invalid_canonical_result_payload_keys(
    tmp_path,
    canonical_keys,
):
    selection = SourceSelection(
        selection_id="sel-returned",
        source_kind="element_view",
    )
    run = CvRunRecord(
        run_id="run-returned",
        selection_id=selection.selection_id,
        run_kind="linear_pipeline",
        metadata={
            "structured_results": [
                {
                    "kind": "returned_data",
                    "storage": "inline",
                    "value": {
                        "canonical_payload_keys": canonical_keys,
                    },
                }
            ]
        },
    )
    manifest = ResultManifest(selections=[selection], cv_runs=[run])

    with pytest.raises(ValueError, match="canonical payload keys"):
        build_cv_metadata_from_manifest_run(
            project_dir=str(tmp_path),
            artifact_root_rel="asset_project_artifacts",
            manifest_index=ManifestIndex(
                manifest=manifest,
                selections_by_id={selection.selection_id: selection},
                runs_by_id={run.run_id: run},
            ),
            run_id=run.run_id,
        )


def test_artifact_validation_checks_result_manifest_asset_hashes(
    tmp_path,
    monkeypatch,
):
    from screen_selector.cv.segmentation import models as segmentation_models

    monkeypatch.setattr(
        segmentation_models,
        "register_region_from_image_file_with_id",
        lambda *args, **kwargs: None,
    )

    bundle_root = tmp_path / "session_data" / "cv_artifacts"
    cv_metadata = _build_runtime_cv_bundle(bundle_root)
    cutout_asset = _cv_asset_by_kind(cv_metadata, "cutout")
    entry = ImageAnnotationEntry(
        image_path=str(Path(cutout_asset["path"])),
        annotation="cv_mask",
        region_id="region:alpha",
        cv_metadata=cv_metadata,
        cv_run_id=str(cv_metadata["run_id"]),
        artifact_ref=str(cv_metadata["primary_output_artifact_ref"]),
        output_kind="cutout",
    )
    element = _canonical_source_element(
        x1=0,
        y1=0,
        x2=10,
        y2=10,
        id="1",
        name="Element",
        image_series=[entry],
        properties={},
    )

    project_path = tmp_path / "manifest_hash_project.json"
    save_manager = DataManager(_DummyCanvasController({"1": element}))
    assert save_manager.save_annotations(str(project_path), project_name="Hash Project")

    saved_project = json.loads(project_path.read_text(encoding="utf-8"))
    saved_manifest = json.loads(
        (tmp_path / saved_project["cv_result_manifest_path"]).read_text(
            encoding="utf-8"
        )
    )
    runtime_trace_asset = next(
        asset
        for asset in saved_manifest["cv_runs"][0]["outputs"]["assets"]
        if asset["kind"] == "runtime_trace"
    )
    (
        tmp_path / saved_project["artifact_root"] / runtime_trace_asset["ref"]
    ).write_bytes(b"changed structured payload")

    report = ArtifactIndexValidator(
        project_dir=str(tmp_path),
        artifact_dir_name=saved_project["artifact_root"],
        artifact_store=ArtifactStore(tmp_path / saved_project["artifact_root"]),
    ).validate_project_payload(saved_project)

    assert report["status"] == "partial"
    assert report["missing_artifacts_count"] == 0
    assert report["hash_mismatches_count"] == 1
    assert report["hash_mismatches"][0]["ref"] == runtime_trace_asset["ref"]
    assert report["hash_mismatches"][0]["owner"].startswith(
        "result_manifest.cv_runs[run_pipeline]"
    )


def test_artifact_validation_reports_result_manifest_absolute_asset_paths(tmp_path):
    artifact_root = "manifest_absolute_artifacts"
    artifact_store = ArtifactStore(tmp_path / artifact_root)
    artifact_store.write_bytes(
        "outputs/mask.png",
        TEST_PNG_BYTES,
        media_type="image/png",
        file_ext="png",
        producer="test",
    )
    manifest_dir = tmp_path / artifact_root / "manifests"
    manifest_dir.mkdir(parents=True, exist_ok=True)
    manifest_path = manifest_dir / "result_manifest.json"
    manifest_payload = {
        "json_role": "cv_result_manifest",
        "schema_version_semver": "0.1.0",
        "schema_version": 1,
        "producer": "test",
        "selections": [
            {
                "selection_id": "sel_abs",
                "source_kind": "region",
            }
        ],
        "cv_runs": [
            {
                "run_id": "run_abs",
                "selection_id": "sel_abs",
                "run_kind": "single_method",
                "outputs": {
                    "assets": [
                        {
                            "kind": "mask",
                            "ref": "outputs/mask.png",
                            "artifact_ref": "outputs/mask.png",
                            "path": str(tmp_path / "absolute-mask.png"),
                        }
                    ]
                },
            }
        ],
    }
    manifest_path.write_text(json.dumps(manifest_payload), encoding="utf-8")

    report = ArtifactIndexValidator(
        project_dir=str(tmp_path),
        artifact_dir_name=artifact_root,
        artifact_store=artifact_store,
    ).validate_project_payload(
        {
            "artifact_root": artifact_root,
            "cv_result_manifest_path": (
                f"{artifact_root}/manifests/result_manifest.json"
            ),
        }
    )

    assert report["status"] == "partial"
    assert report["missing_artifacts_count"] == 0
    assert report["absolute_paths_count"] == 1
    assert report["absolute_paths"][0]["owner"] == (
        "result_manifest.cv_runs[run_abs].outputs.assets[0].path"
    )
    assert report["schema_errors_count"] == 0


def test_artifact_validation_reports_result_manifest_schema_errors(tmp_path):
    artifact_root = "manifest_schema_artifacts"
    artifact_store = ArtifactStore(tmp_path / artifact_root)
    manifest_dir = tmp_path / artifact_root / "manifests"
    manifest_dir.mkdir(parents=True, exist_ok=True)
    manifest_path = manifest_dir / "result_manifest.json"
    manifest_payload = {
        "json_role": "cv_result_manifest",
        "schema_version_semver": "0.1.0",
        "schema_version": 1,
        "producer": "test",
        "selections": [
            {
                "selection_id": "sel_schema",
                "source_kind": "region",
            }
        ],
        "cv_runs": [
            {
                "selection_id": "sel_schema",
                "run_kind": "single_method",
            }
        ],
    }
    manifest_path.write_text(json.dumps(manifest_payload), encoding="utf-8")

    report = ArtifactIndexValidator(
        project_dir=str(tmp_path),
        artifact_dir_name=artifact_root,
        artifact_store=artifact_store,
    ).validate_project_payload(
        {
            "artifact_root": artifact_root,
            "cv_result_manifest_path": (
                f"{artifact_root}/manifests/result_manifest.json"
            ),
        }
    )

    assert report["status"] == "partial"
    assert report["missing_artifacts_count"] == 0
    assert report["schema_errors_count"] == 1
    assert report["schema_errors"][0]["owner"] == "root.cv_result_manifest_path"
    assert report["schema_errors"][0]["path"] == "cv_runs[0]"
    assert "run_id" in report["schema_errors"][0]["error"]
    assert report["consistency_errors_count"] == 0


def test_artifact_validation_reports_result_manifest_consistency_errors(tmp_path):
    artifact_root = "manifest_consistency_artifacts"
    artifact_store = ArtifactStore(tmp_path / artifact_root)
    manifest_dir = tmp_path / artifact_root / "manifests"
    manifest_dir.mkdir(parents=True, exist_ok=True)
    manifest_path = manifest_dir / "result_manifest.json"
    manifest_payload = {
        "json_role": "cv_result_manifest",
        "schema_version_semver": "0.1.0",
        "schema_version": 1,
        "producer": "test",
        "selections": [
            {
                "selection_id": "sel_a",
                "source_kind": "region",
            },
            {
                "selection_id": "sel_a",
                "source_kind": "region",
            },
        ],
        "cv_runs": [
            {
                "run_id": "run_a",
                "selection_id": "sel_missing",
                "run_kind": "single_method",
            },
            {
                "run_id": "run_a",
                "selection_id": "sel_a",
                "run_kind": "single_method",
            },
        ],
    }
    manifest_path.write_text(json.dumps(manifest_payload), encoding="utf-8")

    report = ArtifactIndexValidator(
        project_dir=str(tmp_path),
        artifact_dir_name=artifact_root,
        artifact_store=artifact_store,
    ).validate_project_payload(
        {
            "artifact_root": artifact_root,
            "cv_result_manifest_path": (
                f"{artifact_root}/manifests/result_manifest.json"
            ),
        }
    )

    assert report["status"] == "partial"
    assert report["schema_errors_count"] == 0
    assert report["consistency_errors_count"] == 3
    assert {entry["kind"] for entry in report["consistency_errors"]} == {
        "duplicate_selection_id",
        "dangling_run_selection_id",
        "duplicate_run_id",
    }


def test_data_manager_reports_missing_cv_artifacts_in_project_write_report(
    tmp_path,
    monkeypatch,
):
    from screen_selector.cv.segmentation import models as segmentation_models

    monkeypatch.setattr(
        segmentation_models,
        "register_region_from_image_file_with_id",
        lambda *args, **kwargs: None,
    )

    bundle_root = tmp_path / "session_data" / "cv_artifacts"
    cv_metadata = _build_runtime_cv_bundle(bundle_root)
    missing_ref = "selections/sel_1/runs/run_pipeline/extra/missing_debug.json"
    cv_metadata["assets"].append(
        _cv_output_asset(
            "missing_debug",
            missing_ref,
            str(bundle_root / missing_ref),
            role="structured_result",
            mime="application/json",
        )
    )
    cutout_asset = _cv_asset_by_kind(cv_metadata, "cutout")

    entry = ImageAnnotationEntry(
        image_path=str(Path(cutout_asset["path"])),
        annotation="cv_mask",
        region_id="region:alpha",
        cv_metadata=cv_metadata,
        cv_run_id=str(cv_metadata["run_id"]),
        artifact_ref=str(cv_metadata["primary_output_artifact_ref"]),
        output_kind="cutout",
    )
    element = _canonical_source_element(
        x1=0,
        y1=0,
        x2=10,
        y2=10,
        id="1",
        name="Element",
        image_series=[entry],
        properties={},
    )

    project_path = tmp_path / "missing_artifact_project.json"
    save_manager = DataManager(_DummyCanvasController({"1": element}))

    assert save_manager.save_annotations(str(project_path), project_name="Test Project")

    saved_project = json.loads(project_path.read_text(encoding="utf-8"))
    manifest_path = tmp_path / saved_project["cv_result_manifest_path"]
    saved_manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    write_report = saved_manifest["cv_runs"][0]["metadata"]["write_report"]

    assert write_report["status"] == "partial"
    assert any(
        warning["message"] == "artifact_source_missing"
        and warning["kind"] == "missing_debug"
        for warning in write_report["warnings"]
    )


def test_data_manager_writes_regular_image_series_artifacts_with_report(
    tmp_path,
):
    image_path = tmp_path / "plain.png"
    image_path.write_bytes(TEST_PNG_BYTES)
    entry = ImageAnnotationEntry(
        image_path=str(image_path),
        annotation="regular view",
        region_id="region:plain",
    )
    ensure_image_series_annotation_target_id("1", entry)
    element = _canonical_source_element(
        x1=0,
        y1=0,
        x2=10,
        y2=10,
        id="1",
        name="Element",
        image_series=[entry],
        properties={},
    )
    project_path = tmp_path / "regular_project.json"
    save_manager = DataManager(_DummyCanvasController({"1": element}))

    assert save_manager.save_annotations(str(project_path), project_name="Regular")

    saved_project = json.loads(project_path.read_text(encoding="utf-8"))
    from schemas.project_validation import canonical_project_schema_validator

    canonical_project_schema_validator("0.3.0").validate(saved_project)
    saved_entry = saved_project["gui_elements"][0]["image_series"][0]
    assert saved_entry["annotation_target_id"] == entry.annotation_target_id
    assert saved_entry["annotation"] == "regular view"
    assert saved_entry["annotation_state"] == "human"
    assert saved_entry["annotation_origin"] == "manual"
    assert saved_entry["annotation_needs_review"] is False
    assert "artifact_ref" not in saved_entry
    assert saved_entry["assets"][0]["role"] == "image_series"
    assert saved_entry["assets"][0]["ref"].endswith(".png")
    assert saved_entry["assets"][0]["sha256"]
    assert "write_report" not in saved_entry
    assert saved_project["metadata"]["domain_write_report"]["status"] == "ok"
    assert saved_project["metadata"]["artifact_validation_report"]["status"] == "ok"
    assert (
        saved_project["metadata"]["artifact_validation_report"]["hashes_checked"] >= 1
    )
    assert any(
        artifact["role"] == "image_series"
        for artifact in saved_project["metadata"]["domain_write_report"][
            "artifacts_written"
        ]
    )
    assert saved_project["regions"]["region:plain"]["kind"] == "element_view"
    assert (tmp_path / saved_entry["image_path"]).exists()

    load_manager = DataManager(_DummyCanvasController())
    load_result = load_manager.load_annotations(str(project_path))
    elements_loaded = load_result.elements_loaded
    _edges_loaded = load_result.edges_loaded

    assert elements_loaded is True, load_result.report
    loaded_entry = next(iter(load_manager.graph_manager.elements.values())).image_series[0]
    assert loaded_entry.annotation_target_id == entry.annotation_target_id
    assert loaded_entry.annotation == "regular view"
    assert loaded_entry.annotation_state == "human"
    assert loaded_entry.annotation_origin == "manual"
    assert loaded_entry.annotation_needs_review is False
    assert loaded_entry.artifact_ref == saved_entry["assets"][0]["ref"]
    assert loaded_entry.assets[0]["sha256"] == saved_entry["assets"][0]["sha256"]
    assert loaded_entry.write_report == {}


def test_data_manager_preserves_voice_completed_image_series_annotation_state(
    tmp_path,
):
    image_path = tmp_path / "voice-completed.png"
    image_path.write_bytes(TEST_PNG_BYTES)
    entry = ImageAnnotationEntry(
        image_path=str(image_path),
        annotation="0",
        region_id="region:voice-completed",
    )
    ensure_image_series_annotation_target_id("1", entry)
    refresh_image_series_annotation_state(entry)
    entry.annotation = "Button area used as source context"
    refresh_image_series_annotation_state(entry, origin="voice")
    element = _canonical_source_element(
        x1=0,
        y1=0,
        x2=10,
        y2=10,
        id="1",
        name="Element",
        image_series=[entry],
        properties={},
    )
    project_path = tmp_path / "voice_completed_project.json"
    save_manager = DataManager(_DummyCanvasController({"1": element}))

    assert save_manager.save_annotations(str(project_path), project_name="VoiceDone")

    saved_project = json.loads(project_path.read_text(encoding="utf-8"))
    saved_entry = saved_project["gui_elements"][0]["image_series"][0]
    assert saved_entry["annotation"] == "Button area used as source context"
    assert saved_entry["annotation_state"] == "human"
    assert saved_entry["annotation_origin"] == "voice"
    assert saved_entry["annotation_needs_review"] is False

    load_manager = DataManager(_DummyCanvasController())
    load_result = load_manager.load_annotations(str(project_path))
    elements_loaded = load_result.elements_loaded
    _edges_loaded = load_result.edges_loaded

    assert elements_loaded is True, load_result.report
    loaded_entry = next(iter(load_manager.graph_manager.elements.values())).image_series[0]
    assert loaded_entry.annotation == "Button area used as source context"
    assert loaded_entry.annotation_state == "human"
    assert loaded_entry.annotation_origin == "voice"
    assert loaded_entry.annotation_needs_review is False


def test_artifact_validation_checks_regular_image_series_asset_hashes(
    tmp_path,
):
    image_path = tmp_path / "plain.png"
    image_path.write_bytes(TEST_PNG_BYTES)
    entry = ImageAnnotationEntry(
        image_path=str(image_path),
        annotation="regular view",
        region_id="region:plain",
    )
    element = _canonical_source_element(
        x1=0,
        y1=0,
        x2=10,
        y2=10,
        id="1",
        name="Element",
        image_series=[entry],
        properties={},
    )
    project_path = tmp_path / "regular_hash_project.json"
    save_manager = DataManager(_DummyCanvasController({"1": element}))

    assert save_manager.save_annotations(str(project_path), project_name="Regular")

    saved_project = json.loads(project_path.read_text(encoding="utf-8"))
    saved_entry = saved_project["gui_elements"][0]["image_series"][0]
    image_series_asset = saved_entry["assets"][0]
    (tmp_path / saved_project["artifact_root"] / image_series_asset["ref"]).write_bytes(
        b"changed image series payload"
    )

    report = ArtifactIndexValidator(
        project_dir=str(tmp_path),
        artifact_dir_name=saved_project["artifact_root"],
        artifact_store=ArtifactStore(tmp_path / saved_project["artifact_root"]),
    ).validate_project_payload(saved_project)

    assert report["status"] == "partial"
    assert report["missing_artifacts_count"] == 0
    assert report["hash_mismatches_count"] == 1
    assert report["hash_mismatches"][0]["ref"] == image_series_asset["ref"]
    assert ".image_series[0].assets[0]" in report["hash_mismatches"][0]["owner"]


def test_data_manager_refuses_to_publish_missing_regular_image_series_source(
    tmp_path,
):
    missing_path = tmp_path / "missing.png"
    entry = ImageAnnotationEntry(
        image_path=str(missing_path),
        annotation="missing view",
        region_id="region:missing",
    )
    element = _canonical_source_element(
        x1=0,
        y1=0,
        x2=10,
        y2=10,
        id="1",
        name="Element",
        image_series=[entry],
        properties={},
    )
    project_path = tmp_path / "missing_regular_project.json"
    save_manager = DataManager(_DummyCanvasController({"1": element}))

    # A missing image would leave an absolute, unusable reference in the
    # package.  The current writer fails closed before publication.
    assert not save_manager.save_annotations(str(project_path), project_name="Regular")
    assert not project_path.exists()


def test_data_manager_save_does_not_mutate_unmanaged_legacy_storage_dirs(tmp_path):
    element = _canonical_source_element(
        x1=0,
        y1=0,
        x2=10,
        y2=10,
        id="1",
        name="Element",
        image_series=[],
        properties={},
    )
    project_path = tmp_path / "cleanup_project.json"
    legacy_images_dir = tmp_path / "cleanup_project_images"
    legacy_metadata_dir = tmp_path / "cleanup_project_cv_metadata"
    legacy_images_dir.mkdir()
    legacy_metadata_dir.mkdir()
    (legacy_images_dir / "obsolete.txt").write_text("obsolete", encoding="utf-8")
    (legacy_metadata_dir / "obsolete.json").write_text("{}", encoding="utf-8")

    save_manager = DataManager(_DummyCanvasController({"1": element}))
    assert save_manager.save_annotations(
        str(project_path), project_name="Cleanup Project"
    )

    assert legacy_images_dir.exists()
    assert legacy_metadata_dir.exists()
    assert (tmp_path / "cleanup_project_artifacts").exists()


def test_named_project_save_recreates_artifact_manifest_from_loaded_autosave(
    tmp_path, monkeypatch
):
    from screen_selector.cv.segmentation import models as segmentation_models

    monkeypatch.setattr(
        segmentation_models,
        "register_region_from_image_file_with_id",
        lambda *args, **kwargs: None,
    )

    bundle_root = tmp_path / "session_data" / "cv_artifacts"
    bundle_metadata = _build_runtime_cv_bundle(bundle_root)
    cutout_asset = _cv_asset_by_kind(bundle_metadata, "cutout")

    autosave_entry = ImageAnnotationEntry(
        image_path=str(Path(cutout_asset["path"])),
        annotation="cv_mask; mode=Pipeline; runtime=advanced_method_flow; params=external",
        region_id="region:alpha",
        cv_metadata=bundle_metadata,
        cv_run_id=str(bundle_metadata["run_id"]),
        artifact_ref=str(bundle_metadata["primary_output_artifact_ref"]),
        output_kind=str(bundle_metadata["primary_output_kind"]),
    )
    autosave_element = _canonical_source_element(
        x1=0,
        y1=0,
        x2=10,
        y2=10,
        id="1",
        name="Element",
        image_series=[autosave_entry],
        properties={},
    )

    autosave_json_path = tmp_path / "autosave" / "autosave_session.json"
    autosave_json_path.parent.mkdir(parents=True, exist_ok=True)
    autosave_manager = DataManager(_DummyCanvasController({"1": autosave_element}))
    assert autosave_manager.save_annotations(
        str(autosave_json_path), project_name="AutoSave Session"
    )

    named_project_dir = tmp_path / "named_project"
    named_project_dir.mkdir()
    named_project_json_path = named_project_dir / "named_project.json"

    load_controller = _DummyCanvasController()
    load_manager = DataManager(load_controller)
    load_result = load_manager.load_annotations(
        str(autosave_json_path)
    )
    elements_loaded = load_result.elements_loaded
    edges_loaded = load_result.edges_loaded
    assert elements_loaded is True, load_result.report
    assert edges_loaded is False

    named_elements = {
        str(element.id): element
        for element in load_manager.graph_manager.elements.values()
    }
    named_save_manager = DataManager(_DummyCanvasController(named_elements))
    assert named_save_manager.save_annotations(
        str(named_project_json_path), project_name="named_project"
    )

    named_project = json.loads(named_project_json_path.read_text(encoding="utf-8"))
    named_manifest_rel_path = named_project["cv_result_manifest_path"]

    assert named_project["artifact_root"] == "named_project_artifacts"
    assert named_manifest_rel_path.startswith(
        "named_project_artifacts/manifests/result_manifest.json"
    )
    named_series = named_project["gui_elements"][0]["image_series"]
    assert len(named_series) == 1
    assert named_series[0]["cv_run_id"] == "run_pipeline"
    assert named_series[0]["output_kind"] == "cutout"
    assert "artifact_ref" not in named_series[0]
    assert "assets" not in named_series[0]
    assert named_project["regions"]["region:alpha"]["cv_run_id"] == "run_pipeline"

    named_manifest_path = named_project_dir / named_manifest_rel_path
    assert named_manifest_path.exists()
    named_manifest = json.loads(named_manifest_path.read_text(encoding="utf-8"))
    assert named_manifest["cv_runs"][0]["runtime"] == "advanced_method_flow"
    assert named_manifest["cv_runs"][0]["outputs"]["primary_output_kind"] == "cutout"
    assert named_manifest["cv_runs"][0]["metadata"]["selected_output_modes"] == [
        "binary",
        "cutout",
    ]
    assert named_manifest["cv_runs"][0]["metadata"]["annotation_summary"].startswith(
        "cv_mask; mode=Pipeline; runtime=advanced_method_flow"
    )


def test_save_keeps_a_stored_cv_run_that_the_loader_could_not_read(tmp_path):
    cv_metadata = _build_runtime_cv_bundle(tmp_path / "session_data")
    entry = ImageAnnotationEntry(
        image_path=str(cv_metadata["primary_output_path"]),
        annotation="cv_result; mode=Edges; params=external",
        region_id="region:alpha",
        cv_metadata=cv_metadata,
        cv_run_id="run_pipeline",
        output_kind="cutout",
    )
    element = _canonical_source_element(x1=0, y1=0, x2=10, y2=10, id="1", name="Element", image_series=[entry])
    path = tmp_path / "autosave_session.json"
    assert DataManager(_DummyCanvasController({"1": element})).save_annotations(str(path), project_name="Stored")

    def stored(project_path):
        project = json.loads(project_path.read_text(encoding="utf-8"))
        manifest = json.loads((project_path.parent / project["cv_result_manifest_path"]).read_text(encoding="utf-8"))
        return project, manifest["cv_runs"], manifest["selections"]

    def load(project_path):
        canvas = _DummyCanvasController()
        manager = DataManager(canvas)
        result = manager.load_annotations(str(project_path))
        assert result.elements_loaded, result.report
        canvas.elements_map = canvas.graph_manager.elements
        return manager, [warning["message"] for warning in result.report["warnings"]]

    project, runs, selections = stored(path)
    recipe_path = tmp_path / project["artifact_root"] / runs[0]["execution_recipe_ref"]
    recipe_path.write_bytes(b'{"schema_version":999}')  # A recipe version this program does not read.

    for target in (path, tmp_path / "copy" / "named.json"):
        manager, warnings = load(path)
        assert "image_series_manifest_enrich_failed" in warnings
        target.parent.mkdir(exist_ok=True)
        assert manager.save_annotations(str(target), project_name="Stored")
        project, saved_runs, saved_selections = stored(target)
        assert (saved_runs, saved_selections) == (runs, selections)
        root = target.parent / project["artifact_root"]
        assert (root / runs[0]["execution_recipe_ref"]).read_bytes() == b'{"schema_version":999}'
        region = project["regions"]["region:alpha"]
        assert (region["kind"], region["output_kind"]) == ("cv_result", "cutout")
        assert (target.parent / region["image_path"]).read_bytes() == TEST_PNG_BYTES
        assert project["gui_elements"][0]["image_series"][0]["output_kind"] == "cutout"
        assert "cv_result_region_image_missing" not in load(target)[1]

    # A project that has already lost the picture of a CV result still opens, with a warning.
    (target.parent / region.pop("image_path")).unlink()
    target.write_text(json.dumps(project), encoding="utf-8")
    assert "cv_result_region_image_missing" in load(target)[1]


def test_data_manager_roundtrip_preserves_custom_primary_extra_output(
    tmp_path, monkeypatch
):
    from screen_selector.cv.segmentation import models as segmentation_models

    monkeypatch.setattr(
        segmentation_models,
        "register_region_from_image_file_with_id",
        lambda *args, **kwargs: None,
    )

    bundle_root = tmp_path / "session_data" / "cv_artifacts"
    cv_metadata = _build_runtime_custom_output_bundle(bundle_root)
    fill_path = str(cv_metadata["primary_output_path"])

    entry = ImageAnnotationEntry(
        image_path=fill_path,
        annotation="cv_segs_fill",
        cv_metadata=cv_metadata,
        cv_run_id=str(cv_metadata["run_id"]),
        artifact_ref=str(cv_metadata["primary_output_artifact_ref"]),
        output_kind="fill_color",
    )
    element = _canonical_source_element(
        x1=0,
        y1=0,
        x2=10,
        y2=10,
        id="1",
        name="Segment Fill",
        image_series=[entry],
        properties={},
    )

    project_path = tmp_path / "seg_project.json"
    save_manager = DataManager(_DummyCanvasController({"1": element}))
    assert save_manager.save_annotations(
        str(project_path), project_name="Segment Project"
    )

    saved_project = json.loads(project_path.read_text(encoding="utf-8"))
    saved_series = saved_project["gui_elements"][0]["image_series"]
    assert len(saved_series) == 1
    assert saved_series[0]["cv_run_id"] == "run_seg_fill"
    assert saved_series[0]["output_kind"] == "fill_color"
    assert "artifact_ref" not in saved_series[0]
    assert "assets" not in saved_series[0]
    assert saved_project["regions"] == {}

    saved_manifest = json.loads(
        (tmp_path / saved_project["cv_result_manifest_path"]).read_text(
            encoding="utf-8"
        )
    )
    outputs = saved_manifest["cv_runs"][0]["outputs"]
    assert outputs["primary_output_kind"] == "fill_color"
    fill_asset = next(
        entry for entry in outputs["assets"] if entry["kind"] == "fill_color"
    )
    assert fill_asset["artifact_ref"].endswith("/extra/fill_color.png")

    load_manager = DataManager(_DummyCanvasController())
    load_result = load_manager.load_annotations(str(project_path))
    elements_loaded = load_result.elements_loaded
    _edges_loaded = load_result.edges_loaded
    assert elements_loaded is True, load_result.report

    loaded_entry = next(iter(load_manager.graph_manager.elements.values())).image_series[0]
    loaded_image_path = loaded_entry.image_path.replace("\\", "/")
    assert loaded_entry.output_kind == "fill_color"
    assert loaded_image_path.endswith("/extra/fill_color.png")
    assert "/seg_project_artifacts/selections/" in loaded_image_path
    assert "/runs/" in loaded_image_path
    assert loaded_entry.artifact_ref.endswith("/extra/fill_color.png")
    assert loaded_entry.cv_metadata["primary_output_kind"] == "fill_color"


def test_cv_saver_keeps_short_params_inline_and_externalizes_long_params():
    from screen_selector.cv.results.cv_saver import _build_series_annotation_payload

    short_panel = _DummySaverPanel("Edges", {"threshold1": 50, "threshold2": 150})
    short_annotation, short_metadata = _build_series_annotation_payload(
        short_panel, "cv_mask"
    )

    assert short_metadata is None
    assert short_annotation.startswith("cv_mask; mode=Edges; params=")

    long_panel = _DummySaverPanel(
        "Edges",
        {
            "threshold1": 50,
            "threshold2": 150,
            "notes": "x" * 140,
        },
    )
    long_annotation, long_metadata = _build_series_annotation_payload(
        long_panel, "cv_mask"
    )

    assert long_annotation == "cv_mask; mode=Edges; params=external"
    assert long_metadata is not None
    assert long_metadata["mode"] == "Edges"
    assert long_metadata["applied_config"]["notes"] == "x" * 140
    assert long_metadata["config_snapshot"]["run_kind"] == "single_method"
    assert (
        long_metadata["config_snapshot"]["single_method_params"]["notes"] == "x" * 140
    )


def test_cv_saver_marks_unresolved_output_mode_as_unknown_output_mode():
    from screen_selector.cv.results.cv_saver import _build_structured_cv_metadata

    panel = _DummySaverPanel("Edges", {"threshold1": 50, "threshold2": 150})

    metadata = _build_structured_cv_metadata(
        panel,
        "cv_result",
        "cv_result; mode=Edges",
        None,
    )

    assert metadata["primary_output_kind"] == "cutout"
    assert metadata["output_mode_resolution"] == "unknown_output_mode"
    assert (
        metadata["selected_output_modes"]
        if "selected_output_modes" in metadata
        else [] == []
    )
    assert "Could not resolve output_mode" in "\n".join(metadata.get("warnings", []))


def _custom_method_contract(*output_kinds: str) -> dict:
    return {
        "version": 1,
        "inputs": [{"key": "image", "kind": "image", "optional": False}],
        "outputs": [
            {"key": kind, "kind": kind, "optional": False}
            for kind in output_kinds
        ],
    }


def _attach_custom_saver_context(panel, tmp_path, element, roi) -> None:
    class _SelectionManager:
        selected_element_id = element.id

        @staticmethod
        def get_element_by_id(element_id):
            return element if str(element_id or "") == str(element.id) else None

    panel.last_roi = roi
    panel.current_selection_context_token = lambda: SelectionContextToken(
        project_ref="test-project",
        element_id=element.id,
    )
    panel.mw = SimpleNamespace(
        screenshot_manager=SimpleNamespace(session_data_path=str(tmp_path)),
        selection_manager=_SelectionManager(),
    )


def _returned_data(metadata: dict) -> dict:
    descriptor = next(
        item
        for item in metadata["structured_results"]
        if item["kind"] == "returned_data"
    )
    if descriptor["storage"] == "inline":
        return dict(descriptor["value"])
    return dict(
        json.loads(
            (Path(metadata["artifact_root"]) / descriptor["artifact_ref"]).read_text(
                encoding="utf-8"
            )
        )["payload"]
    )


def test_custom_mask_and_text_outputs_persist_from_the_accepted_frame(tmp_path):
    from screen_selector.cv.results.cv_saver import _persist_cv_bundle_for_panel

    roi = np.full((6, 8, 3), (20, 90, 150), dtype=np.uint8)
    mask = np.zeros((6, 8), dtype=np.uint8)
    mask[1:5, 2:7] = 173
    frame = CVFrame.from_roi_image(roi)
    frame.mask = mask
    frame.text = "20 pixels"
    panel = _DummySaverPanel(
        "PythonCode",
        {"contract": _custom_method_contract("mask", "text")},
    )
    panel.last_mask = mask
    panel.last_contours = []
    panel.last_text = frame.text
    element = ScreenElement(0, 0, 8, 6, id="1", name="ROI")
    _attach_custom_saver_context(panel, tmp_path, element, roi)

    metadata = _persist_cv_bundle_for_panel(
        panel,
        series_kind="cv_result",
        primary_output_kind="mask",
        result_frame=frame,
    )

    assert metadata is not None
    assert metadata["declared_output_kinds"] == ["mask", "text"]
    assert metadata["selected_output_modes"] == ["binary"]
    assert metadata["primary_output_kind"] == "mask"
    assert metadata["output_mode_resolution"] == "method_contract"
    assert metadata.get("warnings", []) == []
    assert metadata["primary_output_source"] == "result_frame"
    assert not list(Path(metadata["artifact_root"]).rglob("cutout.png"))
    saved_mask = cv2.imread(metadata["primary_output_path"], cv2.IMREAD_UNCHANGED)
    assert np.array_equal(saved_mask, mask)
    assert _returned_data(metadata)["text"] == frame.text


def test_custom_image_output_persists_frame_pixels_instead_of_source_roi(tmp_path):
    from screen_selector.cv.results.cv_saver import _persist_cv_bundle_for_panel

    roi = np.full((4, 5, 3), (20, 90, 150), dtype=np.uint8)
    output = np.full((4, 5, 3), (7, 31, 241), dtype=np.uint8)
    frame = CVFrame.from_roi_image(roi).with_working_image(output)
    panel = _DummySaverPanel(
        "PythonCode",
        {"contract": _custom_method_contract("image")},
    )
    panel.last_mask = None
    panel.last_contours = []
    element = ScreenElement(0, 0, 5, 4, id="1", name="ROI")
    _attach_custom_saver_context(panel, tmp_path, element, roi)

    metadata = _persist_cv_bundle_for_panel(
        panel,
        series_kind="cv_result",
        primary_output_kind="image",
        result_frame=frame,
    )

    assert metadata is not None
    assert metadata["primary_output_kind"] == "image"
    assert metadata["primary_output_source"] == "result_frame"
    saved_image = cv2.imread(metadata["primary_output_path"], cv2.IMREAD_UNCHANGED)
    assert np.array_equal(saved_image, output)
    assert not np.array_equal(saved_image, roi)


def test_text_only_custom_result_persists_without_a_preview_or_fake_image(tmp_path):
    from screen_selector.cv.results.cv_saver import save_preview_to_results

    roi = np.full((4, 5, 3), (20, 90, 150), dtype=np.uint8)
    frame = CVFrame.from_roi_image(roi)
    frame.text = ""
    panel = _DummySaverPanel(
        "AIRequest",
        {"contract": _custom_method_contract("text")},
    )
    panel.last_mask = None
    panel.last_contours = None
    panel.last_text = ""
    element = ScreenElement(0, 0, 5, 4, id="1", name="ROI")
    _attach_custom_saver_context(panel, tmp_path, element, roi)

    entry = save_preview_to_results(
        panel,
        None,
        overwrite=False,
        result_frame=frame,
    )

    assert entry is not None
    assert entry.cv_run_id
    assert entry.image_path == ""
    assert entry.output_kind == "text"
    assert entry.cv_metadata["primary_output_kind"] == "text"
    assert entry.cv_metadata["primary_output_path"] == ""
    assert entry.cv_metadata["primary_output_artifact_ref"] == ""
    assert entry.cv_metadata["primary_output_source"] == "structured_result"
    assert all(
        str(asset.get("mime") or "") != "image/png"
        for asset in entry.cv_metadata["assets"]
    )
    returned_data = _returned_data(entry.cv_metadata)
    assert returned_data["text"] == ""
    assert "text" in returned_data["canonical_payload_keys"]

    project_element = _canonical_source_element(
        x1=0,
        y1=0,
        x2=5,
        y2=4,
        id="1",
        name="ROI",
        image_series=[entry],
        properties={},
    )
    project_path = tmp_path / "structured_only_project.json"
    save_manager = DataManager(_DummyCanvasController({"1": project_element}))
    assert save_manager.save_annotations(
        str(project_path), project_name="Structured only"
    )
    saved_project = json.loads(project_path.read_text(encoding="utf-8"))
    saved_entry = saved_project["gui_elements"][0]["image_series"][0]
    assert saved_entry["cv_run_id"] == entry.cv_run_id
    assert saved_entry["output_kind"] == "text"
    assert "image_path" not in saved_entry
    assert "cv_metadata" not in saved_entry
    saved_manifest = json.loads(
        (tmp_path / saved_project["cv_result_manifest_path"]).read_text(
            encoding="utf-8"
        )
    )
    saved_run_metadata = saved_manifest["cv_runs"][0]["metadata"]
    assert "returned_data" not in saved_run_metadata
    assert "result_payloads" not in saved_run_metadata

    load_manager = DataManager(_DummyCanvasController())
    load_result = load_manager.load_annotations(str(project_path))
    loaded = load_result.elements_loaded
    _ = load_result.edges_loaded
    assert loaded is True
    loaded_entry = next(iter(load_manager.graph_manager.elements.values())).image_series[0]
    assert loaded_entry.cv_run_id == entry.cv_run_id
    assert loaded_entry.image_path == ""
    assert loaded_entry.output_kind == "text"
    assert loaded_entry.cv_metadata["declared_output_kinds"] == ["text"]
    assert loaded_entry.cv_metadata["primary_output_source"] == "structured_result"
    assert loaded_entry.cv_metadata["result_payloads"]["text"] == ""


@pytest.mark.parametrize("value", [None, False, 0])
def test_values_only_result_save_reopen_preserves_presence_and_series_table(tmp_path, value):
    from screen_selector.cv.programmable.values import CVValuePayload
    from screen_selector.cv.results.cv_saver import save_preview_to_results
    roi = np.full((4, 5, 3), (20, 90, 150), dtype=np.uint8)
    frame = CVFrame.from_roi_image(roi)
    frame.values = CVValuePayload(value)
    panel = _DummySaverPanel("PythonCode", {"contract": _custom_method_contract("values")})
    panel.last_mask = panel.last_contours = None
    panel.last_values = frame.values
    element = ScreenElement(0, 0, 5, 4, id="1", name="ROI")
    _attach_custom_saver_context(panel, tmp_path, element, roi)
    entry = save_preview_to_results(panel, None, overwrite=False, result_frame=frame)
    assert entry is not None
    assert entry.image_path == ""
    project_element = _canonical_source_element(x1=0, y1=0, x2=5, y2=4, id="1", name="ROI", image_series=[entry], properties={})
    project_path = tmp_path / "values_project.json"
    save_manager = DataManager(_DummyCanvasController({"1": project_element}))
    assert save_manager.save_annotations(str(project_path), project_name="Values")
    load_manager = DataManager(_DummyCanvasController())
    load_result = load_manager.load_annotations(str(project_path))
    loaded = load_result.elements_loaded
    _ = load_result.edges_loaded
    assert loaded
    reopened = next(iter(load_manager.graph_manager.elements.values())).image_series[0]
    assert reopened.image_path == ""
    payload = CVValuePayload.from_data(reopened.cv_metadata["result_payloads"]["values"])
    assert payload.value is value
    cards = build_image_series_cards([reopened], lambda path: path)
    assert cards[0]["outputs"][0]["kind"] == "values"
    assert "image_path" not in cards[0]["outputs"][0]
    assert cards[0]["outputs"][0]["structured_payload"]["table"]["rows"]


def test_mixed_geometry_result_save_reopen_projects_verified_current_points(tmp_path):
    from screen_selector.cv.programmable.values import CVValuePayload
    from screen_selector.cv.results.cv_saver import save_preview_to_results
    roi = np.full((4, 5, 3), (20, 90, 150), dtype=np.uint8)
    frame = CVFrame.from_roi_image(roi)
    frame.elements = [{"geometry_type": "polyline", "points": [[1, 1], [3, 2]], "closed": False}]
    frame.contours = [np.array([[[1, 1]], [[3, 1]], [[3, 2]]], dtype=np.int32)]
    frame.values = CVValuePayload({"ok": False, "count": 0})
    panel = _DummySaverPanel("PythonCode", {"contract": _custom_method_contract("image", "elements", "contours", "values")})
    panel.last_mask = None
    panel.last_contours = frame.contours
    panel.last_elements = frame.elements
    panel.last_values = frame.values
    element = ScreenElement(0, 0, 5, 4, id="1", name="ROI")
    _attach_custom_saver_context(panel, tmp_path, element, roi)
    entry = save_preview_to_results(panel, None, overwrite=False, result_frame=frame)
    assert entry is not None
    assert entry.cv_metadata["result_payloads"]["contours"] == [[[1, 1], [3, 1], [3, 2]]]
    project_element = _canonical_source_element(x1=0, y1=0, x2=5, y2=4, id="1", name="ROI", image_series=[entry], properties={})
    project_path = tmp_path / "mixed_project.json"
    save_manager = DataManager(_DummyCanvasController({"1": project_element}))
    assert save_manager.save_annotations(str(project_path), project_name="Mixed")
    load_manager = DataManager(_DummyCanvasController())
    load_result = load_manager.load_annotations(str(project_path))
    loaded = load_result.elements_loaded
    _ = load_result.edges_loaded
    assert loaded
    reopened = next(iter(load_manager.graph_manager.elements.values())).image_series[0]
    payloads = reopened.cv_metadata["result_payloads"]
    assert payloads["elements"] == frame.elements
    assert payloads["contours"] == entry.cv_metadata["result_payloads"]["contours"]
    assert payloads["spatial_mapping"] == entry.cv_metadata["result_payloads"]["spatial_mapping"]
    assert payloads["contours_coordinate_contract"] == entry.cv_metadata["result_payloads"]["contours_coordinate_contract"]
    cards = build_image_series_cards([reopened], lambda path: path)
    assert [tile["kind"] for tile in cards[0]["outputs"]] == ["image", "elements", "contours", "values"]
    assert cards[0]["outputs"][2]["structured_payload"]["table"]["rows"][0]["points"] == "[[1, 1], [3, 1], [3, 2]]"

    # Owner readers reject modified geometry bytes before a widget can consume them.
    from screen_selector.selector.persistence.project_cv_store import load_result_manifest
    project = json.loads(project_path.read_text(encoding="utf-8"))
    index = load_result_manifest(str(tmp_path), project["cv_result_manifest_path"])
    contours_asset = next(asset for asset in reopened.cv_metadata["assets"] if asset["kind"] == "contours_json")
    artifact_path = Path(contours_asset["path"])
    artifact_path.write_bytes(artifact_path.read_bytes() + b" ")
    with pytest.raises(ValueError, match="hash mismatch"):
        build_cv_metadata_from_manifest_run(project_dir=str(tmp_path), artifact_root_rel=project["artifact_root"], manifest_index=index, run_id=reopened.cv_run_id)
    from project_core.serialization import canonical_json_bytes
    import hashlib
    geometry = json.loads(artifact_path.read_bytes())
    geometry["coordinate_contract"]["space"] = "canonical_px"
    raw = canonical_json_bytes(geometry)
    artifact_path.write_bytes(raw)
    declared_asset = next(asset for asset in index.runs_by_id[reopened.cv_run_id].outputs.assets if asset.kind == "contours_json")
    declared_asset.sha256 = hashlib.sha256(raw).hexdigest()
    declared_asset.coordinate_contract = geometry["coordinate_contract"]
    with pytest.raises(ValueError, match="coordinate contract"):
        build_cv_metadata_from_manifest_run(project_dir=str(tmp_path), artifact_root_rel=project["artifact_root"], manifest_index=index, run_id=reopened.cv_run_id)
    geometry["schema_version"] = 2
    raw = canonical_json_bytes(geometry)
    artifact_path.write_bytes(raw)
    declared_asset.sha256 = hashlib.sha256(raw).hexdigest()
    with pytest.raises(ValueError, match="invalid schema"):
        build_cv_metadata_from_manifest_run(project_dir=str(tmp_path), artifact_root_rel=project["artifact_root"], manifest_index=index, run_id=reopened.cv_run_id)


def test_long_text_custom_result_is_available_in_fresh_series_projection(tmp_path):
    from screen_selector.cv.results.cv_saver import save_preview_to_results

    long_text = "recognized value " * 24
    assert len(long_text) > 200
    roi = np.full((4, 5, 3), (20, 90, 150), dtype=np.uint8)
    frame = CVFrame.from_roi_image(roi)
    frame.text = long_text
    panel = _DummySaverPanel(
        "AIRequest",
        {"contract": _custom_method_contract("text")},
    )
    panel.last_mask = None
    panel.last_contours = None
    panel.last_text = long_text
    element = ScreenElement(0, 0, 5, 4, id="1", name="ROI")
    _attach_custom_saver_context(panel, tmp_path, element, roi)

    entry = save_preview_to_results(
        panel,
        None,
        overwrite=False,
        result_frame=frame,
    )

    assert entry is not None
    returned_descriptor = next(
        item
        for item in entry.cv_metadata["structured_results"]
        if item["kind"] == "returned_data"
    )
    assert returned_descriptor["storage"] == "artifact"
    assert "value" not in returned_descriptor
    assert entry.cv_metadata["returned_data"]["text"] == long_text
    assert "text" in entry.cv_metadata["returned_data"]["canonical_payload_keys"]
    assert entry.cv_metadata["result_payloads"]["text"] == long_text


def test_none_preview_without_a_declared_custom_output_does_not_save_roi_fallback(
    tmp_path,
):
    from screen_selector.cv.results.cv_saver import save_preview_to_results

    roi = np.full((4, 5, 3), (20, 90, 150), dtype=np.uint8)
    frame = CVFrame.from_roi_image(roi)
    frame.text = "runtime detail"
    panel = _DummySaverPanel("UnknownMode", {})
    panel.last_mask = None
    panel.last_contours = None
    panel.last_text = frame.text
    element = ScreenElement(0, 0, 5, 4, id="1", name="ROI")
    _attach_custom_saver_context(panel, tmp_path, element, roi)

    entry = save_preview_to_results(
        panel,
        None,
        overwrite=False,
        result_frame=frame,
    )

    assert entry is None
    assert element.image_series == []
    assert not list(tmp_path.rglob("cutout.png"))


def test_cv_saver_resolves_pipeline_mask_from_runtime_output_selection():
    from screen_selector.cv.results.cv_saver import _resolve_output_selection_state

    panel = _DummySaverPanel("Pipeline", {})
    panel._pipeline_frame = CVFrame(
        data={
            OUTPUT_SELECTION_METADATA_KEY: {
                "selected_output_modes": ["binary"],
                "source": "linear_pipeline_step",
                "step_id": "contours",
                "step_type": "extract_contours",
            }
        }
    )

    state = _resolve_output_selection_state(
        panel,
        "Pipeline",
        series_kind="cv_result",
    )

    assert state == {
        "selected_output_modes": ["binary"],
        "primary_output_kind": "mask",
        "output_mode_resolution": "pipeline_runtime",
        "warnings": [],
    }
    assert panel.method_params_editor.last_mode is None


@pytest.mark.parametrize("outputs,primary", [
    (["mask", "contours", "values"], "mask"),
    (["contours", "values"], "contours"),
    (["values"], "values"),
])
def test_cv_saver_uses_explicit_graph_sink_over_an_intermediate_output_mode(outputs, primary):
    from types import SimpleNamespace
    from screen_selector.cv.results.cv_saver import _resolve_output_selection_state, OUTPUT_SELECTION_METADATA_KEY

    panel = _DummySaverPanel("Pipeline", {})
    panel._pipeline_frame = SimpleNamespace(data={
        "declared_result_kinds": outputs,
        OUTPUT_SELECTION_METADATA_KEY: {"selected_output_modes": ["cutout"]},
    })
    state = _resolve_output_selection_state(panel, "Pipeline", series_kind="cv_result")
    assert state["declared_output_kinds"] == outputs
    assert state["primary_output_kind"] == primary
    assert state["selected_output_modes"] == (["binary"] if "mask" in outputs else [])
    assert state["warnings"] == []


def test_pipeline_save_preserves_the_mask_and_separately_routed_results(tmp_path):
    from screen_selector.cv.programmable.values import CVValuePayload
    from screen_selector.cv.results.cv_saver import _persist_cv_bundle_for_panel

    roi = np.full((6, 8, 3), 100, dtype=np.uint8)
    frame = CVFrame.from_roi_image(roi)
    frame.data["declared_result_kinds"] = ["mask", "contours", "values"]
    frame.mask = np.zeros(roi.shape[:2], dtype=np.uint8)
    frame.mask[2:4, 2:6:2] = 255
    frame.contours = [np.array([[[1, 1]], [[6, 1]], [[6, 4]], [[1, 4]]], dtype=np.int32)]
    frame.values = CVValuePayload({"lines": 1})
    panel = _DummySaverPanel("Pipeline", {})
    panel._pipeline_frame = frame
    panel.last_mask, panel.last_contours = frame.mask, frame.contours
    _attach_custom_saver_context(panel, tmp_path, ScreenElement(0, 0, 8, 6, id="1", name="ROI"), roi)

    metadata = _persist_cv_bundle_for_panel(
        panel, series_kind="cv_result", primary_output_kind="mask", result_frame=frame,
    )
    assert metadata["declared_output_kinds"] == frame.data["declared_result_kinds"]
    np.testing.assert_array_equal(cv2.imread(metadata["primary_output_path"], cv2.IMREAD_UNCHANGED), frame.mask)
    assert CVValuePayload.from_data(_returned_data(metadata)["values"]).value == {"lines": 1}
    assert metadata["result_payloads"]["contours"] == [[[1, 1], [6, 1], [6, 4], [1, 4]]]


def test_cv_saver_rejects_pipeline_result_without_output_selection_contract():
    from screen_selector.cv.results.cv_saver import _resolve_output_selection_state

    panel = _DummySaverPanel("Pipeline", {})

    with pytest.raises(RuntimeError, match="missing its runtime output selection"):
        _resolve_output_selection_state(
            panel,
            "Pipeline",
            series_kind="cv_result",
        )

    assert panel.method_params_editor.last_mode is None


def test_initial_presentation_view_is_an_image_asset_not_a_cv_run():
    from screen_selector.selector.persistence.project_domain_payload_builder import (
        ProjectDomainPayloadBuilder,
    )
    from screen_selector.selector.persistence.serializers import (
        image_annotation_entry_to_dict,
    )

    entry = ImageAnnotationEntry(
        image_path="initial_view.png",
        annotation="0",
        output_kind="cutout",
        cv_metadata={
            "series_entry_role": "initial_unprocessed",
            "presentation_id": "source",
        },
    )
    assert not ProjectDomainPayloadBuilder._is_cv_series_entry(
        entry, image_annotation_entry_to_dict(entry)
    )
    applied = ImageAnnotationEntry(
        image_path="mask.png",
        annotation="cv_result; mode=Edges",
        output_kind="mask",
        cv_run_id="run-canny",
        cv_metadata={"series_entry_role": "cv_result"},
    )
    assert ProjectDomainPayloadBuilder._is_cv_series_entry(
        applied, image_annotation_entry_to_dict(applied)
    )


@pytest.mark.parametrize("canvas_digest", ["a" * 64, "sha256:" + "a" * 64, "b" * 64])
def test_cv_saver_compares_capture_hash_with_typed_roi_identity(
    tmp_path, canvas_digest
):
    from dataclasses import replace
    from screen_selector.cv.results.cv_saver import _persist_cv_bundle_for_panel

    element = ScreenElement(0, 0, 8, 6, id="1", name="ROI")
    panel = _DummySaverPanel(
        "Edges", {"threshold1": 50, "threshold2": 150, "output_mode": "binary"}
    )
    panel.last_roi = np.full((6, 8, 3), 80, dtype=np.uint8)
    panel.last_mask = np.zeros((6, 8), dtype=np.uint8)
    panel.last_mask[1:5, 2:6] = 255
    panel.last_contours = []
    panel.current_selection_context_token = lambda: SelectionContextToken(
        project_ref="test-project",
        element_id="1",
    )
    panel.mw = SimpleNamespace(
        screenshot_manager=SimpleNamespace(session_data_path=str(tmp_path)),
        selection_manager=SimpleNamespace(get_element_by_id=lambda _id: element),
    )
    source = panel.mw.canvas_controller.image_source
    panel.mw.canvas_controller.image_source = source.with_context(
        replace(source.context, source_image_sha256=canvas_digest)
    )
    panel._last_roi_input_token["canonical_source_sha256"] = "sha256:" + "a" * 64

    metadata = _persist_cv_bundle_for_panel(
        panel, series_kind="cv_result", primary_output_kind="mask"
    )

    if canvas_digest == "b" * 64:
        assert metadata is None  # A genuinely different source remains rejected.
    else:
        assert metadata is not None
        assert (
            metadata["canonical_source_asset"]["metadata"]["source_identity_sha256"]
            == "sha256:" + "a" * 64
        )


def test_pipeline_binary_output_persists_only_a_binary_mask_asset(tmp_path):
    from screen_selector.cv.results.cv_saver import _persist_cv_bundle_for_panel

    element = ScreenElement(
        x1=0,
        y1=0,
        x2=8,
        y2=6,
        id="1",
        name="Element",
        image_series=[],
        properties={},
    )

    class _SelectionManager:
        selected_element_id = "1"

        @staticmethod
        def get_element_by_id(element_id):
            return element if str(element_id or "") == "1" else None

    panel = _DummySaverPanel("Pipeline", {})
    panel.last_roi = np.zeros((6, 8, 3), dtype=np.uint8)
    panel.last_roi[:, :] = (20, 90, 150)
    panel.last_mask = np.zeros((6, 8), dtype=np.uint8)
    panel.last_mask[1:5, 2:7] = 255
    panel._pipeline_frame = CVFrame(
        mask=panel.last_mask,
        detections=[{"id": "det-1", "score": 0.9}],
        elements=[],
        text="frame text",
        data={
            OUTPUT_SELECTION_METADATA_KEY: {
                "selected_output_modes": ["binary"],
                "source": "linear_pipeline_step",
                "step_id": "contours",
                "step_type": "extract_contours",
            }
        },
    )
    panel.current_selection_context_token = lambda: SelectionContextToken(
        project_ref="test-project",
        element_id="1",
    )
    panel.mw = SimpleNamespace(
        screenshot_manager=SimpleNamespace(session_data_path=str(tmp_path)),
        selection_manager=_SelectionManager(),
    )

    metadata = _persist_cv_bundle_for_panel(
        panel,
        series_kind="cv_result",
        primary_output_kind="mask",
    )

    assert metadata is not None
    assert metadata["selected_output_modes"] == ["binary"]
    assert metadata["primary_output_kind"] == "mask"
    assert metadata["output_mode_resolution"] == "pipeline_runtime"
    assert _cv_standard_asset_kinds(metadata) == ["mask"]
    assert Path(metadata["primary_output_path"]).name == "mask.png"

    saved = cv2.imread(str(metadata["primary_output_path"]), cv2.IMREAD_UNCHANGED)
    assert saved is not None
    assert saved.ndim == 3 and saved.shape[2] == 4
    assert set(np.unique(saved)) <= {0, 255}
    assert np.array_equal(saved[:, :, 0], saved[:, :, 1])
    assert np.array_equal(saved[:, :, 1], saved[:, :, 2])
    assert np.array_equal(saved[:, :, 2], saved[:, :, 3])
    returned_descriptor = next(
        item
        for item in metadata["structured_results"]
        if item["kind"] == "returned_data"
    )
    if returned_descriptor["storage"] == "inline":
        returned_data = returned_descriptor["value"]
    else:
        returned_data = json.loads(
            (
                Path(metadata["artifact_root"]) / returned_descriptor["artifact_ref"]
            ).read_text(encoding="utf-8")
        )["payload"]
    assert returned_data["detections"] == [{"id": "det-1", "score": 0.9}]
    assert returned_data["elements"] == []
    assert returned_data["text"] == "frame text"
    assert set(returned_data["canonical_payload_keys"]) >= {
        "data",
        "detections",
        "elements",
        "text",
    }

    entry = ImageAnnotationEntry(
        image_path=str(metadata["primary_output_path"]),
        annotation="cv_result",
        output_kind="mask",
        cv_metadata=metadata,
    )
    cards = build_image_series_cards(
        [entry],
        resolve_path=lambda value: str(value or ""),
    )
    assert [tile["kind"] for tile in cards[0]["outputs"]] == ["mask"]


def test_cv_saver_marks_mask_export_without_output_mode_as_forced_mask():
    from screen_selector.cv.results.cv_saver import _build_structured_cv_metadata

    panel = _DummySaverPanel("Edges", {"threshold1": 50, "threshold2": 150})

    metadata = _build_structured_cv_metadata(
        panel,
        "cv_mask",
        "cv_mask; mode=Edges",
        None,
    )

    assert metadata["primary_output_kind"] == "mask"
    assert metadata["output_mode_resolution"] == "forced_mask_export"
    assert metadata.get("warnings", []) == []


def test_cv_saver_prefers_visual_primary_for_multi_output_results():
    from screen_selector.cv.results.cv_saver import _build_structured_cv_metadata

    panel = _DummySaverPanel(
        "Seg-GrabCut",
        {"iterations": 5, "output_mode": ["binary", "cutout"]},
    )

    metadata = _build_structured_cv_metadata(
        panel,
        "cv_result",
        "cv_result; mode=Seg-GrabCut",
        None,
    )

    assert metadata["selected_output_modes"] == ["binary", "cutout"]
    assert metadata["primary_output_kind"] == "cutout"
    assert metadata["output_mode_resolution"] == "method_params"


def test_cv_saver_persists_only_selected_standard_outputs_cropped_to_mask_bbox(
    tmp_path,
):
    from screen_selector.cv.results.cv_saver import _persist_cv_bundle_for_panel

    element = ScreenElement(
        x1=0,
        y1=0,
        x2=8,
        y2=6,
        id="1",
        name="Element",
        image_series=[],
        properties={},
    )

    class _SelectionManager:
        def __init__(self, target):
            self.selected_element_id = target.id
            self._target = target

        def get_element_by_id(self, element_id):
            if str(element_id or "") == str(self._target.id):
                return self._target
            return None

    panel = _DummySaverPanel(
        "Seg-GrabCut",
        {"iterations": 5, "output_mode": ["grayscale", "cutout"]},
    )
    panel.last_roi = np.zeros((6, 8, 3), dtype=np.uint8)
    panel.last_roi[:, :] = (20, 90, 150)
    panel.last_mask = np.zeros((6, 8), dtype=np.uint8)
    panel.last_mask[1:5, 2:7] = 255
    panel.mw = SimpleNamespace(
        screenshot_manager=SimpleNamespace(session_data_path=str(tmp_path)),
        selection_manager=_SelectionManager(element),
    )

    metadata = _persist_cv_bundle_for_panel(
        panel,
        series_kind="cv_result",
        primary_output_kind="cutout",
    )

    assert metadata is not None
    assert metadata["primary_output_kind"] == "cutout"
    assert _cv_standard_asset_kinds(metadata) == ["cutout", "grayscale"]
    assert "standard_outputs" not in metadata
    assert "extra_outputs" not in metadata
    assert metadata["primary_output_artifact_ref"] == _cv_asset_by_kind(metadata, "cutout")["artifact_ref"]

    artifact_root = Path(metadata["artifact_root"])
    cutout_paths = [artifact_root / _cv_asset_by_kind(metadata, "cutout")["artifact_ref"]]
    grayscale_paths = [artifact_root / _cv_asset_by_kind(metadata, "grayscale")["artifact_ref"]]
    assert cutout_paths
    assert grayscale_paths
    mask_paths = list(artifact_root.rglob("mask.png"))
    assert mask_paths
    assert _cv_asset_by_kind(metadata, "mask")["role"] == "spatial_evidence"

    from screen_selector.cv.image_artifacts.reader import read_cv_image

    cutout_img = read_cv_image(cutout_paths[0])
    grayscale_img = read_cv_image(grayscale_paths[0])
    assert cutout_img is not None
    assert grayscale_img is not None
    assert cutout_img.shape[:2] == (4, 5)
    assert grayscale_img.shape[:2] == (4, 5)


def test_cv_saver_crops_selected_binary_output_to_mask_bbox(tmp_path):
    from screen_selector.cv.results.cv_saver import _persist_cv_bundle_for_panel

    element = ScreenElement(
        x1=0,
        y1=0,
        x2=8,
        y2=6,
        id="1",
        name="Element",
        image_series=[],
        properties={},
    )

    class _SelectionManager:
        def __init__(self, target):
            self.selected_element_id = target.id
            self._target = target

        def get_element_by_id(self, element_id):
            if str(element_id or "") == str(self._target.id):
                return self._target
            return None

    panel = _DummySaverPanel(
        "Seg-GrabCut",
        {"iterations": 5, "output_mode": ["binary", "cutout"]},
    )
    panel.last_roi = np.zeros((6, 8, 3), dtype=np.uint8)
    panel.last_roi[:, :] = (20, 90, 150)
    panel.last_mask = np.zeros((6, 8), dtype=np.uint8)
    panel.last_mask[1:5, 2:7] = 255
    panel.mw = SimpleNamespace(
        screenshot_manager=SimpleNamespace(session_data_path=str(tmp_path)),
        selection_manager=_SelectionManager(element),
    )

    metadata = _persist_cv_bundle_for_panel(
        panel,
        series_kind="cv_result",
        primary_output_kind="cutout",
    )

    assert metadata is not None
    assert set(_cv_standard_asset_kinds(metadata)) == {"mask", "cutout"}
    assert "standard_outputs" not in metadata
    assert "extra_outputs" not in metadata

    artifact_root = Path(metadata["artifact_root"])
    mask_paths = list(artifact_root.rglob("mask.png"))
    cutout_paths = [artifact_root / _cv_asset_by_kind(metadata, "cutout")["artifact_ref"]]
    assert mask_paths
    assert cutout_paths

    mask_img = cv2.imread(str(mask_paths[0]), cv2.IMREAD_UNCHANGED)
    from screen_selector.cv.image_artifacts.reader import read_cv_image

    cutout_img = read_cv_image(cutout_paths[0])
    assert mask_img is not None
    assert cutout_img is not None
    assert mask_img.shape[:2] == (4, 5)
    assert cutout_img.shape[:2] == (4, 5)


def test_cv_saver_persists_only_binary_output_for_binary_only_cv_result(tmp_path):
    from screen_selector.cv.results.cv_saver import _persist_cv_bundle_for_panel

    element = ScreenElement(
        x1=0,
        y1=0,
        x2=8,
        y2=6,
        id="1",
        name="Element",
        image_series=[],
        properties={},
    )

    class _SelectionManager:
        selected_element_id = "1"

        def get_element_by_id(self, element_id):
            if str(element_id or "") == "1":
                return element
            return None

    panel = _DummySaverPanel(
        "Edges",
        {"threshold1": 50, "threshold2": 150, "output_mode": ["binary"]},
    )
    panel.last_roi = np.zeros((6, 8, 3), dtype=np.uint8)
    panel.last_roi[:, :] = (20, 90, 150)
    panel.last_mask = np.zeros((6, 8), dtype=np.uint8)
    panel.last_mask[1:5, 2:7] = 255
    panel.mw = SimpleNamespace(
        screenshot_manager=SimpleNamespace(session_data_path=str(tmp_path)),
        selection_manager=_SelectionManager(),
    )

    metadata = _persist_cv_bundle_for_panel(
        panel,
        series_kind="cv_result",
        primary_output_kind="mask",
    )

    assert metadata is not None
    assert metadata["selected_output_modes"] == ["binary"]
    assert set(_cv_standard_asset_kinds(metadata)) == {"mask"}
    assert "standard_outputs" not in metadata
    assert "extra_outputs" not in metadata
    assert list(Path(metadata["artifact_root"]).rglob("cutout.png")) == []

    entry = ImageAnnotationEntry(
        image_path=str(metadata["primary_output_path"]),
        annotation="cv_result",
        output_kind=str(metadata["primary_output_kind"]),
        cv_metadata=metadata,
    )
    cards = build_image_series_cards(
        [entry], resolve_path=lambda value: str(value or "")
    )
    assert cards
    output_kinds = [tile["kind"] for tile in cards[0]["outputs"]]
    assert output_kinds == ["mask"]


def test_save_preview_to_results_appends_binary_result_with_mask_only_tile(tmp_path):
    from screen_selector.cv.results.cv_saver import save_preview_to_results

    element = ScreenElement(
        x1=0,
        y1=0,
        x2=8,
        y2=6,
        id="1",
        name="Element",
        image_series=[],
        properties={},
    )

    class _SelectionManager:
        selected_element_id = "1"

        def get_element_by_id(self, element_id):
            if str(element_id or "") == "1":
                return element
            return None

    panel = _DummySaverPanel(
        "Edges",
        {"threshold1": 50, "threshold2": 150, "output_mode": ["binary"]},
    )
    panel.last_roi = np.zeros((6, 8, 3), dtype=np.uint8)
    panel.last_roi[:, :] = (20, 90, 150)
    panel.last_mask = np.zeros((6, 8), dtype=np.uint8)
    panel.last_mask[1:5, 2:7] = 255
    voice_requests = []
    persisted_results = []
    autosave_snapshots = []
    panel.result_persisted = SimpleNamespace(emit=persisted_results.append)
    panel.mw = SimpleNamespace(
        screenshot_manager=SimpleNamespace(session_data_path=str(tmp_path)),
        selection_manager=_SelectionManager(),
        canvas_controller=SimpleNamespace(
            selection_subject=SimpleNamespace(id="1"),
            trigger_auto_save=lambda: autosave_snapshots.append(
                [entry.cv_run_id for entry in element.image_series]
            ),
            request_voice_annotation_for_action=lambda **kwargs: (
                voice_requests.append(kwargs) or True
            ),
        ),
    )

    save_preview_to_results(panel, object(), overwrite=False)

    assert len(element.image_series) == 1
    assert len(persisted_results) == 1
    assert persisted_results[0]["run_id"] == element.image_series[0].cv_run_id
    assert autosave_snapshots == [[element.image_series[0].cv_run_id]]
    entry = element.image_series[0]
    assert entry.annotation.startswith("cv_result")
    assert entry.output_kind == "mask"
    assert entry.annotation_target_id
    assert voice_requests
    assert voice_requests[0]["target_id"] == entry.annotation_target_id
    assert voice_requests[0]["target_kind"] == "image_series_entry"
    assert voice_requests[0]["action"] == "cv_result_saved"
    assert entry.cv_metadata["selected_output_modes"] == ["binary"]
    assert set(_cv_standard_asset_kinds(entry.cv_metadata)) == {"mask"}
    assert "standard_outputs" not in entry.cv_metadata
    assert "extra_outputs" not in entry.cv_metadata
    assert list(Path(entry.cv_metadata["artifact_root"]).rglob("cutout.png")) == []

    cards = build_image_series_cards(
        [entry], resolve_path=lambda value: str(value or "")
    )
    output_kinds = [tile["kind"] for tile in cards[0]["outputs"]]
    assert output_kinds == ["mask"]


def test_cv_saver_uses_preview_qimg_for_image_only_pipeline_result(tmp_path):
    from screen_selector.cv.results.cv_saver import _persist_cv_bundle_for_panel

    element = ScreenElement(
        x1=0,
        y1=0,
        x2=8,
        y2=6,
        id="1",
        name="Element",
        image_series=[],
        properties={},
    )

    class _SelectionManager:
        selected_element_id = "1"

        def get_element_by_id(self, element_id):
            if str(element_id or "") == "1":
                return element
            return None

    panel = _DummySaverPanel("Pipeline", {})
    panel.last_roi = np.zeros((6, 8, 3), dtype=np.uint8)
    panel.last_roi[:, :] = (20, 90, 150)
    panel.last_mask = None
    panel.last_metrics = {"runtime": "linear_pipeline"}
    panel._pipeline_frame = CVFrame(
        data={
            OUTPUT_SELECTION_METADATA_KEY: {
                "selected_output_modes": ["cutout"],
                "source": "linear_pipeline_step",
                "step_id": "gamma",
                "step_type": "preprocess_gamma",
            }
        }
    )
    panel.mw = SimpleNamespace(
        screenshot_manager=SimpleNamespace(session_data_path=str(tmp_path)),
        selection_manager=_SelectionManager(),
    )
    preview = QImage(8, 6, QImage.Format.Format_RGB888)
    preview.fill(QColor(250, 10, 20))

    metadata = _persist_cv_bundle_for_panel(
        panel,
        series_kind="cv_result",
        primary_output_kind="cutout",
        primary_preview_qimg=preview,
    )

    assert metadata is not None
    output_img = cv2.imread(str(metadata["primary_output_path"]), cv2.IMREAD_UNCHANGED)
    assert output_img is not None
    assert tuple(int(v) for v in output_img[0, 0, :3]) == (20, 10, 250)
    assert tuple(int(v) for v in output_img[0, 0, :3]) != (20, 90, 150)
    assert metadata["primary_output_source"] == "preview_primary_output"
    assert metadata["primary_output_role"] == "preview_primary_output"
    cutout_asset = _cv_asset_by_kind(metadata, "cutout")
    assert cutout_asset["role"] == "preview_primary_output"
    assert cutout_asset["metadata"]["output_source"] == "preview_qimg"


def test_append_image_to_element_series_uses_cv_metadata_assets(
    monkeypatch,
    tmp_path,
):
    from screen_selector.cv.results import cv_saver

    image_path = tmp_path / "mask.png"
    image_path.write_bytes(TEST_PNG_BYTES)
    monkeypatch.setattr(
        cv_saver,
        "register_region_from_image_file",
        lambda _path, kind="": SimpleNamespace(region_id=f"region:{kind}"),
    )
    refreshed = []
    dirty = []
    main_window = SimpleNamespace(
        info_panel_controller=SimpleNamespace(
            refresh_element_tree=lambda element_id: refreshed.append(element_id)
        ),
        mark_dirty=lambda: dirty.append(True),
    )
    element = ScreenElement(
        x1=0,
        y1=0,
        x2=8,
        y2=6,
        id="1",
        name="Element",
        image_series=[],
        properties={},
    )
    metadata = {
        "run_id": "run_assets",
        "primary_output_kind": "mask",
        "primary_output_artifact_ref": "outputs/mask.png",
        "assets": [
            _cv_output_asset("mask", "outputs/mask.png", str(image_path)),
        ],
    }

    entry = cv_saver.append_image_to_element_series(
        main_window,
        element,
        "",
        "cv_result",
        "cv_result",
        cv_metadata=metadata,
    )

    assert entry is element.image_series[0]
    assert entry.image_path == str(image_path)
    assert entry.cv_run_id == "run_assets"
    assert entry.artifact_ref == "outputs/mask.png"
    assert entry.output_kind == "mask"
    assert element.properties["primary_region_id"] == "region:cv_result"
    assert refreshed == ["1"]
    assert dirty == [True]
