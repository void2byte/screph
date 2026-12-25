from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Iterable


@dataclass(frozen=True)
class GraphSearchMatch:
    key: str
    node_id: str
    title: str
    node_type: str
    reasons: tuple[str, ...]


def _normalize_words(values: Iterable[Any]) -> list[str]:
    words: list[str] = []
    for value in values:
        text = str(value or "").strip().lower()
        if text:
            words.append(text)
    return words


def _parse_query(query: str) -> tuple[list[tuple[str, str]], list[str]]:
    filters: list[tuple[str, str]] = []
    text_terms: list[str] = []
    for raw_token in str(query or "").split():
        token = str(raw_token or "").strip()
        if not token:
            continue
        if ":" in token:
            prefix, value = token.split(":", 1)
            normalized_prefix = str(prefix or "").strip().lower()
            normalized_value = str(value or "").strip().lower()
            if normalized_prefix in {
                "kind",
                "state",
                "warning",
                "severity",
                "role",
                "type",
                "title",
                "exec",
            } and normalized_value:
                filters.append((normalized_prefix, normalized_value))
                continue
        text_terms.append(token.lower())
    return filters, text_terms


def build_graph_search_matches(spec, validation_report, runtime_snapshot, query: str) -> list[GraphSearchMatch]:
    raw_query = str(query or "").strip()
    if not raw_query:
        return []

    filters, text_terms = _parse_query(raw_query)
    node_reports = dict(getattr(validation_report, "node_reports", {}) or {})
    trace_entries = list(getattr(runtime_snapshot, "trace", []) or []) if runtime_snapshot is not None else []
    runtime_by_node: dict[str, dict[str, Any]] = {}
    for entry in trace_entries:
        if not isinstance(entry, dict):
            continue
        node_id = str(entry.get("id") or "").strip()
        if node_id:
            runtime_by_node[node_id] = dict(entry)

    matches: list[GraphSearchMatch] = []
    for node in list(getattr(spec, "nodes", []) or []):
        node_id = str(getattr(node, "id", "") or "").strip()
        if not node_id:
            continue
        node_title = str(getattr(node, "title", "") or getattr(node, "node_type", "") or node_id).strip()
        node_type = str(getattr(node, "node_type", "") or "").strip()
        node_role = str(getattr(getattr(node, "role", ""), "value", getattr(node, "role", "")) or "").strip().lower()
        validation_entry = node_reports.get(node_id)
        runtime_entry = runtime_by_node.get(node_id, {})

        issues = [str(item).strip() for item in (getattr(validation_entry, "issues", []) or []) if str(item).strip()]
        warnings = [str(item).strip() for item in (getattr(validation_entry, "warnings", []) or []) if str(item).strip()]
        notes = [str(item).strip() for item in (getattr(validation_entry, "notes", []) or []) if str(item).strip()]
        runtime_warnings = [str(item).strip() for item in (runtime_entry.get("warnings") or []) if str(item).strip()]
        runtime_state = str(runtime_entry.get("runtime_state") or "").strip().lower()
        exec_mode = str(runtime_entry.get("exec_mode") or "").strip().lower()
        runtime_summary = str(runtime_entry.get("runtime_summary") or "").strip()

        payload_kinds = _normalize_words(
            [
                item.get("kind")
                for item in (
                    list(runtime_entry.get("input_payloads") or [])
                    + list(runtime_entry.get("output_payloads") or [])
                )
                if isinstance(item, dict)
            ]
        )
        severity_names: list[str] = []
        if issues:
            severity_names.append("blocker")
        if warnings:
            severity_names.append("warning")
        if notes:
            severity_names.append("note")

        search_haystack = _normalize_words(
            [
                node_title,
                node_type,
                node_role,
                runtime_summary,
                runtime_state,
                exec_mode,
                *issues,
                *warnings,
                *notes,
                *runtime_warnings,
                *payload_kinds,
            ]
        )

        reason_parts: list[str] = []
        matched = True
        for prefix, value in filters:
            if prefix == "kind":
                if value not in payload_kinds:
                    matched = False
                    break
                reason_parts.append(f"payload kind={value}")
            elif prefix == "state":
                if value != runtime_state:
                    matched = False
                    break
                reason_parts.append(f"runtime state={runtime_state}")
            elif prefix == "warning":
                warning_pool = _normalize_words([*warnings, *runtime_warnings, *issues])
                if not any(value in item for item in warning_pool):
                    matched = False
                    break
                reason_parts.append(f"warning contains '{value}'")
            elif prefix == "severity":
                if value not in severity_names:
                    matched = False
                    break
                reason_parts.append(f"severity={value}")
            elif prefix == "role":
                if value != node_role:
                    matched = False
                    break
                reason_parts.append(f"role={node_role}")
            elif prefix == "type":
                if value not in node_type.lower():
                    matched = False
                    break
                reason_parts.append(f"type contains '{value}'")
            elif prefix == "title":
                if value not in node_title.lower():
                    matched = False
                    break
                reason_parts.append(f"title contains '{value}'")
            elif prefix == "exec":
                if value != exec_mode:
                    matched = False
                    break
                reason_parts.append(f"exec={exec_mode}")
        if not matched:
            continue

        for term in text_terms:
            if not any(term in candidate for candidate in search_haystack):
                matched = False
                break
            reason_parts.append(f"text contains '{term}'")
        if not matched:
            continue

        if not reason_parts:
            reason_parts.append("matches current graph search query")
        matches.append(
            GraphSearchMatch(
                key=f"{node_id}|{raw_query.lower()}",
                node_id=node_id,
                title=node_title,
                node_type=node_type,
                reasons=tuple(reason_parts),
            )
        )
    return matches
