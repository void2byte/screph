"""Crowded frames reuse derived paint data without changing what is drawn."""

from types import SimpleNamespace

import numpy as np
from PySide6.QtCore import QPointF, QRectF
from PySide6.QtGui import QColor, QImage, QPainter
from PySide6.QtWidgets import QApplication

from screen_selector.selector.domain.canvas_object_display import CanvasObjectDisplayMode
from screen_selector.selector.domain.models import ScreenElement
from screen_selector.selector.ui.canvas.actions import object_display
from screen_selector.selector.ui.canvas.rendering.element_renderer_view import (
    ElementRendererView,
)
from screen_selector.selector.ui.canvas.rendering.frame_fill import frame_reveal_path

_APP = QApplication.instance() or QApplication([])


def _frames():
    frames = [
        ScreenElement(10, 10, 60, 50, id="rect"),
        ScreenElement(80, 10, 130, 50, id="ellipse"),
        ScreenElement(150, 10, 200, 60, id="polygon"),
        ScreenElement(300, 200, 380, 260, id="far"),
    ]
    frames[1].geometry_type = "ellipse"
    frames[2].geometry_type = "polygon"
    frames[2].geometry_data = [(150, 10), (200, 20), (190, 60), (155, 50)]
    for frame in frames:
        frame.name = "Frame " + frame.id
    return {frame.id: frame for frame in frames}


def _count_geometry_reads(monkeypatch):
    reads = []
    original = ScreenElement.geometry_v1
    monkeypatch.setattr(
        ScreenElement, "geometry_v1",
        property(lambda item: (reads.append(item.id), original.fget(item))[1], original.fset),
    )
    return reads


def _paint(renderer, frames, *, scale=1.0, clip=None, exposed=None, reveal=None):
    image = QImage(420, 300, QImage.Format.Format_ARGB32_Premultiplied)
    image.fill(QColor(30, 40, 60))
    painter = QPainter(image)
    try:
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        if clip is not None:
            painter.setClipRect(clip)
        painter.scale(scale, scale)
        renderer.draw_elements(
            painter, frames, "rect", set(), scale_factor=scale,
            reveal_path=reveal, exposed_rect=exposed,
        )
    finally:
        painter.end()
    return np.frombuffer(image.constBits(), dtype=np.uint8).copy()


def test_outline_is_validated_once_and_follows_geometry_edits(monkeypatch):
    frames = _frames()
    renderer = ElementRendererView()
    reference = _paint(ElementRendererView(), frames)
    reads = _count_geometry_reads(monkeypatch)

    first = _paint(renderer, frames)
    assert sorted(set(reads)) == sorted(frames)
    reads.clear()
    assert np.array_equal(_paint(renderer, frames), first)
    assert np.array_equal(first, reference)
    assert reads == []

    frames["rect"].x2 = 70
    frames["polygon"].geometry_data = [(150, 10), (200, 20), (195, 58), (155, 50)]
    edited = _paint(renderer, frames)
    assert sorted(set(reads)) == ["polygon", "rect"]
    assert np.array_equal(edited, _paint(ElementRendererView(), frames))
    assert not np.array_equal(edited, first)

    del frames["far"]
    _paint(renderer, frames)
    assert "far" not in renderer._shape_paths


def test_exposed_rect_skips_only_frames_that_cannot_reach_it():
    frames = _frames()

    class Recording(ElementRendererView):
        def __init__(self):
            super().__init__()
            self.drawn = []

        def _draw_element_shape(self, painter, element, rect, gtype):
            self.drawn.append(element.id)
            super()._draw_element_shape(painter, element, rect, gtype)

    for scale in (0.5, 1.0, 3.0):
        # Device clip of a repainted strip and the same strip in image units.
        clip = QRectF(0, 0, 420, 70)
        exposed = QRectF(0, 0, 420 / scale, 70 / scale)
        culled, plain = Recording(), Recording()
        with_culling = _paint(culled, frames, scale=scale, clip=clip, exposed=exposed)
        without = _paint(plain, frames, scale=scale, clip=clip)
        assert np.array_equal(with_culling, without), scale
        assert set(plain.drawn) == set(frames)
        assert "rect" in culled.drawn
        if scale >= 1.0:
            assert "far" not in culled.drawn

    # A frame left of the strip still paints the label that reaches into it.
    frames["rect"].name = "A long frame caption that leaves its narrow frame"
    clip = QRectF(70, 0, 200, 30)
    recording = Recording()
    assert np.array_equal(
        _paint(recording, frames, clip=clip, exposed=clip),
        _paint(Recording(), frames, clip=clip),
    )
    assert "rect" in recording.drawn


def test_hover_reveal_builds_geometry_only_under_the_pointer(monkeypatch):
    frames = _frames()
    outer = ScreenElement(0, 0, 140, 70, id="outer")
    frames[outer.id] = outer
    expected = frame_reveal_path(frames, {}, QPointF(100, 30))
    reads = _count_geometry_reads(monkeypatch)

    revealed = frame_reveal_path(frames, {}, QPointF(100, 30))

    assert sorted(reads) == ["ellipse", "outer"]
    assert revealed == expected
    assert revealed.contains(QPointF(100, 30)) and revealed.contains(QPointF(5, 5))
    # The corner of the ellipse box is outside the ellipse itself.
    reads.clear()
    corner = frame_reveal_path({"ellipse": frames["ellipse"]}, {}, QPointF(81, 11))
    assert reads == ["ellipse"] and corner.isEmpty()
    assert frame_reveal_path(frames, {}, None).isEmpty()

    renderer = ElementRendererView()
    assert np.array_equal(
        _paint(renderer, frames, reveal=revealed),
        _paint(ElementRendererView(), frames, reveal=revealed),
    )


def _source_controller(token, calls):
    def source_token():
        calls.append(1)
        return token

    return SimpleNamespace(
        object_display_mode=CanvasObjectDisplayMode.CURRENT_IMAGE,
        dataset_object_display_mode=CanvasObjectDisplayMode.CURRENT_IMAGE,
        image_source=object(),
        geometry_source_revision_token=source_token,
        elements_cache={},
        features_cache={},
        edges_map={},
        selected_image_ranges_by_source={},
    )


def test_visibility_pass_resolves_the_source_once_with_the_same_verdicts():
    items = []
    for index, revision in enumerate(
        ["sha256:abc", "abc", "SHA256:abc", " abc ", "other", "", None, "sha256:other"]
    ):
        item = ScreenElement(0, 0, 5, 5, id=str(index))
        if revision is not None:
            item.properties["geometry_source_revision"] = revision
        items.append(item)
    calls = []
    controller = _source_controller("sha256:abc", calls)

    separate = [object_display.matches_current_source(controller, item) for item in items]
    assert separate == [True, True, True, True, False, False, False, False]
    assert len(calls) == len(items)  # a single query resolves the source itself

    calls.clear()
    related = object_display.pass_related_subjects(controller)
    assert calls == []  # resolved only when an object needs the comparison
    in_pass = [
        object_display.matches_current_source(controller, item, related=related)
        for item in items
    ]
    assert in_pass == separate
    assert len(calls) == 1

    controller.image_source = None
    related = object_display.pass_related_subjects(controller)
    assert not any(
        object_display.matches_current_source(controller, item, related=related)
        for item in items
    )
    controller.image_source = object()
    controller.object_display_mode = CanvasObjectDisplayMode.ALL
    controller.dataset_object_display_mode = CanvasObjectDisplayMode.ALL
    assert all(object_display.matches_current_source(controller, item) for item in items)


def _pass_items():
    items = []
    for index, revision in enumerate(
        ["sha256:abc", "abc", "SHA256:abc", " abc ", "other", "", None, "sha256:other", "   "]
    ):
        item = ScreenElement(0, 0, 5, 5, id=str(index))
        if revision is not None:
            item.properties["geometry_source_revision"] = revision
        items.append(item)
    items[1].properties["geometry_source_frame_ref"] = "asset@1:4"
    items[4].properties["geometry_source_frame_ref"] = "asset@1:9"
    return items


def test_pass_predicate_reads_pass_conditions_once_and_keeps_every_verdict():
    """The per-pass predicate is the per-object check with its invariants hoisted."""
    from screen_selector.selector.ui.canvas.interaction.visibility import ObjectFilter

    items = _pass_items()
    extras = (
        {},
        {"object_filter": ObjectFilter(role="container")},
        {"frame_action_state": SimpleNamespace(isolated={("element", "0"), ("element", "4")})},
        {"image_source": None},
    )
    for object_mode in CanvasObjectDisplayMode:
        for dataset_mode in CanvasObjectDisplayMode:
            for extra in extras:
                calls = []
                controller = _source_controller("sha256:abc", calls)
                controller.object_display_mode = object_mode
                controller.dataset_object_display_mode = dataset_mode
                controller.selected_image_ranges_by_source = {"asset@1": ((3, 5),)}
                controller.main_window_logic = SimpleNamespace(deferred_cv_binding=None)
                for name, value in extra.items():
                    setattr(controller, name, value)
                expected = [object_display.matches_current_source(controller, item) for item in items]

                calls.clear()
                related = object_display.pass_related_subjects(controller)
                matches = object_display.pass_source_matcher(controller, related)
                assert [matches(item) for item in items] == expected, (object_mode, dataset_mode, extra)
                assert len(calls) <= 1  # the source is resolved at most once for the pass


def test_visible_maps_use_the_pass_predicate_of_the_owner_and_fall_back_without_one():
    from screen_selector.selector.ui.canvas.adapters import visibility

    items = {item.id: item for item in _pass_items()}
    controller = _source_controller("abc", [])
    controller._selector_object_matches_current_source = (
        lambda item, related=None: object_display.matches_current_source(controller, item, related=related)
    )
    related = object_display.pass_related_subjects(controller)
    per_object = visibility._visible_items(controller, items, {"1"}, related)
    assert sorted(per_object) == ["0", "2", "3"]

    built = []
    controller._selector_pass_matcher = lambda passed: (
        built.append(passed), object_display.pass_source_matcher(controller, passed))[1]
    related = object_display.pass_related_subjects(controller)
    assert visibility._visible_items(controller, items, {"1"}, related) == per_object
    assert built == [related]  # one predicate for the whole pass
    assert visibility._visible_items(
        controller, items, set(), related, candidate_filter=lambda item: item.id != "0",
    ).keys() == {"1", "2", "3"}
