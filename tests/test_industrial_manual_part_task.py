"""One usable, bounded Industrial task from Selector pixels and ROI."""

from __future__ import annotations

from types import SimpleNamespace

import numpy as np
import pytest

from screen_selector.cv.panel.context_ports import CVPanelInputSnapshot


def _snapshots(*, source_ref="source", changed=False):
    image = np.zeros((80, 100, 3), dtype=np.uint8)
    for x, y, w, h in ((25, 20, 9, 8), (45, 30, 11, 9), (70, 48, 7, 10)):
        image[y:y+h, x:x+w] = 255
    if changed:
        image[30:39, 45:56] = 0
    fields = {"canonical_source_ref": source_ref, "source_revision": 1,
              "context_revision": 1}
    full = CVPanelInputSnapshot(image, (0, 0, 100, 80), **fields)
    selected = CVPanelInputSnapshot(
        image[10:70, 15:90].copy(), (15, 10, 75, 60), **fields,
        selection_geometry={"type": "rect"},
    )
    return full, selected


def test_manual_part_task_runs_real_preset_with_global_roi_and_source_binding(tmp_path):
    from screen_selector.cv.industrial.manual_part_task import (
        prepare_manual_part_task, verify_manual_part_source,
    )
    from screen_selector.cv.industrial.run_service import (
        IndustrialRunRequest, IndustrialStoreConfig, execute_industrial_run_request,
        load_latest_industrial_run,
    )

    full, selected = _snapshots()
    task = prepare_manual_part_task(full, selected)
    assert task.plan.actions[0].roi == {
        "space": "image_px", "x": 15, "y": 10, "w": 75, "h": 60,
    }
    assert len(task.dry_run.payload["candidates"]) == 3
    assert sorted(
        (candidate["geometry"]["bbox"]["x"], candidate["geometry"]["bbox"]["y"])
        for candidate in task.dry_run.payload["candidates"]
    ) == [(25.0, 20.0), (45.0, 30.0), (70.0, 48.0)]
    assert all(
        candidate["geometry"]["space"] == "image_px"
        for candidate in task.dry_run.payload["candidates"]
    )
    assert task.inputs.frames[0].image.shape[:2] == (80, 100)
    verify_manual_part_source(task.plan, full)
    with pytest.raises(ValueError, match="source pixels changed"):
        verify_manual_part_source(task.plan, _snapshots(changed=True)[0])
    with pytest.raises(ValueError, match="source changed"):
        verify_manual_part_source(task.plan, _snapshots(source_ref="other")[0])

    config = IndustrialStoreConfig.create(tmp_path, "industrial_session")
    execution = execute_industrial_run_request(IndustrialRunRequest(
        task.plan, task.inputs, "manual_part_run", store_config=config,
    ))
    assert execution.result.run.status == "completed"
    assert execution.stored_run is not None
    loaded = load_latest_industrial_run(config)
    assert loaded.plan["metadata"]["selector_source_binding"] == task.plan.metadata[
        "selector_source_binding"
    ]
    assert len(loaded.markup_refs["refs"]) == 3
    assert sorted(
        (candidate["geometry"]["bbox"]["x"], candidate["geometry"]["bbox"]["y"])
        for candidate in loaded.markup_refs["refs"]
    ) == [(25.0, 20.0), (45.0, 30.0), (70.0, 48.0)]
    from screen_selector.cv.industrial.domain.markup import IndustrialMarkupRef
    from screen_selector.cv.industrial.domain.promotion import (
        promote_industrial_markup_ref_to_canonical_markup,
    )
    from screen_selector.cv.industrial.domain.review import IndustrialReviewDecision

    candidate = next(
        item for item in loaded.markup_refs["refs"]
        if item["geometry"]["bbox"]["x"] == 45.0
    )
    review = IndustrialReviewDecision(
        decision_id="accept_b", run_id="manual_part_run", decision="accepted",
        artifact_ref=loaded.stored_run["markup_refs_ref"],
        markup_candidate_id=candidate["markup_candidate_id"],
    )
    target = promote_industrial_markup_ref_to_canonical_markup(
        IndustrialMarkupRef.from_dict(candidate), review,
    ).element
    assert (target.x1, target.y1, target.width, target.height) == (45, 30, 11, 9)


@pytest.mark.parametrize("bad_roi", [(-1, 10, 75, 60), (15, 10, 0, 60), (90, 10, 75, 60)])
def test_manual_part_task_rejects_invalid_roi(bad_roi):
    from screen_selector.cv.industrial.manual_part_task import prepare_manual_part_task

    full, selected = _snapshots()
    selected = CVPanelInputSnapshot(
        selected.image, bad_roi, canonical_source_ref=selected.canonical_source_ref,
        source_revision=1, context_revision=1,
    )
    with pytest.raises(ValueError, match="Industrial ROI"):
        prepare_manual_part_task(full, selected)


def test_industrial_measurement_mapping_rejects_non_translation_transform():
    from screen_selector.cv.industrial.domain.markup import _measurement_geometry

    with pytest.raises(ValueError, match="translation-only"):
        _measurement_geometry(
            {"kind": "contour", "space": "current_px",
             "bbox_px": {"x": 1, "y": 2, "width": 3, "height": 4}},
            spatial={"current_to_base": [[0, -1, 20], [1, 0, 10], [0, 0, 1]]},
        )


def test_manual_part_workspace_buttons_publish_only_valid_task(qtbot, tmp_path, monkeypatch):
    from screen_selector.cv.panel import industrial_workspace as module

    full, selected = _snapshots()
    source = SimpleNamespace(
        capture_selected_roi=lambda _panel: selected,
        capture_full_image=lambda _panel: full,
    )
    settings = SimpleNamespace(get_setting=lambda key, default=None, **_kw: (
        "industrial" if key == "cv.app_mode" else default
    ))
    panel = SimpleNamespace(
        settings_manager=settings,
        context_ports=SimpleNamespace(input=source),
    )
    errors = []
    monkeypatch.setattr(module, "_show_industrial_workspace_error", lambda *a: errors.append(a))
    workspace = module.IndustrialCvWorkspace(panel)
    qtbot.addWidget(workspace)
    panel.industrial_cv_workspace = workspace
    assert workspace.prepare_part_task_from_panel() is not None
    assert len(panel.industrial_cv_plan_dry_run_preview["candidates"]) == 3
    assert not workspace.run_plan_btn.isEnabled()  # Evidence store is required.
    monkeypatch.setattr(
        module.QFileDialog, "getExistingDirectory", lambda *a: str(tmp_path)
    )
    assert workspace.choose_evidence_folder_from_panel() == str(tmp_path)
    assert workspace.run_plan_btn.isEnabled()
    assert panel.industrial_cv_session_id == "industrial_session"
    assert not errors
    assert module._industrial_run_request(panel).run_id != module._industrial_run_request(panel).run_id
    workspace.run_plan_btn.click()
    qtbot.waitUntil(
        lambda: bool(getattr(panel, "industrial_cv_run", {}).get("run_id")),
        timeout=5000,
    )
    assert panel.industrial_cv_run["status"] == "completed"
    assert len(panel.industrial_cv_markup_refs["refs"]) == 3
    assert not errors
    unrelated = tmp_path / "unrelated"
    unrelated.mkdir()
    (unrelated / "notes.txt").write_text("do not reuse", encoding="utf-8")
    monkeypatch.setattr(
        module.QFileDialog, "getExistingDirectory", lambda *a: str(unrelated)
    )
    assert workspace.choose_evidence_folder_from_panel() is None
    assert panel.industrial_cv_store_root == str(tmp_path)
    assert (unrelated / "notes.txt").read_text(encoding="utf-8") == "do not reuse"
    assert len(errors) == 1
    source.capture_full_image = lambda _panel: _snapshots(changed=True)[0]
    with pytest.raises(ValueError, match="source pixels changed"):
        module._industrial_run_request(panel)
