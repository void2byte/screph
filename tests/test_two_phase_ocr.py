from dataclasses import replace
from hashlib import sha256
from threading import Event

import numpy as np
import pytest

from vision.two_phase_ocr import (
    OCRMode, OCRProfile, OCRReading, OCRReadStatus, OCRRecipe, OCRSource, OCRState, TwoPhaseOCR,
)


def profile(mode=OCRMode.SPECULATIVE, *, timeout=2, parameters=None):
    fast = OCRRecipe("tesseract", "recipe-1", timeout, parameters or {})
    accurate = None if mode is OCRMode.FAST_ONLY else OCRRecipe("rapidocr", "recipe-2", timeout)
    return OCRProfile("read-1", mode, fast, accurate)


def image():
    return np.arange(36, dtype=np.uint8).reshape(3, 4, 3)


def source(frame, sequence=1, revision=0):
    return OCRSource("window-1", revision, sequence, sha256(frame.tobytes()).hexdigest(), 4, 3)


def submit(owner, frame=None, *, sequence=1, revision=0, roi=(1, 1, 2, 1), settings=None, channel="default"):
    if frame is None:
        frame = image()
    return owner.submit(frame, source=source(frame, sequence, revision), roi=roi,
                        profile=settings or profile(), channel=channel)


def text(value, engine="test"):
    return OCRReading(OCRReadStatus.TEXT, value, {"engine": engine})


def test_engines_overlap_on_one_frozen_crop_and_fast_result_arrives_early():
    fast_started, accurate_started, release = Event(), Event(), Event()
    frame = image()
    seen = []

    def fast(crop, recipe, remaining):
        seen.append(crop)
        fast_started.set()
        assert accurate_started.wait(1)
        assert remaining > 0 and recipe.name == "tesseract"
        return text("Cafe\u0301\r\n123")

    def accurate(crop, recipe, remaining):
        seen.append(crop)
        accurate_started.set()
        assert release.wait(1)
        return text("Café\n123", "verifier")

    owner = TwoPhaseOCR(fast, accurate)
    try:
        handle = submit(owner, frame)
        assert fast_started.wait(1) and accurate_started.wait(1)
        assert handle.wait_preliminary(1).state is OCRState.PRELIMINARY
        assert handle.wait_final() is None
        assert seen[0] is seen[1]
        with pytest.raises(ValueError):
            seen[0].setflags(write=True)
        original = frame[1:2, 1:3].copy()
        frame[:] = 0
        np.testing.assert_array_equal(seen[0], original)
        release.set()
        settled = handle.wait_final(1)
        assert settled.state is OCRState.AGREEMENT
        assert settled.fast.text == "Cafe\u0301\r\n123"
        assert settled.accurate.provenance["engine"] == "verifier"
    finally:
        release.set()
        assert owner.close(2)


@pytest.mark.parametrize(("fast", "accurate", "state"), [
    (text("75.1"), text("751"), OCRState.MISMATCH),
    (text("7 51"), text("751"), OCRState.MISMATCH),
    (text("O"), text("0"), OCRState.MISMATCH),
    (text("Dock"), text("dock"), OCRState.MISMATCH),
    (text("A"), OCRReading(OCRReadStatus.EMPTY, provenance={"engine": "verifier"}), OCRState.MISMATCH),
    (OCRReading(OCRReadStatus.EMPTY, provenance={"engine": "fast"}),
     OCRReading(OCRReadStatus.EMPTY, provenance={"engine": "verifier"}), OCRState.NO_TEXT),
    (text("A"), {}, OCRState.VERIFICATION_FAILED),
    ({}, text("A"), OCRState.FAST_FAILED),
])
def test_verified_terminal_consensus_keeps_both_readings_and_never_selects_a_winner(fast, accurate, state):
    owner = TwoPhaseOCR(lambda *_: fast, lambda *_: accurate)
    try:
        handle = submit(owner, settings=profile(OCRMode.VERIFIED))
        with pytest.raises(ValueError, match="terminal"):
            handle.wait_preliminary(1)
        result = handle.wait_final(1)
        assert result.state is state
        if state is OCRState.MISMATCH:
            assert result.fast is fast and result.accurate is accurate
    finally:
        assert owner.close(2)


def test_fast_only_never_calls_accurate_and_keeps_deeply_frozen_owner_metadata():
    raw = {"ocr_lines": [{"box": [1, 2, 3, 4]}]}
    settings = {"nested": {"scales": [1, 2]}}
    value = OCRReading(OCRReadStatus.TEXT, "8", {"backend": "tesseract"}, raw)
    chosen = profile(OCRMode.FAST_ONLY, parameters=settings)
    settings["nested"]["scales"].append(3)
    raw["ocr_lines"][0]["box"].clear()
    accurate = Event()

    owner = TwoPhaseOCR(lambda *_: value, lambda *_: accurate.set())
    try:
        result = submit(owner, settings=chosen).wait_preliminary(1)
        assert result.state is OCRState.FAST_ONLY
        assert result.binding.profile.fast.parameters["nested"]["scales"] == (1, 2)
        assert result.fast.payload["ocr_lines"][0]["box"] == (1, 2, 3, 4)
        assert not accurate.is_set()
    finally:
        assert owner.close(2)


def test_verified_stays_pending_until_verifier_and_cancellation_after_fast_cannot_publish():
    release = Event()
    owner = TwoPhaseOCR(lambda *_: text("22"), lambda *_: (release.wait(1), text("22"))[1])
    try:
        old = submit(owner)
        assert old.wait_preliminary(1).state is OCRState.PRELIMINARY
        assert old.cancel() and not old.cancel()
        assert not old.is_current()
        assert old.wait_final().state is OCRState.CANCELLED
        new = submit(owner, sequence=2, settings=profile(OCRMode.VERIFIED))
        assert new.snapshot().fast is None and new.wait_final() is None
        release.set()
        assert new.wait_final(1).state is OCRState.AGREEMENT
        assert old.snapshot().state is OCRState.CANCELLED
    finally:
        release.set()
        assert owner.close(2)


def test_exact_dedupe_different_roi_supersession_and_draining_capacity():
    blocked, release = Event(), Event()

    def accurate(*_):
        blocked.set()
        assert release.wait(1)
        return text("row")

    owner = TwoPhaseOCR(lambda *_: text("row"), accurate, max_in_flight=2)
    try:
        old = submit(owner)
        assert blocked.wait(1)
        assert submit(owner) is old
        new = submit(owner, roi=(0, 0, 2, 1))
        assert old.wait_final().state is OCRState.SUPERSEDED
        assert not old.is_current() and new.is_current()
        assert old.binding.crop_sha256 != new.binding.crop_sha256
        with pytest.raises(RuntimeError, match="in-flight"):
            submit(owner, sequence=2)
        assert new.is_current()
        release.set()
        assert new.wait_final(1).state is OCRState.AGREEMENT
        assert old.snapshot().state is OCRState.SUPERSEDED
    finally:
        release.set()
        assert owner.close(2)


def test_source_revision_and_hash_are_validated_without_silent_resize_or_rebinding():
    owner = TwoPhaseOCR(lambda *_: text("row"))
    frame = image()
    settings = profile(OCRMode.FAST_ONLY)
    try:
        handle = submit(owner, frame, revision=2, sequence=3, settings=settings)
        assert handle.wait_final(1).state is OCRState.FAST_ONLY
        with pytest.raises(ValueError, match="precedes"):
            submit(owner, frame, revision=2, sequence=2, settings=settings)
        with pytest.raises(ValueError, match="precedes"):
            submit(owner, frame, revision=1, sequence=4, settings=settings)
        with pytest.raises(ValueError, match="digest"):
            owner.submit(frame, source=replace(source(frame), frame_sha256="a" * 64),
                         roi=(0, 0, 1, 1), profile=settings)
        with pytest.raises(ValueError, match="dimensions"):
            owner.submit(frame, source=replace(source(frame), width=8),
                         roi=(0, 0, 1, 1), profile=settings)
        with pytest.raises(ValueError, match="outside"):
            submit(owner, frame, roi=(3, 0, 2, 1), settings=settings)
        with pytest.raises(ValueError, match="identity changed"):
            submit(owner, np.zeros_like(frame), revision=2, sequence=3, settings=settings)
        assert handle.is_current()
    finally:
        assert owner.close(2)


def test_close_cancels_immediately_and_reports_actual_drain_even_if_callback_blocks():
    started, release_reader, callback, release_sink = Event(), Event(), Event(), Event()

    def accurate(*_):
        started.set()
        assert release_reader.wait(2)
        return text("row")

    def sink(event):
        if event.state is OCRState.CANCELLED:
            callback.set()
            assert release_sink.wait(2)

    owner = TwoPhaseOCR(lambda *_: text("row"), accurate, event_sink=sink)
    try:
        handle = submit(owner)
        assert started.wait(1)
        assert owner.close(0) is False
        assert callback.wait(1)
        assert handle.wait_final().state is OCRState.CANCELLED
        assert not handle.is_current()
        with pytest.raises(RuntimeError, match="closed"):
            submit(owner, sequence=2)
        release_reader.set()
        assert owner.close(0) is False
        release_sink.set()
        assert owner.close(2)
    finally:
        release_reader.set()
        release_sink.set()
        owner.close(2)


def test_callback_errors_are_observable_and_transitions_delivered_once_in_order():
    events = []
    release = Event()

    def sink(event):
        events.append(event.state)
        if event.state is OCRState.PRELIMINARY:
            raise OSError("sink offline")

    owner = TwoPhaseOCR(lambda *_: text("4"), lambda *_: (release.wait(1), text("5"))[1], event_sink=sink)
    try:
        handle = submit(owner)
        assert handle.wait_preliminary(1).state is OCRState.PRELIMINARY
        release.set()
        assert handle.wait_final(1).state is OCRState.MISMATCH
        assert owner.close(2)
        assert events == [OCRState.PRELIMINARY, OCRState.MISMATCH]
        assert handle.sink_errors == ("OSError: sink offline",)
    finally:
        release.set()
        owner.close(2)


def test_recipe_timeout_counts_work_queue_and_late_success_is_failure():
    running, release = Event(), Event()

    def fast(*_):
        running.set()
        assert release.wait(1)
        return text("late")

    owner = TwoPhaseOCR(fast, max_in_flight=2)
    try:
        short = profile(OCRMode.FAST_ONLY, timeout=0.01)
        first = submit(owner, settings=short)
        assert running.wait(1)
        second = submit(owner, channel="other", settings=short)
        assert second.wait_final(0.05) is None
        release.set()
        for handle in (first, second):
            result = handle.wait_final(1)
            assert result.state is OCRState.FAST_FAILED
            assert "deadline" in result.fast.error
    finally:
        release.set()
        owner.close(2)
