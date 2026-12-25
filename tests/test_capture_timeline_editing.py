from types import SimpleNamespace
from unittest.mock import Mock
from copy import deepcopy
from contextlib import nullcontext

import pytest
from PySide6.QtWidgets import QApplication, QMessageBox
from PySide6.QtGui import QPixmap

from screen_selector.capture.application import timeline_editing
from screen_selector.capture.controller import ScreenCaptureController
from screen_selector.capture.model import ScreenCaptureModel
from screen_selector.capture.ui.capture_preview_panel import _ScaledPreviewLabel
from screen_selector.selector.application.capture_bridge import CaptureBridge


_APP = QApplication.instance() or QApplication([])


def _owner():
    frames = SimpleNamespace(timeline_id="timeline", timeline_revision=1, count=8)
    frames.get_frame_count = lambda: frames.count
    frames.has_external_source = lambda: False
    model = SimpleNamespace(
        frame_manager=frames,
        get_frame_count=frames.get_frame_count,
        set_current_frame=Mock(),
    )

    def delete(ranges, **_kwargs):
        count = sum(end - start + 1 for start, end in ranges)
        frames.count -= count
        frames.timeline_revision += 1
        return count

    model.delete_frame_ranges = Mock(side_effect=delete)
    owner = SimpleNamespace(
        model=model,
        view=Mock(),
        source_controller=SimpleNamespace(is_stream_active=False, is_media_update_pending=False),
        parent_widget=None,
        playback_controller=Mock(),
        _cleanup_started=False,
        is_recording=lambda: False,
        is_paused=lambda: False,
        _has_active_video_cut_worker=lambda: False,
        _selected_timeline_frame_ranges=lambda: [(2, 4)],
        _resolve_frame_bound_delete_policy=Mock(return_value="keep_invalid"),
        _remap_timeline_view_frame_bound_data_after_delete=Mock(),
        _selected_timeline_track_item={"payload": {"frame_index": 5}},
        _bounded_current_frame=lambda count: min(5, count - 1),
        _sync_preview_to_current_frame=Mock(),
        _update_action_cv_input_availability=Mock(),
        timeline_edit_history=SimpleNamespace(edit=lambda _label: nullcontext()),
    )
    owner.has_pending_media_import = lambda: owner.source_controller.is_media_update_pending
    return owner


@pytest.mark.parametrize("busy", ["recording", "paused", "live", "import", "cut"])
def test_delete_rejects_active_producers_and_pending_edits(busy):
    owner = _owner()
    if busy == "recording":
        owner.is_recording = lambda: True
    elif busy == "paused":
        owner.is_paused = lambda: True
    elif busy == "live":
        owner.source_controller.is_stream_active = True
    elif busy == "import":
        owner.source_controller.is_media_update_pending = True
    else:
        owner._has_active_video_cut_worker = lambda: True

    assert timeline_editing.delete_selected_frames(owner, confirm=False) == 0
    owner.model.delete_frame_ranges.assert_not_called()
    owner._resolve_frame_bound_delete_policy.assert_not_called()
    owner.view.show_warning_message.assert_called_once()


@pytest.mark.parametrize("dialog", ["confirmation", "binding_policy"])
def test_delete_revalidates_revision_after_nested_dialog(monkeypatch, dialog):
    owner = _owner()

    def change_timeline(*_args):
        owner.model.frame_manager.timeline_revision += 1
        return QMessageBox.StandardButton.Yes if dialog == "confirmation" else "delete"

    if dialog == "confirmation":
        monkeypatch.setattr(timeline_editing.QMessageBox, "question", change_timeline)
    else:
        owner._resolve_frame_bound_delete_policy = change_timeline

    assert timeline_editing.delete_selected_frames(owner, confirm=dialog == "confirmation") == 0
    owner.model.delete_frame_ranges.assert_not_called()


def test_delete_remaps_bound_data_and_clears_stale_track_selection():
    owner = _owner()
    assert timeline_editing.delete_selected_frames(owner, confirm=False) == 3
    owner.model.delete_frame_ranges.assert_called_once_with([(2, 4)], bound_data_policy="keep_invalid")
    owner._remap_timeline_view_frame_bound_data_after_delete.assert_called_once_with(
        [(2, 4)], bound_data_policy="keep_invalid"
    )
    assert owner._selected_timeline_track_item == {}
    owner.view.apply_timeline_selection_snapshot.assert_called_once_with(None)
    owner.view.update_timeline.assert_called_once_with(4, 5)


def test_selected_item_is_detached_from_callers_and_invalidated_after_edit():
    owner = _owner()
    owner.timeline_track_item_clicked = Mock()
    payload = {"kind": "action_sequence", "uia": {"name": "original"}}
    ScreenCaptureController._on_timeline_track_item_clicked(owner, "actions", payload)
    payload["uia"]["name"] = "mutated"
    emitted = owner.timeline_track_item_clicked.emit.call_args.args[1]
    emitted["uia"]["name"] = "listener mutation"
    snapshot = ScreenCaptureController.get_selected_timeline_track_item(owner)
    assert snapshot["payload"]["uia"]["name"] == "original"
    snapshot["payload"]["uia"]["name"] = "snapshot mutation"
    assert ScreenCaptureController.get_selected_timeline_track_item(owner)["payload"]["uia"]["name"] == "original"
    owner.model.frame_manager.timeline_revision += 1
    assert ScreenCaptureController.get_selected_timeline_track_item(owner)["payload"] == {}


def test_cv_overlay_only_exists_on_its_candidate_phase():
    model = ScreenCaptureModel()
    try:
        for index, phase in enumerate(("before", "action", "after")):
            model.action_frame_index.append({"frame_index": index, "action_id": "a", "phase": phase})
        model.set_action_cv_status_projection({"items": [{
            "action_id": "a", "candidates_total": 1,
            "metadata": {"primary_candidate_frame_phase": "after",
                         "primary_candidate_bbox": {"x": 1, "y": 2, "width": 3, "height": 4}},
        }]})
        assert set(model.get_action_cv_frame_highlights()) == {2}
        assert model.get_action_cv_overlay_for_frame(0) == {}
        model.action_frame_index.remap_deleted_frame_ranges([(2, 2)], bound_data_policy="keep_invalid")
        assert model.get_action_cv_frame_highlights() == {}
    finally:
        model.cleanup()


@pytest.mark.parametrize("current,payload_frame,phase_ok,target_ok,shown", [
    (2, 0, True, True, False),
    (0, 0, True, True, True),
    (2, 2, False, None, False),
    (2, 2, False, True, True),  # group anchored to the actual candidate frame
])
def test_clicked_candidate_does_not_draw_on_another_frame(current, payload_frame, phase_ok, target_ok, shown):
    owner = SimpleNamespace(
        model=SimpleNamespace(get_current_frame_number=lambda: current),
        view=Mock(), _sync_action_cv_candidate_overlay=Mock(),
    )
    payload = {"frame_index": payload_frame, "candidate_on_current_phase": phase_ok,
               "primary_candidate_bbox": {"x": 1, "y": 2, "width": 3, "height": 4}}
    if target_ok is not None:
        payload["candidate_on_target_frame"] = target_ok
    ScreenCaptureController._apply_action_cv_candidate_overlay(owner, payload)
    assert owner.view.set_action_cv_candidate_overlay.called is shown
    assert owner._sync_action_cv_candidate_overlay.called is not shown


def test_canvas_clears_explicitly_mismatched_candidate():
    view = Mock()
    bridge = CaptureBridge(SimpleNamespace(canvas_view=view))
    bridge._apply_action_cv_overlay_payload({
        "candidate_on_current_phase": False,
        "primary_candidate_bbox": {"x": 1, "y": 2, "width": 3, "height": 4},
    })
    view.set_action_cv_candidate_overlay.assert_not_called()
    view.clear_action_cv_candidate_overlay.assert_called_once()


def test_annotation_refresh_preserves_all_action_contexts_on_shared_frame():
    owner = SimpleNamespace(
        _cleanup_started=False, view=Mock(), _sync_action_cv_candidate_overlay=Mock(),
        model=SimpleNamespace(
            get_current_frame_number=lambda: 4,
            get_action_frame_records=lambda _index: ["a:after", "b:before"],
        ),
        _format_action_frame_label=lambda record: record,
    )
    owner._update_action_frame_context = lambda: ScreenCaptureController._update_action_frame_context(owner)
    ScreenCaptureController._on_timeline_annotations_changed(owner)
    owner.view.refresh_timeline_tracks.assert_called_once()
    owner.view.set_timeline_frame_context.assert_called_once_with("a:after | b:before")
    owner._sync_action_cv_candidate_overlay.assert_called_once()
    owner._cleanup_started = True
    ScreenCaptureController._on_timeline_annotations_changed(owner)
    owner.view.refresh_timeline_tracks.assert_called_once()


@pytest.mark.parametrize("mismatch", [None, "frame", "revision", "asset", "unknown"])
def test_canvas_overlay_requires_the_published_pixels(mismatch):
    placement = {
        "timeline_id": "timeline", "timeline_revision": 2, "clip_id": "clip",
        "timeline_frame_index": 4,
        "source_frame_ref": {"asset_id": "asset", "asset_revision_id": "v1", "source_frame_ordinal": 4},
    }
    actual = deepcopy(placement)
    if mismatch == "frame":
        actual["timeline_frame_index"] = 3
    elif mismatch == "revision":
        actual["timeline_revision"] = 1
    elif mismatch == "asset":
        actual["source_frame_ref"]["asset_id"] = "other"
    elif mismatch == "unknown":
        actual = None
    publisher = Mock()
    canvas = SimpleNamespace(
        image_source=SimpleNamespace(context=SimpleNamespace(metadata={"capture_timeline_placement": actual})),
        projection_hub=SimpleNamespace(publish_named_overlay=publisher),
    )
    bridge = CaptureBridge(SimpleNamespace(canvas_controller=canvas))
    bridge._timeline_placement_for_frame = lambda _frame: placement
    payload = {"frame_index": 4, "candidate_on_target_frame": True,
               "primary_candidate_bbox": {"x": 1, "y": 2, "width": 3, "height": 4}}
    bridge._apply_action_cv_overlay_payload(payload)
    assert publisher.call_args.args[1] == (payload if mismatch is None else {})


def test_preview_does_not_draw_candidate_while_target_frame_is_loading():
    label = _ScaledPreviewLabel()
    image = QPixmap(12, 12)
    image.fill()
    label.set_preview(image)
    label.set_loading("Loading", keep_current=True)
    payload = {"primary_candidate_bbox": {"x": 1, "y": 2, "width": 3, "height": 4}}
    label.set_action_cv_candidate_overlay(payload)
    assert label._action_cv_candidate_overlay == {}
    label.set_preview(image)
    label.set_action_cv_candidate_overlay(payload)
    assert label._action_cv_candidate_overlay == payload
    label.deleteLater()
