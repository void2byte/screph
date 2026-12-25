"""Keep model selection and independent optical validation distinct."""
from dataclasses import asdict, replace
import hashlib

import pytest

from camera_calibration.application.analysis_jobs import compare_models, validate_profile
from camera_calibration.application.session import CalibrationSession, Sample
from camera_calibration.domain import create_profile
from camera_calibration.persistence import save_profile
from camera_calibration.ui.dialog import CalibrationDialog
from tests.test_camera_calibration_core import synthetic
from vision.calibration import TargetSpec, solve_calibration


def test_model_selection_retires_holdout_in_same_ui_draft(qtbot, tmp_path):
    views, _, _ = synthetic()
    validation_ids = [v.uid for v in views[-3:]]
    result = compare_models({"observations": [asdict(v) for v in views], "validation_ids": validation_ids}, tmp_path)
    assert {item["model"] for item in result["models"]} == {"pinhole_brown5", "opencv_fisheye4"}
    assert not result["automatic_apply"]
    dialog = CalibrationDialog()
    qtbot.addWidget(dialog)
    dialog.session = CalibrationSession(samples=[Sample(v.uid, v.uid, "", "", v,
        role="validation" if v.uid in validation_ids else "training") for v in views])
    dialog._job_id, dialog._job_kind, dialog._job_revision = "comparison", "compare_models", dialog.session.revision
    dialog._completed("comparison", result)
    assert dialog._job_receipts["comparison"]["state"] == "completed"
    assert "Сравнение моделей" in dialog.result_summary.text()
    assert "Brown" in dialog.result_summary.text() and "Fisheye" in dialog.result_summary.text()
    assert not dialog.details.isChecked()
    text = dialog.result_summary.text()
    dialog.retranslate_ui()
    assert dialog.result_summary.text() == text
    assert not dialog.session.validation_ids and not dialog.session.ready
    assert all(v.development for v in dialog.session.samples[-3:])
    with pytest.raises(ValueError, match="model_selection_development"):
        dialog.session.set_role(14, "validation")
    dialog.close()


def test_independent_validation_rejects_renamed_pixels_and_does_not_refit(tmp_path):
    views, _, _ = synthetic()
    solved = solve_calibration(views, validation_ids=[v.uid for v in views[-3:]])
    profile = create_profile(solved, TargetSpec(), "exact optics")
    path = tmp_path / "profile.json"
    save_profile(path, profile)
    original = path.read_bytes()
    renamed = [replace(v, uid="renamed-" + v.uid) for v in views[-3:]]
    with pytest.raises(ValueError, match="reuses pixels"):
        validate_profile({"profile_path": str(path), "observations": [asdict(v) for v in renamed]}, tmp_path)
    # Independent synthetic acquisitions have new pixels as well as identities.
    independent = [replace(v, image_points=tuple((x + .07, y - .02) for x, y in v.image_points),
        image_digest=hashlib.sha256((v.uid + "new capture").encode()).hexdigest()) for v in renamed]
    result = validate_profile({"profile_path": str(path), "observations": [asdict(v) for v in independent]}, tmp_path)
    assert result["profile_digest"] == profile.digest
    assert result["K_D_refitted"] is False and result["rms_px"] < .2
    assert path.read_bytes() == original


def test_fresh_validation_collection_retains_candidate_and_profile_selection_keeps_zip_clean(qtbot):
    views, _, _ = synthetic()
    profile = create_profile(solve_calibration(views, validation_ids=[v.uid for v in views[-3:]]), TargetSpec(), "Saved camera")
    dialog = CalibrationDialog()
    qtbot.addWidget(dialog)
    dialog.session = CalibrationSession(samples=[Sample(v.uid, v.uid, "", "", v, role="training") for v in views])
    dialog._saved_revision = dialog.session.revision
    dialog.extensions.select_profile(profile)
    assert not dialog.has_unsaved_dataset
    assert dialog.extensions.validation_observations() == ()
    fresh = [replace(v, uid="fresh-" + v.uid,
        image_points=tuple((x + .07, y - .02) for x, y in v.image_points),
        image_digest=hashlib.sha256((v.uid + "new").encode()).hexdigest()) for v in views[-3:]]
    dialog.auto_select.setChecked(False)
    dialog._job_id, dialog._job_kind, dialog._job_revision = "detect-new", "detect", dialog.session.revision
    dialog._completed("detect-new", {"items": [{"uid": v.uid, "name": v.uid, "path": "", "observation": asdict(v)} for v in fresh]})
    assert dialog._profile is None and dialog.extensions.validation_profile == profile
    dialog.raw_confirmed.setChecked(True)
    payload = dialog.extensions.validation_payload()
    assert [view["uid"] for view in payload["observations"]] == [view.uid for view in fresh]
    assert dialog.has_unsaved_dataset
    assert dialog.extensions.buttons["validate"][0].isEnabled()
    dialog._job_id, dialog._job_kind, dialog._job_revision = "check-new", "validate_profile", dialog.session.revision
    report = validate_profile(payload, dialog.workspace)
    dialog._completed("check-new", report)
    assert dialog._profile == profile and dialog.extensions.validation_report == report
    assert dialog._profile.origin == "solved" and dialog._profile.digest == profile.digest
    assert "новых кадрах" in dialog.result_summary.text()
    assert "K и D" in dialog.result_summary.text()
    dialog.close()


def test_old_collection_handle_cannot_cancel_later_manual_work(qtbot, monkeypatch):
    from types import SimpleNamespace
    dialog = CalibrationDialog()
    qtbot.addWidget(dialog)
    extension = dialog.extensions
    extension._collection_job, extension._collection_generation = "old-collection", 1
    extension._agent_jobs["old-collection"] = (dialog._session_id, dialog.session.revision, extension.source_key())
    dialog._auto_generation, dialog._auto_job_id, dialog._job_id = 2, "later-auto", "manual-solve"
    monkeypatch.setattr(dialog, "jobs", SimpleNamespace(is_running=True))
    calls = []
    monkeypatch.setattr(dialog, "cancel_work", lambda: calls.append("cancelled"))
    result = extension.dispatch("cancel_job", {"job_id": "old-collection"})
    assert result["state"] == "completed" and not calls


def test_exact_owned_job_remains_cancellable_after_source_changes(qtbot, monkeypatch):
    from types import SimpleNamespace
    dialog = CalibrationDialog()
    qtbot.addWidget(dialog)
    extension = dialog.extensions
    extension._agent_jobs["owned-detection"] = (dialog._session_id, dialog.session.revision, "old-source")
    dialog._active_source_key = "replacement-source"
    dialog._job_id = "owned-detection"
    monkeypatch.setattr(dialog, "jobs", SimpleNamespace(is_running=True))
    calls = []
    monkeypatch.setattr(dialog, "cancel_work", lambda: calls.append("cancelled"))
    result = extension.dispatch("cancel_job", {"job_id": "owned-detection"})
    assert result["state"] == "stale" and calls == ["cancelled"]
