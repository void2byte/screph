"""Live: crop a marked-up timeline frame through the Image block.

Three regions are drawn with real Canvas gestures on a synthetic screenshot:
one inside the crop, one crossing its right edge and one outside it. The
crop is made with the block's own rectangle tool and committed as a new
frame; the journey records where the markup is shown afterwards.
"""

from __future__ import annotations

from PySide6.QtCore import QEvent, QPoint, QPointF, Qt
from PySide6.QtGui import QColor, QImage, QMouseEvent, QPainter, QPixmap
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

from .base import PrerequisiteUnavailable
from .persistence import clear

SIZE = (640, 360)
CROP = (60, 40, 400, 280)  # x1, y1, x2, y2 in source pixels
REGIONS = {
    "inside": ((100, 80, 220, 160), "#2f6fdb"),
    "edge": ((330, 140, 470, 230), "#db3b3b"),
    "outside": ((520, 260, 600, 330), "#2fae5f"),
}


def _screenshot() -> QImage:
    image = QImage(*SIZE, QImage.Format.Format_RGB32)
    image.fill(QColor("#e9edf2"))
    painter = QPainter(image)
    for (x1, y1, x2, y2), color in REGIONS.values():
        painter.fillRect(x1, y1, x2 - x1, y2 - y1, QColor(color))
    painter.end()
    return image


def _drag(ex, start, end):
    view = ex.scene.view

    def send(kind, point, button, held):
        local = view.map_canvas_to_widget(QPointF(*point))
        if not view.rect().contains(local.toPoint()):
            raise AssertionError(f"Canvas point is outside the visible widget: {point}")
        global_position = QPointF(view.mapToGlobal(QPoint())) + local
        QApplication.sendEvent(view, QMouseEvent(kind, local, global_position, button, held,
                                                 Qt.KeyboardModifier.NoModifier))

    send(QEvent.Type.MouseButtonPress, start, Qt.MouseButton.LeftButton, Qt.MouseButton.LeftButton)
    for step in range(1, 9):
        point = tuple(a + (b - a) * step / 8 for a, b in zip(start, end))
        send(QEvent.Type.MouseMove, point, Qt.MouseButton.NoButton, Qt.MouseButton.LeftButton)
    send(QEvent.Type.MouseButtonRelease, end, Qt.MouseButton.LeftButton, Qt.MouseButton.NoButton)


def _shown(ex):
    """Objects the Canvas pane actually draws for the current image."""
    view = ex.scene.view
    return {name: tuple(int(v) for v in (e.x1, e.y1, e.x2, e.y2))
            for name, identity in ex.region_ids.items()
            for e in (view.elements_to_draw.get(identity),) if e is not None}


def _canonical(ex):
    result = {}
    for name, identity in ex.region_ids.items():
        element = ex.canvas.elements_map.get(identity)
        if element is None:
            result[name] = None
            continue
        props = element.properties
        result[name] = {"bounds": [element.x1, element.y1, element.x2, element.y2],
                        "frame_ref": props.get("geometry_source_frame_ref"),
                        "source_token": str(props.get("geometry_source_revision") or "")[:16]}
    return result


def image_edit_markup(ex):
    if QApplication.instance().property("screph.test_mode") is not True:
        raise PrerequisiteUnavailable("A managed Application Test Lab session is required")
    capture = ex.selector.screen_capture_widget
    canvas = ex.canvas
    block = ex.selector.tools_panel.image_edit_group
    controller = ex.selector.image_edit_controller
    yield ex.wait(lambda: not ex.selector.frame_service.startup_pending
                  and not capture.is_media_import_pending(), "Normal startup completed")
    yield from clear(ex, False)
    ex.defer(canvas.set_object_display_mode, canvas.object_display_mode)
    ex.defer(controller.cancel)
    canvas.set_object_display_mode("current_image")

    if not capture.add_captured_frame(QPixmap.fromImage(_screenshot())):
        raise AssertionError("Capture refused the synthetic screenshot")
    yield ex.wait(lambda: canvas.image_source is not None and canvas.image_source.width == SIZE[0]
                  and bool(canvas.image_source.context.source_image_sha256),
                  "Screenshot frame is published on Canvas")
    original_frame_ref = canvas.image_source.frame_ref
    ex.scene.view.set_scale_factor(min(1.0, ex.scene.view.width() / 680, ex.scene.view.height() / 400))
    yield ex.settle()

    ex.region_ids = {}
    ex.scene.tool("create")
    for name, ((x1, y1, x2, y2), _color) in REGIONS.items():
        before = set(canvas.elements_map)
        _drag(ex, (x1, y1), (x2, y2))
        yield ex.wait(lambda: len(set(canvas.elements_map) - before) == 1, f"Region «{name}» created by a gesture")
        ex.region_ids[name] = next(iter(set(canvas.elements_map) - before))
    ex.scene.tool("select")
    yield ex.settle()
    before_crop = _shown(ex)
    ex.check("Three regions are drawn on the screenshot", sorted(REGIONS), sorted(before_crop),
             matches=sorted(before_crop) == sorted(REGIONS))
    ex.final_evidence["before_crop"] = {"shown": before_crop, "canonical": _canonical(ex),
                                        "frame_ref": original_frame_ref,
                                        "screenshot": ex.screenshot("01-marked-up-screenshot")}

    if not block.expanded:
        QTest.mouseClick(block.toggle, Qt.MouseButton.LeftButton)
    QTest.mouseClick(block._buttons["select"], Qt.MouseButton.LeftButton)
    yield ex.wait(lambda: controller.active and controller.tool_mode == "rect", "Image block rectangle tool is active")
    _drag(ex, CROP[:2], CROP[2:])
    yield ex.wait(lambda: controller.session.rect is not None, "Crop rectangle drawn on the image")
    QTest.mouseClick(block._buttons["crop"], Qt.MouseButton.LeftButton)
    yield ex.wait(lambda: controller.session.size() == (CROP[2] - CROP[0], CROP[3] - CROP[1]),
                  "Crop step applied to the draft")
    ex.final_evidence["draft_preview"] = ex.screenshot("02-crop-draft")
    QTest.mouseClick(block.commit_button, Qt.MouseButton.LeftButton)
    yield ex.wait(lambda: _dialog() is not None, "Markup decision dialog is shown before the frame is added")
    dialog = _dialog()
    counts = dialog.plan.counts(dialog.decision())
    ex.check("Dialog classifies the three regions", {"inside": 1, "partial": 1, "outside": 1, "excluded": 0},
             counts, matches=counts == {"inside": 1, "partial": 1, "outside": 1, "excluded": 0})
    ex.check("No frame is added before the decision", 1, capture.get_frame_count(),
             matches=capture.get_frame_count() == 1)
    path = ex.output / "03-markup-dialog.png"
    dialog.grab().save(str(path))
    ex.final_evidence["dialog"] = {"counts": counts, "screenshot": str(path),
                                   "defaults": {"partial": dialog.decision().partial.value,
                                                "outside": dialog.decision().outside.value,
                                                "min_visible_percent": dialog.decision().min_visible_percent}}
    QTest.mouseClick(dialog.apply_button, Qt.MouseButton.LeftButton)
    yield ex.wait(lambda: controller.last_transfer is not None and canvas.image_source is not None
                  and canvas.image_source.width == CROP[2] - CROP[0], "Cropped frame is shown and markup moved")
    yield ex.settle(0.5)
    new_ref = canvas.image_source.frame_ref
    after_crop = _shown(ex)
    dx, dy = CROP[:2]
    (ix1, iy1, ix2, iy2), _ = REGIONS["inside"]
    (ex1, ey1, _ex2, ey2), _ = REGIONS["edge"]
    expected = {"inside": (ix1 - dx, iy1 - dy, ix2 - dx, iy2 - dy),
                "edge": (ex1 - dx, ey1 - dy, CROP[2] - dx, ey2 - dy)}
    ex.check("Inside region moved and the border region is clipped to the new frame", expected, after_crop,
             matches=after_crop == expected)
    canonical = _canonical(ex)
    ex.check("Moved regions are bound to the new frame, the outside one stays on the original",
             {"new": new_ref, "original": original_frame_ref}, canonical,
             matches=canonical["inside"]["frame_ref"] == new_ref and canonical["edge"]["frame_ref"] == new_ref
             and canonical["outside"]["frame_ref"] == original_frame_ref)
    graph = ex.selector.info_panel_controller.view.element_graph
    yield ex.wait(lambda: not graph._graph_dirty, "InfoPanel graph projection refreshed", seconds=10)
    nodes = sorted(node.node_id for node in getattr(graph.graph_view._graph, "nodes", ()) or ())
    ex.check("InfoPanel graph still lists every region after the move", sorted(ex.region_ids.values()),
             nodes, matches=set(ex.region_ids.values()) <= set(nodes))
    ex.final_evidence["after_crop_graph_nodes"] = nodes
    ex.final_evidence["after_crop"] = {"shown": after_crop, "canonical": canonical, "frame_ref": new_ref,
                                       "frames": capture.get_frame_count(),
                                       "transfer": {key: list(value) for key, value in vars(controller.last_transfer).items()},
                                       "status": ex.selector.statusBar().currentMessage(),
                                       "screenshot": ex.screenshot("04-cropped-frame")}

    capture.go_to_frame(0)
    yield ex.wait(lambda: canvas.image_source is not None and canvas.image_source.width == SIZE[0],
                  "Original frame is shown again")
    yield ex.settle(0.5)
    original = _shown(ex)
    ex.check("Only the outside region remains on the original frame", ["outside"], sorted(original),
             matches=sorted(original) == ["outside"])
    ex.final_evidence["original_frame"] = {"shown": original,
                                           "screenshot": ex.screenshot("05-original-frame")}

    undo = ex.selector.undo_router.undo_action
    ex.check("Undo offers the markup move", True, undo.text(), matches=undo.isEnabled())
    undo.trigger()
    yield ex.wait(lambda: _canonical(ex)["inside"]["frame_ref"] == original_frame_ref,
                  "One Undo returns the moved markup to the original frame")
    yield ex.settle(0.5)
    restored = _shown(ex)
    ex.check("After Undo the original frame shows all three regions at their places",
             {name: bounds for name, (bounds, _c) in REGIONS.items()}, restored,
             matches=restored == {name: bounds for name, (bounds, _c) in REGIONS.items()})
    ex.final_evidence["after_undo"] = {"shown": restored, "screenshot": ex.screenshot("06-after-undo")}
    yield from clear(ex, False)


def _dialog():
    for widget in QApplication.topLevelWidgets():
        if widget.objectName() == "imageEditMarkupDialog" and widget.isVisible():
            return widget
    return None
