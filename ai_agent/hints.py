"""Deterministic proactive hint candidates for agent events."""

from __future__ import annotations

import json
import logging
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any, Mapping

from .action_registry import AgentActionRegistry
from .contracts import ActionRiskLevel, AgentResponse, ProposedAction
from .event_normalizer import AgentEvent
from .permissions import AgentPolicy
from screph_process.messages import QT_TRANSLATE_NOOP, translate

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class AgentHintCandidate:
    hint_id: str
    event_id: str
    event_kind: str
    source: str
    response: AgentResponse
    created_at: str
    status: str = "pending"
    category: str = "general"
    priority: int = 50
    group_key: str = ""
    occurrence_count: int = 1
    last_event_id: str = ""
    last_seen_at: str = ""


@dataclass(frozen=True)
class HintRule:
    event_kind: str
    answer: str
    action_kind: str = ""
    input_from_event: Mapping[str, str] = None
    static_input: Mapping[str, Any] = None
    category: str = "general"
    priority: int = 50


_HINT_RULES: tuple[HintRule, ...] = (
    HintRule(
        event_kind="agent.account.auth_error",
        answer=QT_TRANSLATE_NOOP(
            "AgentMessages",
            "Похоже, в аккаунте есть ошибка авторизации. Могу объяснить видимый статус без "
            "чтения токенов.",
        ),
        action_kind="account.explain_auth_error",
        category="account",
        priority=90,
    ),
    HintRule(
        event_kind="agent.capture.source_failed",
        answer=QT_TRANSLATE_NOOP(
            "AgentMessages",
            "Источник захвата сообщил об ошибке. Могу разобрать текущее состояние "
            "источника.",
        ),
        action_kind="capture.explain_source_error",
        category="capture",
        priority=80,
    ),
    HintRule(
        event_kind="agent.dependencies.component_broken",
        answer=QT_TRANSLATE_NOOP(
            "AgentMessages",
            "Runtime component выглядит неготовым. Могу показать статус зависимости.",
        ),
        action_kind="runtime_dependency.explain_status",
        input_from_event={"component_id": "component_id"},
        category="runtime_dependency",
        priority=85,
    ),
    HintRule(
        event_kind="agent.crash.report_available",
        answer=QT_TRANSLATE_NOOP(
            "AgentMessages",
            "Найден сохраненный crash report. Могу объяснить его локально, без отправки на "
            "сервер.",
        ),
        action_kind="crash.explain_latest_report",
        category="crash",
        priority=95,
    ),
    HintRule(
        event_kind="agent.i18n.language_changed",
        answer=QT_TRANSLATE_NOOP(
            "AgentMessages",
            "Язык интерфейса изменился. Могу объяснить текущее language-состояние.",
        ),
        action_kind="i18n.explain_language_state",
        category="i18n",
        priority=35,
    ),
    HintRule(
        event_kind="agent.updates.check_finished",
        answer=QT_TRANSLATE_NOOP(
            "AgentMessages",
            "Проверка обновлений завершилась. Могу объяснить результат без запуска update "
            "manager.",
        ),
        action_kind="updates.explain_check_result",
        category="updates",
        priority=55,
    ),
    HintRule(
        event_kind="agent.docs.search_requested",
        answer=QT_TRANSLATE_NOOP("AgentMessages", "Могу поискать по встроенной документации."),
        action_kind="docs.search",
        input_from_event={"query": "query"},
        category="docs",
        priority=25,
    ),
    HintRule(
        event_kind="agent.cv.run_failed",
        answer=QT_TRANSLATE_NOOP(
            "AgentMessages",
            "CV запуск завершился ошибкой. Могу разобрать последние доступные артефакты "
            "результата.",
        ),
        action_kind="cv.explain_result_artifacts",
        category="cv",
        priority=85,
    ),
    HintRule(
        event_kind="agent.cv.run_finished",
        answer=QT_TRANSLATE_NOOP(
            "AgentMessages",
            "CV запуск завершился. Могу кратко разобрать полученные артефакты результата.",
        ),
        action_kind="cv.explain_result_artifacts",
        category="cv",
        priority=45,
    ),
    HintRule(
        event_kind="agent.cv.method_params_changed",
        answer=QT_TRANSLATE_NOOP(
            "AgentMessages",
            "Параметры CV метода изменились. Могу объяснить текущее CV-состояние.",
        ),
        action_kind="cv.explain_current_state",
        category="cv",
        priority=40,
    ),
    HintRule(
        event_kind="agent.cv.linear_pipeline_changed",
        answer=QT_TRANSLATE_NOOP(
            "AgentMessages",
            "Линейный CV pipeline изменился. Могу проверить его текущую спецификацию.",
        ),
        action_kind="cv.validate_pipeline",
        category="cv",
        priority=55,
    ),
    HintRule(
        event_kind="agent.cv.method_flow_changed",
        answer=QT_TRANSLATE_NOOP(
            "AgentMessages",
            "Граф обработки изменился. Могу проверить его валидацию и возможные блокеры.",
        ),
        action_kind="cv.explain_graph_validation",
        category="cv",
        priority=60,
    ),
)


def build_event_hint_response(
    event: AgentEvent,
    *,
    registry: AgentActionRegistry,
    policy: AgentPolicy,
    proactive_enabled: bool,
) -> AgentResponse:
    if not isinstance(event, AgentEvent):
        raise TypeError("build_event_hint_response expects AgentEvent")
    if not proactive_enabled:
        return AgentResponse(
            diagnostics={
                "code": "agent.hint_suppressed",
                "reason": "proactive_disabled",
                "event_kind": event.kind,
            }
        )
    if event.kind == "agent.cv.mode_changed":
        return _build_cv_mode_changed_hint_response(
            event,
            registry=registry,
            policy=policy,
        )
    if event.kind in {"agent.cv.run_failed", "agent.cv.run_finished"}:
        mode_response = _build_cv_mode_run_hint_response(
            event,
            registry=registry,
            policy=policy,
        )
        if mode_response is not None:
            return mode_response
    rule = _rule_for_event(event.kind)
    if rule is None:
        return AgentResponse(
            diagnostics={
                "code": "agent.hint_no_rule",
                "event_kind": event.kind,
            }
        )
    proposed_actions: tuple[ProposedAction, ...] = ()
    if rule.action_kind:
        action = _proposed_action_for_rule(
            rule,
            event=event,
            registry=registry,
            policy=policy,
        )
        proposed_actions = (action,) if action is not None else ()
    return AgentResponse(
        answer=translate("AgentMessages", rule.answer),
        proposed_actions=proposed_actions,
        diagnostics={
            "code": "agent.hint_ready",
            "event_kind": event.kind,
            "action_count": len(proposed_actions),
            "category": rule.category,
            "priority": rule.priority,
        },
    )


def _build_cv_mode_run_hint_response(
    event: AgentEvent,
    *,
    registry: AgentActionRegistry,
    policy: AgentPolicy,
) -> AgentResponse | None:
    cv_mode = _normalized_cv_mode(event.payload)
    if cv_mode != "ground_robotics":
        return None
    failed = event.kind == "agent.cv.run_failed"
    priority = 90 if failed else 55
    mode_profile = _cv_mode_profile_payload(cv_mode)
    if mode_profile and not bool(mode_profile.get("workflow_ready", True)):
        answer = (
            "Ground robotics CV run event received, but this mode is deferred; "
            "no user workflow action is proposed."
        )
        return AgentResponse(
            answer=answer,
            diagnostics={
                "code": "agent.hint_mode_deferred",
                "event_kind": event.kind,
                "action_count": 0,
                "category": "cv",
                "priority": priority,
                "cv_mode": cv_mode,
                "mode_profile": mode_profile,
            },
        )
    action_kind = "cv.ground_robotics.summarize_run"
    spec = registry.get(action_kind)
    if spec is None:
        return AgentResponse(
            diagnostics={
                "code": "agent.hint_action_unregistered",
                "event_kind": event.kind,
                "cv_mode": cv_mode,
                "action_kind": action_kind,
            }
        )
    if not policy.is_gate_enabled(spec.policy_gate):
        return AgentResponse(
            diagnostics={
                "code": "agent.hint_action_disabled",
                "event_kind": event.kind,
                "cv_mode": cv_mode,
                "action_kind": action_kind,
            }
        )
    answer = (
        translate(
            "AgentMessages",
            "Ground robotics CV запуск завершился с ошибкой. Могу свести run, diagnostics, "
            "outputs и candidate/evidence state.",
        )
        if failed
        else translate(
            "AgentMessages",
            "Ground robotics CV запуск завершился. Могу свести run, diagnostics, outputs и "
            "candidate/evidence state.",
        )
    )
    return AgentResponse(
        answer=answer,
        proposed_actions=(
            ProposedAction(
                action_id=f"hint:{event.event_id}:{spec.kind}",
                kind=spec.kind,
                competence=spec.competence,
                human_title=spec.title,
                human_summary=spec.summary or answer,
                input_payload={},
                risk_level=ActionRiskLevel(spec.risk_level),
                permission_required=spec.permission_required,
                can_apply_directly=spec.can_apply_directly,
            ),
        ),
        diagnostics={
            "code": "agent.hint_ready",
            "event_kind": event.kind,
            "action_count": 1,
            "category": "cv",
            "priority": priority,
            "cv_mode": cv_mode,
        },
    )


def _build_cv_mode_changed_hint_response(
    event: AgentEvent,
    *,
    registry: AgentActionRegistry,
    policy: AgentPolicy,
) -> AgentResponse:
    cv_mode = _normalized_cv_mode(event.payload)
    action_kind = _CV_MODE_CONTEXT_ACTIONS.get(cv_mode)
    mode_profile = (
        _cv_mode_profile_payload(cv_mode)
        if cv_mode in _CV_MODE_CONTEXT_ANSWERS
        else {}
    )
    answer = _cv_mode_context_answer(cv_mode, mode_profile)
    if not action_kind:
        diagnostics = {
            "code": "agent.hint_no_mode_action",
            "event_kind": event.kind,
            "cv_mode": cv_mode,
        }
        if answer:
            diagnostics["category"] = "cv"
            diagnostics["mode_profile"] = mode_profile
        return AgentResponse(answer=answer, diagnostics=diagnostics)
    spec = registry.get(action_kind)
    if spec is None:
        return AgentResponse(
            diagnostics={
                "code": "agent.hint_action_unregistered",
                "event_kind": event.kind,
                "cv_mode": cv_mode,
                "action_kind": action_kind,
            }
        )
    if not policy.is_gate_enabled(spec.policy_gate):
        return AgentResponse(
            diagnostics={
                "code": "agent.hint_action_disabled",
                "event_kind": event.kind,
                "cv_mode": cv_mode,
                "action_kind": action_kind,
            }
        )
    return AgentResponse(
        answer=answer,
        proposed_actions=(
            ProposedAction(
                action_id=f"hint:{event.event_id}:{spec.kind}",
                kind=spec.kind,
                competence=spec.competence,
                human_title=spec.title,
                human_summary=spec.summary or answer,
                input_payload={},
                risk_level=ActionRiskLevel(spec.risk_level),
                permission_required=spec.permission_required,
                can_apply_directly=spec.can_apply_directly,
            ),
        ),
        diagnostics={
            "code": "agent.hint_ready",
            "event_kind": event.kind,
            "action_count": 1,
            "category": "cv",
            "priority": 45,
            "cv_mode": cv_mode,
            "mode_profile": mode_profile,
        },
    )


def build_hint_candidate(
    event: AgentEvent,
    response: AgentResponse,
    *,
    status: str = "pending",
) -> AgentHintCandidate | None:
    if not isinstance(event, AgentEvent):
        raise TypeError("build_hint_candidate expects AgentEvent")
    if not isinstance(response, AgentResponse):
        raise TypeError("build_hint_candidate expects AgentResponse")
    if not response.answer and not response.proposed_actions:
        return None
    created_at = _utc_now()
    return AgentHintCandidate(
        hint_id=f"hint:{event.event_id}",
        event_id=event.event_id,
        event_kind=event.kind,
        source=event.source,
        response=response,
        created_at=created_at,
        status=status,
        category=str(response.diagnostics.get("category") or "general"),
        priority=_int_priority(response.diagnostics.get("priority")),
        group_key=_hint_group_key(event, response),
        occurrence_count=1,
        last_event_id=event.event_id,
        last_seen_at=created_at,
    )


def _int_priority(value: object) -> int:
    try:
        return max(0, min(100, int(value)))
    except Exception:
        return 50


def _rule_for_event(event_kind: str) -> HintRule | None:
    for rule in _HINT_RULES:
        if rule.event_kind == event_kind:
            return rule
    return None


_CV_MODE_CONTEXT_ACTIONS: dict[str, str] = {
    "general": "cv.general.explain_context",
    "general_image": "cv.general.explain_context",
    "gui_automation": "cv.gui_automation.explain_context",
    "industrial": "cv.industrial.explain_context",
    "uav": "cv.uav.explain_context",
}

_CV_MODE_CONTEXT_ANSWERS: dict[str, str] = {
    "general": QT_TRANSLATE_NOOP(
        "AgentMessages",
        "CV mode переключился на general image. Могу объяснить текущий markup/context слой.",
    ),
    "general_image": QT_TRANSLATE_NOOP(
        "AgentMessages",
        "CV mode переключился на general image. Могу объяснить текущий markup/context слой.",
    ),
    "ground_robotics": "CV mode ground robotics remains deferred; user workflow is blocked.",
    "gui_automation": QT_TRANSLATE_NOOP(
        "AgentMessages",
        "CV mode переключился на GUI automation. Могу объяснить текущий markup/context "
        "слой.",
    ),
    "industrial": QT_TRANSLATE_NOOP(
        "AgentMessages",
        "CV mode переключился на industrial. Могу объяснить текущий markup/context слой.",
    ),
    "uav": QT_TRANSLATE_NOOP(
        "AgentMessages",
        "CV mode переключился на UAV. Могу объяснить текущий markup/context слой.",
    ),
}


def _cv_mode_context_answer(
    cv_mode: str,
    mode_profile: dict[str, object],
) -> str:
    answer = translate("AgentMessages", _CV_MODE_CONTEXT_ANSWERS.get(cv_mode, ""))
    if answer and mode_profile and not bool(mode_profile.get("workflow_ready", True)):
        answer = (
            answer
            + " "
            + (
                "Mode profile: maturity={maturity}; full_workflow=false; "
                "reason={reason}."
            ).format(
                maturity=mode_profile.get("maturity") or "unknown",
                reason=mode_profile.get("blocked_reason") or "not_ready",
            )
        )
    return answer


def _normalized_cv_mode(payload: Mapping[str, Any]) -> str:
    for key in ("cv_mode", "app_mode", "mode", "runtime_mode", "method"):
        value = str(payload.get(key) or "").strip().lower()
        if value:
            return value
    return ""


def _cv_mode_profile_payload(cv_mode: str) -> dict[str, object]:
    try:
        from screen_selector.cv.app_mode_profile import cv_app_mode_profile

        return cv_app_mode_profile(cv_mode).to_dict()
    except Exception:
        logger.exception("agent.hint_cv_mode_profile_failed cv_mode=%s", cv_mode)
        return {}


def _hint_group_key(event: AgentEvent, response: AgentResponse) -> str:
    actions = []
    for action in response.proposed_actions or ():
        actions.append(
            {
                "kind": action.kind,
                "input": dict(action.input_payload or {}),
            }
        )
    payload = {
        "kind": event.kind,
        "source": event.source,
        "subject": event.subject,
        "project_ref": event.project_ref,
        "actions": actions,
    }
    return json.dumps(payload, ensure_ascii=False, sort_keys=True, default=str)


def _proposed_action_for_rule(
    rule: HintRule,
    *,
    event: AgentEvent,
    registry: AgentActionRegistry,
    policy: AgentPolicy,
) -> ProposedAction | None:
    spec = registry.get(rule.action_kind)
    if spec is None:
        return None
    if not policy.is_gate_enabled(spec.policy_gate):
        return None
    input_payload = dict(rule.static_input or {})
    for target_key, event_key in dict(rule.input_from_event or {}).items():
        value = event.payload.get(event_key)
        if value not in (None, ""):
            input_payload[target_key] = value
    return ProposedAction(
        action_id=f"hint:{event.event_id}:{spec.kind}",
        kind=spec.kind,
        competence=spec.competence,
        human_title=spec.title,
        human_summary=spec.summary or translate("AgentMessages", rule.answer),
        input_payload=input_payload,
        risk_level=ActionRiskLevel(spec.risk_level),
        permission_required=spec.permission_required,
        can_apply_directly=spec.can_apply_directly,
    )


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")
