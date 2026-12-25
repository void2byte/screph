from __future__ import annotations

from PySide6.QtWidgets import QApplication

from screen_selector.cv.panel.industrial_candidate_evidence import (
    IndustrialCandidateEvidencePanel,
    industrial_candidate_evidence_summary,
    industrial_review_candidate_selection_for_canonical,
)


_APP = QApplication.instance() or QApplication([])


def _plan() -> dict:
    return {
        "plan_id": "plan-evidence",
        "metadata": {
            "preset_id": "count_parts",
            "task_card": {"task_id": "task-evidence"},
            "task_card_hash": "sha256:" + "a" * 64,
            "pipeline_spec_hash_schema": "industrial-pipeline-spec-hash.v1",
            "pipeline_spec_hashes": {"find": "sha256:" + "b" * 64},
        },
        "actions": [
            {
                "action_id": "find",
                "source_ref": "frame",
                "roi": {
                    "space": "image_px",
                    "x": 4,
                    "y": 6,
                    "width": 40,
                    "height": 30,
                },
            }
        ],
    }


def _candidate(candidate_id: str = "candidate-one") -> dict:
    return {
        "markup_candidate_id": candidate_id,
        "evidence_kind": "component",
        "evidence_id": "component-one",
        "run_id": "run-evidence",
        "action_id": "find",
        "type_id": "PART",
        "source_artifact_key": "components",
        "artifact_ref": "artifacts/components.jsonl",
    }


def test_canonical_canvas_selection_resolves_existing_candidate_only() -> None:
    candidates = {
        "candidates": [
            _candidate("candidate-one"),
            _candidate("candidate-two"),
        ]
    }

    assert industrial_review_candidate_selection_for_canonical(
        review_candidates=candidates,
        selected_candidate_id="candidate-one",
        canonical_evidence={
            "selection_source": "selection",
            "markup_candidate_id": "candidate-two",
        },
    ) == "candidate-two"
    assert industrial_review_candidate_selection_for_canonical(
        review_candidates=candidates,
        selected_candidate_id="candidate-one",
        canonical_evidence={
            "selection_source": "latest_apply",
            "markup_candidate_id": "candidate-two",
        },
    ) == "candidate-one"
    assert industrial_review_candidate_selection_for_canonical(
        review_candidates={
            **candidates,
            "run_id": "run-evidence",
            "markup_refs_ref": "runs/run-evidence/markup_refs.json",
        },
        selected_candidate_id="candidate-one",
        canonical_evidence={
            "selection_source": "selection",
            "markup_candidate_id": "candidate-two",
            "run_id": "another-run",
            "markup_refs_ref": "runs/run-evidence/markup_refs.json",
        },
    ) == "candidate-one"
    assert industrial_review_candidate_selection_for_canonical(
        review_candidates={
            **candidates,
            "run_id": "run-evidence",
            "markup_refs_ref": "runs/run-evidence/markup_refs.json",
        },
        selected_candidate_id="candidate-one",
        canonical_evidence={
            "selection_source": "selection",
            "markup_candidate_id": "candidate-two",
            "run_id": "run-evidence",
            "markup_refs_ref": "runs/another-run/markup_refs.json",
        },
    ) == "candidate-one"
    assert industrial_review_candidate_selection_for_canonical(
        review_candidates=candidates,
        selected_candidate_id="candidate-one",
        canonical_evidence={
            "selection_source": "selection",
            "markup_candidate_id": "candidate-missing",
        },
    ) == "candidate-one"


def test_candidate_evidence_summarizes_run_artifacts_and_canonical_link() -> None:
    summary = industrial_candidate_evidence_summary(
        plan=_plan(),
        run={
            "run_id": "run-evidence",
            "status": "completed",
            "inputs": [
                {
                    "source_ref": "frame",
                    "artifact_ref": "artifacts/sources/frame.png",
                }
            ],
            "diagnostics": [
                {
                    "severity": "warning",
                    "code": "low_contrast",
                    "message": "Source contrast is low.",
                    "action_id": "find",
                }
            ],
        },
        dry_run={},
        review_candidates={"candidates": [_candidate()]},
        selected_dry_run_candidate_id="",
        selected_review_candidate_id="candidate-one",
        markup_refs_ref="artifacts/markup_refs.json",
        canonical_evidence={
            "markup_candidate_id": "candidate-one",
            "element_id": "element-part-one",
        },
    )

    assert summary["state"] == "canonical_linked"
    assert summary["task_id"] == "task-evidence"
    assert summary["preset_id"] == "count_parts"
    assert summary["hash_context_state"] == "ready"
    assert summary["task_card_hash"] == "sha256:" + "a" * 64
    assert summary["pipeline_spec_hash"] == "sha256:" + "b" * 64
    assert summary["canonical_element_id"] == "element-part-one"
    assert summary["artifact_count"] == 3
    assert [item["kind"] for item in summary["artifacts"]] == [
        "components",
        "source_image",
        "markup_refs",
    ]
    assert summary["diagnostics"][0]["code"] == "low_contrast"


def test_candidate_evidence_keeps_dry_run_transient_and_artifact_free() -> None:
    summary = industrial_candidate_evidence_summary(
        plan={},
        run={},
        dry_run={
            "plan": _plan(),
            "task_id": "task-dry",
            "preset_id": "count_parts",
            "run_id": "dry_run_hash",
            "run_status": "completed",
            "candidates": [_candidate("candidate-dry")],
            "diagnostics": [],
        },
        review_candidates={"candidates": [_candidate("candidate-persisted")]},
        selected_dry_run_candidate_id="candidate-dry",
        selected_review_candidate_id="candidate-persisted",
        markup_refs_ref="artifacts/markup_refs.json",
        canonical_evidence={},
    )

    assert summary["state"] == "transient"
    assert summary["candidate_id"] == "candidate-dry"
    assert summary["artifact_count"] == 0
    assert summary["canonical_linked"] is False


def test_candidate_evidence_panel_renders_structured_rows() -> None:
    summary = industrial_candidate_evidence_summary(
        plan=_plan(),
        run={"run_id": "run-evidence", "status": "completed"},
        dry_run={},
        review_candidates={"candidates": [_candidate()]},
        selected_dry_run_candidate_id="",
        selected_review_candidate_id="candidate-one",
        markup_refs_ref="artifacts/markup_refs.json",
        canonical_evidence={},
    )
    summary["artifacts"][0]["status"] = "present"
    summary["artifacts"][0]["metadata"] = {
        "preview_kind": "json_array",
        "json_item_count": 3,
    }
    panel = IndustrialCandidateEvidencePanel()
    try:
        panel.set_evidence(summary)

        assert panel.isHidden() is False
        assert panel.context_table.rowCount() == 10
        assert panel.artifact_table.rowCount() == 2
        assert panel.current_artifact()["kind"] == "components"
        assert "artifact=artifacts/components.jsonl" in (
            panel.artifact_details.toPlainText()
        )
        assert '"json_item_count":3' in panel.artifact_details.toPlainText()
        assert "resolved_path" not in panel.artifact_details.toPlainText()
        assert panel.diagnostic_table.isHidden() is True
        assert "candidate-one" in panel.summary_label.text()
    finally:
        panel.close()
        panel.deleteLater()
        _APP.processEvents()
