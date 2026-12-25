"""An object of a Capture frame stays on that frame after Save re-points it.

Save writes the saved file's SHA into the objects of the displayed frame.
Capture later shows the same frame under its own image identity, so the SHA
alone no longer matches; the frame reference still does.
"""
from __future__ import annotations

from types import SimpleNamespace

import pytest
from PySide6.QtGui import QPixmap

from ai_agent.contracts import ActionRequest, ActionStatus
from screen_selector.selector.application.authoring.availability import (
    FrameEditBlock,
    FrameEditPolicy,
    canvas_source_affinity,
    source_affinity,
)
from screen_selector.selector.domain.image_source import CanvasImageSource
from screen_selector.selector.domain.models import ScreenElement
from screen_selector.selector.domain.selection_subject import SelectionSubject
from screen_selector.selector.ui.canvas.actions import object_display
from tests.test_ai_agent_canvas_relations import _revision, relations  # noqa: F401
from tests.test_canvas_paint_reuse import _source_controller

FRAME = "asset@rev:437"
SAVED_FILE_SHA = "5" * 64
CAPTURE_SHA = "d" * 64


def _element(*, revision=SAVED_FILE_SHA, frame=FRAME):
    element = ScreenElement(0, 0, 5, 5, id="1")
    if revision:
        element.properties["geometry_source_revision"] = revision
    if frame:
        element.properties["geometry_source_frame_ref"] = frame
    return element


@pytest.mark.parametrize("revision, frame, shown_frame, expected", [
    (CAPTURE_SHA, "", "", "current"),                 # the ordinary image identity
    ("sha256:" + CAPTURE_SHA, "", FRAME, "current"),
    (SAVED_FILE_SHA, FRAME, FRAME, "current"),        # re-pointed by Save, same frame
    ("", FRAME, FRAME, "current"),
    (SAVED_FILE_SHA, FRAME, "asset@rev:438", "other"),
    (SAVED_FILE_SHA, FRAME, "", "other"),             # not a Capture frame: SHA only
    (SAVED_FILE_SHA, "", FRAME, "other"),
    ("", "", FRAME, "unknown"),
])
def test_affinity_accepts_the_same_image_or_the_same_capture_frame(revision, frame, shown_frame, expected):
    assert source_affinity(_element(revision=revision, frame=frame), CAPTURE_SHA, shown_frame) == expected


def test_canvas_affinity_reads_the_frame_the_canvas_shows():
    canvas = SimpleNamespace(geometry_source_revision_token=lambda: CAPTURE_SHA,
                             image_source=SimpleNamespace(frame_ref=FRAME))
    assert canvas_source_affinity(canvas, _element()) == "current"
    canvas.image_source = SimpleNamespace(frame_ref="asset@rev:438")
    assert canvas_source_affinity(canvas, _element()) == "other"
    canvas.image_source = None
    assert canvas_source_affinity(canvas, _element()) == "other"


def test_edit_policy_admits_an_object_of_the_shown_frame():
    subject = SelectionSubject.element("1")
    element = _element()

    def check(frame_ref):
        policy = FrameEditPolicy(source_token=CAPTURE_SHA, source_required=True, locked_layers=frozenset(),
                                 is_locked=lambda _subject: False, feature_editable=True, frame_ref=frame_ref)
        return policy.check((subject,), lambda _subject: element, geometry=False)

    assert check(FRAME) is None
    assert check("asset@rev:438") is FrameEditBlock.SOURCE
    assert check("") is FrameEditBlock.SOURCE


def test_relation_is_created_between_objects_of_the_shown_frame_after_save(relations):  # noqa: F811
    canvas, _history, _elements, adapter, specs, _feature = relations
    canvas.image_source = CanvasImageSource.from_pixmap(QPixmap(100, 100), frame_ref=FRAME)
    for identity in ("1", "3"):
        canvas.elements_cache[identity].properties.update(
            geometry_source_revision=SAVED_FILE_SHA, geometry_source_frame_ref=FRAME)

    def preview():
        request = ActionRequest("canvas.create_relation", {
            "expected_revision": _revision(relations), "source": {"kind": "element", "id": "1"},
            "target": {"kind": "element", "id": "3"}, "relation_type": "hierarchy"})
        return adapter.preview(request, specs[request.kind])

    assert preview().status == ActionStatus.PREVIEW
    canvas.elements_cache["3"].properties["geometry_source_frame_ref"] = "asset@rev:438"
    assert preview().error_code.endswith("geometry_source_stale")


def test_current_image_display_keeps_objects_of_the_shown_frame():
    items = [_element(), _element(frame="asset@rev:438"), _element(revision=CAPTURE_SHA, frame="")]
    controller = _source_controller(CAPTURE_SHA, [])
    controller.image_source = SimpleNamespace(frame_ref=FRAME)

    general = [object_display.matches_current_source(controller, item) for item in items]
    matches = object_display.pass_source_matcher(controller, object_display.pass_related_subjects(controller))

    assert general == [True, False, True]
    assert [matches(item) for item in items] == general
