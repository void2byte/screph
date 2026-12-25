"""Actual Capture storage/timeline selection, without sources or device input."""
from copy import deepcopy

import pytest

from screen_selector.capture.plugin_ports import build_plugin_services
from screen_selector.cv.timeline.selection import persistence
from screen_selector.cv.timeline.selection.models import TimelineInterval, TimelineIntervalSelection, TimelineSelectionSnapshot
from tests.test_capture_opening_frame import capture_factory, frame


@pytest.fixture
def capture(capture_factory, monkeypatch, tmp_path):
    monkeypatch.setattr(persistence, "get_runtime_file", lambda *parts: tmp_path.joinpath("timeline-state", *parts))
    widget = capture_factory()
    assert widget.workspace_plugin_host is not None
    for color in ("red", "green", "blue", "white"):
        widget.controller.model.add_frame(frame(color))
    widget.apply_timeline_selection_snapshot(None)
    state = {"active": True}

    def guard():
        if not state["active"]:
            raise RuntimeError("inactive")

    service = build_plugin_services(widget)["capture.workspace"](guard)
    return widget, service, state


def _selection():
    return {"selections": [{"selection_id": "reviewed", "start_frame": 1, "end_frame": 2,
                             "label": "Reviewed", "tags": ["test"]}], "active_selection_id": "reviewed"}


def test_capture_selection_real_owner_apply_one_use_and_detached_preview(capture):
    widget, service, _ = capture
    before = service.snapshot()
    preview = service.preview_selection(_selection(), expected_revision=before["revision"])
    preview["after"]["selections"][0]["end_frame"] = 3
    assert service.snapshot()["selections"] == before["selections"]
    result = service.apply_selection(preview["token"])
    assert widget.get_selected_timeline_frame_ranges() == ((1, 2),)
    assert result["changed"] and result["revision"] != before["revision"]
    assert result["selection"]["selections"][0]["label"] == "Reviewed"
    with pytest.raises(ValueError, match="preview_expired"):
        service.apply_selection(preview["token"])


@pytest.mark.parametrize("change", ["selection", "frames", "inactive", "discard"])
def test_capture_apply_rejects_external_revision_or_revoked_scope(capture, change):
    widget, service, state = capture
    preview = service.preview_selection(_selection(), expected_revision=service.snapshot()["revision"])
    if change == "selection":
        row = TimelineIntervalSelection(TimelineInterval(0, 0), selection_id="external")
        widget.apply_timeline_selection_snapshot(TimelineSelectionSnapshot((row,), row))
    elif change == "frames":
        widget.controller.model.add_frame(frame("black"))
    elif change == "inactive":
        state["active"] = False
    else:
        service.discard(preview["token"])
    with pytest.raises((ValueError, RuntimeError)):
        service.apply_selection(preview["token"])
    assert widget.get_selected_timeline_frame_ranges() != ((1, 2),)


@pytest.mark.parametrize("bad", ["overlap", "bounds", "active", "extra", "bool"])
def test_capture_finite_schema_rejects_invalid_selection_before_effect(capture, bad):
    widget, service, _ = capture
    before = service.snapshot()["selections"]
    payload = deepcopy(_selection())
    if bad == "overlap":
        payload["selections"].append({"selection_id": "other", "start_frame": 2, "end_frame": 3})
    elif bad == "bounds":
        payload["selections"][0]["end_frame"] = 4
    elif bad == "active":
        payload["active_selection_id"] = "missing"
    elif bad == "extra":
        payload["path"] = "not a file port"
    else:
        payload["selections"][0]["start_frame"] = True
    with pytest.raises(Exception):
        service.preview_selection(payload, expected_revision=service.snapshot()["revision"])
    assert service.snapshot()["selections"] == before


def test_active_real_timeline_gesture_blocks_reviewed_write(capture):
    widget, service, _ = capture
    preview = service.preview_selection(_selection(), expected_revision=service.snapshot()["revision"])
    timeline = widget.get_timeline_presentation_host()
    timeline._selection_controller.begin_interval(0, additive=False)
    with pytest.raises(RuntimeError, match="gesture_active"):
        service.apply_selection(preview["token"])
    assert widget.get_timeline_selection_snapshot().active.is_draft
