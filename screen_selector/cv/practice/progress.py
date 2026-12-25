"""Versioned local learning history; never a saved document checkpoint."""
from __future__ import annotations

from copy import deepcopy
from pathlib import Path
import re

from settings_core import (JsonSettingsStore, SettingSpec, SettingsProvider,
                           SettingsRegistry, SettingsScope, SettingsService)
from utils.app_paths import get_runtime_file
from .catalog import EXERCISE

PROGRESS_KEY = "local_state.cv.practice"
STEPS = frozenset({"source", "roi", "method", "calculate", "compare", "review"})


def empty_progress(exercise=EXERCISE):
    return dict(revision=exercise.revision, guide_id=exercise.guide_id,
                seen=[], last_attempt=None, reduced_motion=True)


def valid_progress(value, exercise=EXERCISE):
    if (set(value) != set(empty_progress()) or type(value["revision"]) is not int
            or value["revision"] != exercise.revision or value["guide_id"] != exercise.guide_id
            or type(value["reduced_motion"]) is not bool):
        return False
    seen = value["seen"]
    if (not isinstance(seen, list) or len(seen) > len(STEPS)
            or any(not isinstance(item, str) or item not in STEPS for item in seen)
            or len(set(seen)) != len(seen)):
        return False
    attempt = value["last_attempt"]
    if attempt is None:
        return True
    return bool(
        isinstance(attempt, dict)
        and set(attempt) == {"attempt_id", "assessment", "assisted", "rubric"}
        and isinstance(attempt["attempt_id"], str)
        and re.fullmatch(r"[a-f0-9]{32}", attempt["attempt_id"])
        and isinstance(attempt["assessment"], str)
        and attempt["assessment"] in {"self_report", "requested_help", "interrupted"}
        and type(attempt["assisted"]) is bool
        and attempt["rubric"] == (list(exercise.rubric) if attempt["assessment"] == "self_report" else [])
    )


def get_practice_progress_provider(exercise=EXERCISE):
    return SettingsProvider(owner="screen_selector.cv.practice", specs=(
        SettingSpec(key=PROGRESS_KEY, value_type=dict, default_factory=lambda: empty_progress(exercise),
                    validator=lambda value: valid_progress(value, exercise), scope=SettingsScope.LOCAL_STATE,
                    owner="screen_selector.cv.practice",
                    description="Versioned exercise history and motion preference; no document data."),
    ))


def attempt_history(attempt):
    if not attempt:
        return None
    return dict(attempt_id=attempt["attempt_id"], assessment=attempt["assessment"],
                assisted=attempt["assisted"], rubric=list(attempt.get("rubric", ())))


class PracticeProgressStore:
    def __init__(self, path: Path | None = None, *, exercise=EXERCISE, issue_reporter=None):
        self.exercise = exercise
        registry = SettingsRegistry()
        registry.register_provider(get_practice_progress_provider(exercise))
        path = path or Path(get_runtime_file("local_state", f"cv_practice_{exercise.method_id}.json"))
        self.service = SettingsService(registry, JsonSettingsStore(path),
                                       issue_reporter=issue_reporter)
        self.saved = self.service.get(PROGRESS_KEY)

    def restore(self, state):
        if state.exercise != self.exercise:
            raise ValueError("Progress belongs to another exercise")
        state.seen = set(self.saved["seen"])
        state.last_attempt = deepcopy(self.saved["last_attempt"])
        # Current satisfaction, receipts, source identity and independent mode
        # always come from this window's owners, never from historical progress.

    def save(self, state, *, reduced_motion):
        if state.exercise != self.exercise:
            raise ValueError("Progress belongs to another exercise")
        payload = dict(revision=self.exercise.revision, guide_id=self.exercise.guide_id, seen=sorted(state.seen),
                       last_attempt=attempt_history(state.last_attempt),
                       reduced_motion=bool(reduced_motion))
        if payload != self.saved:
            self.service.set(PROGRESS_KEY, payload)
            self.saved = deepcopy(payload)

    def reset(self, state, *, reduced_motion):
        state.seen.clear()
        state.last_attempt = None
        self.save(state, reduced_motion=reduced_motion)
