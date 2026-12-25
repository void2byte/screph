"""Numerical residual evidence, honest dataset sensitivity, and linked review."""
from dataclasses import asdict, replace
import json

import numpy as np
import pytest
from PySide6.QtCore import QPoint, QPointF, Qt
from PySide6.QtGui import QImage, QWheelEvent

from camera_calibration.ui.diagnostics import CalibrationDiagnosticsWidget
from camera_calibration.ui.preview import CalibrationPreview
from camera_calibration.application.analysis_jobs import analyze_repeatability
from camera_calibration.assistant.guidance import calibration_guidance
from camera_calibration.assistant.port import CameraAssistantError, CameraCalibrationAgentPort
from camera_calibration.domain import create_profile
from camera_calibration.persistence import save_profile
from tests.test_camera_calibration_core import synthetic
from vision.calibration.diagnostics import dataset_repeatability, fixed_profile_diagnostics, next_region
from vision.calibration.geometry import project_points
from vision.calibration.solver import solve_calibration_with_diagnostics
from vision.calibration.uncertainty import conditional_intrinsic_uncertainty
from vision.calibration import TargetSpec


def _solve(views, model="pinhole_brown5"):
    return solve_calibration_with_diagnostics(views, model, [v.uid for v in views[-3:]])


@pytest.mark.parametrize("model", ("pinhole_brown5", "opencv_fisheye4"))
def test_residual_vectors_reproduce_actual_solver_errors_and_holdout_statistics(model):
    views, _, _ = synthetic(model, heldout_noise=1.2)
    result, report = _solve(views, model)
    assert report["coordinate_space"] == "raw_image_px"
    for row in report["views"]:
        source = next(v for v in views if v.uid == row["uid"])
        projected = project_points(source.object_points, np.asarray(row["rvec"]), np.asarray(row["tvec"]),
                                   np.asarray(result.K), np.asarray(result.D), model)
        residual = projected - np.asarray(source.image_points)
        np.testing.assert_allclose(row["residual_vectors"], residual[row["point_indices"]], atol=1e-10)
        lengths = np.linalg.norm(residual, axis=1)
        assert row["rms_px"] == pytest.approx(np.sqrt(np.mean(lengths**2)))
        assert row["median_px"] == pytest.approx(np.median(lengths))
        assert row["p95_px"] == pytest.approx(np.percentile(lengths, 95))
        assert row["max_px"] == pytest.approx(lengths.max())
    assert report["training"]["rms_px"] == pytest.approx(result.training_rms)
    assert report["held_out"]["rms_px"] == pytest.approx(result.heldout_rms)
    assert report["held_out"]["p95_px"] > 1
    for part in ("training", "held_out"):
        assert sum(cell["points"] for cell in report[part]["grid"]["cells"]) == report[part]["points"]
    assert any(cell["p95_px"] is None and cell["view_count"] == 0 for cell in report["training"]["grid"]["cells"])
    assert len(json.dumps(report, allow_nan=False)) < 16 * 1024 * 1024
    assert report["next_region"]["automatic_motion"] is False


def test_refit_sensitivity_is_training_only_bounded_and_changes_under_correspondence_perturbation():
    views, _, _ = synthetic()
    baseline, report = _solve(views)
    clean = dataset_repeatability(views, baseline, max_refits=3)
    changed_held, _, _ = synthetic(heldout_noise=4)
    altered_baseline, _ = _solve(changed_held)
    altered = dataset_repeatability(changed_held, altered_baseline, max_refits=3)
    assert clean == altered
    assert clean["status"] == "ok" and clean["successful_refits"] == 3
    assert clean["held_out_used_for_fitting"] is False
    assert clean["qualification"] == "dataset_sensitivity_not_prediction_uncertainty"
    rng = np.random.default_rng(20)
    perturbed = [replace(v, image_points=np.asarray(v.image_points) + rng.normal(0, .8, (len(v.image_points), 2)))
                 if i < 12 else v for i, v in enumerate(views)]
    noisier_baseline, _ = _solve(perturbed)
    noisier = dataset_repeatability(perturbed, noisier_baseline, max_refits=3)
    assert noisier["status"] == "ok"
    spread = lambda value: np.mean([cell["rms_px_equivalent"] for cell in value["grid"] if cell["rms_px_equivalent"] is not None])
    assert spread(noisier) > spread(clean) * 3
    report["repeatability"] = clean
    assert next_region(report)["qualification"] == "next_region_proxy_not_physical_pose_optimization"


def test_conditional_covariance_tracks_independent_corner_noise_and_rejects_degenerate_poses():
    views, _, _ = synthetic()
    baseline, clean_report = _solve(views)
    clean = clean_report["conditional_uncertainty"]
    assert clean["status"] == "ok" and clean["held_out_used_for_estimation"] is False
    assert clean["degrees_of_freedom"] == 12 * 54 * 2 - 12 * 6 - 9
    rng = np.random.default_rng(481)
    focal_values, predicted_stddev = [], []
    for _ in range(8):
        perturbed = [replace(v, image_points=np.asarray(v.image_points) + rng.normal(0, .35, (54, 2)))
                     if i < 12 else v for i, v in enumerate(views)]
        fit, report = _solve(perturbed)
        uncertainty = report["conditional_uncertainty"]
        assert uncertainty["status"] == "ok"
        focal_values.append(fit.K[0][0])
        predicted_stddev.append(uncertainty["parameters"][0]["conditional_stddev"])
    # New independently perturbed corners are a separate numerical experiment,
    # not bootstrap labels substituted for a covariance implementation.
    empirical = np.std(focal_values, ddof=1)
    predicted = np.mean(predicted_stddev)
    assert .25 < empirical / predicted < 3
    assert predicted > clean["parameters"][0]["conditional_stddev"] * 4
    changed_held, _, _ = synthetic(heldout_noise=4)
    _, held_report = _solve(changed_held)
    assert held_report["conditional_uncertainty"] == clean
    objects = views[0].object_points
    rotation, translation = np.zeros(3), np.array([0., 0., .9])
    pixels = project_points(objects, rotation, translation, np.asarray(baseline.K), np.asarray(baseline.D), baseline.model)
    repeated = [(replace(v, object_points=objects, image_points=pixels), rotation, translation) for v in views[:12]]
    unavailable = conditional_intrinsic_uncertainty(baseline, repeated)
    assert unavailable["status"] == "unavailable" and "rank_deficient" in unavailable["reason"]
    assert unavailable["grid"] == []


def test_error_plot_and_table_link_by_identity_and_coverage_is_separate(qtbot):
    views, _, _ = synthetic(heldout_noise=1)
    _, report = _solve(views)
    widget = CalibrationDiagnosticsWidget()
    qtbot.addWidget(widget)
    widget.resize(720, 640)
    widget.set_report(report)
    widget.show()
    qtbot.waitExposed(widget)
    signals = []
    widget.view_selected.connect(signals.append)
    widget.select_view("view-3")
    assert widget.selected_view()["uid"] == "view-3" and not signals
    x = round(6 + (12.5 / len(report["views"])) * (widget.plot.width() - 12))
    qtbot.mouseClick(widget.plot, Qt.MouseButton.LeftButton, pos=QPoint(x, 50))
    assert signals == ["view-12"] and widget.selected_view()["uid"] == "view-12"
    qtbot.keyClick(widget.plot, Qt.Key.Key_Right)
    assert signals[-1] == "view-13" and widget.selected_view()["uid"] == "view-13"
    count_cell = report["training"]["grid"]["cells"][20]
    assert widget.coverage_map.item(count_cell["row"], count_cell["column"]).data(Qt.ItemDataRole.UserRole) == count_cell["view_count"]
    assert widget.error_map.item(count_cell["row"], count_cell["column"]).data(Qt.ItemDataRole.UserRole) == count_cell["p95_px"]
    widget.partition.setCurrentIndex(1)
    assert "Отложенные" in widget.summary.text()
    widget.select_view("missing")
    assert widget.selected_view() is None
    widget.set_report(None)
    assert widget.selected_view() is None and widget.table.rowCount() == 0


def test_preview_comparison_preserves_zoom_and_clips_invalid_support_to_corrected_side(qtbot, tmp_path):
    paths = []
    for name, color in (("raw", "white"), ("corrected", "black")):
        image = QImage(320, 240, QImage.Format.Format_RGB32)
        image.fill(color)
        path = tmp_path / f"{name}.png"
        image.save(str(path))
        paths.append(str(path))
    support = QImage(320, 240, QImage.Format.Format_Grayscale8)
    support.fill(0)
    mask_path = tmp_path / "support.png"
    support.save(str(mask_path))
    widget = CalibrationPreview()
    qtbot.addWidget(widget)
    widget.resize(500, 400)
    widget.show_comparison(*paths, str(mask_path))
    widget.show()
    qtbot.waitExposed(widget)
    assert widget.corrected_item.fraction == .5 and widget._support_item.fraction == .5
    event = QWheelEvent(QPointF(100, 100), QPointF(100, 100), QPoint(), QPoint(0, 120),
                        Qt.MouseButton.NoButton, Qt.KeyboardModifier.NoModifier, Qt.ScrollPhase.NoScrollPhase, False)
    before = widget.view.transform().m11()
    widget.view.wheelEvent(event)
    zoom = widget.view.transform().m11()
    assert zoom > before
    widget.mode.setCurrentIndex(0)
    assert not widget.corrected_item.isVisible() and not widget._support_item.isVisible()
    widget.mode.setCurrentIndex(1)
    assert widget.view.transform().m11() == zoom and widget._support_item.fraction == 1
    qtbot.mouseClick(widget.domain, Qt.MouseButton.LeftButton)
    assert not widget._support_item.isVisible()
    row = {"points": 1, "image_points": [[320, 240]], "residual_vectors": [[2, -1]]}
    widget.set_residuals(row, (640, 480))
    widget.mode.setCurrentIndex(0)
    assert widget._residual_item.isVisible() and "×20" in widget.note.text()
    assert widget._residual_item.path().elementAt(0).x == 160
    qtbot.mouseClick(widget.fit_button, Qt.MouseButton.LeftButton)
    assert widget.view.transform().m11() < zoom


def test_repeatability_worker_requires_exact_visible_profile_and_dataset(tmp_path):
    views, _, _ = synthetic()
    solved, _ = _solve(views)
    profile = create_profile(solved, TargetSpec(), "Visible profile")
    path = tmp_path / "profile.json"
    save_profile(path, profile)
    payload = {"profile_path": str(path), "model": profile.model,
               "observations": [asdict(v) for v in views], "validation_ids": list(solved.validation_ids)}
    report = analyze_repeatability(payload, tmp_path)
    assert report["profile_digest"] == profile.digest == report["diagnostics"]["profile_digest"]
    assert report["diagnostics"]["repeatability"]["attempted_refits"] == 6
    changed = [replace(v, image_points=tuple((x + .08, y) for x, y in v.image_points)) if i == 0 else v
               for i, v in enumerate(views)]
    # Keeping old UIDs/digests cannot attach a different fit to the visible profile.
    with pytest.raises(ValueError, match="refit does not match"):
        analyze_repeatability({**payload, "observations": [asdict(v) for v in changed]}, tmp_path)
    with pytest.raises(ValueError, match="dataset does not match"):
        analyze_repeatability({**payload, "validation_ids": []}, tmp_path)


def test_assistant_diagnostic_projection_has_finite_metadata_only_and_resets_with_owner():
    observations = [{"uid": "training", "role": "training", "quality": {"center_x": .1, "center_y": .1,
                     "tilt": .1, "coverage": .2, "raw_points": [[1, 2]], "path": "private.png"}},
                    {"uid": "holdout", "role": "validation", "quality": {"center_x": .9, "center_y": .1}}]
    state = {"session_id": "dataset", "revision": 1, "observations": observations, "training_count": 8,
        "validation_count": 3, "diagnostics_summary": {"training": {"points": 20, "p95_px": .1,
            "image_points": [[1, 2]], "path": "private.png"},
            "next_region": {"status": "heuristic", "column": 7, "row": 4, "center_normalized": [.9375, .75],
                "automatic_motion": False, "qualification": "next_region_proxy_not_physical_pose_optimization",
                "path": "private.png", "residual_vectors": [[2, 1]]},
            "conditional_uncertainty": {"status": "ok", "qualification": "conditional_local_linear_model",
                "parameters": [{"name": "fx", "conditional_stddev": .2, "raw_image": "private.png"}],
                "assumptions": ["exact_target_geometry", "local_linearization"], "K": [[1, 2, 3]]}}}
    port = CameraCalibrationAgentPort(lambda: state)
    captured = port.capture_context()
    serialized = json.dumps(captured)
    for private in ("private.png", "raw_points", "residual_vectors", "image_points", "raw_image", '"K"'):
        assert private not in serialized
    guide = calibration_guidance(captured)
    assert guide["next_pose_code"] == "move_diagnostic_region"
    assert guide["diagnostic_region"]["column"] == 7
    assert guide["uncertainty"] == "conditional_local_linear_model"
    assert guide["accepted_views"] == 1 and guide["center_cells"][2] == 0
    assert guide["recommendation_dataset_role"] == "training" and not guide["automatic_motion"]
    lease = port.revision()
    state.pop("diagnostics_summary")
    state["revision"] += 1
    reset = calibration_guidance(port.capture_context())
    assert reset["uncertainty"] == "not_estimated" and "diagnostic_region" not in reset
    assert reset["next_pose_code"] == "move_target_cell_2"  # heldout does not fill the corner.
    with pytest.raises(CameraAssistantError, match="context_stale"):
        port.require_revision(lease)
    state["diagnostics_summary"] = {"training": {"points": 1, "p95_px": float("nan")}}
    with pytest.raises(CameraAssistantError, match="invalid_diagnostics_summary"):
        port.capture_context()


def test_dense_target_thins_vectors_but_preserves_full_statistics_and_worst_residual():
    views, _, _ = synthetic()
    result, _ = _solve(views)
    profile = create_profile(result, TargetSpec(), "Dense target")
    objects = np.zeros((729, 3))
    objects[:, :2] = np.mgrid[0:27, 0:27].T.reshape(-1, 2) * .02 - .26
    pixels = project_points(objects, np.array([.1, -.1, .04]), np.array([0., 0., 1.4]),
                            np.asarray(result.K), np.asarray(result.D), result.model)
    pixels[1] += [15, 0]
    observation = replace(views[0], object_points=objects, image_points=pixels)
    report = fixed_profile_diagnostics(profile, [observation])
    row = report["views"][0]
    assert row["vectors_sampled"] and len(row["image_points"]) == 128
    assert row["points"] == 729 and report["held_out"]["points"] == 729
    assert row["max_px"] > 14 and row["median_px"] < .1
    assert 1 in row["point_indices"]
    assert np.linalg.norm(row["residual_vectors"], axis=1).max() == pytest.approx(row["max_px"])
    assert sum(cell["points"] for cell in report["held_out"]["grid"]["cells"]) == 729
    assert report["conditional_uncertainty"]["status"] == "unavailable"
