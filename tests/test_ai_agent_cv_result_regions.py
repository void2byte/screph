"""Only published CV detections may become one reversible Canvas region batch."""

from types import SimpleNamespace

import numpy as np
from screen_selector.cv.methods.core.types import CVFrame

from ai_agent.adapters import cv_result_regions
from ai_agent.adapters.cv_transactions import CVPreviewTransactions
from ai_agent.adapters.cv_workflow import cv_workflow_specs
from ai_agent.contracts import ActionRequest, ActionStatus
from tests.test_ai_agent_canvas_frames import frame_owner as frame_owner_fixture
from tests.test_ai_agent_element_commands import commands as commands_fixture


commands = commands_fixture
frame_owner = frame_owner_fixture


def _owner(commands, monkeypatch):
    canvas = commands.canvas
    source = canvas.image_source
    frame = CVFrame.from_roi_image(
        np.zeros((source.height, source.width, 3), dtype=np.uint8),
        source_identity={"canonical_source_ref": source.source_ref,
                         "source_revision": canvas.source_revision},
    )
    frame.detections = [
        {"bbox": [1, 1, 4, 3], "label": "region", "score": 0.9, "text": "found"},
        {"bbox": [4, 1, 6, 4], "label": "region", "score": 0.8},
    ]
    frame.elements = [{"bbox": [1, 0, 5, 2], "bbox_format": "xyxy", "role": "separator",
                       "source": "line_rect_layout", "label": "separator", "score": 0.75}]
    recipe = SimpleNamespace(lineage=SimpleNamespace(
        canonical_source_ref=source.source_ref, source_revision=canvas.source_revision))
    request = SimpleNamespace(roi_rect=(0, 0, source.width, source.height),
                              execution_recipe=lambda: recipe,
                              execution_recipe_hash="recipe-sha")
    run = SimpleNamespace(state="completed", request=request, runtime_job_id="runtime-job",
                          frame_owner=frame, input_token={
                              "presentation_kind": "source", "mapping_ref": "identity",
                              "canonical_source_sha256": "sha256:" + source.context.source_image_sha256.removeprefix("sha256:")})
    panel = SimpleNamespace(canvas_controller=canvas, _last_result_frame=frame)
    monkeypatch.setattr(cv_result_regions, "_published_run",
                        lambda _panel, _runs, _current, _job: (run, frame))
    actions = cv_result_regions.CVResultRegionActions(panel, CVPreviewTransactions(),
                                                     {"job": run}, lambda _run: True)
    spec = next(spec for spec in cv_workflow_specs() if spec.kind == "cv.apply_result_regions")
    args = {"job_id": "job", "expected_canvas_revision": commands.service.capture_turn_revision().digest,
            "regions": [{"candidate_kind": "detection", "candidate_index": 0, "name": "Located region"},
                        {"candidate_kind": "element", "candidate_index": 0, "name": "Separator"}]}
    return actions, spec, args, frame


def test_cv_result_regions_are_one_canvas_undo_and_redo(commands, frame_owner, monkeypatch):
    actions, spec, args, _frame = _owner(commands, monkeypatch)
    before = set(commands.canvas.elements_cache)
    preview = actions.dispatch(ActionRequest(spec.kind, args), spec, ActionStatus.PREVIEW)
    assert preview.status is ActionStatus.PREVIEW
    assert set(commands.canvas.elements_cache) == before
    applied = actions.dispatch(ActionRequest(spec.kind, args, confirmed=True,
                                             preview_token=preview.preview_token),
                               spec, ActionStatus.APPLIED)
    assert applied.status is ActionStatus.APPLIED, applied
    ids = applied.output_payload["created_ids"]
    assert len(ids) == 2 and commands.history.stack.count() == 1
    assert commands.canvas.elements_cache[ids[0]].geometry_v1.bounds.as_tuple() == (1, 1, 4, 3)
    assert commands.canvas.elements_cache[ids[0]].properties["cv_result_region"]["run_id"] == "runtime-job"
    assert commands.canvas.elements_cache[ids[1]].properties["cv_result_region"]["role"] == "separator"
    assert commands.canvas.elements_cache[ids[1]].properties["cv_result_region"]["candidate_kind"] == "element"
    assert commands.history.undo().ok
    assert set(commands.canvas.elements_cache) == before
    assert commands.history.redo().ok
    assert set(ids).issubset(commands.canvas.elements_cache)


def test_cv_result_regions_rejects_stale_canvas_and_detection_tampering(commands, frame_owner, monkeypatch):
    actions, spec, args, frame = _owner(commands, monkeypatch)
    preview = actions.dispatch(ActionRequest(spec.kind, args), spec, ActionStatus.PREVIEW)
    frame.detections[0]["bbox"] = [0, 0, 7, 5]
    applied = actions.dispatch(ActionRequest(spec.kind, args, confirmed=True,
                                             preview_token=preview.preview_token),
                               spec, ActionStatus.APPLIED)
    assert applied.status is ActionStatus.BLOCKED
    assert commands.history.stack.count() == 0

    args["expected_canvas_revision"] = "0" * 64
    stale = actions.dispatch(ActionRequest(spec.kind, args), spec, ActionStatus.PREVIEW)
    assert stale.status is ActionStatus.BLOCKED
