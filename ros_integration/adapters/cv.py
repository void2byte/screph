"""Read-only ROS projection of the existing saved-project CV runtime."""

from __future__ import annotations

import json
from typing import TYPE_CHECKING, Callable

if TYPE_CHECKING:
    from ros_integration.frames import RosFrame

OBSERVATION_SCHEMA = "screph.ros.observation.v1"
MAX_OBSERVATION_BYTES = 1024 * 1024
_SUCCESS_STATUSES = {"ok", "ok_empty"}


def _read_project(project_path):
    from screen_selector.selector.persistence.project_location import (
        read_project_document, safe_project_path,
    )
    try:
        path = safe_project_path(project_path)
        project, digest = read_project_document(path)
        if project.get("json_role") != "canonical_project":
            raise ValueError()
        identity = project.get("project_info", {}).get("project_id")
        if not isinstance(identity, str) or not identity:
            raise ValueError()
        return path, identity, digest
    except Exception:
        raise ValueError("ros.cv_saved_project_invalid") from None


def saved_project_sha256(project_path) -> str:
    """Pin a bounded canonical project revision without executing its recipe."""
    return _read_project(project_path)[2]


def _header(value):
    if not isinstance(value, dict):
        raise ValueError("ros.cv_header_invalid")
    sec, nanosec, frame_id = value.get("sec"), value.get("nanosec"), value.get("frame_id")
    if (type(sec) is not int or not -(2**31) <= sec < 2**31
            or type(nanosec) is not int or not 0 <= nanosec < 1_000_000_000
            or not isinstance(frame_id, str) or len(frame_id) > 1024):
        raise ValueError("ros.cv_header_invalid")
    return {"sec": sec, "nanosec": nanosec, "frame_id": frame_id}


def evaluate_frame(project_path, subject_id: str, frame: RosFrame, *,
                   checkpoint: Callable[[], None] | None = None,
                   expected_sha256: str | None = None) -> dict:
    """Execute the saved binding and emit bounded perception JSON only.

    The CV owner validates the canonical schema, subject, ROI and recipe.
    Custom Python execution is disabled. No live widget or project is mutated.
    A live caller can pin its saved project digest across successive frames.
    Caller must still check its ROS session generation before publication.
    """
    from automation_runtime import ProjectCVError, evaluate_project_cv

    header = _header(frame.header)
    path, project_id, before = _read_project(project_path)
    if expected_sha256 is not None and before != expected_sha256:
        raise ValueError("ros.cv_saved_project_changed")
    try:
        if checkpoint is not None:
            checkpoint()
        observation = evaluate_project_cv(
            path, subject_id, frame.image, checkpoint=checkpoint,
            allow_custom_execution=False,
        )
        if checkpoint is not None:
            checkpoint()
    except InterruptedError:
        raise ValueError("ros.cv_cancelled") from None
    except Exception as exc:
        if isinstance(exc, ProjectCVError) and str(exc) == "prepared_project_revision_changed":
            raise ValueError("ros.cv_saved_project_changed") from None
        raise ValueError("ros.cv_execution_failed") from None
    try:
        _, after_id, after = _read_project(path)
    except ValueError:
        raise ValueError("ros.cv_saved_project_changed") from None
    if (before != after or project_id != after_id
            or observation.project_sha256 != before
            or observation.project_id != project_id):
        raise ValueError("ros.cv_saved_project_changed")
    if (observation.status not in _SUCCESS_STATUSES or observation.code_failures
            or any(issue.get("status") not in _SUCCESS_STATUSES for issue in observation.issues)):
        raise ValueError("ros.cv_observation_failed")
    try:
        projected = observation.to_dict()
        # These are local runtime/authoring file references, not ROS data.
        projected.pop("project_path", None)
        projected.pop("authored_source_ref", None)
        projected.pop("code_failures", None)
        projected["issues"] = [
            {"status": issue["status"], "code": issue.get("code", "")}
            for issue in projected["issues"]
        ]
        result = {
            "schema": OBSERVATION_SCHEMA,
            "header": header,
            "project": {"project_id": project_id, "sha256": before,
                        "subject_id": observation.subject_id},
            "observation": projected,
        }
        encoded = json.dumps(result, allow_nan=False, ensure_ascii=False, separators=(",", ":"))
        if len(encoded.encode("utf-8")) > MAX_OBSERVATION_BYTES:
            raise ValueError()
        # Return a detached JSON value, retaining exactly the wire types.
        return json.loads(encoded)
    except Exception:
        raise ValueError("ros.cv_observation_invalid") from None
