"""Read only the already rendered timeline lane, never rebuild its items."""

from PySide6.QtCore import QCoreApplication, QRect

from feedback.authoring_policy import identity
from feedback.collection_policy import collection_identity
from ui_common.context_picker.candidates import alive
from ui_common.context_picker.contracts import TargetRef, canonical_bytes
from ui_common.context_picker.owner_capture import OwnerRead, owner_candidate


def track_rows(host):
    layer = getattr(host, "track_layer", None)
    if not alive(layer) or not layer.isVisible():
        return ()
    return layer.track_layouts()


def read_track(provider, track_id):
    capture, host = provider._owners()
    if host is None:
        raise ValueError("The Capture presentation is unavailable")
    layer = host.track_layer
    found = [(track, rect) for track, rect, _ in track_rows(host) if track.descriptor.track_id == track_id]
    if len(found) != 1:
        raise ValueError("The displayed Capture track is unavailable")
    track, local = found[0]
    bounds = local.toAlignedRect().intersected(layer.visibleRegion().boundingRect())
    if bounds.isEmpty():
        raise ValueError("The Capture track is hidden")
    state = capture.temporal_source_service.revision_snapshot()
    start, end = layer.visible_frame_range()
    properties = {"schema": "capture-track-feedback.v1", **state, "track_id": track_id,
                  "render_mode": track.descriptor.render_mode if track.descriptor.render_mode in (
                      "intervals", "filmstrip", "curve", "markers") else "other",
                  "item_count": len(track.items), "visible_start_frame": start,
                  "visible_end_frame": end, "revision_status": "unknown"}
    window = provider._window()
    project = identity(window.canvas_controller.data_manager.current_project_id)
    key, revision = collection_identity("capture", properties, project)
    return OwnerRead(TargetRef("domain", "capture", key, revision, project),
                     QCoreApplication.translate("CaptureFeedback", "Дорожка таймлайна"),
                     canonical_bytes(properties).decode("utf-8"),
                     QRect(layer.mapToGlobal(bounds.topLeft()), bounds.size()),
                     (id(host), id(capture.temporal_source_service), id(track), layer.track_display_generation, project))


def candidate(provider, track_id, surface_id):
    return owner_candidate(surface_id, f"capture:track:{track_id}", lambda: read_track(provider, track_id))


def targets_at(provider, point, surface_id, widget):
    _, host = provider._owners()
    layer = getattr(host, "track_layer", None)
    if not alive(layer) or not (widget is layer or layer.isAncestorOf(widget)):
        return ()
    local_point = layer.mapFromGlobal(point)
    return tuple(candidate(provider, row.descriptor.track_id, surface_id)
                 for row, bounds, _ in track_rows(host) if bounds.contains(local_point))
