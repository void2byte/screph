"""Exact published Learning artifacts and terminal CV Variant Lab run metadata."""

import json
import re


SCHEMAS = frozenset({"learning-artifact-feedback.v1", "cv-run-feedback.v1"})


def _fields(value, names):
    if type(value) is not dict or set(value) != set(names):
        raise ValueError("Unsupported artifact metadata fields")


def _identity(value, namespace=""):
    if type(value) is not str or len(value) > 256:
        raise ValueError("Unsafe artifact identity")
    suffix = value[len(namespace) + 1:] if namespace and value.startswith(namespace + ":") else value
    if not re.fullmatch(r"[A-Za-z0-9_-]{1,256}", suffix):
        raise ValueError("Unsafe artifact identity")
    return value


def _digest(value, *, prefix=True):
    if type(value) is not str or not re.fullmatch(("sha256:" if prefix else "") + r"[a-f0-9]{64}", value):
        raise ValueError("Invalid existing artifact digest")
    return value


def _learning(value):
    _fields(value, {"schema", "source", "entity_kind", "data"})
    if value["schema"] != "learning-artifact-feedback.v1":
        raise ValueError("Unsupported Learning artifact schema")
    kind, data = value["entity_kind"], value["data"]
    if kind == "model":
        _fields(data, {"model_id", "manifest_digest", "checkpoint_digest"})
        native = _identity(data["model_id"], "model")
        revision = _digest(data["manifest_digest"])
        _digest(data["checkpoint_digest"])
        sources = {"model_catalog", "selection"}
    elif kind == "training_result":
        _fields(data, {"run_id", "candidate_manifest_digest", "dataset_version_digest", "checkpoint_digest",
                       "experiment_spec_digest", "metrics_digest"})
        native = _identity(data["run_id"], "run")
        revision = _digest(data["candidate_manifest_digest"])
        for key in ("dataset_version_digest", "checkpoint_digest", "experiment_spec_digest", "metrics_digest"):
            _digest(data[key])
        sources = {"candidate", "selection"}
    elif kind == "dataset_version":
        _fields(data, {"dataset_version_digest", "provenance_run_id"})
        native = revision = _digest(data["dataset_version_digest"])
        _identity(data["provenance_run_id"], "run")
        sources = {"candidate", "selection"}
    else:
        raise ValueError("Unsupported Learning artifact kind")
    if type(value["source"]) is not str or value["source"] not in sources:
        raise ValueError("Unsupported Learning artifact source")
    return [kind, native], revision


def _cv(value):
    _fields(value, {"schema", "source", "run_id", "case_id", "input_id", "case_digest", "input_digest",
                   "compiled_digest", "state", "revision_status"})
    if (value["schema"] != "cv-run-feedback.v1" or value["source"] not in ("variant_run", "selection")
            or value["state"] not in ("completed", "failed", "cancelled") or value["revision_status"] != "unknown"):
        raise ValueError("Unsupported terminal CV run metadata")
    for key in ("run_id", "case_id", "input_id"):
        _identity(value[key])
    for key in ("case_digest", "input_digest"):
        _digest(value[key], prefix=False)
    if value["compiled_digest"] is None:
        if value["state"] not in ("failed", "cancelled"):
            raise ValueError("Completed CV run requires its compiled fingerprint")
    else:
        _digest(value["compiled_digest"], prefix=False)
    # Run identity is exact; compiled/input fingerprints are not a run revision.
    return ["variant_run", value["run_id"]], ""


def artifact_identity(owner, properties):
    if owner == "learning":
        key, revision = _learning(properties)
    elif owner == "cv":
        key, revision = _cv(properties)
    else:
        raise ValueError("Unsupported artifact owner")
    return json.dumps(key, ensure_ascii=False, separators=(",", ":")), revision


def validate_artifact_metadata(item, properties):
    target = item["target"]
    if item["level"] != "domain" or item["status"] != "ready" or target["kind"] != "domain":
        raise ValueError("Unsupported artifact observation")
    _identity(target["project_id"])
    key, revision = artifact_identity(target["owner"], properties)
    if target["key"] != key or target["revision"] != revision:
        raise ValueError("Artifact identity does not match the snapshot")
