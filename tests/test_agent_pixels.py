"""Local exact pixels, independently of any CV panel, frame decoder or model."""

from dataclasses import replace
from threading import Event
from types import SimpleNamespace
from unittest.mock import Mock

import numpy as np
import pytest
from PySide6.QtCore import QObject, QThreadPool

from ai_agent.chat.frame_read import AgentCVInputs, AgentPlace
from ai_agent.ui.agent_pixels import AgentPixels, _Pair, _compare


def _place(**changes):
    return replace(AgentPlace(kind="cv.run_current", phase="done", agent_key="screph:1", session_id="s",
                              method="Порог", cv_inputs=AgentCVInputs(("2", "uuid"), "source", "settings")), **changes)


@pytest.fixture
def masks(qtbot, monkeypatch):
    roi = [4, 6, 3, 2]
    monkeypatch.setattr("ai_agent.ui.agent_pixels.published_roi", lambda *args: tuple(roi))
    owner = QObject()
    cache = AgentPixels(owner)
    canvas = SimpleNamespace(image_source=SimpleNamespace(width=20, height=15))
    request = Mock()

    def publish(place, values):
        frame = SimpleNamespace(mask=values, data={"declared_result_kinds": ["mask"]})
        return cache.mask(place, request, frame, canvas)

    yield cache, publish, roi
    cache.clear()


def test_mask_preserves_levels_counts_and_prior_ownership(masks, qtbot):
    cache, publish, _ = masks
    raw = np.array([[0, 1, 0], [1, 2, 0]], dtype=np.uint8)
    first = publish(_place(), raw)
    raw.fill(0)
    second = publish(_place(cv_inputs=replace(first.cv_inputs, settings="different")),
                     np.array([[1, 0, 0], [2, 2, 0]], dtype=np.uint8))
    assert not cache.available(first)[0] and cache.available(second)[0]
    results = []
    cache.open(second, lambda pair, reason: results.append((pair, reason)))
    qtbot.waitUntil(lambda: len(results) == 1)
    (pair, reason), = results
    assert not reason and pair.offset == (4, 6)
    assert pair.before.pixelIndex(1, 0) == 1 and pair.before.pixelColor(1, 0).red() > 0
    assert pair.after.pixelIndex(0, 1) == 2 and pair.after.pixelColor(0, 1).red() == 255
    assert pair.changed == 3 and pair.added == pair.removed == 1
    assert pair.difference.pixelColor(0, 0).name() == "#00b6a0"
    assert pair.difference.pixelColor(1, 0).name() == "#ff9940"
    assert pair.difference.pixelColor(0, 1).name() == "#bf70ff"
    assert pair.difference.pixelColor(1, 1).alpha() == 0


@pytest.mark.parametrize("change", ["source", "subject", "session_id", "agent_key", "roi"])
def test_other_grid_or_dialogue_has_no_before(masks, change, qtbot):
    cache, publish, roi = masks
    first = publish(_place(), np.ones((2, 3), dtype=np.uint8))
    place = _place()
    if change == "roi":
        roi[0] += 1
    elif change == "source":
        place = replace(place, cv_inputs=replace(place.cv_inputs, source="other"))
    elif change == "subject":
        place = replace(place, cv_inputs=replace(place.cv_inputs, subject=("3", "uuid")))
    else:
        place = replace(place, **{change: "other"})
    current = publish(place, np.zeros((2, 3), dtype=np.uint8))
    results = []
    cache.open(current, lambda pair, reason: results.append(pair))
    qtbot.waitUntil(lambda: len(results) == 1)
    data, = results
    assert data.before is None and data.difference is None and data.changed is None and data.reason
    assert not cache.available(first)[0]


def test_cancel_pending_and_invalidation_drop_late_pixels(masks, monkeypatch, qtbot):
    cache, publish, _ = masks
    jobs, results = [], []
    pool = SimpleNamespace(start=jobs.append)
    monkeypatch.setattr(QThreadPool, "globalInstance", staticmethod(lambda: pool))
    current = publish(_place(), np.zeros((2, 3), dtype=np.uint8))
    cache.open(current, lambda *args: results.append(args))
    cache.cancel()
    cache.open(current, lambda *args: results.append(args))
    cache.prune(set())
    for job in jobs:
        job()
    assert len(jobs) == 2 and not results
    cache.open(current, lambda *args: results.append(args))
    assert len(results) == 1 and results[0][0] is None and results[0][1]
    stopped = Event()
    stopped.set()
    assert _compare(_Pair(current, None, np.ones((1, 2), dtype=np.uint8), None), stopped) is None


def test_reject_incompatible_mask_without_resampling(masks):
    cache, publish, _ = masks
    for pixels in (np.zeros((2, 3), dtype=float), np.ones((3, 2), dtype=np.uint8)):
        place = publish(_place(), pixels)
        assert not place.pixel_kind and place.reason and not cache.available(place)[0]
