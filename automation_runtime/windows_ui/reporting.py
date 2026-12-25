"""Assess whether recorded UI evidence can form a scoped search candidate."""
from __future__ import annotations

from dataclasses import dataclass

from .contracts import (
    MAX_SELECTOR_UTF16_CODE_UNITS,
    UiLocator,
    UiSelector,
    _utf16_code_unit_length,
)


@dataclass(frozen=True)
class StepAssessment:
    step_id: str
    action_type: str
    source_event_ids: tuple[str, ...]
    issues: tuple[str, ...]
    locator: UiLocator | None = None

    @property
    def can_check(self) -> bool:
        return self.locator is not None

    def to_dict(self) -> dict:
        return {"step_id": self.step_id, "action_type": self.action_type,
                "source_event_ids": list(self.source_event_ids), "issues": list(self.issues),
                "locator": self.locator.to_dict() if self.locator else None,
                "status": "candidate" if self.can_check else "needs_review"}


def _selector(node: dict) -> UiSelector:
    return UiSelector.from_dict({key: node[key] for key in
                                ("control_type", "automation_id", "name", "class_name") if key in node})


def _assess(step: dict) -> StepAssessment:
    event = step.get("event", {})
    evidence = event.get("uia")
    ids = tuple(step.get("source_event_ids", ()))
    base = (str(step.get("step_id", "")), str(event.get("type", "")), ids)

    def issue(code):
        return StepAssessment(*base, (code,))

    if not isinstance(evidence, dict):
        return issue("observation_missing")
    status = evidence.get("status")
    if status != "ok":
        return issue({"pending": "observation_pending", "protected": "protected_target"}.get(
            status, "observation_unavailable"))
    if evidence.get("source_event_id") not in ids:
        return issue("invalid_observation")
    if evidence.get("ancestor_path_complete") is not True:
        return issue("incomplete_ancestry")
    target, ancestors = evidence.get("target"), evidence.get("ancestors")
    if not isinstance(target, dict) or not isinstance(ancestors, list) or len(ancestors) > 8:
        return issue("invalid_observation")
    nodes = [target, *ancestors]
    if not all(isinstance(node, dict) for node in nodes):
        return issue("invalid_observation")
    if any(node.get("labels_truncated") is True for node in nodes):
        return issue("truncated_selector")
    if any(node.get("is_password") is True for node in nodes):
        return issue("protected_target")
    if not nodes or nodes[-1].get("control_type") != "ControlType.Window":
        return issue("missing_window")
    values = [node.get(key, "") for node in nodes
              for key in ("name", "automation_id", "class_name")]
    if any(isinstance(value, str) and "redacted]" in value.lower() for value in values):
        return issue("masked_selector")
    try:
        if any(
            isinstance(value, str)
            and _utf16_code_unit_length(value) > MAX_SELECTOR_UTF16_CODE_UNITS
            for value in values
        ):
            return issue("truncated_selector")
    except ValueError:
        return issue("invalid_observation")
    try:
        window_selector, target_selector = _selector(nodes[-1]), _selector(target)
        if not (window_selector.has_identity or window_selector.class_name.strip()):
            return issue("weak_window")
        if not target_selector.has_identity:
            return issue("weak_target")
        locator = UiLocator(window_selector, target_selector,
                            tuple(_selector(node) for node in ancestors[:-1]))
    except (TypeError, ValueError):
        return issue("invalid_observation")
    return StepAssessment(*base, (), locator)


def analyze_recording(context: dict) -> tuple[StepAssessment, ...]:
    steps = context.get("steps")
    if not isinstance(steps, list) or not all(isinstance(step, dict) for step in steps):
        raise ValueError("Recording steps are required")
    return tuple(_assess(step) for step in steps)
