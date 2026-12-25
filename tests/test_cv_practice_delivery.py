"""History is not authority; all entry points keep the CV owner and policy."""
from copy import deepcopy
from dataclasses import replace
import json
from types import SimpleNamespace

import pytest
from PySide6.QtWidgets import QComboBox, QWidget

from ai_agent import AIAgentRuntime, ActionRequest, AgentContextSnapshot
from ai_agent.contracts import ActionStatus
from ai_agent.history import AgentHistoryStore
from ai_agent.chat.tool_session import AgentToolSession
from ai_agent.chat.contracts import AgentChatRequest
from screen_selector.cv.practice.progress import PracticeProgressStore, PROGRESS_KEY, empty_progress
from screen_selector.cv.practice.state import PracticeState, Observation
from screen_selector.cv.practice.discovery import describe_practice
from screen_selector.cv.practice.catalog import EXERCISES
from screen_selector.cv.panel.roles import CVPanelRole
from screen_selector.cv.panel.constants import MODE_KEY_ROLE
from settings_core import SettingsIssueReporter, JsonSettingsStore, SettingsValidationError
from settings_core.stores import set_nested
from tests.test_ai_agent_cv_param_patch_routes import _SettingsManager


def test_progress_roundtrip_never_restores_document_evidence(tmp_path):
    path = tmp_path / "local.json"
    state = PracticeState(seen={"source", "compare"}, satisfied_now={"review": True},
                          bound_source=("private-project",), reviewed_job="old-job",
                          independent=True, transferred=True)
    state.last_attempt = dict(attempt_id="a" * 32, assessment="self_report", assisted=False,
                              rubric=("useful_boundary_visible", "background_noise_acceptable"),
                              job_id="old-job", transferred=False)
    PracticeProgressStore(path).save(state, reduced_motion=False)
    restored = PracticeState()
    store = PracticeProgressStore(path)
    store.restore(restored)
    assert restored.seen == state.seen
    assert restored.last_attempt["assessment"] == "self_report"
    assert not store.saved["reduced_motion"]
    assert not restored.independent and not restored.transferred and not restored.bound_source
    assert not restored.reviewed_job and restored.baseline is None
    assert restored.evaluate(Observation()) == "source"
    assert not any(restored.satisfied_now.values())
    raw = path.read_text(encoding="utf-8")
    assert "private-project" not in raw and "old-job" not in raw and "satisfied_now" not in raw
    store.reset(restored, reduced_motion=False)
    reset = PracticeProgressStore(path).saved
    assert reset["seen"] == [] and reset["last_attempt"] is None
    assert not reset["reduced_motion"]


@pytest.mark.parametrize("invalid", [
    dict(revision=2), dict(seen=["arbitrary-step"]), dict(seen=[{}]),
    dict(last_attempt={"assessment": []}), dict(reduced_motion="yes"),
    dict(source_path="C:/private"),
])
def test_invalid_or_new_revision_is_reported_without_silent_overwrite(tmp_path, invalid):
    path = tmp_path / "progress.json"
    payload = {}
    set_nested(payload, PROGRESS_KEY, empty_progress() | invalid)
    JsonSettingsStore(path).save(payload)
    before = path.read_bytes()
    reporter = SettingsIssueReporter()
    store = PracticeProgressStore(path, issue_reporter=reporter)
    assert store.saved == empty_progress()
    assert reporter.issues()[0].key == PROGRESS_KEY
    assert path.read_bytes() == before


def test_corrupt_store_and_failed_write_are_visible_and_retryable(tmp_path, monkeypatch):
    path = tmp_path / "progress.json"
    path.write_text("{", encoding="utf-8")
    reporter = SettingsIssueReporter()
    store = PracticeProgressStore(path, issue_reporter=reporter)
    assert reporter.issues()[0].key == "settings.load"
    assert path.read_text() == "{"
    state = PracticeState(seen={"roi"})
    with pytest.raises(SettingsValidationError, match="reload or explicitly reset"):
        store.save(state, reduced_motion=True)
    assert path.read_text() == "{" and store.saved["seen"] == []
    # A corrupt load is fail-closed until the owner accepts a repaired store.
    JsonSettingsStore(path).save({})
    assert store.service.load()
    assert store.service.load_error is None and store.service.has_accepted_load
    save = store.service.store.save
    monkeypatch.setattr(store.service.store, "save", lambda _: (_ for _ in ()).throw(PermissionError()))
    with pytest.raises(PermissionError):
        store.save(state, reduced_motion=True)
    assert store.saved["seen"] == []
    assert PracticeProgressStore(path).saved["seen"] == []
    monkeypatch.setattr(store.service.store, "save", save)
    store.save(state, reduced_motion=True)
    assert PracticeProgressStore(path).saved["seen"] == ["roi"]


@pytest.fixture
def practice(qtbot, tmp_path):
    panel = QWidget()
    qtbot.addWidget(panel)
    panel.single_method_box = QComboBox(panel)
    for index, exercise in enumerate(EXERCISES):
        panel.single_method_box.addItem(exercise.method_id)
        panel.single_method_box.setItemData(index, exercise.method_id, MODE_KEY_ROLE)
    panel.panel_role = CVPanelRole.MAIN_ROI
    panel._cv_shutdown = False
    panel.context_key = "project-a:roi-a"
    panel.current_selection_context_token = lambda: SimpleNamespace(stable_key=panel.context_key)
    panel.cv_practice_context = lambda guide_id=None: describe_practice(panel, guide_id)
    panel.opened = 0

    def open_card(guide_id=None):
        panel.opened += 1
        panel.opened_guide = guide_id
        return True

    panel.open_cv_practice = open_card
    settings = _SettingsManager({"ai_agent.enabled": True})
    runtime = AIAgentRuntime(settings_manager=settings, history_store=AgentHistoryStore(
        history_path=tmp_path / "history.jsonl", mirror_project_history=False))
    runtime.attach("cv", panel)
    context = AgentContextSnapshot(source="cv", competence="cv", session_id="task")
    return SimpleNamespace(panel=panel, runtime=runtime, settings=settings, context=context)


def proposal(practice):
    request = ActionRequest("cv.open_practice", input_payload={"guide_id": "selector.cv.edges_intro"},
                            context=practice.context)
    result = practice.runtime.preview_action(request)
    assert result.status == ActionStatus.PREVIEW, result
    assert practice.panel.opened == 0
    return replace(request, confirmed=True, preview_token=result.preview_token)


def test_finite_proposal_opens_once_with_confirmation(practice):
    request = proposal(practice)
    blocked = practice.runtime.apply_action(replace(request, confirmed=False))
    assert blocked.requires_confirmation and practice.panel.opened == 0
    result = practice.runtime.apply_action(request)
    assert result.status == ActionStatus.APPLIED and result.output_payload["opened"]
    assert practice.panel.opened == 1
    assert not result.output_payload["practice"]["progress"]["transferred"]
    assert practice.runtime.apply_action(request).status == ActionStatus.BLOCKED
    assert practice.panel.opened == 1


@pytest.mark.parametrize("change", ["context", "owner", "unavailable", "assistant_off", "competence_off", "expired"])
def test_offer_is_revalidated_at_confirmation(practice, change, monkeypatch):
    request = proposal(practice)
    if change == "context":
        practice.panel.context_key = "project-b:roi-b"
    elif change == "owner":
        from ai_agent.adapters.cv import CVAgentAdapter
        practice.runtime.action_router.adapters["cv"] = CVAgentAdapter(practice.panel)
    elif change == "unavailable":
        practice.panel._cv_shutdown = True
    elif change == "assistant_off":
        practice.settings.set_setting("ai_agent.enabled", False)
    elif change == "competence_off":
        practice.settings.set_setting("ai_agent.competencies.cv.enabled", False)
    else:
        from ai_agent.adapters import cv_transactions
        now = cv_transactions.time.monotonic()
        monkeypatch.setattr(cv_transactions.time, "monotonic", lambda: now + 10_000)
    result = practice.runtime.apply_action(request)
    assert result.status == ActionStatus.BLOCKED, result
    assert practice.panel.opened == 0


@pytest.mark.parametrize("payload", [{"guide_id": "unknown"}, {"guide_id": "selector.cv.edges_intro", "mode": "execute"}])
def test_unrecognized_ids_and_modes_never_reach_owner(practice, payload):
    result = practice.runtime.preview_action(ActionRequest("cv.open_practice", input_payload=payload))
    assert result.error_code == "agent.invalid_tool_arguments"
    assert practice.panel.opened == 0


def test_model_tool_only_proposes_and_cancel_revokes(practice):
    request = AgentChatRequest("turn", "task", "Предложи упражнение.")
    session = AgentToolSession(practice.runtime, request, practice.context)
    assert any(tool["name"] == "cv.open_practice" for tool in session.catalog)
    result = session.invoke("cv.open_practice", {"guide_id": "selector.cv.edges_intro"})
    assert len(result.proposed_actions) == 1 and practice.panel.opened == 0
    action = result.proposed_actions[0]
    session.cancel()
    applied = practice.runtime.apply_action(ActionRequest(
        "cv.open_practice", input_payload=action["input_payload"], context=practice.context,
        preview_token=action["preview_token"], confirmed=True))
    assert applied.status == ActionStatus.BLOCKED and practice.panel.opened == 0


def test_context_reads_revalidate_closed_card_without_mutating_progress(practice):
    state = PracticeState(seen={"review"}, satisfied_now={"review": True})
    practice.panel.cv_practice = SimpleNamespace(state=state, active=False, observe=lambda: Observation())
    before = deepcopy(state)
    output = describe_practice(practice.panel)
    assert not any(output["progress"]["satisfied_now"].values())
    assert output["progress"]["seen"] == ["review"] and state == before
    assert "project-a" not in json.dumps(output)


@pytest.mark.parametrize("exercise", EXERCISES, ids=lambda item: item.method_id)
def test_assistant_can_propose_each_finite_lesson(practice, exercise):
    request = ActionRequest("cv.open_practice", input_payload={"guide_id": exercise.guide_id}, context=practice.context)
    preview = practice.runtime.preview_action(request)
    assert preview.status == ActionStatus.PREVIEW
    assert preview.preview_payload["practice"]["guide_id"] == exercise.guide_id
    assert practice.panel.opened == 0
    result = practice.runtime.apply_action(replace(request, confirmed=True, preview_token=preview.preview_token))
    assert result.status == ActionStatus.APPLIED
    assert practice.panel.opened_guide == exercise.guide_id
