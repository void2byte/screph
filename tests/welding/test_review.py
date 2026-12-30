from dataclasses import replace
import json

import numpy as np
import pytest

from mode_plugins.api import ImageSnapshot
from mode_plugins.welding.extraction import extract
from mode_plugins.welding.model import Parameters, Source, from_dict
from mode_plugins.welding.persistence import load, save


def snapshot(*, horizontal=False, multiple=False):
    image = np.full((120, 160, 3), 180, np.uint8)
    image[:, 70:78] = 20
    if multiple:
        image[:, 110:116] = 20
    if horizontal:
        image = np.ascontiguousarray(image.transpose(1, 0, 2))
    h, w = image.shape[:2]
    return ImageSnapshot(image, "fixture:plates", 4, (20., 30., float(w * 2), float(h * 2)))


def review_for(snap):
    source = Source.capture(snap)
    return extract(snap.image, source, (0, 0, source.width, source.height), Parameters())


@pytest.mark.parametrize("horizontal", [False, True])
def test_visible_gap_maps_from_image_roi_to_source_pixels(horizontal):
    snap = snapshot(horizontal=horizontal)
    result = review_for(snap)
    assert result.outcome == "found"
    candidate, = result.candidates
    assert candidate.gap_image_px == 8
    assert candidate.support == 1
    assert candidate.status == "review"
    if horizontal:
        assert candidate.start == (20., 177.)
        assert candidate.end == (258., 177.)
    else:
        assert candidate.start == (167., 30.)
        assert candidate.end == (167., 268.)
    assert result.coordinate_space == "source_image_px"


def test_blank_and_ambiguous_do_not_claim_a_single_seam():
    blank = snapshot()
    blank.image[:] = 100
    assert review_for(blank).outcome == "empty"
    assert review_for(blank).candidates == ()
    ambiguous = review_for(snapshot(multiple=True))
    assert ambiguous.outcome == "ambiguous"
    assert len(ambiguous.candidates) == 2
    assert all(c.status == "review" for c in ambiguous.candidates)


def test_interrupted_gap_and_single_plate_edge_are_rejected():
    snap = snapshot()
    snap.image[35:90] = 180
    assert not review_for(snap).candidates
    snap.image[:] = 180
    snap.image[:, 70:] = 20
    assert not review_for(snap).candidates


def test_roi_is_not_silently_expanded_or_clipped():
    snap = snapshot()
    source = Source.capture(snap)
    assert extract(snap.image, source, (0, 0, 50, 120), Parameters()).outcome == "empty"
    for roi in ((-1, 0, 160, 120), (0, 0, 161, 120), (0, 0, 7, 120)):
        with pytest.raises(ValueError, match="ROI"):
            extract(snap.image, source, roi, Parameters())


def test_acceptance_requires_exact_source_and_edit_invalidates_measurements():
    result = review_for(snapshot())
    candidate, = result.candidates
    accepted = result.decide(candidate.id, "accepted", result.source)
    assert accepted.candidates[0].status == "accepted"
    with pytest.raises(ValueError, match="Source changed"):
        accepted.decide(candidate.id, "accepted", replace(result.source, revision=5))
    changed_pixels = snapshot()
    changed_pixels.image[0, 0] = 0
    assert not accepted.current(Source.capture(changed_pixels))
    edited = accepted.edit(candidate.id, candidate.end, candidate.start)
    assert edited.candidates[0].status == "review"
    assert edited.candidates[0].gap_image_px is None
    assert edited.candidates[0].support is None
    assert edited.candidates[0].manual_edits == 1
    assert edited.candidates[0].origin == "axis_gap_v1"


def test_roundtrip_and_invalid_json_preserve_no_execution_contract(tmp_path):
    result = review_for(snapshot())
    candidate, = result.candidates
    result = result.decide(candidate.id, "accepted", result.source)
    path = tmp_path / "review.json"
    save(path, result)
    assert load(path) == result
    data = json.loads(path.read_text(encoding="utf-8"))
    assert data["schema"] == "screph.welding.review"
    assert data["version"] == 1
    assert data["source"]["digest"] == result.source.digest
    data["candidates"][0]["start"] = [float("nan"), 30]
    with pytest.raises(ValueError):
        from_dict(data)
    path.write_text('{"version":1,"version":1}', encoding="utf-8")
    with pytest.raises(ValueError, match="Duplicate"):
        load(path)
    path.write_bytes(b" " * 512_001)
    with pytest.raises(ValueError, match="512"):
        load(path)


def test_failed_atomic_publish_preserves_old_document(tmp_path, monkeypatch):
    from mode_plugins.welding import persistence
    path = tmp_path / "review.json"
    result = review_for(snapshot())
    save(path, result)
    previous = path.read_bytes()
    def fail(*args):
        raise OSError("replacement denied")
    monkeypatch.setattr(persistence.os, "replace", fail)
    with pytest.raises(OSError):
        save(path, result.add_manual())
    assert path.read_bytes() == previous
    assert list(tmp_path.glob(".welding-*")) == []


def test_cancellation_is_observed_before_processing():
    snap = snapshot()
    def cancelled():
        raise RuntimeError("cancelled")
    with pytest.raises(RuntimeError, match="cancelled"):
        source = Source.capture(snap)
        extract(snap.image, source, (0, 0, source.width, source.height), Parameters(), cancelled)
