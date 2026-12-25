from __future__ import annotations

from types import SimpleNamespace

import numpy as np
from PySide6.QtCore import QRectF

from screen_selector.cv.history import integration
from screen_selector.cv.history.manager import HistoryManager, HistoryState
from screen_selector.cv.result_store.execution_recipe import (
    CVExecutionLineage,
    CVExecutionRecipeBuilder,
    CVExecutionRecipeInput,
    CVRecipeInputSource,
)
from screen_selector.shared.selection_context import SelectionContextToken


class _Preview:
    def pixmap(self):
        return None

    def setPixmap(self, _value):
        pass

    def width(self):
        return 120

    def height(self):
        return 80


class _Metrics:
    def setText(self, value):
        self.text = value


def _panel():
    context = SelectionContextToken(
        project_ref="project",
        element_id="roi",
        geometry_revision=7,
        source_revision=3,
        source_ref="source",
        frame_ref="presentation:working-a:material:8:applied:3:pane:view_b",
    )
    selection = SimpleNamespace(selected_element_id="roi")
    recipe_input = CVExecutionRecipeInput(
        input_id="input",
        source=CVRecipeInputSource.CANONICAL_SOURCE,
        data_kind="image",
        source_ref="source",
        source_revision=3,
        context_revision=7,
    )
    recipe = CVExecutionRecipeBuilder(
        descriptor_resolver=lambda _key: None,
        params_normalizer=lambda _key, params: dict(params),
    ).build_identity(
        recipe_id="main-roi:1",
        cv_mode="general",
        lineage=CVExecutionLineage("source", 3, 7),
        input_contract=recipe_input,
    )
    return SimpleNamespace(
        mw=SimpleNamespace(selection_manager=selection, canvas_controller=None),
        _history_manager=HistoryManager(),
        current_selection_context_token=lambda: context,
        last_mask=np.full((2, 3), 255, dtype=np.uint8),
        last_contours=None,
        last_metrics={"coverage": 1.0},
        last_roi=np.full((2, 3, 3), 20, dtype=np.uint8),
        last_roi_rect=QRectF(1, 2, 3, 2),
        last_detections=None,
        last_elements=None,
        last_text=None,
        _pipeline_step_previews=[],
        _pipeline_frame=None,
        _last_roi_input_token={
            "presentation_id": "working-a",
            "pane_id": "view_b",
            "material_revision": 8,
            "applied_pipeline_revision": 3,
        },
        _last_execution_recipe_graph=recipe.to_dict(),
        _last_execution_recipe_hash=recipe.recipe_hash,
        preview=_Preview(),
        metrics_label=_Metrics(),
        selection_context_status_label=None,
        preview_outputs_bar=None,
    )


def test_history_push_and_restore_preserve_presentation_provenance_and_recipe(
    monkeypatch,
):
    panel = _panel()
    monkeypatch.setattr(integration, "get_current_algo_mode_key", lambda _panel: "Edges")
    monkeypatch.setattr(integration, "set_current_algo_mode", lambda *_args: True)

    integration.save_to_history(panel)

    assert panel._history_manager.size == 1
    state = panel._history_manager.get_current()
    assert state.input_provenance["presentation_id"] == "working-a"
    assert state.execution_recipe["nodes"][-1]["node_id"] == "identity"
    assert state.execution_recipe_hash == state.execution_recipe["recipe_hash"]
    assert state.context_token["frame_ref"].startswith("presentation:working-a")

    panel._last_roi_input_token = {}
    panel._last_execution_recipe_graph = {}
    panel._last_execution_recipe_hash = ""
    integration._restore_state(panel, state)

    assert panel._last_roi_input_token["material_revision"] == 8
    assert panel._last_execution_recipe_graph["recipe_id"] == "main-roi:1"
    assert panel._last_execution_recipe_hash == state.execution_recipe_hash


def test_legacy_source_history_state_remains_context_compatible():
    manager = HistoryManager()
    source_context = SelectionContextToken(
        project_ref="project",
        element_id="roi",
        geometry_revision=7,
        source_revision=3,
        source_ref="source",
    )
    legacy = HistoryState(
        mode="Edges",
        selection_element_id="roi",
        context_token=source_context.to_dict(),
    )
    manager.push(legacy)

    assert manager.restore_latest_for_context(source_context) is legacy
    assert legacy.input_provenance == {}
    assert legacy.execution_recipe == {}
    assert legacy.execution_recipe_hash == ""


def test_processed_and_source_histories_do_not_cross_restore():
    manager = HistoryManager()
    source = SelectionContextToken(
        element_id="roi",
        source_revision=3,
        source_ref="source",
        geometry_revision=7,
    )
    processed = SelectionContextToken(
        element_id="roi",
        source_revision=3,
        source_ref="source",
        geometry_revision=7,
        frame_ref="presentation:working-a:material:8",
    )
    source_state = HistoryState(
        mode="Edges", selection_element_id="roi", context_token=source.to_dict()
    )
    processed_state = HistoryState(
        mode="Color",
        selection_element_id="roi",
        context_token=processed.to_dict(),
        input_provenance={"presentation_id": "working-a"},
    )
    manager.push(source_state)
    manager.push(processed_state)

    assert manager.restore_latest_for_context(source) is source_state
    assert manager.restore_latest_for_context(processed) is processed_state
