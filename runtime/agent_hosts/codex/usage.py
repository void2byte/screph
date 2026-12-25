"""Project active native-session counters onto one application turn.

Codex may restart its counters on resume. The first current-turn notification
contains both the active-session total and the last model call, which identify
the baseline without assuming that counters survive thread reloads.
"""


def _counts(value):
    if not isinstance(value, dict):
        return {}
    return {key: count for key, count in value.items()
            if key in {"inputTokens", "outputTokens", "totalTokens", "cachedInputTokens"}
            and type(count) is int and count >= 0}


class NativeTurnUsage:
    REQUIRED = {"inputTokens", "outputTokens", "totalTokens"}

    def __init__(self):
        self.has_history = False
        self.baseline = None

    def observe(self, payload):
        raw = payload if isinstance(payload, dict) else {}
        total, last = _counts(raw.get("total")), _counts(raw.get("last"))
        valid = self.REQUIRED <= total.keys()
        if self.baseline is None and valid:
            if self.REQUIRED <= last.keys() and all(total[key] >= last[key] for key in self.REQUIRED):
                self.baseline = {key: value-last[key] for key, value in total.items() if key in last}
            elif not self.has_history:
                self.baseline = {key: 0 for key in total}
        valid = valid and self.baseline is not None and all(
            total[key] >= self.baseline[key] for key in self.REQUIRED
        )
        measured = ({key: value-self.baseline[key] for key, value in total.items()
                     if key in self.baseline and value >= self.baseline[key]} if valid else {})
        return {
            "prompt_tokens": measured.get("inputTokens"),
            "completion_tokens": measured.get("outputTokens"),
            "total_tokens": measured.get("totalTokens"),
            "cache_read_tokens": measured.get("cachedInputTokens"),
            "native_session_total_tokens": total.get("totalTokens"),
            "source": "codex", "scope": "turn", "cost_usd": None,
            "usage_complete": bool(valid),
        }
