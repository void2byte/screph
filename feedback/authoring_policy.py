"""Closed metadata schemas for CV drafts, Capture frames and Learning samples."""

import json
import re


def fields(value, expected):
    if type(value) is not dict or set(value) != set(expected):
        raise ValueError("Unsupported owner metadata fields")


def identity(value):
    if type(value) is not str or not re.fullmatch(r"[A-Za-z0-9_-]{1,256}", value):
        raise ValueError("Unsafe owner identity")
    return value


def learning_identity(value, namespace):
    if type(value) is str and value.startswith(namespace + ":"):
        identity(value[len(namespace) + 1:])
        if len(value) > 256:
            raise ValueError("Unsafe owner identity")
        return value
    return identity(value)


def number(value, *, minimum=0, maximum=2**53 - 1):
    if type(value) is not int or not minimum <= value <= maximum:
        raise ValueError("Invalid owner revision or dimension")
    return value


def choice(value, options):
    if type(value) is not str or value not in options:
        raise ValueError("Unsupported owner metadata value")


def _cv(value):
    fields(value, {"schema", "source", "spec_id", "spec_kind", "semantic_revision",
                   "layout_revision", "entity_kind", "entity_id", "enabled", "port", "connection"})
    if value["schema"] != "cv-authoring-feedback.v1":
        raise ValueError("Unsupported CV metadata schema")
    choice(value["source"], {"graph", "chain", "selection"})
    choice(value["spec_kind"], {"method_graph", "linear_pipeline"})
    choice(value["entity_kind"], {"step", "edge", "port"})
    spec_id, entity_id = identity(value["spec_id"]), identity(value["entity_id"])
    semantic, layout = number(value["semantic_revision"]), number(value["layout_revision"])
    if type(value["enabled"]) is not bool:
        raise ValueError("Invalid CV enabled state")
    if value["spec_kind"] == "linear_pipeline" and value["entity_kind"] != "step":
        raise ValueError("Unsupported linear entity")
    port_key, direction = "", ""
    if value["entity_kind"] == "port":
        fields(value["port"], {"key", "direction", "optional"})
        port_key = identity(value["port"]["key"])
        direction = value["port"]["direction"]
        choice(direction, {"input", "output"})
        if type(value["port"]["optional"]) is not bool:
            raise ValueError("Invalid CV port state")
    elif value["port"] is not None:
        raise ValueError("Only ports carry port metadata")
    if value["entity_kind"] == "edge":
        fields(value["connection"], {"source_node_id", "source_port_key", "target_node_id", "target_port_key"})
        for entry in value["connection"].values():
            identity(entry)
    elif value["connection"] is not None:
        raise ValueError("Only edges carry connection metadata")
    return [spec_id, value["entity_kind"], entity_id, direction, port_key], f"{semantic}:{layout}"


def _capture(value):
    fields(value, {"schema", "source", "timeline_id", "timeline_revision", "source_generation",
                   "placement", "frame"})
    if value["schema"] != "capture-frame-feedback.v1":
        raise ValueError("Unsupported Capture metadata schema")
    choice(value["source"], {"timeline", "selection"})
    identity(value["timeline_id"])
    number(value["timeline_revision"])
    number(value["source_generation"])
    fields(value["placement"], {"clip_id", "timeline_frame_index"})
    identity(value["placement"]["clip_id"])
    number(value["placement"]["timeline_frame_index"])
    frame = value["frame"]
    fields(frame, {"asset_id", "asset_revision_id", "source_frame_ordinal", "pts_ns",
                   "duration_ns", "member_revision_id"})
    identity(frame["asset_id"])
    identity(frame["asset_revision_id"])
    if frame["member_revision_id"] is not None:
        identity(frame["member_revision_id"])
    for key in ("source_frame_ordinal", "pts_ns", "duration_ns"):
        if frame[key] is not None:
            number(frame[key], maximum=2**63 - 1)
    if frame["source_frame_ordinal"] is None and frame["pts_ns"] is None:
        raise ValueError("Capture frame identity is missing")
    return [frame["asset_id"], frame["asset_revision_id"], frame["source_frame_ordinal"],
            frame["pts_ns"], frame["member_revision_id"]], frame["asset_revision_id"]


def _learning(value):
    fields(value, {"schema", "source", "entity_kind", "draft_id", "draft_revision", "revision_scope", "task", "sample"})
    if value["schema"] != "learning-authoring-feedback.v1":
        raise ValueError("Unsupported Learning metadata schema")
    choice(value["source"], {"sample", "draft", "selection"})
    choice(value["entity_kind"], {"draft", "sample"})
    choice(value["task"], {"classification", "detection", "segmentation"})
    choice(value["revision_scope"], {"displayed"})
    draft = learning_identity(value["draft_id"], "dataset")
    revision = number(value["draft_revision"], minimum=1)
    sample_id = ""
    if value["entity_kind"] == "sample":
        sample = value["sample"]
        fields(sample, {"sample_id", "width", "height", "content_sha256"})
        sample_id = learning_identity(sample["sample_id"], "sample")
        number(sample["width"], minimum=1, maximum=2**31 - 1)
        number(sample["height"], minimum=1, maximum=2**31 - 1)
        if type(sample["content_sha256"]) is not str or not re.fullmatch(r"sha256:[0-9a-f]{64}", sample["content_sha256"]):
            raise ValueError("Invalid sample digest")
    elif value["sample"] is not None:
        raise ValueError("Draft metadata cannot carry a sample")
    return [draft, value["entity_kind"], sample_id], str(revision)


def validate_authoring_metadata(item, properties):
    target = item["target"]
    if item["level"] != "domain" or item["status"] != "ready" or target["kind"] != "domain":
        raise ValueError("Unsupported authoring observation")
    identity(target["project_id"])
    validators = {"cv": _cv, "capture": _capture, "learning": _learning}
    if target["owner"] not in validators:
        raise ValueError("Unsupported authoring owner")
    key, revision = validators[target["owner"]](properties)
    expected = json.dumps(key, ensure_ascii=False, separators=(",", ":"))
    if target["key"] != expected or target["revision"] != revision:
        raise ValueError("Authoring identity does not match the snapshot")


def authoring_identity(owner, properties):
    """Producer uses the same exact schema; returns native composite key/revision."""
    key, revision = {"cv": _cv, "capture": _capture, "learning": _learning}[owner](properties)
    return json.dumps(key, ensure_ascii=False, separators=(",", ":")), revision
