"""Bounded native identity/usage from one already completed Code result.

This is an observability projection, never a settings lookup or authority grant.
"""

from collections.abc import Mapping


def sanitize_native_execution_evidence(value):
    if not isinstance(value, Mapping) or value.get("backend") != "codex":
        return {}
    evidence = {"backend": "codex"}
    for key in ("thread_id", "turn_id", "request_id", "profile_id", "model"):
        item = value.get(key)
        if isinstance(item, str) and item and len(item) <= 256 and "\0" not in item:
            evidence[key] = item
    if not all(key in evidence for key in ("thread_id", "turn_id")):
        return {}
    raw_usage = value.get("usage")
    if isinstance(raw_usage, Mapping):
        usage = {}
        for key in ("prompt_tokens", "completion_tokens", "total_tokens", "cache_read_tokens",
                    "native_session_total_tokens"):
            item = raw_usage.get(key)
            if key in raw_usage and (item is None or type(item) is int and item >= 0):
                usage[key] = item
        if type(raw_usage.get("usage_complete")) is bool:
            usage["usage_complete"] = raw_usage["usage_complete"]
        if usage:
            evidence["usage"] = usage
    return evidence


def native_execution_evidence_from_result(result):
    if not isinstance(result, Mapping) or result.get("runtime_backend") != "codex":
        return {}
    recovery = result.get("recovery")
    metrics = result.get("llm_metrics")
    if not isinstance(recovery, Mapping):
        return {}
    metrics = metrics if isinstance(metrics, Mapping) else {}
    return sanitize_native_execution_evidence({
        "backend": "codex", "thread_id": recovery.get("native_thread_id"),
        "turn_id": recovery.get("native_turn_id"), "request_id": result.get("request_id"),
        "profile_id": metrics.get("profile_id"), "model": metrics.get("model"),
        "usage": metrics.get("usage"),
    })
