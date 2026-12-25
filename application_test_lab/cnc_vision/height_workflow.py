"""Drive the authored perspective example and check height through the real GUI."""
from hashlib import sha256
from unittest.mock import patch
import math
import numpy as np
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QFileDialog, QPushButton
from .demo import begin, finish


def workflow(ex, window, actions):
    yield from finish(ex)
    yield from actions.click(window.findChild(QPushButton, "perspectiveDemo"))
    yield ex.wait(lambda: window.obs is not None and window.gate.confirmed is not None,
                  "Perspective image yields a fresh confirmed pose", 40)
    yield from actions.choose(window.example, "Большой контур с дугами", role=Qt.ItemDataRole.DisplayRole)
    yield ex.wait(lambda: window.obs is not None and window.gate.confirmed is not None,
                  "Confirmed perspective pose with the selected contour", 30)
    yield from begin(ex, "height", window)
    c = window.profile.calibration
    pose = window.obs.candidates[0]
    found = np.array([pose.x, pose.y, pose.angle, pose.length, pose.width])
    truth = np.array([300., 205., 17., 360., 140.])
    ex.check("Perspective pose matches independently specified layer geometry", truth.tolist(), found.tolist(),
             matches=bool(np.all(np.abs(found-truth) <= [3., 3., 1., 4., 4.])))
    ex.check("Stock and fixtures have separate nonzero heights", [20., 28., 32.],
             [c.stock_height_mm, window.profile.clamp["height_min_mm"], window.profile.clamp["height_max_mm"]])
    yield from actions.click(window.findChild(QPushButton, "placementSearch"))
    yield ex.wait(lambda: window.search_status["status"] not in ("idle", "searching", "busy"),
                  "Placement search in the perspective scene completes", 40)
    ex.check("Perspective trajectory fits between fixtures", "found", window.search_status["status"])
    for control in (window.orientation, window.fixed, window.z_checked):
        if not control.isChecked():
            yield from actions.click(control)
    local = list(window.local_placement)
    pose = window.obs.candidates[0]
    z = window.resolved_z()
    ex.check("Table Z plus stock height is applied once", 20., z)
    target = ex.output / "gui-height-linuxcnc.ngc"
    with patch.object(QFileDialog, "getSaveFileName", return_value=(str(target), "G-code (*.ngc)")):
        yield from actions.click(window.findChild(QPushButton, "export_linuxcnc"))
    ex.check("Nonzero-height GUI export exists", True, target.is_file(), matches=target.is_file())
    from cncvision.ncstudio import parse_nc
    actual = parse_nc(target.read_text(encoding="utf-8").replace("G54 G91.1", "G91.1"))
    def rotate(angle):
        a = math.radians(angle)
        return np.array([[math.cos(a), -math.sin(a)], [math.sin(a), math.cos(a)]])
    def transform(point):
        p = np.asarray(point, dtype=float).copy()
        p[:2] = rotate(pose.angle) @ (rotate(local[2]) @ p[:2] + local[:2]) + [pose.x, pose.y]
        p[2] += 20.
        return p
    expected_segments = window.path.segments
    equal = len(expected_segments) == len(actual.segments)
    for source, received in zip(expected_segments, actual.segments):
        equal = equal and source["kind"] == received["kind"]
        for key in ("start", "end"):
            equal = equal and np.allclose(transform(source[key]), received[key], atol=4e-6, rtol=0)
        if "center" in source:
            equal = equal and np.allclose(transform([*source["center"], 0])[:2], received["center"], atol=4e-6, rtol=0)
    ex.check("Independent XYZ and arc centers match nonzero-height export", True, bool(equal), matches=bool(equal))
    window.grab().save(str(ex.output / "perspective-height.png"))
    invalidations = []
    def observed_height(value):
        invalidations.append({"height": value, "confirmed": window.gate.confirmed is not None,
            "operator_checks": any(w.isChecked() for w in (window.orientation, window.fixed, window.z_checked))})
    window.stock_height.valueChanged.connect(observed_height)
    try:
        yield from actions.key(window.stock_height, Qt.Key.Key_Up)
        valid = bool(invalidations) and all(not x["confirmed"] and not x["operator_checks"] for x in invalidations)
        ex.check("Changing height immediately invalidates pose and operator confirmations", True,
                 invalidations, matches=valid)
        yield from actions.key(window.stock_height, Qt.Key.Key_Down)
    finally:
        window.stock_height.valueChanged.disconnect(observed_height)
    yield ex.wait(lambda: window.obs is not None and window.gate.confirmed is not None,
                  "Fresh frames confirm restored height", 30)
    ex.final_evidence["height_workflow"] = {"source": "known synthetic perspective, not physical calibration",
        "actual_pose": found.tolist(), "expected_pose": truth.tolist(), "height_mm": 20.,
        "fixture_height_range_mm": [28., 32.], "local_transform": local, "export": str(target),
        "sha256": sha256(target.read_bytes()).hexdigest(), "invalidations": invalidations}
    yield from finish(ex)
