"""Small, closed control envelopes. Frames retain the separate Capture protocol."""

from __future__ import annotations

from dataclasses import asdict, dataclass
from hashlib import sha256
import json
import re
from uuid import uuid4

from runtime.host_capture.protocol import MAX_HEADER, CaptureError, message, number, token
from runtime.portable_values import portable_to_document, valid_code
from runtime.program.commands import Command, DispatchEvidence, Receipt, Target
from screph_client.framing import RecognitionError, pack, unpack

VERSION = "screph.execution.6"
LIMIT = MAX_HEADER + 4
DESKTOP_RESOURCE = "desktop.pointer"
PROCESS_RESOURCE = "client.process"


class Refused(RuntimeError):
    """Stable codes only. No driver messages, desktop titles or credentials on the wire."""

    def __init__(self, code):
        self.code = code if valid_code(code) else "execution.refused"
        super().__init__(self.code)


class Interrupted(Refused):
    """Some part of an operation may already have reached the device."""

    def __init__(self, code, phase, release):
        super().__init__(code)
        self.phase = phase if valid_code(phase) else "interrupted"
        self.release = release if release in ("confirmed", "not_held") else "unknown"


def require(condition, code="execution.invalid_message"):
    if not condition:
        raise Refused(code)


def digest(value):
    data = json.dumps(value, allow_nan=False, sort_keys=True, separators=(",", ":"), ensure_ascii=True)
    return sha256(data.encode("ascii")).hexdigest()


def hex_string(value, length=64):
    return isinstance(value, str) and len(value) == length and re.fullmatch("[0-9a-f]+", value) is not None


def window_instance(node, slot, pid, created_at):
    return digest(dict(node=node, slot=slot, pid=pid, created_at=created_at))


def reply_limit(op):
    # Only the grant catalogue and a closed journal can exceed a single command.
    # All requests, individual receipts, pulses and STOP keep their original bound.
    if op == "open":
        return 64 * 1024 + 4
    if op in ("attempt.inspect", "attempt.resolve"):
        return 4 * 1024 * 1024 + 4
    return LIMIT


def read(body, *, reply_to=None):
    require(isinstance(body, (bytes, memoryview)) and 4 <= len(body) <= reply_limit(reply_to))
    try:
        row, data = unpack(body)
    except (RecognitionError, RecursionError, ValueError):
        raise Refused("execution.invalid_message") from None
    require(not data and row.get("v") == VERSION and token(row.get("request")))
    return row


def request_message(request, op, **fields):
    """Encoding errors occur locally, before transport ownership or any dispatch."""
    try:
        return message(dict(v=VERSION, request=request, op=op, **fields))
    except (CaptureError, RecognitionError):
        raise Refused("execution.message_size") from None


def invoke(channel, op, *, timeout=10, **fields):
    """One exchange. A missing reply never results in a second submission."""
    request = uuid4().hex
    reply = read(channel.exchange(request_message(request, op, **fields), timeout, None), reply_to=op)
    require(reply["request"] == request and reply.get("op") == op, "execution.reply_changed")
    if "error" in reply:
        raise Refused(reply["error"])
    require(set(reply) == {"v", "request", "op", "result"})
    return reply["result"]


def respond(body, handler):
    row = read(body)
    op = row.pop("op")
    envelope = dict(v=row.pop("v"), request=row.pop("request"), op=op)
    try:
        result = handler(op, row)
        body = pack(dict(envelope, result=result))
        require(len(body) <= reply_limit(op), "execution.reply_too_large")
        return body
    except Refused as error:
        return message(dict(envelope, error=error.code))
    except Exception:
        return message(dict(envelope, error="execution.node_error"))


@dataclass(frozen=True, slots=True)
class Grant:
    run: str
    release: str
    binding: str
    resource: str
    generation: str
    operations: tuple[str, ...]
    conditions: tuple[str, ...]
    heartbeat_ns: int

    def __post_init__(self):
        require(all(token(v) for v in (self.run, self.release, self.resource)))
        require(hex_string(self.binding) and hex_string(self.generation, 32))
        require(isinstance(self.operations, tuple) and len(set(self.operations)) == len(self.operations)
                and all(token(op) for op in self.operations))
        require(isinstance(self.conditions, tuple) and len(set(self.conditions)) == len(self.conditions)
                and all(op in self.operations for op in self.conditions), "execution.invalid_conditions")
        require(number(self.heartbeat_ns, 1, 60_000_000_000))

    @property
    def target(self):
        require(self.operations, "execution.observation_only")
        return Target(self.resource, self.generation, self.operations)

    @property
    def identity(self):
        return digest(asdict(self))


def claim(frame, pixel_checksum, state):
    return dict(frame=frame.frame_id, sequence=frame.sequence, timestamp=frame.captured_at_ns,
                geometry=frame.coordinate_space_revision, source=frame.source_id,
                session=frame.session_id, xxh3_128=pixel_checksum, state=state)


def intent(command: Command, frame):
    return dict(run=command.run_id, step=command.step_id, id=command.command_id, frame=frame,
                operation=command.decision.operation, arguments=portable_to_document(command.decision.arguments),
                reason=command.decision.reason)


def receipt_evidence(row, command_id):
    require(set(row) == {"id", "status", "evidence"} and row["id"] == command_id)
    status = row["status"]
    require(status in ("unknown", "completed", "rejected", "interrupted"))
    ev = DispatchEvidence(**row["evidence"])
    require(valid_code(ev.code) and valid_code(ev.phase) and number(ev.state_version)
            and ev.release in ("not_held", "confirmed", "unknown"))
    if status == "completed":
        require(number(ev.boundary_ns, 1) and ev.release != "unknown" and ev.phase == "returned")
    elif status == "interrupted":
        require(ev.boundary_ns is None and ev.phase == "applying" and ev.release == "not_held")
    else:
        require(ev.boundary_ns is None and (status != "rejected" or ev.release == "not_held"))
    return status, ev


def unpack_receipt(row, command_id, target):
    status, evidence = receipt_evidence(row, command_id)
    return Receipt(command_id, target, status, evidence)


def outcome(command_id, status, phase, state, code, *, release="not_held", boundary=None):
    evidence = DispatchEvidence(phase, release, state, boundary, code)
    return dict(id=command_id, status=status, evidence=asdict(evidence))
