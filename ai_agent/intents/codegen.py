"""Codegen task parsing and response construction."""

from __future__ import annotations

from typing import Mapping


def _build_codegen_handoff_context(
    text: str, context: object | None
) -> dict[str, object] | None:
    project_path = str(getattr(context, "project_path", "") or "").strip()
    if not project_path:
        return None
    metadata = getattr(context, "metadata", {}) or {}
    payload: dict[str, object] = {
        "project_json_path": project_path,
        "surface": str(getattr(context, "source", "") or "").strip(),
        "subject_id": str(getattr(context, "subject_id", "") or "").strip(),
        "message": str(text or "").strip(),
    }
    workspace = str(metadata.get("workspace") or "").strip()
    if workspace:
        payload["workspace"] = workspace
    guide_path = str(metadata.get("guide_path") or "").strip()
    if guide_path:
        payload["guide_path"] = guide_path
    artifact_refs = metadata.get("artifact_refs")
    if isinstance(artifact_refs, list):
        payload["artifact_refs"] = list(artifact_refs)
    return payload


def _looks_like_codegen_review_task(text: str) -> bool:
    if not text:
        return False
    return any(
        marker in text for marker in ("screph code", "codegen", "кодоген")
    ) and any(
        marker in text
        for marker in (
            "review",
            "ревью",
            "проверь результат",
            "оцени результат",
            "result",
        )
    )


def _looks_like_codegen_list_sessions_task(text: str) -> bool:
    if not text:
        return False
    return (
        any(marker in text for marker in ("codegen", "screph code"))
        and any(marker in text for marker in ("session", "sessions", "сесс", "окн"))
        and any(marker in text for marker in ("list", "спис", "покаж", "актив"))
    )


def _looks_like_codegen_send_task(text: str) -> bool:
    if not text:
        return False
    return any(marker in text for marker in ("codegen", "screph code")) and any(
        marker in text for marker in ("отправ", "передай", "send", "handoff")
    )


def _looks_like_codegen_explain_task(text: str) -> bool:
    if not text:
        return False
    return any(
        marker in text for marker in ("codegen", "screph code", "handoff")
    ) and any(
        marker in text for marker in ("объяс", "поясн", "что будет", "how", "explain")
    )


def _looks_like_codegen_prepare_task(text: str) -> bool:
    if not text:
        return False
    return any(
        marker in text for marker in ("codegen", "screph code", "handoff")
    ) and any(marker in text for marker in ("подготов", "prepare", "собер", "контекст"))


def _looks_like_codegen_open_workspace_task(text: str) -> bool:
    if not text:
        return False
    return any(marker in text for marker in ("codegen", "screph code")) and any(
        marker in text for marker in ("open", "открой", "запусти")
    )


def _build_codegen_review_payload_from_context(
    context: object | None,
) -> dict[str, object]:
    metadata = getattr(context, "metadata", {}) or {}
    if not isinstance(metadata, Mapping):
        return {}
    codegen_result = metadata.get("codegen_result")
    if isinstance(codegen_result, Mapping):
        return {"result": _codegen_review_owner_input(codegen_result)}
    chat_result = metadata.get("chat_result")
    if isinstance(chat_result, Mapping):
        chat_result_payload = dict(chat_result)
        diagnostics = (
            dict(chat_result_payload.get("diagnostics"))
            if isinstance(chat_result_payload.get("diagnostics"), Mapping)
            else {}
        )
        usage = (
            dict(chat_result_payload.get("usage"))
            if isinstance(chat_result_payload.get("usage"), Mapping)
            else {}
        )
        result_payload: dict[str, object] = {
            "status": str(chat_result_payload.get("status") or ""),
            "result_id": str(
                chat_result_payload.get("request_id")
                or chat_result_payload.get("message_id")
                or ""
            ),
            "runtime_backend": str(
                diagnostics.get("runtime_backend")
                or diagnostics.get("selected_backend")
                or diagnostics.get("requested_backend")
                or ""
            ),
            "llm_metrics": {"usage": usage},
        }
        request_path = str(metadata.get("request_path") or "").strip()
        if request_path:
            result_payload["request_path"] = request_path
        context_summary = metadata.get("context_summary")
        if isinstance(context_summary, Mapping):
            result_payload["context_summary"] = dict(context_summary)
        return {"result": _codegen_review_owner_input(result_payload)}
    return {}


def _codegen_review_owner_input(source: Mapping) -> dict[str, object]:
    """Project current result producers onto fields consumed by the review owner."""
    result = {key: source[key] for key in (
        "status", "text", "answer", "details", "details_full", "runtime_backend",
        "request_path", "result_id", "timeline", "steps",
    ) if key in source and source[key] not in (None, "")}
    summary = source.get("context_summary")
    if isinstance(summary, Mapping) and "artifact_ref_count" in summary:
        result["context_summary"] = {"artifact_ref_count": summary["artifact_ref_count"]}
    metrics = source.get("llm_metrics")
    usage = metrics.get("usage") if isinstance(metrics, Mapping) else None
    if isinstance(usage, Mapping) and "total_tokens" in usage:
        result["llm_metrics"] = {"usage": {"total_tokens": usage["total_tokens"]}}
    return result


def _build_codegen_open_workspace_payload(context: object | None) -> dict[str, object]:
    metadata = getattr(context, "metadata", {}) or {}
    if not isinstance(metadata, Mapping):
        metadata = {}
    payload: dict[str, object] = {}
    workspace = str(
        metadata.get("workspace")
        or metadata.get("workspace_root")
        or metadata.get("project_root")
        or getattr(context, "project_path", "")
        or ""
    ).strip()
    if workspace:
        payload["workspace"] = workspace
    project_path = str(
        metadata.get("project_json_path")
        or metadata.get("project_path")
        or getattr(context, "project_path", "")
        or ""
    ).strip()
    if project_path:
        payload["project_path"] = project_path
    return payload
