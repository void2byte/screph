"""Ground review freshness, isolated from CV geometry and Canvas mutation."""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from screen_selector.cv.app_mode import AppMode, is_selectable_app_mode
from screen_selector.cv.ground_robotics.domain.review import GroundRoboticsReviewDecision
from screen_selector.cv.ground_robotics import review_repository
from screen_selector.cv.ground_robotics.review_repository import GroundRoboticsReviewMixin
from screen_selector.cv.ground_robotics.store_helpers import (
    _append_jsonl,
    _latest_accepted_review_for_candidate,
)
from screen_selector.cv.ground_robotics.workflow_status import (
    GROUND_ROBOTICS_DEV_WORKSPACE_ENV,
    ground_robotics_workflow_status,
)
from screen_selector.cv.panel import ground_robotics_workspace as workspace


def _decision(decision_id="a", decision="accepted", **kwargs):
    fields = dict(
        decision_id=decision_id,
        decision=decision,
        source_id="source-a",
        markup_candidate_id="candidate-a",
        artifact_ref="sources/source-a/markup_refs.json",
        created_at="2026-09-20T00:00:00Z",
    )
    fields.update(kwargs)
    return GroundRoboticsReviewDecision(**fields)


class _ReviewJournal(GroundRoboticsReviewMixin):
    """Real JSONL reader/builder; the candidate package is a fixture."""

    def __init__(self, root: Path):
        self.root = root

    def _review_decisions_path(self):
        return self.root / "review" / "decisions.jsonl"

    def read_markup_refs(self, *, source_id):
        return SimpleNamespace(
            source_id=source_id,
            refs=(SimpleNamespace(markup_candidate_id="candidate-a"),),
        )

    def record(self, decision):
        _append_jsonl(self._review_decisions_path(), decision.to_dict())


@pytest.fixture
def journal(tmp_path):
    return _ReviewJournal(tmp_path)


@pytest.fixture
def panel(journal, monkeypatch):
    accepted = _decision()
    journal.record(accepted)
    factory = Mock(return_value=journal)
    monkeypatch.setattr(
        workspace, "GroundRoboticsMarkupStore", SimpleNamespace(at=factory)
    )
    monkeypatch.setenv(GROUND_ROBOTICS_DEV_WORKSPACE_ENV, "1")
    return SimpleNamespace(
        ground_robotics_cv_store_root=journal.root,
        ground_robotics_cv_session_id="session-a",
        ground_robotics_cv_review_decision=accepted.to_dict(),
        ground_robotics_cv_markup_refs={"source_id": "source-a", "refs": []},
        ground_robotics_cv_markup_promotion_patch={
            "decision_id": "a",
            "markup_candidate_id": "candidate-a",
            "element_id": "ground_robotics_candidate-a",
        },
        canvas_controller=SimpleNamespace(create_element=Mock()),
    )


@pytest.mark.parametrize("states,expected", [
    ((), None),
    (("rejected",), None),
    (("accepted",), "0"),
    (("accepted", "rejected"), None),
    (("accepted", "needs_rework"), None),
    (("accepted", "rejected", "accepted"), "2"),
    (("accepted", "accepted"), "1"),
])
def test_latest_matching_record_controls_acceptance(states, expected):
    decisions = tuple(_decision(str(i), state) for i, state in enumerate(states))
    before = [item.to_dict() for item in decisions]
    result = _latest_accepted_review_for_candidate(
        decisions, source_id="source-a", markup_candidate_id="candidate-a"
    )
    assert (result.decision_id if result else None) == expected
    assert [item.to_dict() for item in decisions] == before


@pytest.mark.parametrize("source,candidate", [
    ("source-b", "candidate-a"),
    ("source-a", "candidate-b"),
    ("source-a", ""),  # An artifact-level review is not a wildcard.
    ("SOURCE-A", "candidate-a"),
    ("source-a", "CANDIDATE-A"),
])
def test_other_pair_does_not_revoke_acceptance(source, candidate):
    accepted = _decision()
    other = _decision("b", "rejected", source_id=source, markup_candidate_id=candidate)
    assert _latest_accepted_review_for_candidate(
        (accepted, other), source_id="source-a", markup_candidate_id="candidate-a"
    ) is accepted


def test_query_normalization_is_not_broadened():
    accepted = _decision(source_id=" source-a ", markup_candidate_id=" candidate-a ")
    assert _latest_accepted_review_for_candidate(
        (accepted,), source_id="source-a", markup_candidate_id=" candidate-a "
    ) is accepted
    assert _latest_accepted_review_for_candidate(
        (accepted,), source_id=" source-a ", markup_candidate_id="candidate-a"
    ) is None


def test_append_order_not_timestamp_artifact_or_run_metadata(journal):
    journal.record(_decision(created_at="2026-09-21T00:00:00Z", metadata={"run_id": "r1"}))
    journal.record(_decision(
        "b", "rejected", created_at="2026-09-19T00:00:00Z",
        artifact_ref="runs/r2/obstacles.jsonl", metadata={"run_id": "r2"},
    ))
    decisions = journal.list_review_decisions()
    assert [row.decision_id for row in decisions] == ["a", "b"]
    assert _latest_accepted_review_for_candidate(
        decisions, source_id="source-a", markup_candidate_id="candidate-a"
    ) is None


@pytest.mark.parametrize("state", ["rejected", "needs_rework"])
def test_repository_prepare_stops_before_geometry_after_revocation(
    journal, monkeypatch, state
):
    journal.record(_decision())
    journal.record(_decision("b", state))
    before = journal._review_decisions_path().read_bytes()
    promotion = Mock(side_effect=AssertionError("revoked review reached geometry builder"))
    monkeypatch.setattr(
        review_repository, "promote_ground_robotics_markup_ref_to_screen_element",
        promotion,
    )
    with pytest.raises(ValueError, match="accepted review"):
        journal.build_markup_promotion_patch(
            source_id="source-a", markup_candidate_id=" candidate-a "
        )
    promotion.assert_not_called()
    assert journal._review_decisions_path().read_bytes() == before


@pytest.mark.parametrize("state", ["rejected", "needs_rework"])
@pytest.mark.parametrize("operation", [
    workspace.prepare_ground_robotics_cv_markup_promotion_patch,
    workspace.apply_ground_robotics_cv_markup_promotion_patch,
])
def test_workspace_rechecks_journal_before_prepare_or_apply(
    panel, journal, monkeypatch, state, operation
):
    journal.record(_decision("b", state))
    before = journal._review_decisions_path().read_bytes()
    old_patch = dict(panel.ground_robotics_cv_markup_promotion_patch)
    provider = Mock(side_effect=AssertionError("revoked review reached provider"))
    monkeypatch.setattr(workspace, "GroundRoboticsCvAgentProvider", provider)
    with pytest.raises(ValueError, match="accepted"):
        operation(panel)
    provider.assert_not_called()
    panel.canvas_controller.create_element.assert_not_called()
    assert panel.ground_robotics_cv_markup_promotion_patch == old_patch
    assert not hasattr(panel, "ground_robotics_cv_markup_promotion_result")
    assert journal._review_decisions_path().read_bytes() == before


def test_reacceptance_refreshes_geometry_but_invalidates_old_patch(panel, journal, monkeypatch):
    current = _decision(
        "c", edited_geometry={"type": "rect", "x": 10, "y": 20, "w": 30, "h": 40}
    )
    journal.record(current)
    resolved = workspace._accepted_ground_robotics_review_for_promotion(panel)
    assert resolved == current.to_dict()
    assert panel.ground_robotics_cv_review_decision["decision_id"] == "a"
    provider = Mock(side_effect=AssertionError("stale patch reached provider"))
    monkeypatch.setattr(workspace, "GroundRoboticsCvAgentProvider", provider)
    with pytest.raises(ValueError, match="decision_id is stale"):
        workspace.apply_ground_robotics_cv_markup_promotion_patch(panel)
    provider.assert_not_called()
    panel.canvas_controller.create_element.assert_not_called()


def test_workspace_uses_selected_pair_not_last_source_record(panel, journal):
    journal.record(_decision("other", "rejected", source_id="source-b"))
    journal.record(_decision("artifact", "rejected", markup_candidate_id=""))
    assert workspace._accepted_ground_robotics_review_for_promotion(panel)["decision_id"] == "a"


@pytest.mark.parametrize("attribute", [
    "ground_robotics_cv_review_decision", "ground_robotics_cv_review_draft",
])
@pytest.mark.parametrize("empty_file", [False, True], ids=["missing", "empty"])
def test_empty_bound_journal_never_falls_back_to_cached_acceptance(
    panel, journal, attribute, empty_file
):
    accepted = panel.ground_robotics_cv_review_decision
    del panel.ground_robotics_cv_review_decision
    setattr(panel, attribute, accepted)
    if empty_file:
        journal._review_decisions_path().write_text("", encoding="utf-8")
    else:
        journal._review_decisions_path().unlink()
    with pytest.raises(ValueError, match="accepted"):
        workspace._accepted_ground_robotics_review_for_promotion(panel)


def test_corrupt_journal_is_not_hidden_by_cache(panel, journal):
    journal._review_decisions_path().write_text("{invalid json\n", encoding="utf-8")
    with pytest.raises(ValueError):
        workspace._accepted_ground_robotics_review_for_promotion(panel)


def test_journal_io_error_is_not_hidden_by_cache(panel, journal, monkeypatch):
    monkeypatch.setattr(
        journal, "list_review_decisions", Mock(side_effect=OSError("read failed"))
    )
    with pytest.raises(OSError, match="read failed"):
        workspace._accepted_ground_robotics_review_for_promotion(panel)


@pytest.mark.parametrize("missing", [
    "ground_robotics_cv_store_root", "ground_robotics_cv_session_id",
])
def test_partial_binding_cannot_become_transient_acceptance(panel, missing):
    setattr(panel, missing, None)
    with pytest.raises(ValueError, match="store_root and session_id"):
        workspace._accepted_ground_robotics_review_for_promotion(panel)
    workspace.GroundRoboticsMarkupStore.at.assert_not_called()


def test_binding_aliases_have_same_authority(panel, journal):
    panel.ground_robotics_store_root = panel.ground_robotics_cv_store_root
    panel.ground_robotics_session_id = panel.ground_robotics_cv_session_id
    del panel.ground_robotics_cv_store_root, panel.ground_robotics_cv_session_id
    journal.record(_decision("b", "rejected"))
    with pytest.raises(ValueError, match="accepted"):
        workspace._accepted_ground_robotics_review_for_promotion(panel)


@pytest.mark.parametrize("patch_id", ["a", "", None])
def test_transient_reacceptance_also_invalidates_old_or_missing_patch_id(
    monkeypatch, patch_id
):
    panel = SimpleNamespace(ground_robotics_cv_review_decision=_decision("c").to_dict())
    review = workspace._accepted_ground_robotics_review_for_promotion(panel)
    provider = Mock(side_effect=AssertionError("stale decision reached provider"))
    monkeypatch.setattr(workspace, "GroundRoboticsCvAgentProvider", provider)
    with pytest.raises(ValueError, match="decision_id is stale"):
        workspace._validate_ground_robotics_promotion_patch_for_apply(
            panel,
            {"decision_id": patch_id, "markup_candidate_id": "candidate-a",
             "element_id": "e"},
            review,
        )
    provider.assert_not_called()


def test_current_decision_continues_to_existing_provider_validation(panel, monkeypatch):
    class ExistingValidationReached(Exception):
        pass

    provider = Mock(side_effect=ExistingValidationReached)
    monkeypatch.setattr(workspace, "GroundRoboticsCvAgentProvider", provider)
    review = workspace._accepted_ground_robotics_review_for_promotion(panel)
    with pytest.raises(ExistingValidationReached):
        workspace._validate_ground_robotics_promotion_patch_for_apply(
            panel, panel.ground_robotics_cv_markup_promotion_patch, review
        )
    provider.assert_called_once_with()
    panel.canvas_controller.create_element.assert_not_called()


@pytest.mark.parametrize("operation", [
    workspace.prepare_ground_robotics_cv_markup_promotion_patch,
    workspace.apply_ground_robotics_cv_markup_promotion_patch,
])
def test_default_workflow_still_blocks_both_operations(panel, monkeypatch, operation):
    monkeypatch.delenv(GROUND_ROBOTICS_DEV_WORKSPACE_ENV, raising=False)
    assert ground_robotics_workflow_status()["workflow_ready"] is False
    assert not is_selectable_app_mode(AppMode.GROUND_ROBOTICS)
    with pytest.raises(RuntimeError, match="deferred"):
        operation(panel)
    panel.canvas_controller.create_element.assert_not_called()
    workspace.GroundRoboticsMarkupStore.at.assert_not_called()


@pytest.mark.parametrize("attribute", [
    "ground_robotics_cv_review_decision", "ground_robotics_cv_review_draft",
])
def test_reprepare_dispatches_current_review_not_cached_payload(
    panel, journal, monkeypatch, attribute
):
    cached = panel.ground_robotics_cv_review_decision
    del panel.ground_robotics_cv_review_decision
    setattr(panel, attribute, cached)
    journal.record(_decision("b", "rejected"))
    current = _decision(
        "c", edited_geometry={"type": "rect", "x": 7, "y": 8, "w": 9, "h": 10},
        notes="Corrected after rejection", created_at="2026-09-19T00:00:00Z",
    )
    journal.record(current)
    before = journal._review_decisions_path().read_bytes()
    old_patch = dict(panel.ground_robotics_cv_markup_promotion_patch)

    class PreviewDispatchReached(Exception):
        pass

    # Stop at the real prepare function's provider boundary, not a fake apply.
    provider = Mock()
    provider.preview.side_effect = PreviewDispatchReached
    factory = Mock(return_value=provider)
    monkeypatch.setattr(workspace, "GroundRoboticsCvAgentProvider", factory)
    with pytest.raises(PreviewDispatchReached):
        workspace.prepare_ground_robotics_cv_markup_promotion_patch(panel)
    factory.assert_called_once_with()
    provider.preview.assert_called_once()
    command = provider.preview.call_args.args[0]
    assert command.kind == "cv.ground_robotics.prepare_markup_promotion_patch"
    assert command.payload["review_decision"] == current.to_dict()
    assert command.payload["markup_candidate_id"] == current.markup_candidate_id
    assert getattr(panel, attribute) == cached
    assert journal._review_decisions_path().read_bytes() == before
    assert panel.ground_robotics_cv_markup_promotion_patch == old_patch
    panel.canvas_controller.create_element.assert_not_called()
