"""Real Capture entry, offline image detection/solve and whole-program admission."""
from __future__ import annotations

import hashlib
import json
from pathlib import Path
from time import monotonic
import zipfile

import cv2
import numpy as np
from PySide6.QtCore import QPoint, Qt
from PySide6.QtTest import QTest
from PIL import Image

from .base import LiveJourneyExecution

SCENARIO_ID = "camera-calibration.mono-workflow"


def _checkerboards(directory):
    """Perspective photographs of one plane; K is fixed, D is exactly zero.

    Generates pixels only. Detection and solving always use the production
    controlled worker; no precomputed observations or solver results enter it.
    """
    directory.mkdir()
    rng = np.random.default_rng(4211)
    camera = np.array(((850., 0., 640.), (0., 840., 480.), (0., 0., 1.)))
    board = np.full((700, 1000), 255, np.uint8)
    for row in range(7):
        for column in range(10):
            if (row + column) % 2 == 0:
                board[row * 100:(row + 1) * 100, column * 100:(column + 1) * 100] = 0
    physical = np.array(((-.20, -.14, 0.), (.20, -.14, 0.), (.20, .14, 0.), (-.20, .14, 0.)))
    raster = np.array(((0., 0.), (1000., 0.), (1000., 700.), (0., 700.)), np.float32)
    paths, evidence = [], []
    for index in range(15):
        for _attempt in range(100):
            rotation = rng.uniform(-.55, .55, 3)
            translation = np.array((rng.uniform(-.23, .23), rng.uniform(-.16, .16), rng.uniform(.75, 1.1)))
            corners, _ = cv2.projectPoints(physical, rotation, translation, camera, np.zeros(5))
            corners = corners.reshape(-1, 2)
            if (corners > 30).all() and (corners < (1250, 930)).all():
                break
        else:
            raise RuntimeError("Could not generate a bounded calibration target")
        homography = cv2.getPerspectiveTransform(raster, corners.astype(np.float32))
        image = cv2.warpPerspective(board, homography, (1280, 960), flags=cv2.INTER_LINEAR, borderMode=cv2.BORDER_CONSTANT, borderValue=255)
        image = cv2.GaussianBlur(image, (3, 3), .45)
        path = directory / f"checkerboard-{index:02d}.png"
        if not cv2.imwrite(str(path), image):
            raise RuntimeError("Could not write calibration fixture")
        paths.append(str(path))
        evidence.append({"path": str(path), "sha256": hashlib.sha256(path.read_bytes()).hexdigest(), "rvec": rotation.tolist(), "tvec": translation.tolist()})
    manifest = {"seed": 4211, "image_size": [1280, 960], "K": camera.tolist(), "D": [0.] * 5, "target": "9x6 inner corners; square side .04; mono units arbitrary", "images": evidence}
    (directory / "manifest.json").write_text(json.dumps(manifest, indent=2), encoding="utf-8")
    return paths, camera, manifest


class _Drain:
    """Let the existing journey cleanup wait for the production job lease."""
    def __init__(self, dialog, run):
        self.dialog, self.run = dialog, run
        self.deadline = None
        self.timed_out = False

    def cleanup_ready(self):
        if self.deadline is None:
            self.deadline = monotonic() + 30
            self.dialog.cancel_work()
        if not self.dialog.is_busy:
            return True
        self.timed_out = monotonic() >= self.deadline
        return self.timed_out

    def cleanup_evidence(self):
        return {"owner": "camera_calibration", "worker_busy": self.dialog.is_busy, "timed_out": self.timed_out}

    def require_complete(self):
        if self.dialog.is_busy or self.timed_out:
            raise RuntimeError("Calibration job did not drain before scenario restoration")
        self.dialog.close()
        from ui_common.application_shutdown import application_shutdown_barrier
        barrier = application_shutdown_barrier()
        self.run.final_evidence["shutdown_preflight"] = {"barrier": barrier.snapshot(), "active_task_descriptions": barrier.active_task_descriptions(),
            "camera_unsaved_dataset": self.dialog.has_unsaved_dataset, "camera_revision": self.dialog.session.revision,
            "camera_saved_revision": self.dialog._saved_revision, "camera_busy": self.dialog.is_busy,
            "assistant_busy": self.dialog.extensions.assistant.is_busy}


def _snapshot(run, dialog, label):
    controls = {}
    for name in ("details", "raw_confirmed", "add_files", "solve", "close_button",
                 "load_profile", "save_profile", "correct_image", "export_image"):
        control = getattr(dialog, name)
        rect = control.rect().translated(control.mapTo(dialog, QPoint(0, 0)))
        controls[name] = {"visible": control.isVisible(), "enabled": control.isEnabled(), "rect": rect.getRect()}
        if control.isVisible():
            run.check("Control inside calibration window: " + label + "/" + name, True, controls[name], matches=dialog.rect().contains(rect))
    evidence = {"size": dialog.size().toTuple(), "controls": controls}
    if run.parameters.get("screenshots", True):
        path = run.output / ("calibration-" + label + ".png")
        if not dialog.grab().save(str(path)):
            raise RuntimeError("Could not capture calibration window")
        evidence["screenshot"] = str(path)
    run.final_evidence.setdefault("windows", {})[label] = evidence


def _journey(run):
    owner = run.selector
    workspace = getattr(owner, "camera_calibration_workspace", None)
    run.check("Actual Selector composition owns calibration", True, workspace is not None, matches=workspace is not None)
    panel = workspace.source_panel
    service = owner.program_mode_transition_service
    old_mode, old_source = workspace._mode, panel.current_source_type()
    run.audit.watch("calibration_mode", lambda: workspace._mode)
    run.audit.watch("capture_source", panel.current_source_type)
    run.defer(service.transition, old_mode)
    run.defer(panel.set_source_type, old_source)
    run.defer(owner.capture_dock.setVisible, owner.capture_dock.isVisible())
    transition = service.transition("general")
    run.check("General projection admitted", True, transition.as_dict(), matches=transition.ok and workspace.admitted())
    owner.ensure_capture_ui(show=True)
    owner.capture_tabs.setCurrentWidget(owner.screen_capture_widget)
    panel.set_source_type("media_files")
    yield run.settle(.2)
    run.check("Capture source has real calibration entry", True, {"visible": panel.calibration_btn.isVisible(), "enabled": panel.calibration_btn.isEnabled()}, matches=panel.calibration_btn.isVisible() and panel.calibration_btn.isEnabled())
    QTest.mouseClick(panel.calibration_btn, Qt.MouseButton.LeftButton)
    yield run.wait(lambda: workspace.dialog is not None and workspace.dialog.isVisible(), "Capture button opens calibration")
    dialog = workspace.dialog
    drain = _Drain(dialog, run)
    run._runtime_cleanup_sessions = [drain]
    run.defer(drain.require_complete)
    run.check("Single production window starts in quick view", False, dialog.details.isChecked(), matches=not dialog.details.isChecked())
    run.check("Quick collection shows only collection actions", True,
              {key: button.isVisible() for key, (button, _) in dialog.extensions.buttons.items()},
              matches=dialog.extensions.buttons["target"][0].isVisible()
              and not any(dialog.extensions.buttons[key][0].isVisible() for key in ("compare", "validate", "publish", "recipe", "publish_geometry")))
    dialog.resize(760, 560)
    yield run.settle()
    _snapshot(run, dialog, "quick-narrow")
    dialog.resize(1060, 780)
    yield run.settle()
    _snapshot(run, dialog, "quick-normal")
    paths, known_camera, fixture = _checkerboards(run.output / "checkerboard-fixture")
    run.final_evidence["fixture"] = fixture
    dialog.raw_confirmed.setChecked(True)
    dialog.auto_select.setChecked(False)
    run.check("Offline file import enters production detection", True, dialog.add_image_paths(paths))
    run.check("Detection owns a live controlled job", True, dialog.jobs.is_running, matches=dialog.jobs.is_running)
    yield run.wait(lambda: not dialog.jobs.is_running, "Real checkerboard detection completed", 150)
    detected = sum(sample.observation is not None for sample in dialog.session.samples)
    run.check("All 15 physical board views detected", 15, {"detected": detected, "status": dialog.status.text()}, matches=detected == 15)
    run.check("Training/held-out roles ready", "11 training and 4 held-out", {"training": dialog.session.training_count, "validation": len(dialog.session.validation_ids)}, matches=dialog.session.training_count == 11 and len(dialog.session.validation_ids) == 4 and dialog.session.ready)
    identities = tuple(sample.uid for sample in dialog.session.samples)
    session = dialog.session
    QTest.mouseClick(dialog.details, Qt.MouseButton.LeftButton)
    yield run.settle()
    run.check("Details reuse exact window, session and observations", True, dialog.details.isChecked(), matches=workspace.dialog is dialog and dialog.session is session and tuple(sample.uid for sample in dialog.session.samples) == identities and dialog.details.isChecked())
    _snapshot(run, dialog, "details-normal")
    dialog.resize(760, 560)
    yield run.settle()
    _snapshot(run, dialog, "details-narrow")
    run.check("Detailed controls retain collection actions", True, dialog.extensions.buttons["compare"][0].isVisible(),
              matches=dialog.extensions.buttons["compare"][0].isVisible() and dialog.expert.isVisible())
    dialog.resize(1060, 780)
    yield run.settle()
    QTest.mouseClick(dialog.solve, Qt.MouseButton.LeftButton)
    run.check("Calculate starts real production worker", True, dialog.jobs.is_running, matches=dialog.jobs.is_running)
    blocked = service.transition("gui_automation")
    run.check("Active calibration blocks whole-program transition", "camera_calibration_operation_active", blocked.as_dict(), matches=not blocked.ok and blocked.status == "busy" and blocked.error == "camera_calibration_operation_active" and workspace._mode == "general")
    yield run.wait(lambda: not dialog.jobs.is_running, "Real calibration solving completed", 150)
    profile = dialog._profile
    run.check("Solver publishes a verified profile", True, {"profile": profile is not None, "status": dialog.status.text()}, matches=profile is not None and bool(dialog.session.profile_path))
    report = profile.report
    camera = np.asarray(profile.K)
    focal_error = float(np.max(np.abs(camera.diagonal()[:2] / known_camera.diagonal()[:2] - 1)))
    run.check("Image-derived calibration agrees with known camera", "focal relative error <5%; held-out RMS <1 px", {"focal_relative_error": focal_error, "training_rms": report.training_rms, "heldout_rms": report.heldout_rms}, matches=focal_error < .05 and report.heldout_rms is not None and report.heldout_rms < 1.0)
    diagnostics = dialog.diagnostics.report
    run.check("Solve publishes independent linked error maps", True,
              {"views": len(diagnostics.get("views", ())), "visible": dialog.diagnostics.isVisible(),
               "training_points": diagnostics.get("training", {}).get("points"),
               "held_out_points": diagnostics.get("held_out", {}).get("points")},
              matches=diagnostics.get("profile_digest") == profile.digest
              and len(diagnostics.get("views", ())) == 15 and dialog.diagnostics.isVisible()
              and diagnostics["training"]["points"] == 11 * 54
              and diagnostics["held_out"]["points"] == 4 * 54)
    plot = dialog.diagnostics.plot
    dialog.tabs.widget(1).ensureWidgetVisible(plot)
    yield run.settle()
    QTest.keyClick(plot, Qt.Key.Key_Home)
    yield run.settle()
    run.check("Error graph opens matching raw frame with residual vectors", True,
              {"tab": dialog.tabs.currentIndex(), "selected": dialog.diagnostics.selected_view()},
              matches=dialog.tabs.currentIndex() == 0
              and dialog.preview._vector_data is not None
              and dialog.preview._vector_data["uid"] == diagnostics["views"][0]["uid"])
    _snapshot(run, dialog, "linked-residuals")
    dialog.tabs.setCurrentIndex(1)
    dialog.tabs.widget(1).verticalScrollBar().setValue(0)
    yield run.settle()
    from camera_calibration.persistence import load_profile, profile_from_dict, save_profile
    from camera_calibration.application.exports import RECIPE_KEY

    retained_profile = run.output / "calibration-profile.json"
    save_profile(retained_profile, profile)
    run.check("Standalone profile artifact retains exact solver result", profile.digest, load_profile(retained_profile).digest, matches=load_profile(retained_profile) == profile)
    run.final_evidence["profile"] = {"path": str(retained_profile), "digest": profile.digest, "K": profile.K, "D": profile.D, "training_ids": report.training_ids, "validation_ids": report.validation_ids, "training_rms": report.training_rms, "heldout_rms": report.heldout_rms, "warnings": report.warnings}
    _snapshot(run, dialog, "result")
    QTest.mouseClick(dialog.details, Qt.MouseButton.LeftButton)
    yield run.settle()
    _snapshot(run, dialog, "result-simple")
    run.check("Simple report hides expert grids but keeps error and coverage", True,
              {"table": dialog.diagnostics.table.isVisible(),
               "maps": [dialog.diagnostics.maps.isTabVisible(i) for i in range(4)]},
              matches=not dialog.diagnostics.table.isVisible()
              and all(dialog.diagnostics.maps.isTabVisible(i) for i in (0, 1))
              and not any(dialog.diagnostics.maps.isTabVisible(i) for i in (2, 3)))
    run.check("Simple result keeps publication and correction controls", True,
              {"publish": dialog.extensions.buttons["publish"][0].isVisible(), "correct": dialog.correct_image.isVisible(), "same_profile": dialog._profile is profile},
              matches=dialog.extensions.buttons["publish"][0].isVisible() and dialog.correct_image.isVisible()
              and not dialog.result_details.isVisible() and dialog._profile is profile and not dialog.solve.isVisible())
    archive_path = run.output / "calibration-dataset.zip"
    started = dialog.save_dataset_path(archive_path)
    run.check("Save dataset starts production publication", True, started, matches=started and dialog.jobs.is_running)
    yield run.wait(lambda: not dialog.jobs.is_running, "Real portable dataset save completed", 150)
    run.check("Saved dataset clears accepted-draft exit warning", True, {"archive_exists": archive_path.is_file(), "unsaved": dialog.has_unsaved_dataset, "status": dialog.status.text()}, matches=archive_path.is_file() and not dialog.has_unsaved_dataset)
    with zipfile.ZipFile(archive_path) as archive:
        saved_manifest = json.loads(archive.read("manifest.json"))
        saved_ids = tuple(item["uid"] for item in saved_manifest["items"])
        member_count = len(archive.infolist())
    run.check("Portable archive retains all samples and visible roles", identities, saved_ids, matches=saved_ids == identities and member_count == 31 and sum(item["role"] == "validation" for item in saved_manifest["items"]) == 4)
    run.final_evidence["dataset"] = {"path": str(archive_path), "sha256": hashlib.sha256(archive_path.read_bytes()).hexdigest(), "member_count": member_count, "samples": len(saved_ids)}
    started = dialog._start("undistort", {"profile_path": dialog.session.profile_path, "image_path": paths[0]})
    run.check("Raw snapshot correction starts production consumer", True, started, matches=started and dialog.jobs.is_running)
    yield run.wait(lambda: not dialog.jobs.is_running, "Real undistortion completed", 150)
    run.check("Correction binds the exact optical profile", profile.digest, {"corrected": bool(dialog._corrected_path), "digest": dialog._corrected_profile_digest, "status": dialog.status.text()}, matches=bool(dialog._corrected_path) and dialog._corrected_profile_digest == profile.digest and dialog.corrected_preview.isVisible())
    export_path = run.output / "undistorted.png"
    started = dialog._start("export_image", {"image_path": dialog._corrected_path, "profile_path": dialog.session.profile_path, "path": str(export_path)})
    run.check("Corrected PNG export starts production publication", True, started, matches=started and dialog.jobs.is_running)
    yield run.wait(lambda: not dialog.jobs.is_running, "Real corrected PNG publication completed", 150)
    run.check("Corrected image artifact exists", True, {"exists": export_path.is_file(), "status": dialog.status.text()}, matches=export_path.is_file())
    with Image.open(export_path) as exported:
        recipe = json.loads(exported.info[RECIPE_KEY])
        exported_size = exported.size
        output_digest = hashlib.sha256(exported.convert("RGB").tobytes()).hexdigest()
    optical = recipe["optical_recipe"]
    embedded = profile_from_dict(optical["profile"])
    run.check("Export embeds exact profile, output geometry and pixel digest", True, {"profile_digest": embedded.digest, "size": exported_size, "output_rgb_sha256": output_digest}, matches=embedded == profile and exported_size == profile.image_size and recipe["output_rgb_sha256"] == output_digest and recipe["input_space"] == "raw" and recipe["output_space"] == "undistorted" and optical["raw_from_input"] == np.eye(3).tolist() and recipe["receipt"]["recipe_digest"] == optical["digest"])
    original_digest = hashlib.sha256(Path(paths[0]).read_bytes()).hexdigest()
    run.check("Correction preserved original fixture pixels", fixture["images"][0]["sha256"], original_digest, matches=original_digest == fixture["images"][0]["sha256"])
    run.final_evidence["corrected_image"] = {"path": str(export_path), "profile_digest": embedded.digest, "output_rgb_sha256": output_digest, "image_size": exported_size}
    yield run.settle()
    _snapshot(run, dialog, "result-corrected")
    from .camera_calibration_advanced import extended_workflow
    yield from extended_workflow(run, dialog, profile)
    hidden = service.transition("gui_automation")
    yield run.settle()
    run.check("GUI Automation hides entry and retained window", True, hidden.as_dict(), matches=hidden.ok and not panel.calibration_row.isVisible() and not dialog.isVisible())
    run.check("GUI Automation rejects workspace open", False, workspace.open(), matches=not workspace.admitted() and not dialog.isVisible())
    restored = service.transition("general")
    run.check("General restores calibration admission", True, restored.as_dict(), matches=restored.ok and workspace.open())
    yield run.settle()
    run.check("Reopened exact window retains draft and profile", True, tuple(sample.uid for sample in dialog.session.samples), matches=workspace.dialog is dialog and dialog.session is session and tuple(sample.uid for sample in dialog.session.samples) == identities and dialog._profile.digest == profile.digest)
    run.check("Selecting and reopening profiles preserves the saved dataset state", False,
              {"unsaved": dialog.has_unsaved_dataset, "revision": dialog.session.revision, "saved_revision": dialog._saved_revision},
              matches=not dialog.has_unsaved_dataset)


def create_execution(context, *, parameters, parent=None):
    return LiveJourneyExecution(context, scenario_id=SCENARIO_ID, parameters=parameters, journey=_journey, parent=parent, prepare=False, manage_canvas=False)
