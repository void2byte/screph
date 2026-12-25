from __future__ import annotations

import pytest

from screen_selector.selector.domain.canvas_diagnostics import (
    CanvasIssue,
    CanvasIssueCategory,
    CanvasOperationRejected,
    CanvasOperationResult,
)


def test_failed_result_requires_a_diagnostic_and_explicit_ok_check() -> None:
    with pytest.raises(ValueError, match="requires an issue"):
        CanvasOperationResult(succeeded=False)

    issue = CanvasIssue(
        "canvas_fixture_rejected",
        "Fixture rejected.",
        CanvasIssueCategory.USER_REJECTION,
        {"pane_id": "view_b"},
    )
    result = CanvasOperationResult.failure(issue)

    assert result.ok is False
    assert result.primary_issue is issue
    with pytest.raises(TypeError, match=r"\.ok"):
        bool(result)


def test_success_with_issues_is_an_explicit_degraded_result() -> None:
    warning = CanvasIssue(
        "canvas_fixture_degraded",
        "Optional state was skipped.",
        CanvasIssueCategory.STALE_INPUT,
    )

    result = CanvasOperationResult.success("usable", issues=(warning,))

    assert result.ok is True
    assert result.degraded is True
    assert result.value == "usable"
    assert result.primary_issue is warning


def test_rejection_preserves_the_same_issue_identity_and_context() -> None:
    issue = CanvasIssue(
        "canvas_workspace_pane_missing",
        "Pane is missing.",
        CanvasIssueCategory.STALE_INPUT,
        {"pane_id": "view_b", "workspace_revision": 7},
    )

    rejected = CanvasOperationRejected(issue)

    assert rejected.issue is issue
    assert rejected.code == issue.code
    assert rejected.context == dict(issue.context)
    with pytest.raises(TypeError):
        issue.context["pane_id"] = "primary"
