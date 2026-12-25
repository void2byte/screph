from __future__ import annotations

from types import SimpleNamespace

import numpy as np
import pytest
from PySide6.QtWidgets import QApplication

from screen_selector.cv.panel.industrial_candidate_preview import (
    industrial_candidate_source_preview_pixmap,
)
from screen_selector.cv.panel.industrial_workspace import (
    IndustrialCvWorkspace,
    industrial_workspace_snapshot,
)


_APP = QApplication.instance() or QApplication([])


def _panel(*, dtype=np.uint8) -> SimpleNamespace:
    image = np.zeros((80, 120, 3), dtype=dtype)
    return SimpleNamespace(
        industrial_cv_plan={
            "schema_version": "industrial-cv-plan.v1",
            "cv_mode": "industrial",
            "plan_id": "preview_plan",
            "spatial": {"space": "image_px"},
            "actions": [
                {
                    "action_id": "find_parts",
                    "action_type": "count_components",
                    "source_ref": "frame",
                    "roi": {
                        "space": "image_px",
                        "x": 5,
                        "y": 10,
                        "width": 90,
                        "height": 55,
                    },
                    "steps": [
                        {
                            "step_id": "roi",
                            "step_type": "roi_extract",
                            "params": {"source": "action.roi"},
                        },
                        {
                            "step_id": "threshold",
                            "step_type": "threshold_mask",
                            "params": {"method": "fixed", "threshold": 100},
                        },
                        {
                            "step_id": "components",
                            "step_type": "connected_components",
                            "params": {"area_min": 10},
                        },
                    ],
                }
            ],
        },
        industrial_cv_input_frames={"frame": image},
        industrial_cv_markup_refs={
            "schema_version": "industrial-markup-refs.v1",
            "cv_mode": "industrial",
            "type_catalog_id": "industrial",
            "type_namespace": "screph.industrial",
            "run_id": "preview_run",
            "plan_id": "preview_plan",
            "refs": [
                {
                    "markup_candidate_id": "industrial:preview:part:one",
                    "evidence_kind": "component",
                    "evidence_id": "one",
                    "run_id": "preview_run",
                    "action_id": "find_parts",
                    "type_id": "PART",
                    "geometry": {
                        "type": "bbox",
                        "space": "image_px",
                        "bbox": {
                            "x": 20,
                            "y": 18,
                            "width": 32,
                            "height": 24,
                        },
                    },
                    "properties": {"area_px2": 768},
                }
            ],
        },
        industrial_cv_markup_refs_ref="artifacts/markup_refs.json",
        industrial_cv_selected_review_candidate_id=(
            "industrial:preview:part:one"
        ),
    )


def test_workspace_snapshot_exposes_source_roi_and_candidate_overlay_contract():
    snapshot = industrial_workspace_snapshot(_panel())

    candidate = snapshot["review_candidates"]["candidates"][0]
    preview = snapshot["candidate_source_preview"]
    candidate_evidence = snapshot["candidate_evidence"]

    assert candidate["geometry"]["bbox"] == {
        "x": 20,
        "y": 18,
        "width": 32,
        "height": 24,
    }
    assert candidate["properties"]["area_px2"] == 768
    assert preview == {
        "available": True,
        "state": "ready",
        "candidate_id": "industrial:preview:part:one",
        "evidence_kind": "component",
        "type_id": "PART",
        "action_id": "find_parts",
        "source_ref": "frame",
        "source_shape": [80, 120, 3],
        "source_dtype": "uint8",
        "source_kind": "memory_frame",
        "source_artifact_ref": "",
        "candidate_geometry": candidate["geometry"],
        "candidate_bounds": {
            "x": 20.0,
            "y": 18.0,
            "width": 32.0,
            "height": 24.0,
        },
        "roi_bounds": {
            "x": 5.0,
            "y": 10.0,
            "width": 90.0,
            "height": 55.0,
        },
        "overlay_available": True,
        "blockers": [],
    }
    assert candidate_evidence["candidate_id"] == "industrial:preview:part:one"
    assert candidate_evidence["artifact_health"] == "not_checked"
    assert candidate_evidence["artifact_health_reason"] == "store_unavailable"
    assert candidate_evidence["artifacts"][0]["status"] == "not_checked"
    assert "resolved_path" not in repr(candidate_evidence)


def test_workspace_renders_in_memory_source_with_roi_and_candidate_overlay():
    panel = _panel()
    workspace = IndustrialCvWorkspace(panel)

    try:
        snapshot = workspace.refresh_from_panel()
        pixmap = workspace.candidate_source_preview_panel.preview_label.pixmap()

        assert snapshot["candidate_source_preview"]["state"] == "ready"
        assert workspace.candidate_source_preview_panel.isHidden() is False
        assert pixmap is not None
        assert pixmap.isNull() is False
        assert pixmap.width() <= 440
        assert pixmap.height() <= 280
        assert "candidate=industrial:preview:part:one" in (
            workspace.candidate_source_preview_panel.summary_label.text()
        )
    finally:
        workspace.close()
        workspace.deleteLater()
        _APP.processEvents()


def test_candidate_source_preview_rejects_non_eight_bit_images_explicitly():
    panel = _panel(dtype=np.float32)
    preview = industrial_workspace_snapshot(panel)["candidate_source_preview"]

    with pytest.raises(ValueError, match="8-bit source image"):
        industrial_candidate_source_preview_pixmap(panel, preview)


def test_workspace_exposes_transient_preset_dry_run_on_source_roi_surface():
    panel = _panel()
    panel.industrial_cv_plan_dry_run_preview = {
        "schema_version": "industrial-plan-dry-run.v1",
        "state": "ready",
        "can_apply_plan": True,
        "plan_id": "draft_plan",
        "plan": {
            "schema_version": "industrial-cv-plan.v1",
            "cv_mode": "industrial",
            "plan_id": "draft_plan",
            "spatial": {"space": "image_px"},
            "actions": [
                {
                    "action_id": "draft_action",
                    "action_type": "count_components",
                    "source_ref": "frame",
                    "roi": {
                        "space": "image_px",
                        "x": 8,
                        "y": 12,
                        "width": 42,
                        "height": 28,
                    },
                    "steps": [],
                }
            ],
        },
        "task_id": "draft_task",
        "preset_id": "count_parts",
        "run_status": "completed",
        "candidate_count": 0,
        "candidates": [],
        "diagnostic_count": 0,
        "diagnostics": [],
        "effects": {
            "side_effect_steps_allowed": False,
            "run_persisted": False,
            "plan_applied": False,
            "canonical_markup_mutated": False,
        },
    }

    snapshot = industrial_workspace_snapshot(panel)
    preview = snapshot["plan_dry_run_source_preview"]

    assert snapshot["plan_dry_run"]["plan_id"] == "draft_plan"
    assert preview["available"] is True
    assert preview["state"] == "ready"
    assert preview["source_ref"] == "frame"
    assert preview["candidate_id"] == ""
    assert preview["roi_bounds"] == {
        "x": 8.0,
        "y": 12.0,
        "width": 42.0,
        "height": 28.0,
    }
    assert preview["blockers"] == []


def test_workspace_renders_transient_preset_dry_run_separately_from_run_candidate():
    panel = _panel()
    second_candidate = {
        **panel.industrial_cv_markup_refs["refs"][0],
        "markup_candidate_id": "industrial:preview:part:two",
        "evidence_id": "two",
        "geometry": {
            "type": "bbox",
            "space": "image_px",
            "bbox": {"x": 62, "y": 28, "width": 20, "height": 18},
        },
    }
    panel.industrial_cv_plan_dry_run_preview = {
        "schema_version": "industrial-plan-dry-run.v1",
        "state": "ready",
        "can_apply_plan": True,
        "plan_id": "draft_plan",
        "plan": {
            **dict(panel.industrial_cv_plan),
            "metadata": {
                **dict(panel.industrial_cv_plan.get("metadata") or {}),
                "preset_selection": {
                    "state": "selected",
                    "confidence": "high",
                    "selected_preset_id": "count_parts",
                },
            },
        },
        "task_id": "draft_task",
        "preset_id": "count_parts",
        "run_status": "completed",
        "candidate_count": 2,
        "candidates": [
            panel.industrial_cv_markup_refs["refs"][0],
            second_candidate,
        ],
        "diagnostic_count": 0,
        "diagnostics": [],
        "effects": {
            "side_effect_steps_allowed": False,
            "run_persisted": False,
            "plan_applied": False,
            "canonical_markup_mutated": False,
        },
    }
    workspace = IndustrialCvWorkspace(panel)

    try:
        snapshot = workspace.refresh_from_panel()
        pixmap = workspace.plan_dry_run_source_preview_panel.preview_label.pixmap()

        assert snapshot["plan_dry_run"]["state"] == "ready"
        assert snapshot["plan_dry_run_diff"]["state"] == "replace"
        assert workspace.plan_dry_run_source_preview_panel.isHidden() is False
        assert pixmap is not None
        assert pixmap.isNull() is False
        assert "preset=count_parts" in workspace.plan_dry_run_label.text()
        assert "selection=selected" in workspace.plan_dry_run_label.text()
        assert "confidence=high" in workspace.plan_dry_run_label.text()
        assert workspace.plan_dry_run_candidate_box.count() == 2

        workspace.plan_dry_run_candidate_box.setCurrentIndex(1)
        _APP.processEvents()

        selected = industrial_workspace_snapshot(panel)[
            "plan_dry_run_source_preview"
        ]
        assert selected["candidate_id"] == "industrial:preview:part:two"
        assert selected["candidate_bounds"] == {
            "x": 62.0,
            "y": 28.0,
            "width": 20.0,
            "height": 18.0,
        }
    finally:
        workspace.close()
        workspace.deleteLater()
        _APP.processEvents()
