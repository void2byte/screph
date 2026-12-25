"""Present universal optical calibration; table calibration has a separate route."""
from hashlib import sha256
import json
from pathlib import Path
from unittest.mock import patch
import numpy as np
import cv2
from PySide6.QtCore import Qt
from PySide6.QtGui import QImage
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QFileDialog

from application_test_lab.journeys.camera_calibration import _checkerboards, _Drain
from .demo import begin, finish


def fixtures(directory):
    """Known target poses on a neutral background without machine imagery."""
    paths, camera, fixture = _checkerboards(directory)
    rng = np.random.default_rng(164817)
    background = np.broadcast_to(np.linspace(176., 192., 1280)[None, :, None], (960, 1280, 3)).copy()
    background += rng.normal(0., .5, (960, 1280, 1))
    background = background.astype(np.float32)
    physical = np.array(((-.20, -.14, 0.), (.20, -.14, 0.), (.20, .14, 0.), (-.20, .14, 0.)))
    illumination = np.linspace(.95, 1., 1280, dtype=np.float32)[None, :, None]
    for row in fixture["images"]:
        path = Path(row["path"])
        target = cv2.imread(str(path)).astype(np.float32) * illumination
        corners, _ = cv2.projectPoints(physical, np.asarray(row["rvec"]), np.asarray(row["tvec"]), camera, np.zeros(5))
        mask = np.zeros((960, 1280), np.uint8)
        cv2.fillConvexPoly(mask, np.rint(corners.reshape(-1, 2)).astype(np.int32), 255, cv2.LINE_AA)
        shadow = cv2.warpAffine(mask, np.float32(((1, 0, 5), (0, 1, 6))), (1280, 960))
        shadow = cv2.GaussianBlur(shadow, (15, 15), 4).astype(np.float32)[:, :, None] / 255
        alpha = mask.astype(np.float32)[:, :, None] / 255
        pixels = np.clip(target * alpha + background * (1-.18*shadow) * (1-alpha), 0, 255).astype(np.uint8)
        if not cv2.imwrite(str(path), pixels):
            raise RuntimeError("Cannot save composed calibration image")
        row["sha256"] = sha256(path.read_bytes()).hexdigest()
    fixture.update(background_sha256=sha256(background.tobytes()).hexdigest(),
                   composition="Exact projected checkerboard; neutral grey background, synthetic illumination and paper shadow; no machine assets",
                   target="9x6 inner corners; square 40 mm; projected poses expressed in metres")
    (directory / "manifest.json").write_text(json.dumps(fixture, indent=2), encoding="utf-8")
    return paths, camera, fixture


def click(ex, control, position=None):
    if hasattr(ex, "recording"):
        yield from ex.presentation.click(control, position=(lambda: position) if position is not None else None)
    else:
        QTest.mouseClick(control, Qt.MouseButton.LeftButton, pos=position or control.rect().center())
        yield ex.settle()


def reveal(dialog, control):
    from PySide6.QtWidgets import QScrollArea
    parent = control.parentWidget()
    while parent is not None:
        if isinstance(parent, QScrollArea):
            parent.ensureWidgetVisible(control)
        parent = parent.parentWidget()


def select_sample(ex, dialog, sample, *, held_out=False):
    """Select an existing real table row briskly during its narration cue."""
    row = next(index for index, entry in enumerate(dialog.session.samples) if entry.uid == sample.uid)
    previous = dialog.preview.raw_item.pixmap().toImage().convertToFormat(QImage.Format.Format_RGBA8888)
    previous_sha = sha256(bytes(previous.constBits())).hexdigest()
    item = dialog.table.item(row, 0)
    dialog.table.scrollToItem(item)
    yield ex.settle()
    presentation = getattr(ex, "presentation", None) if hasattr(ex, "recording") else None
    timing = presentation.timing if presentation is not None else None
    if presentation is not None:
        presentation.timing = timing.for_field_entry()
    try:
        yield from click(ex, dialog.table.viewport(), dialog.table.visualItemRect(item).center())
        selected = dialog.session.samples[dialog.table.currentRow()]
        role = dialog.table.cellWidget(dialog.table.currentRow(), 1)
        ex.check("Illustrated calibration sample identity", sample.uid, selected.uid)
        ex.check("Illustrated calibration sample role", sample.role, role.currentData())
        if held_out:
            ex.check("Illustrated frame is independently held out", True,
                     selected.uid in dialog.session.validation_ids and role.currentData() == "validation")
        displayed = dialog.preview.raw_item.pixmap().toImage().convertToFormat(QImage.Format.Format_RGBA8888)
        source = QImage(str(sample.preview_path)).convertToFormat(QImage.Format.Format_RGBA8888)
        ex.check("Selected calibration image is actually displayed", True, displayed == source)
        preview_sha = sha256(bytes(displayed.constBits())).hexdigest()
        ex.check("Illustrated calibration frame changed", True, preview_sha != previous_sha)
        current = getattr(ex, "demo_scene", None)
        ex.final_evidence.setdefault("calibration_frame_illustrations", []).append({
            "scene": current["id"] if current else "functional", "sample_uid": selected.uid,
            "sample_name": selected.name, "role": role.currentData(),
            "held_out": selected.uid in dialog.session.validation_ids,
            "source_sha256": sha256(Path(sample.preview_path).read_bytes()).hexdigest(),
            "preview_sha256": preview_sha, "previous_preview_sha256": previous_sha,
            "preview_changed": preview_sha != previous_sha, "preview_matches_source": displayed == source,
            "audio_busy": bool(ex.demo_narration.busy) if current else False,
            "at_s": ex.clock.elapsed() - current["start"] if current else None})
        from .presentation import point
        if held_out:
            yield from point(ex, role)
        yield from point(ex, dialog.preview)
    finally:
        if presentation is not None:
            presentation.timing = timing


def workflow(ex):
    owner = ex.selector
    workspace = owner.camera_calibration_workspace
    panel = workspace.source_panel
    service = owner.program_mode_transition_service
    old_mode, old_source = workspace._mode, panel.current_source_type()
    ex.audit.watch("calibration_mode", lambda: workspace._mode)
    ex.audit.watch("calibration_source", panel.current_source_type)
    ex.defer(service.transition, old_mode)
    ex.defer(panel.set_source_type, old_source)
    ex.defer(owner.capture_dock.setVisible, owner.capture_dock.isVisible())
    result = service.transition("general")
    ex.check("General calibration admission", True, result.ok, matches=result.ok)
    owner.ensure_capture_ui(show=True)
    owner.capture_tabs.setCurrentWidget(owner.screen_capture_widget)
    panel.set_source_type("media_files")
    yield ex.settle()
    yield from click(ex, panel.calibration_btn)
    yield ex.wait(lambda: workspace.dialog is not None and workspace.dialog.isVisible(), "Real Screph camera calibration window", 15)
    dialog = workspace.dialog
    drain = _Drain(dialog, ex)
    ex._runtime_cleanup_sessions = [drain]
    ex.defer(drain.require_complete)
    if hasattr(ex, "recording"):
        dialog.showMaximized()
        ex.set_host(dialog)
    else:
        dialog.resize(1500, 980)
    yield ex.settle()
    if ex.parameters.get("table_only"):
        from .table_calibration import workflow as table_workflow
        yield from table_workflow(ex, dialog)
        if hasattr(ex, "recording"):
            ex.set_host(owner)
        dialog.close()
        return
    paths, known_camera, fixture = fixtures(ex.output / "calibration-inputs")
    fixture["qualification"] = "synthetic rendered camera; not physical camera accuracy"
    ex.final_evidence["calibration_fixture"] = fixture
    if not dialog.details.isChecked():
        yield from click(ex, dialog.details)
    dialog.columns.setValue(9)
    dialog.rows.setValue(6)
    dialog.metric_enabled.setChecked(True)
    dialog.square_size.setValue(40)
    dialog.camera_name.setText("Synthetic calibration example — 1280×960")
    dialog.raw_confirmed.setChecked(True)
    dialog.auto_select.setChecked(False)
    reveal(dialog, dialog.add_files)
    with patch.object(QFileDialog, "getOpenFileNames", return_value=(paths, "PNG")):
        yield from click(ex, dialog.add_files)
    yield ex.wait(lambda: not dialog.jobs.is_running, "Calibration target detection completed", 150)
    detected = sum(sample.observation is not None for sample in dialog.session.samples)
    ex.check("15 image-derived calibration observations", 15, detected, matches=detected == 15)
    roles = (dialog.session.training_count, len(dialog.session.validation_ids))
    ex.check("Separate fitting and independent validation frames", (11, 4), roles, matches=roles == (11, 4))
    dialog.table.setCurrentCell(0, 0)
    from .presentation import show, cue_at
    yield from show(ex, "calibration_geometry", dialog, [dialog.columns, dialog.rows, dialog.square_size])
    yield from begin(ex, "calibration_frames", dialog, target=dialog.table)
    for fraction, row in ((.08, 5), (.52, 9)):
        yield from cue_at(ex, fraction)
        yield from select_sample(ex, dialog, dialog.session.samples[row])
    yield from finish(ex)
    held_out = next(sample for sample in dialog.session.samples if sample.uid in dialog.session.validation_ids)
    yield from begin(ex, "calibration_holdout", dialog, target=dialog.table)
    yield from cue_at(ex, .08)
    yield from select_sample(ex, dialog, held_out, held_out=True)
    yield from finish(ex)
    dialog.grab().save(str(ex.output / "calibration-inputs.png"))
    reveal(dialog, dialog.solve)
    yield from begin(ex, "calibration_solve", dialog, target=dialog.solve)
    yield from click(ex, dialog.solve)
    yield ex.wait(lambda: not dialog.jobs.is_running, "Real camera optical calibration completed", 150)
    profile = dialog._profile
    ex.check("Solved optical profile exists", True, profile is not None, matches=profile is not None)
    focal_error = float(np.max(np.abs(np.diag(profile.K)[:2] / np.diag(known_camera)[:2] - 1)))
    ex.check("Synthetic camera recovered from image detections", "focal <5%, holdout <1 px",
             {"focal_relative_error": focal_error, "heldout_rms": profile.report.heldout_rms},
             matches=focal_error < .05 and profile.report.heldout_rms is not None and profile.report.heldout_rms < 1)
    yield from finish(ex)
    dialog.tabs.setCurrentIndex(1)
    dialog.tabs.widget(1).verticalScrollBar().setValue(0)
    yield ex.settle()
    yield from show(ex, "calibration_result", dialog, [dialog.result_summary, dialog.diagnostics.plot])
    target = ex.output / "camera-profile.json"
    reveal(dialog, dialog.save_profile)
    yield from begin(ex, "calibration_save", dialog, target=dialog.save_profile)
    with patch.object(QFileDialog, "getSaveFileName", return_value=(str(target), "JSON")):
        yield from click(ex, dialog.save_profile)
    from camera_calibration.persistence import load_profile
    ex.check("Exported exact camera profile", profile.digest, load_profile(target).digest)
    yield from finish(ex)
    archive = ex.output / "camera-observations.zip"
    started = dialog.save_dataset_path(archive)
    ex.check("Calibration dataset publication started", True, started, matches=started)
    yield ex.wait(lambda: not dialog.jobs.is_running, "Portable calibration observations saved", 150)
    ex.check("Calibration dataset saved without pending draft", True, archive.is_file() and not dialog.has_unsaved_dataset,
             matches=archive.is_file() and not dialog.has_unsaved_dataset)
    dialog.grab().save(str(ex.output / "calibration-optics.png"))
    ex.final_evidence["camera_calibration"] = {"profile": str(target), "dataset": str(archive),
        "profile_digest": profile.digest, "training_rms_px": profile.report.training_rms,
        "heldout_rms_px": profile.report.heldout_rms, "focal_relative_error": focal_error,
        "qualification": "synthetic optical solve; not millimetre or physical accuracy"}
    yield from finish(ex)
    if hasattr(ex, "recording"):
        ex.set_host(owner)
    dialog.close()
