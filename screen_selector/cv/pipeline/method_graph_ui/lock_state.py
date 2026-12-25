from __future__ import annotations


LOCKED_METADATA_KEY = "locked"


def is_locked_metadata(metadata) -> bool:
    return bool((metadata or {}).get(LOCKED_METADATA_KEY))


def with_locked_metadata(metadata, locked: bool) -> dict:
    normalized = dict(metadata or {})
    if locked:
        normalized[LOCKED_METADATA_KEY] = True
    else:
        normalized.pop(LOCKED_METADATA_KEY, None)
    return normalized


def is_graph_node_locked(node) -> bool:
    return is_locked_metadata(getattr(node, "metadata", {}) or {})


def is_comment_frame_locked(frame) -> bool:
    return is_locked_metadata(getattr(frame, "metadata", {}) or {})
