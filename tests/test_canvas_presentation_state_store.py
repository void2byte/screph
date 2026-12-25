from __future__ import annotations

import pytest

from screen_selector.selector.application.canvas.presentations.state_store import (CanvasPresentationStateStore)
from screen_selector.selector.domain.canvas_presentation import (
    CanvasPresentationKind,
    CanvasPresentationSpec,
)


def _spec(presentation_id: str, label: str = "Presentation"):
    return CanvasPresentationSpec(
        presentation_id,
        CanvasPresentationKind.RASTER_ARTIFACT,
        label,
    )


def test_descriptor_and_assignment_views_cannot_mutate_store() -> None:
    store = CanvasPresentationStateStore()
    spec = _spec("one")
    store.register(spec)
    store.assign("primary", "one")

    with pytest.raises(TypeError):
        store.spec_mapping()["two"] = _spec("two")
    with pytest.raises(TypeError):
        store.assignments()["primary"] = "missing"

    assert store.specs() == (spec,)
    assert store.assignment("primary") == "one"


def test_store_validates_membership_and_preserves_assignment_identity() -> None:
    store = CanvasPresentationStateStore()
    original = _spec("one", "Original")
    updated = _spec("one", "Updated")

    store.register(original)
    store.assign("view_b", "one")
    store.update(updated)

    assert store.require_spec("one") == updated
    assert store.assigned_panes("one") == ("view_b",)
    assert store.remove("one") == updated
    assert store.assignment("view_b") == "one"
    assert store.remove_assignment("view_b") == "one"

    with pytest.raises(KeyError):
        store.assign("primary", "missing")
