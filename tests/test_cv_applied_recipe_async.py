from types import SimpleNamespace

import pytest

from screen_selector.cv.result_store.execution_recipe import (
    CVExecutionLineage,
    CVExecutionRecipeGraph,
    CVExecutionRecipeInput,
    CVExecutionRecipeNode,
    CVExecutionRecipeNodeKind,
    CVExecutionRecipeStep,
    CVRecipeInputSource,
)
from screen_selector.cv.results import cv_saver


def _accepted_recipe_a() -> CVExecutionRecipeGraph:
    lineage = CVExecutionLineage("source:canvas", 1, 2)
    return CVExecutionRecipeGraph(
        recipe_id="request-a",
        cv_mode="Edges",
        lineage=lineage,
        inputs=(
            CVExecutionRecipeInput(
                "input",
                CVRecipeInputSource.CANONICAL_SOURCE,
                "image",
                "source:canvas",
                1,
                2,
                pixel_format="uint8x3",
                color_space="bgr",
                shape=(10, 12, 3),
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
                CVExecutionRecipeNodeKind.METHOD,
                ("source",),
                (
                    CVExecutionRecipeStep(
                        "a-step",
                        "canny",
                        {
                            "threshold1": 25,
                            "threshold2": 75,
                            "output_mode": ["binary"],
                        },
                        settings_scope="declared_none",
                    ),
                ),
                output_kind="mask",
            ),
        ),
        reproducibility={
            "status": "reproducible",
            "settings_scope": "descriptor_declared",
            "catalog_identity": "test-catalog:sha256:resolved",
            "issues": [],
        },
    )


def test_saver_persists_accepted_recipe_a_after_ui_changes_to_draft_b(monkeypatch):
    recipe_a = _accepted_recipe_a()

    class _DraftBEditor:
        def set_mode(self, _mode):
            raise AssertionError("the saver must not read draft-B widgets")

        def get_params(self):
            raise AssertionError("the saver must not read draft-B widgets")

    panel = SimpleNamespace(
        method_params_editor=_DraftBEditor(),
        last_metrics={},
        _last_execution_recipe_graph=recipe_a.to_dict(),
        _last_execution_recipe_hash=recipe_a.recipe_hash,
        _last_roi_input_token={},
        _selection_context_status="current",
        current_selection_context_token=lambda: SimpleNamespace(
            to_dict=lambda: {"source_ref": "source:canvas", "frame_ref": "frame:1"}
        ),
    )
    monkeypatch.setattr(
        cv_saver,
        "get_current_algo_mode_key",
        lambda _panel: "Threshold",
    )

    payload = cv_saver._build_structured_cv_metadata(
        panel,
        "cv_mask",
        "accepted result",
        None,
    )

    assert payload["mode"] == "Edges"
    assert payload["selected_output_modes"] == ["binary"]
    assert payload["applied_config"]["threshold1"] == 25
    assert "threshold" not in payload["applied_config"]
    snapshot = payload["config_snapshot"]
    assert snapshot["single_method_params"]["threshold1"] == 25
    assert snapshot["execution_recipe_hash"] == recipe_a.recipe_hash
    assert snapshot["reproducibility_status"] == "reproducible"


def test_new_panel_result_without_accepted_recipe_fails_closed(monkeypatch):
    panel = SimpleNamespace(
        last_metrics={},
        method_params_editor=SimpleNamespace(
            set_mode=lambda _mode: None,
            get_params=lambda: {"threshold1": 99},
        ),
    )
    monkeypatch.setattr(
        cv_saver,
        "get_current_algo_mode_key",
        lambda _panel: "Edges",
    )

    with pytest.raises(RuntimeError, match="cannot be saved"):
        cv_saver._build_structured_cv_metadata(
            panel,
            "cv_mask",
            "must fail",
            None,
        )
