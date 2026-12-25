"""Operate the agent-authored trajectory controls and independently check rigid placement."""
from hashlib import sha256
from pathlib import Path
from unittest.mock import patch
import math
import numpy as np
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QFileDialog, QPushButton, QScrollArea
from .demo import begin, finish


def workflow(ex, window, actions):
    yield from finish(ex)
    yield from actions.choose(window.scene_choice, "partial_clamp", role=Qt.ItemDataRole.DisplayRole)
    yield ex.wait(lambda: window.obs is not None and window.gate.confirmed is not None,
                  "Fresh confirmed stock for trajectory placement", 25)
    yield from begin(ex, "placement", window)
    yield from actions.choose(window.example, "Конфликт у кромки", role=Qt.ItemDataRole.DisplayRole)
    yield ex.wait(lambda: window.obs is not None and window.gate.confirmed is not None,
                  "Fresh pose after changing the source trajectory", 25)
    original = np.asarray(window.path.points, dtype=float).copy()
    source = window.path.source
    ex.check("Initial trajectory is rejected near the fixture", True, window.path_points is None,
             matches=window.path_points is None)
    yield from actions.click(window.findChild(QPushButton, "placementSearch"))
    yield ex.wait(lambda: window.search_status["status"] not in ("idle", "searching", "busy"),
                  "Bounded placement search completed", 30)
    found = window.search_status["status"] == "found" and window.path_points is not None
    ex.check("Actual GUI search finds an admissible rigid placement", True, window.search_status, matches=found)
    yield from begin(ex, "placement_result", window)
    local = list(window.local_placement)
    pose = window.obs.candidates[0]
    def matrix(degrees):
        a = math.radians(degrees)
        return np.array(((math.cos(a), -math.sin(a)), (math.sin(a), math.cos(a))))
    expected = original.copy()
    expected[:, :2] = (expected[:, :2] @ matrix(local[2]).T + local[:2]) @ matrix(pose.angle).T + [pose.x, pose.y]
    equal = np.allclose(expected, window.path_points, atol=2e-6) and source == window.path.source
    ex.check("Independent composition preserves original shape and matches displayed path", True, equal, matches=equal)
    for index in (3, 4, 0):
        bar = window.tabs.tabBar()
        yield from actions.click(bar, position=lambda index=index: bar.tabRect(index).center())
        window.grab().save(str(ex.output / f"placement-tab-{index}.png"))
        if hasattr(ex, "recording"):
            yield ex.settle(ex.timing.result_hold)
    yield from begin(ex, "trajectory", window)
    yield from actions.click(window.findChild(QPushButton, "trajectoryPlay"))
    yield ex.wait(lambda: window.animation_fraction > .55, "Tool marker traverses the actual trajectory", 20)
    yield from actions.click(window.findChild(QPushButton, "trajectoryPause"))
    fraction, sequence = window.animation_fraction, window.obs.sequence
    yield ex.wait(lambda: window.obs.sequence > sequence, "Independent image arrives during paused playback", 15)
    stable = window.animation_fraction == fraction and not window.animation_running
    ex.check("Pause persists across a fresh recognition frame", True, stable, matches=stable)
    window.grab().save(str(ex.output / "trajectory-playback.png"))
    yield from actions.click(window.findChild(QPushButton, "trajectoryReset"))
    ex.check("Playback reset returns to the beginning", 0, window.animation_fraction,
             matches=window.animation_fraction == 0 and not window.animation_running)
    for control in (window.orientation, window.fixed, window.z_checked):
        if not control.isChecked():
            yield from actions.click(control)
    target = ex.output / "gui-placed-ncstudio.ngc"
    with patch.object(QFileDialog, "getSaveFileName", return_value=(str(target), "G-code (*.ngc)")):
        yield from actions.click(window.findChild(QPushButton, "export_ncstudio"))
    ex.check("GUI exports the selected placement", True, target.is_file(), matches=target.is_file())
    from cncvision.ncstudio import parse_nc
    exported = parse_nc(target.read_text(encoding="utf-8").replace("G54\n", "G91.1\n"))
    equal = np.allclose(exported.points, expected, atol=2e-6)
    ex.check("Exported coordinates match independent composed placement", True, equal, matches=equal)
    ex.final_evidence["trajectory"] = {"source_sha256": sha256(source.encode()).hexdigest(),
        "local_transform": local, "pose": {"x": pose.x, "y": pose.y, "angle": pose.angle},
        "search": dict(window.search_status), "paused_fraction": fraction,
        "ncstudio_file": str(target), "export_sha256": sha256(target.read_bytes()).hexdigest()}
    yield from finish(ex)
    button = window.findChild(QPushButton, "export_linuxcnc")
    parent = button.parentWidget()
    while parent is not None:
        if isinstance(parent, QScrollArea):
            parent.ensureWidgetVisible(button)
            break
        parent = parent.parentWidget()
    yield ex.settle()
    yield from begin(ex, "linuxcnc", window)
    linux_file = ex.output / "gui-placed-linuxcnc.ngc"
    with patch.object(QFileDialog, "getSaveFileName", return_value=(str(linux_file), "G-code (*.ngc)")):
        yield from actions.click(button)
    ex.check("GUI exports LinuxCNC coordinates", True, linux_file.is_file(), matches=linux_file.is_file())
    contents = linux_file.read_text(encoding="utf-8")
    actual = parse_nc(contents.replace("G54 G91.1", "G91.1").replace("G54\n", "G91.1\n")).points
    equal = np.allclose(actual, expected, atol=2e-6)
    ex.check("LinuxCNC export matches independently composed trajectory", True, equal, matches=equal)
    ex.final_evidence["linuxcnc_export"] = {"file": str(linux_file), "sha256": sha256(linux_file.read_bytes()).hexdigest(),
        "scope": "GUI offline export; AXIS and physical machine qualified separately"}
    yield from finish(ex)
