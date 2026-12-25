"""Observed token deltas and unresolved reservations in a sliding time window."""

from collections import deque


class TokenWindow:
    """Called only under ModelBudget.lock; contains no prompts or credentials."""

    retention_seconds = 86_400

    def __init__(self):
        self.events = deque()
        self.reservations = {}

    def reserve(self, row, now):
        self.reservations[id(row)] = [row, None]

    def observe(self, row, previous_total, now):
        delta = max(0, row["total_tokens"] - previous_total)
        if delta:
            self.events.append((now, delta))

    def release(self, row, now):
        if row["usage_status"] in {"reported", "not_dispatched"}:
            self.reservations.pop(id(row), None)
        elif id(row) in self.reservations:
            self.reservations[id(row)][1] = now

    def snapshot(self, now, seconds):
        while self.events and self.events[0][0] <= now - self.retention_seconds:
            self.events.popleft()
        observed = sum(tokens for at, tokens in self.events if at > now - seconds)
        reserved = 0
        for identity, (row, closed_at) in list(self.reservations.items()):
            if closed_at is not None and closed_at <= now - self.retention_seconds:
                del self.reservations[identity]
            elif closed_at is None or closed_at > now - seconds:
                reserved += max(0, row["reserved_tokens"] - row["total_tokens"])
        return dict(tokens=observed + reserved, observed_tokens=observed, reserved_tokens=reserved)
