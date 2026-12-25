"""One-shot user-input proposals; only the host UI may supply answers."""

from __future__ import annotations

import re
import uuid
from dataclasses import dataclass
from typing import Any, Mapping

from PySide6.QtCore import QCoreApplication

from ai_agent.contracts import (
    ActionRequest, ActionResult, ActionRiskLevel, ActionSpec, ActionStatus,
    AgentContextSnapshot,
)


REQUEST_USER_INPUT_ACTION = "agent.request_user_input"
_ID = re.compile(r"[a-z][a-z0-9_]{0,47}\Z")
_QUESTION_LIMIT = 3
_ANSWER_LIMIT = 2000



def user_input_specs() -> tuple[ActionSpec, ...]:
    return (ActionSpec(
        kind=REQUEST_USER_INPUT_ACTION, competence="agent", adapter_key="user_input",
        title=QCoreApplication.translate('AgentUserInput', "Спросить пользователя"),
        summary="Pause for one to three user questions. This tool proposes questions only; "
                "the agent cannot provide answers or approve its own request.",
        risk_level=ActionRiskLevel.LOW,
        requires_user_response=True,
        input_schema={
            "type": "object", "additionalProperties": False,
            "required": ["questions"],
            "properties": {"questions": {
                "type": "array", "minItems": 1, "maxItems": _QUESTION_LIMIT,
                "items": {"type": "object", "additionalProperties": False,
                          "required": ["id", "question"],
                          "properties": {
                              "id": {"type": "string", "pattern": _ID.pattern},
                              "question": {"type": "string", "minLength": 1, "maxLength": 500},
                              "reason": {"type": "string", "maxLength": 240},
                              "options": {"type": "array", "minItems": 2, "maxItems": 3,
                                          "items": {"type": "object", "additionalProperties": False,
                                                    "required": ["id", "label"],
                                                    "properties": {"id": {"type": "string", "pattern": _ID.pattern},
                                                                   "label": {"type": "string", "minLength": 1,
                                                                             "maxLength": 100}}}},
                          }},
            }},
        },
    ),)


@dataclass(frozen=True)
class _Question:
    id: str
    question: str
    reason: str
    options: tuple[tuple[str, str], ...]

    def as_payload(self) -> dict[str, Any]:
        row: dict[str, Any] = {"id": self.id, "question": self.question}
        if self.reason:
            row["reason"] = self.reason
        if self.options:
            row["options"] = [{"id": identity, "label": label} for identity, label in self.options]
        return row


@dataclass(frozen=True)
class _Proposal:
    questions: tuple[_Question, ...]
    request_id: str
    session_id: str
    project_path: str


def _questions(value: object) -> tuple[_Question, ...]:
    if not isinstance(value, list) or not 1 <= len(value) <= _QUESTION_LIMIT:
        raise ValueError("questions_count_invalid")
    rows: list[_Question] = []
    seen: set[str] = set()
    for raw in value:
        if not isinstance(raw, Mapping) or not {"id", "question"} <= set(raw) or set(raw) - {
            "id", "question", "reason", "options"
        }:
            raise ValueError("question_shape_invalid")
        identity = raw.get("id")
        question = raw.get("question")
        reason = raw.get("reason", "")
        if (not isinstance(identity, str) or _ID.fullmatch(identity) is None
                or identity in seen or not isinstance(question, str)
                or not 1 <= len(question.strip()) <= 500
                or not isinstance(reason, str) or len(reason) > 240):
            raise ValueError("question_invalid")
        seen.add(identity)
        raw_options = raw.get("options", [])
        if not isinstance(raw_options, list) or (raw_options and not 2 <= len(raw_options) <= 3):
            raise ValueError("options_count_invalid")
        options: list[tuple[str, str]] = []
        option_ids: set[str] = set()
        for option in raw_options:
            if not isinstance(option, Mapping) or set(option) != {"id", "label"}:
                raise ValueError("option_shape_invalid")
            option_id, label = option["id"], option["label"]
            if (not isinstance(option_id, str) or _ID.fullmatch(option_id) is None
                    or option_id in option_ids or not isinstance(label, str)
                    or not 1 <= len(label.strip()) <= 100):
                raise ValueError("option_invalid")
            option_ids.add(option_id)
            options.append((option_id, label.strip()))
        rows.append(_Question(identity, question.strip(), reason.strip(), tuple(options)))
    return tuple(rows)


def _binding(context: AgentContextSnapshot | None, request_id: str) -> tuple[str, str, str]:
    return (str(request_id or ""), str(getattr(context, "session_id", "") or ""),
            str(getattr(context, "project_path", "") or ""))


class UserInputAgentAdapter:
    key = "user_input"
    competence = "agent"

    def __init__(self) -> None:
        self._pending: dict[str, _Proposal] = {}

    def preview(self, request: ActionRequest, spec: ActionSpec) -> ActionResult:
        if spec.kind != REQUEST_USER_INPUT_ACTION:
            return ActionResult.unsupported_action(kind=spec.kind, competence=spec.competence, adapter_key=self.key)
        payload = dict(request.input_payload or {})
        if set(payload) != {"questions"}:
            return self._blocked(spec, "model_answers_forbidden")
        try:
            questions = _questions(payload["questions"])
        except ValueError as exc:
            return self._blocked(spec, str(exc))
        token = uuid.uuid4().hex
        request_id, session_id, project_path = _binding(request.context, request.request_id)
        self._pending[token] = _Proposal(questions, request_id, session_id, project_path)
        return ActionResult(
            status=ActionStatus.PREVIEW, kind=spec.kind, competence=spec.competence,
            message=QCoreApplication.translate('AgentUserInput', "Агент ждёт вашего ответа."),
            preview_payload={"questions": [item.as_payload() for item in questions],
                             "response_source": "user_required"},
            preview_token=token, requires_confirmation=True,
        )

    def apply(self, request: ActionRequest, spec: ActionSpec) -> ActionResult:
        if spec.kind != REQUEST_USER_INPUT_ACTION:
            return ActionResult.unsupported_action(kind=spec.kind, competence=spec.competence, adapter_key=self.key)
        # A model or ordinary action apply has no user responses. Even confirmed=True
        # cannot convert the proposal into an answer.
        return self._blocked(spec, "user_input_required")

    def answer(
        self, preview_token: str, answers: Mapping[str, str], *,
        request_id: str, context: AgentContextSnapshot | None,
    ) -> ActionResult:
        spec = user_input_specs()[0]
        proposal = self._pending.get(str(preview_token or ""))
        if proposal is None:
            return self._blocked(spec, "request_expired")
        if _binding(context, request_id) != (
            proposal.request_id, proposal.session_id, proposal.project_path
        ):
            return self._blocked(spec, "request_binding_changed")
        if not isinstance(answers, Mapping) or set(answers) != {item.id for item in proposal.questions}:
            return self._blocked(spec, "answers_incomplete")
        accepted: dict[str, str] = {}
        for item in proposal.questions:
            value = answers[item.id]
            if not isinstance(value, str) or not 1 <= len(value.strip()) <= _ANSWER_LIMIT:
                return self._blocked(spec, "answer_invalid")
            value = value.strip()
            # Option IDs are preserved as stable values. A free-text response is
            # also allowed, including for a question that offered suggestions.
            accepted[item.id] = value
        self._pending.pop(preview_token, None)
        return ActionResult(
            status=ActionStatus.APPLIED, kind=spec.kind, competence=spec.competence,
            message=QCoreApplication.translate('AgentUserInput', "Ответ пользователя получен."),
            output_payload={"answers": accepted, "response_source": "user_ui",
                            "questions": [item.as_payload() for item in proposal.questions]},
        )

    def cancel(self, preview_token: str, *, request_id: str, context: AgentContextSnapshot | None) -> ActionResult:
        spec = user_input_specs()[0]
        proposal = self._pending.get(str(preview_token or ""))
        if proposal is None:
            return self._blocked(spec, "request_expired")
        if _binding(context, request_id) != (
            proposal.request_id, proposal.session_id, proposal.project_path
        ):
            return self._blocked(spec, "request_binding_changed")
        self._pending.pop(preview_token, None)
        return self._blocked(spec, "user_cancelled")

    def discard_preview_token(self, token: str) -> None:
        self._pending.pop(token, None)

    @staticmethod
    def _blocked(spec: ActionSpec, reason: str) -> ActionResult:
        return ActionResult.blocked(
            kind=spec.kind, competence=spec.competence,
            code=f"agent.user_input.{reason}",
            message=QCoreApplication.translate('AgentUserInput', "Требуется ответ пользователя в окне Агента."),
        )
