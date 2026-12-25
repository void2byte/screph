"""Fresh-frame stability, independent acquisition policy and durable origin."""
from dataclasses import asdict, replace
import hashlib

import cv2
import numpy as np
import pytest

from camera_calibration.application.autocapture import (
    StableCaptureGate, PreliminaryProgress, diverse_views, frame_provenance,
    projective_axes, sequence_provenance, validate_provenance,
)
from camera_calibration.application.session import CalibrationSession
from camera_calibration.application.datasets import save_dataset, load_dataset
from camera_calibration.ui.dialog import CalibrationDialog
from vision.calibration import Observation, ObservationQuality, TargetSpec
from tests.test_camera_calibration_workflow import detected_item


def observation(uid, *, shift=0., blur=50., axis=(0., 0.)):
    objects = np.c_[np.mgrid[0:3, 0:3].reshape(2, -1).T, np.zeros(9)]
    centered = objects[:, :2] - (1., 1.)
    pixels = centered * 45 / (1 + centered[:, 0, None] * axis[0] / 2 + centered[:, 1, None] * axis[1] / 2) + (320 + shift, 240)
    return Observation(uid, (640, 480), objects, pixels, hashlib.sha256(uid.encode()).hexdigest(), ObservationQuality(blur, .2, .5, .5, 0.))


def row(uid, *, sequence=None, **kwargs):
    return {"uid": uid, "path": "", "name": uid, "observation": asdict(observation(uid, **kwargs)),
            "provenance": {"source_revision_digest": "a"*64, "sequence": sequence if sequence is not None else int(uid[-1])}}


def test_gate_needs_fresh_frames_motion_reset_and_selects_sharpest():
    gate = StableCaptureGate()
    assert gate.offer(row("s1"), 0., min_blur=25).selected is None
    assert gate.offer(row("s1", sequence=2), .7, min_blur=25).reason == "frozen_capture_frame"
    assert gate.offer(row("s2", shift=20.), 1., min_blur=25).selected is None
    assert len(gate.pending) == 1
    assert gate.offer(row("s3", shift=20.1, blur=95.), 1.4, min_blur=25).selected is None
    decision = gate.offer(row("s4", shift=20.2, blur=70.), 1.8, min_blur=25)
    assert decision.selected["uid"] == "s3"
    assert {item["uid"] for item in decision.released} == {"s2", "s4"}
    assert not gate.pending
    assert gate.offer(row("s5"), 2., min_blur=25).reason == "capture_cooldown"


def test_gate_lost_detection_low_sharpness_and_new_source_reset_history():
    gate = StableCaptureGate()
    gate.offer(row("s1"), 0., min_blur=25)
    lost = gate.offer({"uid":"lost", "observation":None,"reason":"target_not_found"}, .4, min_blur=25)
    assert lost.selected is None and not gate.pending
    assert gate.offer(row("s2", blur=2), .8, min_blur=25).reason == "low_sharpness"
    gate.offer(row("s3"), 1., min_blur=25)
    changed = row("s4")
    changed["provenance"]["source_revision_digest"] = "b"*64
    gate.offer(changed, 1.8, min_blur=25)
    assert len(gate.pending) == 1
    assert len(gate.reset()) == 1 and not gate.pending and not gate.seen


def test_gate_uses_acquisition_clock_instead_of_worker_completion_time():
    gate = StableCaptureGate()
    for index in range(1,4):
        item = row(f"s{index}")
        item["provenance"]["acquired_monotonic_ns"] = 1_000_000_000 + index * 100_000_000
        assert gate.offer(item, index * 4., min_blur=25).selected is None
    assert len(gate.pending) == 3


def test_projective_diversity_distinguishes_two_axes_without_changing_quality_contract():
    x = observation("x", axis=(.3, 0.))
    y = observation("y", axis=(0., .3))
    assert abs(projective_axes(x)[0]) > .2 and abs(projective_axes(x)[1]) < .01
    assert abs(projective_axes(y)[1]) > .2 and abs(projective_axes(y)[0]) < .01
    session = CalibrationSession()
    session.add([{"uid":o.uid,"name":o.uid,"path":"","observation":asdict(o)} for o in (x,y)])
    assert len(session.observations) == 2
    summary = diverse_views((x,y))
    assert min(summary["axis_spans"]) > .2 and not summary["ready"]


def test_preliminary_policy_bounded_and_requires_three_parameter_estimates():
    policy = PreliminaryProgress()
    assert not policy.due(7) and policy.due(8)
    estimate = {"K":((500.,0.,320.),(0.,500.,240.),(0.,0.,1.)),"D":(-.1,.01,0.,0.,0.),"image_size":(640,480)}
    for count in (8,11,14):
        assert policy.due(count)
        policy.started(count)
        policy.record(estimate)
    assert policy.plateau
    policy.record({**estimate,"K":((600.,0.,320.),(0.,500.,240.),(0.,0.,1.))})
    assert not policy.plateau
    policy.attempts = 12
    assert not policy.due(200)


def test_capture_provenance_rejects_processed_stale_geometry_and_sanitizes_identity():
    frame = {"source_key":"capture-lease","sequence":3,"image":np.zeros((480,640,3),np.uint8),
             "provenance":{"acquired_monotonic_ns":123,"calibration_source":{"source_id":"https://secret:password@camera/video",
                "source_revision":"capture-lease","geometry":{"image_size":[640,480],"sensor_mode":"raw"}}}}
    provenance = frame_provenance(frame)
    assert "password" not in str(provenance)
    validate_provenance(provenance, observation("sample"))
    frame["provenance"]["calibration_source"]["geometry"]["processing_chain"] = ["undistort"]
    with pytest.raises(ValueError, match="corrected"):
        frame_provenance(frame)
    frame["provenance"]["calibration_source"]["geometry"]["processing_chain"] = []
    frame["provenance"]["calibration_source"]["source_revision"] = "other"
    with pytest.raises(ValueError, match="stale"):
        frame_provenance(frame)


def test_zip_preserves_capture_origin_and_rejects_unbounded_or_wrong_geometry(tmp_path):
    item = detected_item(tmp_path)
    size = item["observation"]["image_size"]
    frame = {"source_key":"capture-lease","sequence":7,"image":np.zeros((size[1],size[0],3),np.uint8),
             "provenance":{"calibration_source":{"source_id":"opaque-camera","source_revision":"capture-lease",
                "geometry":{"image_size":size,"sensor_mode":"raw"}}}}
    item["provenance"] = frame_provenance(frame)
    manifest = {"target":asdict(TargetSpec()),"model":"pinhole_brown5","items":[item]}
    write = tmp_path/"write"; write.mkdir()
    path = tmp_path/"set.zip"
    save_dataset({"path":path,"manifest":manifest},write)
    restored = load_dataset({"path":path},tmp_path/"read")["manifest"]
    assert restored["items"][0]["provenance"] == item["provenance"]
    restored["items"][0]["provenance"]["geometry"]["image_size"] = [400,300]
    with pytest.raises(ValueError,match="geometry"):
        save_dataset({"path":tmp_path/"invalid.zip","manifest":restored},write)


def test_capture_sequence_origin_retains_exact_frame_and_temporal_placement(tmp_path):
    item = detected_item(tmp_path)
    ref = {"asset_id":"asset-a","asset_revision_id":"rev-a","source_frame_ordinal":5,"pts_ns":15000}
    item["sequence_provenance"] = {"snapshot_id":"snapshot-a","source_frame_ref":ref,"timeline_placement":{
        "timeline_id":"timeline-a","timeline_revision":2,"clip_id":"clip-a","timeline_frame_index":9,"source_frame_ref":ref},
        "source_file_sha256":"a"*64,"identity_basis":"frozen_file_bytes_not_physical_camera"}
    session = CalibrationSession(); session.add([item])
    provenance = session.samples[0].provenance
    assert provenance["origin"] == "capture_sequence" and provenance["source_frame_ref"] == ref
    assert provenance["raw_evidence"] == "operator_asserted"
    invalid = dict(item["sequence_provenance"], source_frame_ref={**ref,"source_frame_ordinal":True})
    with pytest.raises(ValueError):
        sequence_provenance(invalid)


def test_dialog_first_detection_is_probe_and_cancel_retires_probe_files(qtbot):
    from tests.test_camera_calibration_jobs import _board
    dialog = CalibrationDialog(frame_provider=lambda:{"image":_board(),"source_key":"camera","sequence":1})
    qtbot.addWidget(dialog); dialog.raw_confirmed.setChecked(True)
    with qtbot.waitSignal(dialog.jobs.completed,timeout=30000):
        dialog.auto_capture.setChecked(True)
    assert not dialog.session.samples and len(dialog._auto_gate.pending) == 1
    path = dialog._auto_gate.pending[0][1]["path"]
    from pathlib import Path
    assert Path(path).exists()
    dialog.cancel_work()
    qtbot.waitUntil(lambda:not dialog.jobs.is_running,timeout=15000)
    assert not dialog._auto_gate.pending and not Path(path).exists()


def test_dialog_preliminary_estimate_uses_training_only_and_never_publishes_profile(qtbot, monkeypatch):
    from tests.test_camera_calibration_core import synthetic
    from camera_calibration.application.session import Sample
    dialog = CalibrationDialog(frame_provider=lambda: pytest.fail("Preliminary solve must not acquire a frame"))
    qtbot.addWidget(dialog)
    views, _, _ = synthetic()
    dialog.session.samples = [Sample(o.uid,o.uid,"","",o,role="training" if index < 8 else "validation") for index,o in enumerate(views[:11])]
    dialog.raw_confirmed.setChecked(True)
    dispatched = []
    def start(kind,payload):
        dispatched.append((kind,payload))
        dialog._job_id="preliminary"; dialog._job_kind=kind
        dialog._job_revision=dialog.session.revision; dialog._job_auto_generation=dialog._auto_generation
        return True
    monkeypatch.setattr(dialog,"_start",start)
    published=[]; dialog.profile_available.connect(published.append)
    dialog.auto_capture.setChecked(True)
    kind,payload = dispatched[0]
    assert kind == "preliminary_solve" and {row["uid"] for row in payload["observations"]} == {o.uid for o in views[:8]}
    assert "validation_ids" not in payload
    dialog._completed("preliminary",{"preliminary":{"training_rms":.1,"K":((500.,0.,320.),(0.,500.,240.),(0.,0.,1.)),"D":(-.1,.01,0.,0.,0.),"image_size":(640,480)}})
    assert not published and dialog._profile is None and not dialog.session.profile_path
    assert len(dialog._preliminary_progress.estimates) == 1 and len(dialog.session.validation_ids) == 3
    dialog.cancel_work()
