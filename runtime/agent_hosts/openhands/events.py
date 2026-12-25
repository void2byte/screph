"""Provider-neutral SDK stream and usage extraction, without message logging."""

from collections.abc import Mapping


def stream_chunk_text(chunk: object) -> str:
    choices = chunk.get("choices") if isinstance(chunk, Mapping) else getattr(chunk, "choices", None)
    parts = []
    for choice in choices or ():
        delta = choice.get("delta") if isinstance(choice, Mapping) else getattr(choice, "delta", None)
        content = delta.get("content") if isinstance(delta, Mapping) else getattr(delta, "content", None)
        if isinstance(content, str):
            parts.append(content)
    return "".join(parts)


def conversation_usage(conversation) -> dict:
    metrics = conversation.conversation_stats.get_combined_metrics()
    tokens = metrics.accumulated_token_usage
    usage = {key: int(getattr(tokens, key, 0) or 0) for key in (
        "prompt_tokens", "completion_tokens", "cache_read_tokens", "cache_write_tokens", "reasoning_tokens"
    )}
    usage["total_tokens"] = usage["prompt_tokens"] + usage["completion_tokens"]
    # A zero default is not evidence that an unpriced model is free.
    usage["cost_usd"] = float(metrics.accumulated_cost) if metrics.accumulated_cost else None
    return usage


def turn_usage(before: dict, after: dict) -> dict:
    result = {key: max(0, after[key] - before.get(key, 0)) for key in after if key != "cost_usd"}
    result["cost_usd"] = (max(0.0, after["cost_usd"] - (before.get("cost_usd") or 0.0))
                          if after.get("cost_usd") is not None else None)
    return {**result, "source": "openhands", "scope": "turn"}
