"""Exact native-frame/lane routes bound to the original Capture presentation."""

import json

from PySide6.QtCore import Qt

from ui_common.application_surfaces import bring_forward
from ui_common.context_picker.actions import ObservationActions, same_entity
from ui_common.context_picker.candidates import alive

from . import tracks


def observation_actions(provider, observation):
    if observation.target.owner != "capture" or observation.level != "domain":
        return None
    properties = json.loads(observation.properties_json)
    if properties.get("schema") not in ("capture-frame-feedback.v1", "capture-track-feedback.v1"):
        return None
    capture, host = provider._owners()
    if capture is None or host is None:
        return None
    service = capture.temporal_source_service
    window = provider._window()
    controller = window.canvas_controller
    project_generation = getattr(controller, "_project_generation", None)
    initial = service.revision_snapshot()
    is_track = properties["schema"] == "capture-track-feedback.v1"
    track_layer = host.track_layer if is_track else None
    display_generation = track_layer.track_display_generation if is_track else None

    def check():
        current_capture, current_host = provider._owners()
        current_window = provider._window()
        if (not alive(host) or current_capture is not capture or current_host is not host
                or current_capture.temporal_source_service is not service
                or current_window.canvas_controller is not controller
                or getattr(controller, "_project_generation", None) != project_generation
                or controller.data_manager.current_project_id != observation.target.project_id):
            raise ValueError("The Capture owner has changed")
        current = service.revision_snapshot()
        if current != initial:
            raise ValueError("The Capture source or timeline has changed")
        # Track IDs may recur in another CV run while the source timeline stays
        # unchanged. Only this exact displayed publication is a valid route.
        if is_track and (not alive(track_layer) or host.track_layer is not track_layer
                         or track_layer.track_display_generation != display_generation):
            raise ValueError("The Capture track publication has changed")
        return current_window

    def refresh():
        check()
        updated = (tracks.candidate(provider, properties["track_id"], observation.surface_id).snapshot() if is_track
                   else provider._candidate(properties["placement"]["timeline_frame_index"], observation.surface_id,
                                             properties["source"]).snapshot())
        if not same_entity(observation, updated):
            raise ValueError("The Capture target has changed")
        return updated

    def reveal():
        current_window = check()
        bring_forward(current_window)
        if is_track:
            host.set_hover_expanded(True)
        if not is_track:
            index = properties["placement"]["timeline_frame_index"]
            # Navigation changes the viewport only: no seek/decode/play/CV.
            host.navigation.scroll_to(index)
        refresh()
        (host.track_layer if is_track else host.timeline_canvas).setFocus(Qt.FocusReason.OtherFocusReason)

    return ObservationActions(reveal, refresh)
