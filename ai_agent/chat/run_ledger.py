"""One owner for a task's model calls, known usage and conservative reservations.

These local estimates are accounting, not admission limits or billing.
Completed and interrupted calls retain their evidence independently of UI state.
"""

from __future__ import annotations

from dataclasses import replace
import math
from typing import Any, Callable

from llm.core.usage_totals import aggregate_usage_payloads

from .prompt_payload import final_prompt_chars
from .tool_session import ToolCallCancelled

USAGE_KEYS = (
    "prompt_tokens",
    "completion_tokens",
    "total_tokens",
    "cache_read_tokens",
    "cache_write_tokens",
)


class AgentRunLedger:
    def __init__(
        self,
        *,
        previous: dict | None = None,
        usage_callback: Callable[[dict], None] | None = None,
    ) -> None:
        previous = dict(previous or {})
        self.calls: list[dict[str, Any]] = []
        self.previous = previous
        self.trace: list[dict] = []
        self.usage_callback = usage_callback

    @classmethod
    def for_request(cls, request, *, usage_callback=None):
        return cls(
            previous=dict(request.metadata.get("previous_run_usage") or {}),
            usage_callback=usage_callback,
        )

    def invoke(self, runtime, request, *, should_stop=None):
        if should_stop and should_stop():
            raise ToolCallCancelled("Agent cancelled before provider dispatch.")
        # Two characters per token leaves more reserve than the context estimator.
        # Images reserve their own allowance; actual provider usage remains authoritative.
        reservation = math.ceil(
            final_prompt_chars(
                request.system_prompt, request.user_prompt, request.response_format
            )
            / 2
        )
        reservation += int(request.max_tokens or 0) + (
            4096 if request.image_path else 0
        )
        row = {
            "reservation": reservation,
            "usage": {},
            "complete": False,
            "cost_usd": None,
        }
        self.calls.append(row)
        upstream = request.on_usage

        def usage_observed(usage):
            # Providers may finish with an empty usage object after reporting a
            # populated stream event. Zero must not erase observed consumption.
            row["usage"] = {
                k: max(int(row["usage"].get(k, 0)), int(getattr(usage, k, 0) or 0))
                for k in USAGE_KEYS
            }
            self._emit_usage()
            if upstream:
                upstream(usage)

        response = runtime.invoke(replace(request, on_usage=usage_observed))
        usage_observed(getattr(response, "usage", None))
        row["complete"] = bool(
            getattr(getattr(response, "usage", None), "total_tokens", 0)
        )
        row["cost_usd"] = getattr(response, "cost_usd", None)
        row["model"] = getattr(response, "model", "")
        self._emit_usage()
        return response

    def _emit_usage(self) -> None:
        if self.usage_callback is None:
            return
        payload = dict(self.usage().get("turn") or {})
        payload["scope"] = "turn"
        self.usage_callback(payload)

    @staticmethod
    def _charge(row):
        known = int(row["usage"].get("total_tokens", 0))
        return known if row["complete"] else max(known, row["reservation"])

    def usage(self) -> dict:
        return {**self._summarize(self.previous), "turn": self._summarize({})}

    def _summarize(self, previous: dict) -> dict:
        snapshots = [{**c["usage"], "cost_usd": c["cost_usd"]} for c in self.calls]
        if previous:
            snapshots.insert(0, previous)
        totals = {**dict.fromkeys(USAGE_KEYS, 0), **aggregate_usage_payloads(snapshots)}
        complete = previous.get("usage_complete", True) and all(
            c["complete"] for c in self.calls
        )
        totals["reported_total_tokens"] = totals["total_tokens"]
        if not complete and not totals["total_tokens"]:
            totals["total_tokens"] = None
        totals.update(
            usage_complete=bool(complete),
            llm_calls=int(previous.get("llm_calls", 0)) + len(self.calls),
            charged_tokens=int(previous.get("charged_tokens", 0))
            + sum(self._charge(c) for c in self.calls),
        )
        return totals
