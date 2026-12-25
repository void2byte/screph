"""Native authorship and exact owner receipts; contains no Explorer detector."""

from hashlib import sha256
from time import monotonic

from PySide6.QtCore import Qt
from PySide6.QtTest import QTest

from .agent_setup import prepare_agent
from .base import PrerequisiteUnavailable
from .code_candidate_receipt import resolve_code_candidate
from .delegated_workflow import (
    _action_evidence, _owner_evidence, _job_observations, _matching_code_observation,
    _trusted_saved_project_receipt, _delegated_at_boundary,
)
from .explorer_demo_consent import OwnedExplorerConsent
from .explorer_demo_content import AUTHORING_LIMIT_SECONDS, TASK
from .explorer_items_evidence import freeze_linear_code_project, actual_agent_cv_run
from .explorer_items_program import freeze_candidate
from .native_code_budget import register_native_code_budget
from .owned_code_sessions import register_owned_code_cleanup


def author_click_program(ex, present):
    for key, value in (("ai_agent.context.allow_images", True),
                       ("ai_agent.context.default_payload_mode", "text_with_images"),
                       ("ai_agent.context.attachment_retention_mode", "full_project_artifacts"),
                       ("ai_agent.competencies.cv.enabled", True),
                       ("codex_agent.use_desktop_ui", False)):
        ex.preserve_setting(key, value)
    release_environment = register_native_code_budget(ex)
    register_owned_code_cleanup(ex)
    window = yield from prepare_agent(ex, require_image=True)
    ex.delegated_window = window
    yield from present(window, "task")
    mode = window.views.task_mode_combo
    yield from ex.presentation.choose(mode, "delegated")
    attachment = window.views.frame_attachment
    page = attachment
    while page is not None and window.views.tabs.indexOf(page) < 0:
        page = page.parentWidget()
    if page is not None:
        window.views.tabs.setCurrentWidget(page)
    window.showMaximized()
    from ..agent_composer import activate_composer_action
    yield from activate_composer_action(ex, window, attachment.capture_action, present=True)
    attached = attachment.frame
    if attached is None:
        raise RuntimeError("Agent attachment contains no construction pixels")
    before = {row.get("request_id") for row in window.runtime.history_store.load_recent(limit=500)}
    window.set_initial_task(TASK)
    with OwnedExplorerConsent(window, ex, attached) as consent:
        yield from ex.presentation.click(window.views.send_btn)
    ex.final_evidence["task_request"] = {"sha256": sha256(TASK.encode()).hexdigest(), "submitted": True,
        "artifact_consent_clicks": len(consent.clicks), "oracle_transmitted": False}
    # Compact Agent mode can hide this window while the domain owner works.
    # Finish its spoken scene before recording the stable authoring surface.
    from application_test_lab.narration import finish_speaking
    yield from finish_speaking(ex)
    ex.recording.end_step()
    ex.host = ex.selector
    ex.presentation.set_host(ex.selector)
    ex.selector.showMaximized()
    ex.recording.start_step({"id": "authoring"}, "Работа встроенного агента на Canvas и в панели компьютерного зрения", record=True)
    # Preparation includes the selected native Code turn and its real checks.
    # Ordinary replay uses the frozen reply and does not enter this wait.
    deadline = monotonic() + AUTHORING_LIMIT_SECONDS
    ex.final_evidence["authoring_limits"] = {
        "max_actions": 24, "duration_seconds": AUTHORING_LIMIT_SECONDS,
        "code_native_request_seconds": ex.context.model_budget.limits.native_request_seconds,
        "preparation_only": True,
    }

    def finished():
        grant = getattr(window._delegated_execution, "grant", None)
        if grant is not None:
            grant.max_actions = min(grant.max_actions, 24)
            grant.duration_seconds = min(grant.duration_seconds, AUTHORING_LIMIT_SECONDS)
        if monotonic() >= deadline:
            window.stop_task()
            raise RuntimeError("Explorer preparation exceeded its 30-minute limit")
        return _delegated_at_boundary(window)

    yield ex.wait(finished, "Embedded Agent completed the small delegated task", AUTHORING_LIMIT_SECONDS + 5)
    release_environment()
    records = [row for row in window.runtime.history_store.load_recent(limit=500)
               if row.get("request_id") not in before]
    actions = _action_evidence(window.store.load_actions(limit=100)) + _owner_evidence(records)
    jobs = _job_observations(window._task_state.decisions)
    ex.final_evidence.update(task_phase=window._task_state.phase, agent_actions=actions,
        job_observations=jobs, agent_usage=window._usage_accumulator.snapshot())
    ex.check("Construction pixels reached the selected model", attached.reference()["sha256"],
        window._task_state.image_digests.get(attached.image_id),
        matches=window._task_state.image_digests.get(attached.image_id) == attached.reference()["sha256"])
    if window._task_state.phase != "completed":
        raise PrerequisiteUnavailable("Embedded Agent stopped at " + window._task_state.phase)
    applied = {row.get("action_kind") for row in records
        if row.get("event") == "action_apply" and row.get("status") == "applied"}
    required = {"cv.create_pipeline_draft", "cv.patch_pipeline_spec", "cv.review_pipeline_code", "cv.assign_current_workflow"}
    ex.check("Agent authored, reviewed and bound the recipe", sorted(required), sorted(applied),
        matches=required.issubset(applied))
    ex.final_evidence["actual_agent_cv_run"] = actual_agent_cv_run(records)
    save = _trusted_saved_project_receipt(window, ex.canvas, records)
    frozen = freeze_linear_code_project(save["saved_project_path"], ex.output)
    from screen_selector.cv.programmable.runtime_selection import selected_cv_python
    frozen["python_executable"] = selected_cv_python(panel=ex.panel)
    status = _matching_code_observation(actions, jobs, trusted_receipt=save["saved_receipt"],
                                        report_receipt=save["report_receipt"])
    if (status is None or status.get("completion_status") != "completed"
            or not status.get("result_observed") or status.get("observed_state") != "terminal"):
        raise PrerequisiteUnavailable("Code agent has not completed the exact saved-project task")
    candidate = freeze_candidate(resolve_code_candidate(window, saved_receipt=save["saved_receipt"],
                                                        observation=status), ex.output / "frozen-code")
    from .explorer_demo_recording import capture_code_reply
    ex.final_evidence["recorded_code_reply"] = capture_code_reply(status)
    ex.final_evidence.update(frozen_cv=frozen, frozen_code=candidate,
        trusted_project_save={"saved_project_path": save["saved_project_path"], "saved_receipt": save["saved_receipt"]},
        code_native_execution=status.get("native_execution", {}))
    return frozen, candidate, save
