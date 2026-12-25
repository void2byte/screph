"""Agent CLI for an existing panel: named commands, structured status and evidence."""

import argparse
import json
from pathlib import Path
import sys

from PySide6.QtCore import QCoreApplication, QObject, QTimer

from .client import TestSessionClient
from .cli_plans import add_plan_arguments, plan_from_arguments
from .contracts import PROTOCOL_VERSION


class AgentCommand(QObject):
    def __init__(self, args):
        super().__init__()
        self.args = args
        self.exit_code = 2
        self.client = TestSessionClient(self)
        self.client.connected.connect(self._connected)
        self.client.response_received.connect(self._response)
        self.client.event_received.connect(self._event)
        self.client.error_received.connect(self._error)
        self.client.disconnected.connect(self._disconnected)
        self.deadline = QTimer(self)
        self.deadline.setSingleShot(True)
        self.deadline.timeout.connect(lambda: self._error("Test Lab control command timed out"))
        self.waiting_for_report = False
        self.finished = False
        self.plan = plan_from_arguments(args) if args.command == "run" else None
        if args.command == "replay":
            from .replay import load_replay
            if args.report_file is None:
                raise ValueError("replay requires --report-file")
            self.plan = load_replay(args.report_file)
        self.connect_deadline = QTimer(self)
        self.connect_deadline.setSingleShot(True)
        self.connect_deadline.timeout.connect(lambda: self._error("Test Lab panel is not available"))

    def start(self):
        descriptor = json.loads(self.args.session.read_text(encoding="utf-8"))
        if descriptor.get("format") != "screph.test-lab-control.v1" or descriptor.get("protocol_version") != PROTOCOL_VERSION:
            raise ValueError("Unsupported Test Lab control descriptor")
        self.deadline.start(max(1, self.args.timeout) * 1000)
        self.connect_deadline.start(5_000)
        self.client.connect_to(descriptor["server_name"])

    def _connected(self, hello):
        self.connect_deadline.stop()
        if hello.get("role") != "test-lab-control":
            self._error("This endpoint is not a Test Lab panel")
            return
        payload = {}
        if self.args.command in {"run", "replay"}:
            payload["plan"] = self.plan.to_document()
            self.waiting_for_report = not self.args.no_wait
        elif self.args.command == "approve-reviewed-code":
            payload["review"] = {key: getattr(self.args, key) for key in
                                 ("task_id", "action_id", "step_id", "source_digest", "source_contract_digest")}
            if any(not value for value in payload["review"].values()):
                self._error("approve-reviewed-code requires task/action/step IDs and both reviewed digests")
                return
        elif self.args.command == "verification-log":
            payload["after_sequence"] = self.args.after_sequence
        self.client.request("run" if self.args.command == "replay" else self.args.command, **payload)

    def _response(self, response):
        print(json.dumps(response, ensure_ascii=True), flush=True)
        if not self.waiting_for_report:
            flag = {"approve-reviewed-code": "approved", "thread-snapshot": "captured"}.get(self.args.command)
            self._finish(2 if flag and not response.get("result", {}).get(flag) else 0)

    def _event(self, event):
        print(json.dumps(event, ensure_ascii=True), flush=True)
        if self.waiting_for_report and event.get("event") == "run_completed":
            self._finish(0 if event.get("report", {}).get("status") == "passed" else 2)

    def _error(self, message):
        print(str(message), file=sys.stderr, flush=True)
        self._finish(2)

    def _disconnected(self):
        if not self.finished:
            self._error("Test Lab control connection closed before the response")

    def _finish(self, code):
        if self.finished:
            return
        self.finished = True
        self.exit_code = code
        self.deadline.stop()
        self.connect_deadline.stop()
        self.client.disconnect()
        QCoreApplication.quit()


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--session", type=Path, required=True)
    parser.add_argument("--timeout", type=int, default=600)
    parser.add_argument("command", choices=("status", "catalog", "run", "replay", "cancel", "report", "launch", "shutdown", "close", "approve-reviewed-code", "thread-snapshot", "verification-log"))
    parser.add_argument("--after-sequence", type=int, default=0)
    for flag in ("task-id", "action-id", "step-id", "source-digest", "source-contract-digest"):
        parser.add_argument("--" + flag)
    parser.add_argument("--report-file", type=Path)
    parser.add_argument("--no-wait", action="store_true")
    add_plan_arguments(parser)
    args = parser.parse_args(argv)
    app = QCoreApplication.instance() or QCoreApplication([])
    try:
        command = AgentCommand(args)
        command.start()
    except (ValueError, KeyError, OSError) as error:
        print(str(error), file=sys.stderr)
        return 2
    app.exec()
    return command.exit_code
