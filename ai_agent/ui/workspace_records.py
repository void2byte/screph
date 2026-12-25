"""Pure workspace records projections for the agent workspace."""

from __future__ import annotations

import hashlib
from dataclasses import replace
from pathlib import PureWindowsPath
from typing import Any, Mapping
from PySide6.QtCore import QCoreApplication
from ai_agent.chat import AgentChatResult
from ai_agent.contracts import (
    ActionRequest,
    ActionResult,
    ActionRiskLevel,
    AgentContextSnapshot,
    ProposedAction,
)
from ai_agent.permissions import action_requires_confirmation
from ai_agent.redaction import build_redaction_policy, redact_context_payload


def _action_request_from_record(
    record: object,
    *,
    context: AgentContextSnapshot | None,
    preview_token: str = "",
    confirmed: bool = True,
) -> ActionRequest:
    payload = _mapping(record)
    metadata = _mapping(payload.get("metadata"))
    raw_request = metadata.get("action_request")
    if not isinstance(raw_request, Mapping):
        raise ValueError("Action record does not contain metadata.action_request")
    kind = str(raw_request.get("kind") or payload.get("action_kind") or "").strip()
    if not kind:
        raise ValueError("Action request kind is missing")
    input_payload = raw_request.get("input_payload")
    if input_payload is None:
        input_payload = {}
    if not isinstance(input_payload, Mapping):
        raise ValueError("Action request input_payload must be an object")
    if context is not None:
        # An old card may be repeated when another agent works in the window, or none after a restart.
        context = replace(context, connected_agent=bool(raw_request.get("connected_agent")))
    return ActionRequest(
        kind=kind,
        input_payload=dict(input_payload),
        context=context,
        confirmed=bool(confirmed),
        request_id=str(raw_request.get("request_id") or payload.get("id") or ""),
        preview_token=str(preview_token or ""),
    )


def _record_has_preview_token_digest(record: object) -> bool:
    metadata = _mapping(_mapping(record).get("metadata"))
    request = _mapping(metadata.get("action_request"))
    return bool(str(request.get("preview_token_digest") or "").strip())


def _record_requires_repreview(record: object) -> bool:
    metadata = _mapping(_mapping(record).get("metadata"))
    return bool(metadata.get("preview_required_after_restart"))


def _mark_preview_required_after_restart(
    records: list[dict[str, Any]],
    *,
    pending_record_ids: set[str],
) -> list[dict[str, Any]]:
    marked: list[dict[str, Any]] = []
    for raw_record in records:
        record = dict(raw_record)
        record_id = str(record.get("id") or "")
        metadata = _mapping(record.get("metadata"))
        unresolved = not metadata.get("resolved_by_action_record_id")
        status = str(record.get("status") or "").strip().lower()
        if (
            record_id not in pending_record_ids
            and unresolved
            and status in {"blocked", "preview"}
            and _record_has_preview_token_digest(record)
        ):
            metadata["preview_required_after_restart"] = True
            record["metadata"] = metadata
            record["status"] = "blocked"
            record["error_code"] = "agent.preview_required_after_restart"
        marked.append(record)
    return marked


def _workspace_session_context(
    context: AgentContextSnapshot | None,
    *,
    session_id: str,
) -> AgentContextSnapshot:
    normalized_session_id = str(session_id or "").strip()
    if context is None:
        return AgentContextSnapshot(
            source="workspace",
            session_id=normalized_session_id,
        )
    if str(context.session_id or "") == normalized_session_id:
        return context
    return replace(context, session_id=normalized_session_id)


def _action_request_payload(request: ActionRequest | None) -> dict[str, Any]:
    if request is None:
        return {}
    return {
        "kind": request.kind,
        "input_payload": _mapping(request.input_payload),
        "confirmed": bool(request.confirmed),
        "request_id": request.request_id,
        "connected_agent": bool(getattr(request.context, "connected_agent", False)),
        "preview_token_digest": _opaque_token_digest(request.preview_token),
    }


def _revert_token_from_record(record: object) -> dict[str, Any]:
    payload = _mapping(record)
    metadata = _mapping(payload.get("metadata"))
    token = metadata.get("revert_token")
    if not isinstance(token, Mapping):
        raise ValueError("Action record does not contain metadata.revert_token")
    adapter_key = str(token.get("adapter_key") or token.get("adapter") or "").strip()
    if not adapter_key:
        raise ValueError("Revert token adapter_key is missing")
    return dict(token)


def _revert_token_from_result(result: ActionResult) -> dict[str, Any]:
    payload = _mapping(result.output_payload)
    token = payload.get("revert_token")
    return dict(token) if isinstance(token, Mapping) else {}


def _action_title(kind: str, runtime: Any) -> str:
    return getattr(_action_spec_for_kind(kind, runtime), "title", "") or kind


def _action_result_answer(phase: str, result: ActionResult, title: str) -> str:
    if phase not in {"apply", "approve_apply"}:
        title = f"{QCoreApplication.translate('AgentMessages', 'Откат')}: {title}"
    return f"{title}. {result.message or result.error_code or result.status.value}"


def _action_record_summary_from_payload(
    action_kind: str,
    payload: Mapping[str, Any],
    *,
    fallback: str,
) -> str:
    semantic_summary = _semantic_intent_summary(payload)
    summary = ""
    if str(action_kind or "").strip() == "cv.patch_graph_spec":
        summary = _cv_graph_patch_summary(payload)
    elif str(action_kind or "").strip() == "cv.preview_auto_tune":
        summary = _cv_auto_tune_summary(payload)
    else:
        summary = str(fallback or "").strip()
    return "\n".join(part for part in (summary, semantic_summary) if part)


def _semantic_intent_summary(payload: Mapping[str, Any]) -> str:
    semantic = payload.get("semantic_intent")
    if not isinstance(semantic, Mapping):
        return ""
    raw_text = str(semantic.get("raw_text") or "").strip()
    action_kind = str(semantic.get("candidate_action_kind") or "").strip()
    target = str(semantic.get("target_feature") or "").strip()
    confidence = float(semantic.get("confidence") or 0.0)
    slots = semantic.get("extracted_slots")
    slot_keys = []
    if isinstance(slots, Mapping):
        slot_keys = [str(key) for key in slots.keys() if str(key).strip()]
    lines = [
        "Voice intent:",
        f"Text: {raw_text[:160] or 'empty'}",
        f"Action: {action_kind or 'unknown'}",
        f"Target: {target or 'unknown'}; confidence={confidence:.2f}",
    ]
    if slot_keys:
        lines.append("Slots: " + ", ".join(slot_keys[:12]))
    if bool(semantic.get("requires_confirmation")):
        lines.append("Requires confirmation")
    return "\n".join(lines)


def _cv_auto_tune_summary(payload: Mapping[str, Any]) -> str:
    context = payload.get("context_summary")
    context = context if isinstance(context, Mapping) else {}
    changed_keys = list(
        context.get("changed_keys") or payload.get("changed_keys") or []
    )
    lines = [
        "CV AutoTune preview:",
        f"Mode: {context.get('mode') or payload.get('mode') or 'unknown'}",
        f"Suggested: {context.get('suggested_mode') or payload.get('suggested_mode') or 'unknown'}",
        f"Changed: {int(context.get('changed_count') or len(changed_keys))}",
        f"Confidence: {float(context.get('confidence') or payload.get('confidence') or 0.0):.2f}",
    ]
    if bool(context.get("delegate_algorithm")):
        lines.append("Delegate algorithm: yes")
    if changed_keys:
        lines.append("Keys: " + ", ".join(str(item) for item in changed_keys[:12]))
    explanation = str(payload.get("explanation") or "").strip()
    if explanation:
        lines.append("Explanation: " + explanation[:240])
    return "\n".join(lines)


def _cv_graph_patch_summary(payload: Mapping[str, Any]) -> str:
    digest = payload.get("operation_digest")
    if not isinstance(digest, list) or not digest:
        return ""
    lines = ["CV graph patch:"]
    for item in digest[:8]:
        if not isinstance(item, Mapping):
            continue
        index = int(item.get("index") or len(lines))
        summary = str(item.get("summary") or item.get("op") or "operation").strip()
        alias = str(item.get("as") or "").strip()
        suffix = f" as {alias}" if alias else ""
        lines.append(f"{index}. {summary}{suffix}")
    if len(digest) > 8:
        lines.append(QCoreApplication.translate(
            "AgentMessages",
            "... еще {value}",
        ).format(value=len(digest) - 8))
    context = payload.get("context_summary")
    if isinstance(context, Mapping):
        lines.append(
            "Nodes: {before} -> {after}; edges: {edges_before} -> {edges_after}".format(
                before=context.get("nodes_before"),
                after=context.get("nodes_after"),
                edges_before=context.get("edges_before"),
                edges_after=context.get("edges_after"),
            )
        )
    return "\n".join(lines)


def _action_decision_title(phase: str, action_kind: str) -> str:
    normalized_phase = str(phase or "").strip() or "decision"
    normalized_kind = str(action_kind or "").strip() or "agent.action"
    return f"{normalized_phase}: {normalized_kind}"


def _chat_turn_title(user_message: Mapping[str, Any]) -> str:
    content = str(user_message.get("content") or "").strip()
    if not content:
        return "Agent chat turn"
    return _clip_text(content, limit=120)


def _redacted_process_context_payload(
    context_payload: Mapping[str, Any],
) -> dict[str, Any]:
    payload = redact_context_payload(
        _mapping(context_payload),
        policy=build_redaction_policy(_mapping(context_payload)),
    )
    return _mapping(payload.payload)


def _process_artifact_refs_from_chat_result(
    chat_result: AgentChatResult,
    *,
    action_record: Mapping[str, Any] | None,
) -> tuple[dict[str, Any], ...]:
    refs: list[dict[str, Any]] = []
    for payload in tuple(chat_result.proposed_actions or ()):
        preview_payload = _mapping(_mapping(payload).get("preview_payload"))
        artifact_refs = preview_payload.get("artifact_refs")
        if isinstance(artifact_refs, list):
            for ref in artifact_refs:
                if isinstance(ref, Mapping):
                    refs.append(dict(ref))
    record_metadata = (
        _mapping(_mapping(action_record).get("metadata")) if action_record else {}
    )
    preview_payload = _mapping(record_metadata.get("preview_payload"))
    artifact_refs = preview_payload.get("artifact_refs")
    if isinstance(artifact_refs, list):
        for ref in artifact_refs:
            if isinstance(ref, Mapping):
                refs.append(dict(ref))
    return tuple(refs)


def _clip_text(value: object, *, limit: int) -> str:
    text = str(value or "").replace("\r", " ").replace("\n", " ").strip()
    if len(text) <= limit:
        return text
    return text[: max(0, limit - 3)].rstrip() + "..."


def _format_count_map(values: Mapping[str, int]) -> str:
    return ", ".join(f"{key}={int(count)}" for key, count in sorted(values.items()))


def _approval_summary(decision: str, title: str) -> str:
    if decision == "approved":
        return QCoreApplication.translate(
            "AgentMessages",
            "Действие подтверждено: {action_kind}",
        ).format(action_kind=title)
    if decision == "rejected":
        return QCoreApplication.translate(
            "AgentMessages",
            "Действие отклонено: {action_kind}",
        ).format(action_kind=title)
    return f"Approval decision: {decision} {title}".strip()


def _proposed_action_requires_confirmation(
    action: ProposedAction,
    runtime: Any,
) -> bool:
    spec = _action_spec_for_kind(action.kind, runtime)
    if spec is not None:
        return action_requires_confirmation(spec)
    risk = _risk_level_value(action.risk_level)
    risky = risk in {
        ActionRiskLevel.MEDIUM.value,
        ActionRiskLevel.HIGH.value,
        ActionRiskLevel.DESTRUCTIVE.value,
    }
    return bool(action.permission_required or risky or not action.can_apply_directly)


def _proposed_action_disabled_policy_gate(
    action: ProposedAction,
    runtime: Any,
) -> str:
    spec = _action_spec_for_kind(action.kind, runtime)
    policy_gate = str(getattr(spec, "policy_gate", "") or "").strip()
    if not policy_gate:
        return ""
    policy = getattr(getattr(runtime, "action_router", None), "policy", None)
    is_gate_enabled = getattr(policy, "is_gate_enabled", None)
    if callable(is_gate_enabled) and not is_gate_enabled(policy_gate):
        return policy_gate
    return ""


def _action_spec_for_kind(kind: str, runtime: Any) -> object | None:
    registry = getattr(getattr(runtime, "action_router", None), "registry", None)
    get_spec = getattr(registry, "get", None)
    if callable(get_spec):
        return get_spec(kind)
    return None


def _proposed_action_payload(action: ProposedAction) -> dict[str, Any]:
    return {
        "action_id": action.action_id,
        "kind": action.kind,
        "competence": action.competence,
        "human_title": action.human_title,
        "human_summary": action.human_summary,
        "input_payload": _mapping(action.input_payload),
        "preview_payload": _mapping(action.preview_payload),
        "preview_token_digest": _opaque_token_digest(action.preview_token),
        "risk_level": _risk_level_value(action.risk_level),
        "permission_required": bool(action.permission_required),
        "can_apply_directly": bool(action.can_apply_directly),
        "revert_token": action.revert_token,
    }


def _risk_level_value(value: object) -> str:
    if isinstance(value, ActionRiskLevel):
        return value.value
    return str(value or "")


def _mapping(value: object) -> dict[str, Any]:
    if isinstance(value, Mapping):
        return dict(value)
    return {}


def _opaque_token_digest(value: object) -> str:
    token = str(value or "").strip()
    if not token:
        return ""
    return f"sha256:{hashlib.sha256(token.encode('utf-8')).hexdigest()}"


def _stored_action_request_payload(
    value: Mapping[str, Any],
) -> dict[str, Any]:
    payload = dict(value or {})
    raw_token = payload.pop("preview_token", "")
    if raw_token:
        payload["preview_token_digest"] = _opaque_token_digest(raw_token)
    return payload


def _compact_json_event(event: dict[str, Any]) -> str:
    created = str(event.get("created_at") or event.get("ts") or "")
    kind = str(event.get("kind") or event.get("event") or "")
    status = str(event.get("status") or "")
    action = str(event.get("action_kind") or event.get("action_id") or "")
    message_id = str(event.get("message_id") or "")
    parts = [part for part in (created, kind, status, action, message_id) if part]
    return " | ".join(parts)


def _compact_session_row(row: dict[str, Any]) -> str:
    metadata = _mapping(row.get("metadata"))
    last_message = _mapping(row.get("last_message"))
    last_action = _mapping(row.get("last_action"))
    lines = [
        " | ".join(
            part
            for part in (
                str(row.get("updated_at") or row.get("created_at") or ""),
                str(row.get("session_id") or ""),
                "archived" if row.get("archived") else "",
                f"messages={int(row.get('message_count') or 0)}",
                f"actions={int(row.get('action_count') or 0)}",
                f"contexts={int(row.get('context_snapshot_count') or 0)}",
            )
            if part
        )
    ]
    surface = str(metadata.get("surface") or "").strip()
    competence = str(metadata.get("competence") or "").strip()
    project_path = str(metadata.get("project_path") or "").strip()
    chips = [part for part in (surface, competence, project_path) if part]
    if chips:
        lines.append("context: " + " | ".join(chips))
    message_content = str(last_message.get("content") or "").strip()
    if message_content:
        role = str(last_message.get("role") or "").strip()
        prefix = f"last message {role}: " if role else "last message: "
        lines.append(prefix + message_content)
    action_kind = str(last_action.get("action_kind") or "").strip()
    if action_kind:
        status = str(last_action.get("status") or "").strip()
        summary = str(last_action.get("summary") or "").strip()
        lines.append(
            "last action: "
            + " | ".join(part for part in (action_kind, status, summary) if part)
        )
    last_context = _mapping(row.get("last_context_snapshot"))
    context_id = str(last_context.get("id") or "").strip()
    if context_id:
        lines.append(
            "last context: "
            + " | ".join(
                part
                for part in (
                    context_id,
                    str(last_context.get("source") or ""),
                    str(last_context.get("competence") or ""),
                    str(last_context.get("subject_id") or ""),
                )
                if part
            )
        )
    excerpt = str(row.get("match_excerpt") or "").strip()
    if excerpt:
        lines.append("match: " + excerpt)
    return "\n".join(line for line in lines if line)


def _compact_context_snapshot(snapshot: Mapping[str, Any]) -> dict[str, Any]:
    report = _mapping(snapshot.get("redaction_report"))
    summary = _mapping(report.get("summary"))
    return {
        "id": str(snapshot.get("id") or ""),
        "created_at": str(snapshot.get("created_at") or ""),
        "reason": str(snapshot.get("reason") or ""),
        "source": str(snapshot.get("source") or ""),
        "competence": str(snapshot.get("competence") or ""),
        "subject_type": str(snapshot.get("subject_type") or ""),
        "subject_id": str(snapshot.get("subject_id") or ""),
        "project_path": str(snapshot.get("project_path") or ""),
        "message_id": str(snapshot.get("message_id") or ""),
        "action_id": str(snapshot.get("action_id") or ""),
        "has_redactions": bool(report.get("has_redactions")),
        "redacted_item_count": int(summary.get("redacted_item_count") or 0),
    }


def _compact_chat_result_payload(
    payload: Mapping[str, Any],
    *,
    message_id: str = "",
) -> dict[str, Any]:
    proposed_actions = payload.get("proposed_actions")
    if not isinstance(proposed_actions, list):
        proposed_actions = []
    diagnostics = _mapping(payload.get("diagnostics"))
    task_usage = _mapping(payload.get("usage"))
    usage = _mapping(task_usage.get("turn")) or task_usage
    persisted_usage: dict[str, Any] = {}
    # Persist only the semantic usage contract. Keep native cumulative scope
    # and explicit unknown values; never turn missing numbers into zero.
    for key in (
        "source", "scope", "native_conversation_total_tokens",
        "prompt_tokens", "completion_tokens", "total_tokens",
        "cache_read_tokens", "cache_write_tokens", "usage_complete", "cost_usd",
    ):
        if key in usage:
            persisted_usage[key] = usage[key]
    return {
        "request_id": str(payload.get("request_id") or ""),
        "session_id": str(payload.get("session_id") or ""),
        "status": str(payload.get("status") or ""),
        "message_id": str(message_id or payload.get("message_id") or ""),
        "proposed_action_count": len(proposed_actions),
        "diagnostics": diagnostics,
        "provider": str(diagnostics.get("profile_id") or ""),
        "model": str(diagnostics.get("model") or ""),
        "usage": persisted_usage,
        "warning_count": len(payload.get("warnings") or []),
    }


def _chat_result_status_text(result: AgentChatResult) -> str:
    if result.diagnostics.get("code") == "agent.tool_action_prepared":
        return QCoreApplication.translate(
            "AgentWorkspaceWindow", "Запрос ожидает подтверждения действия."
        )
    if result.status == "completed":
        return QCoreApplication.translate("AgentMessages", "Запрос записан в историю.")
    if result.status == "cancelled":
        return QCoreApplication.translate("AgentMessages", "Запрос агенту отменён.")
    if result.status == "failed":
        details = str(result.answer or result.diagnostics.get("error") or "").strip()
        return f"Ошибка агента: {details}".strip()
    if result.status == "blocked":
        return QCoreApplication.translate("AgentMessages", "Агент не может выполнить этот запрос.")
    return f"Запрос агенту завершён: {result.status}".strip()


def _compact_redaction_report(snapshot: Mapping[str, Any]) -> dict[str, Any]:
    report = _mapping(snapshot.get("redaction_report"))
    summary = _mapping(report.get("summary"))
    findings = report.get("findings")
    if not isinstance(findings, list):
        findings = []
    return {
        "context_snapshot_id": str(snapshot.get("id") or ""),
        "has_redactions": bool(report.get("has_redactions")),
        "summary": summary,
        "findings": [
            {
                "path": str(_mapping(finding).get("path") or ""),
                "reason": str(_mapping(finding).get("reason") or ""),
                "action": str(_mapping(finding).get("action") or ""),
                "count": int(_mapping(finding).get("count") or 0),
            }
            for finding in findings
        ],
    }


def _context_allowed_path_prefixes(payload: Mapping[str, Any]) -> tuple[str, ...]:
    project_path = str(payload.get("project_path") or "").strip()
    if not project_path:
        return ()
    try:
        project_dir = str(PureWindowsPath(project_path).parent)
    except Exception:
        project_dir = ""
    return tuple(part for part in (project_path, project_dir) if part and part != ".")


def _compact_artifact_ref(ref: Mapping[str, Any]) -> str:
    metadata = _mapping(ref.get("metadata"))
    label = str(ref.get("label") or ref.get("id") or "").strip()
    kind = str(ref.get("kind") or "artifact").strip()
    location = str(ref.get("uri") or ref.get("path") or "").strip()
    created_at = str(ref.get("created_at") or "").strip()
    source = str(ref.get("source") or "").strip()
    source_id = str(ref.get("source_id") or "").strip()
    action_kind = str(ref.get("action_kind") or "").strip()
    lines = [
        " | ".join(part for part in (created_at, kind, label) if part),
    ]
    if location:
        lines.append("ref: " + location)
    source_parts = [part for part in (source, source_id, action_kind) if part]
    if source_parts:
        lines.append("source: " + " | ".join(source_parts))
    description = str(
        metadata.get("description")
        or metadata.get("summary")
        or metadata.get("note")
        or ""
    ).strip()
    if description:
        lines.append("details: " + description)
    return "\n".join(line for line in lines if line)


def _compact_attachment_record(record: Mapping[str, Any]) -> str:
    metadata = _mapping(record.get("metadata"))
    label = str(
        record.get("label") or record.get("artifact_id") or record.get("id") or ""
    ).strip()
    status = str(record.get("status") or "").strip()
    media_kind = str(record.get("media_kind") or "artifact").strip()
    retention_mode = str(record.get("retention_mode") or "").strip()
    created_at = str(record.get("created_at") or "").strip()
    source_path = str(record.get("source_path") or "").strip()
    stored_path = str(record.get("stored_path") or "").strip()
    thumbnail_path = str(record.get("thumbnail_path") or "").strip()
    uri = str(record.get("uri") or "").strip()
    mime_type = str(record.get("mime_type") or "").strip()
    error_code = str(record.get("error_code") or "").strip()
    lines = [
        " | ".join(part for part in (created_at, media_kind, status, label) if part)
    ]
    detail_parts = [part for part in (retention_mode, mime_type) if part]
    if detail_parts:
        lines.append("storage: " + " | ".join(detail_parts))
    if source_path:
        lines.append("source: " + source_path)
    elif uri:
        lines.append("source: " + uri)
    if stored_path:
        lines.append("stored: " + stored_path)
    if thumbnail_path:
        lines.append("thumbnail: " + thumbnail_path)
    if error_code:
        lines.append("error: " + error_code)
    description = str(
        metadata.get("description")
        or metadata.get("summary")
        or metadata.get("note")
        or ""
    ).strip()
    if description:
        lines.append("details: " + description)
    return "\n".join(line for line in lines if line)


def _artifact_ref_dialog_line(ref: Mapping[str, Any]) -> str:
    label = str(ref.get("label") or ref.get("id") or "artifact").strip()
    kind = str(ref.get("kind") or ref.get("type") or "artifact").strip()
    location = str(ref.get("uri") or ref.get("path") or ref.get("href") or "").strip()
    parts = [part for part in (kind, label, location) if part]
    return " | ".join(parts)


def _setting_attr(settings: Any, name: str) -> Any:
    return getattr(settings, name, None) if settings is not None else None


def _policy_payload(policy: Any) -> dict[str, Any]:
    if policy is None:
        return {}
    return {
        "codegen_review_enabled": getattr(policy, "codegen_review_enabled", None),
        "automation_execution_enabled": getattr(
            policy,
            "automation_execution_enabled",
            None,
        ),
        "support_prepare_diagnostics_enabled": getattr(
            policy,
            "support_prepare_diagnostics_enabled",
            None,
        ),
        "cv_mode_plan_mutation_enabled": getattr(
            policy,
            "cv_mode_plan_mutation_enabled",
            None,
        ),
        "cv_mode_review_enabled": getattr(
            policy,
            "cv_mode_review_enabled",
            None,
        ),
        "cv_mode_export_enabled": getattr(
            policy,
            "cv_mode_export_enabled",
            None,
        ),
        "runtime_dependency_execute_enabled": getattr(
            policy,
            "runtime_dependency_execute_enabled",
            None,
        ),
        "tree_module_apply_enabled": getattr(
            policy,
            "tree_module_apply_enabled",
            None,
        ),
    }
