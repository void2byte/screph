"""Session-scoped usage projection for Agent UI."""

from __future__ import annotations

from typing import Any, Mapping

from llm.core.usage_totals import aggregate_usage_payloads


class AgentUsageAccumulator:
    """Aggregate turns once while keeping Codex conversation totals by maximum."""

    def __init__(self) -> None:
        self.reset()

    def reset(self) -> None:
        self._turns: dict[str, dict[str, Any]] = {}
        self._native: dict[str, Any] = {}
        self._current: dict[str, Any] = {}

    def begin_turn(self, request_id: str) -> None:
        self._current = {"request_id": str(request_id or ""), "usage": {}}

    def observe(self, payload: Mapping[str, Any] | None, *, request_id: str = "") -> None:
        raw = dict(payload or {})
        nested = raw.get("turn")
        if isinstance(nested, Mapping):
            raw = dict(nested)
            raw.setdefault("source", "custom")
            raw.setdefault("scope", "turn")
        scope = str(raw.get("scope") or "turn")
        if scope == "conversation":
            self._native = _merge_max(self._native, raw)
            self._current = {"request_id": str(request_id or "native"), "usage": dict(raw)}
            return
        key = str(request_id or self._current.get("request_id") or "current")
        self._turns[key] = dict(raw)
        self._current = {"request_id": key, "usage": dict(raw)}

    def restore(self, payload: Mapping[str, Any] | None, *, request_id: str = "") -> None:
        self.observe(payload, request_id=request_id)

    def snapshot(self) -> dict[str, Any]:
        result: dict[str, Any] = {"source": "agent", "scope": "session"}
        result.update(aggregate_usage_payloads(self._turns.values()))
        if self._turns and result["cost_usd"] is None:
            result["_cost_unknown"] = True
        sources = {item.get("source", "custom") for item in self._turns.values()}
        if len(sources) == 1:
            result["source"] = next(iter(sources))
        if self._native:
            result = _merge_max(result, self._native)
            result["scope"] = "conversation"
            result["source"] = "codex"
        result["turn"] = dict(self._current.get("usage") or {})
        if self._native and "usage_complete" in self._native:
            result["usage_complete"] = bool(self._native["usage_complete"])
        else:
            result["usage_complete"] = bool(
                self._turns and all(bool(item.get("usage_complete", False)) for item in self._turns.values())
            )
        if any(item.get("_cost_unknown") for item in (*self._turns.values(), self._native)):
            result["cost_usd"] = None
        return result


def _merge_max(target: Mapping[str, Any], source: Mapping[str, Any]) -> dict[str, Any]:
    result = dict(target)
    for key, value in source.items():
        if key in {"prompt_tokens", "completion_tokens", "total_tokens", "cache_read_tokens", "cache_write_tokens", "native_conversation_total_tokens"}:
            try:
                if value not in (None, ""):
                    result[key] = max(int(result.get(key) or 0), int(value))
            except (TypeError, ValueError):
                pass
        elif key == "cost_usd":
            if value in (None, ""):
                result["_cost_unknown"] = True
                result[key] = None
            elif not result.get("_cost_unknown"):
                result[key] = value
        elif value not in (None, ""):
            result[key] = value
    return result
