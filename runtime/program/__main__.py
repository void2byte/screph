"""Offline wiring check, scoped inbox and explicit handling receipts for local tools and agents."""

import argparse
from dataclasses import asdict
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from runtime.inspection import FrameReference
from runtime.sources import CoordinateSpace, SourceFrame, SourceKind, SourceSpec

from .commands import Decision, Receipt, Target
from .history import HistoryError, HistoryView, compare_steps
from .notices import FileMailbox, report
from .review import review_recording
from .session import Observation, ProgramSession


class _FixtureSource:
    spec = SourceSpec("fixture.camera", SourceKind.IMAGE_SERIES, "fixture", "1",
                             CoordinateSpace("fixture.pixels", "v1", 1, 1))
    clock = 0

    def read_next(self, timeout):
        self.clock += 1
        frame = FrameReference("fixture.session", self.spec.source_id, f"frame-{self.clock}", self.clock,
                                "v1", self.clock)
        return SourceFrame(frame, 1, 1, 4, "bgra8", bytes([41 + self.clock, 0, 0, 255]))


class _FixtureExecutor:
    target = Target("fixture.counter", "v1", ("record_count",))

    def __init__(self):
        self.recorded = {}

    def describe(self):
        return self.target

    def submit(self, command):
        self.recorded[command.command_id] = command.decision.arguments["count"]
        raise TimeoutError("simulated lost reply")

    def status(self, command_id):
        return Receipt(command_id, self.target, "completed" if command_id in self.recorded else "unknown")


def self_test():
    executor = _FixtureExecutor()
    source = _FixtureSource()
    session = ProgramSession(
        run_id="fixture.run", session_id="fixture.session", source=source,
        recognize=lambda frame: Observation(frame.frame_ref, {"count": frame.pixels[0]}),
        executor=executor, clock_ns=lambda: source.clock,
    )
    initial = session.step(lambda obs: Decision("count_ready", "record_count", obs.values), timeout=0,
                           confirm=lambda obs: obs.values["count"] == 43)
    with TemporaryDirectory() as temp:
        mailbox = FileMailbox(Path(temp), "fixture", "local-test")
        first = report(mailbox, initial.incident())
        second = report(mailbox, initial.incident())
        queued = mailbox.status(first.event_id)
        count = len(list((mailbox.root / "messages").glob("*.json")))
    final = session.reconcile()
    proof = session.verify(timeout=0)
    ok = (initial.status == "unknown" and final.status == "completed" and first == second
          and proof.status == "confirmed" and proof.command_id == final.command_id
          and first.status == queued == "queued" and count == 1
          and executor.recorded == {final.command_id: 42} and initial.command_id == final.command_id)
    return {"ok": ok, "fixture": True, "binding": session.describe(), "step_id": final.step_id,
            "command_id": final.command_id, "initial": initial.status, "reconciled": final.status,
            "verification": proof.status, "notice": asdict(first), "mailbox_records": count, "real_device": False}


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="action", required=True)
    commands.add_parser("self-test", help="Use synthetic pixels, an in-memory counter and a temporary mailbox")
    history = commands.add_parser("history", help="Inspect a local run without loading the program")
    history.add_argument("--file", type=Path, required=True)
    history.add_argument("--run-id")
    history.add_argument("--after", type=int, default=0)
    history.add_argument("--limit", type=int, default=20)
    mode = history.add_mutually_exclusive_group()
    mode.add_argument("--incidents", action="store_true")
    mode.add_argument("--events", action="store_true", help="Read ordered events after a run cursor")
    mode.add_argument("--step-id")
    compare = commands.add_parser("compare", help="Locate the first observable difference between two steps")
    review = commands.add_parser("review", help="Check a single recording against an approved offline reference")
    for pair in (compare, review):
        pair.add_argument("--file", type=Path, required=True)
        pair.add_argument("--step-id", required=True)
        pair.add_argument("--candidate", type=Path, required=True)
        pair.add_argument("--candidate-step-id", required=True)
    review.add_argument("--expect", nargs=2, metavar=("MODULE", "SHA256"), action="append", default=[])
    for action in ("inbox", "status", "ack"):
        route = commands.add_parser(action)
        route.add_argument("--root", type=Path, required=True)
        route.add_argument("--sender", required=True)
        route.add_argument("--recipient", required=True)
        if action == "inbox":
            route.add_argument("--limit", type=int, default=20)
        else:
            route.add_argument("--event-id", required=True)
        if action == "ack":
            route.add_argument("--message-id", required=True)
    args = parser.parse_args(argv)
    if args.action == "self-test":
        result = self_test()
    elif args.action in ("history", "compare", "review"):
        try:
            if args.action == "review":
                changes = dict(args.expect)
                if len(changes) != len(args.expect):
                    raise HistoryError("review.duplicate_change")
                result = review_recording(HistoryView.open(args.file), args.step_id, HistoryView.open(args.candidate),
                                          args.candidate_step_id, expected_changes=changes)
            elif args.action == "compare":
                result = dict(ok=True, **compare_steps(HistoryView.open(args.file), args.step_id,
                                                       HistoryView.open(args.candidate), args.candidate_step_id))
            else:
                reader = (HistoryView(args.file, run_id=args.run_id) if args.run_id is not None
                          else HistoryView.open(args.file))
                page = dict(after=args.after, limit=args.limit)
                if args.events:
                    data = reader.events(**page)
                elif args.step_id is not None:
                    data = reader.step(args.step_id, **page)
                else:
                    data = reader.steps(incidents=args.incidents, **page)
                result = dict(ok=True, **data)
        except (HistoryError, ValueError) as error:
            result = dict(ok=False, error=str(error) if isinstance(error, HistoryError) else "history.invalid_query")
    else:
        box = FileMailbox(args.root, args.sender, args.recipient)
        if args.action == "inbox":
            result = {"ok": True, "events": box.pending(limit=args.limit)}
        else:
            if args.action == "ack":
                box.acknowledge(args.event_id, args.message_id)
            state = box.status(args.event_id)
            result = {"ok": state != "missing", "event_id": args.event_id, "status": state}
    print(json.dumps(result, ensure_ascii=False))
    return 0 if result["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
