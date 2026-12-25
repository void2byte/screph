"""Finite Capture read evidence, bound to the source owner's revision."""

from collections.abc import Mapping
from hashlib import sha256
import json

STATE_FIELDS = (
    "source_type",
    "storage_mode",
    "frame_count",
    "current_frame",
    "fps",
    "recording_state",
    "playback_state",
    "stream_active",
    "pending_media_import",
)
RANGE_FIELDS = ("start_frame", "end_frame", "frame_count", "is_draft")


def _owner_revision(binding):
    try:
        snapshot = binding.temporal_source_service.revision_snapshot()
    except (AttributeError, RuntimeError, ValueError):
        return None
    if (
        not isinstance(snapshot, Mapping)
        or not isinstance(snapshot.get("timeline_id"), str)
        or not snapshot["timeline_id"]
        or any(
            type(snapshot.get(key)) is not int or snapshot[key] < 0
            for key in ("timeline_revision", "source_generation")
        )
    ):
        return None
    return dict(snapshot)


def read_capture_observation(binding, *, state_reader, selection_reader):
    """Read both projections at one revision; unsupported bindings keep no fact."""
    before = _owner_revision(binding)
    state, selection = state_reader(), selection_reader()
    after = _owner_revision(binding)
    if before is None or before != after:
        return state, selection, {}
    state_value = {key: state[key] for key in STATE_FIELDS if key in state}
    ranges = selection.get("committed_ranges") or ()
    active = selection.get("active_selection") or {}
    selection_value = {
        "selection_count": selection.get("selection_count", 0),
        "selected_frame_count": selection.get("selected_frame_count", 0),
        "ranges": [
            {key: row[key] for key in RANGE_FIELDS if key in row} for row in ranges
        ],
        "active_range": {key: active[key] for key in RANGE_FIELDS if key in active},
    }
    # IDs participate in revision equality but never enter remembered values.
    revision = sha256(
        json.dumps(
            [before, state_value, selection],
            ensure_ascii=False,
            sort_keys=True,
            allow_nan=False,
            separators=(",", ":"),
        ).encode()
    ).hexdigest()
    return (
        state,
        selection,
        {"revision": revision, "state": state_value, "selection": selection_value},
    )
