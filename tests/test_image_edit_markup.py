"""Markup follows an edited frame: exact mapping, border decisions and dialog."""

import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PySide6.QtCore import Qt
from PySide6.QtGui import QColor, QImage
from PySide6.QtWidgets import QWidget

from screen_selector.selector.application.canvas.source_identity import source_properties
from screen_selector.selector.application.image_edit_markup_transfer import (
    TRANSFER_PROPERTY,
    apply_markup_transfer,
    plan_markup_transfer,
)
from screen_selector.selector.domain.geometry import GeometryKind, GeometryV1
from screen_selector.selector.domain.image_edit import (
    Crop,
    EditRect,
    Flip,
    Grayscale,
    ImageEditRecipe,
    Pad,
    Resize,
    Rotate,
)
from screen_selector.selector.domain.image_edit_markup import (
    MarkupTransferDecision,
    Placement,
    Resolution,
    classify,
    clip_geometry,
    fit_geometry,
    map_geometry,
    result_size,
)
from visual_authoring.geometry import GeometryBounds

CROP = ImageEditRecipe((Crop(EditRect(60, 40, 340, 240)),))
SIZE = (640, 360)


def rect(x1, y1, x2, y2):
    return GeometryV1.rect(GeometryBounds(x1, y1, x2, y2), source_size=SIZE, source_revision="a")


def test_crop_maps_and_classifies_inside_border_and_outside():
    inside = map_geometry(CROP, rect(100, 80, 220, 160), SIZE)
    assert inside.bounds.as_tuple() == (40, 40, 160, 120)
    assert inside.source_size == (340, 240)
    assert classify(inside, (340, 240)) == (Placement.INSIDE, 1.0)
    edge = map_geometry(CROP, rect(330, 140, 470, 230), SIZE)
    assert classify(edge, (340, 240)) == (Placement.PARTIAL, 0.5)
    outside = map_geometry(CROP, rect(520, 260, 600, 330), SIZE)
    assert classify(outside, (340, 240))[0] is Placement.OUTSIDE
    assert result_size(CROP, SIZE) == (340, 240)


def test_quarter_turns_mirrors_scale_and_padding_are_exact():
    box = rect(100, 80, 220, 160)
    turned = map_geometry(ImageEditRecipe((Rotate(1),)), box, SIZE)
    assert turned.bounds.as_tuple() == (200, 100, 280, 220)
    assert turned.source_size == (360, 640)
    back = map_geometry(ImageEditRecipe((Rotate(1), Rotate(3))), box, SIZE)
    assert back.bounds.as_tuple() == box.bounds.as_tuple()
    mirrored = map_geometry(ImageEditRecipe((Flip("horizontal"),)), box, SIZE)
    assert mirrored.bounds.as_tuple() == (420, 80, 540, 160)
    half = map_geometry(ImageEditRecipe((Resize(50),)), box, SIZE)
    assert half.bounds.as_tuple() == (50, 40, 110, 80)
    padded = map_geometry(ImageEditRecipe((Pad(5, 7, 0, 0), Grayscale())), box, SIZE)
    assert padded.bounds.as_tuple() == (105, 87, 225, 167)
    polygon = GeometryV1(GeometryKind.POLYGON, points=((10, 10), (50, 10), (30, 40)), source_size=SIZE)
    flipped = map_geometry(ImageEditRecipe((Flip("vertical"),)), polygon, SIZE)
    assert set(flipped.points) == {(10.0, 350.0), (50.0, 350.0), (30.0, 320.0)}


def test_border_resolutions():
    size = (340, 240)
    edge = map_geometry(CROP, rect(330, 140, 470, 230), SIZE)
    assert clip_geometry(edge, size).bounds.as_tuple() == (270, 100, 340, 190)
    fitted = fit_geometry(edge, size)
    assert fitted.bounds.as_tuple() == (200, 100, 340, 190)
    huge = fit_geometry(rect(-50, -50, 690, 410), size)
    bounds = huge.bounds
    assert bounds.left >= 0 and bounds.top >= 0 and bounds.right <= 340 and bounds.bottom <= 240
    assert bounds.width / bounds.height == pytest.approx(740 / 460)
    triangle = GeometryV1(GeometryKind.POLYGON, points=((300, 50), (400, 50), (300, 150)), source_size=size)
    clipped = clip_geometry(triangle, size)
    assert clipped.bounds.as_tuple() == (300, 50, 340, 150)
    line = GeometryV1(GeometryKind.POLYLINE, points=((330, 10), (400, 10)), source_size=size)
    assert clip_geometry(line, size).points == ((330.0, 10.0), (340.0, 10.0))
    assert clip_geometry(rect(339.5, 0, 400, 10), size) is None
    decision = MarkupTransferDecision(min_visible_percent=60)
    with pytest.raises(ValueError):
        MarkupTransferDecision(outside=Resolution.CLIP)
    assert decision.min_visible == 0.6


def _canvas(qtbot, image):
    from screen_selector.selector.domain.graph import GraphManager
    from screen_selector.selector.domain.image_coordinates import CanvasImageContext
    from screen_selector.selector.domain.image_source import CanvasImageSource
    from screen_selector.selector.ui.canvas.controller import CanvasController
    from screen_selector.selector.ui.canvas.widgets.canvas import CanvasWidgetView

    class _Settings:
        def get_setting(self, key, default=None, expected_type=None):
            value = "general" if key == "selector.app_mode" else default
            return expected_type(value) if expected_type is not None and value is not None else value

    class _Ui:
        def __getattr__(self, _name):
            return lambda *args, **kwargs: None

    class _Window:
        settings_manager = _Settings()
        ui_manager = _Ui()

        def update_status_bar(self, _message):
            pass

    graph = GraphManager()
    view = CanvasWidgetView()
    qtbot.addWidget(view)
    canvas = CanvasController(view=view, graph_manager=graph, selection_manager=graph,
                              elements_cache=graph.elements, main_window_logic=_Window(), parent=view)

    def show(image, digest, frame_ref):
        context = CanvasImageContext.from_capture_context(
            {"source_image_hash": digest}, image_size_px={"w": image.width(), "h": image.height()})
        canvas.set_image_source(CanvasImageSource.from_qimage(image, context=context, frame_ref=frame_ref))

    show(image, "a" * 64, "asset@r:0")
    return canvas, view, show


def test_transfer_moves_clips_keeps_and_deletes_on_real_canvas(qtbot):
    from screen_selector.selector.domain.models import ScreenElement

    image = QImage(*SIZE, QImage.Format.Format_RGBA8888)
    image.fill(QColor("white"))
    canvas, view, show = _canvas(qtbot, image)
    token = canvas.geometry_source_revision_token()
    ids = {}
    for name, bounds in {"inside": (100, 80, 220, 160), "edge": (330, 140, 470, 230),
                         "outside": (520, 260, 600, 330), "far": (600, 300, 640, 360)}.items():
        element = ScreenElement(*bounds, name=name,
                                properties={**source_properties(canvas), "geometry_source_revision": token})
        canvas.create_element(element)
        ids[name] = element.id
    other = ScreenElement(0, 0, 10, 10, name="other", properties={"geometry_source_revision": "b" * 64})
    canvas.create_element(other)
    plan = plan_markup_transfer(canvas, source_token=token, recipe=CROP, original_size=SIZE,
                                from_frame_ref="asset@r:0", from_source_sha256="a" * 64)
    assert {item.subject.id for item in plan.items} == set(ids.values())
    assert plan.counts(MarkupTransferDecision()) == {
        "inside": 1, "partial": 1, "outside": 2, "excluded": 0}

    cropped = QImage(340, 240, QImage.Format.Format_RGBA8888)
    cropped.fill(QColor("white"))
    with pytest.raises(ValueError):
        apply_markup_transfer(canvas, plan, MarkupTransferDecision())  # original still shown
    show(cropped, "c" * 64, "asset@r:1")
    decision = MarkupTransferDecision(partial=Resolution.CLIP, outside=Resolution.KEEP)
    plan_far = plan  # the far object is deleted in a second decision below
    result = apply_markup_transfer(canvas, plan_far, decision)
    assert sorted(result.moved + result.clipped) == sorted([ids["inside"], ids["edge"]])
    assert sorted(result.kept) == sorted([ids["outside"], ids["far"]])
    inside = canvas.elements_cache[ids["inside"]]
    assert (inside.x1, inside.y1, inside.x2, inside.y2) == (40, 40, 160, 120)
    assert inside.properties["geometry_source_frame_ref"] == "asset@r:1"
    assert inside.properties[TRANSFER_PROPERTY]["action"] == "moved"
    edge = canvas.elements_cache[ids["edge"]]
    assert (edge.x1, edge.y1, edge.x2, edge.y2) == (270, 100, 340, 190)
    assert edge.properties[TRANSFER_PROPERTY]["truncated"] is True
    assert edge.properties[TRANSFER_PROPERTY]["visible_percent"] == 50.0
    outside = canvas.elements_cache[ids["outside"]]
    assert outside.properties["geometry_source_frame_ref"] == "asset@r:0"
    assert (outside.x1, outside.y1) == (520, 260)
    assert canvas.elements_cache[other.id].properties["geometry_source_revision"] == "b" * 64
    canvas.update_view()
    assert set(view.elements_to_draw) == {ids["inside"], ids["edge"]}

    # A later plan from the original frame: delete what lies outside.
    show(image, "a" * 64, "asset@r:0")
    again = plan_markup_transfer(canvas, source_token=token, recipe=CROP, original_size=SIZE)
    show(cropped, "c" * 64, "asset@r:1")
    result = apply_markup_transfer(canvas, again, MarkupTransferDecision(
        outside=Resolution.FIT, min_visible_percent=0))
    assert sorted(result.fitted) == sorted([ids["outside"], ids["far"]])
    fitted = canvas.elements_cache[ids["outside"]]
    assert 0 <= fitted.x1 and fitted.x2 <= 340 and fitted.y2 <= 240
    assert fitted.properties[TRANSFER_PROPERTY]["relocated"] is True
    show(image, "a" * 64, "asset@r:0")
    doomed = ScreenElement(600, 300, 640, 360, name="doomed",
                           properties={**source_properties(canvas), "geometry_source_revision": token})
    canvas.create_element(doomed)
    last = plan_markup_transfer(canvas, source_token=token, recipe=CROP, original_size=SIZE)
    show(cropped, "c" * 64, "asset@r:1")
    result = apply_markup_transfer(canvas, last, MarkupTransferDecision(outside=Resolution.DELETE))
    assert result.deleted == [doomed.id] and doomed.id not in canvas.elements_cache


def test_dialog_reports_choices_and_live_counts(qtbot):
    from screen_selector.selector.application.image_edit_markup_transfer import (
        MarkupTransferPlan,
        TransferItem,
    )
    from screen_selector.selector.domain.selection_subject import SelectionSubject
    from screen_selector.selector.ui.dialogs.image_edit_markup_dialog import (
        request_markup_transfer_decision,
    )

    size = (340, 240)
    items = []
    for key, bounds in (("1", (330, 140, 470, 230)), ("2", (393, 50, 533, 60)), ("3", (400, 0, 420, 10))):
        mapped = map_geometry(CROP, rect(*bounds), SIZE)
        placement, visible = classify(mapped, size)
        items.append(TransferItem(SelectionSubject.element(key), f"Object {key}", mapped,
                                  placement, visible, 0))
    plan = MarkupTransferPlan("a", "asset@r:0", "a", size, tuple(items))
    parent = QWidget()
    qtbot.addWidget(parent)
    outcomes = []
    dialog = request_markup_transfer_decision(parent, plan, lambda *args: outcomes.append(args))
    assert len(dialog.objects.toPlainText().splitlines()) == 3
    assert dialog.plan.counts(dialog.decision())["outside"] == 2  # 5 % of object 2 is below 10 %
    dialog.threshold.setValue(0)
    assert dialog.plan.counts(dialog.decision())["partial"] == 2
    fit = dialog.findChild(QWidget, "imageEditMarkupPartial_fit")
    fit.setChecked(True)
    assert dialog.objects.toPlainText().splitlines()[0].endswith(dialog.tr("сдвинуть внутрь"))
    qtbot.mouseClick(dialog.apply_button, Qt.MouseButton.LeftButton)
    assert outcomes and outcomes[0][0] == "transfer"
    assert outcomes[0][1] == MarkupTransferDecision(partial=Resolution.FIT, min_visible_percent=0)
