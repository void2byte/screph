from __future__ import annotations

from types import SimpleNamespace

from screen_selector.cv.panel.context_adapters import DefaultCVPanelRecipePort
from screen_selector.cv.panel.context_ports import CVPanelInputSnapshot
from screen_selector.cv.result_store.execution_recipe import (
    CVExecutionRecipeGraph,
    CVExecutionRecipeNodeKind,
    CVRecipeInputSource,
)
from screen_selector.cv.results.cv_saver import (
    _augment_config_snapshot_context,
    _with_execution_recipe,
)
from screen_selector.cv.results.run_snapshot_builder import build_config_snapshot
from screen_selector.cv.result_store.store import save_result
from project_core.storage import ArtifactStore
from screen_selector.shared.selection_context import SelectionContextToken


def _panel():
    return SimpleNamespace(
        execution_context=SimpleNamespace(method_catalog_mode="general"),
        settings_manager=SimpleNamespace(
            get_setting=lambda key, default=None, **kwargs: default,
        ),
    )


def _source_snapshot() -> CVPanelInputSnapshot:
    import numpy as np

    return CVPanelInputSnapshot(
        image=np.zeros((8, 10, 3), dtype=np.uint8),
        rect=(0.0, 0.0, 10.0, 8.0),
        canonical_source_ref="recipe-source",
        source_revision=4,
        context_revision=6,
    )


def _ancestor_recipe() -> CVExecutionRecipeGraph:
    return DefaultCVPanelRecipePort().capture(
        panel=_panel(),
        input_snapshot=_source_snapshot(),
        mode="_PreprocessGamma",
        ui_mode="single_method",
        params={"gamma": 1.7},
        pipeline_json="",
        method_flow_json="",
        settings_snapshot={},
        recipe_id="working-a:applied:3",
        presentation=True,
    )


def _derived_snapshot() -> CVPanelInputSnapshot:
    import numpy as np

    ancestor = _ancestor_recipe()
    token = {
        "schema_version": "canvas-roi-input.v1",
        "canonical_source_ref": "recipe-source",
        "source_revision": 4,
        "context_revision": 6,
        "pane_id": "view_b",
        "presentation_id": "working-a",
        "presentation_kind": "processed_raster",
        "material_revision": 8,
        "applied_pipeline_revision": 3,
        "execution_recipe_hash": ancestor.recipe_hash,
        "material_kind": "image",
        "pixel_format": "rgba8",
        "geometry": [10, 8],
        "material_space": "canvas_image",
        "mapping_ref": "identity",
    }
    return CVPanelInputSnapshot(
        image=np.zeros((4, 5, 3), dtype=np.uint8),
        rect=(2.0, 1.0, 5.0, 4.0),
        canonical_source_ref="recipe-source",
        source_revision=4,
        context_revision=6,
        presentation_id="working-a",
        material_revision=8,
        applied_pipeline_revision=3,
        pane_id="view_b",
        roi_input_token=token,
        ancestor_execution_recipe=ancestor.to_dict(),
    )


def _main_recipe() -> CVExecutionRecipeGraph:
    return DefaultCVPanelRecipePort().capture(
        panel=_panel(),
        input_snapshot=_derived_snapshot(),
        mode="_PreprocessBrightnessContrast",
        ui_mode="single_method",
        params={"alpha": 1.25, "beta": 12},
        pipeline_json="",
        method_flow_json="",
        settings_snapshot={},
        recipe_id="main-roi:17",
        presentation=False,
    )


def test_composed_main_recipe_contains_applied_panel_crop_and_main_parameters():
    recipe = _main_recipe()
    node_by_id = {node.node_id: node for node in recipe.nodes}

    assert recipe.lineage.input_presentation_id == "working-a"
    assert recipe.lineage.input_material_revision == 8
    assert recipe.lineage.applied_pipeline_revision == 3
    assert recipe.inputs[0].source is CVRecipeInputSource.CANONICAL_SOURCE
    assert node_by_id["presentation.pipeline"].kind is (
        CVExecutionRecipeNodeKind.PRESENTATION_PIPELINE
    )
    assert node_by_id["presentation.pipeline"].steps[0].params == {"gamma": 1.7}
    assert node_by_id["roi_crop"].kind is CVExecutionRecipeNodeKind.ROI_CROP
    assert node_by_id["roi_crop"].params["rect"] == [2.0, 1.0, 5.0, 4.0]
    assert node_by_id["roi_crop"].params["input_token"]["pane_id"] == "view_b"
    assert node_by_id["main.pipeline"].steps[0].params == {
        "alpha": 1.25,
        "beta": 12,
    }
    assert recipe.execution_settings["ancestor_recipe_hash"] == (
        _ancestor_recipe().recipe_hash
    )
    assert recipe.reproducibility["status"] == "non_reproducible"
    assert recipe.reproducibility["catalog_identity"] == "unresolved"
    assert "catalog_identity_unresolved" in recipe.reproducibility["issues"]
    assert CVExecutionRecipeGraph.from_dict(recipe.to_dict()).recipe_hash == (
        recipe.recipe_hash
    )


def test_result_config_snapshot_persists_full_recipe_and_input_provenance():
    recipe = _main_recipe()
    token = dict(_derived_snapshot().roi_input_token)
    panel = SimpleNamespace(
        _last_execution_recipe_graph=recipe.to_dict(),
        _last_execution_recipe_hash=recipe.recipe_hash,
        _last_roi_input_token=token,
        _selection_context_status="current",
        current_selection_context_token=lambda: SelectionContextToken(
            element_id="roi",
            source_ref="recipe-source",
            source_revision=4,
            geometry_revision=6,
            frame_ref="presentation:working-a:material:8",
        ),
    )

    applied = _with_execution_recipe(panel, {"output_mode": "grayscale"})
    snapshot = build_config_snapshot(
        mode="_PreprocessBrightnessContrast",
        applied_config=applied,
    ).to_dict()
    snapshot = _augment_config_snapshot_context(panel, snapshot)

    persisted = CVExecutionRecipeGraph.from_dict(snapshot["execution_recipe_graph"])
    assert persisted.recipe_hash == recipe.recipe_hash
    assert persisted.nodes[1].steps[0].params == {"gamma": 1.7}
    assert snapshot["metadata"]["roi_input_provenance"]["presentation_id"] == (
        "working-a"
    )
    assert snapshot["metadata"]["execution_recipe_hash"] == recipe.recipe_hash


def test_main_presentation_input_without_ancestor_recipe_fails_closed():
    import numpy as np
    import pytest

    snapshot = CVPanelInputSnapshot(
        image=np.zeros((2, 2, 3), dtype=np.uint8),
        rect=(0.0, 0.0, 2.0, 2.0),
        canonical_source_ref="recipe-source",
        source_revision=4,
        context_revision=6,
        presentation_id="working-a",
        material_revision=8,
        applied_pipeline_revision=3,
    )
    with pytest.raises(ValueError, match="ancestor execution recipe"):
        DefaultCVPanelRecipePort().capture(
            panel=_panel(),
            input_snapshot=snapshot,
            mode="_PreprocessGamma",
            ui_mode="single_method",
            params={"gamma": 1.0},
            pipeline_json="",
            method_flow_json="",
            settings_snapshot={},
            recipe_id="main-roi:missing-ancestor",
            presentation=False,
        )


def test_processed_roi_result_file_contains_full_ancestor_crop_main_graph(tmp_path):
    import json
    import numpy as np

    recipe = _main_recipe()
    snapshot = build_config_snapshot(
        mode="_PreprocessBrightnessContrast",
        applied_config={"execution_recipe_graph": recipe.to_dict()},
    ).to_dict()
    saved = save_result(
        "derived",
        {"x": 2, "y": 1, "w": 5, "h": 4, "source_image_id": "canvas"},
        {
            "type": "preprocess_brightness_contrast",
            "mode_key": "_PreprocessBrightnessContrast",
        },
        np.ones((4, 5), dtype=np.uint8),
        None,
        {},
        config_snapshot=snapshot,
        session_dir=tmp_path,
    )

    run_record = json.loads(saved.meta_path.read_text(encoding="utf-8"))
    recipe_ref = run_record["artifacts"]["execution_recipe_ref"]
    persisted = ArtifactStore(tmp_path).load_json(recipe_ref)
    node_by_id = {node["node_id"]: node for node in persisted["nodes"]}
    assert node_by_id["presentation.pipeline"]["steps"][0]["params"] == {
        "gamma": 1.7
    }
    assert node_by_id["roi_crop"]["params"]["rect"] == [2.0, 1.0, 5.0, 4.0]
    assert node_by_id["main.pipeline"]["steps"][0]["params"] == {
        "alpha": 1.25,
        "beta": 12,
    }
    assert (
        run_record["cv_run"]["status"]
        == "completed_non_reproducible"
    )
