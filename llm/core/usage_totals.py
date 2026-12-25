"""Provider-reported token totals using OpenAI Agents SDK's Usage.add."""

from __future__ import annotations

import math
from collections.abc import Iterable, Mapping
from typing import Any

def aggregate_usage_payloads(payloads: Iterable[Mapping[str, Any]]) -> dict[str, Any]:
    """Sum unique snapshots; callers own stream replacement and request identity.

    SDK zero defaults are internal arithmetic identities. Missing provider fields
    remain absent; partial sums never certify complete usage or a known price.
    """
    snapshots = tuple(payloads)
    # External turns may report no provider usage. Avoid importing the provider
    # SDK on the GUI thread merely to sum empty, unknown snapshots.
    if not snapshots or not any(snapshots):
        return {"cost_usd": None}
    from openai.types.responses.response_usage import InputTokensDetails
    from llm._vendor.openai_agents_usage.usage import Usage

    total = Usage()
    present: set[str] = set()
    costs: list[float] = []
    cost_unknown = False
    for payload in snapshots:
        counts = {}
        for key in ("prompt_tokens", "completion_tokens", "total_tokens", "cache_read_tokens", "cache_write_tokens"):
            raw = payload.get(key)
            if isinstance(raw, bool) or raw in (None, ""):
                continue
            try:
                value = int(raw)
            except (TypeError, ValueError, OverflowError):
                continue
            if value < 0 or (isinstance(raw, float) and raw != value):
                continue
            counts[key] = value
            present.add(key)
        total.add(Usage(
            input_tokens=counts.get("prompt_tokens", 0),
            output_tokens=counts.get("completion_tokens", 0),
            total_tokens=counts.get("total_tokens", 0),
            input_tokens_details=InputTokensDetails.model_validate({
                "cached_tokens": counts.get("cache_read_tokens", 0),
                "cache_write_tokens": counts.get("cache_write_tokens", 0),
            }),
        ))
        try:
            cost = float(payload["cost_usd"])
            if not math.isfinite(cost) or cost < 0 or isinstance(payload["cost_usd"], bool):
                raise ValueError("Invalid provider cost")
            costs.append(cost)
        except (KeyError, TypeError, ValueError, OverflowError):
            cost_unknown = True
    values = {
        "prompt_tokens": total.input_tokens, "completion_tokens": total.output_tokens,
        "total_tokens": total.total_tokens, "cache_read_tokens": total.input_tokens_details.cached_tokens,
        "cache_write_tokens": getattr(total.input_tokens_details, "cache_write_tokens", 0),
    }
    result = {key: values[key] for key in present}
    result["cost_usd"] = None if cost_unknown or not costs else math.fsum(costs)
    return result
