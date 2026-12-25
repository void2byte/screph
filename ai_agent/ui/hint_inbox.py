"""Pure hint inbox projections for the agent workspace."""

from __future__ import annotations

from typing import Any, Mapping
from ai_agent.context_builder import build_context_snapshot_from_event
from ai_agent.contracts import AgentContextSnapshot
from screph_process.messages import translate


def _context_from_runtime_hint(
    runtime: Any,
    hint: object,
    *,
    session_id: str,
) -> AgentContextSnapshot | None:
    event_id = str(getattr(hint, "event_id", "") or "").strip()
    recent_events = getattr(runtime, "recent_events", None)
    if not event_id or not callable(recent_events):
        return None
    for event in reversed(tuple(recent_events(limit=200))):
        if str(getattr(event, "event_id", "") or "") == event_id:
            return build_context_snapshot_from_event(
                event,
                session_id=session_id,
                extra_metadata={
                    "entrypoint": "agent_workspace_hint",
                    "hint_id": str(getattr(hint, "hint_id", "") or ""),
                },
            )
    return None


def _chat_task_from_hint(hint: object) -> str:
    response = getattr(hint, "response", None)
    answer = str(getattr(response, "answer", "") or "").strip()
    event_kind = str(getattr(hint, "event_kind", "") or "").strip()
    event_id = str(getattr(hint, "event_id", "") or "").strip()
    source = str(getattr(hint, "source", "") or "").strip()
    actions = tuple(getattr(response, "proposed_actions", ()) or ())
    lines = [
        translate("AgentMessages", "Разбери подсказку агента и предложи следующий шаг."),
        "",
        f"event: {event_kind or event_id}",
    ]
    if source:
        lines.append(f"source: {source}")
    if answer:
        lines.extend(["", translate("AgentMessages", "Подсказка:"), answer])
    if actions:
        lines.extend(["", translate("AgentMessages", "Предложенные действия:")])
        for action in actions:
            kind = str(getattr(action, "kind", "") or "").strip()
            summary = str(
                getattr(action, "human_summary", "")
                or getattr(action, "human_title", "")
                or ""
            ).strip()
            if kind and summary:
                lines.append(f"- {kind}: {summary}")
            elif kind:
                lines.append(f"- {kind}")
    return "\n".join(lines)


def _hint_history_metadata(hint: object) -> dict[str, Any]:
    response = getattr(hint, "response", None)
    diagnostics = dict(getattr(response, "diagnostics", {}) or {})
    category = str(getattr(hint, "category", "") or "").strip()
    diagnostic_category = str(diagnostics.get("category") or "").strip()
    return {
        "hint_id": str(getattr(hint, "hint_id", "") or ""),
        "event_id": str(getattr(hint, "event_id", "") or ""),
        "event_kind": str(getattr(hint, "event_kind", "") or ""),
        "source": str(getattr(hint, "source", "") or ""),
        "category": (
            diagnostic_category
            if category in {"", "general"} and diagnostic_category
            else category or "general"
        ),
        "priority": _hint_priority_from_hint_or_diagnostics(hint, diagnostics),
        "group_key": str(getattr(hint, "group_key", "") or ""),
        "occurrence_count": max(
            1,
            int(getattr(hint, "occurrence_count", 1) or 1),
        ),
        "last_event_id": str(getattr(hint, "last_event_id", "") or ""),
        "last_seen_at": str(getattr(hint, "last_seen_at", "") or ""),
        "diagnostics": diagnostics,
    }


def _filter_hints_for_query(
    hints: tuple[object, ...],
    query: str,
) -> tuple[object, ...]:
    needle = str(query or "").strip().lower()
    if not needle:
        return tuple(hints)
    return tuple(hint for hint in hints if needle in _hint_search_text(hint))


def _sort_hints_for_display(hints: tuple[object, ...]) -> tuple[object, ...]:
    return tuple(
        sorted(
            hints,
            key=lambda hint: (
                -_hint_priority(hint),
                str(getattr(hint, "created_at", "") or ""),
                str(getattr(hint, "hint_id", "") or ""),
            ),
        )
    )


def _hint_digest_from_hints(hints: tuple[object, ...]) -> dict[str, Any]:
    categories: dict[str, int] = {}
    sources: dict[str, int] = {}
    max_priority = 0
    repeated_count = 0
    escalated_count = 0
    for hint in hints:
        category = str(getattr(hint, "category", "") or "general")
        source = str(getattr(hint, "source", "") or "agent")
        categories[category] = categories.get(category, 0) + 1
        sources[source] = sources.get(source, 0) + 1
        priority = _hint_priority(hint)
        max_priority = max(max_priority, priority)
        try:
            occurrence_count = max(1, int(getattr(hint, "occurrence_count", 1) or 1))
        except Exception:
            occurrence_count = 1
        if occurrence_count > 1:
            repeated_count += 1
        response = getattr(hint, "response", None)
        diagnostics = dict(getattr(response, "diagnostics", {}) or {})
        if diagnostics.get("repeated_hint") is True:
            escalated_count += 1
    return {
        "total": len(hints),
        "categories": dict(sorted(categories.items())),
        "sources": dict(sorted(sources.items())),
        "max_priority": max_priority,
        "repeated_count": repeated_count,
        "escalated_count": escalated_count,
    }


def _hint_priority(hint: object) -> int:
    try:
        return int(getattr(hint, "priority", 50))
    except Exception:
        return 50


def _hint_priority_from_hint_or_diagnostics(
    hint: object,
    diagnostics: Mapping[str, Any],
) -> int:
    try:
        value = getattr(hint, "priority", None)
        if value not in (None, ""):
            return int(value)
        return int(diagnostics.get("priority", 50))
    except Exception:
        return 50


def _hint_search_text(hint: object) -> str:
    response = getattr(hint, "response", None)
    actions = tuple(getattr(response, "proposed_actions", ()) or ())
    parts = [
        str(getattr(hint, "hint_id", "") or ""),
        str(getattr(hint, "event_id", "") or ""),
        str(getattr(hint, "event_kind", "") or ""),
        str(getattr(hint, "source", "") or ""),
        str(getattr(hint, "category", "") or ""),
        str(getattr(hint, "priority", "") or ""),
        str(getattr(hint, "group_key", "") or ""),
        str(getattr(hint, "occurrence_count", "") or ""),
        str(getattr(hint, "last_event_id", "") or ""),
        str(getattr(response, "answer", "") or ""),
    ]
    for action in actions:
        parts.extend(
            [
                str(getattr(action, "kind", "") or ""),
                str(getattr(action, "competence", "") or ""),
                str(getattr(action, "human_title", "") or ""),
                str(getattr(action, "human_summary", "") or ""),
            ]
        )
    return " ".join(parts).lower()
