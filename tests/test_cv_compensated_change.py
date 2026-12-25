"""Development geometry gates plus explicit admission/lifecycle probes for U1-A."""

from dataclasses import asdict, replace
import hashlib
import json
from pathlib import Path
import subprocess
import sys
from threading import Event

import cv2
import numpy as np
import pytest

from screen_selector.capture.domain.temporal_identity import SourceFrameRef, TimelinePlacement
from screen_selector.cv.artifacts_2d import FeatureTrackSet2D, FrameTransform2D
from vision.cv_algorithms import compensated_change as kernel
from vision.cv_algorithms.compensated_change import (
    CompensatedChangePolicy, CompensatedChangeStatus as Status,
    FrozenChangeFrame2D, compensated_change_2d,
)


@pytest.fixture(autouse=True)
def deterministic_opencv():
    threads = cv2.getNumThreads()
    cv2.setNumThreads(1)
    cv2.setRNGSeed(8102026)
    yield
    cv2.setNumThreads(threads)


def _scene():
    # Exact recipe from the earlier diagnostic, fixed before these tests ran.
    rng = np.random.default_rng(8102026)
    image = cv2.GaussianBlur(rng.integers(15, 241, (384, 512), np.uint8), (5, 5), 0)
    for _ in range(50):
        x, y = rng.integers([10, 10], [470, 345])
        cv2.rectangle(image, (int(x), int(y)), (int(x) + 18, int(y) + 18),
                      int(rng.integers(10, 246)), -1)
    return image


def _frame(image, index):
    image = np.ascontiguousarray(image).copy()
    image.setflags(write=False)
    ref = SourceFrameRef(asset_id="development-scene", asset_revision_id="revision-1",
                         source_frame_ordinal=index, pts_ns=index * 33_333_333)
    return FrozenChangeFrame2D(
        image=image,
        placement=TimelinePlacement("frozen-timeline", 4, "clip-1", index, ref),
        pixel_sha256=hashlib.sha256(memoryview(image).cast("B")).hexdigest(),
        full_size=(image.shape[1], image.shape[0]),
        pixel_format="gray8" if image.ndim == 2 else "bgr8",
    )


def _pair(before=None, after=None):
    before = _scene() if before is None else before
    return _frame(before, 0), _frame(before if after is None else after, 1)


def _matrix(kind):
    matrix = np.eye(3, dtype=np.float64)
    if kind == "translation":
        matrix[:2, 2] = (9, 6)
    elif kind == "fractional":
        matrix[:2, 2] = (.5, .25)
    elif kind == "rotation":
        matrix[:2] = cv2.getRotationMatrix2D((255.5, 191.5), 2.0, 1.0)
    elif kind == "scale":
        matrix[:2] = cv2.getRotationMatrix2D((255.5, 191.5), 0.0, 1.02)
    return matrix


def _unknown(result, status):
    assert result.status == status, (result.status, result.reason)
    assert result.changed is None
    assert result.transform is None
    assert result.valid_overlap is None and result.difference is None
    assert result.change_mask is None and result.components == ()


def _write_evidence(tmp_path, result, **metrics):
    payload = dict(
        status=result.status.value, reason=result.reason,
        diagnostics=asdict(result.diagnostics), policy=asdict(result.policy),
        pixel_sha256=result.pixel_sha256, **metrics,
    )
    if result.transform is not None:
        payload["transform"] = result.transform.to_data()
    (tmp_path / "metrics.json").write_text(
        json.dumps(payload, indent=2, allow_nan=False), encoding="utf-8"
    )


@pytest.mark.parametrize("kind", ["translation", "fractional", "rotation", "scale"])
def test_forward_motion_and_static_scene_gates(tmp_path, kind):
    reference = cv2.cvtColor(_scene(), cv2.COLOR_GRAY2BGR)
    truth = _matrix(kind)
    current = cv2.warpAffine(reference, truth[:2], (512, 384), flags=cv2.INTER_LINEAR)
    frames = _pair(reference, current)
    result = compensated_change_2d(*frames)
    _write_evidence(tmp_path, result, fixture=kind, expected_transform=truth.tolist())
    assert result.changed is not None, (result.status, result.reason, result.diagnostics)
    corners = np.array([[0., 0.], [511., 0.], [511., 383.], [0., 383.]])
    actual = np.asarray(result.transform.map_points(corners))
    expected = cv2.transform(corners[:, None, :], truth[:2])[:, 0, :]
    corner_error = float(np.linalg.norm(actual - expected, axis=1).max())
    raw = result.diagnostics.raw_changed_fraction
    compensated = result.diagnostics.compensated_changed_fraction
    _write_evidence(tmp_path, result, fixture=kind, expected_transform=truth.tolist(),
                    maximum_corner_error_px=corner_error,
                    reduction=(raw / compensated if compensated else None))
    assert corner_error <= 1.0
    assert compensated <= .01
    assert raw > 0 and compensated <= raw / 10
    assert result.coordinate_space == "source_image_px"
    assert result.transform.direction == "source_to_target"
    assert result.current_placement == frames[1].placement
    assert result.transform.target_frame_ref == frames[1].placement.source_frame_ref.to_dict()
    assert all(not a.flags.writeable for a in (result.valid_overlap, result.difference, result.change_mask))
    valid = result.valid_overlap
    assert result.pixel_format == "bgr8"
    assert result.transform.overlap_ratio == result.diagnostics.overlap_fraction == valid.mean()
    assert result.transform.quality["overlap_ratio"] == valid.mean()
    assert result.transform.quality["overlap_policy"] == "full_bilinear_support"
    before_gray, after_gray = _scene(), cv2.cvtColor(current, cv2.COLOR_BGR2GRAY)
    raw_diff = cv2.absdiff(before_gray, after_gray)
    assert result.diagnostics.valid_pixel_count == int(valid.sum())
    assert raw == np.count_nonzero((raw_diff >= 20) & valid) / valid.sum()
    assert not result.difference[~valid].any() and not result.change_mask[~valid].any()
    if kind == "fractional":
        nearest = cv2.warpAffine(np.ones(valid.shape, np.uint8),
                                result.transform.normalized_matrix()[:2], (512, 384),
                                flags=cv2.INTER_NEAREST)
        assert np.count_nonzero((nearest != 0) & ~valid) > 0
        assert not valid[0, :].any() and not valid[:, 0].any()


@pytest.mark.parametrize("number", [1, 2])
def test_inserted_objects_keep_mask_recall_and_current_coordinates(tmp_path, number):
    before = _scene()
    truth = _matrix("translation")
    after = cv2.warpAffine(before, truth[:2], (512, 384))
    expected = np.zeros(before.shape, bool)
    boxes = ((160, 100, 32, 24), (310, 245, 28, 20))[:number]
    for x, y, width, height in boxes:
        after[y:y + height, x:x + width] = 255
        expected[y:y + height, x:x + width] = True
    result = compensated_change_2d(*_pair(before, after))
    _write_evidence(tmp_path, result, object_count=number)
    assert result.status == Status.CHANGED
    actual = result.change_mask != 0
    intersection = int(np.count_nonzero(expected & actual))
    iou = intersection / np.count_nonzero(expected | actual)
    recall = intersection / expected.sum()
    _write_evidence(tmp_path, result, object_count=number, iou=iou, recall=recall,
                    components=[asdict(item) for item in result.components])
    assert iou >= .8 and recall >= .9
    assert len(result.components) == number
    assert sum(item.area_px2 for item in result.components) == int(actual.sum())
    for component, box in zip(sorted(result.components, key=lambda c: c.bbox[0]), boxes):
        assert max(abs(a - b) for a, b in zip(component.bbox, box)) <= 1
        x, y, width, height = box
        assert np.linalg.norm(np.array(component.centroid)
                              - (x + (width - 1) / 2, y + (height - 1) / 2)) <= 1
    assert cv2.imwrite(str(tmp_path / "current.png"), after)
    assert cv2.imwrite(str(tmp_path / "expected-mask.png"), expected.astype(np.uint8) * 255)
    assert cv2.imwrite(str(tmp_path / "actual-mask.png"), result.change_mask)


def test_identity_pair_is_valid_no_change():
    result = compensated_change_2d(*_pair())
    assert result.status == Status.NO_CHANGE and result.changed is False
    assert not result.change_mask.any() and not result.components


@pytest.mark.parametrize("localized", [False, True])
def test_insufficient_texture_or_local_inliers_never_mean_no_change(localized):
    image = np.full((384, 512), 127, np.uint8)
    if localized:
        image[140:220, 210:290] = _scene()[140:220, 210:290]
    result = compensated_change_2d(*_pair(image))
    _unknown(result, Status.REGISTRATION_FAILED)
    if localized:
        assert result.reason == "insufficient_spatial_inliers"
        assert result.diagnostics.inlier_count >= 12
    else:
        assert result.reason == "insufficient_tracks"


def _tracks(source, target, params):
    return FeatureTrackSet2D(
        source_frame_ref=params.source_frame_ref, target_frame_ref=params.target_frame_ref,
        source_space=params.source_space, target_space=params.target_space,
        source_size=(512, 384), target_size=(512, 384),
        track_ids=tuple(range(len(source))), source_points=tuple(map(tuple, source)),
        target_points=tuple(map(tuple, target)), status=("valid",) * len(source),
        coverage=1.0,
    )


def test_widespread_outliers_cannot_supply_spatial_inlier_support(monkeypatch):
    rng = np.random.default_rng(8102026)
    cluster = rng.uniform((215, 145), (285, 215), size=(70, 2))
    spread = rng.uniform((10, 10), (490, 370), size=(30, 2))
    source = np.vstack((cluster, spread))
    target = source + (3, 2)
    target[70:] = rng.uniform((10, 10), (490, 370), size=(30, 2))
    monkeypatch.setattr(kernel, "sparse_tracks_lk", lambda a, b, p: _tracks(source, target, p))
    result = compensated_change_2d(*_pair())
    _unknown(result, Status.REGISTRATION_FAILED)
    assert result.reason == "insufficient_spatial_inliers"
    assert result.diagnostics.accepted_tracks == 100
    assert result.diagnostics.inlier_count >= 70
    assert max(result.diagnostics.inlier_hull_fractions) < .10


def test_residual_gate_is_independent_of_shared_ransac_acceptance(monkeypatch):
    # Controlled fit evidence, not an image-quality qualification case.
    source = np.array([(x, y) for y in (30, 100, 180, 270, 350)
                       for x in (30, 100, 200, 300, 400, 480)], dtype=float)
    target = source.copy()
    target[:, 0] += np.where(np.arange(len(source)) % 2, 1.6, -1.6)
    monkeypatch.setattr(kernel, "sparse_tracks_lk", lambda a, b, p: _tracks(source, target, p))

    def controlled_fit(tracks):
        return FrameTransform2D(
            matrix=np.eye(3), model="similarity", direction="source_to_target",
            source_space=tracks.source_space, target_space=tracks.target_space,
            source_frame_ref=tracks.source_frame_ref, target_frame_ref=tracks.target_frame_ref,
            source_size=tracks.source_size, target_size=tracks.target_size, valid=True,
            sample_count=len(source), inlier_count=len(source), residual=1.6,
            quality={"accepted_track_indices": list(range(len(source))),
                     "inlier_mask": [1] * len(source)},
        )

    monkeypatch.setattr(kernel, "estimate_global_motion_2d", controlled_fit)
    result = compensated_change_2d(*_pair())
    _unknown(result, Status.REGISTRATION_FAILED)
    assert result.reason == "inlier_residual_too_large"
    assert result.diagnostics.inlier_residual_median_px == pytest.approx(1.6)


@pytest.mark.parametrize("translation,reason", [
    (170, "motion_low_overlap"), (153.25, "full_bilinear_overlap_too_small"),
])
def test_both_overlap_refusals_are_distinct_from_registration(monkeypatch, translation, reason):
    source = np.array([(x, y) for y in (20, 100, 180, 270, 360)
                       for x in (20, 80, 140, 220, 300)], dtype=float)
    target = source + (translation, 0)
    monkeypatch.setattr(kernel, "sparse_tracks_lk", lambda a, b, p: _tracks(source, target, p))
    result = compensated_change_2d(*_pair())
    _unknown(result, Status.INSUFFICIENT_OVERLAP)
    assert result.reason == reason


@pytest.mark.parametrize("fault", [
    "dtype", "shape", "size", "space", "scale", "format", "writable", "strided",
    "revision", "ordinal", "pts", "bool_ordinal", "oversize", "evidence_budget",
])
def test_admission_refuses_before_snapshot(monkeypatch, fault):
    before, after = _pair()
    policy = CompensatedChangePolicy()
    if fault == "dtype":
        after = replace(after, image=after.image.astype(np.float32))
    elif fault == "shape":
        after = _frame(after.image[:-1], 1)
    elif fault == "size":
        after = replace(after, full_size=(511, 384))
    elif fault == "space":
        after = replace(after, coordinate_space="roi_px")
    elif fault == "scale":
        after = replace(after, processing_scale=.5)
    elif fault == "format":
        after = replace(after, pixel_format="rgb8")
    elif fault == "writable":
        after = replace(after, image=after.image.copy())
    elif fault == "strided":
        after = replace(after, image=after.image[:, ::-1])
    elif fault == "revision":
        after = replace(after, placement=replace(after.placement, timeline_revision=5))
    elif fault in ("ordinal", "pts", "bool_ordinal"):
        fields = {"ordinal": {"source_frame_ordinal": 3}, "pts": {"pts_ns": 0},
                  "bool_ordinal": {"source_frame_ordinal": True}}[fault]
        ref = replace(after.placement.source_frame_ref, **fields)
        after = replace(after, placement=replace(after.placement, source_frame_ref=ref))
    elif fault == "oversize":
        after = replace(after, image=np.zeros((1080, 1921), np.uint8))
    elif fault == "evidence_budget":
        policy = replace(policy, max_evidence_bytes=1024)
    def forbidden(*args):
        raise AssertionError("admission must precede any pixel snapshot")
    monkeypatch.setattr(kernel, "_snapshot", forbidden)
    result = compensated_change_2d(before, after, policy=policy)
    _unknown(result, Status.BUDGET_EXCEEDED if fault in ("oversize", "evidence_budget") else Status.INPUT_ERROR)


def test_real_pixel_hash_is_checked_before_lk(monkeypatch):
    before, after = _pair()
    monkeypatch.setattr(kernel, "sparse_tracks_lk", lambda *args: pytest.fail("unverified pixels reached LK"))
    result = compensated_change_2d(before, replace(after, pixel_sha256="0" * 64))
    _unknown(result, Status.INPUT_ERROR)
    assert result.reason == "pixel_hash_mismatch"


def test_evidence_admission_reserves_bounded_inlier_metadata(monkeypatch):
    # 8 KiB did not conservatively cover the bounded transform partitions/refs.
    before, after = _pair()
    old_estimate = 3 * before.image.size + 128 * 128 + 8192
    monkeypatch.setattr(kernel, "_snapshot", lambda *a: pytest.fail("underfunded evidence reached snapshot"))
    result = compensated_change_2d(
        before, after, policy=CompensatedChangePolicy(max_evidence_bytes=old_estimate)
    )
    _unknown(result, Status.BUDGET_EXCEEDED)
    assert result.reason == "evidence_bytes_limit"


@pytest.mark.parametrize("fields", [
    {"pixel_threshold": True}, {"pixel_threshold": 0}, {"minimum_component_area": 0},
    {"max_components": 129}, {"max_evidence_bytes": 8 * 1024 * 1024 + 1},
    {"max_elapsed_seconds": float("nan")},
])
def test_invalid_policy_does_not_get_clamped(fields):
    _unknown(compensated_change_2d(*_pair(), policy=replace(CompensatedChangePolicy(), **fields)),
             Status.INPUT_ERROR)


@pytest.mark.parametrize("stage", ["initial", "snapshot", "lk", "ransac", "support", "warp", "component", "success"])
def test_cancel_at_stage_boundaries_never_returns_completed_payload(monkeypatch, stage):
    event = Event()
    name = {"snapshot": "_snapshot", "lk": "sparse_tracks_lk", "ransac": "estimate_global_motion_2d",
            "support": "warp_with_forward_matrix", "warp": "warp_with_forward_matrix",
            "component": "ChangeComponent2D", "success": "CompensatedChangeResult2D"}.get(stage)
    if name is None:
        event.set()
    else:
        original = getattr(kernel, name)
        calls = 0
        def wrapped(*args, **kwargs):
            nonlocal calls
            value = original(*args, **kwargs)
            calls += 1
            if calls == (2 if stage == "warp" else 1):
                event.set()
            return value
        monkeypatch.setattr(kernel, name, wrapped)
    image = _scene()
    after = image.copy()
    after[100:124, 160:192] = 255
    result = compensated_change_2d(*_pair(image, after), cancelled=event.is_set)
    _unknown(result, Status.CANCELLED)
    if stage == "success":
        assert result.reason == "before_success"


def test_elapsed_budget_after_native_call_is_not_a_no_change(monkeypatch):
    now = 0.0
    original = kernel.sparse_tracks_lk
    monkeypatch.setattr(kernel, "monotonic", lambda: now)
    def delayed(*args):
        nonlocal now
        tracks = original(*args)
        now = 6.0
        return tracks
    monkeypatch.setattr(kernel, "sparse_tracks_lk", delayed)
    result = compensated_change_2d(*_pair())
    _unknown(result, Status.BUDGET_EXCEEDED)
    assert result.reason == "elapsed_time_limit"


def test_small_spots_are_fully_accounted_without_output_overflow(tmp_path):
    image = _scene()
    current = image.copy()
    for i in range(129):
        x, y = 8 + (i % 16) * 30, 8 + (i // 16) * 30
        patch = image[y:y + 2, x:x + 2]
        current[y:y + 2, x:x + 2] = np.where(patch >= 128, 0, 255)
    result = compensated_change_2d(*_pair(image, current))
    _write_evidence(tmp_path, result)
    assert result.status == Status.NO_CHANGE and result.changed is False
    assert result.policy.version == "u1-a-v2-area-stats"
    assert not result.change_mask.any() and result.components == ()
    d = result.diagnostics
    assert d.component_accounting_complete
    assert d.foreground_components == d.rejected_components == 129
    assert d.foreground_pixel_count == d.rejected_pixel_count == 129 * 4
    assert d.qualified_components == d.qualified_pixel_count == d.accepted_components == 0


def _component_stage(binary, policy=CompensatedChangePolicy(), check=lambda _: None):
    diagnostics = {}
    original_pixels = int(np.count_nonzero(binary))
    output, components = kernel._components(binary.copy(), original_pixels, policy, check, diagnostics)
    return output, components, diagnostics


@pytest.mark.parametrize("filled", [False, True])
def test_complete_raster_label_bound_and_small_component_accounting(monkeypatch, filled):
    binary = np.zeros((1080, 1920), np.uint8)
    if filled:
        binary[::2, ::2] = 255
    expected_count = 518400 if filled else 0
    native = kernel.cv2.connectedComponentsWithStats
    calls = []
    def counted(*args, **kwargs):
        calls.append(kwargs)
        return native(*args, **kwargs)
    monkeypatch.setattr(kernel.cv2, "connectedComponentsWithStats", counted)
    stages = []
    output, components, d = _component_stage(binary, check=stages.append)
    assert calls == [{"connectivity": 8, "ltype": cv2.CV_32S}]
    assert components == () and not output.any()
    assert d["component_accounting_complete"]
    assert d["foreground_components"] == d["rejected_components"] == expected_count
    assert d["foreground_pixel_count"] == d["rejected_pixel_count"] == expected_count
    assert d["qualified_components"] == d["qualified_pixel_count"] == 0
    assert stages.count("after_stats_block") == (16 if filled else 0)
    assert stages.count("after_mask_stripe") == 17


def _qualified_and_small_fixture(count):
    binary = np.zeros((384, 512), np.uint8)
    for i in range(count):
        x, y = 10 + (i % 16) * 20, 10 + (i // 16) * 14
        binary[y:y + 4, x:x + 8] = 255  # Exactly area 32.
    expected = binary.copy()
    for y in (240, 244, 248, 252, 256):
        binary[y, 400:431] = 255  # Exactly area 31.
    return binary, expected


def _inject_component_mask(monkeypatch, mask, on_checkpoint=None):
    # Component/lifecycle probe. Image-quality claims use the unmodified tests above.
    real_components = kernel._components
    def invoke(_binary, _pixels, policy, check, diagnostics):
        def checkpoint(stage):
            if on_checkpoint is not None:
                on_checkpoint(stage)
            check(stage)
        return real_components(mask.copy(), int(np.count_nonzero(mask)),
                               policy, checkpoint, diagnostics)
    monkeypatch.setattr(kernel, "_components", invoke)


@pytest.mark.parametrize("count", [128, 129])
def test_qualified_cap_after_full_accounting_never_truncates(monkeypatch, count):
    binary, expected = _qualified_and_small_fixture(count)
    _inject_component_mask(monkeypatch, binary)
    result = compensated_change_2d(*_pair())
    d = result.diagnostics
    assert d.component_accounting_complete
    assert d.foreground_components == count + 5
    assert d.foreground_pixel_count == count * 32 + 5 * 31
    assert d.qualified_components == count and d.qualified_pixel_count == count * 32
    assert d.rejected_components == 5 and d.rejected_pixel_count == 5 * 31
    if count == 129:
        _unknown(result, Status.BUDGET_EXCEEDED)
        assert result.reason == "qualified_component_count_limit"
        assert d.accepted_components is None
    else:
        assert result.changed is True and len(result.components) == count
        assert np.array_equal(result.change_mask, expected)
        assert all(item.area_px2 == 32 for item in result.components)


def _geometry_from_fixture_pixels(mask):
    ys, xs = np.nonzero(mask)
    return (int(xs.min()), int(ys.min()), int(xs.max() - xs.min() + 1),
            int(ys.max() - ys.min() + 1)), (float(xs.mean()), float(ys.mean())), len(xs)


def test_irregular_and_holed_objects_use_exact_current_pixel_geometry():
    first = np.zeros((120, 180), np.uint8)
    first[10:45, 12:17] = 255
    first[40:45, 12:51] = 255
    second = np.zeros_like(first)
    second[65:110, 90:155] = 255
    second[73:102, 98:147] = 0
    binary = first | second
    output, components, d = _component_stage(binary)
    assert np.array_equal(output, binary) and len(components) == 2
    for item, truth in zip(sorted(components, key=lambda c: c.bbox[1]), (first, second)):
        bbox, center, area = _geometry_from_fixture_pixels(truth)
        assert item.bbox == bbox and item.centroid == pytest.approx(center, abs=1e-12)
        assert item.area_px2 == area
    assert d["qualified_pixel_count"] == int(np.count_nonzero(binary))
    assert d["rejected_components"] == d["rejected_pixel_count"] == 0


def test_nested_rings_do_not_pay_repeated_bbox_descriptor_work():
    binary = np.zeros((384, 512), np.uint8)
    truths = []
    for inset in range(2, 62, 4):
        mask = np.zeros_like(binary)
        cv2.rectangle(mask, (inset, inset), (511 - inset, 383 - inset), 255, 1)
        truths.append(mask)
        binary |= mask
    output, components, d = _component_stage(binary)
    assert sum(c.bbox[2] * c.bbox[3] for c in components) > 8 * binary.size
    assert np.array_equal(output, binary) and len(components) == len(truths)
    for item, truth in zip(sorted(components, key=lambda c: c.bbox[0]), truths):
        bbox, center, area = _geometry_from_fixture_pixels(truth)
        assert item.bbox == bbox and item.centroid == pytest.approx(center, abs=1e-12)
        assert item.area_px2 == area
    assert d["qualified_pixel_count"] == int(np.count_nonzero(binary))


@pytest.mark.parametrize("stage,complete", [
    ("after_component_count", False), ("after_label_validation", False),
    ("after_stats_block", False), ("after_qualified_block", True),
    ("after_mask_stripe", True),
])
def test_cancellation_during_component_streams_never_publishes_partial_result(
    monkeypatch, stage, complete
):
    binary = np.zeros((384, 512), np.uint8)
    binary[::2, ::2] = 255  # More than one stats block; all area-rejected.
    cancelled = Event()
    _inject_component_mask(monkeypatch, binary,
                           lambda checkpoint: cancelled.set() if checkpoint == stage else None)
    result = compensated_change_2d(*_pair(), cancelled=cancelled.is_set)
    _unknown(result, Status.CANCELLED)
    assert result.reason == stage
    d = result.diagnostics
    assert d.component_accounting_complete is complete
    if complete:
        assert d.foreground_components == d.rejected_components == 49152
        assert d.foreground_pixel_count == d.rejected_pixel_count == 49152
        assert d.qualified_components == d.qualified_pixel_count == 0
    else:
        assert d.foreground_components is d.foreground_pixel_count is None
        assert d.qualified_components is d.qualified_pixel_count is None
        assert d.rejected_components is d.rejected_pixel_count is None


@pytest.mark.parametrize("fault", [
    "labels_shape", "labels_dtype", "negative_label", "high_label", "membership",
    "stats_shape", "stats_dtype", "invalid_area", "invalid_bbox", "wrong_total",
    "centroids_shape", "centroids_dtype", "centroid_nan", "centroid_range", "count",
])
def test_native_component_contract_rejected_before_lut(monkeypatch, fault):
    native = kernel.cv2.connectedComponentsWithStats
    def invalid(*args, **kwargs):
        count, labels, stats, centers = native(*args, **kwargs)
        if fault == "labels_shape": labels = labels[:, :-1].copy()
        elif fault == "labels_dtype": labels = labels.astype(np.uint16)
        elif fault == "negative_label": labels[0, 0] = -1
        elif fault == "high_label": labels[0, 0] = count
        elif fault == "membership": labels[0, 0] = 1
        elif fault == "stats_shape": stats = stats[:, :-1].copy()
        elif fault == "stats_dtype": stats = stats.astype(np.int64)
        elif fault == "invalid_area": stats[1, cv2.CC_STAT_AREA] = 0
        elif fault == "invalid_bbox": stats[1, cv2.CC_STAT_WIDTH] = 0
        elif fault == "wrong_total": stats[1, cv2.CC_STAT_AREA] -= 1
        elif fault == "centroids_shape": centers = centers[:, :1].copy()
        elif fault == "centroids_dtype": centers = centers.astype(np.float32)
        elif fault == "centroid_nan": centers[1, 0] = np.nan
        elif fault == "centroid_range": centers[1, 0] = -1
        elif fault == "count": count = 0
        return count, labels, stats, centers
    monkeypatch.setattr(kernel.cv2, "connectedComponentsWithStats", invalid)
    monkeypatch.setattr(kernel, "_qualified_components", lambda *a: pytest.fail("invalid native output reached LUT"))
    image = _scene()
    after = image.copy()
    after[100:124, 160:192] = 255
    result = compensated_change_2d(*_pair(image, after))
    _unknown(result, Status.COMPUTATION_FAILED)
    assert result.reason == "invalid_component_native_result"
    assert not result.diagnostics.component_accounting_complete
    assert result.diagnostics.qualified_components is None


def test_native_component_allocation_failure_has_no_result(monkeypatch):
    def exhausted(*args, **kwargs):
        raise MemoryError("component allocation")
    monkeypatch.setattr(kernel.cv2, "connectedComponentsWithStats", exhausted)
    result = compensated_change_2d(*_pair())
    _unknown(result, Status.BUDGET_EXCEEDED)
    assert result.reason == "allocation_failed"
    assert not result.diagnostics.component_accounting_complete


def test_kernel_import_does_not_load_qt():
    result = subprocess.run(
        [sys.executable, "-c", "import sys; import vision.cv_algorithms.compensated_change; "
         "assert not any(k.startswith(('PySide6', 'PyQt')) for k in sys.modules)"],
        cwd=Path(__file__).resolve().parents[1], capture_output=True, text=True, timeout=15,
    )
    assert result.returncode == 0, result.stdout + result.stderr
