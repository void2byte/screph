from __future__ import annotations

from PySide6.QtCore import QEvent, Qt
from PySide6.QtWidgets import QComboBox, QLineEdit

from ai_agent.adapters.user_input import UserInputAgentAdapter, user_input_specs
from ai_agent.contracts import ActionRequest, ActionStatus, AgentContextSnapshot
from ai_agent.ui.user_input_request import AgentUserInputRequest


def _context(session_id="session"):
    return AgentContextSnapshot(source="test", session_id=session_id, project_path="project.json")


def _request(questions=None, *, request_id="request", context=None, **extra):
    return ActionRequest(
        kind="agent.request_user_input", request_id=request_id,
        context=context or _context(),
        input_payload={"questions": questions or [
            {"id": "scope", "question": "Which scope?", "reason": "Choose the next step.",
             "options": [{"id": "current", "label": "Current project"},
                         {"id": "new", "label": "New project"}]},
            {"id": "detail", "question": "Any details?"},
        ], **extra},
    )


def test_model_cannot_answer_its_own_question_and_token_is_one_use():
    adapter = UserInputAgentAdapter()
    spec = user_input_specs()[0]
    request = _request()
    assert adapter.preview(_request(answers={"scope": "current"}), spec).status is ActionStatus.BLOCKED
    preview = adapter.preview(request, spec)
    assert preview.status is ActionStatus.PREVIEW
    assert preview.preview_payload["response_source"] == "user_required"
    assert adapter.apply(ActionRequest(kind=spec.kind, confirmed=True,
                                       preview_token=preview.preview_token,
                                       input_payload={"answers": {"scope": "new"}}), spec).status is ActionStatus.BLOCKED
    assert adapter.answer(preview.preview_token, {"scope": "current"},
                          request_id=request.request_id, context=request.context).status is ActionStatus.BLOCKED
    assert adapter.answer(preview.preview_token, {"scope": "current", "detail": "x"},
                          request_id=request.request_id, context=_context("other")).status is ActionStatus.BLOCKED
    answer = adapter.answer(preview.preview_token, {"scope": "current", "detail": "Use both images"},
                            request_id=request.request_id, context=request.context)
    assert answer.status is ActionStatus.APPLIED
    assert answer.output_payload["answers"] == {"scope": "current", "detail": "Use both images"}
    assert answer.output_payload["response_source"] == "user_ui"
    assert adapter.answer(preview.preview_token, {"scope": "new", "detail": "again"},
                          request_id=request.request_id, context=request.context).status is ActionStatus.BLOCKED


def test_duplicate_question_ids_and_cancel_revoke_proposal():
    adapter = UserInputAgentAdapter()
    spec = user_input_specs()[0]
    duplicate = _request(questions=[{"id": "x", "question": "First?"},
                                    {"id": "x", "question": "Second?"}])
    assert adapter.preview(duplicate, spec).status is ActionStatus.BLOCKED
    request = _request()
    preview = adapter.preview(request, spec)
    assert adapter.cancel(preview.preview_token, request_id=request.request_id,
                          context=request.context).status is ActionStatus.BLOCKED
    assert adapter.answer(preview.preview_token, {"scope": "new", "detail": "text"},
                          request_id=request.request_id, context=request.context).status is ActionStatus.BLOCKED


def test_popup_sound_answers_and_translation_preserve_input(qtbot):
    sounds = []
    popup = AgentUserInputRequest(play_sound=lambda: sounds.append("beep"))
    qtbot.addWidget(popup)
    submitted = []
    cancelled = []
    popup.answers_submitted.connect(lambda token, answers: submitted.append((token, answers)))
    popup.request_cancelled.connect(cancelled.append)
    questions = _request().input_payload["questions"]
    popup.present("token", questions)
    assert popup.isVisible() and not popup.isModal()
    assert sounds == ["beep"]
    popup.present("token", questions)
    assert sounds == ["beep"]
    popup.submit_button.click()
    assert not submitted and popup.error_label.text()
    choice = popup.findChild(QComboBox, "agent_user_input_choice_scope")
    text = popup.findChild(QLineEdit, "agent_user_input_text_detail")
    choice.setCurrentIndex(choice.findData("new"))
    text.setText("Please inspect both screenshots")
    popup.changeEvent(QEvent(QEvent.Type.LanguageChange))
    assert popup.findChild(QComboBox, "agent_user_input_choice_scope").currentData() == "new"
    assert popup.findChild(QLineEdit, "agent_user_input_text_detail").text() == "Please inspect both screenshots"
    popup.submit_button.click()
    assert submitted == [("token", {"scope": "new", "detail": "Please inspect both screenshots"})]
    assert not cancelled and not popup.isVisible()
    popup.cancel_request()
    assert not cancelled


def test_popup_close_cancels_once(qtbot):
    popup = AgentUserInputRequest(play_sound=lambda: None)
    qtbot.addWidget(popup)
    cancelled = []
    popup.request_cancelled.connect(cancelled.append)
    popup.present("token", [{"id": "one", "question": "Continue?"}])
    popup.close()
    assert cancelled == ["token"]
    popup.close()
    assert cancelled == ["token"]


def test_popup_escape_cancels_request(qtbot):
    popup = AgentUserInputRequest(play_sound=lambda: None)
    qtbot.addWidget(popup)
    cancelled = []
    popup.request_cancelled.connect(cancelled.append)
    popup.present("escape", [{"id": "one", "question": "Continue?"}])
    qtbot.keyClick(popup, Qt.Key.Key_Escape)
    assert cancelled == ["escape"]
    popup.close()
    assert cancelled == ["escape"]
