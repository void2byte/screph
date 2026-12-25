"""Pilot run records and completion checks. Resource session control lives in session.py."""

from dataclasses import asdict, replace
import json
from pathlib import Path
from time import monotonic
from uuid import uuid4

from runtime.host_capture.protocol import token
from runtime.portable_values import valid_code
from runtime.program.notices import Notice, report
from utils.file_publication import write_json_atomic

from .protocol import Refused, require


def write_document(path, document):
    """Publish a complete file even while another process is reading progress."""
    write_json_atomic(path, document, overwrite=True)


class RunRecord:
    """One run directory, atomic status, receipt and shared STOP ancestry."""

    _finished = "execution.run_finished"

    def __init__(self, root, placement, *, scenario, scope):
        self.placement = placement
        self.run_id = uuid4().hex
        self.directory = Path(root) / self.run_id
        self.directory.mkdir()
        self.status = self.directory / "status.json"
        self.stop = self.directory / "STOP"
        self._linked_stops = []
        self.receipt = self.directory / "receipt.json"
        self._opened = False
        self.state = dict(ok=False, terminal=False, scenario=scenario, scope=scope, run_id=self.run_id, status="preparing",
                          placement=placement.describe(), events=[], cleanup_complete=False)
        self._publish()

    def paths(self):
        return dict(run_id=self.run_id, status=str(self.status), stop=str(self.stop))

    def _publish(self, **fields):
        require(not self.state["terminal"], self._finished)
        write_document(self.status, dict(self.state, **fields))
        self.state.update(fields)

    def _link_stop(self, run_id):
        # The caller has already checked the ID against that run's history.
        path = self.directory.parent / run_id / "STOP"
        if path not in self._linked_stops:
            self._linked_stops.append(path)

    def stopped(self):
        return self.stop.exists() or any(path.exists() for path in self._linked_stops)

    def checkpoint(self):
        require(not self.state["terminal"], self._finished)
        if self.stopped():
            raise Refused("execution.stopped")


def activity_event(step):
    """Local status projection of the same step the Runtime history records."""
    return dict(run_id=step.run_id, session_id=step.session_id, step_id=step.step_id,
                command_id=step.command_id, operation=step.operation, status=step.status, reason=step.reason,
                sequence=step.frame.sequence if step.frame else None,
                frame_id=step.frame.frame_id if step.frame else None,
                captured_at_ns=step.frame.captured_at_ns if step.frame else None,
                **({"process_exit": asdict(step.process_exit)} if step.process_exit else {}),
                evidence=asdict(step.evidence) if step.evidence else None)


def report_failure(sink, run_id, *, code, step=None, recovery=None):
    """Queue one bounded incident even if opening failed before the first frame."""
    require(token(run_id) and (step is None or step.run_id == run_id), "execution.wrong_run")
    if step and step.status in {"blocked", "rejected", "unconfirmed", "unknown"}:
        notice = step.incident()
    else:
        fields = dict(run_id=run_id, code=code if valid_code(code) else "execution.failed")
        if step is not None:
            fields.update(step_id=step.step_id, session_id=step.session_id, command_id=step.command_id)
        notice = Notice(f"{run_id}/failure", "Runtime · blocked", json.dumps(fields), "request")
    if recovery is not None:
        fields = dict(json.loads(notice.body), recovery=recovery.summary())
        notice = replace(notice, body=json.dumps(fields))
    return report(sink, notice)


def run_step(program, decide, confirm, record, *, timeout=15, verify_for=8, max_verifications=None):
    """Submit at most once. Only status and fresh observations may be queried afterwards."""
    if max_verifications is not None and (type(max_verifications) is not int or max_verifications < 1):
        raise ValueError("execution.invalid_verification_limit")
    result = program.step(decide, timeout=timeout, confirm=confirm)
    record(result)
    if result.status in ("unknown", "accepted"):
        result = program.reconcile()
        record(result)
    if result.status == "completed":
        end = monotonic() + verify_for
        checks = 0
        while True:
            result = program.verify(timeout=timeout)
            checks += 1
            record(result)
            if (result.status != "unconfirmed" or monotonic() >= end
                    or (max_verifications is not None and checks >= max_verifications)):
                break
    return result
