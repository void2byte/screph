"""Verify exact template placement reuse through the recognition service."""
import hashlib
import json

import numpy as np
import pytest

from automation_runtime.recognition_reuse import ResultCache
from screph_client.contracts import RecognitionError
from tests.test_recognition_lan import (SUBJECT, _boxes, _frame, _project, _serving, _template,
                                        frame_client, served, verified_client)


TRACK = dict(subject_id=SUBJECT, track_id="c" * 32)


@pytest.fixture
def matches(monkeypatch):
    from screen_selector.cv.methods.gui_features import method

    calls = []
    original = method.template_match

    def count(image, template, **params):
        calls.append(image.shape)
        return original(image, template, **params)

    monkeypatch.setattr(method, "template_match", count)
    return calls


def test_track_follows_position_across_crops_with_current_provenance(frame_client, matches):
    client = frame_client
    revision = client.project("demo", prepare=[SUBJECT]).sha256

    def read(image, job=TRACK):
        row, = client.evaluate("demo", revision, image, [job])
        assert row["status"] in ("ok", "ok_empty"), row
        return row

    original = read(_frame())
    assert _boxes(original) == [(60, 40, 76, 52)]
    next_frame = _frame()
    next_frame[30, 50] = 123
    crop = [40, 20, 110, 80]
    sub = read(next_frame, dict(TRACK, crop=crop, search_hint=dict(point=[28, 26])))
    assert _boxes(sub) == [(20, 20, 36, 32)] and len(matches) == 1
    assert sub["metrics"]["cache_hit"] and sub["metrics"]["search_tiles"] == 0
    assert sub["detections"][0]["score"] == original["detections"][0]["score"]
    field = "frame_id" if client.frame_mode == "fast" else "frame_sha256"
    assert sub[field] != original[field]
    if field == "frame_sha256":
        assert sub[field] == hashlib.sha256(next_frame[20:80, 40:110].tobytes()).hexdigest()
    for region in sub["source_regions"]:
        assert region["provenance"]["runtime_" + field] == sub[field]
        assert region["provenance"]["input_roi_xyxy"] == [0, 0, 70, 60]
    # A query for all matches never inherits the tracked detection.
    next_frame[40:52, 80:96] = _template()
    assert sorted(_boxes(read(next_frame, {"subject_id": SUBJECT}))) == [(60, 40, 76, 52), (80, 40, 96, 52)]
    assert len(matches) == 2
    assert _boxes(read(_frame(at=(87, 30)))) == [(87, 30, 103, 42)]
    assert len(matches) == 3
    read(_frame(at=(87, 30)))
    assert len(matches) == 3
    assert _boxes(read(np.zeros_like(next_frame))) == []
    read(_frame(at=(87, 30)))
    assert len(matches) == 5


def test_tracking_uploads_only_a_small_patch_unless_the_frame_is_held(frame_client, matches):
    client = frame_client
    revision = client.project("demo", prepare=[SUBJECT]).sha256
    frame = _frame()
    frame.flags.writeable = False
    job = dict(TRACK, crop=[40, 20, 110, 80])
    patch, = client.evaluate("demo", revision, frame, [job])
    assert _boxes(patch) == [(20, 20, 36, 32)]
    assert job["crop"] == [40, 20, 110, 80]
    patch_bytes = frame[20:80, 40:110].nbytes
    assert patch_bytes < client.last_timing["request_bytes"] < frame.nbytes

    # The patch allocation is not a full-frame reference, but placement is global.
    full, = client.evaluate("demo", revision, frame, [TRACK])
    assert _boxes(full) == [(60, 40, 76, 52)] and full["metrics"]["cache_hit"]
    assert client.last_timing["request_bytes"] > frame.nbytes
    other, = client.evaluate("demo", revision, frame, [dict(TRACK, crop=[50, 30, 120, 90])])
    assert _boxes(other) == [(10, 10, 26, 22)] and len(matches) == 1
    assert client.last_timing["request_bytes"] < patch_bytes
    if client.frame_mode == "fast":
        assert other["frame_id"] == full["frame_id"] + "/50,30,120,90"
        assert patch["frame_id"] != full["frame_id"]
    else:
        assert patch["frame_sha256"] == hashlib.sha256(frame[20:80, 40:110].tobytes()).hexdigest()


def test_invalid_tracking_window_is_rejected_before_matching(served, matches):
    client = served.client
    revision = client.project("demo").sha256
    frame = _frame()
    head = dict(project="demo", project_sha256=revision, frame_mode="fast", frame=0,
                frame_shape=frame.shape, jobs=[TRACK])
    for window in ([-1, 0, 200, 120], [0, 1, 200, 120], [True, 0, 201, 120], [0, 0]):
        with pytest.raises(RecognitionError, match="track_window_invalid"):
            client._ask("/evaluate", dict(head, track_window=window), [frame], timeout=10)
    assert not matches


def test_track_reuses_only_an_unchanged_exhaustive_miss(frame_client, matches):
    client = frame_client
    revision = client.project("demo", prepare=[SUBJECT]).sha256
    frame = _frame(at=(87, 30))

    def read(job):
        row, = client.evaluate("demo", revision, frame, [job])
        assert row["status"] in ("ok", "ok_empty"), row
        return row

    hint = dict(region=[-10, -5, 84, 80], point=[30, 30])
    job = dict(TRACK, search_hint=hint)
    original = read(job)
    assert not _boxes(original)
    frame[5, 85] ^= 1  # outside the search
    repeated = read(job)
    assert not _boxes(repeated) and len(matches) == 1
    assert repeated["metrics"]["cache_hit"] and repeated["metrics"]["search_tiles"] == 0
    assert repeated["metrics"]["best_score"] == original["metrics"]["best_score"]
    frame[0, 0, 0] ^= 1  # the clipped top-left must not be interpreted as a negative slice
    assert not _boxes(read(job)) and len(matches) == 2
    frame[79, 83, 0] ^= 1  # the very last pixel matters
    assert not _boxes(read(job)) and len(matches) == 3
    assert not _boxes(read(dict(TRACK, search_hint=dict(hint, point=[31, 30]))))
    assert len(matches) == 4
    assert _boxes(read(TRACK)) == [(87, 30, 103, 42)]
    frame[:] = 0
    assert not _boxes(read(TRACK)) and len(matches) == 6
    assert not _boxes(read(TRACK)) and len(matches) == 6
    frame[20:32, 11:27] = _template()
    assert _boxes(read(TRACK)) == [(11, 20, 27, 32)] and len(matches) == 7


def test_near_and_expanded_misses_do_not_evict_each_other(served, matches):
    client = served.client
    revision = client.project("demo").sha256
    frame = np.zeros_like(_frame())
    near = dict(TRACK, crop=[40, 20, 110, 80])

    def read(job):
        row, = client.evaluate("demo", revision, frame, [job])
        assert row["status"] in ("ok", "ok_empty"), row
        return row

    for job in (near, TRACK, near, TRACK):
        assert not _boxes(read(job))
    assert len(matches) == 2
    frame[80:92, 130:146] = _template()
    assert read(near)["metrics"]["cache_hit"]
    assert _boxes(read(TRACK)) == [(130, 80, 146, 92)]
    assert len(matches) == 3
    # A subsequent successful match clears both old empty scopes.
    assert not _boxes(read(near)) and len(matches) == 4


@pytest.mark.parametrize("method", ["ccorr_normed", "sqdiff_normed"])
def test_mask_ignores_only_transparent_pixels_at_the_matched_scale(tmp_path, method, matches):
    import cv2

    alpha = np.full((12, 16), 255, np.uint8)
    alpha[:, :6] = 0
    alpha[:, 6] = 64
    path = _project(tmp_path, alpha=alpha)
    document = json.loads(path.read_bytes())
    params = document["gui_elements"][0]["properties"]["cv_compute_binding"]["params"]
    params.update(method=method, scale_min=1.5, scale_max=1.5)
    path.write_text(json.dumps(document), encoding="utf-8")
    frame = np.full((120, 200, 3), 20, dtype=np.uint8)
    frame[40:58, 60:84] = cv2.resize(_template(), (24, 18), interpolation=cv2.INTER_AREA)
    with _serving(path, tmp_path) as session:
        client = session.client
        revision = client.project("demo").sha256

        def verify(count):
            row, = client.evaluate("demo", revision, frame, [TRACK])
            assert _boxes(row) == [(60, 40, 84, 58)]
            assert len(matches) == count

        verify(1)
        frame[40:58, 60:69] = 225
        verify(1)
        frame[40, 69, 0] ^= 1  # partial alpha is part of the actual OpenCV mask
        verify(2)
        frame[44, 80, 2] ^= 1
        verify(3)


@pytest.mark.parametrize("edges,transparent", [(True, False), (False, True)])
def test_edge_or_unmasked_transparent_template_bypasses_reuse(tmp_path, matches, edges, transparent):
    alpha = np.full((12, 16), 255, np.uint8)
    alpha[:, 0] = 0
    source = _project(tmp_path, alpha=alpha if transparent else None)
    document = json.loads(source.read_bytes())
    params = document["gui_elements"][0]["properties"]["cv_compute_binding"]["params"]
    params.update(method="ccoeff_normed", use_edges=edges, threshold=.65)
    source.write_text(json.dumps(document), encoding="utf-8")
    with _serving(source, tmp_path) as session:
        client = session.client
        revision = client.project("demo").sha256
        for _ in range(2):
            row, = client.evaluate("demo", revision, _frame(), [TRACK])
            assert _boxes(row) == [(60, 40, 76, 52)]
            assert not row["metrics"].get("cache_hit")
        assert len(matches) == 2


def test_tracks_are_isolated_and_respect_the_search_bounds(served, verified_client, matches):
    client = served.client
    revision = client.project("demo").sha256
    for reader, job in [(client, TRACK), (client, dict(TRACK, track_id="d"*32)), (verified_client, TRACK)]:
        reader.evaluate("demo", revision, _frame(), [job])
    assert len(matches) == 3
    for restriction in (dict(search_hint=dict(region=[0, 0, 59, 90])), dict(crop=[0, 0, 59, 90])):
        client.evaluate("demo", revision, _frame(), [TRACK])
        row, = client.evaluate("demo", revision, _frame(), [dict(TRACK, **restriction)])
        assert not _boxes(row)
    with pytest.raises(RecognitionError, match="track_id_invalid"):
        client.evaluate("demo", revision, _frame(), [dict(TRACK, track_id=True)])


def test_result_cache_bounds_lifetime_and_isolation():
    clock = [0.]
    cache = ResultCache(lambda: clock[0], 10., capacity=2, max_bytes=20)
    cache.put("x", [1])
    cache.put("y", [2])
    cache.get("x").clear()
    cache.put("z", [3])
    assert cache.get("y") is None and cache.get("x") == [1]
    cache.put("z", "z" * 17)
    assert cache.get("x") is None
    clock[0] = 10.
    assert cache.get("z") is None
    cache.close()
    cache.put("x", [4])
    assert cache.get("x") is None


@pytest.mark.parametrize("position, misses, send, percent, compact", [
    (False, False, False, 25, False),
    (True, False, True, 17, False),
    (False, True, True, 18, True),
    (True, True, False, 100, False),
])
def test_service_controls_are_independent(tmp_path, position, misses, send, percent, compact):
    settings = dict(reuse_position=position, reuse_misses=misses, send_tracked_crop=send,
                    tracked_crop_percent=percent, reuse_ttl_s=7, reuse_entries=42, reuse_mib=2)
    with _serving(_project(tmp_path), tmp_path, reuse=settings) as session:
        client = session.client
        assert client.status()["recognition"]["reuse"].items() >= settings.items()
        revision = client.project("demo").sha256
        job = dict(TRACK, crop=[40, 20, 110, 80])  # 17.5% of the frame
        for pixels, hit, present in ((_frame(), position, True), (np.zeros_like(_frame()), misses, False)):
            for expected in (False, hit):
                row, = client.evaluate("demo", revision, pixels.copy(), [job])
                assert bool(_boxes(row)) == present
                assert bool(row["metrics"].get("cache_hit")) == expected
                assert (client.last_timing["request_bytes"] < pixels.nbytes) == compact


def test_service_imports_only_the_desktop_reuse_controls(tmp_path):
    from types import SimpleNamespace
    from automation_runtime.recognition_lan_server import _reuse_settings
    from vision.recognition_options import REUSE_DEFAULTS

    profile = tmp_path / "settings.json"
    standalone = SimpleNamespace(**dict(REUSE_DEFAULTS, reuse_text=False))
    assert _reuse_settings(standalone)["reuse_text"] is False
    assert _reuse_settings(standalone, profile) == REUSE_DEFAULTS
    prefs = dict(projects="other", port=12345, reuse_misses=False, reuse_entries=16)
    profile.write_text(json.dumps({"cv": {"ocr": {"server": prefs}}}), encoding="utf-8")
    before = profile.read_bytes()
    assert _reuse_settings(standalone, profile) == dict(REUSE_DEFAULTS, reuse_misses=False, reuse_entries=16)
    assert profile.read_bytes() == before
    for key, value in (("tracked_crop_percent", 101), ("reuse_ttl_s", 0), ("reuse_entries", True),
                       ("reuse_mib", 129), ("reuse_text", "false")):
        profile.write_text(json.dumps({"cv": {"ocr": {"server": {key: value}}}}), encoding="utf-8")
        with pytest.raises(ValueError, match=key):
            _reuse_settings(standalone, profile)
