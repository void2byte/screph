"""Independent checks that invoke the embedded agent's unmodified public code."""
from dataclasses import asdict
from hashlib import sha256
import json
from pathlib import Path
import shutil
import sys

import cv2
import numpy as np
from PySide6.QtCore import QTimer

from application_test_lab.journeys.generated_code_runtime import run_generated_code
from application_test_lab.journeys.local_tasks import worker


def import_application(ex, workspace):
    # The embedded author consolidated the executable package under src/.
    # Do not silently import an older sibling package from the artifact root.
    module_root = workspace / "src"
    if not (module_root / "cncvision/__init__.py").is_file() or (workspace / "cncvision").exists():
        raise ValueError("Expected one canonical CNC Runtime package under src/")
    value = str(module_root)
    sys.path.insert(0, value)
    ex.defer(lambda: sys.path.remove(value) if value in sys.path else None)


def verify_processing(ex, workspace, sources, recording, processing):
    from cncvision.screph_bridge import inspect_package, run_package, connect_exchange, Receiver
    package = Path(processing["package"])
    manifest, digest = inspect_package(package)
    port = next(p["key"] for p in manifest["outputs"] if p["kind"] == "mask")
    frame = cv2.imread(processing["input"])
    mask = yield from worker(ex, lambda: run_package(package, port, frame, digest, approved=True),
                             operation="cnc.consume_screph_export", timeout_seconds=20)
    expected = np.load(processing["mask_file"], allow_pickle=False)
    x, y, w, h = processing["roi"]
    if expected.shape == mask.shape:
        equal = np.array_equal(mask, expected)
    else:
        equal = np.array_equal(mask[y:y+h, x:x+w], expected) and int(np.count_nonzero(mask)) == int(np.count_nonzero(expected))
    ex.check("Final application consumes the exact Screph mask", True, equal, matches=equal)
    batch_report = ex.output / "screph-ncstudio.json"
    nc_file = ex.output / "placed-ncstudio.ngc"
    batch_runtime = yield from run_generated_code(ex, workspace / "main.py",
        expected_digest=sources["main.py"], script_arguments=("--batch", "--image", processing["input"],
            "--profile", str(workspace / "examples/layers/profile.json"),
            "--gcode", str(workspace / "examples/pocket.ngc"), "--output", str(batch_report),
            "--screph-package", str(package), "--screph-port", port, "--allow-local-code",
            "--export-ncstudio", str(nc_file)), project_id="cnc-screph-ncstudio",
        project_revision=recording["native_turn_id"], output=ex.output / "screph-ncstudio-runtime",
        timeout_seconds=45)
    result = json.loads(batch_report.read_text(encoding="utf-8"))
    valid = result.get("passed") is True and result.get("placement_valid") is True and nc_file.is_file()
    ex.check("Screph mask to stock pose to NCStudio file", True, valid, matches=valid)
    ex.final_evidence["ncstudio_export"] = {"report": str(batch_report), "file": str(nc_file),
        "runtime": batch_runtime, "sha256": sha256(nc_file.read_bytes()).hexdigest()}
    exchange = ex.output / "screph-exchange"
    request = connect_exchange(exchange, digest, "verified-test-input", port)
    receiver = Receiver(exchange, request)
    inputs = ex.output / "companion-inputs"
    inputs.mkdir()
    shutil.copyfile(processing["input"], inputs / "input.png")
    received, pending = [], []
    timer = QTimer(ex)
    timer.setInterval(20)
    def receive():
        try:
            actual_frame, actual_mask, meta = receiver.receive()
            received.append({"sequence": meta["sequence"], "source_kind": meta["source_kind"],
                             "equal_frame": np.array_equal(frame, actual_frame),
                             "equal_mask": np.array_equal(mask, actual_mask)})
        except (ValueError, KeyError, FileNotFoundError) as error:
            pending.append(str(error))
    timer.timeout.connect(receive)
    ex.defer(timer.stop)
    def ready(session):
        timer.start()
        if False:
            yield
    evidence = yield from run_generated_code(ex, workspace / "screph_companion.py",
        expected_digest=sources["screph_companion.py"], script_arguments=(
            "--package", str(package), "--exchange", str(exchange), "--images", str(inputs),
            "--allow-local-code", "--frames", "5"), project_id="cnc-screph-companion",
        project_revision=recording["native_turn_id"], output=ex.output / "companion-runtime",
        timeout_seconds=45, on_ready=ready)
    timer.stop()
    valid = len(received) >= 2 and all(r["equal_frame"] and r["equal_mask"] for r in received)
    ex.final_evidence["screph_exchange"] = {"received": received, "transient_statuses": sorted(set(pending)),
        "runtime": evidence, "recipe_digest": digest, "port": port, "package": str(package)}
    ex.check("Run and inspect delivers fresh image results", True, valid, matches=valid)
    processing.update(port=port, recipe_digest=digest)
    return processing


def verify_gui(ex, workspace, processing=None):
    from cncvision.ui import Window
    from application_test_lab.ros_film.workflow_actions import NativeQtActions, NativePanelFocus
    from PySide6.QtCore import Qt
    from .demo import begin, finish
    window = Window(demo=True)
    ex.defer(window.close)
    window.resize(1500, 980)
    window.show()
    window.raise_()
    window.activateWindow()
    ex.panel_focus = NativePanelFocus(ex)
    actions = ex.presentation if hasattr(ex, "recording") else NativeQtActions(ex)
    if hasattr(ex, "recording"):
        window.showMaximized()
        ex.set_host(window)
    truths = json.loads((workspace / "examples/layers/ground-truth.json").read_text(encoding="utf-8"))
    rows = []
    scenes = () if ex.parameters.get("focus_screph") else (("empty", 0), ("angled", 1), ("moved_dust", 1),
                        ("partial_clamp", 1), ("strong_clamp", 1), ("ambiguous", 2))
    for name, count in scenes:
        yield from begin(ex, name, window)
        yield from actions.choose(window.scene_choice, name, role=Qt.ItemDataRole.DisplayRole)
        yield ex.wait(lambda: window.obs is not None, "Final GUI computed " + name, 20)
        obs = window.obs
        found = len(obs.candidates)
        row = {"scene": name, "candidate_count": found, "reasons": obs.reasons,
               "poses": [asdict(p) for p in obs.candidates]}
        rows.append(row)
        if name == "ambiguous":
            valid = found != 1 and window.gate.confirmed is None
        else:
            valid = found == count
        ex.check("Final GUI recognition: " + name, count, found, matches=valid)
        if count == 1:
            pose, truth = obs.candidates[0], truths[name]["poses"][0]
            error = float(np.hypot(pose.x-truth["x"], pose.y-truth["y"]))
            angle_error = abs((pose.angle-truth["angle"]+90) % 180-90)
            row.update(position_error_mm=error, angle_error_deg=angle_error)
            valid = error <= window.profile.required_error_mm and angle_error <= window.profile.required_angle_deg
            ex.check("Independent layered ground truth: " + name, "within selected tolerance", row, matches=valid)
            if name == "strong_clamp":
                observed = sum(not item["rejected"] for item in obs.clamp_diagnostics)
                expected = len(truths[name]["clamps"])
                ex.check("Four small clamps remain individually detectable", expected, observed, matches=observed == expected == 4)
            if name == "partial_clamp":
                valid = abs(pose.length-truth["length"]) < 4 and abs(pose.width-truth["width"]) < 4 and bool(obs.obstacle_mask.any())
                ex.check("Partial clamp preserves full stock dimensions", True, valid, matches=valid)
                if hasattr(ex, "recording"):
                    bar = window.tabs.tabBar()
                    for index in (2, 3, 0):
                        yield from actions.click(bar, position=lambda index=index: bar.tabRect(index).center())
                        yield ex.settle(ex.timing.result_hold)
        window.grab().save(str(ex.output / ("program-" + name + ".png")))
    if not ex.parameters.get("focus_screph"):
        from .trajectory import workflow as trajectory_workflow
        yield from trajectory_workflow(ex, window, actions)
    if processing:
        from PySide6.QtWidgets import QApplication, QFileDialog, QInputDialog, QMessageBox
        yield from finish(ex)
        yield from actions.choose(window.scene_choice, "angled", role=Qt.ItemDataRole.DisplayRole)
        yield ex.wait(lambda: window.obs is not None, "GUI returned to calibrated stock", 20)
        previous_native_dialogs = QApplication.testAttribute(Qt.ApplicationAttribute.AA_DontUseNativeDialogs)
        QApplication.setAttribute(Qt.ApplicationAttribute.AA_DontUseNativeDialogs, True)
        ex.defer(QApplication.setAttribute, Qt.ApplicationAttribute.AA_DontUseNativeDialogs, previous_native_dialogs)
        dialogs = []
        from collections import deque
        from time import monotonic
        observations = deque(maxlen=20)
        errors = deque(maxlen=10)
        window.worker.result.connect(lambda payload: observations.append({"generation": payload[0],
            "sequence": payload[4], "received": monotonic(), "kind": payload[3],
            "observed": payload[2].timestamp if payload[2] is not None else None}))
        window.worker.failed.connect(lambda message, generation: errors.append({"message": message, "generation": generation}))
        handled = set()
        dialog_timer = QTimer(ex)
        dialog_timer.setInterval(150)
        def answer_selected_package():
            dialog = QApplication.activeModalWidget()
            if dialog is None or id(dialog) in handled:
                return
            handled.add(id(dialog))
            dialogs.append(dialog.windowTitle())
            if isinstance(dialog, QFileDialog):
                dialog.setDirectory(processing["package"])
                dialog.accept()
            elif isinstance(dialog, QInputDialog):
                dialog.setTextValue(processing["port"])
                dialog.accept()
            elif isinstance(dialog, QMessageBox):
                button = dialog.button(QMessageBox.StandardButton.Yes)
                if button is not None:
                    button.click()
                else:
                    dialog.reject()
            else:
                dialog.reject()
        dialog_timer.timeout.connect(answer_selected_package)
        ex.defer(dialog_timer.stop)
        dialog_timer.start()
        yield from begin(ex, "screph", window)
        yield from actions.choose(window.recognition_choice, "Обработка Screph: схема", role=Qt.ItemDataRole.DisplayRole)
        dialog_timer.stop()
        try:
            yield ex.wait(lambda: window.obs is not None and window.gate.confirmed is not None,
                          "Actual final GUI confirms pose from the selected Screph package", 25)
        finally:
            ex.final_evidence["screph_gui_diagnostics"] = {"dialogs": dialogs, "observations": list(observations),
                "errors": list(errors), "running": window.worker.isRunning(), "generation": window.generation,
                "source": window.source_kind, "status": window.status.text()}
        valid = window.profile.recognition.get("digest") == processing["recipe_digest"] and len(window.obs.candidates) == 1
        ex.check("Final GUI selects and runs the actual Screph processing", True, valid, matches=valid)
        ex.final_evidence["program_screph_gui"] = {"dialogs": dialogs, "recognition": window.profile.recognition,
                                                   "status": window.status.text()}
        window.grab().save(str(ex.output / "program-screph.png"))
    if not ex.parameters.get("focus_screph"):
        from .height_workflow import workflow as height_workflow
        yield from height_workflow(ex, window, actions)
    yield from finish(ex)
    if hasattr(ex, "recording"):
        ex.set_host(ex.selector)
    window.stop_source()
    window.close()
    yield ex.wait(lambda: not window.worker.isRunning(), "Final application camera worker drained", 10)
    ex.final_evidence["program_gui"] = rows
