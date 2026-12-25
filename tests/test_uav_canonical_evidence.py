from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

import numpy as np
from PySide6.QtWidgets import QApplication

from ai_agent.adapters.cv_state import (
    _mode_workspace_context_snapshot,
)
from screen_selector.cv.candidate_to_markup import (
    prepare_candidate_to_markup_apply,
)
from screen_selector.cv.panel.uav_canonical_evidence import (
    UavCanonicalEvidencePanel,
)
from screen_selector.cv.panel.uav_workspace import uav_workspace_snapshot
from screen_selector.cv.uav.domain.markup import UavMarkupRef
from screen_selector.cv.uav.domain.promotion import (
    promote_uav_markup_ref_to_canonical_markup,
)
from screen_selector.cv.uav.domain.review import UavReviewDecision
from screen_selector.cv.uav.domain.sources import UavInputBundle
from screen_selector.selector.domain.geometry import GeometryV1, GeometryBounds


_APP = QApplication.instance() or QApplication([])


def _canonical_target(*, type_id: str = "VEHICLE"):
    candidate_id = f"uav:run-evidence:action-detect:{type_id.lower()}:one"
    ref = UavMarkupRef(
        markup_candidate_id=candidate_id,
        evidence_kind="segment" if type_id == "AOI" else "detection",
        evidence_id="candidate-one",
        run_id="run-evidence",
        action_id="action-detect",
        frame_id="frame-one",
        type_id=type_id,
        source_artifact_key="segments" if type_id == "AOI" else "detections",
        source_artifact_ref=(
            "artifacts/segments.jsonl"
            if type_id == "AOI"
            else "artifacts/detections.jsonl"
        ),
        geometry=GeometryV1.rect(
            GeometryBounds.from_xywh(11, 13, 17, 19), coordinate_space="frame_px"
        ).to_payload(),
    )
    decision = UavReviewDecision(
        decision_id="review-evidence",
        run_id=ref.run_id,
        artifact_ref=ref.source_artifact_ref,
        markup_candidate_id=candidate_id,
        type_catalog_id="uav",
        type_id=type_id,
        decision="accepted",
    )
    patch = promote_uav_markup_ref_to_canonical_markup(
        ref,
        decision,
        target_ref="uav-evidence-target",
    ).to_project_patch()
    patch["markup_refs_ref"] = "runs/run-evidence/artifacts/markup_refs.json"
    canvas = (
        SimpleNamespace(features_cache={})
        if type_id == "AOI"
        else SimpleNamespace(elements_cache={})
    )
    return prepare_candidate_to_markup_apply(
        patch,
        canvas=canvas,
        operation_label="UAV evidence test",
    ).target


def _panel(tmp_path: Path, target: object, *, target_kind: str) -> SimpleNamespace:
    artifacts = tmp_path / "runs" / "run-evidence" / "artifacts"
    artifacts.mkdir(parents=True)
    (artifacts / "markup_refs.json").write_text("{}", encoding="utf-8")
    source_name = "segments.jsonl" if target_kind == "feature" else "detections.jsonl"
    (artifacts / source_name).write_text("{}\n", encoding="utf-8")
    inputs = UavInputBundle.from_frames(
        {"frame-one": np.zeros((64, 96, 3), dtype=np.uint8)}
    )
    canvas = (
        SimpleNamespace(features_cache={target.id: target})
        if target_kind == "feature"
        else SimpleNamespace(elements_cache={target.id: target})
    )
    return SimpleNamespace(
        canvas_controller=canvas,
        uav_cv_store_root=tmp_path,
        uav_cv_stored_run={"run_ref": "runs/run-evidence/run.json"},
        uav_cv_input_bundle=inputs,
        uav_cv_run={
            "run_id": "run-evidence",
            "outputs": {
                "action-detect": {
                    "source": inputs.get("frame-one").provenance(),
                    "data": {"uav": {"preprocessing": {"roi": {
                        "x": 4, "y": 6, "width": 40, "height": 30,
                        "space": "frame_px", "source_shape": [64, 96],
                    }}}},
                },
            },
        },
        uav_cv_plan={
            "plan_id": "plan-evidence",
            "actions": [
                {
                    "action_id": "action-detect",
                    "source_ref": "frame-one",
                    "roi": {"x": 4, "y": 6, "width": 40, "height": 30},
                }
            ],
        },
        **{
            (
                "uav_cv_selected_markup_feature_id"
                if target_kind == "feature"
                else "uav_cv_selected_markup_element_id"
            ): target.id
        },
    )


def test_uav_canonical_evidence_links_selected_element_to_source_and_artifacts(
    tmp_path: Path,
) -> None:
    target = _canonical_target()
    panel = _panel(tmp_path, target, target_kind="element")

    evidence = uav_workspace_snapshot(panel)["canonical_evidence"]

    assert evidence["state"] == "linked"
    assert evidence["target_kind"] == "element"
    assert evidence["markup_candidate_id"].startswith("uav:run-evidence")
    assert evidence["run_id"] == "run-evidence"
    assert evidence["frame_id"] == "frame-one"
    assert evidence["canonical_bounds"] == {
        "x": 11.0,
        "y": 13.0,
        "width": 17.0,
        "height": 19.0,
    }
    assert evidence["source_preview"]["state"] == "ready"
    assert evidence["source_preview"]["roi_bounds"]["x"] == 4.0
    assert evidence["artifact_health"] == "ok"
    assert evidence["artifact_health_reason"] == "none"
    assert evidence["artifact_status_counts"] == {"present": 2}
    assert all("resolved_path" not in item for item in evidence["artifact_statuses"])


def test_uav_canonical_evidence_supports_region_feature_and_rejects_unsafe_ref(
    tmp_path: Path,
) -> None:
    target = _canonical_target(type_id="AOI")
    target.properties["evidence_refs"] = [
        {"kind": "source_artifact", "artifact_ref": "../../outside.json"}
    ]
    panel = _panel(tmp_path, target, target_kind="feature")

    evidence = uav_workspace_snapshot(panel)["canonical_evidence"]

    assert evidence["target_kind"] == "feature"
    assert evidence["state"] == "degraded"
    assert evidence["artifact_health"] == "blocked"
    assert evidence["artifact_health_reason"] == "invalid_ref"
    assert evidence["blockers"] == ["artifact_invalid_ref"]
    assert evidence["artifact_statuses"][0]["status"] == "invalid_ref"
    assert "resolved_path" not in evidence["artifact_statuses"][0]


def test_uav_canonical_evidence_panel_renders_bounded_package(tmp_path: Path) -> None:
    target = _canonical_target()
    owner = _panel(tmp_path, target, target_kind="element")
    evidence = uav_workspace_snapshot(owner)["canonical_evidence"]
    inputs = owner.uav_cv_input_bundle
    widget = UavCanonicalEvidencePanel()
    try:
        widget.set_evidence(
            evidence,
            image_resolver=lambda ref: inputs.get(ref).image,
        )

        assert widget.isHidden() is False
        assert "element:uav-evidence-target" in widget.package_label.text()
        assert widget.artifact_combo.count() == 2
        assert widget.current_artifact_status()["status"] == "present"
        assert "canonical_ref=element:uav-evidence-target" in (
            widget.details_view.toPlainText()
        )
        assert "resolved_path" not in widget.details_view.toPlainText()
        assert widget.source_preview.isHidden() is False
        assert widget.source_preview.preview_label.pixmap() is not None
    finally:
        widget.close()
        widget.deleteLater()
        _APP.processEvents()


def test_uav_agent_workspace_context_redacts_canonical_evidence(
    tmp_path: Path,
) -> None:
    target = _canonical_target()
    panel = _panel(tmp_path, target, target_kind="element")

    context = _mode_workspace_context_snapshot(panel, "uav")
    evidence = context["canonical_evidence"]

    assert context["cv_mode"] == "uav"
    assert evidence["state"] == "linked"
    assert evidence["target_kind"] == "element"
    assert evidence["artifact_count"] == 2
    assert evidence["artifact_status_counts"] == {"present": 2}
    assert evidence["artifact_health"] == "ok"
    assert all("resolved_path" not in item for item in evidence["artifact_statuses"])
    assert "evidence_refs" not in evidence
    assert "source_preview" not in evidence
