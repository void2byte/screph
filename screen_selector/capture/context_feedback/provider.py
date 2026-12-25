from __future__ import annotations

import json
from weakref import ref

from PySide6.QtCore import QCoreApplication, QPointF, QRect

from feedback.authoring_policy import authoring_identity, identity
from ui_common.context_picker.candidates import alive
from ui_common.context_picker.contracts import MAX_SELECTION, TargetRef, canonical_bytes
from ui_common.context_picker.owner_capture import OwnerRead, global_rect, owner_candidate


def frame_read(window, frame_index, source, rect):
    """One exact recorded frame, the same on the timeline and on Canvas."""
    service = window.screen_capture_widget.temporal_source_service
    before = service.revision_snapshot()
    frozen = service.freeze_range(frame_index, frame_index)
    after = service.revision_snapshot()
    if before != after or len(frozen.entries) != 1:
        raise ValueError("The Capture timeline changed during capture")
    placement = frozen.entries[0].timeline_placement
    frame = frozen.entries[0].source_frame_ref
    if (placement is None or placement.timeline_id != before["timeline_id"]
            or placement.timeline_revision != before["timeline_revision"]):
        raise ValueError("The Capture frame has no exact timeline placement")
    properties = {"schema": "capture-frame-feedback.v1", "source": source,
                  "timeline_id": placement.timeline_id,
                  "timeline_revision": placement.timeline_revision,
                  "source_generation": before["source_generation"],
                  "placement": {"clip_id": placement.clip_id,
                                "timeline_frame_index": placement.timeline_frame_index},
                  "frame": {name: getattr(frame, name) for name in (
                      "asset_id", "asset_revision_id", "source_frame_ordinal",
                      "pts_ns", "duration_ns", "member_revision_id")}}
    key, revision = authoring_identity("capture", properties)
    project = identity(window.canvas_controller.data_manager.current_project_id)
    encoded = canonical_bytes(properties).decode("utf-8")
    return OwnerRead(TargetRef("domain", "capture", key, revision, project),
                     QCoreApplication.translate("CaptureFeedback", "Кадр захвата"),
                     encoded, rect, (id(service), project, encoded))


def range_read(window, start_frame, end_frame, rect):
    """The frames from one to another as one object, named by its first and last frames."""
    ends = [frame_read(window, index, "selection", rect) for index in (start_frame, end_frame)]
    first, last = (f"{asset}@{revision}:{ordinal}"
                   for asset, revision, ordinal, *_ in (json.loads(read.target.key) for read in ends))
    count = end_frame - start_frame + 1
    # No schema: only agents know this kind of object.
    properties = {"source": "selection", "object_kind": "range", "start_frame": start_frame,
                  "end_frame": end_frame, "frame_count": count}
    return OwnerRead(TargetRef("domain", "capture", canonical_bytes(["range", first, last, count]).decode("utf-8"),
                               project_id=ends[0].target.project_id),
                     QCoreApplication.translate("CaptureFeedback", "Диапазон кадров"),
                     canonical_bytes(properties).decode("utf-8"), rect, tuple(read.token for read in ends))


class CaptureContextProvider:
    def __init__(self, window):
        self._window = ref(window)

    def _owners(self):
        window = self._window()
        capture = getattr(window, "screen_capture_widget", None) if alive(window) else None
        if not alive(capture):
            return None, None
        host = capture.get_timeline_presentation_host()
        return capture, host if alive(host) else None

    def owns_widget(self, widget):
        capture, host = self._owners()
        return any(owner is not None and (widget is owner or owner.isAncestorOf(widget))
                   for owner in (capture, host))

    def remember_focus(self, widget):
        pass

    def observation_actions(self, observation):
        from .actions import observation_actions
        return observation_actions(self, observation)

    def _candidate(self, frame_index, surface_id, source, end_frame=None):
        """One frame, or the range up to ``end_frame``."""
        capture, host = self._owners()
        if host is None:
            raise ValueError("The Capture timeline is unavailable")
        service = capture.temporal_source_service

        def read():
            current_capture, current_host = self._owners()
            if (current_capture is not capture or current_host is not host
                    or current_capture.temporal_source_service is not service):
                raise ValueError("The Capture presentation has changed")
            window = self._window()
            strip = host.timeline_canvas
            if source == "selection" and not host.isVisible():
                rect = global_rect(window.canvas_view)  # picked on Canvas while the timeline is closed
            else:
                global_rect(strip)
                local = strip.frame_marker_rect(frame_index)
                if end_frame is not None:
                    local = local.united(strip.frame_marker_rect(end_frame))
                local = local.toAlignedRect().intersected(strip.rect())
                if not local.isEmpty():
                    rect = QRect(strip.mapToGlobal(local.topLeft()), local.size())
                elif source == "timeline":
                    raise ValueError("The Capture frame is no longer visible")
                else:
                    rect = global_rect(host)
            if end_frame is not None:
                return range_read(window, frame_index, end_frame, rect)
            return frame_read(window, frame_index, source, rect)

        return owner_candidate(surface_id, f"capture:{id(host)}:{source}:{frame_index}", read)

    def targets_at(self, point, surface_id, widget):
        from .tracks import targets_at

        rows = targets_at(self, point, surface_id, widget)
        if rows:
            return rows
        _, host = self._owners()
        strip = getattr(host, "timeline_canvas", None)
        if not alive(strip) or not (widget is strip or strip.isAncestorOf(widget)):
            return ()
        index = strip.frame_at_position(QPointF(strip.mapFromGlobal(point)))
        return () if index is None else (self._candidate(index, surface_id, "timeline"),)

    def current_targets(self, surface_id):
        capture, host = self._owners()
        if capture is None or host is None:
            return ()
        ranges = capture.get_selected_timeline_frame_ranges()
        if not ranges:
            current = capture.get_current_frame_number()
            ranges = ((current, current),) if current >= 0 else ()
        if len(ranges) > MAX_SELECTION:
            raise ValueError("Too many selected Capture ranges")
        return tuple(self._frames(start, end, surface_id) for start, end in ranges)

    def named_target(self, reference, surface_id):
        if "start_frame" not in reference:
            return None
        return self._frames(reference["start_frame"], reference["end_frame"], surface_id)

    def _frames(self, start, end, surface_id):
        return self._candidate(start, surface_id, "selection", end if end > start else None)
