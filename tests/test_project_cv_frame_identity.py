"""Frozen runtime frames use a cached digest or a server-supplied frame identity."""
from __future__ import annotations

import hashlib

import numpy as np
import pytest

from automation_runtime import project_cv
from automation_runtime.project_cv import ProjectCVError, evaluate_project_cv, frame_sha256, freeze_frame
from screph_client import framing
from screen_selector.cv.methods.core import preview_policy
from screen_selector.cv.methods.core import types as cv_types
from tests.test_automation_project_cv import _fake_ocr, _project


def _counting_sha256(monkeypatch):
    calls = []
    original = hashlib.sha256

    def counted(*args, **kwargs):
        calls.append(memoryview(args[0]).nbytes if args else None)
        return original(*args, **kwargs)

    monkeypatch.setattr(framing.hashlib, "sha256", counted)
    return calls


def test_freeze_marks_an_owning_array_read_only_without_copying_it():
    frame = np.arange(24, dtype=np.uint8).reshape(2, 4, 3).copy()  # owns its memory, as a decoded frame does
    frozen = freeze_frame(frame)
    assert frozen is frame and not frame.flags.writeable and freeze_frame(frozen) is frame
    with pytest.raises(ValueError):
        frame[0, 0, 0] = 9
    with pytest.raises(ProjectCVError, match="frame_type_unsupported"):
        freeze_frame([1, 2, 3])


def test_freeze_copies_a_view_or_a_strided_array_and_leaves_the_argument_alone():
    base = np.arange(48, dtype=np.uint8).reshape(4, 4, 3)
    view = base[1:3]
    frozen = freeze_frame(view)
    assert frozen is not view and view.flags.writeable and base.flags.writeable
    assert not frozen.flags.writeable and frozen.flags.c_contiguous and np.array_equal(frozen, view)
    strided = freeze_frame(base[:, ::2])
    assert strided.flags.c_contiguous and np.array_equal(strided, base[:, ::2])


def test_digest_equals_the_hash_of_the_c_order_bytes_and_is_computed_once_per_frozen_frame(monkeypatch):
    frame = np.arange(4 * 6 * 3, dtype=np.uint8).reshape(4, 6, 3)
    expected = hashlib.sha256(frame.tobytes()).hexdigest()
    assert frame_sha256(frame[:, ::2]) == hashlib.sha256(frame[:, ::2].tobytes()).hexdigest()
    calls = _counting_sha256(monkeypatch)
    assert frame_sha256(frame) == expected and frame_sha256(frame) == expected
    assert len(calls) == 2  # a writable frame may change between calls
    frozen = freeze_frame(frame)
    assert [frame_sha256(frozen) for _ in range(3)] == [expected] * 3
    assert len(calls) == 3
    with pytest.raises(ProjectCVError, match="frame_type_unsupported"):
        frame_sha256(b"bytes")


def test_a_read_only_view_of_writable_memory_is_not_treated_as_frozen(monkeypatch):
    base = np.zeros((4, 6, 3), dtype=np.uint8)
    view = base[:]
    view.flags.writeable = False
    calls = _counting_sha256(monkeypatch)
    first = frame_sha256(view)
    base[0, 0, 0] = 7  # the owner can still change the bytes behind the view
    assert frame_sha256(view) != first and len(calls) == 2


def test_the_digest_of_a_collected_frame_is_not_reused_for_another_array(monkeypatch):
    first = freeze_frame(np.zeros((2, 2, 3), dtype=np.uint8))
    frame_sha256(first)
    assert id(first) in framing._DIGESTS
    key = id(first)
    del first
    assert key not in framing._DIGESTS
    other = freeze_frame(np.ones((2, 2, 3), dtype=np.uint8))
    assert frame_sha256(other) == hashlib.sha256(other.tobytes()).hexdigest()


def test_frozen_frame_is_evaluated_in_place_with_the_same_observation(tmp_path, monkeypatch):
    monkeypatch.setattr("screen_selector.cv.methods.text_anchor_region.method.run_text_ocr", _fake_ocr)
    path = _project(tmp_path)
    plain = np.zeros((160, 200, 3), dtype=np.uint8)
    expected = evaluate_project_cv(path, "area-1", plain)
    frozen = freeze_frame(plain.copy())
    intake = []
    original = project_cv._frame_pixels
    monkeypatch.setattr(project_cv, "_frame_pixels", lambda value: intake.append(original(value)) or intake[-1])
    calls = _counting_sha256(monkeypatch)
    first = evaluate_project_cv(path, "area-1", frozen)
    second = evaluate_project_cv(path, "area-1", frozen)
    assert intake[0] is frozen and intake[1] is frozen  # read by reference, no defensive copy
    assert calls.count(frozen.nbytes) == 1  # one hash of the frame for both evaluations
    for observation in (first, second):
        assert observation.status == expected.status == "ok"
        assert observation.frame_sha256 == expected.frame_sha256
        assert observation.target_bbox_xyxy == expected.target_bbox_xyxy
        assert observation.source_regions == expected.source_regions
        assert observation.detections == expected.detections


def test_prepared_frame_id_replaces_only_the_runtime_digest(tmp_path, monkeypatch):
    monkeypatch.setattr("screen_selector.cv.methods.text_anchor_region.method.run_text_ocr", _fake_ocr)
    prepared = project_cv.prepare_project_cv(_project(tmp_path, full_image=False))
    frozen = freeze_frame(np.zeros((160, 200, 3), dtype=np.uint8))
    frame_id = "a" * 32 + ".7/10,10,210,170"
    expected = hashlib.sha256(frozen.tobytes()).hexdigest()
    calls = _counting_sha256(monkeypatch)
    with monkeypatch.context() as fast:
        def unexpected_digest(_pixels):
            pytest.fail("A frame ID must not trigger a pixel digest")

        fast.setattr(project_cv, "frame_sha256", unexpected_digest)
        fast.setattr(framing, "frame_digest", unexpected_digest)
        observation = prepared.evaluate("area-1", frozen, frame_id=frame_id)
        payload = observation.to_dict()
    assert frozen.nbytes not in calls
    assert payload["status"] == "ok" and payload["source_regions"]
    assert payload.pop("frame_id") == frame_id and "frame_sha256" not in payload
    assert observation.frame_id == frame_id and observation.frame_sha256 is None

    verified = prepared.evaluate("area-1", frozen).to_dict()
    assert calls.count(frozen.nbytes) == 1
    assert verified.pop("frame_sha256") == expected and "frame_id" not in verified
    for row in payload["source_regions"]:
        assert row["provenance"].pop("runtime_frame_id") == frame_id
        assert "runtime_frame_sha256" not in row["provenance"]
    for row in verified["source_regions"]:
        assert row["provenance"].pop("runtime_frame_sha256") == expected
        assert "runtime_frame_id" not in row["provenance"]
    assert payload == verified


def test_prepared_frame_id_rejects_stale_lineage_and_expired_pixels(tmp_path, monkeypatch):
    prepared = project_cv.prepare_project_cv(_project(tmp_path))
    pixels = freeze_frame(np.zeros((80, 100, 3), dtype=np.uint8))
    for invalid in ("", " ", 42):
        with pytest.raises(ProjectCVError, match="frame_id_invalid"):
            prepared.evaluate("area-1", pixels, frame_id=invalid)

    def stale_result(**arguments):
        lineage = arguments["input_identity"]
        assert lineage["runtime_frame_id"] == "current" and "runtime_frame_sha256" not in lineage
        lineage["runtime_frame_id"] = "previous"
        result = cv_types.CVFrame.from_roi_image(arguments["roi_img"], source_identity=lineage)
        result.detections = [{"bbox": [1, 2, 5, 6], "label": "text_anchor_region"}]
        return result

    monkeypatch.setattr("screen_selector.cv.processing.algorithms_runner.run_explicit_mode_frame", stale_result)
    result = prepared.evaluate("area-1", pixels, frame_id="current")
    assert result.coordinate_mapping == "unavailable_transformed_or_stale"
    assert not result.source_regions and result.target_bbox_xyxy is None
    validity = iter((True, False))
    monkeypatch.setattr(framing, "frame_valid", lambda _pixels: next(validity))
    with pytest.raises(ProjectCVError, match="frame_expired"):
        prepared.evaluate("area-1", pixels, frame_id="current")


def test_previews_are_rendered_by_default_and_skipped_inside_a_headless_evaluation():
    from screen_selector.cv.methods.gui_features import method as gui_method

    image = np.zeros((8, 8, 3), dtype=np.uint8)
    boxes = [{"bbox": [1, 1, 4, 4]}]
    assert preview_policy.previews_enabled() and gui_method._preview_with_boxes(image, boxes) is not None
    with preview_policy.without_previews():
        assert not preview_policy.previews_enabled()
        assert gui_method._preview_with_boxes(image, boxes) is None
        result = gui_method._detections_result(source="template_match", img=image, detections=boxes,
                                                mask=np.zeros((8, 8), dtype=np.uint8), metrics={})
        assert result.preview_qimg is None and result.detections == boxes
    assert preview_policy.previews_enabled()


def test_a_frame_sized_mask_is_scanned_only_when_no_cheaper_payload_decides(monkeypatch):
    scanned = []
    original = cv_types._has_nonempty_payload

    def tracked(value):
        if isinstance(value, np.ndarray):
            scanned.append(value.shape)
        return original(value)

    monkeypatch.setattr(cv_types, "_has_nonempty_payload", tracked)
    mask = np.zeros((4, 4), dtype=np.uint8)
    assert cv_types._has_primary_payload(mask=mask, detections=[{"bbox": [0, 0, 1, 1]}]) is True
    assert scanned == []
    assert cv_types._has_primary_payload(mask=mask, detections=[]) is False and scanned == [(4, 4)]
    assert cv_types._has_empty_payload_marker(mask=mask, detections=[]) is True and scanned == [(4, 4)]


def test_runtime_and_cv_keep_separate_cached_checksums_on_the_same_immutable_packet(monkeypatch):
    from runtime.inspection import FrameReference
    from runtime.program.frames import FrameView
    from runtime.sources import SourceFrame, contracts

    ref = FrameReference("session", "camera", "frame", 1, "v1", 10)
    packet = SourceFrame(ref, 2, 1, 6, "bgr8", memoryview(b"abcdef"))
    calls = _counting_sha256(monkeypatch)
    received = packet.pixel_checksum
    view = FrameView(packet)
    assert view.evidence()["xxh3_128"] == received == contracts.frame_checksum(packet.pixels)
    assert len(received) == 32 and calls == []
    assert freeze_frame(view.image) is view.image
    identity = frame_sha256(view.image)
    assert identity == framing.frame_digest(view.image) and len(identity) == 64
    assert calls == [6]
