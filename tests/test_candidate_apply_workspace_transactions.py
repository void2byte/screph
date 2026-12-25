from __future__ import annotations

from contextlib import contextmanager
from types import SimpleNamespace

import pytest

from screen_selector.cv.candidate_to_markup import CandidateToMarkupApplyPlan
from screen_selector.selector.domain.models import ScreenElement


class _TransactionalCanvas:
    def __init__(self, events: list[str]) -> None:
        self.events = events
        self.elements_cache: dict[str, ScreenElement] = {}

    @contextmanager
    def canonical_markup_apply_transaction(self):
        self.events.append("begin")
        try:
            yield
        except Exception:
            self.events.append("discard")
            raise
        else:
            self.events.append("commit")

    def create_element(self, element: ScreenElement) -> str:
        self.elements_cache[element.id] = element
        self.events.append("add")
        return element.id

    def remove_element(self, element_id: str) -> None:
        self.elements_cache.pop(element_id)
        self.events.append("remove")


_WORKSPACE_CASES = (
    (
        "screen_selector.cv.panel.general_image_workspace",
        "apply_general_image_cv_markup_promotion_patch",
        "general_image_cv_markup_promotion_patch",
        "_accepted_general_image_review_for_promotion",
        "_validate_general_image_promotion_patch_for_apply",
        "_canvas_controller_for_promotion",
        "_refresh_after_promotion_apply",
        "refresh_general_image_cv_workspace",
        None,
    ),
    (
        "screen_selector.cv.panel.gui_automation_workspace",
        "apply_gui_automation_cv_markup_promotion_patch",
        "gui_automation_cv_markup_promotion_patch",
        "_accepted_gui_automation_review_for_promotion",
        "_validate_gui_automation_promotion_patch_for_apply",
        "_canvas_controller_for_promotion",
        "_refresh_after_promotion_apply",
        "refresh_gui_automation_cv_workspace",
        None,
    ),
    (
        "screen_selector.cv.panel.ground_robotics_workspace",
        "apply_ground_robotics_cv_markup_promotion_patch",
        "ground_robotics_cv_markup_promotion_patch",
        "_accepted_ground_robotics_review_for_promotion",
        "_validate_ground_robotics_promotion_patch_for_apply",
        "_canvas_controller_for_promotion",
        "_refresh_after_promotion_apply",
        "refresh_ground_robotics_cv_workspace",
        "_ensure_ground_robotics_workflow_ready",
    ),
)


@pytest.mark.parametrize("case", _WORKSPACE_CASES)
@pytest.mark.parametrize("refresh_fails", (False, True))
def test_mode_workspace_apply_commits_or_rolls_back_atomically(
    monkeypatch: pytest.MonkeyPatch,
    case: tuple[str, ...],
    refresh_fails: bool,
) -> None:
    (
        module_name,
        apply_name,
        patch_attr,
        accepted_name,
        validate_name,
        canvas_name,
        refresh_after_name,
        refresh_workspace_name,
        readiness_name,
    ) = case
    module = __import__(module_name, fromlist=["*"])
    events: list[str] = []
    canvas = _TransactionalCanvas(events)
    element = ScreenElement(
        id="candidate_target",
        uuid_val="candidate-target-uuid",
        name="Candidate target",
        x1=1,
        y1=2,
        x2=11,
        y2=12,
    )
    apply_plan = CandidateToMarkupApplyPlan(
        patch={},
        operation="create",
        target_kind="element",
        target=element,
        preview={"state": "ready"},
    )
    panel = SimpleNamespace()
    setattr(
        panel,
        patch_attr,
        {
            "schema_version": "test-promotion.v1",
            "markup_candidate_id": "candidate_1",
            "decision_id": "decision_1",
        },
    )

    monkeypatch.setattr(module, accepted_name, lambda *_args, **_kwargs: {})
    monkeypatch.setattr(module, validate_name, lambda *_args, **_kwargs: None)
    monkeypatch.setattr(module, canvas_name, lambda *_args, **_kwargs: canvas)
    monkeypatch.setattr(
        "screen_selector.cv.candidate_to_markup.prepare_candidate_to_markup_apply",
        lambda *_args, **_kwargs: apply_plan,
    )
    monkeypatch.setattr(
        module,
        refresh_workspace_name,
        lambda *_args, **_kwargs: events.append("workspace"),
    )
    if readiness_name:
        monkeypatch.setattr(
            module,
            readiness_name,
            lambda *_args, **_kwargs: None,
        )

    if refresh_fails:
        def fail_refresh(*_args, **_kwargs):
            raise RuntimeError("refresh failed")

        monkeypatch.setattr(module, refresh_after_name, fail_refresh)
        with pytest.raises(RuntimeError, match="refresh failed"):
            getattr(module, apply_name)(panel)
        assert canvas.elements_cache == {}
        assert events == ["begin", "add", "remove", "discard"]
    else:
        monkeypatch.setattr(
            module,
            refresh_after_name,
            lambda *_args, **_kwargs: events.append("refresh"),
        )
        result = getattr(module, apply_name)(panel)
        assert result["applied"] is True
        assert list(canvas.elements_cache) == [element.id]
        assert events == ["begin", "add", "refresh", "commit", "workspace"]
