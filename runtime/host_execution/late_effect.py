"""Bind a later owner decision to a closed, unconfirmed window step without rewriting history.

This is host evidence, never authority to settle a command. The owner separately
requires the corresponding resolved admission for observation and transfer.
"""

from __future__ import annotations

import json
from pathlib import Path
import sqlite3

from runtime.host_capture.protocol import number
from runtime.program.history import HistoryError, HistoryView

from .liveness import StopReport
from .protocol import DESKTOP_RESOURCE, Refused, digest, hex_string, require
from .window_identity import create_document, read_document

_FILE = "effect-review.json"
_ERROR = "review.effect_changed"


def _check(directory, state, row, history):
    command, grant = state["command_id"], state["grant"]
    step = state["events"][-1]
    require(state["run_id"] == directory.name and state["ok"] is False and state["terminal"] is True
            and state["status"] == "blocked" and state["revoked"] is True and state["cleanup_complete"] is True
            and not state["link_failure"] and step["status"] == "unconfirmed"
            and command == step["command_id"] == state["review"]["command_id"] == row["command_id"]
            and grant == state["review"]["grant"] == row["grant"] and hex_string(command, 32)
            and hex_string(grant) and not (directory / "STOP").exists(), _ERROR)
    report = StopReport.read(state["stop_report"], grant)
    require(row["stop_report"] == state["stop_report"] and report.reason == "execution.finished"
            and report.cancellation == "returned" and report.command_id == command and report.release == "confirmed"
            and row["settled"] is True and not row["blockers"] and number(row["owner_closed_at_ns"], 1)
            and row["revision"] == digest({k: v for k, v in row.items() if k != "revision"}), _ERROR)
    decision, receipt, origin = row["decision"], row["receipt"], row["origin"]
    request = decision["request"]
    require(hex_string(decision["authority"]) and request["outcome"] == "effect_confirmed"
            and all(request[k] == row[k] for k in ("grant", "command_id", "fingerprint"))
            and receipt["id"] == command and receipt["status"] == "completed", _ERROR)
    proof, evidence = request["evidence"], receipt["evidence"]
    source = state["bound_source"]
    require(origin["resource"] == state["review"]["resource"] == DESKTOP_RESOURCE
            and origin["node"] == state["review"]["node"] and origin["step_id"] == step["step_id"]
            and origin["instance_id"] == source["instance_id"] and origin["condition_required"] is False
            and all(origin[k] == state[k] for k in ("session_id", "run_id", "release"))
            and evidence["release"] == "confirmed" and evidence["phase"] == "returned"
            and number(evidence["boundary_ns"], 1) and proof["kind"] == "frame"
            and all(proof[k] == origin[k] for k in ("node", "slot", "clock", "timestamp_origin", "instance_id"))
            and proof["frame_id"] != origin["frame_id"]
            and number(proof["captured_at_ns"], evidence["boundary_ns"] + 1), _ERROR)
    last = history.activity(limit=1)["steps"][0]
    page = history.step(step["step_id"], session_id=state["session_id"])
    events = page["events"]
    context = events[0]["data"]["context"]
    intent, = [e["data"] for e in events if e["phase"] == "intent"]
    sent, = [e["data"] for e in events if e["phase"] == "receipt"]
    final = events[-1]["data"]
    require(not page["more"] and last["status"] == final["status"] == "unconfirmed"
            and last["step_id"] == step["step_id"] and last["session_id"] == state["session_id"]
            and all(context[k] == origin[k] for k in ("release", "instance_id"))
            and sent["status"] == "completed" and sent["execution"] == evidence
            and sent["completed_at_ns"] == evidence["boundary_ns"] and events[-1]["phase"] == "verification"
            and intent["command_id"] == sent["command_id"] == final["command_id"] == last["command_id"] == command
            and origin["operation"] == intent["operation"] and state["operations"] == [intent["operation"]]
            and sent["frame_id"] == intent["frame_id"] == origin["frame_id"]
            and final["frame_id"] == step["frame_id"], _ERROR)
    return proof


def reviewed_frame(directory, state, history):
    saved = read_document(directory / _FILE)
    require(saved["status_ref"] == digest(state), _ERROR)
    return _check(directory, state, saved["review"], history)["frame_id"]


def attach_review(directory, snapshot, observation):
    """Check a settled review response and the independent recording before appending the host evidence."""
    from .reconcile import frame_evidence

    directory = Path(directory).absolute()
    try:
        require(all((directory / f).resolve() == directory / f
                    for f in ("status.json", "history.sqlite3", _FILE, "STOP")), _ERROR)
        status = directory / "status.json"
        state = json.loads(status.read_bytes())
        history = HistoryView(directory / "history.sqlite3", run_id=directory.name)
        proof = _check(directory, state, snapshot, history)
        require(proof == frame_evidence(observation, proof["reference"]), "review.wrong_observation")
        path = directory / _FILE
        record = dict(status_ref=digest(state), review=snapshot)
        require(json.loads(status.read_bytes()) == state and not (directory / "STOP").exists(), _ERROR)
        if not path.exists():
            create_document(path, record)
        require(read_document(path) == record, _ERROR)
        return dict(run_id=state["run_id"], command_id=state["command_id"], receipt=str(path),
                    input_authorized=False, retry_permitted=False)
    except (OSError, KeyError, TypeError, IndexError, ValueError, sqlite3.Error, HistoryError):
        raise Refused(_ERROR) from None
