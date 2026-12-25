"""Real extended calibration controls, paired pixels and canonical project reload."""
import hashlib
import json
from pathlib import Path
from unittest.mock import patch

import cv2
import numpy as np
from PIL import Image
from PySide6.QtCore import QPoint, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QFileDialog, QFormLayout, QScrollArea

from camera_calibration.domain.profile import create_external_profile
from vision.calibration.advanced_geometry import CameraGeometry, pose_matrix

from .save_context import preserve_save_context


def stereo_pixels(directory):
    """Seeded pixels only; production detection establishes point identities."""
    left, right = directory / "left", directory / "right"
    left.mkdir(parents=True)
    right.mkdir()
    camera = np.array(((850., 0., 640.), (0., 840., 480.), (0., 0., 1.)))
    board = np.full((700, 1000), 255, np.uint8)
    for row in range(7):
        for column in range(10):
            if (row + column) % 2 == 0:
                board[row*100:(row+1)*100, column*100:(column+1)*100] = 0
    objects = np.array(((-200., -140., 0.), (200., -140., 0.), (200., 140., 0.), (-200., 140., 0.)))
    raster = np.array(((0., 0.), (1000., 0.), (1000., 700.), (0., 700.)), np.float32)
    relative = pose_matrix([.003, -.015, .002, -110., .5, 1.])
    rng = np.random.default_rng(90115)
    evidence = []
    for index in range(10):
        for _ in range(100):
            pose = pose_matrix([*rng.uniform(-.4, .4, 3), rng.uniform(-120, 120), rng.uniform(-80, 80), rng.uniform(850, 1100)])
            corners = []
            for transform in (pose, relative @ pose):
                rotation, _ = cv2.Rodrigues(transform[:3, :3])
                points, _ = cv2.projectPoints(objects, rotation, transform[:3, 3], camera, np.zeros(5))
                corners.append(points.reshape(-1, 2))
            if all((points > 30).all() and (points < (1250, 930)).all() for points in corners):
                break
        else:
            raise RuntimeError("Stereo fixture target cannot fit both raw rasters")
        images = []
        for folder, pixels in zip((left, right), corners):
            matrix = cv2.getPerspectiveTransform(raster, pixels.astype(np.float32))
            image = cv2.warpPerspective(board, matrix, (1280, 960), flags=cv2.INTER_LINEAR, borderValue=255)
            image = cv2.GaussianBlur(image, (3, 3), .45)
            path = folder / f"pair-{index:03d}.png"
            if not cv2.imwrite(str(path), image):
                raise RuntimeError("Could not write stereo fixture")
            images.append({"path": str(path), "sha256": hashlib.sha256(path.read_bytes()).hexdigest()})
        evidence.append({"images": images, "T_left_from_board": pose.tolist()})
    manifest = {"seed": 90115, "units": "mm", "K": camera.tolist(), "D": [0.]*5, "image_size": [1280, 960],
                "target": {"kind": "checkerboard", "columns": 9, "rows": 6, "square_size": 40., "metric": True},
                "T_right_from_left": relative.tolist(), "pairs": evidence,
                "qualification_scope": "synthetic paired image pipeline; no physical camera or timestamp qualification"}
    (directory / "manifest.json").write_text(json.dumps(manifest, indent=2), encoding="utf-8")
    return left, right, manifest


def _show_tab(dialog, widget):
    for index in range(dialog.tabs.count()):
        page = dialog.tabs.widget(index)
        if page is widget or isinstance(page, QScrollArea) and page.widget() is widget:
            dialog.tabs.setCurrentIndex(index)
            return page
    raise RuntimeError("Calibration module is absent from actual owner tabs")


def _click(dialog, control):
    if not control.isVisible() or not control.isEnabled():
        raise RuntimeError("Calibration action is not visible and enabled: " + control.objectName())
    current = control.parentWidget()
    while current is not None:
        if isinstance(current, QScrollArea):
            current.ensureWidgetVisible(control)
        current = current.parentWidget()
    QTest.mouseClick(control, Qt.MouseButton.LeftButton)


def _snapshot(run, dialog, label, controls):
    visible = {}
    for control in controls:
        rect = control.rect().translated(control.mapTo(dialog, QPoint(0, 0)))
        visible[control.objectName()] = {"enabled": control.isEnabled(), "visible": control.isVisible(),
                                         "accessible_name": control.accessibleName(), "rect": rect.getRect()}
    evidence = {"size": dialog.size().toTuple(), "controls": visible}
    if run.parameters.get("screenshots", True):
        path = run.output / ("calibration-" + label + ".png")
        if not dialog.grab().save(str(path)):
            raise RuntimeError("Could not capture advanced calibration UI")
        evidence["screenshot"] = str(path)
    run.final_evidence.setdefault("windows", {})[label] = evidence


def extended_workflow(run, dialog, solved_profile):
    """Exercises real owner actions; all external hardware/model gates stay closed."""
    extensions = dialog.extensions
    service = extensions.service
    run.check("Canonical project library exists", True, service is not None, matches=service is not None)
    preserve_save_context(run)
    from screen_selector.selector.application.undo.canvas_project_state import capture_canvas_project_state, restore_canvas_project_state
    snapshot = capture_canvas_project_state(run.canvas)
    run.defer(restore_canvas_project_state, run.canvas, snapshot)
    run.audit.watch("camera_calibration_library", service.snapshot)
    dialog.tabs.setCurrentIndex(0)
    target_path = run.output / "print-target.png"
    with patch.object(QFileDialog, "getSaveFileName", return_value=(str(target_path), "PNG")):
        _click(dialog, extensions.buttons["target"][0])
    run.check("Target generation enters actual worker", True, dialog.jobs.is_running, matches=dialog.jobs.is_running)
    yield run.wait(lambda: not dialog.jobs.is_running, "Actual print target publication completed", 150)
    with Image.open(target_path) as image:
        metadata = json.loads(image.info["screph.calibration.target"])
        pixels_digest = hashlib.sha256(image.convert("L").tobytes()).hexdigest()
    from dataclasses import asdict
    from vision.calibration.target_documents import import_target_document
    definition = import_target_document(target_path)
    run.check("Printable target round-trips its exact design definition", True, metadata,
              matches=metadata["schema"] == "screph.calibration-target.v2"
              and definition["target"] == asdict(dialog.session.target))
    run.final_evidence["print_target"] = {"path": str(target_path), "metadata": metadata,
                                         "rendered_pixels_sha256": pixels_digest}
    dialog.tabs.setCurrentIndex(1)
    _click(dialog, extensions.buttons["publish"][0])
    run.check("Visible publication inserts exact solved profile", solved_profile.digest, [p.digest for p in service.library.profiles],
              matches=any(p == solved_profile for p in service.library.profiles))
    yield run.settle()
    _show_tab(dialog, extensions.library)
    dialog.resize(760, 700)
    _snapshot(run, dialog, "library-narrow", [extensions.library.profiles, extensions.library.bind_button])
    advanced = extensions.advanced
    _show_tab(dialog, advanced)
    advanced.tabs.setCurrentIndex(0)
    advanced.use_lens.setChecked(True)
    advanced.maximum_height.setValue(20)
    camera = CameraGeometry.from_profile(solved_profile)
    plane_pose = pose_matrix([.12, -.08, .02, -50, -40, 650])
    training = np.array(((0.,0.,0.), (100.,0.,0.), (100.,80.,0.), (0.,80.,0.)))
    controls = np.array(((20.,20.,0.), (80.,20.,0.), (50.,60.,0.)))
    for points, held in ((training, False), (controls, True)):
        for pixels, point in zip(camera.project(points, plane_pose), points):
            advanced.add_plane_point(held, (*pixels, *point[:2]))
    _click(dialog, advanced.solve_plane)
    run.check("Plane form starts bounded worker", True, advanced.is_busy, matches=advanced.is_busy)
    yield run.wait(lambda: not advanced.is_busy, "Actual plane form solve completed", 150)
    plane = advanced._artifact
    run.check("Plane independent controls qualify a known-height metric domain", True, {"artifact": plane, "status": advanced.status.text()},
              matches=plane is not None and plane["task"] == "plane" and plane["result"]["qualified"] and plane["result"]["height_range_mm"] == [0.,20.])
    pixels = camera.project(controls[:2], plane_pose).ravel()
    for control, value in zip(advanced.measure_points, pixels):
        control.setValue(value)
    _click(dialog, advanced.measure)
    measured = float(advanced.status.text().rsplit(":", 1)[-1].split()[0])
    run.check("Visible plane measurement returns 60 mm", "60 mm ±0.01", advanced.status.text(), matches=abs(measured - 60) < .01)
    _snapshot(run, dialog, "plane-narrow", [advanced.points, advanced.solve_plane, advanced.measure])
    plane_path = run.output / "plane-calibration.json"
    with patch.object(QFileDialog, "getSaveFileName", return_value=(str(plane_path), "JSON")):
        _click(dialog, advanced.save)
    yield run.wait(lambda: not advanced.is_busy, "Actual plane exact-version export completed", 150)
    from camera_calibration.application.advanced import advanced_from_dict
    run.check("Saved plane readback keeps exact immutable result", plane["digest"], advanced_from_dict(json.loads(plane_path.read_text(encoding="utf-8")))["digest"])
    _click(dialog, extensions.buttons["publish_geometry"][0])
    run.check("Visible geometry publication preserves exact plane", plane["digest"], [item["digest"] for item in service.library.advanced_artifacts],
              matches=any(item["digest"] == plane["digest"] for item in service.library.advanced_artifacts))
    left, right, manifest = stereo_pixels(run.output / "stereo-fixture")
    digest = hashlib.sha256(json.dumps(manifest, sort_keys=True).encode()).hexdigest()
    profiles = [create_external_profile(name="Test Lab " + side, model="pinhole_brown5", image_size=manifest["image_size"],
                                       K=manifest["K"], D=manifest["D"], format_name="seeded-synthetic-fixture", format_version="1",
                                       source_sha256=digest, camera_label=side) for side in ("left", "right")]
    for profile in profiles:
        service.publish(profile)
    advanced.set_profiles(service.library.profiles)
    setup = advanced.stereo_setup
    for combo, profile in zip((setup.left_profile, setup.right_profile), profiles):
        combo.setCurrentIndex(next(index for index in range(combo.count()) if combo.itemData(index).digest == profile.digest))
    advanced.tabs.setCurrentIndex(2)
    setup.left_folder.setText(str(left))
    setup.right_folder.setText(str(right))
    setup.kind.setCurrentIndex(setup.kind.findData("checkerboard"))
    setup.columns.setValue(9)
    setup.rows.setValue(6)
    setup.square.setValue(40)
    for control in (setup.metric_confirmed, setup.raw_confirmed, setup.static_confirmed):
        control.setChecked(True)
    setup.protocol.setText("Synthetic fixture: one common fixed target pose generates each left/right pair; poses change between pairs")
    _click(dialog, setup.match)
    yield run.wait(lambda: not advanced.is_busy, "Bounded folder matching completed", 150)
    run.check("Visible folder matcher assigns eight training and two controls", 10, setup.table.rowCount(), matches=setup.table.rowCount() == 10)
    _snapshot(run, dialog, "stereo-folders-narrow", [setup.table, setup.solve, setup.static_confirmed])
    _click(dialog, setup.solve)
    run.check("Folder stereo submits real image detection and solve", True, advanced.is_busy, matches=advanced.is_busy)
    yield run.wait(lambda: not advanced.is_busy, "Actual paired raw-image stereo solve completed", 150)
    stereo = advanced._artifact
    expected_baseline = float(np.linalg.norm(np.array(manifest["T_right_from_left"])[:3, 3]))
    run.check("Independent image pairs qualify recovered stereo baseline", "<2 mm baseline error and qualified controls", {"artifact": stereo, "status": advanced.status.text()},
              matches=stereo is not None and stereo["task"] == "stereo" and stereo["result"]["qualified"] and abs(stereo["result"]["baseline_mm"] - expected_baseline) < 2)
    advanced.pair_id.setText("pair-009")
    _click(dialog, advanced.rectify)
    run.check("Rectification is a production worker job", True, advanced.is_busy, matches=advanced.is_busy)
    yield run.wait(lambda: not advanced.is_busy, "Actual paired rectification completed", 150)
    run.check("Paired rectification presents retained preview", True, advanced.preview.isVisible(), matches=advanced.preview.isVisible() and not advanced.preview.pixmap().isNull())
    _snapshot(run, dialog, "stereo-rectification-narrow", [advanced.rectify, advanced.preview])
    _click(dialog, extensions.buttons["publish_geometry"][0])
    run.check("Visible geometry publication preserves exact stereo", stereo["digest"], [item["digest"] for item in service.library.advanced_artifacts],
              matches=any(item["digest"] == stereo["digest"] for item in service.library.advanced_artifacts))
    stereo_path = run.output / "stereo-calibration.json"
    with patch.object(QFileDialog, "getSaveFileName", return_value=(str(stereo_path), "JSON")):
        _click(dialog, advanced.save)
    yield run.wait(lambda: not advanced.is_busy, "Actual stereo exact-version export completed", 150)
    run.check("Stereo export retains exact immutable result", stereo["digest"], advanced_from_dict(json.loads(stereo_path.read_text(encoding="utf-8")))["digest"])
    expected = service.snapshot()
    project_path = run.output / "calibration-project.json"
    saved = run.canvas.data_manager.save_annotations(str(project_path), project_name="Calibration qualification")
    run.check("Canonical save accepts optical and advanced library contents", True, saved, matches=saved and project_path.is_file())
    payload = json.loads(project_path.read_text(encoding="utf-8"))
    run.check("Canonical descriptor contains exact library reflection", expected, payload.get("camera_calibration_library"), matches=payload.get("camera_calibration_library") == expected)
    run.canvas.load_project(project_path)
    yield run.settle(.3)
    run.check("Real project reopen restores exact optical and advanced revisions", expected, service.snapshot(), matches=service.snapshot() == expected)
    _show_tab(dialog, extensions.library)
    _snapshot(run, dialog, "library-reopened-narrow", [extensions.library.profiles, extensions.library.bind_button])
    _show_tab(dialog, extensions.assistant)
    yield run.settle()
    _snapshot(run, dialog, "assistant-narrow", [extensions.assistant])
    _show_tab(dialog, advanced)
    for task, page in (("rig", advanced.guided_rig), ("robot", advanced.guided_robot), ("imu", advanced.guided_imu)):
        advanced.tabs.setCurrentWidget(page)
        yield run.settle()
        run.check("Guided " + task + " starts at its form without another task's result", True,
                  {"scroll": extensions.advanced_scroll.verticalScrollBar().value(),
                   "result": advanced.current_result_available,
                   "preview": advanced.preview.isVisible(),
                   "publication": extensions.buttons["publish_geometry"][0].isVisible()},
                  matches=extensions.advanced_scroll.verticalScrollBar().value() == 0
                  and not advanced.current_result_available and not advanced.preview.isVisible()
                  and not extensions.buttons["publish_geometry"][0].isVisible())
        form_page = page.preparation if task == "imu" else page
        labels = []
        for row in range(form_page.form.rowCount()):
            item = form_page.form.itemAt(row, QFormLayout.ItemRole.LabelRole)
            if item and item.widget() and item.widget().isVisible():
                label = item.widget()
                labels.append({"text": label.text(), "height": label.height(),
                               "required": label.heightForWidth(label.width()),
                               "width": label.width(),
                               "preferred_width": min(label.fontMetrics().horizontalAdvance(label.text()),
                                                      form_page.form.contentsRect().width())})
        run.check("Guided " + task + " form labels fit their text", "unclipped labels", labels,
                  matches=bool(labels) and all(item["height"] >= item["required"]
                      and item["width"] >= item["preferred_width"] - 2 for item in labels))
        gaps = [caption.mapTo(form_page, QPoint()).x()
                - checkbox.mapTo(form_page, QPoint(checkbox.width(), 0)).x()
                for checkbox, caption, _ in form_page._checks if checkbox.isVisible()]
        if gaps:
            run.check("Guided " + task + " confirmations keep caption beside checkbox", "adjacent captions", gaps,
                      matches=all(0 <= gap <= 2 * form_page.fontMetrics().height() for gap in gaps))
        _snapshot(run, dialog, "guided-" + task + "-narrow", [page])
    run.final_evidence["advanced"] = {"plane_path": str(plane_path), "plane_digest": plane["digest"], "stereo_path": str(stereo_path),
                                      "stereo_digest": stereo["digest"], "baseline_mm": stereo["result"]["baseline_mm"],
                                      "fixture": manifest, "project_path": str(project_path), "library": expected,
                                      "external_gates": "No hardware, robot motion, installed Kalibr or LLM requests"}
    dialog.resize(1060, 780)
    dialog.tabs.setCurrentIndex(0)
