"""Canonical local URLs for frame placements recorded in Agent history."""

from collections.abc import Mapping
from urllib.parse import quote

from PySide6.QtCore import QCoreApplication


def image_frame(source):
    """Some image receipts identify source pixels even without a clip placement."""
    if not isinstance(source, Mapping):
        return None
    if source.get("kind") == "sequence_frame":
        return source.get("timeline_placement")
    if source.get("kind") == "canvas":
        from screen_selector.selector.application.authoring.frame_scope import parse_source_frame_ref
        ref = parse_source_frame_ref((source.get("pixel_input") or {}).get("frame_ref"))
        if ref is not None:
            return {"source_frame_ref": ref.to_dict()}
    return None


def frame_url(frame):
    if not isinstance(frame, Mapping):
        return ""
    ref = frame.get("source_frame_ref")
    if (not isinstance(ref, Mapping) or type(ref.get("source_frame_ordinal")) is not int
            or ref["source_frame_ordinal"] < 0):
        return ""
    keys = (ref.get("asset_id"), ref.get("asset_revision_id"))
    prefix = "screph://source-frame/"
    if "timeline_id" in frame:
        if type(frame.get("timeline_frame_index")) is not int or frame["timeline_frame_index"] < 0:
            return ""
        keys = (frame["timeline_id"], frame.get("clip_id"), *keys)
        prefix = "screph://timeline/"
    if not all(isinstance(k, str) and k for k in keys):
        return ""
    return prefix + "/".join(quote(k, safe="") for k in keys) + "/" + str(ref["source_frame_ordinal"])


def frame_label(frame):
    if "timeline_id" not in frame:
        return QCoreApplication.translate("AgentHistoryFrame", "Найти исходный кадр на таймлайне")
    return QCoreApplication.translate("AgentHistoryFrame", "Кадр {index} на таймлайне").format(
        index=frame["timeline_frame_index"] + 1)
