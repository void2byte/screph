from types import SimpleNamespace

import numpy as np
import pytest

from test_canvas_comparison_service import _Workspace, _Controller
from screen_selector.cv.frame_trials.comparison import TrialCanvasComparison
from screen_selector.cv.frame_trials.result_codec import TrialResult
from screen_selector.cv.methods.core.types import CVFrame
from screen_selector.selector.application.canvas.presentations.comparison_service import CanvasComparisonService


class Registry(_Controller):
    def assigned_panes(self, presentation):
        return tuple(pane for pane, assigned in self.assigned.items() if assigned == presentation)

    def remove(self, presentation):
        spec = self.specs.get(presentation)
        result = super().remove(presentation)
        if result and spec is not None:
            self.discard_artifact_material(spec.artifact_ref)
        return SimpleNamespace(ok=result)


def owner():
    workspace, registry = _Workspace(), Registry()
    registry.assigned["view_b"] = "source"
    registry.assigned["view_c"] = "source"
    service = CanvasComparisonService(workspace=workspace, presentation_controller=registry)
    window = SimpleNamespace(canvas_workspace=workspace, canvas_presentation_controller=registry,
                             canvas_comparison_service=service, canvas_controller=SimpleNamespace(source_revision=3, context_revision=4))
    image = np.arange(36, dtype=np.uint8).reshape(3, 4, 3)
    result = TrialResult(CVFrame(image=image), (), "hash", "Edges", "single_method", image)
    return SimpleNamespace(panel=SimpleNamespace(mw=window), selected_result=result, frame_index=0,
                           run_id="run1", _draft_generation=1, _run_generation=1, tr=lambda text: text,
                           manifest={"metadata": {"roi_rect": [2, 3, 4, 3], "draft_generation": 1},
                                     "frames": [{"frame_index": 0, "source": {"execution_recipe": {
                                         "lineage": {"canonical_source_ref": "actual-source"}}}}]})


def test_comparison_uses_readonly_owned_material_and_restores_workspace():
    control = owner()
    comparison = TrialCanvasComparison(control)
    comparison.set_enabled(True)
    registry, workspace = control.panel.mw.canvas_presentation_controller, control.panel.mw.canvas_workspace
    assert workspace.layout_mode == "split_vertical"
    assert registry.assignment("primary") == "source"
    material = next(iter(registry.materials.values()))
    assert not material.payload.flags.writeable
    comparison.retain_current()
    assert workspace.layout_mode == "three_pane"
    assert len(registry.materials) == 2
    control._draft_generation += 1
    comparison.show_current()
    assert len(registry.materials) == 2
    spec = registry.spec(registry.assignment("view_c"))
    assert "устаревшие" in spec.label and spec.provenance["recipe_stale"]
    assert spec.kind.value == "frozen_inspection" and not spec.provenance["promotion_allowed"]
    comparison.close()
    assert workspace.layout_mode == "single"
    assert not registry.materials
    assert not comparison.enabled


def test_comparison_does_not_overwrite_or_collapse_foreign_assignment():
    control = owner()
    comparison = TrialCanvasComparison(control)
    comparison.set_enabled(True)
    registry, workspace = control.panel.mw.canvas_presentation_controller, control.panel.mw.canvas_workspace
    registry.assign("view_b", "one")
    with pytest.raises(ValueError, match="Назначение"):
        comparison.show_current()
    comparison.clear()
    assert workspace.layout_mode == "split_vertical"
    assert registry.assignment("view_b") == "one"
    assert not registry.materials
