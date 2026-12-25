"""Exact, expiring, single-use claims shared by cleanup boundaries."""

from __future__ import annotations

from copy import deepcopy
from dataclasses import replace
from datetime import datetime, timezone
from threading import RLock
from typing import Generic, TypeVar

from .contracts import CleanupPlan


Payload = TypeVar("Payload")


def _expires_at(plan: CleanupPlan) -> datetime:
    try:
        value = datetime.fromisoformat(plan.expires_at)
    except (TypeError, ValueError) as exc:
        raise ValueError("Cleanup plan expiry must be an ISO timestamp.") from exc
    if value.tzinfo is None or value.utcoffset() is None:
        raise ValueError("Cleanup plan expiry must include a timezone.")
    return value


class CleanupPlanClaims(Generic[Payload]):
    """Claim before calling the owner; failures after claim require a new preview."""

    def __init__(self) -> None:
        self._entries: dict[str, tuple[CleanupPlan, Payload]] = {}
        self._lock = RLock()

    def remember(self, plan: CleanupPlan, payload: Payload) -> None:
        snapshot = replace(deepcopy(plan), warnings=tuple(plan.warnings))
        expiry = _expires_at(snapshot)
        with self._lock:
            now = datetime.now(timezone.utc)
            self._entries = {
                key: entry for key, entry in self._entries.items()
                if _expires_at(entry[0]) > now
            }
            if expiry <= now:
                raise ValueError("Cleanup plan has expired; request a new preview.")
            if snapshot.plan_id in self._entries:
                raise ValueError("Cleanup plan ID is already registered.")
            self._entries[snapshot.plan_id] = (snapshot, payload)

    def claim(self, plan: CleanupPlan) -> Payload:
        with self._lock:
            entry = self._entries.get(plan.plan_id)
            if entry is None:
                raise ValueError("Cleanup plan is unknown or no longer available.")
            snapshot, payload = entry
            if plan != snapshot:
                raise ValueError("Cleanup plan does not match owner preview.")
            self._entries.pop(plan.plan_id)
            if _expires_at(snapshot) <= datetime.now(timezone.utc):
                raise ValueError("Cleanup plan has expired; request a new preview.")
            return payload
