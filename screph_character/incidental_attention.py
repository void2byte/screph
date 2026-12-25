"""Deterministic, finite attention to authored actions and highlights."""
from __future__ import annotations

from collections import OrderedDict, deque
from dataclasses import dataclass
import math


@dataclass(frozen=True)
class Notice:
    identity: object
    kind: str
    began: float
    expires: float
    lead_until: float
    head_weight: float


class IncidentalAttention:
    """Attend every semantic action; pointer transit never steals its attention.

    The caller supplies the demonstration's paused clock and predicted duration.
    This policy neither moves the character nor waits for an animation.
    """

    ACTIONS = frozenset({"drag", "click", "key", "modifier", "scroll"})
    KINDS = ACTIONS | {"move", "highlight"}
    MIN_DWELL = .65
    MAX_HIGHLIGHT_HOLD = 6.

    def __init__(self):
        self._decisions = OrderedDict()
        self.records = deque(maxlen=128)
        self.active = None
        self.counts = {kind: dict(offered=0, selected=0) for kind in sorted(self.KINDS)}

    def advance(self, now):
        if self.active is not None and now >= self.active.expires:
            self.active = None
        return self.active

    def offer(self, kind, identity, *, now, duration, lead=0.):
        if kind not in self.KINDS:
            raise ValueError("Unknown attention stimulus: " + kind)
        if not all(math.isfinite(v) and v >= 0 for v in (now, duration, lead)):
            raise ValueError("Attention times must be finite and nonnegative")
        self.advance(now)
        hold = max(self.MIN_DWELL, duration+.35)
        if kind == "highlight":
            hold = min(self.MAX_HIGHLIGHT_HOLD, hold)
        if identity in self._decisions:
            # A trace or resume refines its finite action budget. Long semantic
            # actions retain attention until their declared end, including drag.
            if self.active is not None and self.active.identity == identity:
                old = self.active
                expires = max(old.expires, now+hold)
                if kind == "highlight":
                    expires = min(old.began+self.MAX_HIGHLIGHT_HOLD, expires)
                self.active = Notice(identity, kind, old.began,
                    expires,
                    now+lead, old.head_weight)
            return self.active is not None and self.active.identity == identity
        self.counts[kind]["offered"] += 1
        reason = "selected"
        if kind == "move":
            reason = "pointer_transit"
        elif kind == "highlight" and self.active is not None and self.active.kind in self.ACTIONS:
            reason = "action_priority"
        selected = reason == "selected"
        self._decisions[identity] = selected
        while len(self._decisions) > 128:
            self._decisions.popitem(last=False)
        self.records.append(dict(kind=kind, elapsed=round(now, 3),
                                 duration=round(duration, 3), lead=round(lead, 3),
                                 selected=selected, reason=reason))
        if selected:
            self.counts[kind]["selected"] += 1
            self.active = Notice(identity, kind, now,
                now+hold,
                now+lead, max(.65, min(1., duration/.8)))
        return selected

    def clear(self):
        self.active = None
        self._decisions.clear()

    def report(self):
        return dict(counts={kind: dict(values) for kind, values in self.counts.items()},
                    decisions=list(self.records))
