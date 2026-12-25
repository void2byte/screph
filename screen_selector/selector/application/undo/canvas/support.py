"""Canvas history: support."""

from __future__ import annotations

from copy import deepcopy

from ..snapshot_values import snapshot_values_equal
from ..canvas_preflight import CanvasPreflightState


def _values_equal(left, right) -> bool:
    return snapshot_values_equal(left, right)


def _preparation_canvas(command) -> CanvasPreflightState:
    return command.preparation_context.resource(
        ("canvas", id(command._controller)),
        lambda: CanvasPreflightState(command._controller),
    )


def _source_remap_snapshots(command, remap_subject, subject_extractors) -> dict:
    """Copy only explicitly named typed snapshots, then visit authored subjects."""
    replacements = {}
    for attribute, subjects in subject_extractors.items():
        detached = deepcopy(getattr(command, attribute))
        changed = False
        for subject in subjects(detached):
            if subject is not None:
                changed = bool(remap_subject(subject)) or changed
        if changed:
            replacements[attribute] = detached
    return replacements
