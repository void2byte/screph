"""Capture-owned finite metadata and reviewed timeline-selection commands."""
from __future__ import annotations

from collections import OrderedDict
from copy import deepcopy
from hashlib import sha256
import json
from uuid import uuid4

from jsonschema import Draft202012Validator

from screen_selector.cv.timeline.selection.models import (
    TimelineInterval, TimelineIntervalSelection, TimelineSelectionSnapshot,
)
from utils.qt_threading import require_qt_gui_thread
from .application.timeline_editing import allow_timeline_edit, timeline_revision


_TEXT = {"type": "string", "maxLength": 240}
_SELECTION_SCHEMA = {
    "type": "object", "additionalProperties": False,
    "required": ["selections", "active_selection_id"],
    "properties": {
        "active_selection_id": {"type": ["string", "null"], "maxLength": 160},
        "selections": {"type": "array", "maxItems": 128, "items": {
            "type": "object", "additionalProperties": False,
            "required": ["selection_id", "start_frame", "end_frame"],
            "properties": {
                "selection_id": {"type": "string", "minLength": 1, "maxLength": 160},
                "start_frame": {"type": "integer", "minimum": 0},
                "end_frame": {"type": "integer", "minimum": 0},
                "source": {"type": "string", "minLength": 1, "maxLength": 80},
                "label": _TEXT,
                "note": {"type": "string", "maxLength": 2000},
                "tags": {"type": "array", "maxItems": 32, "uniqueItems": True,
                         "items": {"type": "string", "minLength": 1, "maxLength": 80}},
            },
        }},
    },
}


def _selection_dict(snapshot):
    rows = []
    for item in snapshot.selections if snapshot is not None else ():
        if item.interval is None:
            continue
        rows.append({"selection_id": item.selection_id,
                     "start_frame": item.interval.normalized_start_frame,
                     "end_frame": item.interval.normalized_end_frame,
                     "source": item.source, "label": item.label,
                     "tags": list(item.tags), "note": item.note})
    return {"selections": rows, "active_selection_id": (
        snapshot.active.selection_id if snapshot is not None and snapshot.active is not None else None)}


class CaptureWorkspacePort:
    def __init__(self, owner, *, require_active):
        self._owner = owner
        self._controller = owner.controller
        self._frames = self._controller.model.frame_manager
        self._require_active = require_active
        self._owner_id = uuid4().hex
        self._source_identity = None
        self._pending = OrderedDict()

    def _source(self):
        source = self._owner.temporal_source_service.revision_snapshot()
        return {key: source[key] for key in ("timeline_id", "timeline_revision", "source_generation")}

    def _admit(self, *, mutation=False):
        if not require_qt_gui_thread("capture.plugin_ports"):
            raise RuntimeError("plugin_service_requires_gui_thread")
        self._require_active()
        if self._owner.controller is not self._controller or self._controller.model.frame_manager is not self._frames:
            raise RuntimeError("capture_owner_changed")
        if self._controller._cleanup_started:
            raise RuntimeError("capture_closed")
        source = self._source()
        identity = source["timeline_id"], source["source_generation"]
        if self._source_identity is None:
            self._source_identity = identity
        elif self._source_identity != identity:
            raise RuntimeError("capture_source_changed")
        if mutation:
            snapshot = self._owner.get_timeline_selection_snapshot()
            if snapshot is not None and snapshot.active is not None and snapshot.active.is_draft:
                raise RuntimeError("capture_selection_gesture_active")
            if not allow_timeline_edit(self._controller):
                raise RuntimeError("capture_timeline_busy")

    def snapshot(self) -> dict:
        self._admit()
        selection = _selection_dict(self._owner.get_timeline_selection_snapshot())
        source = self._source()
        count = self._owner.get_frame_count()
        content = {"source": source, "frame_count": count, "selections": selection}
        revision = sha256(json.dumps(content, sort_keys=True, ensure_ascii=False,
                                     allow_nan=False).encode("utf-8")).hexdigest()
        control = self._controller
        busy = bool(control.is_recording() or control.is_paused() or
                    control.source_controller.is_stream_active or control.has_pending_media_import() or
                    control._has_active_video_cut_worker())
        return {"owner_id": self._owner_id, "revision": revision, **content,
                "fps": self._owner.get_fps(), "busy": busy}

    def describe(self) -> dict:
        self._admit()
        return {"scope": "active_plugin_capture_source", "selection_schema": deepcopy(_SELECTION_SCHEMA),
                "coordinates": "timeline_frame_index_inclusive", "max_previews": 32,
                "acquisition": False, "undo_available": False, "apply_single_use": True}

    def preview_selection(self, payload: dict, *, expected_revision: str) -> dict:
        self._admit(mutation=True)
        before = self.snapshot()
        if not isinstance(expected_revision, str) or before["revision"] != expected_revision:
            raise RuntimeError("capture_stale_revision")
        payload = deepcopy(payload)
        Draft202012Validator(_SELECTION_SCHEMA).validate(payload)
        rows = []
        ids = set()
        for row in payload["selections"]:
            identity = row["selection_id"]
            start, end = row["start_frame"], row["end_frame"]
            if identity in ids or not start <= end < before["frame_count"]:
                raise ValueError("capture_invalid_selection")
            ids.add(identity)
            rows.append({"selection_id": identity, "start_frame": start, "end_frame": end,
                         "source": row.get("source", "plugin"), "label": row.get("label", ""),
                         "tags": list(row.get("tags", [])), "note": row.get("note", "")})
        ordered = sorted(rows, key=lambda row: row["start_frame"])
        if any(right["start_frame"] <= left["end_frame"] for left, right in zip(ordered, ordered[1:])):
            raise ValueError("capture_overlapping_selection")
        active = payload["active_selection_id"]
        if active is not None and active not in ids:
            raise ValueError("capture_active_selection_missing")
        after = {"selections": rows, "active_selection_id": active}
        token = uuid4().hex
        self._pending[token] = (before["revision"], timeline_revision(self._controller), after)
        while len(self._pending) > 32:
            self._pending.popitem(last=False)
        return {"token": token, "before": before["selections"], "after": deepcopy(after),
                "undo_available": False}

    def apply_selection(self, token: str) -> dict:
        self._admit(mutation=True)
        pending = self._pending.pop(token, None)
        if pending is None:
            raise ValueError("capture_preview_expired")
        expected, owner_revision, after = pending
        before = self.snapshot()
        if before["revision"] != expected:
            raise RuntimeError("capture_stale_revision")
        if not allow_timeline_edit(self._controller, expected_revision=owner_revision):
            raise RuntimeError("capture_timeline_busy")
        rows = tuple(TimelineIntervalSelection(
            interval=TimelineInterval(row["start_frame"], row["end_frame"]),
            selection_id=row["selection_id"], source=row["source"], label=row["label"],
            tags=tuple(row["tags"]), note=row["note"]) for row in after["selections"])
        active = next((row for row in rows if row.selection_id == after["active_selection_id"]), None)
        self._owner.apply_timeline_selection_snapshot(TimelineSelectionSnapshot(rows, active))
        result = self.snapshot()
        if result["selections"] != after:
            raise RuntimeError("capture_selection_not_applied")
        return {"changed": before["selections"] != after, "revision": result["revision"],
                "selection": result["selections"], "undo_available": False}

    def discard(self, token: str) -> None:
        self._admit()
        self._pending.pop(token, None)


def build_plugin_services(owner) -> dict:
    """Internal composition: owner is the exact ScreenCaptureWidget."""
    return {"capture.workspace": lambda require_active: CaptureWorkspacePort(
        owner, require_active=require_active)}


__all__ = ["CaptureWorkspacePort"]
