"""A local decision over one owned frame. No GUI, model, device or transport discovery."""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import asdict, dataclass, field
import json
import math
from threading import Lock
from time import monotonic_ns, perf_counter_ns
from typing import Protocol
from uuid import uuid4

from runtime.inspection import FrameReference
from runtime.portable_values import freeze_portable_mapping, valid_code
from runtime.sources import SourceFrame, SourceGap, SourceReadError, SourceSession

from .commands import Command, Decision, DispatchEvidence, ProcessExitCondition, ProcessExitProof, Receipt, Target
from .control import ProgramControl
from .history import RunHistory
from .notices import Notice


_CLOCK_FIELDS = ("node", "clock", "timestamp_origin")


class ObservationRefused(RuntimeError):
    """The reader cannot establish a fact. Carry a public reason, never its raw exception."""

    def __init__(self, code: str):
        self.code = code if valid_code(code) else "recognition_error"
        super().__init__(self.code)


@dataclass(frozen=True, slots=True)
class Observation:
    frame: FrameReference
    values: Mapping
    request: Mapping = field(default_factory=dict)

    def __post_init__(self):
        object.__setattr__(self, "values", freeze_portable_mapping(self.values, "observation"))
        object.__setattr__(self, "request", freeze_portable_mapping(self.request, "request"))


class Executor(Protocol):
    """Local owner. Revalidate target, permission, deadline and payload at the effect boundary."""

    def describe(self) -> Target: ...
    def submit(self, command: Command) -> Receipt: ...
    def status(self, command_id: str) -> Receipt: ...


class SourceExecutor(Executor, Protocol):
    """Source and resource share one clock and one authority at the node."""

    def clock_ns(self) -> int: ...
    def confirm(self, command: Command, frame: FrameReference) -> bool: ...


@dataclass(frozen=True, slots=True)
class StepResult:
    run_id: str
    step_id: str
    status: str
    reason: str
    session_id: str
    frame: FrameReference | None = None
    command_id: str = ""
    evidence: DispatchEvidence | None = None
    operation: str = ""
    process_exit: ProcessExitProof | None = None

    @classmethod
    def for_command(cls, command: Command, status, reason, frame, *, evidence=None):
        """Keep the original typed operation on receipt, reconciliation and readback."""
        return cls(command.run_id, command.step_id, status, reason, command.frame.session_id,
                   frame, command.command_id, evidence, command.decision.operation)

    def incident(self) -> Notice:
        """Only correlation IDs cross the observation boundary. No pixels, arguments or exception text."""
        if self.status not in {"blocked", "unknown", "rejected", "unconfirmed"}:
            raise ValueError("program.not_an_incident")
        data = {"run_id": self.run_id, "step_id": self.step_id, "status": self.status,
                "code": self.reason if self.status in {"blocked", "unconfirmed"} else f"command_{self.status}",
                "session_id": self.session_id, "source_id": self.frame.source_id if self.frame else "",
                "command_id": self.command_id, "frame_id": self.frame.frame_id if self.frame else ""}
        return Notice(f"{self.run_id}/{self.step_id}/{self.status}", f"Runtime · {self.status}",
                      json.dumps(data, ensure_ascii=False), "request")


@dataclass(frozen=True, slots=True)
class _Confirmation:
    command: Command
    after_ns: int
    check: Callable[[Observation], bool] | ProcessExitCondition


def _validate_timeout(timeout):
    if type(timeout) not in (int, float) or not math.isfinite(timeout) or timeout < 0:
        raise ValueError("program.invalid_timeout")


class ProgramSession:
    """One reader of an already opened source; the host retains lifecycle and cancellation."""

    def __init__(self, *, run_id: str, session_id: str, source: SourceSession,
                 recognize: Callable[[SourceFrame], Observation], executor: Executor | None = None,
                 clock_ns: Callable[[], int] = monotonic_ns,
                 history: RunHistory | None = None, context: Mapping | None = None,
                 control: ProgramControl | None = None):
        if not all(isinstance(s, str) and s.strip() and len(s) <= 256 for s in (run_id, session_id)):
            raise ValueError("program.missing_identity")
        if not callable(recognize) or not callable(source.read_next):
            raise TypeError("program.invalid_binding")
        self._run, self._session = run_id, session_id
        if history is not None and history.run_id != run_id:
            raise ValueError("history.run_changed")
        self._history = history
        if control is not None and control.run_id != run_id:
            raise ValueError("program.control_run_changed")
        self._control = control
        self._context = freeze_portable_mapping({} if context is None else context, "context")
        self._source, self._spec = source, source.spec
        if executor is not None and self._spec.details.get("observation_only"):
            raise ValueError("program.observation_only")
        self._recognize, self._executor = recognize, executor
        self._target = executor.describe() if executor is not None else None
        if executor is not None and not isinstance(self._target, Target):
            raise ValueError("program.invalid_target")
        self._paired: SourceExecutor | None = None
        generation = self._spec.details.get("execution_generation")
        if generation is not None:
            if (self._target is None or self._target.generation != generation
                    or source.executor is not executor or source.run_id != run_id
                    or source.session_id != session_id):
                raise ValueError("program.execution_binding")
            self._paired = executor
        self._clock = self._paired.clock_ns if self._paired else clock_ns
        self._lock = Lock()
        self._sequence = -1
        self._last_frame: FrameReference | None = None
        self._capture = self._spec.details.get("capture")
        if "capture" in self._spec.details and (
                not isinstance(self._capture, Mapping)
                or not all(isinstance(self._capture.get(k), str) and self._capture[k] for k in _CLOCK_FIELDS)):
            raise ValueError("program.invalid_capture_clock")
        self._timed = self._paired is not None or self._capture is not None
        self._pending: Command | None = None
        self._check: Callable[[Observation], bool] | ProcessExitCondition | None = None
        self._confirmation: _Confirmation | None = None
        self._cursor = 0
        if control is not None:
            control._bind()
        if history is not None:
            history.claim_session(session_id)

    def describe(self) -> dict:
        """Read the actual binding without acquiring pixels, sending a command or contacting an agent."""
        pending = self._pending
        proof = self._confirmation
        return {"run_id": self._run, "session_id": self._session,
                "source_id": self._spec.source_id, "source_revision": self._spec.source_revision,
                "coordinate_space_revision": self._spec.coordinate_space.revision,
                "target_id": self._target.instance_id if self._target else None,
                "target_generation": self._target.generation if self._target else None,
                "operations": list(self._target.operations) if self._target else [],
                "pending_command_id": pending.command_id if pending else None,
                "verification_command_id": proof.command.command_id if proof else None}

    def step(self, decide: Callable[[Observation], Decision], *, timeout: float,
             confirm: Callable[[Observation], bool] | ProcessExitCondition | None = None,
             after: FrameReference | None = None) -> StepResult:
        """Use a prior frame from this reader as a lower bound, never a caller's clock.

        An outstanding receipt uses verify() and its own completion boundary.
        """
        _validate_timeout(timeout)
        if type(confirm) is ProcessExitCondition:
            if self._paired is None or getattr(self._paired, "exit_condition", None) != confirm:
                raise ValueError("program.invalid_exit_condition")
        elif confirm is not None and not callable(confirm):
            raise TypeError("program.invalid_confirmation")
        elif self._paired is not None and getattr(self._paired, "exit_condition", None) is not None:
            raise ValueError("program.exit_condition_required")
        if not self._lock.acquire(blocking=False):
            raise RuntimeError("program.busy")
        try:
            if self._pending is not None:
                raise RuntimeError("program.reconcile_required")
            if self._confirmation is not None:
                raise RuntimeError("program.verification_required")
            if self._paired is not None and confirm is None:
                raise ValueError("program.confirmation_required")
            if after is not None and (not isinstance(after, FrameReference)
                                      or after != self._last_frame or after.captured_at_ns is None):
                raise ValueError("program.invalid_frame_boundary")
            result = self._step(decide, timeout, confirm, after)
            return self._record("receipt" if result.command_id else "decision", result)
        finally:
            self._lock.release()

    def _record(self, phase, result):
        if self._history is not None:
            self._cursor = self._history.append(
                result.step_id, self._session, phase, status=result.status, reason=result.reason,
                command_id=result.command_id, frame_id=result.frame.frame_id if result.frame else None,
                completed_at_ns=self._confirmation.after_ns if self._confirmation else None,
                confirmation_required=self._confirmation is not None,
                **({"process_exit": asdict(result.process_exit)} if result.process_exit else {}),
                **({"execution": asdict(result.evidence)} if result.evidence else {}))
        if self._control is not None:
            self._control.report(phase, result, self._cursor,
                                 pending=self._pending.command_id if self._pending else None,
                                 verification=self._confirmation.command.command_id if self._confirmation else None)
        return result

    def _observe(self, timeout, step_id, proof=None, *, after=None) -> Observation | StepResult:
        ref = None
        previous = self._last_frame if self._timed or proof else after

        def block(reason):
            if proof is not None:
                return StepResult.for_command(proof.command, "blocked", reason, ref)
            return StepResult(self._run, step_id, "blocked", reason, self._session, ref)

        try:
            packet = self._source.read_next(timeout)
        except SourceReadError as error:
            return block(error.code)
        except Exception:
            return block("source_error")
        if packet is None:
            return block("no_frame")
        if isinstance(packet, SourceGap):
            if packet.session_id != self._session or packet.source_id != self._spec.source_id:
                return block("source_changed")
            self._sequence = max(self._sequence, packet.sequence)
            return block("source_gap")
        if not isinstance(packet, SourceFrame):
            return block("invalid_frame")
        candidate = packet.frame_ref
        space = self._spec.coordinate_space
        if (self._source.spec != self._spec or candidate.source_id != self._spec.source_id
                or candidate.session_id != self._session or candidate.coordinate_space_revision != space.revision
                or (packet.width, packet.height) != (space.width, space.height)):
            return block("source_changed")
        ref = candidate
        if ref.sequence <= self._sequence:
            return block("frame_repeated")
        self._sequence = ref.sequence
        if ref.gap_count:
            return block("source_gap")
        expected = self._capture if self._capture is not None else previous.metadata if previous else None
        if expected is not None and any(ref.metadata.get(k) != expected.get(k) for k in _CLOCK_FIELDS):
            return block("frame_clock_changed")
        if proof is not None:
            if ref.frame_id == proof.command.frame.frame_id:
                return block("frame_repeated")
            if ref.captured_at_ns is None or ref.captured_at_ns <= proof.after_ns:
                return block("frame_before_completion")
        if self._target is not None and ref.captured_at_ns is not None and ref.captured_at_ns > self._clock():
            return block("frame_clock_changed")
        if self._timed and ref.captured_at_ns is None:
            return block("frame_time_missing")
        if previous is not None:
            if ref.frame_id == previous.frame_id:
                return block("frame_repeated")
            if (ref.captured_at_ns is None or previous.captured_at_ns is None
                    or ref.captured_at_ns <= previous.captured_at_ns):
                return block("frame_not_later")
        self._last_frame = ref
        started = perf_counter_ns()
        try:
            observation = self._recognize(packet)
        except ObservationRefused as refusal:
            observation, error = None, refusal.code
        except Exception:
            observation, error = None, "recognition_error"
        else:
            error = "observation_mismatch"
        valid = isinstance(observation, Observation) and observation.frame == ref
        if self._history is not None:
            self._cursor = self._history.observe(
                step_id, packet, observation if valid else None, command_id=proof.command.command_id if proof else "",
                elapsed_ns=perf_counter_ns() - started, after=previous,
                completed_at_ns=proof.after_ns if proof else None)
        if not valid:
            return block(error)
        return observation

    def _binding_issue(self, ref):
        if self._source.spec != self._spec:
            return "source_changed"
        try:
            if self._executor.describe() != self._target:
                return "target_changed"
        except Exception:
            return "target_unavailable"
        if ref.captured_at_ns is None:
            return "frame_time_missing"
        return None

    def _step(self, decide, timeout, confirm, after):
        step_id = uuid4().hex
        if self._history is not None:
            self._cursor = self._history.append(step_id, self._session, "begin", binding=self.describe(),
                                                context=self._context, confirm=confirm is not None)
        if self._control is not None and not self._control.admit(step_id, "capture", cursor=self._cursor):
            return StepResult(self._run, step_id, "blocked", "operator_stopped", self._session)
        observation = self._observe(timeout, step_id, after=after)
        if isinstance(observation, StepResult):
            return observation
        ref = observation.frame

        def block(reason):
            return StepResult(self._run, step_id, "blocked", reason, self._session, ref)

        if self._control is not None and not self._control.admit(step_id, "decision", cursor=self._cursor):
            return block("operator_stopped")
        try:
            decision = decide(observation)
        except Exception:
            return block("decision_error")
        if not isinstance(decision, Decision):
            return block("invalid_decision")
        if not decision.operation:
            return StepResult(self._run, step_id, "skipped", decision.reason, self._session, ref)
        if self._target is None or decision.operation not in self._target.operations:
            return block("operation_unavailable")
        if issue := self._binding_issue(ref):
            return block(issue)
        command = Command(self._run, step_id, uuid4().hex, self._target, ref, decision)
        if self._history is not None:
            self._cursor = self._history.append(
                step_id, self._session, "intent", command_id=command.command_id,
                frame_id=ref.frame_id,
                operation=decision.operation, reason=decision.reason, arguments=self._history.select(decision.arguments))
        if self._control is not None and not self._control.admit(
                step_id, "dispatch", cursor=self._cursor, command_id=command.command_id):
            return block("operator_stopped")
        if self._history is not None or self._control is not None:
            # Verify the binding again after a commit or pause.
            if issue := self._binding_issue(ref):
                return block(issue)
        self._pending = command
        self._check = confirm
        return self._receipt(submit=True)

    def verify(self, *, timeout: float) -> StepResult:
        """Check a newer frame or the assigned owner's terminal observation after dispatch."""
        _validate_timeout(timeout)
        if not self._lock.acquire(blocking=False):
            raise RuntimeError("program.busy")
        try:
            proof = self._confirmation
            if proof is None:
                raise RuntimeError("program.no_verification_pending")
            command = proof.command
            if isinstance(proof.check, ProcessExitCondition):
                return self._verify_exit(proof, timeout)
            observation = self._observe(timeout, command.step_id, proof)
            if isinstance(observation, StepResult):
                return self._record("verification", observation)
            ref = observation.frame
            try:
                match = proof.check(observation)
            except Exception:
                match = None
            issue = self._binding_issue(ref)
            if issue or type(match) is not bool:
                status, reason = "blocked", issue or "confirmation_error"
            elif match:
                if self._paired is not None:
                    try:
                        settled = self._paired.confirm(command, ref)
                    except Exception:
                        settled = False
                    if settled is not True:
                        return self._record("verification", StepResult.for_command(
                            command, "blocked", "settlement_unconfirmed", ref))
                self._confirmation = None
                status, reason = "confirmed", "effect_observed"
            else:
                status, reason = "unconfirmed", "effect_not_observed"
            return self._record("verification", StepResult.for_command(command, status, reason, ref))
        finally:
            self._lock.release()

    def _verify_exit(self, proof, timeout):
        command, condition = proof.command, proof.check
        if self._control is not None and not self._control.admit(
                command.step_id, "capture", cursor=self._cursor, command_id=command.command_id):
            return self._record("verification", StepResult.for_command(command, "blocked", "operator_stopped", None))
        try:
            result = self._paired.confirm_exit(command, condition, proof.after_ns, timeout)
        except Exception:
            result = None
        if not (isinstance(result, ProcessExitProof)
                and (result.command_id, result.request_id, result.instance_id, result.boundary_ns)
                == (command.command_id, condition.request_id, condition.instance_id, proof.after_ns)):
            return self._record("verification", StepResult.for_command(
                command, "unconfirmed", "process_exit_unconfirmed", None))
        self._confirmation = None
        return self._record("verification", StepResult(
            command.run_id, command.step_id, "confirmed", "process_exited", self._session,
            command_id=command.command_id, operation=command.decision.operation, process_exit=result))

    def reconcile(self) -> StepResult:
        """Ask the same owner for the outstanding receipt. Never submit the command again."""
        if not self._lock.acquire(blocking=False):
            raise RuntimeError("program.busy")
        try:
            if self._pending is None:
                raise RuntimeError("program.no_pending_command")
            return self._record("reconcile", self._receipt(submit=False))
        finally:
            self._lock.release()

    def _receipt(self, *, submit):
        command = self._pending
        status = "unknown"
        evidence = None
        try:
            answer = (self._executor.submit(command) if submit
                      else self._executor.status(command.command_id))
            if (isinstance(answer, Receipt) and answer.command_id == command.command_id
                    and answer.target == command.target
                    and (answer.evidence is None or isinstance(answer.evidence, DispatchEvidence))
                    and answer.status in ("rejected", "accepted", "completed", "unknown")):
                status = answer.status
                evidence = answer.evidence
        except Exception:
            # A lost reply does not prove that the effect failed.
            status = "unknown"
        # Only a matching receipt can explain an unknown outcome. The intent's
        # reason (e.g. "ready") says nothing about delivery or an attempted review.
        unknown_reason = (evidence.code if status == "unknown" and evidence and valid_code(evidence.code)
                          else "execution.uncertain")
        if self._paired is not None and status in ("rejected", "completed"):
            if (not isinstance(evidence, DispatchEvidence) or evidence.release == "unknown"
                    or (status == "completed" and (type(evidence.boundary_ns) is not int
                                                  or evidence.boundary_ns <= command.frame.captured_at_ns))):
                status = "unknown"
        if status in ("rejected", "completed"):
            if status == "completed" and self._check is not None:
                boundary = evidence.boundary_ns if self._paired is not None else self._clock()
                self._confirmation = _Confirmation(command, boundary, self._check)
            self._pending = None
            self._check = None
        reason = command.decision.reason
        if status == "unknown":
            reason = unknown_reason
        elif status == "rejected" and evidence:
            reason = evidence.code
        return StepResult.for_command(command, status, reason, command.frame, evidence=evidence)
