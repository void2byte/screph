from __future__ import annotations

from types import SimpleNamespace
import threading

import numpy as np
from PySide6.QtWidgets import QApplication

from screen_selector.cv.panel.uav_workspace import (
    UavCvWorkspace,
    uav_workspace_snapshot,
)
from screen_selector.cv.panel.uav_workspace_jobs import UavWorkspaceJobResult
from screen_selector.cv.uav.domain.sources import UavInputBundle
from screen_selector.cv.uav.domain.task_card import UavTaskCard
from screen_selector.cv.uav.dry_run import run_uav_plan_dry_run
from screen_selector.cv.uav.planning.presets import build_uav_preset

_APP = QApplication.instance() or QApplication([])


def _panel_with_dry_run() -> SimpleNamespace:
    image = np.zeros((64, 96, 3), dtype=np.uint8)
    image[18:34, 22:46] = 255
    inputs = UavInputBundle.from_frames({"frame": image})
    card = UavTaskCard.from_dict(
        {
            "task_id": "uav_preview",
            "source_ref": "frame",
            "goal": "Sensitive task text must not enter the bounded plan diff.",
            "target_type": "VEHICLE",
            "roi": {
                "space": "frame_px",
                "x": 20,
                "y": 15,
                "width": 32,
                "height": 24,
            },
        }
    )
    plan = build_uav_preset(
        card,
        preset_id="detect_objects_in_frame",
        options={
            "params": {
                "detect_objects": {"threshold": 100, "min_area": 10},
            }
        },
    )
    plan_payload = plan.to_dict()
    plan_payload["metadata"] = {
        **plan_payload["metadata"],
        "task_card": card.to_dict(),
        "preset_selection": {
            "state": "selected",
            "confidence": "high",
            "selected_preset_id": "detect_objects_in_frame",
        },
    }
    dry_run = run_uav_plan_dry_run(
        type(plan).from_dict(plan_payload),
        inputs,
        task_card=card.to_dict(),
        preset={"preset_id": "detect_objects_in_frame"},
    ).to_dict()
    return SimpleNamespace(
        uav_cv_input_bundle=inputs,
        uav_cv_plan_dry_run_preview=dry_run,
    )


def _panel_with_change_dry_run() -> SimpleNamespace:
    reference = np.zeros((64, 96, 3), dtype=np.uint8)
    current = reference.copy()
    current[18:34, 22:46] = 255
    inputs = UavInputBundle.from_frames(
        {"current": current, "reference": reference},
        timestamps_ms={"reference": 1000.0, "current": 1250.0},
    )
    card = UavTaskCard.from_dict(
        {
            "task_id": "uav_change_preview",
            "source_ref": "current",
            "goal": "Find changed regions.",
            "target_type": "CHANGE_REGION",
            "source_bundle": {
                "source_id": "pair",
                "source_kind": "frame_sequence",
                "media_refs": ["reference", "current"],
            },
            "temporal_frame_pair": {
                "reference_frame_ref": "reference",
                "current_frame_ref": "current",
                "reference_timestamp_ms": 1000.0,
                "current_timestamp_ms": 1250.0,
            },
            "roi": {
                "space": "frame_px",
                "x": 20,
                "y": 15,
                "width": 32,
                "height": 24,
            },
        }
    )
    plan = build_uav_preset(
        card,
        preset_id="detect_change_region_pair",
        options={
            "params": {
                "detect_changes": {"histogram_correlation_max": 1.0},
            }
        },
    )
    dry_run = run_uav_plan_dry_run(
        plan,
        inputs,
        task_card=card.to_dict(),
        preset={"preset_id": "detect_change_region_pair"},
    ).to_dict()
    return SimpleNamespace(
        uav_cv_input_bundle=inputs,
        uav_cv_plan_dry_run_preview=dry_run,
    )


def test_uav_workspace_snapshot_exposes_transient_candidate_and_bounded_diff() -> None:
    panel = _panel_with_dry_run()

    snapshot = uav_workspace_snapshot(panel)

    assert snapshot["plan_dry_run"]["state"] == "ready"
    assert snapshot["plan_dry_run_diff"]["state"] == "create"
    assert snapshot["plan_dry_run_diff"]["parameter_change_count"] > 0
    assert "Sensitive task text" not in repr(snapshot["plan_dry_run_diff"])
    preview = snapshot["plan_dry_run_source_preview"]
    assert preview["available"] is True
    assert preview["source_ref"] == "frame"
    assert preview["roi_bounds"] == {
        "x": 20.0,
        "y": 15.0,
        "width": 32.0,
        "height": 24.0,
    }
    assert preview["candidate_bounds"] == {
        "x": 22.0,
        "y": 18.0,
        "width": 24.0,
        "height": 16.0,
    }


def test_uav_workspace_renders_transient_candidate_without_review_authority() -> None:
    panel = _panel_with_dry_run()
    workspace = UavCvWorkspace(panel)

    try:
        snapshot = workspace.refresh_from_panel()
        pixmap = workspace.plan_dry_run_source_preview.preview_label.pixmap()

        assert snapshot["plan_dry_run"]["candidate_count"] == 1
        assert "detect_objects_in_frame" in workspace.plan_dry_run_label.text()
        assert "selection=selected" in workspace.plan_dry_run_label.text()
        assert workspace.plan_dry_run_candidate_combo.count() == 1
        assert pixmap is not None
        assert pixmap.isNull() is False
        assert not hasattr(panel, "uav_cv_review_draft")
        assert not hasattr(panel, "uav_cv_review_decision")
    finally:
        workspace.close()
        workspace.deleteLater()
        _APP.processEvents()


def test_uav_run_button_executes_job_off_ui_thread(monkeypatch, qtbot) -> None:
    panel = _panel_with_dry_run()
    workspace = UavCvWorkspace(panel)
    ui_thread_id = threading.get_ident()
    worker_thread_ids = []

    def execute(_snapshot, operation):
        worker_thread_ids.append(threading.get_ident())
        return UavWorkspaceJobResult(
            operation=operation,
            payload={"run_id": "background-uav-run"},
            panel_state=(("uav_cv_run", {"run_id": "background-uav-run"}),),
        )

    monkeypatch.setattr(
        "screen_selector.cv.panel.uav_workspace.execute_uav_workspace_job",
        execute,
    )
    try:
        workspace.run_plan_btn.click()
        qtbot.waitUntil(
            lambda: getattr(panel, "uav_cv_run", {}).get("run_id")
            == "background-uav-run",
            timeout=5000,
        )
        qtbot.waitUntil(lambda: workspace.run_plan_btn.isEnabled(), timeout=5000)

        assert worker_thread_ids
        assert worker_thread_ids[0] != ui_thread_id
        assert workspace.cancel_job_btn.isEnabled() is False
    finally:
        workspace.close()
        workspace.deleteLater()
        _APP.processEvents()


def test_uav_workspace_renders_temporal_pair_without_review_authority() -> None:
    panel = _panel_with_change_dry_run()
    snapshot = uav_workspace_snapshot(panel)
    temporal = snapshot["plan_dry_run_temporal_preview"]

    assert temporal["state"] == "change_detected"
    assert temporal["reference_frame_ref"] == "reference"
    assert temporal["current_frame_ref"] == "current"
    assert temporal["delta_ms"] == 250.0
    assert temporal["review_authority"] is False
    assert temporal["apply_authority"] is False
    assert temporal["reference_preview"]["candidate_bounds"] == {}
    assert temporal["current_preview"]["candidate_bounds"] == {
        "x": 22.0,
        "y": 18.0,
        "width": 24.0,
        "height": 16.0,
    }

    workspace = UavCvWorkspace(panel)
    try:
        workspace.refresh_from_panel()
        reference_pixmap = (
            workspace.plan_dry_run_reference_preview.preview_label.pixmap()
        )
        current_pixmap = workspace.plan_dry_run_current_preview.preview_label.pixmap()

        assert workspace.plan_dry_run_temporal_widget.isHidden() is False
        assert reference_pixmap is not None and reference_pixmap.isNull() is False
        assert current_pixmap is not None and current_pixmap.isNull() is False
        assert workspace.plan_dry_run_source_preview.isHidden() is True
        assert workspace.plan_dry_run_temporal_label.text() == workspace.tr(
            "state={state}; reference={reference} at {reference_time} ms; "
            "current={current} at {current_time} ms; delta={delta} ms; "
            "change_candidates={candidates}; preview_only=true; blockers={blockers}"
        ).format(
            state="change_detected", reference="reference", reference_time=1000.0,
            current="current", current_time=1250.0, delta=250.0,
            candidates=1, blockers="none",
        )
        assert not hasattr(panel, "uav_cv_review_draft")
        assert not hasattr(panel, "uav_cv_review_decision")
    finally:
        workspace.close()
        workspace.deleteLater()
        _APP.processEvents()
