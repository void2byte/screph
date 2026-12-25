"""Closed metadata for canonical markup groups and displayed timeline lanes."""

import json
import re

from .authoring_policy import fields, identity, number, choice


def collection_identity(owner, value, project_id):
    identity(project_id)
    if owner == "selector":
        fields(value, {"schema", "source", "group_id", "group_kind", "member_count",
                       "element_count", "feature_count", "membership_sha256", "revision_status"})
        if value["schema"] != "selector-group-feedback.v1":
            raise ValueError("Invalid group schema")
        choice(value["source"], {"canvas", "tree", "selection"})
        choice(value["group_kind"], {"collection", "sequence", "other"})
        choice(value["revision_status"], {"unknown"})
        count = number(value["member_count"], minimum=1, maximum=256)
        elements = number(value["element_count"], maximum=256)
        features = number(value["feature_count"], maximum=256)
        if count != elements + features or type(value["membership_sha256"]) is not str or not re.fullmatch(r"[0-9a-f]{64}", value["membership_sha256"]):
            raise ValueError("Invalid group membership summary")
        key, revision = [project_id, "group", identity(value["group_id"]), ""], ""
    elif owner == "capture":
        fields(value, {"schema", "timeline_id", "timeline_revision", "source_generation", "track_id",
                       "render_mode", "item_count", "visible_start_frame", "visible_end_frame", "revision_status"})
        if value["schema"] != "capture-track-feedback.v1":
            raise ValueError("Invalid track schema")
        track_id = value["track_id"]
        if type(track_id) is not str or not re.fullmatch(r"[A-Za-z0-9_.:-]{1,128}", track_id):
            raise ValueError("Invalid track identity")
        choice(value["render_mode"], {"intervals", "filmstrip", "curve", "markers", "other"})
        choice(value["revision_status"], {"unknown"})
        number(value["item_count"], maximum=100000)
        start, end = number(value["visible_start_frame"]), number(value["visible_end_frame"])
        if end < start:
            raise ValueError("Invalid track viewport")
        key = [identity(value["timeline_id"]), "track", track_id]
        number(value["timeline_revision"])
        number(value["source_generation"])
        revision = ""
    else:
        raise ValueError("Unsupported collection owner")
    return json.dumps(key, ensure_ascii=False, separators=(",", ":")), revision


def validate_collection_metadata(item, properties):
    target = item["target"]
    if item["level"] != "domain" or item["status"] != "ready" or target["kind"] != "domain":
        raise ValueError("Invalid collection observation")
    key, revision = collection_identity(target["owner"], properties, target["project_id"])
    if target["key"] != key or target["revision"] != revision:
        raise ValueError("Collection identity does not match metadata")
