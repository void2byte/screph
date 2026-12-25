"""Real GUI operations for the independently checked multi-stock film chapter."""
import copy
import json
from hashlib import sha256

from PySide6.QtCore import Qt
from PySide6.QtGui import QAction
from PySide6.QtWidgets import QPushButton, QToolBar
from shiboken6 import isValid

from application_test_lab.ros_film.workflow_actions import NativeQtActions, NativePanelFocus
from .automatic_workflow import modal_selection
from .batch_reference import verify_poses, verify_program, verify_fixtures
from .nesting_reference import verify_nesting
from .demo import begin, finish
from .screenshots import capture, document


def snapshot(ex, window, name):
    path = ex.output / ("batch-" + name + ".png")
    capture(ex, window, path)
    result = window.state()
    result["screenshot"] = str(path)
    if window.batch.prepared:
        data = ex.output / ("batch-" + name + ".json")
        prepared = {key: value for key, value in window.batch.prepared.items() if key != "fixture_preview"}
        mask = window.batch.prepared.get("fixture_preview")
        if mask is not None:
            prepared["fixture_preview_evidence"] = {"shape": list(mask.shape), "sha256": sha256(mask.tobytes()).hexdigest()}
        document(ex, data, prepared)
        result["prepared"] = str(data)
    ex.final_evidence.setdefault("batch_workflow", {})[name] = result
    return result


def workflow(ex, workspace):
    from cncvision.ui import Window
    parent = Window(demo=False)
    ex.defer(lambda: parent.close() if isValid(parent) else None)
    parent.resize(1600, 960)
    parent.show()
    if hasattr(ex, "recording"):
        parent.showMaximized()
        ex.set_host(parent)
    ex.panel_focus = NativePanelFocus(ex)
    actions = ex.presentation if hasattr(ex, "recording") else NativeQtActions(ex)
    action = parent.findChild(QAction, "openBatch")
    if action is None:
        raise AssertionError("The main application lacks the batch GUI entry")
    button = next((bar.widgetForAction(action) for bar in parent.findChildren(QToolBar)
                   if bar.widgetForAction(action) is not None), None)
    yield from actions.click(button)
    yield ex.wait(lambda: getattr(parent, "batch_window", None) is not None,
                  "Batch opened through the main application toolbar", 8)
    window = parent.batch_window
    ex.defer(lambda: window.close() if isValid(window) else None)
    window.resize(1600, 1000)
    if hasattr(ex, "recording"):
        window.showMaximized()
        ex.set_host(window)
    else:
        window.show()
    folder = ex.output / "Получатель партии"
    folder.mkdir()
    picker, dialogs = modal_selection(ex, folder)
    choose = next(b for b in window.findChildren(QPushButton) if b.text() == "Папка…")
    yield from actions.click(choose)
    picker.stop()
    ex.check("Batch receiver directory selected through the GUI", str(folder), str(window.folder))
    if not window.attest.isChecked():
        yield from actions.click(window.attest)
    yield ex.wait(lambda: window.apply.isEnabled() and window.batch.prepared is not None,
                  "Observed stocks automatically produce a displayed machining proposal", 60)
    original = copy.deepcopy(window.batch.prepared)
    from pathlib import Path
    layout_path = Path(__file__).resolve().parents[2] / "experiments/cnc_vision/operator-three-fixture-layout.json"
    layout_bytes = layout_path.read_bytes()
    ex.check("Program uses the exact operator-authored fixture scene", True,
             layout_bytes == (workspace / layout_path.name).read_bytes())
    layout = json.loads(layout_bytes)
    truth = layout["cases"]["normal"]
    pose_errors = verify_poses(original, truth)
    geometry = verify_program(original)
    nesting = verify_nesting(original)
    fixture_evidence = verify_fixtures(layout, "normal", window.batch.last, window.p.calibration)
    ex.check("Every detected piece matches independent synthetic ground truth", 5, len(pose_errors))
    ex.check("Every exported instance, arc and transfer matches independent computation",
             len(original["manifest"]["items"]), geometry["instances"])
    ex.check("Three real detected fixtures per stock have their anchors in table guides", 15,
             fixture_evidence["detected_fixtures"])
    angles = [item["placement"]["local"][2] for item in original["manifest"]["items"]]
    ex.check("The default order preserves the original orientation when it fits", True,
             all(abs(angle) < 1e-9 for angle in angles))
    ex.check("Filled products respect separation and several fit on one stock", True,
             max(nesting["items_per_stock"].values()) >= 2)
    ex.final_evidence["batch_geometry"] = {**geometry, "pose_errors": pose_errors,
        "fixtures": fixture_evidence, "nesting": nesting, "relative_path_angles_deg": angles,
        "operator_scene_sha256": sha256(layout_bytes).hexdigest()}
    yield from begin(ex, "auto_batch_setup", window)
    snapshot(ex, window, "ready")
    yield from finish(ex)

    yield from begin(ex, "auto_batch_play", window)
    yield from actions.click(window.findChild(QPushButton, "batchPlay"))
    yield ex.wait(lambda: window.play >= .3, "The real marker traverses the batch", 15)
    snapshot(ex, window, "in-progress")
    yield ex.wait(lambda: window.play >= 1., "All displayed machining instances finish playback", 30)
    ex.check("Playback finished the complete batch", 1., window.play)
    snapshot(ex, window, "complete")
    yield from finish(ex)

    yield from begin(ex, "auto_batch_apply", window)
    yield from actions.click(window.apply)
    yield ex.wait(lambda: window.receipt is not None, "One Apply returns the actual batch receipt", 40)
    receipt = window.receipt
    output = Path(receipt["file"])
    same = (receipt.get("status") == "teaching_accepted" and receipt.get("loaded") is False
            and receipt.get("program_started") is False and receipt.get("sha256") == original["sha256"]
            and sha256(output.read_bytes()).hexdigest() == original["sha256"])
    ex.check("Actual receiver acknowledged the complete displayed batch without starting a machine", True, same)
    yield ex.wait(lambda: not window.apply.isEnabled(), "Duplicate batch Apply disabled", 5)
    snapshot(ex, window, "applied")
    yield from finish(ex)

    yield from begin(ex, "auto_batch_change", window)
    yield from actions.choose(window.scene, "moved")
    still_old = (window.apply.isEnabled() and window.batch.prepared is not None
                 and window.batch.prepared["revision"] == original["revision"])
    # A visual selection may last long enough for a NEW proposal to complete;
    # the invariant concerns the old revision, not readiness of the new one.
    ex.check("Moving a piece makes the previous batch unavailable", False, still_old)
    yield ex.wait(lambda: window.apply.isEnabled() and window.batch.prepared is not None,
                  "The new position automatically produces a new complete batch", 60)
    changed = window.batch.prepared
    moved_truth = layout["cases"]["moved"]
    verify_poses(changed, moved_truth)
    verify_program(changed)
    verify_fixtures(layout, "moved", window.batch.last, window.p.calibration)
    ex.check("Moved batch is a distinct trajectory revision", True, changed["sha256"] != original["sha256"])
    snapshot(ex, window, "moved")
    yield from actions.choose(window.scene, "merged")
    sequence = window.seq
    yield ex.wait(lambda: window.seq >= sequence + 3, "Merged shapes observed in fresh frames", 15)
    ex.check("Ambiguous merged pieces block the whole batch", False, window.apply.isEnabled())
    snapshot(ex, window, "ambiguous")
    yield from finish(ex)
    if hasattr(ex, "recording"):
        ex.set_host(ex.selector)
    drain = {}
    window.destroyed.connect(lambda: drain.update(result=window.drain_result))
    window.close()
    yield ex.wait(lambda: not isValid(window) or (not window.running() and not window.isVisible()),
                  "Batch processes and window drained", 15)
    ex.check("Batch shutdown confirmed by the application", "drained",
             window.drain_result if isValid(window) else drain.get("result"))
    parent.close()
    yield ex.wait(lambda: not isValid(parent) or not parent.worker.isRunning(), "Parent camera worker drained", 10)
