"""A superseded acceptance cannot authorize a new Industrial canonical apply."""

from __future__ import annotations

from copy import deepcopy
from types import SimpleNamespace

import pytest

from screen_selector.cv.industrial.store_helpers import (
    _accepted_review_for_promotion_audit,
    _latest_accepted_review_for_candidate,
)


_SCOPE = {
    "run_id": "run_1",
    "run_ref": "runs/run_1/run.json",
    "markup_candidate_id": "industrial:run_1:inspect:component:component_001",
}


def _row(decision_id: str, decision: str, **changes: object) -> SimpleNamespace:
    # These predicates consume already validated rows; DTO validation is separate.
    return SimpleNamespace(
        **{
            **_SCOPE,
            "decision_id": decision_id,
            "decision": decision,
            "created_at": "2026-09-20T00:00:00Z",
            "edited_geometry": None,
            **changes,
        }
    )


@pytest.mark.parametrize("later_decision", ["rejected", "needs_rework"])
def test_later_nonacceptance_revokes_draft_and_new_audit(later_decision: str) -> None:
    accepted = _row("accept_1", "accepted")
    later = _row("later", later_decision)
    rows = (accepted, later)
    before = deepcopy(rows)

    assert _latest_accepted_review_for_candidate(rows, **_SCOPE) is None
    assert _accepted_review_for_promotion_audit(
        rows, decision_id=accepted.decision_id, **_SCOPE
    ) is None
    assert rows == before


@pytest.mark.parametrize("intermediate", [(), ("rejected",), ("needs_rework",)])
def test_new_acceptance_supersedes_old_confirmation(intermediate: tuple[str, ...]) -> None:
    old = _row("accept_1", "accepted")
    current = _row("accept_2", "accepted", edited_geometry={"revision": 2})
    rows = (old, *(_row("intermediate", state) for state in intermediate), current)

    assert _latest_accepted_review_for_candidate(rows, **_SCOPE) is current
    assert _accepted_review_for_promotion_audit(
        rows, decision_id=old.decision_id, **_SCOPE
    ) is None
    assert _accepted_review_for_promotion_audit(
        rows, decision_id=current.decision_id, **_SCOPE
    ) is current


@pytest.mark.parametrize("change", [
    {"run_id": "run_other"},
    {"run_ref": "runs/run_other/run.json"},
    {"markup_candidate_id": "candidate_other"},
])
def test_unrelated_rejection_does_not_revoke_acceptance(change: dict[str, str]) -> None:
    accepted = _row("accept_1", "accepted")
    rows = (accepted, _row("reject_other", "rejected", **change))

    assert _latest_accepted_review_for_candidate(rows, **_SCOPE) is accepted
    assert _accepted_review_for_promotion_audit(
        rows, decision_id=accepted.decision_id, **_SCOPE
    ) is accepted


@pytest.mark.parametrize("rows", [(), (_row("reject_only", "rejected"),)])
def test_no_current_acceptance_cannot_authorize_apply(rows: tuple[SimpleNamespace, ...]) -> None:
    assert _latest_accepted_review_for_candidate(rows, **_SCOPE) is None
    assert _accepted_review_for_promotion_audit(
        rows, decision_id="missing", **_SCOPE
    ) is None


def test_append_order_not_timestamps_controls_supersession() -> None:
    accepted = _row("accept_1", "accepted", created_at="2026-09-20T12:00:00Z")
    # A later append may have an earlier timestamp; do not sort by wall clock.
    rejected = _row("reject_1", "rejected", created_at="2026-09-20T11:00:00Z")
    rows = (accepted, rejected)

    assert _latest_accepted_review_for_candidate(rows, **_SCOPE) is None
    assert _accepted_review_for_promotion_audit(
        rows, decision_id=accepted.decision_id, **_SCOPE
    ) is None


def test_existing_empty_run_ref_matching_is_preserved() -> None:
    accepted = _row("accept_1", "accepted", run_ref="")
    assert _latest_accepted_review_for_candidate((accepted,), **_SCOPE) is accepted
    rows = (accepted, _row("reject_1", "rejected", run_ref=""))
    assert _latest_accepted_review_for_candidate(rows, **_SCOPE) is None
    assert _accepted_review_for_promotion_audit(
        rows, decision_id=accepted.decision_id, **_SCOPE
    ) is None


@pytest.mark.parametrize("requested_id", ["missing", "", "accept_other"])
def test_audit_requires_exact_current_decision_id(requested_id: str) -> None:
    rows = (_row("accept_1", "accepted"),)
    assert _accepted_review_for_promotion_audit(
        rows, decision_id=requested_id, **_SCOPE
    ) is None


def test_existing_query_whitespace_normalization_is_preserved() -> None:
    accepted = _row("accept_1", "accepted")
    scope = {**_SCOPE, "markup_candidate_id": " " + _SCOPE["markup_candidate_id"] + " "}
    assert _accepted_review_for_promotion_audit(
        (accepted,), decision_id=" accept_1 ", **scope
    ) is accepted
