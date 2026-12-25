"""Every frame uses containment, spatial priority and the same hover target."""

import pytest
from PySide6.QtCore import QPointF, Qt
from types import SimpleNamespace

from screen_selector.selector.domain.dataset_relations import DATASET_BINDING_FORMAT
from screen_selector.selector.domain.features import FeatureGeometry, FeatureKind, FeaturePoint, ImagePrimitiveFeature
from screen_selector.selector.domain.geometry import GeometryKind, GeometryV1
from screen_selector.selector.domain.models import ScreenElement
from screen_selector.selector.domain.selection_subject import SelectionSubject
from screen_selector.selector.domain.models import EdgeType
from screen_selector.shared.enums import InteractionMode
from screen_selector.selector.ui.canvas.interaction.frames.picking import (choose_at_point, subjects_at_point, frames_at_point)
from screen_selector.selector.ui.canvas.interaction.frames.geometry import frame_contains_point
from test_selector_canvas_selection_area_multi_selection import (
    _add_element,
    _make_controller,
    _mouse_move,
    _mouse_press,
    _mouse_release,
    _mouse_drag_move,
)


def _mark_dataset(frame, dataset_id="buttons"):
    frame.properties["learning_dataset"] = {
        "format": DATASET_BINDING_FORMAT,
        "dataset_id": dataset_id,
        "task_ref": "classification.single_label.v1",
        "name": dataset_id,
    }
    return frame


@pytest.fixture
def scene(qtbot):
    canvas, view, frame, feature = _make_controller()
    qtbot.addWidget(view)
    # This geometry-only picking fixture deliberately has no source image.
    canvas.set_object_display_mode("all")
    canvas.set_dataset_object_display_mode("all")
    return canvas, view, frame, feature


@pytest.mark.parametrize("outer_created_first", [False, True])
@pytest.mark.parametrize("dataset", [False, True])
def test_inner_frame_wins_click_hover_tooltip_and_modified_selection(
    scene, outer_created_first, dataset
):
    canvas, view, inner, _feature = scene
    inner.name = "inner"
    outer = _add_element(canvas, "2", (0, 0, 50, 50))
    if dataset:
        _mark_dataset(inner, "inner")
        _mark_dataset(outer, "outer")
    if outer_created_first:
        canvas.elements_cache.pop(inner.id)
        canvas.elements_cache[inner.id] = inner
    canvas.update_view()
    point = QPointF(20, 20)
    assert choose_at_point(canvas, point, remember=False) == SelectionSubject.element(inner.id)
    canvas.handle_mouse_move(_mouse_move(20, 20))
    assert canvas.hover_element_id == inner.id
    assert "inner" in view._tooltip_presenter._authoring_tooltip_at(view, point)
    canvas.handle_mouse_press(_mouse_press(20, 20, Qt.KeyboardModifier.NoModifier))
    assert canvas.selection_subject == SelectionSubject.element(inner.id)
    canvas.handle_mouse_release(_mouse_release(20, 20))
    canvas.handle_mouse_press(_mouse_press(20, 20))
    assert canvas.selection_set == (SelectionSubject.element(inner.id),)
    canvas.handle_mouse_release(_mouse_release(20, 20))
    canvas.handle_mouse_press(_mouse_press(45, 45, Qt.KeyboardModifier.ShiftModifier))
    canvas.handle_mouse_release(_mouse_release(45, 45))
    assert set(canvas.selection_set) == {
        SelectionSubject.element(inner.id), SelectionSubject.element(outer.id)
    }


def test_ordinary_and_dataset_candidates_share_one_spatial_order(scene):
    canvas, _view, ordinary, _feature = scene
    small = _mark_dataset(_add_element(canvas, "2", (14, 14, 30, 30)))
    top_ordinary = _add_element(canvas, "3", (0, 0, 50, 50))
    big = _mark_dataset(_add_element(canvas, "4", (0, 0, 55, 55)))
    assert frames_at_point(canvas, "element", QPointF(20, 20)) == (
        small, ordinary, top_ordinary, big
    )
    canvas.set_element_visibility(small.id, False)
    canvas.set_element_visibility(big.id, False)
    assert choose_at_point(canvas, QPointF(20, 20)) == SelectionSubject.element(ordinary.id)


@pytest.mark.parametrize("shape", [GeometryKind.ELLIPSE, GeometryKind.POLYGON])
@pytest.mark.parametrize("dataset", [False, True])
def test_hit_uses_actual_shape_for_selection_and_relations(scene, shape, dataset):
    canvas, _view, frame, _feature = scene
    if dataset:
        _mark_dataset(frame)
    frame.geometry_v1 = (
        GeometryV1(shape, box=frame.geometry_v1.bounds)
        if shape == GeometryKind.ELLIPSE
        else GeometryV1(shape, points=((10, 10), (40, 10), (10, 40)))
    )
    inside, bbox_only, outside = QPointF(20, 20), QPointF(39, 39), QPointF(41, 25)
    assert choose_at_point(canvas, inside) == SelectionSubject.element(frame.id)
    for finder in (lambda point: choose_at_point(canvas, point), canvas.edge_controller.find_subject_at_point):
        assert finder(inside) == SelectionSubject.element(frame.id)
        assert finder(bbox_only) is None
        assert finder(outside) is None


def test_dataset_ties_cycle_but_hidden_and_foreign_frames_are_excluded(scene):
    canvas, view, first, _feature = scene
    _mark_dataset(first)
    second = _mark_dataset(_add_element(canvas, "2", (10, 10, 40, 40)))
    point = QPointF(20, 20)
    assert choose_at_point(canvas, point, cycle=True) == SelectionSubject.element(first.id)
    assert choose_at_point(canvas, point, cycle=True) == SelectionSubject.element(second.id)
    canvas.set_element_visibility(second.id, False)
    assert subjects_at_point(canvas, point) == (SelectionSubject.element(first.id),)
    canvas.select_region_outlines = True
    assert subjects_at_point(canvas, point) == ()
    assert subjects_at_point(canvas, QPointF(11, 25)) == (SelectionSubject.element(first.id),)
    # The default dataset scope cannot inspect samples without a matching source.
    canvas.set_dataset_object_display_mode("current_image")
    assert subjects_at_point(canvas, point) == ()


def test_plain_empty_click_does_not_select_a_nearby_dataset(scene):
    canvas, _view, frame, _feature = scene
    _mark_dataset(frame)
    canvas.handle_mouse_press(_mouse_press(41, 25, Qt.KeyboardModifier.NoModifier))
    canvas.handle_mouse_release(_mouse_release(41, 25))
    assert canvas.selection_subject != SelectionSubject.element(frame.id)
    assert canvas.selection_set == ()


def test_distant_rectangles_do_not_materialize_geometry_during_pick(scene, monkeypatch):
    from screen_selector.selector.ui.canvas.actions import object_display

    canvas, _view, near_element, _feature = scene
    distant_elements = [
        _add_element(canvas, str(index + 10), (200 + index * 25, 200, 218 + index * 25, 218))
        for index in range(100)
    ]
    distant_features = []
    for index in range(100):
        feature = ImagePrimitiveFeature(
            id=f"distant_feature_{index}",
            kind=FeatureKind.REGION,
            geometry=FeatureGeometry(
                type="rect" if index % 2 else "ellipse",
                bbox={"x": 200 + index * 25, "y": 250, "w": 18, "h": 18},
            ),
        )
        canvas.features_map[feature.id] = feature
        distant_features.append(feature)

    element_reads = []
    feature_reads = []
    element_geometry = ScreenElement.geometry_v1
    feature_geometry = FeatureGeometry.geometry_v1
    monkeypatch.setattr(
        ScreenElement, "geometry_v1",
        property(lambda item: (element_reads.append(item), element_geometry.fget(item))[1],
                 element_geometry.fset),
    )
    monkeypatch.setattr(
        FeatureGeometry, "geometry_v1",
        property(lambda item: (feature_reads.append(item), feature_geometry.fget(item))[1]),
    )
    source_checks = []
    original_source_check = object_display.matches_current_source

    def tracked_source_check(controller, item, *, related=None):
        source_checks.append(item)
        return original_source_check(controller, item, related=related)

    monkeypatch.setattr(object_display, "matches_current_source", tracked_source_check)

    assert subjects_at_point(canvas, QPointF(20, 20), objects_only=True) == (
        SelectionSubject.element(near_element.id),
    )
    assert all(
        not frame_contains_point(feature, QPointF(20, 20), stroke_width=4)
        for feature in distant_features
    )
    assert near_element in element_reads
    assert near_element in source_checks
    assert not any(item is distant for item in source_checks for distant in distant_elements)
    assert not any(item is feature for item in source_checks for feature in distant_features)
    assert not any(item is distant for item in element_reads for distant in distant_elements)
    assert not any(item is feature.geometry for item in feature_reads for feature in distant_features)


def test_box_rejection_keeps_boundary_markers_and_nonbox_geometry():
    box = ScreenElement(0, 0, 10, 10, id="boundary")
    assert frame_contains_point(box, QPointF(-5e-8, 5), stroke_width=4)
    point_box = ScreenElement(5, 5, 5, 5, id="degenerate")
    assert frame_contains_point(point_box, QPointF(5, 5), stroke_width=4)
    box.x2 = -1  # Let the existing geometry validator reject malformed bounds.
    with pytest.raises(ValueError, match="normalized"):
        frame_contains_point(box, QPointF(100, 100), stroke_width=4)
    invalid_feature = ImagePrimitiveFeature(
        id="invalid", kind=FeatureKind.REGION,
        geometry=FeatureGeometry(type="rect", bbox={"x": 0, "y": 0, "w": -1, "h": 10}),
    )
    with pytest.raises(ValueError, match="non-negative"):
        frame_contains_point(invalid_feature, QPointF(100, 100), stroke_width=4)

    marker = ImagePrimitiveFeature(
        id="marker", kind=FeatureKind.REGION,
        geometry=FeatureGeometry(type="rect", bbox={"x": 100, "y": 100, "w": 10, "h": 10}),
        point=FeaturePoint(5, 5),
    )
    assert frame_contains_point(marker, QPointF(5, 5), stroke_width=4)
    marker.point = None
    marker.target_point = FeaturePoint(5, 5)
    assert frame_contains_point(marker, QPointF(5, 5), stroke_width=4)

    path = ScreenElement(10, 10, 10, 30, id="path")
    path.geometry_v1 = GeometryV1(GeometryKind.POLYLINE, points=((10, 10), (10, 30)))
    assert frame_contains_point(path, QPointF(8, 20), stroke_width=4)
    polygon = ImagePrimitiveFeature(
        id="polygon", kind=FeatureKind.REGION,
        geometry=FeatureGeometry(
            type="polygon", bbox={"x": 500, "y": 500, "w": 10, "h": 10},
            points=[(0, 0), (20, 0), (0, 20)],
        ),
    )
    assert frame_contains_point(polygon, QPointF(2, 2), stroke_width=4)
    custom = SimpleNamespace(geometry_v1=GeometryV1.rect(point_box.geometry_v1.bounds))
    assert frame_contains_point(custom, QPointF(5, 5), stroke_width=4)


def test_feature_frames_and_elements_compete_by_geometry_and_hover_matches_click(scene):
    canvas, view, frame, feature = scene
    feature.geometry.bbox = {"x": 0, "y": 0, "w": 50, "h": 50}
    canvas.handle_mouse_move(_mouse_move(20, 20))
    assert canvas.hover_element_id == frame.id and canvas.hover_feature_id is None
    assert view.source_node_highlight_id == frame.id
    canvas.handle_mouse_press(_mouse_press(20, 20, Qt.KeyboardModifier.NoModifier))
    assert canvas.selection_subject == SelectionSubject.element(frame.id)
    canvas.handle_mouse_release(_mouse_release(20, 20))
    # Hover previews the next overlap-cycle click without advancing the cycle.
    for _ in range(3):
        canvas.handle_mouse_move(_mouse_move(20, 20))
        assert canvas.hover_feature_id == feature.id and canvas.hover_element_id is None
    canvas.handle_mouse_press(_mouse_press(20, 20, Qt.KeyboardModifier.NoModifier))
    assert canvas.selection_subject == SelectionSubject.feature(feature.id)
    canvas.handle_mouse_release(_mouse_release(20, 20))
    view.mouse_leave_signal.emit()
    assert canvas.hover_element_id is None and canvas.hover_feature_id is None


@pytest.mark.parametrize("kind", ["ordinary", "dataset", "feature"])
def test_relation_drag_highlights_and_commits_the_same_frame_as_select(scene, kind, monkeypatch):
    canvas, view, frame, feature = scene
    if kind == "dataset":
        _mark_dataset(frame)
    if kind == "feature":
        feature.geometry.bbox = {"x": 15, "y": 15, "w": 12, "h": 12}
        target = SelectionSubject.feature(feature.id)
    else:
        target = SelectionSubject.element(frame.id)
    _add_element(canvas, "2", (0, 0, 50, 50))
    source = _add_element(canvas, "3", (100, 0, 130, 30))
    canvas.handle_mouse_move(_mouse_move(20, 20))
    assert choose_at_point(canvas, QPointF(20, 20), remember=False) == target
    canvas.set_mode("relation")
    canvas.edge_controller.set_relation_type(EdgeType.ASSOCIATION)
    requested = []
    monkeypatch.setattr(canvas, "create_subject_relation", lambda start, end, **kw: requested.append((start, end)) or True)
    canvas.handle_mouse_press(_mouse_press(110, 10, Qt.KeyboardModifier.NoModifier))
    canvas.handle_mouse_move(_mouse_drag_move(20, 20))
    if kind == "feature":
        assert canvas.hover_feature_id == feature.id
        assert canvas.hover_element_id is None
    else:
        assert canvas.hover_element_id == frame.id
        assert view.source_node_highlight_id == frame.id
    canvas.handle_mouse_move(_mouse_drag_move(90, 90))
    assert canvas.hover_element_id is None and canvas.hover_feature_id is None
    canvas.handle_mouse_move(_mouse_drag_move(20, 20))
    canvas.handle_mouse_release(_mouse_release(20, 20))
    assert requested == [(SelectionSubject.element(source.id), target)]


def test_relation_and_selection_exclude_hidden_layers_and_outline_interiors(scene, monkeypatch):
    canvas, view, frame, feature = scene
    feature.geometry.bbox = {"x": 15, "y": 15, "w": 10, "h": 10}
    original = view.layer_visible
    monkeypatch.setattr(view, "layer_visible", lambda layer: layer != "features" and original(layer))
    assert canvas.edge_controller.find_subject_at_point(QPointF(20, 20)) == SelectionSubject.element(frame.id)
    canvas.select_region_outlines = True
    assert canvas.edge_controller.find_subject_at_point(QPointF(20, 20)) is None
    canvas.mode = InteractionMode.RELATION
    canvas.handle_mouse_move(_mouse_move(20, 20))
    assert canvas.hover_element_id is None and canvas.hover_feature_id is None


def test_shift_on_existing_member_is_idempotent_and_cannot_cycle_to_an_overlap(scene):
    canvas, _view, frame, _feature = scene
    _mark_dataset(frame)
    _add_element(canvas, "2", (0, 0, 50, 50))
    canvas.handle_mouse_press(_mouse_press(20, 20, Qt.KeyboardModifier.ShiftModifier))
    canvas.handle_mouse_release(_mouse_release(20, 20))
    expected = canvas.selection_set
    for _ in range(2):
        canvas.handle_mouse_press(_mouse_press(20, 20, Qt.KeyboardModifier.ShiftModifier))
        canvas.handle_mouse_release(_mouse_release(20, 20))
        assert canvas.selection_set == expected == (SelectionSubject.element(frame.id),)
        assert canvas.selection_subject != SelectionSubject.element("2")


def test_current_image_scope_checks_the_frame_before_geometry():
    """A cheap source predicate runs first; geometry only on the shown frame.

    On a project of 1988 objects on 222 frames the geometric preflight ran for
    every object five times per pointer move.
    """
    from screen_selector.selector.ui.canvas.adapters.visibility import _visible_items

    shown = {str(index): SimpleNamespace(id=str(index), frame="a") for index in range(3)}
    other = {str(index): SimpleNamespace(id=str(index), frame="b") for index in range(3, 50)}
    items = {**shown, **other}
    geometry_checks = []

    def on_current_image(item):
        return item.frame == "a"

    on_current_image.rejects_other_sources_cheaply = True
    controller = SimpleNamespace(_selector_pass_matcher=lambda related: on_current_image)

    def preflight(item):
        geometry_checks.append(item.id)
        return item.id != "1"

    visible = _visible_items(controller, items, set(), frozenset(), preflight)

    assert sorted(visible) == ["0", "2"]
    assert sorted(geometry_checks) == ["0", "1", "2"]


def test_general_source_check_stays_behind_the_geometric_preflight():
    from screen_selector.selector.ui.canvas.adapters.visibility import _visible_items

    items = {str(index): SimpleNamespace(id=str(index)) for index in range(10)}
    source_checks = []

    def general(item):
        source_checks.append(item.id)
        return True

    controller = SimpleNamespace(_selector_pass_matcher=lambda related: general)
    visible = _visible_items(controller, items, set(), frozenset(), lambda item: item.id == "4")

    assert list(visible) == ["4"]
    assert source_checks == ["4"]


def test_one_pointer_event_shares_its_hit_tests(scene, monkeypatch):
    from screen_selector.selector.ui.canvas.interaction.frames import picking

    canvas, _view, near_element, _feature = scene
    passes = []
    original = canvas.visible_frame_maps

    def counted(*args, **kwargs):
        passes.append(True)
        return original(*args, **kwargs)

    monkeypatch.setattr(canvas, "visible_frame_maps", counted)
    point = QPointF(20, 20)
    with picking.pointer_hit_scope(canvas):
        first = subjects_at_point(canvas, point, objects_only=True)
        for _ in range(4):
            assert subjects_at_point(canvas, point, objects_only=True) == first
        assert len(passes) == 1
        # A rebuilt projection may have moved or hidden frames.
        canvas._render_revision = int(getattr(canvas, "_render_revision", 0)) + 1
        assert subjects_at_point(canvas, point, objects_only=True) == first
        assert len(passes) == 2
    assert first == (SelectionSubject.element(near_element.id),)
    # Outside an event nothing is remembered.
    subjects_at_point(canvas, point, objects_only=True)
    subjects_at_point(canvas, point, objects_only=True)
    assert len(passes) == 4
    assert canvas._pointer_hit_memo is None
