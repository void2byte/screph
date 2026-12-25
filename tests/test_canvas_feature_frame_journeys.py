"""Feature frames use real Canvas input, shared geometry and project history.

Replaces tests of the removed feature-only selection/drag/resize algorithms.
"""

from copy import deepcopy

import pytest
from PySide6.QtCore import QPointF, Qt
from PySide6.QtGui import QColor, QImage

from screen_selector.selector.domain.features import (
    FeatureGeometry,
    FeatureKind,
    FeaturePoint,
    ImagePrimitiveFeature,
)
from screen_selector.selector.domain.feature_sampling import color_payload
from screen_selector.selector.domain.image_source import CanvasImageSource
from screen_selector.selector.domain.selection_subject import SelectionSubject
from screen_selector.shared.enums import InteractionMode
from screen_selector.selector.ui.authoring.frames.geometry import nudge
from screen_selector.selector.ui.canvas.interaction.frames.picking import (
    choose_at_point,
)
from screen_selector.selector.ui.canvas.interaction.gesture_hints import cursor_hint
from test_canvas_authoring_behavior_contract import scene, source_scene, _send
from test_selector_canvas_selection_area_multi_selection import (
    _mouse_press,
    _mouse_move,
    _mouse_drag_move,
    _mouse_release,
)


def install(canvas, frame, features, *, image=None):
    if image is None:
        image = QImage(160, 120, QImage.Format.Format_RGB32)
        image.fill(QColor(20, 40, 60))
    canvas.set_image_source(CanvasImageSource.from_qimage(image))
    canvas.hidden_element_ids.add(frame.id)
    canvas.features_map.clear()
    for feature in features:
        token = canvas.geometry_source_revision_token()
        feature.properties["geometry_source_revision"] = token
        if feature.geometry is not None:
            feature.geometry.source_revision = token
        canvas.features_map[feature.id] = feature
    canvas.features_changed_signal.emit()


@pytest.mark.parametrize("prior", ("none", "selected", "hover", "reversed"))
def test_feature_overlap_priority_is_spatial_even_after_other_selection(scene, prior):
    canvas, view, frame, _, _history = scene
    region = ImagePrimitiveFeature(
        id="region",
        kind=FeatureKind.REGION,
        geometry=FeatureGeometry(type="rect", bbox={"x": 0, "y": 0, "w": 20, "h": 20}),
    )
    pixel = ImagePrimitiveFeature(
        id="pixel", kind=FeatureKind.PIXEL, point=FeaturePoint(10, 10)
    )
    install(canvas, frame, (pixel, region) if prior == "reversed" else (region, pixel))
    if prior == "selected":
        canvas.set_selection_subject(SelectionSubject.feature(region.id))
    elif prior == "hover":
        canvas.hover_feature_id = region.id
    _send(view, _mouse_move(10, 10))
    assert canvas.hover_feature_id == pixel.id
    _send(
        view,
        _mouse_press(10, 10, Qt.KeyboardModifier.NoModifier),
        _mouse_release(10, 10),
    )
    assert canvas.selection_subject == SelectionSubject.feature(pixel.id)
    assert choose_at_point(canvas, QPointF(90, 90), objects_only=True) is None


def test_hidden_feature_is_excluded_and_visible_overlaps_cycle(scene):
    canvas, view, frame, _, _history = scene
    features = [
        ImagePrimitiveFeature(
            id=key,
            kind=FeatureKind.REGION,
            geometry=FeatureGeometry(
                type="rect", bbox={"x": 0, "y": 0, "w": size, "h": size}
            ),
        )
        for key, size in (("small", 20), ("large", 30))
    ]
    install(canvas, frame, features)
    for key in ("small", "large", "small"):
        _send(
            view,
            _mouse_press(10, 10, Qt.KeyboardModifier.NoModifier),
            _mouse_release(10, 10),
        )
        assert canvas.selected_feature_id == key
    canvas.hidden_feature_ids.add("small")
    _send(
        view,
        _mouse_move(10, 10),
        _mouse_press(10, 10, Qt.KeyboardModifier.NoModifier),
        _mouse_release(10, 10),
    )
    assert canvas.selected_feature_id == "large"


@pytest.mark.parametrize("mode", (InteractionMode.MOVE, InteractionMode.SELECT))
def test_feature_translation_keeps_target_and_refreshes_materials_once(scene, mode):
    canvas, view, frame, _, history = scene
    feature = ImagePrimitiveFeature(
        id="pattern",
        kind=FeatureKind.PATTERN,
        geometry=FeatureGeometry(
            type="rect", bbox={"x": 10, "y": 12, "w": 20, "h": 10}
        ),
        target_point=FeaturePoint(15, 17),
        target_offset={"dx": 5, "dy": 5},
        asset_meta={
            "crop": {"ref": "features/pattern/source_crop.png", "stale": False}
        },
    )
    install(canvas, frame, (feature,))
    canvas.mode = mode
    _send(
        view,
        _mouse_press(12, 14, Qt.KeyboardModifier.NoModifier),
        _mouse_drag_move(27, 30),
        _mouse_release(27, 30),
    )
    assert feature.geometry.bbox == {"x": 25, "y": 28, "w": 20, "h": 10}
    assert feature.target_point.as_tuple() == (30, 33)
    assert feature.target_offset == {"dx": 5, "dy": 5}
    assert feature.asset_meta["crop"]["stale"]
    assert history.stack.count() == 1
    assert history.undo().ok
    assert feature.geometry.x == 10
    assert feature.asset_meta["crop"]["stale"] is False
    assert history.redo().ok


def test_pixel_translation_samples_raw_color_and_is_advertised_as_moveable(scene):
    canvas, view, frame, _, history = scene
    image = QImage(160, 120, QImage.Format.Format_RGBA8888)
    image.fill(QColor(20, 40, 60))
    original_color = QColor(80, 120, 40)
    moved_color = QColor(17, 91, 203, 127)
    image.setPixelColor(10, 10, original_color)
    image.setPixelColor(25, 30, moved_color)
    feature = ImagePrimitiveFeature(
        id="pixel", kind=FeatureKind.PIXEL, point=FeaturePoint(10, 10),
        color=color_payload(original_color),
    )
    install(canvas, frame, (feature,), image=image)
    canvas.set_mode("universal")
    _send(view, _mouse_move(10, 10))
    assert cursor_hint(canvas).action == "move"
    assert view.cursor().shape() == Qt.CursorShape.OpenHandCursor

    _send(
        view,
        _mouse_press(10, 10, Qt.KeyboardModifier.NoModifier),
        _mouse_drag_move(25, 30),
        _mouse_release(25, 30),
    )
    assert feature.point.as_tuple() == (25, 30)
    assert feature.color == color_payload(moved_color)
    assert history.stack.count() == 1 and history.undo().ok
    assert feature.point.as_tuple() == (10, 10)
    assert feature.color == color_payload(original_color)
    assert history.redo().ok and feature.color == color_payload(moved_color)


def test_shared_resize_refreshes_grid_and_preserves_its_configuration(scene):
    canvas, view, frame, _, history = scene
    feature = ImagePrimitiveFeature(
        id="grid",
        kind=FeatureKind.REGION_GRID,
        geometry=FeatureGeometry(
            type="rect", bbox={"x": 10, "y": 12, "w": 20, "h": 10}
        ),
        grid={"rows": 2, "cols": 4, "cells": []},
        asset_meta={"preview": {"ref": "features/grid/preview.png", "stale": False}},
    )
    install(canvas, frame, (feature,))
    canvas.mode = InteractionMode.RESIZE
    _send(
        view,
        _mouse_press(30, 22, Qt.KeyboardModifier.NoModifier),
        _mouse_drag_move(36, 30),
        _mouse_release(36, 30),
    )
    assert feature.geometry.bbox == {"x": 10, "y": 12, "w": 26, "h": 18}
    assert (
        feature.grid["rows"] == 2
        and feature.grid["cols"] == 4
        and feature.grid["cells"]
    )
    assert feature.asset_meta["preview"]["stale"]
    assert history.undo().ok
    assert feature.grid == {"rows": 2, "cols": 4, "cells": []}


def test_shared_polygon_vertex_resize_is_one_reversible_edit(scene):
    canvas, view, frame, _, history = scene
    feature = ImagePrimitiveFeature(
        id="poly",
        kind=FeatureKind.REGION,
        geometry=FeatureGeometry(
            type="polygon",
            bbox={"x": 10, "y": 10, "w": 20, "h": 20},
            points=[(10.0, 10.0), (30.0, 10.0), (20.0, 30.0)],
        ),
    )
    install(canvas, frame, (feature,))
    original = deepcopy(feature.geometry)
    canvas.mode = InteractionMode.RESIZE
    _send(
        view,
        _mouse_press(30, 10, Qt.KeyboardModifier.NoModifier),
        _mouse_drag_move(40, 12),
        _mouse_release(40, 12),
    )
    assert feature.geometry.points[1] == (40.0, 12.0)
    assert feature.geometry.bbox == {"x": 10, "y": 10, "w": 30, "h": 20}
    assert history.stack.count() == 1 and history.undo().ok
    assert feature.geometry == original


def test_mixed_geometry_sampling_failure_restores_both_subjects_and_history(
    scene, monkeypatch
):
    canvas, _view, frame, feature, history = scene
    before = (frame.geometry_v1, deepcopy(feature.geometry))

    def fail(_feature):
        raise RuntimeError("sampling failed")

    monkeypatch.setattr(
        canvas.feature_controller.sampling, "_refresh_feature_sampling", fail
    )
    with pytest.raises(RuntimeError, match="sampling failed"):
        nudge(
            canvas,
            (SelectionSubject.element(frame.id), SelectionSubject.feature(feature.id)),
            3,
            2,
        )
    assert (frame.geometry_v1, feature.geometry) == before
    assert history.stack.count() == 0


def test_nested_bulk_rollback_preserves_outer_edit_and_publishes_once(scene):
    canvas, _view, frame, _, history = scene
    changed = []
    canvas.elements_changed_signal.connect(
        lambda: changed.append(canvas.elements_map[frame.id].name)
    )
    with canvas.canonical_markup_apply_transaction(label="Outer edit"):
        canvas.elements_map[frame.id].name = "outer"
        with pytest.raises(RuntimeError, match="inner"):
            with canvas.canonical_markup_apply_transaction(label="Inner edit"):
                canvas.elements_map[frame.id].name = "inner"
                raise RuntimeError("inner")
        assert canvas.elements_map[frame.id].name == "outer"
        assert changed == []
    assert changed == ["outer"]
    assert history.stack.count() == 1 and history.undo().ok
    assert canvas.elements_map[frame.id].name != "outer"
