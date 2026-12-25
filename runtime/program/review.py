"""Independent check of two owner-assigned, offline, single-step recordings.

This verifier does not import either application. Matching evidence is not permission to deploy.
"""

from collections.abc import Mapping
import json
import re

from .history import HistoryError, HistoryView, compare_pages


def _require(condition, code):
    if not condition:
        raise HistoryError("review." + code)


def _digest(value):
    return isinstance(value, str) and re.fullmatch(r"[a-f0-9]{64}", value) is not None


def _observation(data, binding, command_id):
    frame = data["frame"]
    _require(data["command_id"] == command_id and data["checking"] is bool(command_id)
             and isinstance(data["request"], dict) and isinstance(data["values"], dict), "observation")
    _require(frame["source_id"] == binding["source_id"]
             and frame["coordinate_space_revision"] == binding["coordinate_space_revision"]
             and isinstance(frame["frame_id"], str) and frame["frame_id"].strip()
             and isinstance(frame["xxh3_128"], str) and re.fullmatch(r"[a-f0-9]{32}", frame["xxh3_128"]),
             "frame")
    _require(type(frame["sequence"]) is int and frame["sequence"] >= 0, "frame_sequence")
    return frame


def _validate(page):
    events = page["events"]
    header = events[0]["data"]
    binding = header["binding"]
    _require(events[0]["phase"] == "begin" and binding["run_id"] == page["run_id"]
             and all(row["session_id"] == binding["session_id"] for row in events), "binding")
    _require(binding["target_id"] in (None, "fixture.recorder")
             and not binding["pending_command_id"] and not binding["verification_command_id"], "not_offline")
    phases = [e["phase"] for e in events]
    _require(phases[:2] == ["begin", "observation"], "incomplete")
    first = _observation(events[1]["data"], binding, "")
    if phases == ["begin", "observation", "decision"]:
        decision = events[2]["data"]
        _require(decision["status"] == "skipped" and not decision["command_id"]
                 and decision["frame_id"] == first["frame_id"] and decision["confirmation_required"] is False,
                 "skip")
        return
    _require(header["confirm"] is True and binding["target_id"] == "fixture.recorder"
             and phases[2:4] == ["intent", "receipt"] and len(events) >= 6
             and phases[4:] == ["observation", "verification"] * ((len(events) - 4) // 2), "incomplete")
    intent, receipt = events[2]["data"], events[3]["data"]
    command = intent["command_id"]
    _require(isinstance(command, str) and command.strip() and intent["operation"] in binding["operations"]
             and intent["frame_id"] == first["frame_id"] and isinstance(intent["arguments"], dict), "intent")
    _require(type(first["captured_at_ns"]) is int, "frame_time")
    completed = receipt["completed_at_ns"]
    _require(receipt["command_id"] == command and receipt["frame_id"] == first["frame_id"]
             and receipt["status"] == "completed" and receipt["confirmation_required"] is True
             and type(completed) is int and first["captured_at_ns"] <= completed, "receipt")
    sequence = first["sequence"]
    frame_ids = {first["frame_id"]}
    for i in range(4, len(events), 2):
        frame = _observation(events[i]["data"], binding, command)
        proof = events[i+1]["data"]
        _require(frame["frame_id"] not in frame_ids and frame["sequence"] > sequence
                 and type(frame["captured_at_ns"]) is int
                 and frame["captured_at_ns"] > completed, "stale_verification")
        frame_ids.add(frame["frame_id"])
        sequence = frame["sequence"]
        confirmed = proof["status"] == "confirmed"
        _require(proof["command_id"] == command and proof["frame_id"] == frame["frame_id"]
                 and proof["status"] in ("confirmed", "unconfirmed")
                 and (not confirmed or i + 2 == len(events))
                 and proof["confirmation_required"] is (not confirmed), "verification")


def _scope(page):
    start = page["events"][0]["data"]
    binding = start["binding"]
    # Instance IDs, clock readings and timing measurements belong to a single run.
    return json.dumps([start["context"], start["confirm"], binding["source_revision"],
                       binding["coordinate_space_revision"], binding["target_id"], binding["operations"]], sort_keys=True, allow_nan=False)


def review_recording(reference: HistoryView, step_id: str, candidate: HistoryView, candidate_step_id: str,
                     *, expected_changes: Mapping[str, str]):
    """The reviewer pins the trusted reference and exact replacements of existing fingerprints."""
    _require(reference.run_id != candidate.run_id, "same_run")
    left = reference.single_step(step_id)
    right = candidate.single_step(candidate_step_id)
    expected = dict(left["versions"])
    for key, value in expected_changes.items():
        _require(_digest(expected.get(key)) and _digest(value), "invalid_change")
        expected[key] = value
    try:
        _validate(left)
        _validate(right)
        same_scope = _scope(left) == _scope(right)
        diff = compare_pages(left, right)
        same_versions = json.dumps(expected, sort_keys=True, allow_nan=False) == json.dumps(
            right["versions"], sort_keys=True, allow_nan=False)
    except (IndexError, KeyError, TypeError, ValueError) as error:
        raise HistoryError("review.invalid_recording") from error
    return dict(ok=same_scope and same_versions and diff["same_behavior"], scope_match=same_scope,
                expected_versions_match=same_versions, expected_changes=sorted(expected_changes), **diff)
