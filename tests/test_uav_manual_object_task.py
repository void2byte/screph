"""Headless task contract plus project-only dialog -> real runner checks."""

from dataclasses import replace
from types import SimpleNamespace

import numpy as np
import pytest

from screen_selector.cv.uav.domain.sources import UavFrameInput, UavSourceBundle
from screen_selector.cv.uav.manual_object_task import make_manual_object_task


ROI = {"x": 20, "y": 16, "width": 36, "height": 24}


def _input():
    frame = UavFrameInput("scene", np.zeros((64, 96, 3), np.uint8), frame_id="frame-7")
    source = UavSourceBundle("scene", media_refs=("scene",))
    return frame, source


def _task(frame, source, roi):
    return make_manual_object_task(frame, source, roi, task_id="manual-test", goal="Objects")


def test_manual_task_keeps_source_identity_and_exact_roi():
    frame, source = _input()
    roi = dict(ROI)
    before = frame.provenance()
    task = _task(frame, source, roi)
    assert task.source_ref == "scene" and task.source_bundle is source
    assert task.target_type == "OBJECT_CANDIDATE"
    assert task.roi == {"space": "frame_px", **ROI}
    assert task.temporal_frame_pair is None
    roi["x"] = 0
    assert task.roi["x"] == 20 and frame.provenance() == before
    assert not frame.image.flags.writeable and np.count_nonzero(frame.image) == 0


@pytest.mark.parametrize("change", [
    {"x": -1}, {"y": -1}, {"width": 0}, {"height": 0},
    {"x": 80}, {"y": 60}, {"width": 1.5}, {"x": True}, {"space": "roi_px"},
])
def test_manual_task_rejects_invalid_roi_without_clamping(change):
    frame, source = _input()
    roi = {**ROI, **change}
    before = dict(roi)
    with pytest.raises(ValueError, match="uav_manual_object_roi_invalid"):
        _task(frame, source, roi)
    assert roi == before


@pytest.mark.parametrize("shape,dtype", [((64, 96), np.uint8), ((64, 96, 4), np.uint8),
                                          ((64, 96, 3), np.float32)])
def test_manual_task_rejects_non_rgb_input(shape, dtype):
    _, source = _input()
    frame = UavFrameInput("scene", np.zeros(shape, dtype))
    with pytest.raises(ValueError, match="uav_manual_object_source_invalid"):
        _task(frame, source, ROI)


@pytest.mark.parametrize("change", [{"media_refs": ("other",)}, {"source_kind": "video_file"}])
def test_manual_task_cannot_borrow_another_source_contract(change):
    frame, source = _input()
    with pytest.raises(ValueError, match="uav_manual_object_source_invalid"):
        _task(frame, replace(source, **change), ROI)


def _workspace(qtbot, tmp_path, monkeypatch, *, positive=True):
    import cv2
    from screen_selector.cv.panel import uav_workspace as module
    from screen_selector.cv.uav.sources.importer import UavSourceImportResult

    errors = []
    monkeypatch.setattr(module, "_show_uav_workspace_error", lambda *args: errors.append(args))
    monkeypatch.setattr(module.notifications, "warning", lambda *args: errors.append(args))
    image = np.zeros((64, 96, 3), np.uint8)
    image[1:8, 70:80] = 255  # Distractor outside the requested ROI.
    if positive:
        image[22:34, 28:48] = (240, 245, 250)
    path = tmp_path / "scene.png"
    assert cv2.imwrite(str(path), image)
    # Explicit settings facade; keep the real cv_app_mode_for_panel resolver.
    settings = SimpleNamespace(get_setting=lambda key, default=None, **kwargs: (
        "uav" if key == "cv.app_mode" else default
    ))
    panel = SimpleNamespace(settings_manager=settings)
    workspace = module.UavCvWorkspace(panel)
    qtbot.addWidget(workspace)
    panel.uav_cv_workspace = workspace
    # Only the native file chooser is replaced; the import button/path is real.
    monkeypatch.setattr(module.QFileDialog, "getOpenFileName", lambda *a, **k: (str(path), ""))
    workspace.import_source_file_btn.click()
    assert not errors
    imported = panel.uav_cv_source_import
    assert isinstance(imported, UavSourceImportResult)
    assert imported.source_bundle.source_kind == "image_file"
    assert imported.source_bundle.media_refs == ("scene",)
    assert imported.inputs is panel.uav_cv_input_bundle
    frame = imported.inputs.get("scene")
    assert frame is not None and frame.frame_id == "scene"
    np.testing.assert_array_equal(frame.image, image)  # Importer retains BGR order.
    assert module.cv_app_mode_for_panel(panel).value == "uav"
    assert getattr(panel, "uav_cv_plan", None) is None
    return module, panel, workspace, errors


def _fill_and_accept(dialog):
    from PySide6.QtWidgets import QDialogButtonBox

    assert dialog.fields["threshold"].minimum() == 1
    for key, value in {**ROI, "threshold": 200, "min_area": 1}.items():
        dialog.fields[key].setValue(value)
    dialog.buttons.button(QDialogButtonBox.StandardButton.Ok).click()
    assert dialog.result() == dialog.DialogCode.Accepted
    assert dialog.task_card is not None
    return dialog.result()


@pytest.mark.parametrize("positive", [True, False])
def test_project_manual_button_to_real_runner_and_candidates(qtbot, tmp_path, monkeypatch, positive):
    from screen_selector.cv.panel.uav_object_task_dialog import UavObjectTaskDialog
    from screen_selector.cv.uav.domain.markup import map_uav_run_to_markup_refs
    from screen_selector.cv.uav.domain.runs import UavCvRun

    module, panel, workspace, errors = _workspace(qtbot, tmp_path, monkeypatch, positive=positive)
    # Only modal waiting is replaced. Actual fields, signals and accept run.
    monkeypatch.setattr(UavObjectTaskDialog, "exec", _fill_and_accept)
    workspace.create_object_task_btn.click()
    assert not errors
    plan = panel.uav_cv_plan
    frame = panel.uav_cv_input_bundle.get("scene")
    before_pixels = frame.image.copy()
    assert plan.source_bundle is panel.uav_cv_source_import.source_bundle
    assert plan.actions[0].source_ref == "scene"
    assert plan.metadata["preset_id"] == "detect_objects_in_frame"
    assert plan.actions[0].roi == {"space": "frame_px", **ROI}
    assert [s.step_type for s in plan.actions[0].steps] == [
        "uav_roi_extract", "detect_objects", "map_to_markup",
    ]
    assert plan.actions[0].steps[0].params == ROI
    params = plan.actions[0].steps[1].params
    assert params["backend"] == "threshold_blobs" and params["classes"] == "object"
    assert params["threshold"] == 200 and params["min_area"] == 1
    assert not getattr(panel, "uav_cv_run", None)
    result = module.run_uav_cv_plan(panel)  # Real runner; not Qt job dispatch.
    assert result["status"] == "completed" and not result["diagnostics"]
    action_output = result["outputs"][plan.actions[0].action_id]
    assert action_output["source"]["source_ref"] == "scene"
    assert action_output["source"]["content_hash"] == frame.content_hash
    refs = map_uav_run_to_markup_refs(UavCvRun.from_dict(result)).refs
    assert len(refs) == int(positive)
    if positive:
        assert refs[0].type_id == "OBJECT_CANDIDATE"
        assert refs[0].geometry["bbox"] == {"x": 28, "y": 22, "width": 20, "height": 12}
    workspace.explain_markup_links_btn.click()
    assert not errors
    assert panel.uav_cv_markup_links["candidate_count"] == int(positive)
    assert not getattr(panel, "uav_cv_review_decision", None)
    assert not getattr(panel, "uav_cv_markup_promotion_patch", None)
    assert not getattr(panel, "uav_cv_stored_run", None)
    np.testing.assert_array_equal(frame.image, before_pixels)


def test_project_cancel_preserves_plan_and_transient_state(qtbot, tmp_path, monkeypatch):
    from screen_selector.cv.panel.uav_object_task_dialog import UavObjectTaskDialog

    _, panel, workspace, errors = _workspace(qtbot, tmp_path, monkeypatch)
    monkeypatch.setattr(UavObjectTaskDialog, "exec", _fill_and_accept)
    workspace.create_object_task_btn.click()
    assert not errors
    plan = panel.uav_cv_plan
    preview = {"state": "keep"}
    panel.uav_cv_plan_dry_run_preview = preview

    def cancel(dialog):
        from PySide6.QtWidgets import QDialogButtonBox

        dialog.fields["x"].setValue(5)
        dialog.buttons.button(QDialogButtonBox.StandardButton.Cancel).click()
        return dialog.result()

    monkeypatch.setattr(UavObjectTaskDialog, "exec", cancel)
    workspace.create_object_task_btn.click()
    assert not errors
    assert panel.uav_cv_plan is plan and panel.uav_cv_plan_dry_run_preview is preview


def test_project_replaced_input_blocks_publication(qtbot, tmp_path, monkeypatch):
    from screen_selector.cv.panel.uav_object_task_dialog import UavObjectTaskDialog

    module, panel, workspace, errors = _workspace(qtbot, tmp_path, monkeypatch)

    def replace_input(dialog):
        result = _fill_and_accept(dialog)
        module.import_uav_source_file(panel, tmp_path / "scene.png")
        return result

    monkeypatch.setattr(UavObjectTaskDialog, "exec", replace_input)
    workspace.create_object_task_btn.click()
    assert len(errors) == 1 and isinstance(errors[0][-1], ValueError)
    assert getattr(panel, "uav_cv_plan", None) is None
