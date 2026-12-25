"""Host SDK and CLI for a separately assigned operator. No application session or device imports."""

from __future__ import annotations

import argparse
from contextlib import contextmanager
from dataclasses import asdict, replace
import json
import os
from pathlib import Path
from time import time

from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from runtime.host_capture.protocol import CaptureError, number

from .protocol import LIMIT, PROCESS_RESOURCE, Refused, digest, hex_string, invoke, require
from .review_policy import POLICY, ReviewPolicy, read_private

_ENDPOINT = "runtime.host_execution.review_node"
_REFERENCE = ("command_id", "grant", "fingerprint", "revision")


def _public(key):
    return key.public_key().public_bytes(serialization.Encoding.Raw, serialization.PublicFormat.Raw).hex()


def prepare_assignment(directory, *, node, resource, operator, permission, duration_s):
    """Prepare a proposal in a fresh private directory. Only the node owner can install its public half."""
    require(number(duration_s, 1), "review.invalid_duration")
    key = Ed25519PrivateKey.generate()
    policy = ReviewPolicy(node, resource, operator, permission, int(time()) + duration_s, _public(key))
    path = Path(directory)
    path.mkdir(mode=0o700, exist_ok=False)
    private = key.private_bytes(serialization.Encoding.Raw, serialization.PrivateFormat.Raw,
                                serialization.NoEncryption())
    with os.fdopen(os.open(path / "operator.json", os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600),
                   "w", encoding="utf-8") as file:
        json.dump(dict(assignment=asdict(policy), signing_key=private.hex()), file)
    with (path / POLICY).open("x", encoding="utf-8") as file:
        json.dump(asdict(policy), file, indent=2)
    return dict(assignment=policy.identity, expires_at=policy.expires_at, installed=False)


class Operator:
    """Sign only a fixed review operation. Neither the old lease nor an observer can sign it."""

    def __init__(self, path):
        data = read_private(path)
        require(set(data) == {"assignment", "signing_key"} and hex_string(data["signing_key"]),
                "review.invalid_assignment")
        try:
            self.policy = ReviewPolicy(**data["assignment"])
        except TypeError:
            raise Refused("review.invalid_assignment") from None
        self._key = Ed25519PrivateKey.from_private_bytes(bytes.fromhex(data["signing_key"]))
        require(_public(self._key) == self.policy.public_key, "review.invalid_assignment")

    def exchange(self, channel, op, request):
        self.policy.check(op)
        challenge = invoke(channel, "challenge")
        require(hex_string(challenge, 32), "review.invalid_challenge")
        signature = self._key.sign(self.policy.message(challenge, op, request))
        result = invoke(channel, op, signature=signature.hex(), request_body=request)
        if result is None and op == "pending":
            return None
        require(isinstance(result, dict) and result.get("command_id")
                and digest({k: v for k, v in result.items() if k != "revision"}) == result.get("revision")
                and (op != "pending" or result.get("settled") is False)
                and (op == "pending" or all(result.get(k) == request[k] for k in ("grant", "command_id"))),
                "review.reply_changed")
        if result.get("origin"):
            origin = result["origin"]
            require((origin["node"], origin["resource"]) == (self.policy.node, self.policy.resource),
                    "review.wrong_resource")
        if op == "decide":
            record = result.get("decision")
            require(result.get("settled") is True and record and digest(record["request"]) == digest(request)
                    and result["fingerprint"] == request["fingerprint"]
                    and record["operator"] == self.policy.operator, "review.reply_changed")
        return result


@contextmanager
def management_channel(target, policy):
    """Open only the signed review protocol, never an execution lease."""
    from runtime.host_capture.channels import ZenohChannel
    from .practice_route import PracticeTarget
    from .recipe import RESOURCE
    from .window_route import LocalWindow, ResidentWindow

    require(isinstance(target, (LocalWindow, ResidentWindow, PracticeTarget)) and policy.node == target.profile
            and policy.resource == (RESOURCE if isinstance(target, PracticeTarget) else target.resource),
            "review.wrong_resource")
    if isinstance(target, ResidentWindow):
        from .window_service import connect
        from contextlib import closing
        purpose = "process-review" if policy.resource == PROCESS_RESOURCE else "review"
        with closing(connect(target.access, "control", purpose=purpose, address=target.address)) as channel:
            yield channel
        return
    if isinstance(target, LocalWindow):
        command = [str(target.python), "-E", "-s", "-B", "-u", "-m", _ENDPOINT]
        cwd = target.cwd
    else:
        command, cwd = target._command(_ENDPOINT), None
    channel = ZenohChannel(command, cwd=cwd, endpoint=target.endpoint("control") if isinstance(target, PracticeTarget) else None,
                           response_limit=LIMIT)
    try:
        yield channel
    finally:
        channel.close()


def decision(snapshot, *, outcome, reason, evidence):
    """Pin the exact inspected record. No retry, clearing or replacement of a command."""
    require(snapshot and not snapshot["settled"] and not snapshot["blockers"], "review.unavailable")
    ref = {field: snapshot[field] for field in _REFERENCE}
    return dict(**ref, outcome=outcome, reason=reason, evidence=evidence)


def receiver_evidence(snapshot, record, outcome):
    """The designated operator must verify the receiver record and its provenance before signing."""
    origin = snapshot["origin"]
    require(isinstance(record, dict) and set(record) == {"command_id", "node", "resource", "instance_id",
                                                         "reference", "outcome"}
            and all(record[k] == origin[k] for k in ("instance_id", "node", "resource"))
            and record["command_id"] == snapshot["command_id"] and record["outcome"] == outcome,
            "review.wrong_receiver_receipt")
    return dict(kind="receiver", artifact_sha256=digest(record),
                **{k: record[k] for k in ("command_id", "instance_id", "reference", "outcome")})


def frame_evidence(directory, step_id):
    """Take a fresh observation from an independent read-only assignment."""
    from runtime.program.history import HistoryView

    directory = Path(directory)
    status = json.loads((directory / "status.json").read_bytes())
    require(status["operations"] == [] and status["ok"] and status["status"] == "observed"
            and status["revoked"] and status["cleanup_complete"], "review.observation_required")
    view = HistoryView(directory / "history.sqlite3", run_id=status["run_id"])
    page = view.step(step_id, session_id=status["session_id"])
    require(not page["more"], "review.incomplete_step")
    begin, = [e["data"]["context"] for e in page["events"] if e["phase"] == "begin"]
    event, = [e for e in page["events"] if e["phase"] == "observation"]
    source = status["bound_source"]
    capture = status["placement"]["capture"]
    frame = event["data"]["frame"]
    require(begin["instance_id"] == source["instance_id"] and begin["placement"] == status["placement"]
            and not event["data"]["command_id"] and frame["source_id"] == status["source_id"]
            and frame["node"] == capture["node"] and frame["clock"] == source["clock"]
            and frame["timestamp_origin"] == source["timestamp_origin"]
            and any(e["step_id"] == step_id and e["frame_id"] == frame["frame_id"]
                    and e["captured_at_ns"] == frame["captured_at_ns"] for e in status["events"]),
            "review.wrong_observation")
    return dict(kind="frame", instance_id=source["instance_id"], slot=capture["source"],
                reference=step_id, artifact_sha256=digest(event),
                **{k: frame[k] for k in ("node", "frame_id", "clock", "timestamp_origin", "captured_at_ns", "xxh3_128")})


def _route(args, policy):
    if args.practice_profile:
        from .practice_route import read_profile
        return read_profile(args.practice_profile)
    from .window_route import installed_window

    runtime = json.loads(args.settings.read_bytes())["runtime"]
    installation = runtime["windows"][policy.node]["installation"]
    if policy.resource == PROCESS_RESOURCE:
        # Only the management endpoint uses this route. No application address or launch key.
        target = installed_window(policy.node, None, installation, local_node=runtime["node"])
        return replace(target, resource=PROCESS_RESOURCE)
    return installed_window(policy.node, policy.resource, installation, local_node=runtime["node"])


def _parser():
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    modes = parser.add_subparsers(dest="action", required=True)
    attach = modes.add_parser("attach", allow_abbrev=False, help="Link a settled frame review to a closed host run")
    for name in ("run", "snapshot", "observation"):
        attach.add_argument("--" + name, type=Path, required=True)
    setup = modes.add_parser("prepare", allow_abbrev=False, help="Prepare local files, grants no access")
    setup.add_argument("--out", type=Path, required=True)
    for name in ("node", "resource", "operator"):
        setup.add_argument("--" + name, required=True)
    setup.add_argument("--permission", choices=("inspect", "reconcile"), required=True)
    setup.add_argument("--duration-s", type=int, required=True)
    for name in ("pending", "inspect", "decide"):
        tool = modes.add_parser(name, allow_abbrev=False)
        tool.add_argument("--operator-file", type=Path, required=True)
        route = tool.add_mutually_exclusive_group(required=True)
        route.add_argument("--settings", type=Path)
        route.add_argument("--practice-profile", type=Path)
        route.add_argument("--on-client", action="store_true", help="Review the local process journal directly")
        if name == "inspect":
            tool.add_argument("--grant", required=True)
            tool.add_argument("--command-id", required=True)
        if name == "decide":
            tool.add_argument("--snapshot", type=Path, required=True)
            kind = tool.add_mutually_exclusive_group(required=True)
            kind.add_argument("--receiver", type=Path)
            kind.add_argument("--observation", type=Path)
            tool.add_argument("--step-id")
            tool.add_argument("--outcome", choices=("effect_confirmed", "no_effect"), required=True)
            tool.add_argument("--reason", required=True)
    return parser


def _run(args):
    if args.action == "attach":
        from .late_effect import attach_review
        response = json.loads(args.snapshot.read_bytes())
        require(response["ok"] is True, "review.unavailable")
        return attach_review(args.run, response["result"], args.observation)
    if args.action == "prepare":
        return prepare_assignment(args.out, node=args.node, resource=args.resource, operator=args.operator,
                                  permission=args.permission, duration_s=args.duration_s)
    operator = Operator(args.operator_file)
    operator.policy.check(args.action)
    request = {}
    if args.action == "inspect":
        request = dict(command_id=args.command_id, grant=args.grant)
    if args.action == "decide":
        row = json.loads(args.snapshot.read_bytes())["result"]
        require(bool(args.observation) == bool(args.step_id), "review.observation_required")
        if args.receiver:
            evidence = receiver_evidence(row, json.loads(args.receiver.read_bytes()), args.outcome)
        else:
            evidence = frame_evidence(args.observation, args.step_id)
        request = decision(row, outcome=args.outcome, reason=args.reason, evidence=evidence)
    if args.on_client:
        from .ledger import journal_directory
        from .process_contract import RESOURCE
        from .review_node import ReviewService

        require(operator.policy.resource == RESOURCE, "review.wrong_resource")
        service = ReviewService(journal_directory(), assigned=(operator.policy.node, RESOURCE))
        return operator.exchange(service, args.action, request)
    with management_channel(_route(args, operator.policy), operator.policy) as channel:
        return operator.exchange(channel, args.action, request)


def main(argv=None):
    args = _parser().parse_args(argv)
    try:
        result = _run(args)
    except Refused as exc:
        reason = exc.code
    except (OSError, KeyError, TypeError, ValueError, CaptureError, RuntimeError):
        reason = "review.unavailable"
    else:
        print(json.dumps(dict(ok=True, result=result), ensure_ascii=True))
        return 0
    print(json.dumps(dict(ok=False, reason=reason, retry_permitted=False)))
    return 3


if __name__ == "__main__":
    raise SystemExit(main())
