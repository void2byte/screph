from __future__ import annotations

from ui_common import notifications

import json
from contextlib import contextmanager
from types import SimpleNamespace

import pytest
from PySide6.QtGui import QColor, QImage
from PySide6.QtWidgets import QApplication

from screen_selector.cv.panel import industrial_workspace as workspace_module
from screen_selector.cv.panel.industrial_workspace import (
    IndustrialCvWorkspace,
    IndustrialReviewCandidatesPanel,
    industrial_workspace_snapshot,
    prepare_industrial_cv_review_decision_from_panel,
)
from screen_selector.selector.domain.models import ScreenElement


_APP = QApplication.instance() or QApplication([])


def _diagnostic_codes(widget: IndustrialCvWorkspace) -> list[str]:
    table = widget.diagnostics_panel.table
    return [
        table.item(row, 1).text()
        for row in range(table.rowCount())
        if table.item(row, 1) is not None
    ]


def _select_diagnostic(widget: IndustrialCvWorkspace, code: str) -> dict[str, object]:
    table = widget.diagnostics_panel.table
    for row in range(table.rowCount()):
        item = table.item(row, 1)
        if item is not None and item.text() == code:
            table.selectRow(row)
            _APP.processEvents()
            return widget.diagnostics_panel.current_diagnostic()
    raise AssertionError(f"Diagnostic not found: {code}")


class _SettingsStub:
    def __init__(self, values: dict[str, object] | None = None) -> None:
        self._values = dict(values or {})

    def get_setting(
        self,
        key: str,
        default: object = None,
        expected_type: type | None = None,
    ) -> object:
        value = self._values.get(key, default)
        if expected_type is not None and value is not None:
            if not isinstance(value, expected_type):
                return default
        return value


def _markup_refs_payload() -> dict[str, object]:
    return {
        "schema_version": "industrial-markup-refs.v1",
        "cv_mode": "industrial",
        "type_catalog_id": "industrial",
        "type_namespace": "screph.industrial",
        "run_id": "run_review_candidates",
        "plan_id": "plan_review_candidates",
        "summary": {
            "candidate_count": 2,
            "by_evidence_kind": {"measurement": 1, "decision": 1},
        },
        "refs": [
            {
                "markup_candidate_id": (
                    "industrial:run_review_candidates:ia_measure:"
                    "measurement:m1"
                ),
                "evidence_kind": "measurement",
                "evidence_id": "m1",
                "run_id": "run_review_candidates",
                "action_id": "ia_measure",
                "type_id": "MEASUREMENT_ZONE",
                "source_artifact_ref": (
                    "runs/run_review_candidates/artifacts/measurements.json"
                ),
            },
            {
                "markup_candidate_id": (
                    "industrial:run_review_candidates:ia_measure:decision:d1"
                ),
                "evidence_kind": "decision",
                "evidence_id": "d1",
                "run_id": "run_review_candidates",
                "action_id": "ia_measure",
                "type_id": "TOLERANCE_REGION",
                "source_artifact_ref": (
                    "runs/run_review_candidates/artifacts/decisions.json"
                ),
            },
        ],
    }


def _review_audit_context_payload(
    *,
    candidate_id: str = "",
    decision: str = "accepted",
    artifact_ref: str = "",
    markup_refs_ref: str = "runs/run_review_candidates/artifacts/markup_refs.json",
    context_revision: str = "ctx_review_1",
) -> dict[str, object]:
    return {
        "confirmed": True,
        "operator_id": "operator_1",
        "confirmed_at": "2026-07-08T12:00:00Z",
        "context_revision": context_revision,
        "confirmation_id": "confirm_review_1",
        "decision": decision,
        "candidate_id": candidate_id,
        "run_id": "run_review_candidates",
        "run_ref": "runs/run_review_candidates/run.json",
        "plan_id": "plan_review_candidates",
        "plan_ref": "",
        "markup_refs_ref": markup_refs_ref,
        "artifact_ref": artifact_ref,
        "source": "test.review_confirmation",
    }


def _review_context_revision(panel: object) -> str:
    revision = workspace_module._industrial_review_context_revision(panel)
    assert revision.startswith("sha256:")
    return revision


def test_workspace_snapshot_exposes_review_candidates_from_markup_refs() -> None:
    panel = SimpleNamespace(
        industrial_cv_markup_refs=_markup_refs_payload(),
        industrial_cv_markup_refs_ref=(
            "runs/run_review_candidates/artifacts/markup_refs.json"
        ),
    )

    snapshot = industrial_workspace_snapshot(panel)

    candidates = snapshot["review_candidates"]
    assert candidates["available"] is True
    assert candidates["state"] == "ready"
    assert candidates["candidate_count"] == 2
    assert candidates["candidate_refs_shown"] == 2
    assert candidates["first_candidate_id"] == (
        "industrial:run_review_candidates:ia_measure:measurement:m1"
    )
    assert candidates["first_evidence_kind"] == "measurement"
    assert candidates["first_type_id"] == "MEASUREMENT_ZONE"
    assert candidates["workflow_ready"] is False
    assert candidates["candidate_decision_ready"] is True
    assert candidates["blockers"] == []
    preflight = snapshot["review_preflight"]
    assert preflight["state"] == "blocked"
    assert preflight["can_prepare"] is False
    assert preflight["selected_candidate_id"] == (
        "industrial:run_review_candidates:ia_measure:measurement:m1"
    )
    assert preflight["artifact_ref"] == (
        "runs/run_review_candidates/artifacts/measurements.json"
    )
    assert preflight["review_target"] == {
        "target_kind": "markup_candidate_ref",
        "target_ref": (
            "industrial:run_review_candidates:ia_measure:measurement:m1"
        ),
        "target_priority": 1,
        "artifact_ref": (
            "runs/run_review_candidates/artifacts/measurements.json"
        ),
        "run_ref": "run_review_candidates",
    }
    assert preflight["audit"] == {
        "confirmed": False,
        "actor_id": "",
        "caller": "",
        "confirmed_at": "",
        "context_revision": "",
        "confirmation_id": "",
        "decision": "",
        "candidate_id": "",
        "run_id": "",
        "run_ref": "",
        "plan_id": "",
        "plan_ref": "",
        "markup_refs_ref": "",
        "artifact_ref": "",
        "source": "",
    }
    assert "operator_confirmation_missing" in preflight["blockers"]
    assert "audit_actor_missing" in preflight["blockers"]
    assert "context_revision_missing" in preflight["blockers"]
    assert "confirmation_timestamp_missing" in preflight["blockers"]
    assert preflight["candidate_decision_ready"] is True
    preflight_diagnostics = snapshot["review_preflight_diagnostics"]
    assert preflight_diagnostics["available"] is True
    assert preflight_diagnostics["warnings"] == 1
    assert preflight_diagnostics["contract_missing"] == 0
    assert preflight_diagnostics["rows"][0]["code"] == "review_preflight_blocked"
    assert preflight_diagnostics["rows"][0]["found"]["selected_candidate_id"] == (
        "industrial:run_review_candidates:ia_measure:measurement:m1"
    )
    assert preflight_diagnostics["rows"][0]["found"]["review_target_kind"] == (
        "markup_candidate_ref"
    )
    assert preflight_diagnostics["rows"][0]["found"]["review_target_ref"] == (
        "industrial:run_review_candidates:ia_measure:measurement:m1"
    )
    assert preflight_diagnostics["rows"][0]["found"]["operator_confirmed"] is False
    assert preflight_diagnostics["rows"][0]["found"]["audit_actor_id"] == ""
    assert preflight_diagnostics["rows"][0]["found"]["audit_context_revision"] == ""
    assert preflight_diagnostics["rows"][0]["found"]["audit_confirmed_at"] == ""
    assert preflight_diagnostics["rows"][0]["found"]["audit_candidate_id"] == ""
    assert preflight_diagnostics["rows"][0]["found"]["audit_markup_refs_ref"] == ""
    assert "candidate_decision_not_ready" not in (
        preflight_diagnostics["rows"][0]["found"]["blockers"]
    )


def test_selected_canonical_markup_synchronizes_candidate_evidence_focus() -> None:
    first_candidate_id = (
        "industrial:run_review_candidates:ia_measure:measurement:m1"
    )
    canonical_candidate_id = (
        "industrial:run_review_candidates:ia_measure:decision:d1"
    )
    element = ScreenElement(
        id="selected_tolerance",
        x1=2,
        y1=3,
        x2=12,
        y2=13,
        type_namespace="screph.industrial",
        type_catalog_id="industrial",
        type_id="TOLERANCE_REGION",
        properties={
            "cv_mode": "industrial",
            "markup_candidate_id": canonical_candidate_id,
            "markup_ref": {
                "schema_version": "screph-canonical-markup-ref.v1",
                "target_kind": "element",
                "target_ref": "selected_tolerance",
                "element_id": "selected_tolerance",
            },
            "markup_candidate_ref": {
                "target_kind": "markup_candidate_ref",
                "target_ref": canonical_candidate_id,
            },
            "evidence_refs": [
                {
                    "kind": "decision",
                    "artifact_ref": (
                        "runs/run_review_candidates/artifacts/decisions.json"
                    ),
                    "markup_candidate_id": canonical_candidate_id,
                }
            ],
        },
    )
    canvas = _CanvasForPromotionApply()
    canvas.elements_cache[element.id] = element
    panel = SimpleNamespace(
        industrial_cv_markup_refs=_markup_refs_payload(),
        industrial_cv_markup_refs_ref=(
            "runs/run_review_candidates/artifacts/markup_refs.json"
        ),
        industrial_cv_selected_review_candidate_id=first_candidate_id,
        industrial_cv_selected_markup_element_id=element.id,
        canvas_controller=canvas,
    )

    from screen_selector.cv.panel.industrial_workspace import (
        synchronize_industrial_candidate_focus_from_canonical,
    )

    read_only_snapshot = industrial_workspace_snapshot(panel)
    assert panel.industrial_cv_selected_review_candidate_id == first_candidate_id
    assert synchronize_industrial_candidate_focus_from_canonical(
        panel,
        snapshot=read_only_snapshot,
    ) is True
    snapshot = industrial_workspace_snapshot(panel)

    assert panel.industrial_cv_selected_review_candidate_id == canonical_candidate_id
    assert snapshot["review_preflight"]["selected_candidate_id"] == (
        canonical_candidate_id
    )
    assert snapshot["candidate_source_preview"]["candidate_id"] == (
        canonical_candidate_id
    )
    assert snapshot["candidate_evidence"]["candidate_id"] == canonical_candidate_id
    assert snapshot["candidate_evidence"]["canonical_linked"] is True

    panel.industrial_cv_selected_review_candidate_id = first_candidate_id
    manual_snapshot = industrial_workspace_snapshot(panel)
    assert panel.industrial_cv_selected_review_candidate_id == first_candidate_id
    assert manual_snapshot["candidate_source_preview"]["candidate_id"] == (
        first_candidate_id
    )
    assert manual_snapshot["candidate_evidence"]["candidate_id"] == (
        first_candidate_id
    )
    assert manual_snapshot["candidate_evidence"]["canonical_linked"] is False

    panel.industrial_cv_selected_review_candidate_id = canonical_candidate_id
    element.properties["markup_candidate_id"] = first_candidate_id
    element.properties["markup_candidate_ref"] = {
        "target_kind": "markup_candidate_ref",
        "target_ref": first_candidate_id,
    }
    assert synchronize_industrial_candidate_focus_from_canonical(panel) is True
    updated_snapshot = industrial_workspace_snapshot(panel)
    assert panel.industrial_cv_selected_review_candidate_id == first_candidate_id
    assert updated_snapshot["candidate_evidence"]["canonical_linked"] is True

    element.properties["markup_candidate_id"] = canonical_candidate_id
    element.properties["markup_candidate_ref"] = {
        "target_kind": "markup_candidate_ref",
        "target_ref": canonical_candidate_id,
    }

    delattr(panel, "industrial_cv_selected_markup_element_id")
    synchronize_industrial_candidate_focus_from_canonical(panel)
    panel.industrial_cv_selected_markup_element_id = element.id
    assert synchronize_industrial_candidate_focus_from_canonical(panel) is True
    reselection_snapshot = industrial_workspace_snapshot(panel)
    assert panel.industrial_cv_selected_review_candidate_id == canonical_candidate_id
    assert reselection_snapshot["candidate_evidence"]["canonical_linked"] is True

    widget = IndustrialCvWorkspace(panel)
    try:
        assert widget.review_candidates_panel.current_candidate()[
            "markup_candidate_id"
        ] == canonical_candidate_id
    finally:
        widget.close()
        widget.deleteLater()
        _APP.processEvents()


def test_selected_canonical_region_feature_synchronizes_candidate_focus() -> None:
    from screen_selector.selector.persistence.serializers import (
        image_primitive_feature_from_dict,
    )

    first_candidate_id = (
        "industrial:run_review_candidates:ia_measure:measurement:m1"
    )
    canonical_candidate_id = (
        "industrial:run_review_candidates:ia_measure:decision:d1"
    )
    review = _promotion_review_payload()
    patch = _promotion_feature_patch_payload(review)
    feature = image_primitive_feature_from_dict(
        dict(patch["operations"][0]["payload"])
    )
    feature.properties.update(
        {
            "markup_candidate_id": canonical_candidate_id,
            "markup_ref": {
                "schema_version": "screph-canonical-markup-ref.v1",
                "target_kind": "feature",
                "target_ref": feature.id,
                "feature_id": feature.id,
            },
            "markup_candidate_ref": {
                "target_kind": "markup_candidate_ref",
                "target_ref": canonical_candidate_id,
            },
            "evidence_refs": [
                {
                    "kind": "decision",
                    "artifact_ref": (
                        "runs/run_review_candidates/artifacts/decisions.json"
                    ),
                    "markup_candidate_id": canonical_candidate_id,
                }
            ],
        }
    )
    canvas = _CanvasForFeaturePromotionApply()
    canvas.features_map[feature.id] = feature
    canvas.selected_feature_id = feature.id
    panel = SimpleNamespace(
        industrial_cv_markup_refs=_markup_refs_payload(),
        industrial_cv_markup_refs_ref=(
            "runs/run_review_candidates/artifacts/markup_refs.json"
        ),
        industrial_cv_selected_review_candidate_id=first_candidate_id,
        canvas_controller=canvas,
    )

    from screen_selector.cv.panel.industrial_workspace import (
        synchronize_industrial_candidate_focus_from_canonical,
    )

    read_only_snapshot = industrial_workspace_snapshot(panel)
    assert panel.industrial_cv_selected_review_candidate_id == first_candidate_id
    assert synchronize_industrial_candidate_focus_from_canonical(
        panel,
        snapshot=read_only_snapshot,
    ) is True
    snapshot = industrial_workspace_snapshot(panel)

    assert snapshot["canonical_evidence"]["target_kind"] == "feature"
    assert panel.industrial_cv_selected_review_candidate_id == canonical_candidate_id
    assert snapshot["candidate_source_preview"]["candidate_id"] == (
        canonical_candidate_id
    )
    assert snapshot["candidate_evidence"]["canonical_target_kind"] == "feature"
    assert snapshot["candidate_evidence"]["canonical_linked"] is True


def test_review_candidates_panel_lists_candidates_and_details() -> None:
    panel = SimpleNamespace(
        industrial_cv_markup_refs=_markup_refs_payload(),
        industrial_cv_markup_refs_ref=(
            "runs/run_review_candidates/artifacts/markup_refs.json"
        ),
    )
    summary = industrial_workspace_snapshot(panel)["review_candidates"]
    widget = IndustrialReviewCandidatesPanel()

    try:
        widget.set_candidates(summary)

        assert widget.table.rowCount() == 2
        assert widget.table.item(0, 1).text() == "measurement:m1"
        assert widget.table.item(1, 1).text() == "decision:d1"
        assert widget.current_candidate()["markup_candidate_id"] == (
            "industrial:run_review_candidates:ia_measure:measurement:m1"
        )
        assert "workflow_ready=no" in widget.details_view.toPlainText()
        assert "blockers=none" in widget.details_view.toPlainText()

        widget.table.setCurrentCell(1, 0)

        assert widget.current_candidate()["markup_candidate_id"] == (
            "industrial:run_review_candidates:ia_measure:decision:d1"
        )
        assert "artifact_ref=runs/run_review_candidates/artifacts/decisions.json" in (
            widget.details_view.toPlainText()
        )
    finally:
        widget.close()
        widget.deleteLater()
        _APP.processEvents()


def test_workspace_review_candidate_actions_use_selected_candidate_and_gate(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    warnings: list[tuple[object, str, str]] = []
    monkeypatch.setattr(
        notifications,
        "warning",
        lambda parent, title, message: warnings.append((parent, title, message)),
    )
    monkeypatch.setattr(
        workspace_module.QMessageBox,
        "question",
        lambda *_args, **_kwargs: workspace_module.QMessageBox.StandardButton.Yes,
    )
    panel = SimpleNamespace(
        mw=SimpleNamespace(
            settings_manager=_SettingsStub({"cv.app_mode": "industrial"}),
        ),
        industrial_cv_markup_refs=_markup_refs_payload(),
        industrial_cv_markup_refs_ref=(
            "runs/run_review_candidates/artifacts/markup_refs.json"
        ),
        industrial_cv_run={
            "schema_version": "industrial-cv-run.v1",
            "run_id": "run_review_candidates",
            "run_ref": "runs/run_review_candidates/run.json",
        },
    )
    widget = IndustrialCvWorkspace(panel)

    try:
        snapshot = widget.refresh_from_panel()
        widget.review_candidates_panel.table.setCurrentCell(1, 0)
        result = widget.reject_review_candidate_from_panel()

        assert snapshot["review_candidates"]["candidate_count"] == 2
        assert widget.review_candidates_panel.table.rowCount() == 2
        assert widget.accept_review_candidate_btn.isEnabled() is True
        assert widget.reject_review_candidate_btn.isEnabled() is True
        assert result == {}
        assert panel.industrial_cv_selected_review_candidate_id == (
            "industrial:run_review_candidates:ia_measure:decision:d1"
        )
        assert not hasattr(panel, "industrial_cv_review_draft")
        assert getattr(panel, "industrial_cv_review_audit_context")["confirmed"] is True
        assert warnings
        assert warnings[0][1] == "Record Industrial candidate decision failed"
        assert "audit_plan_missing" in warnings[0][2]
        assert "selected=industrial:run_review_candidates:ia_measure:decision:d1" in (
            widget.review_preflight_label.text()
        )
        assert "target=markup_candidate_ref:" in widget.review_preflight_label.text()
        assert "confirmed=true" in widget.review_preflight_label.text()
        assert "actor=industrial_workspace" in widget.review_preflight_label.text()
        assert "can_prepare=false" in widget.review_preflight_label.text()
        assert "audit_plan_missing" in widget.review_preflight_label.text()
        assert widget.diagnostics_panel.table.rowCount() == 1
        assert widget.diagnostics_panel.current_diagnostic()["code"] == (
            "review_preflight_blocked"
        )
        assert "review preflight is blocked" in (
            widget.diagnostics_panel.details_view.toPlainText()
        )
        assert "decision:d1" in widget.diagnostics_panel.details_view.toPlainText()
        assert "review_target_kind" in widget.diagnostics_panel.details_view.toPlainText()
        assert "audit_actor_id" in widget.diagnostics_panel.details_view.toPlainText()
    finally:
        widget.close()
        widget.deleteLater()
        _APP.processEvents()


def test_workspace_review_candidates_surface_marks_bypass_review_restricted() -> None:
    panel = SimpleNamespace(
        industrial_cv_markup_refs=_markup_refs_payload(),
        industrial_cv_markup_refs_ref=(
            "runs/run_review_candidates/artifacts/markup_refs.json"
        ),
        industrial_cv_review_decision={
            "schema_version": "industrial-cv-review-decision.v2",
            "decision_id": "review_bypass",
            "run_id": "run_review_candidates",
            "run_ref": "runs/run_review_candidates/run.json",
            "artifact_ref": "runs/run_review_candidates/artifacts/measurements.json",
            "markup_candidate_id": (
                "industrial:run_review_candidates:ia_measure:"
                "measurement:m1"
            ),
            "decision": "accepted",
            "metadata": {
                "workflow_bypass": True,
                "workflow_status": {
                    "workflow_ready": False,
                    "blocked_reason": "industrial_core_workflow_not_ready",
                },
            },
        },
    )

    snapshot = industrial_workspace_snapshot(panel)

    candidates = snapshot["review_candidates"]
    assert candidates["state"] == "restricted"
    assert candidates["decision"] == "accepted"
    assert candidates["reviewed_candidate_id"] == (
        "industrial:run_review_candidates:ia_measure:measurement:m1"
    )
    assert "review_workflow_bypass" in candidates["blockers"]
    assert "candidate_decision_not_ready" not in candidates["blockers"]


def test_prepare_review_decision_rejects_invalid_decision_before_workflow_gate() -> None:
    panel = SimpleNamespace()

    with pytest.raises(ValueError, match="accepted or rejected"):
        prepare_industrial_cv_review_decision_from_panel(panel, decision="maybe")

    assert not hasattr(panel, "industrial_cv_review_draft")


def test_prepare_review_decision_from_candidate_requires_confirmation_audit() -> None:
    panel = SimpleNamespace(
        industrial_cv_markup_refs=_markup_refs_payload(),
        industrial_cv_markup_refs_ref=(
            "runs/run_review_candidates/artifacts/markup_refs.json"
        ),
        industrial_cv_run={
            "schema_version": "industrial-cv-run.v1",
            "run_id": "run_review_candidates",
            "run_ref": "runs/run_review_candidates/run.json",
        },
    )

    with pytest.raises(
        ValueError,
        match="operator_confirmation_missing",
    ):
        prepare_industrial_cv_review_decision_from_panel(
            panel,
            decision="accepted",
        )

    assert not hasattr(panel, "industrial_cv_review_draft")


def test_prepare_review_decision_requires_audit_when_gate_is_open(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(
        workspace_module,
        "industrial_workflow_status",
        lambda: {
            "schema_version": "industrial-workflow-status.v1",
            "workflow_ready": True,
            "candidate_decision_ready": True,
            "canonical_markup_apply_ready": True,
            "blocked_reason": "",
        },
    )
    panel = SimpleNamespace(
        industrial_cv_markup_refs=_markup_refs_payload(),
        industrial_cv_markup_refs_ref=(
            "runs/run_review_candidates/artifacts/markup_refs.json"
        ),
        industrial_cv_run={
            "schema_version": "industrial-cv-run.v1",
            "run_id": "run_review_candidates",
            "run_ref": "runs/run_review_candidates/run.json",
        },
    )

    with pytest.raises(ValueError, match="operator_confirmation_missing"):
        prepare_industrial_cv_review_decision_from_panel(
            panel,
            decision="accepted",
        )

    assert not hasattr(panel, "industrial_cv_review_draft")
    preflight = industrial_workspace_snapshot(panel)["review_preflight"]
    assert preflight["can_prepare"] is False
    assert "operator_confirmation_missing" in preflight["blockers"]
    assert "audit_actor_missing" in preflight["blockers"]
    assert "context_revision_missing" in preflight["blockers"]
    assert "confirmation_timestamp_missing" in preflight["blockers"]


def test_prepare_review_decision_uses_selected_candidate_when_gate_is_open(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(
        workspace_module,
        "industrial_workflow_status",
        lambda: {
            "schema_version": "industrial-workflow-status.v1",
            "workflow_ready": True,
            "candidate_decision_ready": True,
            "canonical_markup_apply_ready": True,
            "blocked_reason": "",
        },
    )
    selected_candidate_id = (
        "industrial:run_review_candidates:ia_measure:decision:d1"
    )
    panel = SimpleNamespace(
        industrial_cv_markup_refs=_markup_refs_payload(),
        industrial_cv_markup_refs_ref=(
            "runs/run_review_candidates/artifacts/markup_refs.json"
        ),
        industrial_cv_run={
            "schema_version": "industrial-cv-run.v1",
            "run_id": "run_review_candidates",
            "run_ref": "runs/run_review_candidates/run.json",
        },
    )
    context_revision = _review_context_revision(panel)
    panel.industrial_cv_review_audit_context = _review_audit_context_payload(
        candidate_id=selected_candidate_id,
        decision="rejected",
        artifact_ref="runs/run_review_candidates/artifacts/decisions.json",
        context_revision=context_revision,
    )

    draft = prepare_industrial_cv_review_decision_from_panel(
        panel,
        decision="rejected",
        candidate_id=selected_candidate_id,
    )

    assert draft["decision"] == "rejected"
    assert draft["markup_candidate_id"] == selected_candidate_id
    assert draft["artifact_ref"] == (
        "runs/run_review_candidates/artifacts/decisions.json"
    )
    assert draft["metadata"]["review_target"]["target_kind"] == (
        "markup_candidate_ref"
    )
    assert draft["metadata"]["audit"] == {
        "confirmed": True,
        "actor_id": "operator_1",
        "caller": "",
        "confirmed_at": "2026-07-08T12:00:00Z",
        "context_revision": context_revision,
        "confirmation_id": "confirm_review_1",
        "decision": "rejected",
        "candidate_id": selected_candidate_id,
        "run_id": "run_review_candidates",
        "run_ref": "runs/run_review_candidates/run.json",
        "plan_id": "plan_review_candidates",
        "plan_ref": "",
        "markup_refs_ref": "runs/run_review_candidates/artifacts/markup_refs.json",
        "artifact_ref": "runs/run_review_candidates/artifacts/decisions.json",
        "source": "test.review_confirmation",
    }
    assert draft["metadata"]["workflow_bypass"] is False
    assert panel.industrial_cv_review_draft == draft


def test_prepare_review_decision_rejects_audit_candidate_mismatch_when_gate_is_open(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(
        workspace_module,
        "industrial_workflow_status",
        lambda: {
            "schema_version": "industrial-workflow-status.v1",
            "workflow_ready": True,
            "candidate_decision_ready": True,
            "canonical_markup_apply_ready": True,
            "blocked_reason": "",
        },
    )
    selected_candidate_id = (
        "industrial:run_review_candidates:ia_measure:decision:d1"
    )
    panel = SimpleNamespace(
        industrial_cv_markup_refs=_markup_refs_payload(),
        industrial_cv_markup_refs_ref=(
            "runs/run_review_candidates/artifacts/markup_refs.json"
        ),
        industrial_cv_run={
            "schema_version": "industrial-cv-run.v1",
            "run_id": "run_review_candidates",
            "run_ref": "runs/run_review_candidates/run.json",
        },
    )
    panel.industrial_cv_review_audit_context = _review_audit_context_payload(
        candidate_id=(
            "industrial:run_review_candidates:ia_measure:measurement:m1"
        ),
        decision="rejected",
        artifact_ref="runs/run_review_candidates/artifacts/decisions.json",
        context_revision=_review_context_revision(panel),
    )

    with pytest.raises(ValueError, match="audit_candidate_mismatch"):
        prepare_industrial_cv_review_decision_from_panel(
            panel,
            decision="rejected",
            candidate_id=selected_candidate_id,
        )

    assert not hasattr(panel, "industrial_cv_review_draft")
    preflight = industrial_workspace_snapshot(panel)["review_preflight"]
    assert preflight["can_prepare"] is False
    assert "audit_candidate_mismatch" in preflight["blockers"]


def test_prepare_review_decision_rejects_stale_context_revision_when_gate_is_open(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(
        workspace_module,
        "industrial_workflow_status",
        lambda: {
            "schema_version": "industrial-workflow-status.v1",
            "workflow_ready": True,
            "candidate_decision_ready": True,
            "canonical_markup_apply_ready": True,
            "blocked_reason": "",
        },
    )
    selected_candidate_id = (
        "industrial:run_review_candidates:ia_measure:decision:d1"
    )
    panel = SimpleNamespace(
        industrial_cv_markup_refs=_markup_refs_payload(),
        industrial_cv_markup_refs_ref=(
            "runs/run_review_candidates/artifacts/markup_refs.json"
        ),
        industrial_cv_run={
            "schema_version": "industrial-cv-run.v1",
            "run_id": "run_review_candidates",
            "run_ref": "runs/run_review_candidates/run.json",
        },
    )
    panel.industrial_cv_review_audit_context = _review_audit_context_payload(
        candidate_id=selected_candidate_id,
        decision="rejected",
        artifact_ref="runs/run_review_candidates/artifacts/decisions.json",
        context_revision="sha256:stale_context_revision",
    )

    with pytest.raises(ValueError, match="context_revision_mismatch"):
        prepare_industrial_cv_review_decision_from_panel(
            panel,
            decision="rejected",
            candidate_id=selected_candidate_id,
        )

    assert not hasattr(panel, "industrial_cv_review_draft")
    preflight = industrial_workspace_snapshot(panel)["review_preflight"]
    assert preflight["can_prepare"] is False
    assert "context_revision_mismatch" in preflight["blockers"]
    assert str(preflight["expected_context_revision"]).startswith("sha256:")


def test_prepare_review_decision_rejects_audit_plan_mismatch_when_gate_is_open(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(
        workspace_module,
        "industrial_workflow_status",
        lambda: {
            "schema_version": "industrial-workflow-status.v1",
            "workflow_ready": True,
            "candidate_decision_ready": True,
            "canonical_markup_apply_ready": True,
            "blocked_reason": "",
        },
    )
    selected_candidate_id = (
        "industrial:run_review_candidates:ia_measure:decision:d1"
    )
    panel = SimpleNamespace(
        industrial_cv_markup_refs=_markup_refs_payload(),
        industrial_cv_markup_refs_ref=(
            "runs/run_review_candidates/artifacts/markup_refs.json"
        ),
        industrial_cv_run={
            "schema_version": "industrial-cv-run.v1",
            "run_id": "run_review_candidates",
            "plan_id": "plan_review_candidates",
            "run_ref": "runs/run_review_candidates/run.json",
        },
    )
    audit = _review_audit_context_payload(
        candidate_id=selected_candidate_id,
        decision="rejected",
        artifact_ref="runs/run_review_candidates/artifacts/decisions.json",
        context_revision=_review_context_revision(panel),
    )
    audit["plan_id"] = "stale_plan"
    panel.industrial_cv_review_audit_context = audit

    with pytest.raises(ValueError, match="audit_plan_mismatch"):
        prepare_industrial_cv_review_decision_from_panel(
            panel,
            decision="rejected",
            candidate_id=selected_candidate_id,
        )

    assert not hasattr(panel, "industrial_cv_review_draft")
    preflight = industrial_workspace_snapshot(panel)["review_preflight"]
    assert preflight["can_prepare"] is False
    assert "audit_plan_mismatch" in preflight["blockers"]


def test_prepare_review_decision_rejects_audit_markup_refs_mismatch_when_gate_is_open(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(
        workspace_module,
        "industrial_workflow_status",
        lambda: {
            "schema_version": "industrial-workflow-status.v1",
            "workflow_ready": True,
            "candidate_decision_ready": True,
            "canonical_markup_apply_ready": True,
            "blocked_reason": "",
        },
    )
    selected_candidate_id = (
        "industrial:run_review_candidates:ia_measure:decision:d1"
    )
    panel = SimpleNamespace(
        industrial_cv_markup_refs=_markup_refs_payload(),
        industrial_cv_markup_refs_ref=(
            "runs/run_review_candidates/artifacts/markup_refs.json"
        ),
        industrial_cv_run={
            "schema_version": "industrial-cv-run.v1",
            "run_id": "run_review_candidates",
            "plan_id": "plan_review_candidates",
            "run_ref": "runs/run_review_candidates/run.json",
        },
    )
    panel.industrial_cv_review_audit_context = _review_audit_context_payload(
        candidate_id=selected_candidate_id,
        decision="rejected",
        artifact_ref="runs/run_review_candidates/artifacts/decisions.json",
        markup_refs_ref="runs/other/artifacts/markup_refs.json",
        context_revision=_review_context_revision(panel),
    )

    with pytest.raises(ValueError, match="audit_markup_refs_mismatch"):
        prepare_industrial_cv_review_decision_from_panel(
            panel,
            decision="rejected",
            candidate_id=selected_candidate_id,
        )

    assert not hasattr(panel, "industrial_cv_review_draft")
    preflight = industrial_workspace_snapshot(panel)["review_preflight"]
    assert preflight["can_prepare"] is False
    assert "audit_markup_refs_mismatch" in preflight["blockers"]


def test_prepare_review_decision_rejects_candidate_run_mismatch_when_gate_is_open(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(
        workspace_module,
        "industrial_workflow_status",
        lambda: {
            "schema_version": "industrial-workflow-status.v1",
            "workflow_ready": True,
            "candidate_decision_ready": True,
            "canonical_markup_apply_ready": True,
            "blocked_reason": "",
        },
    )
    selected_candidate_id = (
        "industrial:run_review_candidates:ia_measure:decision:d1"
    )
    markup_refs = _markup_refs_payload()
    refs = list(markup_refs["refs"])
    refs[1] = {**dict(refs[1]), "run_id": "stale_run"}
    markup_refs["refs"] = refs
    panel = SimpleNamespace(
        industrial_cv_markup_refs=markup_refs,
        industrial_cv_markup_refs_ref=(
            "runs/run_review_candidates/artifacts/markup_refs.json"
        ),
        industrial_cv_run={
            "schema_version": "industrial-cv-run.v1",
            "run_id": "run_review_candidates",
            "plan_id": "plan_review_candidates",
            "run_ref": "runs/run_review_candidates/run.json",
        },
    )
    panel.industrial_cv_review_audit_context = _review_audit_context_payload(
        candidate_id=selected_candidate_id,
        decision="rejected",
        artifact_ref="runs/run_review_candidates/artifacts/decisions.json",
        context_revision=_review_context_revision(panel),
    )

    with pytest.raises(ValueError, match="candidate_run_mismatch"):
        prepare_industrial_cv_review_decision_from_panel(
            panel,
            decision="rejected",
            candidate_id=selected_candidate_id,
        )

    assert not hasattr(panel, "industrial_cv_review_draft")
    preflight = industrial_workspace_snapshot(panel)["review_preflight"]
    assert preflight["candidate_run_id"] == "stale_run"
    assert preflight["run_id"] == "run_review_candidates"
    assert "candidate_run_mismatch" in preflight["blockers"]


def test_prepare_review_decision_rejects_markup_run_mismatch_when_gate_is_open(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(
        workspace_module,
        "industrial_workflow_status",
        lambda: {
            "schema_version": "industrial-workflow-status.v1",
            "workflow_ready": True,
            "candidate_decision_ready": True,
            "canonical_markup_apply_ready": True,
            "blocked_reason": "",
        },
    )
    selected_candidate_id = (
        "industrial:run_review_candidates:ia_measure:decision:d1"
    )
    markup_refs = _markup_refs_payload()
    markup_refs["run_id"] = "stale_run"
    panel = SimpleNamespace(
        industrial_cv_markup_refs=markup_refs,
        industrial_cv_markup_refs_ref=(
            "runs/run_review_candidates/artifacts/markup_refs.json"
        ),
        industrial_cv_run={
            "schema_version": "industrial-cv-run.v1",
            "run_id": "run_review_candidates",
            "plan_id": "plan_review_candidates",
            "run_ref": "runs/run_review_candidates/run.json",
        },
    )
    panel.industrial_cv_review_audit_context = _review_audit_context_payload(
        candidate_id=selected_candidate_id,
        decision="rejected",
        artifact_ref="runs/run_review_candidates/artifacts/decisions.json",
        context_revision=_review_context_revision(panel),
    )

    with pytest.raises(ValueError, match="markup_run_mismatch"):
        prepare_industrial_cv_review_decision_from_panel(
            panel,
            decision="rejected",
            candidate_id=selected_candidate_id,
        )

    assert not hasattr(panel, "industrial_cv_review_draft")
    preflight = industrial_workspace_snapshot(panel)["review_preflight"]
    assert preflight["markup_run_id"] == "stale_run"
    assert preflight["run_id"] == "run_review_candidates"
    assert "markup_run_mismatch" in preflight["blockers"]


def test_prepare_review_decision_rejects_markup_plan_mismatch_when_gate_is_open(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(
        workspace_module,
        "industrial_workflow_status",
        lambda: {
            "schema_version": "industrial-workflow-status.v1",
            "workflow_ready": True,
            "candidate_decision_ready": True,
            "canonical_markup_apply_ready": True,
            "blocked_reason": "",
        },
    )
    selected_candidate_id = (
        "industrial:run_review_candidates:ia_measure:decision:d1"
    )
    markup_refs = _markup_refs_payload()
    markup_refs["plan_id"] = "stale_plan"
    panel = SimpleNamespace(
        industrial_cv_markup_refs=markup_refs,
        industrial_cv_markup_refs_ref=(
            "runs/run_review_candidates/artifacts/markup_refs.json"
        ),
        industrial_cv_run={
            "schema_version": "industrial-cv-run.v1",
            "run_id": "run_review_candidates",
            "plan_id": "plan_review_candidates",
            "run_ref": "runs/run_review_candidates/run.json",
        },
    )
    panel.industrial_cv_review_audit_context = _review_audit_context_payload(
        candidate_id=selected_candidate_id,
        decision="rejected",
        artifact_ref="runs/run_review_candidates/artifacts/decisions.json",
        context_revision=_review_context_revision(panel),
    )

    with pytest.raises(ValueError, match="markup_plan_mismatch"):
        prepare_industrial_cv_review_decision_from_panel(
            panel,
            decision="rejected",
            candidate_id=selected_candidate_id,
        )

    assert not hasattr(panel, "industrial_cv_review_draft")
    preflight = industrial_workspace_snapshot(panel)["review_preflight"]
    assert preflight["markup_plan_id"] == "stale_plan"
    assert preflight["plan_id"] == "plan_review_candidates"
    assert "markup_plan_mismatch" in preflight["blockers"]


def test_prepare_review_decision_rejects_audit_decision_mismatch_when_gate_is_open(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(
        workspace_module,
        "industrial_workflow_status",
        lambda: {
            "schema_version": "industrial-workflow-status.v1",
            "workflow_ready": True,
            "candidate_decision_ready": True,
            "canonical_markup_apply_ready": True,
            "blocked_reason": "",
        },
    )
    selected_candidate_id = (
        "industrial:run_review_candidates:ia_measure:decision:d1"
    )
    panel = SimpleNamespace(
        industrial_cv_markup_refs=_markup_refs_payload(),
        industrial_cv_markup_refs_ref=(
            "runs/run_review_candidates/artifacts/markup_refs.json"
        ),
        industrial_cv_run={
            "schema_version": "industrial-cv-run.v1",
            "run_id": "run_review_candidates",
            "run_ref": "runs/run_review_candidates/run.json",
        },
    )
    panel.industrial_cv_review_audit_context = _review_audit_context_payload(
        candidate_id=selected_candidate_id,
        decision="accepted",
        artifact_ref="runs/run_review_candidates/artifacts/decisions.json",
        context_revision=_review_context_revision(panel),
    )

    with pytest.raises(ValueError, match="audit decision mismatch"):
        prepare_industrial_cv_review_decision_from_panel(
            panel,
            decision="rejected",
            candidate_id=selected_candidate_id,
        )

    assert not hasattr(panel, "industrial_cv_review_draft")
    preflight = industrial_workspace_snapshot(panel)["review_preflight"]
    assert preflight["can_prepare"] is True


def test_workspace_review_candidate_action_confirms_and_records_audit_when_gate_is_open(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path,
) -> None:
    monkeypatch.setattr(
        workspace_module,
        "industrial_workflow_status",
        lambda: {
            "schema_version": "industrial-workflow-status.v1",
            "workflow_ready": True,
            "candidate_decision_ready": True,
            "canonical_markup_apply_ready": True,
            "blocked_reason": "",
        },
    )
    warnings: list[tuple[object, str, str]] = []
    questions: list[tuple[object, str, str, object, object]] = []
    monkeypatch.setattr(
        notifications,
        "warning",
        lambda parent, title, message: warnings.append((parent, title, message)),
    )

    def _confirm(parent, title, message, buttons, default):
        questions.append((parent, title, message, buttons, default))
        return workspace_module.QMessageBox.StandardButton.Yes

    monkeypatch.setattr(workspace_module.QMessageBox, "question", _confirm)
    selected_candidate_id = (
        "industrial:run_review_candidates:ia_measure:decision:d1"
    )
    panel = SimpleNamespace(
        mw=SimpleNamespace(
            settings_manager=_SettingsStub({"cv.app_mode": "industrial"}),
        ),
        industrial_cv_markup_refs=_markup_refs_payload(),
        industrial_cv_markup_refs_ref=(
            "runs/run_review_candidates/artifacts/markup_refs.json"
        ),
        industrial_cv_run={
            "schema_version": "industrial-cv-run.v1",
            "run_id": "run_review_candidates",
            "plan_id": "plan_review_candidates",
            "status": "completed",
            "run_ref": "runs/run_review_candidates/run.json",
        },
    )
    store = _configure_promotion_apply_store(
        panel,
        tmp_path,
        {
            "decision_id": "review_not_persisted",
            "run_id": "run_review_candidates",
            "markup_candidate_id": selected_candidate_id,
            "metadata": {},
        },
        persist_review=False,
    )
    widget = IndustrialCvWorkspace(panel)

    try:
        widget.refresh_from_panel()
        widget.review_candidates_panel.table.setCurrentCell(1, 0)

        draft = widget.reject_review_candidate_from_panel()

        assert not warnings
        assert questions
        assert questions[0][1] == "Confirm Industrial candidate decision"
        assert "decision:d1" in questions[0][2]
        assert "rejected" in questions[0][2]
        assert questions[0][4] == workspace_module.QMessageBox.StandardButton.No
        assert draft["decision"] == "rejected"
        assert draft["markup_candidate_id"] == selected_candidate_id
        assert store.list_review_decisions()[0].decision_id == draft["decision_id"]
        audit = draft["metadata"]["audit"]
        assert audit["confirmed"] is True
        assert audit["actor_id"] == "industrial_workspace"
        assert audit["caller"] == "industrial_workspace"
        assert audit["decision"] == "rejected"
        assert audit["candidate_id"] == selected_candidate_id
        assert audit["run_id"] == "run_review_candidates"
        assert audit["run_ref"] == "runs/run_review_candidates/run.json"
        assert audit["plan_id"] == "plan_review_candidates"
        assert audit["markup_refs_ref"] == (
            "runs/run_review_candidates/artifacts/markup_refs.json"
        )
        assert audit["artifact_ref"] == (
            "runs/run_review_candidates/artifacts/decisions.json"
        )
        assert audit["source"] == "industrial_workspace.review_candidate_action"
        assert str(audit["context_revision"]).startswith("sha256:")
        assert str(audit["confirmation_id"]).startswith("industrial_review_rejected_")
        assert panel.industrial_cv_review_draft == {}
        assert panel.industrial_cv_review_decision == draft
    finally:
        widget.close()
        widget.deleteLater()
        _APP.processEvents()


def test_workspace_review_candidate_action_cancel_keeps_draft_empty_when_gate_is_open(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(
        workspace_module,
        "industrial_workflow_status",
        lambda: {
            "schema_version": "industrial-workflow-status.v1",
            "workflow_ready": True,
            "candidate_decision_ready": True,
            "canonical_markup_apply_ready": True,
            "blocked_reason": "",
        },
    )
    warnings: list[tuple[object, str, str]] = []
    monkeypatch.setattr(
        notifications,
        "warning",
        lambda parent, title, message: warnings.append((parent, title, message)),
    )
    monkeypatch.setattr(
        workspace_module.QMessageBox,
        "question",
        lambda *_args, **_kwargs: workspace_module.QMessageBox.StandardButton.No,
    )
    panel = SimpleNamespace(
        mw=SimpleNamespace(
            settings_manager=_SettingsStub({"cv.app_mode": "industrial"}),
        ),
        industrial_cv_markup_refs=_markup_refs_payload(),
        industrial_cv_markup_refs_ref=(
            "runs/run_review_candidates/artifacts/markup_refs.json"
        ),
        industrial_cv_run={
            "schema_version": "industrial-cv-run.v1",
            "run_id": "run_review_candidates",
            "plan_id": "plan_review_candidates",
            "status": "completed",
            "run_ref": "runs/run_review_candidates/run.json",
        },
        industrial_cv_review_audit_context={"confirmed": True},
    )
    widget = IndustrialCvWorkspace(panel)

    try:
        widget.refresh_from_panel()
        widget.review_candidates_panel.table.setCurrentCell(1, 0)

        draft = widget.accept_review_candidate_from_panel()

        assert draft == {}
        assert not warnings
        assert not hasattr(panel, "industrial_cv_review_draft")
        assert panel.industrial_cv_review_audit_context == {}
    finally:
        widget.close()
        widget.deleteLater()
        _APP.processEvents()


def test_prepare_review_decision_rejects_missing_selected_candidate_when_gate_is_open(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(
        workspace_module,
        "industrial_workflow_status",
        lambda: {
            "schema_version": "industrial-workflow-status.v1",
            "workflow_ready": True,
            "candidate_decision_ready": True,
            "canonical_markup_apply_ready": True,
            "blocked_reason": "",
        },
    )
    panel = SimpleNamespace(
        industrial_cv_markup_refs=_markup_refs_payload(),
        industrial_cv_markup_refs_ref=(
            "runs/run_review_candidates/artifacts/markup_refs.json"
        ),
        industrial_cv_run={
            "schema_version": "industrial-cv-run.v1",
            "run_id": "run_review_candidates",
            "run_ref": "runs/run_review_candidates/run.json",
        },
    )

    with pytest.raises(ValueError, match="selected_candidate_missing"):
        prepare_industrial_cv_review_decision_from_panel(
            panel,
            decision="accepted",
            candidate_id="industrial:run_review_candidates:missing",
        )

    assert not hasattr(panel, "industrial_cv_review_draft")


def test_prepare_markup_promotion_rejects_review_draft_only_source() -> None:
    candidate_id = "industrial:run_review_candidates:ia_measure:decision:d1"
    panel = SimpleNamespace(
        industrial_cv_run={
            "schema_version": "industrial-cv-run.v1",
            "run_id": "run_review_candidates",
        },
        industrial_cv_review_draft={
            "schema_version": "industrial-cv-review-decision.v2",
            "decision_id": "review_draft_only",
            "run_id": "run_review_candidates",
            "markup_candidate_id": candidate_id,
            "decision": "accepted",
        },
    )

    with pytest.raises(
        ValueError,
        match="decision drafts are not accepted decisions",
    ):
        workspace_module.prepare_industrial_cv_markup_promotion_patch(panel)

    assert not hasattr(panel, "industrial_cv_markup_promotion_patch")


def test_promotion_review_source_accepts_committed_review_decision_over_draft() -> None:
    candidate_id = "industrial:run_review_candidates:ia_measure:decision:d1"
    committed_review = {
        "schema_version": "industrial-cv-review-decision.v2",
        "decision_id": "review_committed",
        "run_id": "run_review_candidates",
        "markup_candidate_id": candidate_id,
        "decision": "accepted",
    }
    panel = SimpleNamespace(
        industrial_cv_review_decision=committed_review,
        industrial_cv_review_draft={
            "schema_version": "industrial-cv-review-decision.v2",
            "decision_id": "review_draft_only",
            "run_id": "run_review_candidates",
            "markup_candidate_id": "industrial:run_review_candidates:other",
            "decision": "accepted",
        },
    )

    review = workspace_module._accepted_industrial_review_for_promotion(panel)

    assert review == committed_review
    assert review is not committed_review


def test_prepare_markup_promotion_rejects_review_run_mismatch_when_gate_is_open(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(
        workspace_module,
        "industrial_workflow_status",
        lambda: {
            "schema_version": "industrial-workflow-status.v1",
            "workflow_ready": True,
            "candidate_decision_ready": True,
            "canonical_markup_apply_ready": True,
            "blocked_reason": "",
        },
    )
    panel = SimpleNamespace(
        industrial_cv_run={
            "schema_version": "industrial-cv-run.v1",
            "run_id": "run_current",
            "plan_id": "plan_current",
            "status": "completed",
        },
        industrial_cv_review_decision={
            "schema_version": "industrial-cv-review-decision.v2",
            "decision_id": "review_stale_run",
            "run_id": "run_stale",
            "artifact_ref": "artifacts/markup_refs.json",
            "markup_candidate_id": "industrial:run_stale:action:component:c1",
            "decision": "accepted",
        },
    )

    with pytest.raises(ValueError, match="candidate decision run_id mismatch"):
        workspace_module.prepare_industrial_cv_markup_promotion_patch(panel)

    assert not hasattr(panel, "industrial_cv_markup_promotion_patch")


def test_prepare_markup_promotion_requires_review_plan_when_gate_is_open(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(
        workspace_module,
        "industrial_workflow_status",
        lambda: {
            "schema_version": "industrial-workflow-status.v1",
            "workflow_ready": True,
            "candidate_decision_ready": True,
            "canonical_markup_apply_ready": True,
            "blocked_reason": "",
        },
    )
    candidate_id = "industrial:run_current:action:component:c1"
    panel = SimpleNamespace(
        industrial_cv_run={
            "schema_version": "industrial-cv-run.v1",
            "run_id": "run_current",
            "plan_id": "plan_current",
            "status": "completed",
        },
        industrial_cv_markup_refs_ref=(
            "runs/run_current/artifacts/markup_refs.json"
        ),
        industrial_cv_review_decision={
            "schema_version": "industrial-cv-review-decision.v2",
            "decision_id": "review_missing_plan",
            "run_id": "run_current",
            "artifact_ref": "artifacts/markup_refs.json",
            "markup_candidate_id": candidate_id,
            "decision": "accepted",
        },
    )

    with pytest.raises(ValueError, match="candidate decision plan_id is required"):
        workspace_module.prepare_industrial_cv_markup_promotion_patch(panel)

    assert not hasattr(panel, "industrial_cv_markup_promotion_patch")


def test_prepare_markup_promotion_rejects_review_markup_refs_mismatch(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(
        workspace_module,
        "industrial_workflow_status",
        lambda: {
            "schema_version": "industrial-workflow-status.v1",
            "workflow_ready": True,
            "candidate_decision_ready": True,
            "canonical_markup_apply_ready": True,
            "blocked_reason": "",
        },
    )
    candidate_id = "industrial:run_current:action:component:c1"
    panel = SimpleNamespace(
        industrial_cv_run={
            "schema_version": "industrial-cv-run.v1",
            "run_id": "run_current",
            "plan_id": "plan_current",
            "status": "completed",
        },
        industrial_cv_markup_refs_ref=(
            "runs/run_current/artifacts/markup_refs.json"
        ),
        industrial_cv_review_decision={
            "schema_version": "industrial-cv-review-decision.v2",
            "decision_id": "review_stale_markup_refs",
            "run_id": "run_current",
            "artifact_ref": "artifacts/markup_refs.json",
            "markup_candidate_id": candidate_id,
            "decision": "accepted",
            "metadata": {
                "audit": {
                    "plan_id": "plan_current",
                    "markup_refs_ref": (
                        "runs/run_stale/artifacts/markup_refs.json"
                    ),
                }
            },
        },
    )

    with pytest.raises(
        ValueError,
        match="candidate decision markup_refs_ref mismatch",
    ):
        workspace_module.prepare_industrial_cv_markup_promotion_patch(panel)

    assert not hasattr(panel, "industrial_cv_markup_promotion_patch")


def test_prepare_markup_promotion_rejects_review_context_revision_mismatch(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(
        workspace_module,
        "industrial_workflow_status",
        lambda: {
            "schema_version": "industrial-workflow-status.v1",
            "workflow_ready": True,
            "candidate_decision_ready": True,
            "canonical_markup_apply_ready": True,
            "blocked_reason": "",
        },
    )
    candidate_id = "industrial:run_current:action:component:c1"
    panel = SimpleNamespace(
        industrial_cv_run={
            "schema_version": "industrial-cv-run.v1",
            "run_id": "run_current",
            "plan_id": "plan_current",
            "status": "completed",
        },
        industrial_cv_markup_refs_ref=(
            "runs/run_current/artifacts/markup_refs.json"
        ),
        industrial_cv_review_decision={
            "schema_version": "industrial-cv-review-decision.v2",
            "decision_id": "review_stale_context",
            "run_id": "run_current",
            "artifact_ref": "artifacts/markup_refs.json",
            "markup_candidate_id": candidate_id,
            "decision": "accepted",
            "metadata": {
                "audit": {
                    "plan_id": "plan_current",
                    "markup_refs_ref": (
                        "runs/run_current/artifacts/markup_refs.json"
                    ),
                    "context_revision": "sha256:stale_context",
                }
            },
        },
    )

    with pytest.raises(
        ValueError,
        match="candidate decision context_revision mismatch",
    ):
        workspace_module.prepare_industrial_cv_markup_promotion_patch(panel)

    assert not hasattr(panel, "industrial_cv_markup_promotion_patch")


def _promotion_review_payload() -> dict[str, object]:
    return {
        "schema_version": "industrial-cv-review-decision.v2",
        "decision_id": "review_committed_1",
        "run_id": "run_review_candidates",
        "artifact_ref": "runs/run_review_candidates/artifacts/markup_refs.json",
        "markup_candidate_id": (
            "industrial:run_review_candidates:ia_measure:measurement:m1"
        ),
        "decision": "accepted",
        "metadata": {
            "audit": {
                "plan_id": "plan_review_candidates",
                "markup_refs_ref": (
                    "runs/run_review_candidates/artifacts/markup_refs.json"
                ),
                "context_revision": "sha256:ctx_review_candidates",
            },
        },
    }


def _promotion_patch_payload(
    review: dict[str, object],
    *,
    decision_id: str = "",
    markup_refs_ref: str = "runs/run_review_candidates/artifacts/markup_refs.json",
) -> dict[str, object]:
    resolved_decision_id = decision_id or str(review["decision_id"])
    return {
        "schema_version": "industrial-markup-promotion.v1",
        "apply_contract_schema_version": "screph-canonical-markup-apply-plan.v2",
        "cv_mode": "industrial",
        "target_kind": "element",
        "target_ref": "industrial_measurement_m1",
        "operation": "create",
        "element_id": "industrial_measurement_m1",
        "markup_candidate_id": str(review["markup_candidate_id"]),
        "decision_id": resolved_decision_id,
        "markup_refs_ref": markup_refs_ref,
        "operations": [
            {
                "operation": "create",
                "target_kind": "element",
                "target_ref": "industrial_measurement_m1",
                "payload": {
                    "id": "industrial_measurement_m1",
                    "type_namespace": "screph.industrial",
                    "type_catalog_id": "industrial",
                    "type_id": "MEASUREMENT_ZONE",
                    "properties": {
                        "markup_candidate_id": str(review["markup_candidate_id"]),
                        "run_id": str(review["run_id"]),
                        "source_artifact_ref": (
                            "runs/run_review_candidates/artifacts/measurements.json"
                        ),
                        "markup_refs_ref": markup_refs_ref,
                        "mode_package_ref": markup_refs_ref,
                        "review": {
                            "decision_id": resolved_decision_id,
                            "decision": "accepted",
                        },
                    },
                },
            }
        ],
    }


def _promotion_feature_patch_payload(
    review: dict[str, object],
) -> dict[str, object]:
    target_ref = "industrial_measurement_m1"
    markup_refs_ref = "runs/run_review_candidates/artifacts/markup_refs.json"
    target = {
        "id": target_ref,
        "kind": "region",
        "name": "Industrial measurement zone",
        "geometry": {
            "schema_version": "screph.geometry.v1",
            "type": "rect",
            "space": "screenshot_raw_px",
            "units": "px",
            "origin": "top_left",
            "bbox": {"x": 0, "y": 0, "w": 10, "h": 8},
            "closed": True,
            "geometry_revision": 0,
            "source": {"revision": ""},
            "points": [],
        },
        "properties": {
            "cv_mode": "industrial",
            "type_namespace": "screph.industrial",
            "type_catalog_id": "industrial",
            "type_id": "MEASUREMENT_ZONE",
            "markup_candidate_id": str(review["markup_candidate_id"]),
            "run_id": str(review["run_id"]),
            "source_artifact_ref": (
                "runs/run_review_candidates/artifacts/measurements.json"
            ),
            "markup_refs_ref": markup_refs_ref,
            "mode_package_ref": markup_refs_ref,
            "review": {
                "decision_id": str(review["decision_id"]),
                "decision": "accepted",
            },
        },
    }
    return {
        "schema_version": "industrial-markup-promotion.v2",
        "apply_contract_schema_version": "screph-canonical-markup-apply-plan.v2",
        "cv_mode": "industrial",
        "target_kind": "feature",
        "target_ref": target_ref,
        "operation": "create",
        "feature_id": target_ref,
        "markup_candidate_id": str(review["markup_candidate_id"]),
        "decision_id": str(review["decision_id"]),
        "markup_refs_ref": markup_refs_ref,
        "operations": [
            {
                "operation": "create",
                "target_kind": "feature",
                "target_ref": target_ref,
                "payload": target,
            }
        ],
    }


def _promotion_screen_element_from_dict(data: dict[str, object]) -> ScreenElement:
    properties = dict(data.get("properties") or {})
    return ScreenElement(
        id=str(data["id"]),
        x1=0,
        y1=0,
        x2=1,
        y2=1,
        type_namespace=str(data.get("type_namespace") or ""),
        type_catalog_id=str(data.get("type_catalog_id") or ""),
        type_id=str(data.get("type_id") or ""),
        properties=properties,
    )


def test_promotion_patch_attaches_task_and_pipeline_spec_hash_context() -> None:
    from screen_selector.selector.persistence.serializers import (
        image_primitive_feature_from_dict,
    )

    review = _promotion_review_payload()
    patch = _promotion_feature_patch_payload(review)
    properties = patch["operations"][0]["payload"]["properties"]
    properties["action_id"] = "measure-action"
    panel = SimpleNamespace(
        industrial_cv_plan={
            "schema_version": "industrial-cv-plan.v1",
            "cv_mode": "industrial",
            "plan_id": "plan_review_candidates",
            "actions": [{"action_id": "measure-action"}],
            "metadata": {
                "task_card_hash": "sha256:" + "a" * 64,
                "pipeline_spec_hash_schema": "industrial-pipeline-spec-hash.v1",
                "pipeline_spec_hashes": {
                    "measure-action": "sha256:" + "b" * 64,
                },
            },
        }
    )

    workspace_module._attach_industrial_task_spec_context_to_patch(panel, patch)

    assert properties["plan_id"] == "plan_review_candidates"
    assert properties["hash_context_state"] == "ready"
    assert properties["task_card_hash"] == "sha256:" + "a" * 64
    assert properties["pipeline_spec_hash"] == "sha256:" + "b" * 64
    assert properties["pipeline_spec_hash_schema"] == (
        "industrial-pipeline-spec-hash.v1"
    )
    feature = image_primitive_feature_from_dict(
        dict(patch["operations"][0]["payload"])
    )
    panel.canvas_controller = SimpleNamespace(
        selected_feature_id=feature.id,
        features_map={feature.id: feature},
    )
    canonical = workspace_module._canonical_markup_evidence_summary(
        panel,
        promotion_summary={},
    )
    assert canonical["hash_context_state"] == "ready"
    assert canonical["task_card_hash"] == "sha256:" + "a" * 64
    assert canonical["pipeline_spec_hash"] == "sha256:" + "b" * 64

    del panel.industrial_cv_plan["metadata"]["pipeline_spec_hashes"]
    with pytest.raises(ValueError, match="incomplete or invalid"):
        workspace_module._attach_industrial_task_spec_context_to_patch(
            panel,
            _promotion_feature_patch_payload(review),
        )


def test_candidate_evidence_artifact_drilldown_uses_bounded_safe_metadata(
    tmp_path,
) -> None:
    root = tmp_path / "industrial"
    artifacts = root / "runs" / "run_1" / "artifacts"
    artifacts.mkdir(parents=True)
    (artifacts / "items.json").write_text(
        json.dumps([{"id": 1}, {"id": 2}]),
        encoding="utf-8",
    )
    (artifacts / "broken.json").write_text("{broken", encoding="utf-8")
    panel = SimpleNamespace(industrial_cv_store_root=root)
    summary = {
        "available": True,
        "candidate_id": "candidate_1",
        "artifacts": [
            {
                "kind": "items",
                "artifact_ref": "runs/run_1/artifacts/items.json",
            },
            {
                "kind": "broken",
                "artifact_ref": "runs/run_1/artifacts/broken.json",
            },
        ],
    }

    result = workspace_module._candidate_evidence_with_artifact_health(
        panel,
        summary,
    )

    assert result["artifacts"][0]["metadata"] == {
        "suffix": ".json",
        "preview_kind": "json_array",
        "byte_size": 22,
        "json_top_level": "array",
        "json_item_count": 2,
    }
    assert result["artifacts"][1]["metadata"]["preview_kind"] == "json_error"
    assert result["artifacts"][1]["metadata"]["preview_error"] is True
    assert "resolved_path" not in repr(result["artifacts"])
    assert str(tmp_path) not in repr(result["artifacts"])


def test_plan_dry_run_diff_exposes_bounded_parameter_changes_without_raw_task_card():
    active = {
        "plan_id": "active",
        "cv_mode": "industrial",
        "spatial": {"units": "px"},
        "metadata": {
            "preset_id": "count_parts",
            "task_card": {"goal": "private active task text"},
        },
        "actions": [
            {
                "action_id": "inspect",
                "action_type": "inspect",
                "source_ref": "frame",
                "roi": {"x": 0, "y": 0, "width": 10, "height": 10},
                "params": {"policy": "largest"},
                "steps": [
                    {
                        "step_id": "threshold",
                        "step_type": "threshold_mask",
                        "enabled": True,
                        "params": {"threshold": 100},
                    }
                ],
            }
        ],
    }
    proposed = json.loads(json.dumps(active))
    proposed["plan_id"] = "proposed"
    proposed["metadata"]["preset_id"] = "measure_gap"
    proposed["metadata"]["task_card"] = {"goal": "private proposed task text"}
    proposed["actions"][0]["roi"]["width"] = 20
    proposed["actions"][0]["params"]["policy"] = "all"
    proposed["actions"][0]["steps"][0]["params"]["threshold"] = 120

    diff = workspace_module._plan_dry_run_diff(
        active,
        {"plan": proposed},
    )

    rows = diff["parameter_rows"]
    assert diff["state"] == "replace"
    assert diff["parameter_change_count"] == 4
    assert {row["field"] for row in rows} == {
        "roi",
        "policy",
        "threshold",
        "preset_id",
    }
    assert "private active task text" not in repr(rows)
    assert "private proposed task text" not in repr(rows)
    assert diff["parameter_rows_truncated"] is False


def test_plan_parameter_diff_is_bounded() -> None:
    active = {
        "actions": [
            {"action_id": "inspect", "params": {f"p{i}": i for i in range(8)}}
        ]
    }
    proposed = {
        "actions": [
            {
                "action_id": "inspect",
                "params": {f"p{i}": i + 1 for i in range(8)},
            }
        ]
    }

    from screen_selector.cv.panel.industrial_plan_diff import (
        _bounded_industrial_plan_diff_rows,
    )

    rows = _bounded_industrial_plan_diff_rows(
        active,
        proposed,
        limit=4,
    )

    assert len(rows) == 4
    assert rows[-1] == {
        "scope": "truncated",
        "field": "remaining_changes",
        "before": "",
        "after": "5",
    }


class _CanonicalApplyCanvas:
    @contextmanager
    def canonical_markup_apply_transaction(self):
        yield

    def remove_element(self, target_ref: str) -> None:
        self.elements_cache.pop(target_ref)

    def remove_feature(self, target_ref: str) -> None:
        self.features_map.pop(target_ref)


class _CanvasForPromotionApply(_CanonicalApplyCanvas):
    def __init__(self, *, fail_after_add: bool = False) -> None:
        self.elements_cache: dict[str, object] = {}
        self.added: list[object] = []
        self.fail_after_add = fail_after_add

    def add_element(self, element: object) -> None:
        self.elements_cache[str(element.id)] = element
        self.added.append(element)
        if self.fail_after_add:
            raise RuntimeError("promotion canvas add failed after mutation")


class _CanvasForFeaturePromotionApply(_CanonicalApplyCanvas):
    def __init__(
        self,
        *,
        fail_after_add: bool = False,
        fail_after_update: bool = False,
    ) -> None:
        self.features_map: dict[str, object] = {}
        self.selected_feature_id = ""
        self.added: list[object] = []
        self.updated: list[object] = []
        self.fail_after_add = fail_after_add
        self.fail_after_update = fail_after_update

    def add_feature(self, feature: object) -> None:
        self.features_map[str(feature.id)] = feature
        self.selected_feature_id = str(feature.id)
        self.added.append(feature)
        if self.fail_after_add:
            raise RuntimeError("promotion canvas add failed after mutation")

    def update_feature(
        self,
        feature: object,
        *,
        touch: bool = True,
    ) -> None:
        if touch:
            feature.touch()
        self.features_map[str(feature.id)] = feature
        self.selected_feature_id = str(feature.id)
        self.updated.append(feature)
        if self.fail_after_update:
            self.fail_after_update = False
            raise RuntimeError("promotion canvas update failed after mutation")


def _write_test_png(path: object, *, width: int = 5, height: int = 7) -> None:
    image = QImage(width, height, QImage.Format.Format_RGB32)
    image.fill(0xFF336699)
    assert image.save(str(path), "PNG")


def _promotion_apply_panel(
    review: dict[str, object],
    patch: dict[str, object],
) -> SimpleNamespace:
    return SimpleNamespace(
        industrial_cv_run={
            "schema_version": "industrial-cv-run.v1",
            "run_id": str(review["run_id"]),
            "plan_id": "plan_review_candidates",
            "status": "completed",
        },
        industrial_cv_markup_refs_ref=(
            "runs/run_review_candidates/artifacts/markup_refs.json"
        ),
        industrial_cv_review_decision=review,
        industrial_cv_markup_promotion_patch=patch,
        canvas_controller=_CanvasForPromotionApply(),
    )


def _configure_promotion_apply_store(
    panel: SimpleNamespace,
    tmp_path: object,
    review: dict[str, object],
    *,
    write_source_artifact: bool = False,
    persist_review: bool = True,
) -> object:
    from screen_selector.cv.industrial.domain.manifests import (
        IndustrialCvSessionManifest,
    )
    from screen_selector.cv.industrial.domain.review import IndustrialReviewDecision
    from screen_selector.cv.industrial.store import IndustrialCvRunStore

    store = IndustrialCvRunStore.at(
        tmp_path / "industrial_cv",
        session_id="session_promotion_apply",
    )
    store.layout.ensure()
    run_dir = store.layout.runs_dir / "run_review_candidates"
    artifacts_dir = run_dir / "artifacts"
    artifacts_dir.mkdir(parents=True, exist_ok=True)
    run_ref = "runs/run_review_candidates/run.json"
    markup_refs_ref = "runs/run_review_candidates/artifacts/markup_refs.json"
    (store.layout.root / run_ref).write_text(
        json.dumps(
            {
                "schema_version": "industrial-cv-run.v1",
                "run_id": "run_review_candidates",
                "plan_id": "plan_review_candidates",
                "status": "completed",
                "artifact_refs": {
                    "markup_refs": "artifacts/markup_refs.json",
                    "measurements": (
                        "runs/run_review_candidates/artifacts/measurements.json"
                    ),
                    "decisions": (
                        "runs/run_review_candidates/artifacts/decisions.json"
                    ),
                },
            },
            ensure_ascii=True,
            sort_keys=True,
        ),
        encoding="utf-8",
    )
    (store.layout.root / markup_refs_ref).write_text(
        json.dumps(_markup_refs_payload(), ensure_ascii=True, sort_keys=True),
        encoding="utf-8",
    )
    if write_source_artifact:
        (artifacts_dir / "measurements.json").write_text(
            json.dumps([{"measurement_id": "m1"}], ensure_ascii=True, sort_keys=True),
            encoding="utf-8",
        )
    store.layout.manifest_path.write_text(
        json.dumps(
            IndustrialCvSessionManifest(
                session_id="session_promotion_apply",
                run_refs=(run_ref,),
            ).to_dict(),
            ensure_ascii=True,
            sort_keys=True,
        ),
        encoding="utf-8",
    )
    if persist_review:
        store.append_review_decision(
            IndustrialReviewDecision(
                decision_id=str(review["decision_id"]),
                run_id=str(review["run_id"]),
                run_ref=run_ref,
                artifact_ref="artifacts/markup_refs.json",
                markup_candidate_id=str(review["markup_candidate_id"]),
                decision="accepted",
                metadata=dict(review.get("metadata", {}) or {}),
            ),
        )
    panel.industrial_cv_store_root = store.layout.root
    panel.industrial_cv_session_id = store.session_id
    panel.industrial_cv_run["run_ref"] = run_ref
    panel.industrial_cv_run_ref = run_ref
    return store


def _patch_promotion_apply_gate(monkeypatch: pytest.MonkeyPatch) -> None:
    import screen_selector.cv.industrial.review_repository as review_repository_module
    import screen_selector.cv.industrial.store_helpers as store_helpers_module

    def workflow() -> dict[str, object]:
        return {
            "schema_version": "industrial-workflow-status.v1",
            "workflow_ready": True,
            "candidate_decision_ready": True,
            "canonical_markup_apply_ready": True,
            "blocked_reason": "",
        }

    monkeypatch.setattr(
        workspace_module,
        "industrial_workflow_status",
        workflow,
    )
    monkeypatch.setattr(
        review_repository_module,
        "industrial_workflow_status",
        workflow,
    )
    monkeypatch.setattr(
        store_helpers_module,
        "industrial_workflow_status",
        workflow,
    )
    monkeypatch.setattr(
        workspace_module,
        "_industrial_review_context_revision",
        lambda panel: "sha256:ctx_review_candidates",
    )


def test_apply_markup_promotion_requires_confirmation_audit_when_gate_is_open(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _patch_promotion_apply_gate(monkeypatch)
    review = _promotion_review_payload()
    patch = _promotion_patch_payload(review)
    panel = _promotion_apply_panel(review, patch)

    with pytest.raises(ValueError, match="apply confirmation is required"):
        workspace_module.apply_industrial_cv_markup_promotion_patch(panel)

    assert panel.canvas_controller.elements_cache == {}
    assert not hasattr(panel, "industrial_cv_markup_promotion_result")


def test_apply_markup_promotion_rejects_stale_confirmed_patch_revision(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _patch_promotion_apply_gate(monkeypatch)
    review = _promotion_review_payload()
    patch = _promotion_patch_payload(review)
    panel = _promotion_apply_panel(review, patch)
    panel.industrial_cv_promotion_audit_context = (
        workspace_module._industrial_promotion_audit_context_from_ui(
            panel,
            patch=patch,
            review=review,
        )
    )
    patch["metadata"] = {"changed_after_confirmation": True}

    with pytest.raises(ValueError, match="patch_revision mismatch"):
        workspace_module.apply_industrial_cv_markup_promotion_patch(panel)

    assert panel.industrial_cv_promotion_audit_context == {}
    assert panel.canvas_controller.elements_cache == {}
    assert not hasattr(panel, "industrial_cv_markup_promotion_result")


def test_apply_markup_promotion_records_audit_result_after_confirmation(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path,
) -> None:
    import screen_selector.selector.persistence.serializers as serializers

    _patch_promotion_apply_gate(monkeypatch)
    monkeypatch.setattr(
        workspace_module,
        "_validate_industrial_promotion_patch_for_apply",
        lambda panel, patch, review: None,
    )
    monkeypatch.setattr(
        serializers,
        "screen_element_from_dict",
        _promotion_screen_element_from_dict,
    )
    review = _promotion_review_payload()
    patch = _promotion_feature_patch_payload(review)
    panel = _promotion_apply_panel(review, patch)
    panel.canvas_controller = _CanvasForFeaturePromotionApply()
    _configure_promotion_apply_store(
        panel,
        tmp_path,
        review,
        write_source_artifact=True,
    )
    audit = workspace_module._industrial_promotion_audit_context_from_ui(
        panel,
        patch=patch,
        review=review,
    )
    panel.industrial_cv_promotion_audit_context = audit
    pending_preview = industrial_workspace_snapshot(panel)["promotion_patch"][
        "apply_preview"
    ]

    assert pending_preview["state"] == "ready"
    assert pending_preview["create_features"] == 1
    assert pending_preview["markup_ref"]["feature_id"] == "industrial_measurement_m1"
    assert pending_preview["artifact_check_state"] == "checked"
    assert pending_preview["artifact_status_counts"] == {"present": 2}
    assert pending_preview["artifact_issue_counts"] == {}
    assert pending_preview["artifact_health"] == "ok"
    assert pending_preview["artifact_health_reason"] == "none"

    result = workspace_module.apply_industrial_cv_markup_promotion_patch(panel)

    assert result["applied"] is True
    assert result["apply_preview"]["state"] == "ready"
    assert result["apply_preview"]["artifact_check_state"] == "checked"
    assert result["apply_preview"]["artifact_status_counts"] == {"present": 2}
    assert result["apply_preview"]["artifact_health"] == "ok"
    assert result["apply_preview"]["diff"]["create_features"][0]["id"] == (
        "industrial_measurement_m1"
    )
    assert result["audit"]["schema_version"] == "industrial-markup-promotion-audit.v2"
    assert result["audit"]["target_kind"] == "feature"
    assert result["audit"]["feature_id"] == "industrial_measurement_m1"
    assert result["audit"]["confirmation_id"] == audit["confirmation_id"]
    assert result["audit"]["patch_revision"] == audit["patch_revision"]
    assert result["audit"]["plan_id"] == "plan_review_candidates"
    assert result["audit"]["persistence"]["status"] == "persisted"
    assert result["audit"]["persistence"]["ref"].startswith(
        "promotion/apply_audits.jsonl#applied_"
    )
    assert result["audit"]["revert_supported"] is False
    assert panel.industrial_cv_promotion_audit_context == {}
    assert panel.industrial_cv_markup_promotion_patch is None
    assert panel.industrial_cv_markup_promotion_audit_result == result["audit"]
    assert "industrial_measurement_m1" in panel.canvas_controller.features_map
    snapshot = industrial_workspace_snapshot(panel)
    assert snapshot["promotion_patch"]["state"] == "applied"
    assert snapshot["promotion_patch"]["apply_preview"]["source"] == "embedded"
    assert snapshot["promotion_patch"]["apply_preview"]["create_features"] == 1
    assert snapshot["promotion_patch"]["audit_available"] is True
    assert snapshot["promotion_patch"]["audit_persistence_status"] == "persisted"
    canonical_evidence = snapshot["canonical_evidence"]
    assert canonical_evidence["state"] == "linked"
    assert canonical_evidence["target_kind"] == "feature"
    assert canonical_evidence["target_ref"] == "industrial_measurement_m1"
    assert canonical_evidence["feature_id"] == "industrial_measurement_m1"
    assert canonical_evidence["selection_source"] == "selection"
    assert canonical_evidence["run_id"] == "run_review_candidates"
    assert canonical_evidence["markup_ref"]["feature_id"] == (
        "industrial_measurement_m1"
    )
    assert canonical_evidence["markup_candidate_id"] == str(
        review["markup_candidate_id"]
    )
    assert canonical_evidence["evidence_ref_count"] == 2
    assert canonical_evidence["artifact_status_counts"] == {"present": 2}
    assert canonical_evidence["artifact_issue_counts"] == {}


def test_apply_markup_promotion_updates_selected_feature_with_revision_and_audit(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path,
) -> None:
    from screen_selector.cv.candidate_to_markup import (
        canonical_markup_target_revision,
    )
    from screen_selector.selector.persistence.serializers import (
        image_primitive_feature_from_dict,
    )

    _patch_promotion_apply_gate(monkeypatch)
    monkeypatch.setattr(
        workspace_module,
        "_validate_industrial_promotion_patch_for_apply",
        lambda panel, patch, review: None,
    )
    review = _promotion_review_payload()
    patch = _promotion_feature_patch_payload(review)
    operation = patch["operations"][0]
    existing = image_primitive_feature_from_dict(dict(operation["payload"]))
    existing.name = "Operator-adjusted measurement zone"
    existing.owner_element_id = "part_1"
    existing.tags = ["keep"]
    existing.properties["operator_note"] = "preserve"
    expected_revision = canonical_markup_target_revision(existing)
    patch["operation"] = "update"
    patch["expected_target_revision"] = expected_revision
    operation["operation"] = "update"
    operation["expected_target_revision"] = expected_revision
    operation["payload"]["name"] = "Refined measurement zone"
    operation["payload"]["geometry"]["bbox"] = {
        "x": 2,
        "y": 3,
        "w": 11,
        "h": 9,
    }
    canvas = _CanvasForFeaturePromotionApply()
    canvas.features_map[existing.id] = existing
    canvas.selected_feature_id = existing.id
    panel = _promotion_apply_panel(review, patch)
    panel.canvas_controller = canvas
    store = _configure_promotion_apply_store(
        panel,
        tmp_path,
        review,
        write_source_artifact=True,
    )
    panel.industrial_cv_promotion_audit_context = (
        workspace_module._industrial_promotion_audit_context_from_ui(
            panel,
            patch=patch,
            review=review,
        )
    )

    result = workspace_module.apply_industrial_cv_markup_promotion_patch(panel)

    updated = canvas.features_map[existing.id]
    assert result["operation"] == "update"
    assert result["apply_preview"]["apply_operation"] == "update"
    assert result["apply_preview"]["update_features"] == 1
    assert result["apply_preview"]["create_features"] == 0
    assert result["audit"]["operation"] == "update"
    assert result["audit"]["expected_target_revision"] == expected_revision
    assert result["audit"]["actual_target_revision"] == expected_revision
    assert updated.name == "Refined measurement zone"
    assert updated.geometry.bbox == {"x": 2, "y": 3, "w": 11, "h": 9}
    assert updated.owner_element_id == "part_1"
    assert updated.tags == ["keep"]
    assert updated.properties["operator_note"] == "preserve"
    persisted = store.list_promotion_apply_audits()
    assert persisted[-1].operation == "update"
    canonical_evidence = industrial_workspace_snapshot(panel)["canonical_evidence"]
    assert canonical_evidence["artifact_issue_total"] == 0
    assert canonical_evidence["artifact_health"] == "ok"
    assert canonical_evidence["artifact_health_reason"] == "none"
    assert canonical_evidence["artifact_missing_count"] == 0
    assert canonical_evidence["artifact_invalid_ref_count"] == 0
    assert canonical_evidence["artifact_preview_kinds"] == [
        "json_array",
        "json_object",
    ]
    assert canonical_evidence["artifact_preview_kind_counts"] == {
        "json_array": 1,
        "json_object": 1,
    }
    assert canonical_evidence["blockers"] == []
    assert canonical_evidence["artifact_statuses"][0]["status"] == "present"
    assert canonical_evidence["artifact_statuses"][1]["status"] == "present"
    assert canonical_evidence["artifact_statuses"][0]["metadata"]["preview_kind"] == (
        "json_object"
    )
    assert canonical_evidence["artifact_statuses"][0]["metadata"]["json_top_level"] == (
        "object"
    )
    assert canonical_evidence["artifact_statuses"][1]["metadata"]["preview_kind"] == (
        "json_array"
    )
    assert canonical_evidence["artifact_statuses"][1]["metadata"]["json_item_count"] == 1
    assert "schema_version" in canonical_evidence["artifact_statuses"][0][
        "metadata"
    ]["json_keys"]
    resolved_markup_refs_path = canonical_evidence["artifact_statuses"][0][
        "resolved_path"
    ].replace("/", "\\")
    assert resolved_markup_refs_path.endswith(
        "runs\\run_review_candidates\\artifacts\\markup_refs.json"
    )
    widget = IndustrialCvWorkspace(panel)
    try:
        package_text = widget.canonical_evidence_panel.package_label.text()
        evidence_text = widget.canonical_evidence_panel.details_view.toPlainText()
        assert widget.canonical_evidence_panel.isHidden() is False
        assert "run=run_review_candidates" in package_text
        assert "artifacts=2/2 present" in package_text
        assert "missing=0" in package_text
        assert "health=ok" in package_text
        assert "reason=none" in package_text
        assert "issues=0" in package_text
        assert widget.canonical_evidence_panel.artifact_table.rowCount() == 2
        assert (
            widget.canonical_evidence_panel.artifact_table.item(0, 0).text()
            == "markup_refs"
        )
        assert (
            widget.canonical_evidence_panel.artifact_table.item(0, 1).text()
            == "present"
        )
        assert (
            widget.canonical_evidence_panel.artifact_table.item(1, 1).text()
            == "present"
        )
        assert widget.canonical_evidence_panel.current_artifact_status()["kind"] == (
            "markup_refs"
        )
        assert "state=linked" in evidence_text
        assert "target=feature:industrial_measurement_m1" in evidence_text
        assert "candidate=industrial:run_review_candidates" in evidence_text
        assert "evidence_refs=2" in evidence_text
        assert "missing_artifacts=0" in evidence_text
        assert "artifact_health=ok" in evidence_text
        assert "artifact_health_reason=none" in evidence_text
        assert "artifact_issue_total=0" in evidence_text
        assert "artifact_issue_counts=none" in evidence_text
        assert not any(
            code.startswith("candidate_apply_preview_")
            for code in _diagnostic_codes(widget)
        )
        assert "canonical_evidence_artifact_health_blocked" not in _diagnostic_codes(
            widget
        )
        assert "markup_refs:present:" in evidence_text
        assert "source_artifact:present:" in evidence_text
        assert "selected_artifact=markup_refs" in evidence_text
        assert "status=present; exists=True" in evidence_text
        assert '"preview_kind":"json_object"' in evidence_text
        assert '"json_top_level":"object"' in evidence_text
        widget.canonical_evidence_panel.artifact_table.selectRow(1)
        _APP.processEvents()
        selected_missing = widget.canonical_evidence_panel.current_artifact_status()
        selected_missing_text = (
            widget.canonical_evidence_panel.details_view.toPlainText()
        )
        assert selected_missing["kind"] == "source_artifact"
        assert selected_missing["status"] == "present"
        assert "selected_artifact=source_artifact" in selected_missing_text
        assert "status=present; exists=True" in selected_missing_text
        assert '"preview_kind":"json_array"' in selected_missing_text
        assert '"json_item_count":1' in selected_missing_text
    finally:
        widget.close()
        widget.deleteLater()
        _APP.processEvents()
    rows = store.list_promotion_apply_audits()
    assert len(rows) == 1
    assert rows[0].audit_id == result["audit"]["audit_id"]
    assert rows[0].candidate_id == str(review["markup_candidate_id"])
    assert rows[0].evidence_ref.endswith("artifacts/measurements.json")


def test_apply_markup_promotion_blocks_missing_evidence_before_canvas_mutation(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path,
) -> None:
    import screen_selector.selector.persistence.serializers as serializers

    _patch_promotion_apply_gate(monkeypatch)
    monkeypatch.setattr(
        workspace_module,
        "_validate_industrial_promotion_patch_for_apply",
        lambda panel, patch, review: None,
    )
    monkeypatch.setattr(
        serializers,
        "screen_element_from_dict",
        _promotion_screen_element_from_dict,
    )
    review = _promotion_review_payload()
    patch = _promotion_feature_patch_payload(review)
    panel = _promotion_apply_panel(review, patch)
    store = _configure_promotion_apply_store(panel, tmp_path, review)
    panel.industrial_cv_promotion_audit_context = (
        workspace_module._industrial_promotion_audit_context_from_ui(
            panel,
            patch=patch,
            review=review,
        )
    )
    pending_preview = industrial_workspace_snapshot(panel)["promotion_patch"][
        "apply_preview"
    ]

    assert pending_preview["state"] == "blocked"
    assert pending_preview["blockers"] == ["evidence_artifact_health_blocked"]
    assert pending_preview["artifact_check_state"] == "checked"
    assert pending_preview["artifact_status_counts"] == {
        "missing": 1,
        "present": 1,
    }
    assert pending_preview["artifact_issue_counts"] == {"missing": 1}
    assert pending_preview["artifact_health"] == "blocked"
    assert pending_preview["artifact_health_reason"] == "missing"
    assert pending_preview["artifact_statuses"][0]["status"] == "present"
    assert pending_preview["artifact_statuses"][1]["status"] == "missing"

    with pytest.raises(
        ValueError,
        match=r"evidence_artifact_health_blocked.*artifact_health_reason=missing",
    ):
        workspace_module.apply_industrial_cv_markup_promotion_patch(panel)

    assert panel.canvas_controller.elements_cache == {}
    assert panel.industrial_cv_promotion_audit_context == {}
    assert not hasattr(panel, "industrial_cv_markup_promotion_result")
    assert store.list_promotion_apply_audits() == ()


def test_canonical_evidence_summary_uses_selected_markup_element(tmp_path) -> None:
    store_root = tmp_path / "industrial_cv"
    artifacts_dir = store_root / "runs" / "run_selected" / "artifacts"
    artifacts_dir.mkdir(parents=True)
    (artifacts_dir / "markup_refs.json").write_text(
        json.dumps(
            {"refs": [], "schema_version": "industrial-markup-refs.v1"},
            ensure_ascii=True,
            sort_keys=True,
        ),
        encoding="utf-8",
    )
    (artifacts_dir / "measurements.json").write_text(
        json.dumps([{"measurement_id": "m1"}], ensure_ascii=True, sort_keys=True),
        encoding="utf-8",
    )
    markup_refs_ref = "runs/run_selected/artifacts/markup_refs.json"
    source_artifact_ref = "runs/run_selected/artifacts/measurements.json"
    candidate_id = "industrial:selected:candidate"
    element = ScreenElement(
        id="industrial_selected",
        x1=0,
        y1=0,
        x2=10,
        y2=10,
        type_namespace="screph.industrial",
        type_catalog_id="industrial",
        type_id="MEASUREMENT_ZONE",
        properties={
            "cv_mode": "industrial",
            "markup_candidate_id": candidate_id,
            "markup_refs_ref": markup_refs_ref,
            "mode_package_ref": markup_refs_ref,
            "source_artifact_ref": source_artifact_ref,
            "markup_ref": {
                "schema_version": "screph-canonical-markup-ref.v1",
                "target_kind": "element",
                "target_ref": "industrial_selected",
                "element_id": "industrial_selected",
                "type_namespace": "screph.industrial",
                "type_catalog_id": "industrial",
                "type_id": "MEASUREMENT_ZONE",
            },
            "markup_candidate_ref": {
                "target_kind": "markup_candidate_ref",
                "target_ref": candidate_id,
            },
            "evidence_refs": [
                {
                    "kind": "markup_refs",
                    "artifact_ref": markup_refs_ref,
                    "markup_candidate_id": candidate_id,
                },
                {
                    "kind": "source_artifact",
                    "artifact_ref": source_artifact_ref,
                    "markup_candidate_id": candidate_id,
                },
            ],
        },
    )
    canvas = _CanvasForPromotionApply()
    canvas.elements_cache[element.id] = element
    panel = SimpleNamespace(
        industrial_cv_store_root=store_root,
        industrial_cv_selected_markup_element_id=element.id,
        canvas_controller=canvas,
    )

    snapshot = industrial_workspace_snapshot(panel)

    canonical_evidence = snapshot["canonical_evidence"]
    assert canonical_evidence["state"] == "linked"
    assert canonical_evidence["element_id"] == "industrial_selected"
    assert canonical_evidence["selection_source"] == "selection"
    assert canonical_evidence["run_id"] == "run_selected"
    assert canonical_evidence["markup_candidate_id"] == candidate_id
    assert canonical_evidence["evidence_ref_count"] == 2
    assert canonical_evidence["artifact_status_counts"] == {"present": 2}
    assert canonical_evidence["artifact_issue_counts"] == {}
    assert canonical_evidence["artifact_issue_total"] == 0
    assert canonical_evidence["artifact_health"] == "ok"
    assert canonical_evidence["artifact_health_reason"] == "none"
    assert canonical_evidence["artifact_missing_count"] == 0
    assert canonical_evidence["artifact_invalid_ref_count"] == 0
    assert canonical_evidence["artifact_preview_kinds"] == [
        "json_array",
        "json_object",
    ]
    assert canonical_evidence["artifact_preview_kind_counts"] == {
        "json_array": 1,
        "json_object": 1,
    }
    assert canonical_evidence["blockers"] == []
    assert [item["status"] for item in canonical_evidence["artifact_statuses"]] == [
        "present",
        "present",
    ]
    assert canonical_evidence["artifact_statuses"][0]["metadata"]["preview_kind"] == (
        "json_object"
    )
    assert canonical_evidence["artifact_statuses"][1]["metadata"]["preview_kind"] == (
        "json_array"
    )
    assert canonical_evidence["artifact_statuses"][1]["metadata"]["json_item_count"] == 1
    widget = IndustrialCvWorkspace(panel)
    try:
        package_text = widget.canonical_evidence_panel.package_label.text()
        evidence_text = widget.canonical_evidence_panel.details_view.toPlainText()
        assert "run=run_selected" in package_text
        assert "artifacts=2/2 present" in package_text
        assert "missing=0" in package_text
        assert "health=ok" in package_text
        assert "reason=none" in package_text
        assert "issues=0" in package_text
        assert widget.canonical_evidence_panel.artifact_table.rowCount() == 2
        assert (
            widget.canonical_evidence_panel.artifact_table.item(0, 1).text()
            == "present"
        )
        assert (
            widget.canonical_evidence_panel.artifact_table.item(1, 1).text()
            == "present"
        )
        assert widget.canonical_evidence_panel.current_artifact_status()["kind"] == (
            "markup_refs"
        )
        assert "state=linked" in evidence_text
        assert "target=element:industrial_selected" in evidence_text
        assert "source=selection" in evidence_text
        assert f"candidate={candidate_id}" in evidence_text
        assert "evidence_refs=2" in evidence_text
        assert "missing_artifacts=0" in evidence_text
        assert "artifact_health=ok" in evidence_text
        assert "artifact_health_reason=none" in evidence_text
        assert "artifact_issue_total=0" in evidence_text
        assert "artifact_issue_counts=none" in evidence_text
        assert "selected_artifact=markup_refs" in evidence_text
        assert '"preview_kind":"json_object"' in evidence_text
        widget.canonical_evidence_panel.artifact_table.selectRow(1)
        _APP.processEvents()
        selected_source = widget.canonical_evidence_panel.current_artifact_status()
        selected_source_text = widget.canonical_evidence_panel.details_view.toPlainText()
        assert selected_source["kind"] == "source_artifact"
        assert selected_source["status"] == "present"
        assert selected_source["metadata"]["preview_kind"] == "json_array"
        assert selected_source["metadata"]["json_item_count"] == 1
        assert "selected_artifact=source_artifact" in selected_source_text
        assert "status=present; exists=True" in selected_source_text
        assert '"preview_kind":"json_array"' in selected_source_text
        assert '"json_item_count":1' in selected_source_text
    finally:
        widget.close()
        widget.deleteLater()
        _APP.processEvents()


def test_canonical_evidence_summary_previews_image_artifact_metadata(tmp_path) -> None:
    store_root = tmp_path / "industrial_cv"
    artifacts_dir = store_root / "runs" / "run_image" / "artifacts"
    artifacts_dir.mkdir(parents=True)
    (artifacts_dir / "markup_refs.json").write_text(
        json.dumps(
            {"refs": [], "schema_version": "industrial-markup-refs.v1"},
            ensure_ascii=True,
            sort_keys=True,
        ),
        encoding="utf-8",
    )
    _write_test_png(artifacts_dir / "source.png", width=6, height=4)
    markup_refs_ref = "runs/run_image/artifacts/markup_refs.json"
    source_artifact_ref = "runs/run_image/artifacts/source.png"
    candidate_id = "industrial:image:candidate"
    element = ScreenElement(
        id="industrial_image",
        x1=0,
        y1=0,
        x2=10,
        y2=10,
        type_namespace="screph.industrial",
        type_catalog_id="industrial",
        type_id="MEASUREMENT_ZONE",
        properties={
            "cv_mode": "industrial",
            "markup_candidate_id": candidate_id,
            "markup_refs_ref": markup_refs_ref,
            "source_artifact_ref": source_artifact_ref,
            "markup_ref": {
                "schema_version": "screph-canonical-markup-ref.v1",
                "target_kind": "element",
                "target_ref": "industrial_image",
                "element_id": "industrial_image",
                "type_namespace": "screph.industrial",
                "type_catalog_id": "industrial",
                "type_id": "MEASUREMENT_ZONE",
            },
            "markup_candidate_ref": {
                "target_kind": "markup_candidate_ref",
                "target_ref": candidate_id,
            },
            "evidence_refs": [
                {
                    "kind": "markup_refs",
                    "artifact_ref": markup_refs_ref,
                    "markup_candidate_id": candidate_id,
                },
                {
                    "kind": "source_artifact",
                    "artifact_ref": source_artifact_ref,
                    "markup_candidate_id": candidate_id,
                },
            ],
        },
    )
    canvas = _CanvasForPromotionApply()
    canvas.elements_cache[element.id] = element
    panel = SimpleNamespace(
        industrial_cv_store_root=store_root,
        industrial_cv_selected_markup_element_id=element.id,
        canvas_controller=canvas,
    )

    canonical_evidence = industrial_workspace_snapshot(panel)["canonical_evidence"]

    assert canonical_evidence["state"] == "linked"
    assert canonical_evidence["artifact_status_counts"] == {"present": 2}
    assert canonical_evidence["artifact_issue_counts"] == {}
    assert canonical_evidence["artifact_issue_total"] == 0
    assert canonical_evidence["artifact_health"] == "ok"
    assert canonical_evidence["artifact_health_reason"] == "none"
    assert canonical_evidence["artifact_preview_error_count"] == 0
    assert canonical_evidence["artifact_invalid_ref_count"] == 0
    assert canonical_evidence["artifact_metadata_preview_count"] == 2
    assert canonical_evidence["artifact_preview_kinds"] == ["image", "json_object"]
    assert canonical_evidence["artifact_preview_kind_counts"] == {
        "image": 1,
        "json_object": 1,
    }
    assert canonical_evidence["element_bounds"] == {
        "x1": 0.0,
        "y1": 0.0,
        "x2": 10.0,
        "y2": 10.0,
    }
    source_metadata = canonical_evidence["artifact_statuses"][1]["metadata"]
    assert source_metadata["preview_kind"] == "image"
    assert source_metadata["image_format"] == "png"
    assert source_metadata["image_width"] == 6
    assert source_metadata["image_height"] == 4
    widget = IndustrialCvWorkspace(panel)
    try:
        package_text = widget.canonical_evidence_panel.package_label.text()
        assert "metadata=2" in package_text
        assert "preview_errors=0" in package_text
        assert "health=ok" in package_text
        assert "reason=none" in package_text
        assert "issues=0" in package_text
        assert "No visual preview" in widget.canonical_evidence_panel.preview_label.text()
        widget.canonical_evidence_panel.artifact_table.selectRow(1)
        _APP.processEvents()
        selected_text = widget.canonical_evidence_panel.details_view.toPlainText()
        preview_pixmap = widget.canonical_evidence_panel.preview_label.pixmap()
        assert preview_pixmap is not None
        assert preview_pixmap.isNull() is False
        preview_image = preview_pixmap.toImage()
        assert QColor(preview_image.pixel(0, 0)).name().lower() == "#ffcc00"
        assert widget.canonical_evidence_panel.preview_label.text() == ""
        assert "selected_artifact=source_artifact" in selected_text
        assert '"preview_kind":"image"' in selected_text
        assert '"image_format":"png"' in selected_text
        assert '"image_width":6' in selected_text
        assert '"image_height":4' in selected_text
    finally:
        widget.close()
        widget.deleteLater()
        _APP.processEvents()


def test_canonical_evidence_summary_surfaces_image_preview_errors(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path,
) -> None:
    monkeypatch.setattr(
        workspace_module,
        "industrial_workflow_status",
        lambda: {
            "schema_version": "industrial-workflow-status.v1",
            "workflow_ready": True,
            "candidate_decision_ready": True,
            "canonical_markup_apply_ready": True,
            "blocked_reason": "",
        },
    )
    store_root = tmp_path / "industrial_cv"
    artifacts_dir = store_root / "runs" / "run_bad_image" / "artifacts"
    artifacts_dir.mkdir(parents=True)
    (artifacts_dir / "markup_refs.json").write_text(
        json.dumps(
            {"refs": [], "schema_version": "industrial-markup-refs.v1"},
            ensure_ascii=True,
            sort_keys=True,
        ),
        encoding="utf-8",
    )
    (artifacts_dir / "source.png").write_text("not-a-png", encoding="utf-8")
    markup_refs_ref = "runs/run_bad_image/artifacts/markup_refs.json"
    source_artifact_ref = "runs/run_bad_image/artifacts/source.png"
    candidate_id = "industrial:bad-image:candidate"
    element = ScreenElement(
        id="industrial_bad_image",
        x1=0,
        y1=0,
        x2=10,
        y2=10,
        type_namespace="screph.industrial",
        type_catalog_id="industrial",
        type_id="MEASUREMENT_ZONE",
        properties={
            "cv_mode": "industrial",
            "markup_candidate_id": candidate_id,
            "markup_refs_ref": markup_refs_ref,
            "source_artifact_ref": source_artifact_ref,
            "markup_ref": {
                "schema_version": "screph-canonical-markup-ref.v1",
                "target_kind": "element",
                "target_ref": "industrial_bad_image",
                "element_id": "industrial_bad_image",
                "type_namespace": "screph.industrial",
                "type_catalog_id": "industrial",
                "type_id": "MEASUREMENT_ZONE",
            },
            "markup_candidate_ref": {
                "target_kind": "markup_candidate_ref",
                "target_ref": candidate_id,
            },
            "evidence_refs": [
                {
                    "kind": "markup_refs",
                    "artifact_ref": markup_refs_ref,
                    "markup_candidate_id": candidate_id,
                },
                {
                    "kind": "source_artifact",
                    "artifact_ref": source_artifact_ref,
                    "markup_candidate_id": candidate_id,
                },
            ],
        },
    )
    canvas = _CanvasForPromotionApply()
    canvas.elements_cache[element.id] = element
    panel = SimpleNamespace(
        industrial_cv_store_root=store_root,
        industrial_cv_selected_markup_element_id=element.id,
        canvas_controller=canvas,
        industrial_cv_export_draft={
            "schema_version": "industrial-export-manifest.v1",
            "run_id": "run_bad_image",
            "type_catalog_id": "industrial",
            "markup_refs_ref": markup_refs_ref,
            "review_required": False,
            "artifacts": [
                {
                    "artifact_ref": source_artifact_ref,
                    "format": "png",
                }
            ],
        },
    )

    snapshot = industrial_workspace_snapshot(panel)
    canonical_evidence = snapshot["canonical_evidence"]

    assert canonical_evidence["state"] == "linked"
    assert canonical_evidence["artifact_status_counts"] == {"present": 2}
    assert canonical_evidence["artifact_issue_counts"] == {"preview_error": 1}
    assert canonical_evidence["artifact_issue_total"] == 1
    assert canonical_evidence["artifact_health"] == "warning"
    assert canonical_evidence["artifact_health_reason"] == "preview_error"
    assert canonical_evidence["artifact_missing_count"] == 0
    assert canonical_evidence["artifact_invalid_ref_count"] == 0
    assert canonical_evidence["artifact_preview_error_count"] == 1
    assert canonical_evidence["artifact_metadata_preview_count"] == 1
    assert canonical_evidence["artifact_preview_kinds"] == [
        "image_error",
        "json_object",
    ]
    assert canonical_evidence["artifact_preview_kind_counts"] == {
        "image_error": 1,
        "json_object": 1,
    }
    source_metadata = canonical_evidence["artifact_statuses"][1]["metadata"]
    assert source_metadata["preview_kind"] == "image_error"
    assert "preview_error" in source_metadata
    export_readiness = snapshot["export_readiness"]
    assert export_readiness["state"] == "blocked"
    assert export_readiness["ready"] is False
    assert export_readiness["canonical_evidence_health"] == "warning"
    assert export_readiness["canonical_evidence_health_reason"] == "preview_error"
    assert export_readiness["canonical_evidence_issue_total"] == 1
    assert "canonical_evidence_artifact_health_warning" in export_readiness["reasons"]
    assert "workflow_not_ready" not in export_readiness["reasons"]
    widget = IndustrialCvWorkspace(panel)
    try:
        package_text = widget.canonical_evidence_panel.package_label.text()
        export_readiness_text = widget.export_readiness_label.text()
        assert "preview_errors=1" in package_text
        assert "health=warning" in package_text
        assert "reason=preview_error" in package_text
        assert "issues=1" in package_text
        assert "canonical_evidence_artifact_health_warning" in export_readiness_text
        widget.canonical_evidence_panel.artifact_table.selectRow(1)
        _APP.processEvents()
        selected_text = widget.canonical_evidence_panel.details_view.toPlainText()
        preview_text = widget.canonical_evidence_panel.preview_label.text()
        assert "Image preview unavailable" in preview_text
        assert "unknown" not in preview_text
        assert "artifact_health=warning" in selected_text
        assert "artifact_health_reason=preview_error" in selected_text
        assert "artifact_issue_total=1" in selected_text
        assert 'artifact_issue_counts={"preview_error":1}' in selected_text
        assert "canonical_evidence_artifact_health_warning" in _diagnostic_codes(
            widget
        )
        canonical_diagnostic = _select_diagnostic(
            widget,
            "canonical_evidence_artifact_health_warning",
        )
        assert canonical_diagnostic["severity"] == "warning"
        assert canonical_diagnostic["found"]["artifact_health"] == "warning"
        assert canonical_diagnostic["found"]["artifact_health_reason"] == (
            "preview_error"
        )
        assert canonical_diagnostic["found"]["artifact_preview_error_count"] == 1
        assert '"preview_kind":"image_error"' in selected_text
        assert "preview_error" in selected_text
    finally:
        widget.close()
        widget.deleteLater()
        _APP.processEvents()


def test_canonical_evidence_summary_surfaces_artifact_preview_errors(tmp_path) -> None:
    store_root = tmp_path / "industrial_cv"
    artifacts_dir = store_root / "runs" / "run_bad_json" / "artifacts"
    artifacts_dir.mkdir(parents=True)
    (artifacts_dir / "markup_refs.json").write_text(
        json.dumps(
            {"refs": [], "schema_version": "industrial-markup-refs.v1"},
            ensure_ascii=True,
            sort_keys=True,
        ),
        encoding="utf-8",
    )
    (artifacts_dir / "measurements.json").write_text("{bad-json", encoding="utf-8")
    markup_refs_ref = "runs/run_bad_json/artifacts/markup_refs.json"
    source_artifact_ref = "runs/run_bad_json/artifacts/measurements.json"
    candidate_id = "industrial:bad-json:candidate"
    element = ScreenElement(
        id="industrial_bad_json",
        x1=0,
        y1=0,
        x2=10,
        y2=10,
        type_namespace="screph.industrial",
        type_catalog_id="industrial",
        type_id="MEASUREMENT_ZONE",
        properties={
            "cv_mode": "industrial",
            "markup_candidate_id": candidate_id,
            "markup_refs_ref": markup_refs_ref,
            "source_artifact_ref": source_artifact_ref,
            "markup_ref": {
                "schema_version": "screph-canonical-markup-ref.v1",
                "target_kind": "element",
                "target_ref": "industrial_bad_json",
                "element_id": "industrial_bad_json",
                "type_namespace": "screph.industrial",
                "type_catalog_id": "industrial",
                "type_id": "MEASUREMENT_ZONE",
            },
            "markup_candidate_ref": {
                "target_kind": "markup_candidate_ref",
                "target_ref": candidate_id,
            },
            "evidence_refs": [
                {
                    "kind": "markup_refs",
                    "artifact_ref": markup_refs_ref,
                    "markup_candidate_id": candidate_id,
                },
                {
                    "kind": "source_artifact",
                    "artifact_ref": source_artifact_ref,
                    "markup_candidate_id": candidate_id,
                },
            ],
        },
    )
    canvas = _CanvasForPromotionApply()
    canvas.elements_cache[element.id] = element
    panel = SimpleNamespace(
        industrial_cv_store_root=store_root,
        industrial_cv_selected_markup_element_id=element.id,
        canvas_controller=canvas,
    )

    snapshot = industrial_workspace_snapshot(panel)

    canonical_evidence = snapshot["canonical_evidence"]
    assert canonical_evidence["state"] == "linked"
    assert canonical_evidence["artifact_status_counts"] == {"present": 2}
    assert canonical_evidence["artifact_issue_counts"] == {"preview_error": 1}
    assert canonical_evidence["artifact_issue_total"] == 1
    assert canonical_evidence["artifact_health"] == "warning"
    assert canonical_evidence["artifact_health_reason"] == "preview_error"
    assert canonical_evidence["artifact_missing_count"] == 0
    assert canonical_evidence["artifact_invalid_ref_count"] == 0
    assert canonical_evidence["artifact_preview_error_count"] == 1
    assert canonical_evidence["artifact_preview_skipped_count"] == 0
    assert canonical_evidence["artifact_metadata_preview_count"] == 1
    assert canonical_evidence["artifact_preview_kinds"] == [
        "json_error",
        "json_object",
    ]
    assert canonical_evidence["artifact_preview_kind_counts"] == {
        "json_error": 1,
        "json_object": 1,
    }
    source_metadata = canonical_evidence["artifact_statuses"][1]["metadata"]
    assert source_metadata["preview_kind"] == "json_error"
    assert "preview_error" in source_metadata
    widget = IndustrialCvWorkspace(panel)
    try:
        package_text = widget.canonical_evidence_panel.package_label.text()
        assert "preview_errors=1" in package_text
        assert "preview_skipped=0" in package_text
        assert "health=warning" in package_text
        assert "reason=preview_error" in package_text
        assert "issues=1" in package_text
        widget.canonical_evidence_panel.artifact_table.selectRow(1)
        _APP.processEvents()
        selected_text = widget.canonical_evidence_panel.details_view.toPlainText()
        assert "artifact_health=warning" in selected_text
        assert "artifact_health_reason=preview_error" in selected_text
        assert "artifact_issue_total=1" in selected_text
        assert 'artifact_issue_counts={"preview_error":1}' in selected_text
        assert "canonical_evidence_artifact_health_warning" in _diagnostic_codes(
            widget
        )
        assert "selected_artifact=source_artifact" in selected_text
        assert '"preview_kind":"json_error"' in selected_text
        assert "preview_error" in selected_text
    finally:
        widget.close()
        widget.deleteLater()
        _APP.processEvents()


def test_canonical_evidence_summary_rejects_artifact_refs_outside_store(
    tmp_path,
) -> None:
    store_root = tmp_path / "industrial_cv"
    artifacts_dir = store_root / "runs" / "run_invalid_ref" / "artifacts"
    artifacts_dir.mkdir(parents=True)
    (artifacts_dir / "markup_refs.json").write_text(
        json.dumps(
            {"refs": [], "schema_version": "industrial-markup-refs.v1"},
            ensure_ascii=True,
            sort_keys=True,
        ),
        encoding="utf-8",
    )
    outside_artifact = tmp_path / "outside_source.json"
    outside_artifact.write_text('{"should_not": "be read"}', encoding="utf-8")
    markup_refs_ref = "runs/run_invalid_ref/artifacts/markup_refs.json"
    source_artifact_ref = str(outside_artifact)
    candidate_id = "industrial:invalid-ref:candidate"
    element = ScreenElement(
        id="industrial_invalid_ref",
        x1=0,
        y1=0,
        x2=10,
        y2=10,
        type_namespace="screph.industrial",
        type_catalog_id="industrial",
        type_id="MEASUREMENT_ZONE",
        properties={
            "cv_mode": "industrial",
            "markup_candidate_id": candidate_id,
            "markup_refs_ref": markup_refs_ref,
            "source_artifact_ref": source_artifact_ref,
            "markup_ref": {
                "schema_version": "screph-canonical-markup-ref.v1",
                "target_kind": "element",
                "target_ref": "industrial_invalid_ref",
                "element_id": "industrial_invalid_ref",
                "type_namespace": "screph.industrial",
                "type_catalog_id": "industrial",
                "type_id": "MEASUREMENT_ZONE",
            },
            "markup_candidate_ref": {
                "target_kind": "markup_candidate_ref",
                "target_ref": candidate_id,
            },
            "evidence_refs": [
                {
                    "kind": "markup_refs",
                    "artifact_ref": markup_refs_ref,
                    "markup_candidate_id": candidate_id,
                },
                {
                    "kind": "source_artifact",
                    "artifact_ref": source_artifact_ref,
                    "markup_candidate_id": candidate_id,
                },
            ],
        },
    )
    canvas = _CanvasForPromotionApply()
    canvas.elements_cache[element.id] = element
    panel = SimpleNamespace(
        industrial_cv_store_root=store_root,
        industrial_cv_selected_markup_element_id=element.id,
        canvas_controller=canvas,
    )

    canonical_evidence = industrial_workspace_snapshot(panel)["canonical_evidence"]

    assert canonical_evidence["state"] == "degraded"
    assert "artifact_invalid_ref" in canonical_evidence["blockers"]
    assert canonical_evidence["artifact_status_counts"] == {
        "invalid_ref": 1,
        "present": 1,
    }
    assert canonical_evidence["artifact_issue_counts"] == {
        "invalid_ref": 1,
        "preview_error": 1,
    }
    assert canonical_evidence["artifact_issue_total"] == 2
    assert canonical_evidence["artifact_health"] == "blocked"
    assert canonical_evidence["artifact_health_reason"] == "invalid_ref"
    assert canonical_evidence["artifact_missing_count"] == 0
    assert canonical_evidence["artifact_invalid_ref_count"] == 1
    assert canonical_evidence["artifact_preview_error_count"] == 1
    assert canonical_evidence["artifact_preview_kinds"] == [
        "artifact_ref_error",
        "json_object",
    ]
    assert canonical_evidence["artifact_preview_kind_counts"] == {
        "artifact_ref_error": 1,
        "json_object": 1,
    }
    invalid_status = canonical_evidence["artifact_statuses"][1]
    assert invalid_status["status"] == "invalid_ref"
    assert invalid_status["exists"] is False
    assert invalid_status["resolved_path"] == ""
    assert invalid_status["metadata"]["preview_kind"] == "artifact_ref_error"
    assert invalid_status["metadata"]["preview_error"] == (
        "Artifact ref must be relative to industrial store root."
    )
    widget = IndustrialCvWorkspace(panel)
    try:
        package_text = widget.canonical_evidence_panel.package_label.text()
        evidence_text = widget.canonical_evidence_panel.details_view.toPlainText()
        assert "health=blocked" in package_text
        assert "reason=invalid_ref" in package_text
        assert "issues=2" in package_text
        assert "artifact_health=blocked" in evidence_text
        assert "artifact_health_reason=invalid_ref" in evidence_text
        assert "artifact_issue_total=2" in evidence_text
        assert (
            'artifact_issue_counts={"invalid_ref":1,"preview_error":1}'
            in evidence_text
        )
        assert "canonical_evidence_artifact_health_blocked" in _diagnostic_codes(
            widget
        )
        canonical_diagnostic = _select_diagnostic(
            widget,
            "canonical_evidence_artifact_health_blocked",
        )
        assert canonical_diagnostic["severity"] == "error"
        assert canonical_diagnostic["found"]["artifact_health_reason"] == "invalid_ref"
        assert canonical_diagnostic["found"]["artifact_invalid_ref_count"] == 1
        assert canonical_diagnostic["found"]["artifact_issue_counts"] == {
            "invalid_ref": 1,
            "preview_error": 1,
        }
    finally:
        widget.close()
        widget.deleteLater()
        _APP.processEvents()


def test_apply_markup_promotion_requires_store_before_canvas_mutation(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import screen_selector.selector.persistence.serializers as serializers

    _patch_promotion_apply_gate(monkeypatch)
    monkeypatch.setattr(
        workspace_module,
        "_validate_industrial_promotion_patch_for_apply",
        lambda panel, patch, review: None,
    )
    monkeypatch.setattr(
        serializers,
        "screen_element_from_dict",
        _promotion_screen_element_from_dict,
    )
    review = _promotion_review_payload()
    patch = _promotion_patch_payload(review)
    panel = _promotion_apply_panel(review, patch)
    panel.industrial_cv_promotion_audit_context = (
        workspace_module._industrial_promotion_audit_context_from_ui(
            panel,
            patch=patch,
            review=review,
        )
    )

    with pytest.raises(ValueError, match="requires configured store_root"):
        workspace_module.apply_industrial_cv_markup_promotion_patch(panel)

    assert panel.canvas_controller.elements_cache == {}
    assert not hasattr(panel, "industrial_cv_markup_promotion_result")


def test_apply_promotion_ui_no_confirmation_leaves_patch_unapplied(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import screen_selector.selector.persistence.serializers as serializers

    _patch_promotion_apply_gate(monkeypatch)
    monkeypatch.setattr(
        serializers,
        "screen_element_from_dict",
        _promotion_screen_element_from_dict,
    )
    review = _promotion_review_payload()
    patch = _promotion_patch_payload(review)
    calls: list[str] = []
    panel = _promotion_apply_panel(review, patch)
    panel.industrial_cv_promotion_audit_context = {"confirmed": True}
    panel.apply_industrial_markup_promotion_patch = lambda: calls.append("apply")
    monkeypatch.setattr(
        workspace_module.QMessageBox,
        "question",
        lambda *args, **kwargs: workspace_module.QMessageBox.StandardButton.No,
    )
    widget = IndustrialCvWorkspace(panel)

    try:
        result = widget.apply_promotion_patch_from_panel()

        assert result == {}
        assert calls == []
        assert panel.industrial_cv_promotion_audit_context == {}
        assert panel.industrial_cv_markup_promotion_patch == patch
    finally:
        widget.close()
        widget.deleteLater()
        _APP.processEvents()


def test_apply_promotion_ui_yes_confirmation_records_audit_and_applies(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import screen_selector.selector.persistence.serializers as serializers

    _patch_promotion_apply_gate(monkeypatch)
    monkeypatch.setattr(
        serializers,
        "screen_element_from_dict",
        _promotion_screen_element_from_dict,
    )
    review = _promotion_review_payload()
    patch = _promotion_patch_payload(review)
    patch["operations"][0]["payload"]["properties"]["source_artifact_ref"] = (
        "runs/run_review_candidates/artifacts/measurements.json"
    )
    panel = _promotion_apply_panel(review, patch)
    captured_audits: list[dict[str, object]] = []
    questions: list[tuple[str, str]] = []

    def _apply() -> dict[str, object]:
        captured_audits.append(dict(panel.industrial_cv_promotion_audit_context))
        return {"applied": True}

    panel.apply_industrial_markup_promotion_patch = _apply
    monkeypatch.setattr(
        workspace_module.QMessageBox,
        "question",
        lambda parent, title, message, buttons, default: (
            questions.append((title, message))
            or workspace_module.QMessageBox.StandardButton.Yes
        ),
    )
    widget = IndustrialCvWorkspace(panel)

    try:
        preview_text = widget.apply_preview_panel.details_view.toPlainText()
        assert widget.apply_preview_panel.isHidden() is False
        assert "state=ready" in preview_text
        assert "create=1" in preview_text
        assert "geometry=0,0,1,1" in preview_text
        assert "markup_ref=element:industrial_measurement_m1" in preview_text
        assert "artifacts/measurements.json" in preview_text
        assert widget.apply_preview_panel.diff_table.isHidden() is False
        assert widget.apply_preview_panel.diff_table.rowCount() == 1
        assert (
            widget.apply_preview_panel.diff_table.item(0, 0).text()
            == "create"
        )
        assert (
            widget.apply_preview_panel.diff_table.item(0, 1).text()
            == "industrial_measurement_m1"
        )
        assert (
            widget.apply_preview_panel.diff_table.item(0, 2).text()
            == "industrial:MEASUREMENT_ZONE"
        )
        assert (
            widget.apply_preview_panel.diff_table.item(0, 3).text()
            == "0,0,1,1"
        )
        assert widget.apply_preview_panel.evidence_table.isHidden() is False
        assert widget.apply_preview_panel.evidence_table.rowCount() == 2
        assert (
            widget.apply_preview_panel.evidence_table.item(0, 1).text()
            == "not_checked"
        )
        evidence_artifacts = [
            widget.apply_preview_panel.evidence_table.item(row, 2).text()
            for row in range(widget.apply_preview_panel.evidence_table.rowCount())
        ]
        assert any(
            "artifacts/measurements.json" in artifact
            for artifact in evidence_artifacts
        )

        result = widget.apply_promotion_patch_from_panel()
        audit = captured_audits[0]

        assert result == {"applied": True}
        assert questions[0][0] == "Confirm Industrial canonical markup apply"
        assert "industrial_measurement_m1" in questions[0][1]
        assert "run_review_candidates" in questions[0][1]
        assert "artifacts/measurements.json" in questions[0][1]
        assert "failed mutation is rolled back automatically" in questions[0][1]
        assert audit["confirmed"] is True
        assert audit["element_id"] == "industrial_measurement_m1"
        assert audit["candidate_id"] == review["markup_candidate_id"]
        assert audit["decision_id"] == review["decision_id"]
        assert audit["plan_id"] == "plan_review_candidates"
        assert audit["evidence_ref"].endswith("artifacts/measurements.json")
        assert audit["revert_supported"] is False
        from screen_selector.cv.industrial.promotion_audit_builder import (
            promotion_patch_revision,
        )

        assert audit["patch_revision"] == promotion_patch_revision(patch)
        assert panel.industrial_cv_promotion_audit_context == {}
    finally:
        widget.close()
        widget.deleteLater()
        _APP.processEvents()


def test_apply_preview_panel_previews_source_image_with_candidate_bounds(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path,
) -> None:
    import screen_selector.selector.persistence.serializers as serializers

    _patch_promotion_apply_gate(monkeypatch)
    monkeypatch.setattr(
        serializers,
        "screen_element_from_dict",
        _promotion_screen_element_from_dict,
    )
    review = _promotion_review_payload()
    patch = _promotion_patch_payload(review)
    source_artifact_ref = "runs/run_review_candidates/artifacts/source.png"
    patch["operations"][0]["payload"]["properties"][
        "source_artifact_ref"
    ] = source_artifact_ref
    panel = _promotion_apply_panel(review, patch)
    store = _configure_promotion_apply_store(panel, tmp_path, review)
    _write_test_png(store.layout.root / source_artifact_ref, width=8, height=8)

    widget = IndustrialCvWorkspace(panel)
    try:
        table = widget.apply_preview_panel.evidence_table
        source_row = -1
        for row in range(table.rowCount()):
            item = table.item(row, 2)
            if item is not None and item.text() == source_artifact_ref:
                source_row = row
                break
        assert source_row >= 0

        table.selectRow(source_row)
        _APP.processEvents()

        preview_pixmap = widget.apply_preview_panel.preview_label.pixmap()
        assert preview_pixmap is not None
        assert preview_pixmap.isNull() is False
        preview_image = preview_pixmap.toImage()
        assert QColor(preview_image.pixel(0, 0)).name().lower() == "#ffcc00"
        assert widget.apply_preview_panel.preview_label.text() == ""
        selected_text = widget.apply_preview_panel.details_view.toPlainText()
        assert "selected_artifact=source_artifact" in selected_text
        assert '"preview_kind":"image"' in selected_text
        assert '"image_width":8' in selected_text
        assert '"image_height":8' in selected_text
    finally:
        widget.close()
        widget.deleteLater()
        _APP.processEvents()


def test_apply_promotion_ui_duplicate_target_blocks_before_confirmation(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import screen_selector.selector.persistence.serializers as serializers

    _patch_promotion_apply_gate(monkeypatch)
    monkeypatch.setattr(
        serializers,
        "screen_element_from_dict",
        _promotion_screen_element_from_dict,
    )
    review = _promotion_review_payload()
    patch = _promotion_patch_payload(review)
    panel = _promotion_apply_panel(review, patch)
    panel.canvas_controller.elements_cache["industrial_measurement_m1"] = object()
    preview = industrial_workspace_snapshot(panel)["promotion_patch"]["apply_preview"]
    assert preview["state"] == "blocked"
    assert preview["blockers"] == ["element_id_duplicate"]
    questions: list[str] = []
    warnings: list[str] = []
    monkeypatch.setattr(
        workspace_module.QMessageBox,
        "question",
        lambda *args, **kwargs: questions.append("question"),
    )
    monkeypatch.setattr(
        notifications,
        "warning",
        lambda parent, title, message: warnings.append(message),
    )
    widget = IndustrialCvWorkspace(panel)

    try:
        preview_text = widget.apply_preview_panel.details_view.toPlainText()
        assert widget.apply_preview_panel.isHidden() is False
        assert "state=blocked" in preview_text
        assert "blockers=element_id_duplicate" in preview_text
        assert "duplicates=canvas.elements_cache" in preview_text
        assert "candidate_apply_preview_element_id_duplicate" in _diagnostic_codes(
            widget
        )
        duplicate_diagnostic = _select_diagnostic(
            widget,
            "candidate_apply_preview_element_id_duplicate",
        )
        assert duplicate_diagnostic["severity"] == "error"
        assert duplicate_diagnostic["found"]["blocker"] == "element_id_duplicate"
        assert duplicate_diagnostic["found"]["duplicate_locations"] == [
            "canvas.elements_cache"
        ]

        result = widget.apply_promotion_patch_from_panel()

        assert result == {}
        assert questions == []
        assert len(warnings) == 1
        assert "element id already exists" in warnings[0]
        assert panel.industrial_cv_promotion_audit_context == {}
    finally:
        widget.close()
        widget.deleteLater()
        _APP.processEvents()


def test_apply_promotion_ui_catalog_mismatch_blocks_before_confirmation(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import screen_selector.selector.persistence.serializers as serializers

    _patch_promotion_apply_gate(monkeypatch)
    monkeypatch.setattr(
        serializers,
        "screen_element_from_dict",
        _promotion_screen_element_from_dict,
    )
    review = _promotion_review_payload()
    patch = _promotion_patch_payload(review)
    patch["cv_mode"] = "uav"
    patch["operations"][0]["payload"]["type_namespace"] = "screph.uav"
    patch["operations"][0]["payload"]["type_catalog_id"] = "uav"
    patch["operations"][0]["payload"]["type_id"] = "UAV_TARGET"
    panel = _promotion_apply_panel(review, patch)
    preview = industrial_workspace_snapshot(panel)["promotion_patch"]["apply_preview"]
    assert preview["state"] == "blocked"
    assert preview["blockers"] == ["cv_mode_mismatch", "type_catalog_id_mismatch"]
    questions: list[str] = []
    warnings: list[str] = []
    monkeypatch.setattr(
        workspace_module.QMessageBox,
        "question",
        lambda *args, **kwargs: questions.append("question"),
    )
    monkeypatch.setattr(
        notifications,
        "warning",
        lambda parent, title, message: warnings.append(message),
    )
    widget = IndustrialCvWorkspace(panel)

    try:
        preview_text = widget.apply_preview_panel.details_view.toPlainText()
        assert widget.apply_preview_panel.isHidden() is False
        assert "state=blocked" in preview_text
        assert "catalog=uav" in preview_text
        assert "cv_mode=uav" in preview_text
        assert "cv_mode_mismatch" in preview_text
        assert "type_catalog_id_mismatch" in preview_text
        assert "candidate_apply_preview_cv_mode_mismatch" in _diagnostic_codes(widget)
        assert "candidate_apply_preview_type_catalog_id_mismatch" in _diagnostic_codes(
            widget
        )
        mode_diagnostic = _select_diagnostic(
            widget,
            "candidate_apply_preview_cv_mode_mismatch",
        )
        assert mode_diagnostic["severity"] == "error"
        assert mode_diagnostic["found"]["cv_mode"] == "uav"
        assert mode_diagnostic["found"]["type_catalog_id"] == "uav"

        result = widget.apply_promotion_patch_from_panel()

        assert result == {}
        assert questions == []
        assert len(warnings) == 1
        assert "apply preview is blocked" in warnings[0]
        assert "cv_mode_mismatch" in warnings[0]
        assert "type_catalog_id_mismatch" in warnings[0]
        assert panel.industrial_cv_promotion_audit_context == {}
    finally:
        widget.close()
        widget.deleteLater()
        _APP.processEvents()


def test_apply_promotion_ui_unsupported_non_element_target_blocks_before_confirmation(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import screen_selector.selector.persistence.serializers as serializers

    _patch_promotion_apply_gate(monkeypatch)
    monkeypatch.setattr(
        serializers,
        "screen_element_from_dict",
        _promotion_screen_element_from_dict,
    )
    review = _promotion_review_payload()
    patch = _promotion_patch_payload(review)
    patch["operations"][0]["payload"]["properties"]["review"][
        "region_id"
    ] = "region_1"
    panel = _promotion_apply_panel(review, patch)
    preview = industrial_workspace_snapshot(panel)["promotion_patch"]["apply_preview"]
    assert preview["state"] == "invalid"
    assert preview["blockers"] == ["unsupported_canonical_target_kind"]
    assert preview["unsupported_canonical_target_kind"] == "region_id"
    assert "canonical target kind mismatch" in preview["error"]
    assert "region_id" in preview["error"]
    questions: list[str] = []
    warnings: list[str] = []
    monkeypatch.setattr(
        workspace_module.QMessageBox,
        "question",
        lambda *args, **kwargs: questions.append("question"),
    )
    monkeypatch.setattr(
        notifications,
        "warning",
        lambda parent, title, message: warnings.append(message),
    )
    widget = IndustrialCvWorkspace(panel)

    try:
        preview_text = widget.apply_preview_panel.details_view.toPlainText()
        assert widget.apply_preview_panel.isHidden() is False
        assert "state=invalid" in preview_text
        assert "unsupported_canonical_target_kind" in preview_text
        assert "unsupported_canonical_target_kind=region_id" in preview_text
        assert "canonical target kind mismatch" in preview_text
        assert "region_id" in preview_text
        assert (
            "candidate_apply_preview_unsupported_canonical_target_kind"
            in _diagnostic_codes(widget)
        )
        invalid_diagnostic = _select_diagnostic(
            widget,
            "candidate_apply_preview_unsupported_canonical_target_kind",
        )
        assert invalid_diagnostic["severity"] == "error"
        assert invalid_diagnostic["required"]["canonical_target_kind"] == (
            "element or feature"
        )
        assert (
            invalid_diagnostic["found"]["blocker"]
            == "unsupported_canonical_target_kind"
        )
        assert (
            invalid_diagnostic["found"]["unsupported_canonical_target_kind"]
            == "region_id"
        )
        assert "canonical target kind mismatch" in invalid_diagnostic["found"][
            "error"
        ]
        assert "region_id" in invalid_diagnostic["found"]["error"]

        result = widget.apply_promotion_patch_from_panel()

        assert result == {}
        assert questions == []
        assert len(warnings) == 1
        assert "apply preview is blocked" in warnings[0]
        assert "unsupported_canonical_target_kind" in warnings[0]
        assert "unsupported_canonical_target_kind=region_id" in warnings[0]
        assert panel.industrial_cv_promotion_audit_context == {}
    finally:
        widget.close()
        widget.deleteLater()
        _APP.processEvents()


def test_apply_promotion_ui_evidence_health_blocks_before_confirmation(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path,
) -> None:
    import screen_selector.selector.persistence.serializers as serializers

    _patch_promotion_apply_gate(monkeypatch)
    monkeypatch.setattr(
        serializers,
        "screen_element_from_dict",
        _promotion_screen_element_from_dict,
    )
    review = _promotion_review_payload()
    patch = _promotion_patch_payload(review)
    panel = _promotion_apply_panel(review, patch)
    _configure_promotion_apply_store(panel, tmp_path, review)
    calls: list[str] = []
    questions: list[str] = []
    warnings: list[str] = []
    panel.apply_industrial_markup_promotion_patch = lambda: calls.append("apply")
    monkeypatch.setattr(
        workspace_module.QMessageBox,
        "question",
        lambda *args, **kwargs: questions.append("question"),
    )
    monkeypatch.setattr(
        notifications,
        "warning",
        lambda parent, title, message: warnings.append(message),
    )
    widget = IndustrialCvWorkspace(panel)

    try:
        preview_text = widget.apply_preview_panel.details_view.toPlainText()
        assert widget.apply_preview_panel.isHidden() is False
        assert "state=blocked" in preview_text
        assert "blockers=evidence_artifact_health_blocked" in preview_text
        assert "artifact_check_state=checked" in preview_text
        assert "artifact_health=blocked" in preview_text
        assert "artifact_health_reason=missing" in preview_text
        assert 'artifact_issue_counts={"missing":1}' in preview_text
        assert 'artifact_status_counts={"missing":1,"present":1}' in preview_text
        assert widget.apply_preview_panel.evidence_table.rowCount() == 2
        assert (
            widget.apply_preview_panel.evidence_table.item(0, 1).text()
            == "present"
        )
        assert (
            widget.apply_preview_panel.evidence_table.item(1, 1).text()
            == "missing"
        )
        assert (
            "candidate_apply_preview_evidence_artifact_health_blocked"
            in _diagnostic_codes(widget)
        )
        evidence_diagnostic = _select_diagnostic(
            widget,
            "candidate_apply_preview_evidence_artifact_health_blocked",
        )
        assert evidence_diagnostic["severity"] == "error"
        assert evidence_diagnostic["found"]["artifact_health"] == "blocked"
        assert evidence_diagnostic["found"]["artifact_health_reason"] == "missing"
        assert evidence_diagnostic["found"]["artifact_issue_counts"] == {
            "missing": 1
        }
        assert evidence_diagnostic["found"]["artifact_status_counts"] == {
            "missing": 1,
            "present": 1,
        }

        result = widget.apply_promotion_patch_from_panel()

        assert result == {}
        assert calls == []
        assert questions == []
        assert len(warnings) == 1
        assert "apply preview is blocked" in warnings[0]
        assert "evidence_artifact_health_blocked" in warnings[0]
        assert "artifact_health_reason=missing" in warnings[0]
        assert panel.industrial_cv_promotion_audit_context == {}
    finally:
        widget.close()
        widget.deleteLater()
        _APP.processEvents()


def test_apply_markup_promotion_rolls_back_partial_canvas_mutation(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path,
) -> None:
    import screen_selector.selector.persistence.serializers as serializers

    _patch_promotion_apply_gate(monkeypatch)
    monkeypatch.setattr(
        workspace_module,
        "_validate_industrial_promotion_patch_for_apply",
        lambda panel, patch, review: None,
    )
    monkeypatch.setattr(
        serializers,
        "screen_element_from_dict",
        _promotion_screen_element_from_dict,
    )
    review = _promotion_review_payload()
    patch = _promotion_feature_patch_payload(review)
    panel = _promotion_apply_panel(review, patch)
    store = _configure_promotion_apply_store(
        panel,
        tmp_path,
        review,
        write_source_artifact=True,
    )
    panel.canvas_controller = _CanvasForFeaturePromotionApply(fail_after_add=True)
    panel.industrial_cv_promotion_audit_context = (
        workspace_module._industrial_promotion_audit_context_from_ui(
            panel,
            patch=patch,
            review=review,
        )
    )

    with pytest.raises(RuntimeError, match="failed after mutation"):
        workspace_module.apply_industrial_cv_markup_promotion_patch(panel)

    audit = panel.industrial_cv_markup_promotion_audit_result
    snapshot = industrial_workspace_snapshot(panel)
    assert panel.canvas_controller.features_map == {}
    assert panel.industrial_cv_promotion_audit_context == {}
    assert not hasattr(panel, "industrial_cv_markup_promotion_result")
    assert audit["status"] == "failed"
    assert audit["persistence"]["status"] == "persisted"
    assert audit["rollback"]["attempted"] is True
    assert audit["rollback"]["success"] is True
    assert store.list_promotion_apply_audits()[0].status == "failed"
    assert snapshot["promotion_patch"]["state"] == "failed"
    assert snapshot["promotion_patch"]["rollback_success"] is True


def test_promotion_patch_validation_rejects_decision_mismatch_before_provider() -> None:
    review = _promotion_review_payload()
    panel = SimpleNamespace(
        industrial_cv_run={"run_id": str(review["run_id"])},
        industrial_cv_markup_refs_ref=(
            "runs/run_review_candidates/artifacts/markup_refs.json"
        ),
    )
    patch = _promotion_patch_payload(review, decision_id="review_other")

    with pytest.raises(ValueError, match="decision_id does not match"):
        workspace_module._validate_industrial_promotion_patch_for_apply(
            panel,
            patch,
            review,
        )


def test_promotion_patch_validation_rejects_markup_refs_mismatch_before_provider() -> None:
    review = _promotion_review_payload()
    panel = SimpleNamespace(
        industrial_cv_run={"run_id": str(review["run_id"])},
        industrial_cv_markup_refs_ref=(
            "runs/run_review_candidates/artifacts/markup_refs.json"
        ),
    )
    patch = _promotion_patch_payload(
        review,
        markup_refs_ref="runs/run_review_candidates/artifacts/stale_markup_refs.json",
    )

    with pytest.raises(ValueError, match="markup_refs_ref does not match"):
        workspace_module._validate_industrial_promotion_patch_for_apply(
            panel,
            patch,
            review,
        )
