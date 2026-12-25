"""Local permission to qualify a started, externally replaced or retained application window."""

from __future__ import annotations

from dataclasses import asdict, dataclass
import re

from runtime.host_capture.protocol import number, token

from .protocol import Refused, digest, hex_string, require
from .window_plan import CLICK, FOCUS, LauncherBinding, TriggerRefusal, WindowOperation, WindowPlan, _valid_predecessor


@dataclass(frozen=True, slots=True)
class StartedProcess:
    node: str
    slot: str
    client_id: str
    process_run: str
    grant: str
    command_id: str
    instance_id: str
    previous_instance_id: str | None

    def __post_init__(self):
        require(token(self.node) and token(self.slot)
                and all(hex_string(v, 32) for v in (self.client_id, self.process_run, self.command_id))
                and hex_string(self.grant) and hex_string(self.instance_id)
                and (self.previous_instance_id is None or (
                    hex_string(self.previous_instance_id) and self.instance_id != self.previous_instance_id)),
                "session.invalid_start")

    def reference(self):
        return dict(process_run=self.process_run)


@dataclass(frozen=True, slots=True)
class PreparationProof:
    """Public, ordered references to one closed grant. No selectors or captured content."""

    run_id: str
    release: str
    purpose: str
    command_id: str | None
    frame_id: str | None

    def __post_init__(self):
        require(hex_string(self.run_id, 32) and isinstance(self.release, str)
                and re.fullmatch(r"prepare\.1\.[0-9a-f]{64}", self.release)
                and self.purpose in ("observe", "focus", "click")
                and ((self.command_id is None and self.frame_id is None)
                     or (hex_string(self.command_id, 32) and token(self.frame_id) and self.purpose != "observe")),
                "session.invalid_preparation")


@dataclass(frozen=True, slots=True)
class ExternalSuccessor(LauncherBinding):
    """Public references only. The client owns the exit proof and the launcher's observation."""

    instance_id: str
    successor_ref: str
    focus_run: str | None
    trigger_run: str | None
    preparations: tuple[PreparationProof, ...]
    trigger_refusals: tuple[TriggerRefusal, ...] = ()

    def __post_init__(self):
        LauncherBinding.__post_init__(self)
        object.__setattr__(self, "trigger_refusals", TriggerRefusal.read_chain(self.trigger_refusals))
        require(not self.trigger_refusals or self.trigger_run, "session.invalid_rejection")
        require(self.instance_id != self.previous_instance_id and hex_string(self.instance_id)
                and hex_string(self.successor_ref) and all(hex_string(run, 32) for run in self.launcher_runs)
                and len(set(self.launcher_runs)) == len(self.launcher_runs), "session.invalid_successor")
        require(isinstance(self.preparations, tuple)
                and all(type(step) is PreparationProof for step in self.preparations),
                "session.invalid_preparation")
        runs = (*self.rejected_runs, *self.launcher_runs, self.previous_run, self.stop_run, *self.preparation_runs,
                *((self.exit_run,) if self.exit_run else ()))
        require(len(set(runs)) == len(runs)
                and len({step.release for step in self.preparations}) == len(self.preparations),
                "session.invalid_preparation")

    @property
    def launcher_runs(self):
        return tuple(v for v in (self.focus_run, *(r.run_id for r in self.trigger_refusals), self.trigger_run)
                     if v is not None)

    @property
    def preparation_runs(self):
        return tuple(step.run_id for step in self.preparations)

    def reference(self):
        return dict(stop_run=self.stop_run, successor_ref=self.successor_ref, preparation_runs=self.preparation_runs)

    @classmethod
    def read(cls, row):
        try:
            require(isinstance(row, dict) and isinstance(row.get("preparations"), (list, tuple)),
                    "session.invalid_successor")
            return cls(**dict(row, preparations=tuple(PreparationProof(**v) for v in row["preparations"])))
        except (TypeError, ValueError):
            raise Refused("session.invalid_successor") from None


@dataclass(frozen=True, slots=True, kw_only=True)
class PreparationWindow(WindowPlan):
    """One bounded inspection, focus or named click on the witnessed child before qualification."""

    successor: ExternalSuccessor
    stamp: str
    expires_at: int

    def __post_init__(self):
        WindowPlan.__post_init__(self)
        require(type(self.successor) is ExternalSuccessor and self.verification is None
                and (self.node, self.slot) == (self.successor.node, self.successor.slot)
                and self.instance_id == self.successor.instance_id and hex_string(self.stamp)
                and number(self.expires_at, 1)
                and len(self.capabilities) <= 1
                and all(type(op) is WindowOperation and op.action in (FOCUS, CLICK)
                        and op.max_uses == 1 and op.order is None for op in self.capabilities),
                "session.invalid_preparation")

    @property
    def purpose(self):
        if not self.operations:
            return "observe"
        return "focus" if self.conditions else "click"

    @property
    def release(self):
        return "prepare.1." + digest(asdict(self))


@dataclass(frozen=True, slots=True)
class RetainedWindow:
    """A closed, reconciled first grant on the original instance. It cannot certify a new process."""

    node: str
    slot: str
    client_id: str
    window_run: str
    release: str
    grant: str
    instance_id: str
    resolution_ref: str

    def __post_init__(self):
        require(token(self.node) and token(self.slot) and _valid_predecessor(self.client_id, self.window_run, self.release)
                and self.release.startswith(("window.4.", "observe.4."))
                and all(hex_string(v) for v in (self.grant, self.instance_id, self.resolution_ref)),
                "session.invalid_predecessor")

    def reference(self):
        return dict(current_run=self.window_run)


SessionOrigin = StartedProcess | ExternalSuccessor | RetainedWindow


def _origin(row):
    if "stop_run" in row:
        return ExternalSuccessor.read(row)
    return RetainedWindow(**row) if "window_run" in row else StartedProcess(**row)


@dataclass(frozen=True, slots=True)
class SessionRequest:
    start: SessionOrigin
    title_prefix: str
    width: int
    height: int
    revision: str

    def __post_init__(self):
        require(isinstance(self.start, SessionOrigin) and hex_string(self.revision)
                and isinstance(self.title_prefix, str) and 0 < len(self.title_prefix.strip()) <= 120
                and number(self.width, 1, 32768) and number(self.height, 1, 32768), "session.invalid_request")

    @classmethod
    def read(cls, row):
        try:
            return cls(**dict(row, start=_origin(row["start"])))
        except (KeyError, TypeError, ValueError):
            raise Refused("session.invalid_request") from None


@dataclass(frozen=True, slots=True, kw_only=True)
class SessionWindow(WindowPlan):
    """One bounded read lease. Both the selected surface and the process proof are immutable."""

    start: SessionOrigin
    stamp: str
    expires_at: int
    max_frames: int

    def __post_init__(self):
        WindowPlan.__post_init__(self)
        require(not self.capabilities and self.verification is None and self.backend is None
                and isinstance(self.start, SessionOrigin) and (self.node, self.slot) == (self.start.node, self.start.slot)
                and self.instance_id == self.start.instance_id and hex_string(self.stamp)
                and number(self.expires_at, 1) and number(self.max_frames, 1, 120), "session.invalid_window")

    @property
    def release(self):
        return "session.2." + digest(asdict(self))

    @property
    def request(self):
        return SessionRequest(self.start, self.title_prefix, self.width, self.height, self.revision)

    @classmethod
    def from_document(cls, document):
        try:
            require(isinstance(document, dict) and document.get("capabilities") == []
                    and "verification" in document, "session.invalid_window")
            return cls(**dict(document, capabilities=(), start=_origin(document["start"])))
        except (KeyError, TypeError, ValueError):
            raise Refused("session.invalid_window") from None
