"""A live Screph table-plane calibration from known dimensions and image marks."""
from hashlib import sha256
import json
from pathlib import Path
from unittest.mock import patch
import cv2
import numpy as np
from PySide6.QtCore import QPoint
from PySide6.QtWidgets import QFileDialog
from .calibration import click, reveal
from .demo import begin, finish
from application_test_lab.journeys.camera_calibration_advanced import _show_tab


def fixture(output):
    source = Path(__file__).resolve().parents[2] / "cnc_runtime/assets/table-background-synthetic.png"
    image = cv2.resize(cv2.imread(str(source)), (1200, 800))
    world = np.array(((0, 0), (600, 0), (0, 400), (600, 400), (150, 100), (450, 300), (300, 280)), float)
    pixels = np.column_stack((100 + world[:, 0] * 5/3, 700 - world[:, 1] * 1.5))
    for index, (point, xy) in enumerate(zip(pixels, world)):
        p = tuple(np.rint(point).astype(int))
        cv2.circle(image, p, 13, (245, 245, 245), -1, cv2.LINE_AA)
        cv2.circle(image, p, 13, (10, 10, 10), 2, cv2.LINE_AA)
        cv2.drawMarker(image, p, (20, 20, 20), cv2.MARKER_CROSS, 18, 2, cv2.LINE_AA)
        label = f"{index+1}: {xy[0]:g},{xy[1]:g} mm"
        cv2.putText(image, label, (max(10, p[0]-80), p[1]+38), cv2.FONT_HERSHEY_SIMPLEX, .55, (255,255,255), 3, cv2.LINE_AA)
        cv2.putText(image, label, (max(10, p[0]-80), p[1]+38), cv2.FONT_HERSHEY_SIMPLEX, .55, (0,0,0), 1, cv2.LINE_AA)
    path = output / "table-calibration-target.png"
    if not cv2.imwrite(str(path), image):
        raise RuntimeError("Cannot save table target")
    return path, pixels, world


def workflow(ex, dialog):
    advanced = dialog.extensions.advanced
    _show_tab(dialog, advanced)
    advanced.tabs.setCurrentIndex(0)
    advanced.use_lens.setChecked(False)
    advanced.minimum_height.setValue(0)
    advanced.maximum_height.setValue(0)
    advanced.tolerance.setValue(3)
    path, pixels, world = fixture(ex.output)
    picker = advanced.plane_picker
    if hasattr(ex, "recording"):
        # Presentation layout: keep the actual source and marks readable at 1080p.
        picker.image.setMinimumHeight(420)
    reveal(dialog, picker.open)
    with patch.object(QFileDialog, "getOpenFileName", return_value=(str(path), "PNG")):
        yield from click(ex, picker.open)
    yield ex.wait(lambda: not advanced.is_busy, "Special table calibration image imported", 60)
    picker.x_length.setValue(600)
    picker.y_length.setValue(400)
    from .presentation import show
    yield from show(ex,"table_dimensions",dialog,[picker.x_length,picker.y_length])
    yield from begin(ex, "table_points", dialog, target=picker.image)
    for number, (pixel, xy) in enumerate(zip(pixels, world)):
        if number==4:
            yield from begin(ex,"table_controls",dialog,target=picker.image)
        key = ("origin", "x", "y", "training", "validation", "validation", "validation")[number]
        picker.mode.setCurrentIndex(picker.mode.findData(key))
        advanced.points.clearSelection()
        advanced.points.setCurrentCell(-1, -1)
        reveal(dialog, picker.image)
        yield ex.settle()
        rect = picker.image.image_rect()
        point = QPoint(round(rect.left()+pixel[0]/1200*rect.width()), round(rect.top()+pixel[1]/800*rect.height()))
        yield from click(ex, picker.image, point)
        row = advanced.points.rowCount()-1
        advanced.points.item(row, 2).setText(str(xy[0]))
        advanced.points.item(row, 3).setText(str(xy[1]))
    ex.check("Table dimensions plus independent controls supplied", 7, advanced.points.rowCount(),
             matches=advanced.points.rowCount() == 7)
    yield from finish(ex)
    reveal(dialog, advanced.solve_plane)
    yield from begin(ex,"table_solve",dialog,target=advanced.solve_plane)
    yield from click(ex, advanced.solve_plane)
    yield ex.wait(lambda: not advanced.is_busy, "Table-plane mapping solved by Screph", 90)
    artifact = advanced._artifact
    qualified = artifact is not None and artifact["task"] == "plane" and artifact["result"]["qualified"]
    ex.check("Table coordinates meet the selected independent tolerance", True,
             artifact or advanced.status.text(), matches=qualified)
    result = artifact["result"]
    ex.check("Simple table calibration makes no claim about object height", [0., 0.], result["height_range_mm"],
             matches=result["height_range_mm"] == [0., 0.] and not result.get("lens"))
    yield from finish(ex)
    yield from show(ex,"table_result",dialog,[advanced.result_summary,advanced.tolerance])
    target = ex.output / "table-plane.json"
    reveal(dialog, advanced.save)
    yield from begin(ex,"table_save",dialog,target=advanced.save)
    with patch.object(QFileDialog, "getSaveFileName", return_value=(str(target), "JSON")):
        yield from click(ex, advanced.save)
    yield ex.wait(lambda: not advanced.is_busy, "Table-plane artifact exported", 60)
    from camera_calibration.application.advanced import advanced_from_dict
    exported = advanced_from_dict(json.loads(target.read_text(encoding="utf-8")))
    ex.check("Saved table calibration matches computed version", artifact["digest"], exported["digest"])
    dialog.grab().save(str(ex.output / "table-calibration.png"))
    ex.final_evidence["table_calibration"] = {"image": str(path), "image_sha256": sha256(path.read_bytes()).hexdigest(),
        "artifact": str(target), "digest": artifact["digest"], "known_points_mm": world.tolist(),
        "known_points_px": pixels.tolist(), "validation_max_mm": result["validation_max_mm"],
        "scope": "Synthetic table plane only, 600x400 mm between marks; not physical accuracy or object-height calibration"}
    yield from finish(ex)
