from __future__ import annotations

from pathlib import Path

from screen_selector.selector.application.presentation_processing_view_model import (
    PresentationProcessingViewModel,
)
from screen_selector.selector.domain.presentation_processing import (
    PresentationProcessingIssue,
    PresentationProcessingState,
    PresentationProcessingStatus,
)


class _Processing:
    def __init__(self) -> None:
        self.state = PresentationProcessingState(
            status=PresentationProcessingStatus.DIRTY,
            state_revision=2,
        )
        self.blocker = ""

    def processing_state(self, _presentation_id):
        return self.state

    def run_blocker(self, _presentation_id):
        return self.blocker


def test_view_model_is_qt_free_and_owns_complete_apply_action_state() -> None:
    source = Path(
        "screen_selector/selector/application/presentation_processing_view_model.py"
    ).read_text(encoding="utf-8")
    assert "PySide6" not in source

    processing = _Processing()
    model = PresentationProcessingViewModel(processing)

    dirty = model.state_for("working-a", scheduler_running=False)
    assert dirty.dirty is True
    assert dirty.can_apply is True
    assert dirty.action_text == "Обновить"
    assert dirty.action_style == "accent"

    running = model.state_for("working-a", scheduler_running=True)
    assert running.can_apply is False
    assert running.action_text == "Обновляется…"
    assert running.action_style == ""
    assert "выполняется" in running.action_tooltip


def test_view_model_exposes_retryable_error_and_fail_closed_stale_state() -> None:
    processing = _Processing()
    model = PresentationProcessingViewModel(processing)
    processing.state = PresentationProcessingState(
        status=PresentationProcessingStatus.ERROR,
        state_revision=3,
        issues=(PresentationProcessingIssue("worker_failed", "boom"),),
    )

    retry = model.state_for("working-a", scheduler_running=False)
    assert retry.can_apply is True
    assert retry.issue_code == "worker_failed"
    assert retry.issue_message == "boom"

    processing.state = PresentationProcessingState(
        status=PresentationProcessingStatus.STALE,
        state_revision=4,
    )
    processing.blocker = "processing_stale"
    stale = model.state_for("working-a", scheduler_running=False)
    assert stale.can_apply is False
    assert stale.blocker == "processing_stale"
    assert "processing_stale" in stale.action_tooltip


def test_presentation_stack_uses_public_params_api_and_scheduler_is_not_ui_owner() -> None:
    stack_source = Path(
        "screen_selector/selector/ui/image_inspection/presentation_processing_stack.py"
    ).read_text(encoding="utf-8")
    assert "params_editor._form" not in stack_source
    view_source = Path(
        "screen_selector/selector/ui/image_inspection/presentation_processing_view.py"
    ).read_text(encoding="utf-8")
    assert "params_editor._form" not in view_source
    assert "method_params_editor.set_form_spacing(2)" in view_source
    assert "PresentationProcessingPanelView" in stack_source
    assert "apply_btn.setEnabled" not in stack_source
    assert "manage_panel_controls=False" in stack_source
