"""Operate the embedded agent's GUI and independently inspect its real outputs.

This module is a Test Lab script, not part of the delivered CNC application.
It never changes the authored detector, placement, proposal or receiver state.
"""
from dataclasses import asdict
from hashlib import sha256
import json
import math
from pathlib import Path

import numpy as np
from PySide6.QtCore import Qt, QTimer
from PySide6.QtWidgets import QApplication, QFileDialog, QInputDialog, QMessageBox, QPushButton

from application_test_lab.ros_film.workflow_actions import NativeQtActions, NativePanelFocus
from .demo import begin, finish
from .screenshots import capture


def show_tab(ex, window, actions, title):
    bar = window.tabs.tabBar()
    index = next(i for i in range(bar.count()) if bar.tabText(i) == title)
    # Native keyboard navigation also reveals tabs beyond the horizontal strip.
    while bar.currentIndex() != index:
        before = bar.currentIndex()
        yield from actions.key(bar, Qt.Key.Key_Right if before < index else Qt.Key.Key_Left)
        yield ex.wait(lambda: bar.currentIndex() != before, "Tab selected: " + title, 5)


def show_auto(ex, window, actions):
    yield from show_tab(ex, window, actions, "Автоматическая работа")


def choose_scene(ex, window, actions, name):
    yield from show_tab(ex, window, actions, "Подробные настройки траектории")
    yield from actions.choose(window.scene_choice, name, role=Qt.ItemDataRole.DisplayRole)
    yield from show_auto(ex, window, actions)


def snapshot(ex, window, name):
    state = window.automatic_state()
    state["placement"] = window.trajectory_state()
    if window.obs is not None:
        state["poses"] = [asdict(p) for p in window.obs.candidates]
    target = ex.output / ("automatic-" + name + ".png")
    capture(ex, window, target)
    state["screenshot"] = str(target)
    ex.final_evidence.setdefault("automatic_workflow", {})[name] = state
    return state


def ready(ex, window, label):
    yield ex.wait(lambda: window.auto_apply.isEnabled() and window.auto_proposal is not None,
                  label, 40)


def check_program(ex, window, name):
    """Independent matrix composition, without calling the authored transformer."""
    from cncvision.ncstudio import parse_nc
    proposal = window.auto_proposal
    actual = parse_nc(proposal["program"].replace("G54 G91.1", "G91.1"))
    pose = window.auto_geometry["pose"]
    local = list(window.local_placement)
    z = window.resolved_z()
    def rotate(degrees):
        a = math.radians(degrees)
        return np.array([[math.cos(a), -math.sin(a)], [math.sin(a), math.cos(a)]])
    def transform(point):
        p = np.asarray(point, dtype=float).copy()
        p[:2] = rotate(pose.angle) @ (rotate(local[2]) @ p[:2] + local[:2]) + [pose.x, pose.y]
        p[2] += z
        return p
    source = window.path.segments
    equal = len(source) == len(actual.segments)
    for before, after in zip(source, actual.segments):
        equal &= before["kind"] == after["kind"]
        for key in ("start", "end"):
            equal &= np.allclose(transform(before[key]), after[key], atol=4e-6, rtol=0)
        if "center" in before:
            equal &= np.allclose(transform([*before["center"], 0])[:2], after["center"], atol=4e-6, rtol=0)
    ex.check(name + ": independent XYZ and arc centers", True, bool(equal), matches=bool(equal))
    points = np.asarray(window.effective_path.points)[:, :2]
    stock = (np.asarray(pose.corners) - [pose.x, pose.y]) @ rotate(pose.angle)
    edges = [float(points[:, 0].min() - stock[:, 0].min()),
             float(stock[:, 0].max() - points[:, 0].max()),
             float(points[:, 1].min() - stock[:, 1].min()),
             float(stock[:, 1].max() - points[:, 1].max())]
    ex.check(name + ": displayed edge offsets are measured from actual path", edges,
             window.search_status["edge_offsets_mm"],
             matches=bool(np.allclose(edges, window.search_status["edge_offsets_mm"], atol=1e-5)))
    tight = min(edges[:2]) < max(edges[:2]) and min(edges[2:]) < max(edges[2:])
    ex.check(name + ": path leaves the larger remainder on opposite edges", True, tight, matches=tight)
    return {"z_mm": z, "pose": asdict(pose), "local": local, "edges_mm": edges,
            "sha256": proposal["sha256"], "revision": proposal["revision"]}


def modal_selection(ex, directory, port=None):
    previous = QApplication.testAttribute(Qt.ApplicationAttribute.AA_DontUseNativeDialogs)
    QApplication.setAttribute(Qt.ApplicationAttribute.AA_DontUseNativeDialogs, True)
    ex.defer(QApplication.setAttribute, Qt.ApplicationAttribute.AA_DontUseNativeDialogs, previous)
    handled, dialogs = set(), []
    timer = QTimer(ex)
    timer.setInterval(100)
    def respond():
        dialog = QApplication.activeModalWidget()
        if dialog is None or id(dialog) in handled:
            return
        handled.add(id(dialog))
        dialogs.append(dialog.windowTitle())
        if isinstance(dialog, QFileDialog):
            dialog.setDirectory(str(directory))
            dialog.accept()
        elif isinstance(dialog, QInputDialog) and port:
            dialog.setTextValue(port)
            dialog.accept()
        elif isinstance(dialog, QMessageBox) and port:
            button = dialog.button(QMessageBox.StandardButton.Yes)
            if button is not None:
                button.click()
            else:
                dialog.reject()
        else:
            dialog.reject()
    timer.timeout.connect(respond)
    ex.defer(timer.stop)
    timer.start()
    return timer, dialogs


def workflow(ex, workspace, processing):
    from cncvision.ui import Window
    window = Window(demo=True)
    ex.defer(window.close)
    window.resize(1600, 1000)
    window.show()
    ex.panel_focus = NativePanelFocus(ex)
    actions = ex.presentation if hasattr(ex, "recording") else NativeQtActions(ex)
    if hasattr(ex, "recording"):
        window.showMaximized()
        ex.set_host(window)
    observed = []
    window.worker.result.connect(lambda payload: observed.append(payload[4]))
    truths = json.loads((workspace / "examples/layers/ground-truth.json").read_text(encoding="utf-8"))

    yield from begin(ex, "auto_setup", window)
    yield from show_tab(ex, window, actions, "Подробные настройки траектории")
    yield from actions.choose(window.example, "Большой контур с дугами", role=Qt.ItemDataRole.DisplayRole)
    yield from show_auto(ex, window, actions)
    yield from actions.choose(window.auto_receiver, "УЧЕБНЫЙ приёмник (не LinuxCNC)", role=Qt.ItemDataRole.DisplayRole)
    for control in (window.auto_attest, window.auto_enabled):
        if not control.isChecked():
            yield from actions.click(control)
    yield from show_auto(ex, window, actions)
    yield from ready(ex, window, "Automatic proposal after the one-time setup")
    pose = window.obs.candidates[0]
    actual = [pose.x, pose.y, pose.angle, pose.length, pose.width]
    truth = truths["angled"]["poses"][0]
    expected = [truth[k] for k in ("x", "y", "angle", "length", "width")]
    ex.check("Automatic pose agrees with independent layered synthetic truth", expected, actual,
             matches=bool(np.all(np.abs(np.asarray(actual)-expected) <= [3., 3., 1., 4., 4.])))
    yield from finish(ex)

    yield from begin(ex, "auto_ready", window)
    baseline = check_program(ex, window, "Initial automatic placement")
    first = snapshot(ex, window, "ready")
    before = len(observed)
    yield ex.wait(lambda: len(observed) >= before + 5, "Five new real worker results retain the proposal", 15)
    stable = (window.auto_proposal is not None and window.auto_proposal["revision"] == baseline["revision"]
              and window.auto_notifications == first["notifications"])
    ex.check("Repeated source frames do not repeat the readiness notification", True, stable, matches=stable)
    yield from show_tab(ex, window, actions, "Подробные настройки траектории")
    yield from actions.click(window.findChild(QPushButton, "trajectoryPlay"))
    yield from show_auto(ex, window, actions)
    yield ex.wait(lambda: window.animation_fraction >= 1., "The complete real trajectory is played", 20)
    ex.check("Automatic work view shows actual parsed trajectory playback", True,
             window.animation_fraction >= 1., matches=window.animation_fraction >= 1.)
    yield from finish(ex)

    yield from begin(ex, "auto_height", window)
    yield from actions.click(window.findChild(QPushButton, "perspectiveDemo"))
    yield from ready(ex, window, "Full table camera model qualifies the h20 perspective example")
    ex.check("Table-plane model uses separate stock and clamp heights", [20., 28., 32.],
             [window.profile.calibration.stock_height_mm, window.profile.clamp["height_min_mm"], window.profile.clamp["height_max_mm"]])
    perspective_revision = window.auto_proposal["revision"]
    yield from actions.key(window.auto_height, Qt.Key.Key_Up)
    yield from actions.click(window.auto_height_enabled)
    still_old = (window.auto_apply.isEnabled() and window.auto_proposal is not None
                 and window.auto_proposal["revision"] == perspective_revision)
    ex.check("Height override makes the old Apply revision unavailable", False, still_old)
    yield from ready(ex, window, "Fresh automatic proposal with one-time height")
    revised = check_program(ex, window, "One-time height")
    ex.check("Current height is 21 mm; profile default remains 20 mm", [21., 20.],
             [revised["z_mm"], window.automatic_state()["profile_default_height"]])
    ex.check("Height change creates a new proposal revision", True, revised["revision"] != perspective_revision)
    snapshot(ex, window, "height")
    yield from finish(ex)

    yield from begin(ex, "auto_apply", window)
    yield from actions.click(window.auto_apply)
    yield ex.wait(lambda: window.auto_receipt is not None and window.auto_receipt.get("revision") == revised["revision"],
                  "Real receiver process acknowledges the single Apply", 35)
    receipt = window.auto_receipt
    valid = receipt.get("status") == "teaching_accepted" and not receipt.get("loaded") and not receipt.get("program_started")
    ex.check("Windows teaching receiver remains explicitly distinct from native LinuxCNC", True, receipt, matches=valid)
    ex.check("Repeated Apply of the same stock is disabled", False, window.auto_apply.isEnabled())
    snapshot(ex, window, "applied")
    yield from finish(ex)

    yield from begin(ex, "auto_next", window)
    yield from choose_scene(ex, window, actions, "moved_dust")
    yield from ready(ex, window, "A moved stock automatically prepares the next proposal")
    pose, truth = window.obs.candidates[0], truths["moved_dust"]["poses"][0]
    error = float(np.hypot(pose.x-truth["x"], pose.y-truth["y"]))
    ex.check("Dust does not prevent matching independently placed stock", "within chosen error", error,
             matches=error <= window.profile.required_error_mm)
    ex.check("New stock receives a new revision", True, window.auto_proposal["revision"] != revised["revision"])
    ex.check("One-time height does not carry to the next stock", False, window.auto_height_enabled.isChecked())
    check_program(ex, window, "Moved stock")
    snapshot(ex, window, "next")
    yield from finish(ex)

    yield from begin(ex, "auto_blocked", window)
    for scene, count in (("empty", 0),):
        yield from choose_scene(ex, window, actions, scene)
        yield ex.wait(lambda: window.obs is not None and len(window.obs.candidates) == count,
                      "Actual source reports " + scene, 20)
        ex.check(scene + " disables automatic Apply", False, window.auto_apply.isEnabled())
        snapshot(ex, window, scene)
    yield from finish(ex)

    yield from begin(ex, "auto_fixtures", window)
    yield from choose_scene(ex, window, actions, "strong_clamp")
    yield from ready(ex, window, "Placement with four small partially occluding fixtures")
    fixture_count = sum(not item["rejected"] for item in window.obs.clamp_diagnostics)
    ex.check("Four small fixtures survive size filtering", 4, fixture_count)
    check_program(ex, window, "Four fixtures")
    snapshot(ex, window, "fixtures")
    yield from finish(ex)

    if processing:
        yield from choose_scene(ex, window, actions, "angled")
        yield from show_tab(ex, window, actions, "Подробные настройки траектории")
        timer, dialogs = modal_selection(ex, processing["package"], processing["port"])
        yield from begin(ex, "auto_screph", window)
        try:
            yield from actions.choose(window.recognition_choice, "Обработка Screph: схема", role=Qt.ItemDataRole.DisplayRole)
        finally:
            timer.stop()
        yield from show_auto(ex, window, actions)
        yield from ready(ex, window, "Screph processing participates in the automatic proposal")
        ex.check("Automatic flow uses the actual selected Screph recipe", processing["recipe_digest"],
                 window.profile.recognition.get("digest"))
        state = snapshot(ex, window, "screph")
        state["dialogs"] = dialogs
        yield from finish(ex)

    yield from begin(ex, "auto_fallback", window)
    directory = ex.output / "Готовые файлы контроллера"
    directory.mkdir()
    yield from actions.choose(window.auto_receiver, "Готовый файл в папке", role=Qt.ItemDataRole.DisplayRole)
    timer, dialogs = modal_selection(ex, directory)
    try:
        yield from actions.click(window.auto_folder)
    finally:
        timer.stop()
    if not window.auto_attest.isChecked():
        yield from actions.click(window.auto_attest)
    yield from show_auto(ex, window, actions)
    yield from ready(ex, window, "Configured folder receiver automatically prepares the file")
    proposed = dict(window.auto_proposal)
    yield from actions.click(window.auto_apply)
    yield ex.wait(lambda: window.auto_receipt is not None and window.auto_receipt.get("revision") == proposed["revision"],
                  "Folder receiver acknowledges the single Apply", 35)
    receipt = window.auto_receipt
    target = Path(receipt.get("file", ""))
    valid = (receipt.get("status") == "file_prepared" and not receipt.get("loaded")
             and not receipt.get("program_started") and target.is_file()
             and target.resolve().is_relative_to(directory.resolve())
             and sha256(target.read_bytes()).hexdigest() == proposed["sha256"])
    ex.check("One Apply saves the exact proposal without a per-stock Save As dialog", True, receipt, matches=valid)
    ex.check("Folder fallback does not permit accidental duplicate Apply", False, window.auto_apply.isEnabled())
    snapshot(ex, window, "folder")
    yield from finish(ex)
    if hasattr(ex, "recording"):
        ex.set_host(ex.selector)
    window.stop_source()
    window.close()
    yield ex.wait(lambda: not window.worker.isRunning(), "Automatic application drains its source worker", 10)
    ex.final_evidence["automatic_workflow"]["scope"] = "Real Windows GUI; explicit teaching and folder receivers; native LinuxCNC deferred by user"
