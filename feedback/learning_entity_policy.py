"""Closed metadata for displayed Learning annotations, versions and durable runs."""

import json
import re

SCHEMA = "learning-entity-feedback.v1"
TASKS = ("classification.single_label.v1", "detection.axis_aligned_boxes.v1", "segmentation.instance_masks.v1")


def _fields(value, names):
    if type(value) is not dict or set(value) != set(names):
        raise ValueError("Unsupported Learning entity fields")


def _id(value, prefix=""):
    if type(value) is not str or len(value) > 256:
        raise ValueError("Invalid Learning identity")
    token = value[len(prefix) + 1:] if prefix and value.startswith(prefix + ":") else value
    if not re.fullmatch(r"[A-Za-z0-9_-]{1,256}", token):
        raise ValueError("Invalid Learning identity")
    return value


def _number(value, minimum=0):
    if type(value) is not int or not minimum <= value <= 2**53 - 1:
        raise ValueError("Invalid Learning revision")


def learning_entity_identity(properties):
    _fields(properties, {"schema", "source", "entity_kind", "data"})
    if properties["schema"] != SCHEMA:
        raise ValueError("Unsupported Learning entity schema")
    kind, data = properties["entity_kind"], properties["data"]
    if kind == "annotation":
        _fields(data, {"draft_id", "draft_revision", "task_ref", "sample_id", "annotation_id",
                       "class_id", "annotation_revision", "revision_scope"})
        _id(data["draft_id"], "dataset")
        _id(data["sample_id"], "sample")
        _id(data["class_id"], "class")
        _number(data["draft_revision"])
        if data["revision_scope"] != "displayed":
            raise ValueError("Invalid Learning annotation revision scope")
        if data["task_ref"] == TASKS[0]:
            if data["annotation_id"] != data["sample_id"] or data["annotation_revision"] is not None:
                raise ValueError("Invalid classification label identity")
        else:
            _id(data["annotation_id"], "object" if data["task_ref"] == TASKS[1] else "instance")
            _number(data["annotation_revision"])
        key = [kind, data["draft_id"], data["task_ref"], data["sample_id"], data["annotation_id"]]
        revision = str(data["draft_revision"]) + ":" + (str(data["annotation_revision"]) if data["annotation_revision"] is not None else "")
        sources = ("annotation_list", "sample", "selection")
    elif kind == "dataset_version":
        _fields(data, {"version_id", "dataset_id", "version_digest", "task_ref"})
        _id(data["version_id"], "dataset-version")
        _id(data["dataset_id"], "dataset")
        if type(data["version_digest"]) is not str or not re.fullmatch(r"sha256:[0-9a-f]{64}", data["version_digest"]):
            raise ValueError("Invalid published dataset digest")
        key, revision = [kind, data["dataset_id"], data["version_id"]], data["version_digest"]
        sources = ("version_catalog", "selection")
    elif kind == "training_run":
        _fields(data, {"run_id", "run_revision", "attempt_id", "attempt_revision", "attempt_number", "state", "task_ref"})
        _id(data["run_id"], "run")
        _id(data["attempt_id"], "attempt")
        for name in ("run_revision", "attempt_revision", "attempt_number"):
            _number(data[name], 1 if name == "attempt_number" else 0)
        if data["state"] not in ("created", "preflight", "queued", "running", "evaluating", "exporting",
                                  "completed", "failed", "cancelled", "interrupted"):
            raise ValueError("Invalid durable run state")
        key, revision = [kind, data["run_id"]], f'{data["run_revision"]}:{data["attempt_revision"]}'
        sources = ("run_history", "current_run", "selection")
    else:
        raise ValueError("Unsupported Learning entity kind")
    if data["task_ref"] not in TASKS or properties["source"] not in sources:
        raise ValueError("Unsupported Learning entity source or task")
    return json.dumps(key, ensure_ascii=False, separators=(",", ":")), revision


def validate_learning_entity_metadata(item, properties):
    target = item["target"]
    if (item["level"] != "domain" or item["status"] != "ready"
            or target["kind"] != "domain" or target["owner"] != "learning"):
        raise ValueError("Unsupported Learning entity observation")
    _id(target["project_id"])
    key, revision = learning_entity_identity(properties)
    if target["key"] != key or target["revision"] != revision:
        raise ValueError("Learning entity reference mismatch")
