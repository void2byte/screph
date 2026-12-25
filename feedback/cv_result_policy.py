"""Closed, metadata-only identity of actual displayed CV run outputs."""

import json
import re

SCHEMA = "cv-result-feedback.v1"
KINDS = {"image", "mask", "contours", "detections", "elements", "text", "metrics",
         "artifacts", "transform_2d", "preview", "points", "regions", "table"}


def _fields(value, names):
    if type(value) is not dict or set(value) != set(names):
        raise ValueError("Unsupported CV result fields")


def _token(value):
    if type(value) is not str or not re.fullmatch(r"[A-Za-z0-9_-][A-Za-z0-9_.-]{0,127}", value):
        raise ValueError("Unsafe CV result identity")
    return value


def result_identity(properties):
    _fields(properties, {"schema", "source", "run_id", "run_kind", "runtime", "recipe_digest",
                         "context_digest", "entity_kind", "outputs", "revision_status"})
    if (properties["schema"] != SCHEMA or properties["source"] not in ("result", "selection")
            or properties["run_kind"] not in ("cv_apply", "variant_run", "saved_run")
            or properties["runtime"] not in ("method", "chain", "graph")
            or properties["entity_kind"] not in ("result", "comparison") or properties["revision_status"] != "unknown"):
        raise ValueError("Unsupported CV result metadata")
    _token(properties["run_id"])
    for key in ("recipe_digest", "context_digest"):
        if type(properties[key]) is not str or not re.fullmatch(r"[a-f0-9]{64}", properties[key]):
            raise ValueError("Invalid CV result fingerprint")
    outputs = properties["outputs"]
    count = 2 if properties["entity_kind"] == "comparison" else 1
    if type(outputs) is not list or len(outputs) != count:
        raise ValueError("Invalid CV result output count")
    identities = []
    for output in outputs:
        _fields(output, {"scope", "stage_id", "direction", "port_key", "kind", "available"})
        _token(output["stage_id"])
        if (output["scope"] not in ("stage", "result") or output["direction"] not in ("input", "output", "preview")
                or type(output["kind"]) is not str or output["kind"] not in KINDS
                or type(output["available"]) is not bool):
            raise ValueError("Unsupported CV result output")
        if output["direction"] == "preview":
            if output["port_key"] != "" or output["kind"] != "preview":
                raise ValueError("Invalid CV preview channel")
        else:
            _token(output["port_key"])
        if output["scope"] == "result" and (output["stage_id"] != "result" or output["direction"] == "input"):
            raise ValueError("Invalid final result channel")
        identities.append([output["scope"], output["stage_id"], output["direction"], output["port_key"]])
    if len({tuple(item) for item in identities}) != count:
        raise ValueError("Repeated CV comparison output")
    key = ["run_output", properties["run_kind"], properties["run_id"], *identities]
    # The recipe fingerprint is not an output-content revision.
    return json.dumps(key, ensure_ascii=False, separators=(",", ":")), ""


def validate_cv_result_metadata(item, properties):
    target = item["target"]
    if (item["level"] != "domain" or item["status"] != "ready"
            or target["kind"] != "domain" or target["owner"] != "cv"):
        raise ValueError("Unsupported CV result observation")
    _token(target["project_id"])
    key, revision = result_identity(properties)
    if target["key"] != key or target["revision"] != revision:
        raise ValueError("CV run/output identity mismatch")
