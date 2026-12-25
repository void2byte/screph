"""Application-defined milestones. Only a settled command or an acknowledged observation can advance."""

from __future__ import annotations

from dataclasses import dataclass
from hashlib import sha256
from itertools import groupby
import json

from .history import HistoryError, HistoryView
from .session import StepResult


def _check(condition):
    if not condition:
        raise HistoryError("history.invalid_checkpoint")


@dataclass(frozen=True, slots=True)
class Checkpoint:
    unit: str
    run_id: str
    step_id: str
    frame_id: str
    command_id: str
    reason: str
    result_ref: str = ""

    @classmethod
    def observed(cls, unit: str, step: StepResult, *, result_ref=""):
        _check(step.frame is not None and (
            step.status == "confirmed" and step.command_id and step.operation == unit
            or step.status == "skipped" and not step.command_id and not step.operation))
        return cls(unit, step.run_id, step.step_id, step.frame.frame_id, step.command_id, step.reason, result_ref)


def _events(history, fingerprint):
    """Read the whole closed run, including intents outside the last reported step."""
    cursor, head = 0, None
    while True:
        page = history.events(after=cursor, limit=100)
        if head is None:
            head = page["head"]
            header = {k: page[k] for k in ("schema", "run_id", "versions")}
            fingerprint.update(json.dumps(header, sort_keys=True, allow_nan=False).encode("ascii") + b"\n")
        _check(head == page["head"] and all(page[k] == v for k, v in header.items()))
        for row in page["events"]:
            _check(row["seq"] == cursor + 1)
            cursor = row["seq"]
            yield row
        if not page["more"]:
            return
        _check(cursor == page["cursor"])


def _confirmed(rows, point):
    """A returned receipt alone cannot establish a checkpoint, even when dispatch was reconciled."""
    data = [row["data"] for row in rows]
    phases = [row["phase"] for row in rows]
    last = data[-1]
    _check(last["frame_id"] == point.frame_id and last["command_id"] == point.command_id
           and last["reason"] == point.reason and last["confirmation_required"] is False)
    if not point.command_id:
        _check(phases == ["begin", "observation", "decision"] and last["status"] == "skipped"
               and not data[1]["checking"] and data[1]["frame"]["frame_id"] == point.frame_id
               and not last.get("review"))
        return
    _check(phases[:4] == ["begin", "observation", "intent", "receipt"]
           and phases[-2:] == ["observation", "verification"] and last["status"] == "confirmed"
           and data[2]["operation"] == point.unit and data[2]["frame_id"] == data[1]["frame"]["frame_id"])
    pos = 3
    if data[pos]["status"] in ("unknown", "accepted"):
        pos += 1
        _check(phases[pos] == "reconcile")
    receipt = data[pos]
    boundary = receipt["execution"]["boundary_ns"]
    _check(receipt["status"] == "completed" and receipt["confirmation_required"] is True
           and receipt["completed_at_ns"] == boundary and receipt["execution"]["release"] in ("confirmed", "not_held")
           and data[1]["frame"]["captured_at_ns"] < boundary and (len(data) - pos - 1) % 2 == 0
           and all(row["command_id"] == point.command_id for row in data[2:]))
    previous = data[1]["frame"]
    for i in range(pos + 1, len(data), 2):
        sample, verification = data[i:i + 2]
        _check(phases[i:i + 2] == ["observation", "verification"] and sample["checking"] is True
               and sample["frame"]["captured_at_ns"] > boundary and sample["after"]["completed_at_ns"] == boundary
               and sample["frame"]["frame_id"] == verification["frame_id"]
               and sample["after"]["frame_id"] == previous["frame_id"]
               and sample["frame"]["captured_at_ns"] > previous["captured_at_ns"]
               and verification["status"] == ("confirmed" if i + 2 == len(data) else "unconfirmed"))
        previous = sample["frame"]


def checkpoint_digest(history: HistoryView, *, session_id, context, checkpoints, interruption_step, reason):
    """Validate all actions, correlate completed units and seal the ordered history, including every skipped read."""
    _check((interruption_step is None and reason is None) or (interruption_step and reason))
    expected = iter(checkpoints)
    current = next(expected, None)
    fingerprint = sha256()
    previous = None
    seen = set()
    for step_id, group in groupby(_events(history, fingerprint), key=lambda row: row["step_id"]):
        rows = list(group)
        _check(step_id not in seen and (interruption_step is None or previous != interruption_step)
               and rows[0]["phase"] == "begin"
               and all(row["session_id"] == session_id for row in rows))
        seen.add(step_id)
        previous = step_id
        for row in rows:
            fingerprint.update(json.dumps(row, ensure_ascii=True, sort_keys=True, allow_nan=False,
                                          separators=(",", ":")).encode("ascii") + b"\n")
        begin = rows[0]["data"]
        _check(begin["binding"]["run_id"] == history.run_id and begin["binding"]["session_id"] == session_id
               and all(begin["context"][k] == v for k, v in context.items()))
        if current and current.step_id == step_id:
            _check(current.run_id == history.run_id)
            _confirmed(rows, current)
            current = next(expected, None)
        else:
            # Preview/watch frames may intervene. Never step over an unaccounted intent or a failed command.
            last = rows[-1]["data"]
            _check([r["phase"] for r in rows] == ["begin", "observation", "decision"]
                   and not last["command_id"] and last["frame_id"] == rows[1]["data"]["frame"]["frame_id"])
            if step_id == interruption_step:
                _check(last["status"] == "blocked" and last["reason"] == reason)
            else:
                _check(last["status"] == "skipped")
    _check(previous and (interruption_step is None or previous == interruption_step) and current is None)
    return fingerprint.hexdigest()


def attempt_digest(history: HistoryView, *, session_id, context, checkpoints, commands, strict_intents=False):
    """Correlate a possibly torn final step with owner evidence. Never trust a status counter alone."""
    fingerprint = sha256()
    remaining = {row["id"]: row for row in commands}
    expected = iter(checkpoints)
    current = next(expected, None)
    seen = set()
    for step_id, group in groupby(_events(history, fingerprint), key=lambda row: row["step_id"]):
        rows = list(group)
        _check(step_id not in seen and rows[0]["phase"] == "begin"
               and all(row["session_id"] == session_id for row in rows))
        seen.add(step_id)
        begin = rows[0]["data"]
        _check(begin["binding"]["run_id"] == history.run_id and begin["binding"]["session_id"] == session_id
               and all(begin["context"][key] == value for key, value in context.items()))
        for row in rows:
            fingerprint.update(json.dumps(row, ensure_ascii=True, sort_keys=True, allow_nan=False,
                                          separators=(",", ":")).encode("ascii") + b"\n")
        if current and current.step_id == step_id:
            _check(current.run_id == history.run_id)
            _confirmed(rows, current)
            current = next(expected, None)
        intents = [row["data"] for row in rows if row["phase"] == "intent"]
        _check(len(intents) <= 1)
        if not intents:
            _check(not any(row["data"].get("command_id") for row in rows))
            continue
        intent, = intents
        command = remaining.pop(intent["command_id"], None)
        statuses = [row["data"] for row in rows if row["phase"] in ("receipt", "reconcile", "verification")]
        _check(all(outcome["command_id"] == intent["command_id"] for outcome in statuses
                   if outcome.get("command_id")))
        if command is None:
            _check(not strict_intents)
            # A committed local intent may have never reached a now definitively closed grant.
            _check(not any(s["status"] in ("completed", "confirmed", "unconfirmed") for s in statuses))
        else:
            _check(command["step"] == step_id and command["operation"] == intent["operation"])
            for state in statuses:
                if state["status"] == "confirmed":
                    _check(command["outcome"] == "effect_confirmed" and state["frame_id"] == command["frame"])
    _check(current is None and not remaining)
    return fingerprint.hexdigest()
