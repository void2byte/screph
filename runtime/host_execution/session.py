"""One host-side source and its matching executor. No access to local desktops or devices."""

from __future__ import annotations

from contextlib import contextmanager
from dataclasses import replace
from threading import Event, Lock, Thread

from runtime.host_capture.protocol import CaptureError, number
from runtime.program.commands import ProcessExitProof

from .liveness import PAUSE_REASONS, StopReport
from .protocol import Grant, Refused, claim, intent, invoke, require, unpack_receipt


@contextmanager
def supervising(link, stopped):
    """Stop the device even during a blocking recognition, capture or dispatch."""
    finished = Event()

    def watch():
        while True:
            # A checkpoint may unwind the application before the next timer tick.
            # Observe STOP on the final wake too, before lease.close() can publish "finished".
            closing = finished.wait(.05)
            if stopped():
                link.request_stop("operator")
                return
            if closing:
                return

    if stopped():
        link.request_stop("operator")
        raise Refused("execution.stopped")
    thread = Thread(target=watch, daemon=True, name="execution-stop")
    thread.start()
    try:
        yield
    finally:
        finished.set()
        thread.join(1)


@contextmanager
def opening_lane(name):
    """ZenohChannel uses CaptureError for every lane. Classify by the actual endpoint."""
    try:
        yield
    except (CaptureError, OSError) as exc:
        if name == "frames":
            if isinstance(exc, CaptureError):
                raise
            raise CaptureError("capture.unavailable") from exc
        raise Refused(f"execution.{name}_unavailable") from exc


class ExecutionLease:
    """Serial commands. A separate path carries pulses, revocation and read-only status."""

    def __init__(self, commands, control, *, run_id, release, binding, grant_type=Grant):
        self._commands, self._control = commands, control
        self._guard = Lock()
        self._stop = Event()
        self._stopping = Lock()
        self._cause = None
        self.link_failure = None
        self.pause_reason = None
        self.stop_report = None
        self.revoked = False
        self._state = 0
        self._last_completed = None
        with opening_lane("commands"):
            row = invoke(commands, "open", run=run_id, release=release, binding=binding.digest, timeout=30)
        self.input_warning_ms = row.pop("input_warning_ms", None)
        require(self.input_warning_ms is None or (row.get("operations") and not row.get("conditions")
                and number(self.input_warning_ms, 0, 60_000)), "execution.invalid_grant")
        for field in ("operations", "conditions"):
            require(isinstance(row.get(field), list), "execution.invalid_grant")
            row[field] = tuple(row[field])
        self.grant = g = grant_type(**row)
        require((g.run, g.release, g.binding) == (run_id, release, binding.digest), "execution.binding")
        self._pulse(1)
        self._thread = Thread(target=self._maintain, name="execution-heartbeat", daemon=True)
        self._thread.start()

    def _call(self, channel, op, **fields):
        try:
            return invoke(channel, op, grant=self.grant.identity, **fields)
        except CaptureError as exc:
            # The channel has closed. Keep status/revocation on the independent control lane.
            code = "execution.control_unavailable" if channel is self._control else "execution.commands_unavailable"
            self.request_stop(cause="control_lost", failure=code)
            raise Refused(code) from exc

    def command(self, operation_name, **fields):
        """One exchange on the serial lane. Status and STOP remain on the control lane."""
        return self._call(self._commands, operation_name, **fields)

    def submit_intent(self, data, *, timeout):
        row = self.command("submit", intent=data, timeout=timeout)
        return self._receipt(row, data["id"])

    def _pulse(self, serial):
        with self._guard:
            self._observe_control(self._call(self._control, "pulse", serial=serial, timeout=3))

    def _observe_control(self, state):
        require(state == "active" or state in PAUSE_REASONS, "execution.invalid_control")
        self.pause_reason = None if state == "active" else state

    def _maintain(self):
        serial = 1
        try:
            while not self._stop.wait(min(1., self.grant.heartbeat_ns / 4e9)):
                serial += 1
                self._pulse(serial)
        except Exception as exc:
            code = exc.code if isinstance(exc, Refused) else "execution.control_unavailable"
            self.request_stop(cause="control_lost", failure=code)
        try:
            with self._guard:
                self.revoked = self._call(self._control, "stop", cause=self._cause, timeout=3) == "revoked"
        except Exception:
            self.revoked = False  # The independent node deadline still applies.

    def request_stop(self, *, cause="requested", failure=None):
        with self._stopping:
            if not self._stop.is_set():
                self._cause = cause
                self.link_failure = failure
                self._stop.set()

    def wait_stopped(self, timeout):
        return self._stop.wait(timeout)

    def describe(self):
        return self.grant.target

    def clock_ns(self):
        with self._guard:
            now = self._call(self._control, "clock", timeout=3)
        require(number(now), "execution.clock")
        return now

    def _receipt(self, row, command_id):
        receipt = unpack_receipt(row, command_id, self.describe())
        if receipt.status == "completed":
            version = receipt.evidence.state_version
            if self.grant.release.startswith("resource.1."):
                # Missing a reply is not a gap in an application transaction. The ID
                # and physical result are checked by unpack_receipt independently.
                require(version >= 1, "execution.state_changed")
            else:
                require(1 <= version <= self._state + 1 and
                        (version != self._state or self._last_completed == command_id), "execution.state_changed")
            if version > self._state:
                self._state = version
                self._last_completed = command_id
        return receipt

    def status(self, command_id):
        with self._guard:
            row = self._call(self._control, "status", id=command_id, timeout=3)
        return self._receipt(row, command_id)

    def close(self):
        self.request_stop(cause="finished")
        self._thread.join(7)
        require(not self._thread.is_alive(), "execution.stop_pending")
        complete = self.revoked
        try:
            complete = self.command("end", timeout=4) == "ended" and complete
        except Exception:
            complete = False
        try:
            row = self._call(self._control, "end", timeout=10)
            require(isinstance(row, dict) and set(row) == {"ended", "stop"} and row["ended"] is True)
            report = StopReport.read(row["stop"], self.grant.identity)
            require(report.deadline_ns - report.last_contact_ns == self.grant.heartbeat_ns,
                    "execution.invalid_stop_report")
            self.stop_report = report
            complete = complete and report.cancellation == "returned"
        except Exception:
            complete = False
        require(complete, "execution.shutdown_unconfirmed")


class NodeExecutor(ExecutionLease):
    """Add frame-bound operations to a revocable execution lease."""

    def __init__(self, commands, control, *, run_id, release, binding):
        super().__init__(commands, control, run_id=run_id, release=release, binding=binding)
        self._current = None
        self.exit_condition = None

    def _remember(self, packet):
        self._current = None
        if hasattr(packet, "frame_ref"):
            self._current = packet.frame_ref, claim(packet.frame_ref, packet.pixel_checksum, self._state)

    def _frame(self, ref):
        require(self._current and self._current[0] == ref, "execution.frame_changed")
        return self._current[1]

    def resume(self):
        require(not self._stop.is_set(), "execution.stopped")
        self._observe_control(self.command("window.resume", timeout=5))

    def recheck_milestone(self, frame, boundary):
        """Acknowledge this fresh observation before allowing a new decision on a later frame."""
        require(not self._stop.is_set(), "execution.stopped")
        require(self.command("milestone.recheck", frame=self._frame(frame), boundary=boundary, timeout=3) is True,
                "resume.recheck_denied")
        self._current = None

    def attest_window(self, frame, instance_id):
        """Check the exact last frame and process beside the still-live window."""
        require(not self._stop.is_set() and not self.grant.operations, "session.attestation_denied")
        current = self._frame(frame)
        proof = self.command("window.attest", frame=current, timeout=4)
        require(not self._stop.is_set() and isinstance(proof, dict)
                and proof == dict(grant=self.grant.identity, instance_id=instance_id, frame=current,
                                  checked_at_ns=proof.get("checked_at_ns"), valid_for_ns=proof.get("valid_for_ns"))
                and number(proof.get("checked_at_ns"), current["timestamp"])
                and number(proof.get("valid_for_ns"), 1),
                "session.invalid_attestation")
        return proof

    def condition(self, operation, frame) -> bool:
        """A single boolean observed by the owner for this exact frame. Never touches the STOP lane."""
        require(operation in self.grant.conditions, "execution.condition_denied")
        require(not self._stop.is_set(), "execution.stopped")
        value = self.command("condition", operation=operation, frame=self._frame(frame), timeout=3)
        require(not self._stop.is_set(), "execution.stopped")
        require(type(value) is bool, "execution.invalid_condition")
        return value

    def submit(self, command):
        require(not self._stop.is_set() and command.target == self.describe(), "execution.binding")
        data = intent(command, self._frame(command.frame))
        return self.submit_intent(data, timeout=45)

    def confirm_exit(self, command, condition, boundary_ns, timeout):
        require(command.target == self.describe() and self.exit_condition == condition
                and not self._stop.is_set(), "execution.binding")
        wait_ms = min(int(timeout * 1000), 30_000)
        require(wait_ms > 0, "execution.timeout")
        raw = self.command("confirm.exit", id=command.command_id, request_id=condition.request_id,
                           timeout_ms=wait_ms, timeout=wait_ms / 1000 + 1)
        proof = ProcessExitProof(**raw)
        require(not self._stop.is_set() and proof.grant == self.grant.identity
                and (proof.command_id, proof.instance_id, proof.request_id, proof.boundary_ns)
                == (command.command_id, condition.instance_id, condition.request_id, boundary_ns),
                "session.exit_unverified")
        return proof

    def confirm(self, command, frame):
        require(command.target == self.describe(), "execution.binding")
        require(not self._stop.is_set(), "execution.stopped")
        # A device may have to inspect its state during settlement. Keep STOP independent.
        return self.command("confirm", id=command.command_id, frame=self._frame(frame), timeout=3) is True


class ExecutionSession:
    """The owner may issue a new paired capability. Capture-only grants remain immutable."""

    def __init__(self, frames, commands, control, *, run_id, release):
        self.frames, self._commands, self._control = frames, commands, control
        self.binding, self.session_id = frames.binding, frames.session_id
        self.run_id = run_id
        self.cleanup_complete = False
        self._closed = False
        try:
            self.executor = NodeExecutor(commands, control, run_id=run_id, binding=self.binding, release=release)
        except BaseException:
            self._release()
            raise
        grant = self.executor.grant
        if not grant.operations:
            self.spec = frames.spec
            return
        self.spec = replace(frames.spec, details=dict(capture=frames.spec.details["capture"],
                                                     execution_generation=grant.generation,
                                                     grant=grant.identity, release=release))

    def read_next(self, timeout=None):
        self.executor._remember(None)
        packet = self.frames.read_next(timeout)
        self.executor._remember(packet)
        return packet

    def request_stop(self, reason):
        # Record the pair's intent before control can elicit a "capture.stopped" reply.
        # Aborting the frame transport would discard the close acknowledgement.
        self.frames.finish_reads()
        self.executor.request_stop()

    def _release(self):
        complete = True
        for channel in (self._commands, self._control):
            try:
                channel.close()
            except Exception:
                complete = False
        try:
            self.frames.close("execution finished")
        except Exception:
            complete = False
        return complete and self.frames.cleanup_complete

    def close(self, reason="owner finished"):
        if self._closed:
            return
        self._closed = True
        self.frames.finish_reads()
        try:
            self.executor.close()
        finally:
            released = self._release()
        require(released, "execution.shutdown_unconfirmed")
        self.cleanup_complete = True

    def __enter__(self):
        return self

    def __exit__(self, error, *_):
        try:
            self.close()
        except Refused:
            if error is None:
                raise
