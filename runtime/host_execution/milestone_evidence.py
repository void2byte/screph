"""Correlate a dynamic program's explicit milestones with every intervening effect."""

from __future__ import annotations

from dataclasses import asdict, dataclass
from itertools import groupby

from runtime.host_capture.protocol import token
from runtime.program.checkpoints import Checkpoint, checkpoint_digest
from runtime.program.history import HistoryView

from .milestone_plan import GrantDebit
from .protocol import digest, hex_string, require


@dataclass(frozen=True, slots=True)
class Milestone:
    unit: str
    run_id: str
    grant: str
    result_ref: str
    effects: tuple[Checkpoint, ...]
    observation: Checkpoint | None

    def __post_init__(self):
        require(token(self.unit) and hex_string(self.run_id, 32) and hex_string(self.grant)
                and hex_string(self.result_ref) and isinstance(self.effects, tuple)
                and all(hex_string(p.command_id, 32) and p.reason == "effect_observed" for p in self.effects)
                and (self.observation is None or (not self.observation.command_id
                     and self.observation.reason == "observed" and self.observation.unit == self.unit)),
                "resume.invalid_milestone")
        require(self.points and all(p.run_id == self.run_id and not p.result_ref and token(p.unit)
                and hex_string(p.step_id, 32) and token(p.frame_id) for p in self.points),
                "resume.invalid_milestone")

    @property
    def points(self):
        return self.effects + ((self.observation,) if self.observation else ())

    @property
    def command_id(self):
        return self.effects[-1].command_id if self.effects else ""

    @property
    def step_id(self):
        return self.points[-1].step_id

    @property
    def frame_id(self):
        return self.points[-1].frame_id

    @classmethod
    def read(cls, row):
        fields = dict(row)
        fields["effects"] = tuple(Checkpoint(**effect) for effect in row["effects"])
        if row["observation"] is not None:
            fields["observation"] = Checkpoint(**row["observation"])
        return cls(**fields)


def effects(points):
    return [effect for point in points for effect in point.effects]


def debits(points, catalogue):
    """One local grant can span several milestones. Preserve order and command identities."""
    return tuple(GrantDebit.from_effects(run, grant, catalogue,
                 [(p.unit, p.step_id, p.command_id, p.frame_id) for p in effects(group)])
                 for (run, grant), group in groupby(points, key=lambda p: (p.run_id, p.grant)))


def _checked(points, units):
    require([p.unit for p in points] == list(units[:len(points)]), "resume.wrong_order")
    steps = [p.step_id for m in points for p in m.points]
    commands = [p.command_id for p in effects(points)]
    require(len(steps) == len(set(steps)) and len(commands) == len(set(commands)), "resume.invalid_milestone")


def _checks(progress, carried):
    checks = [Checkpoint(**row) for row in progress["rechecked"]]
    require(len(checks) == bool(carried) and (not checks or (
        checks[0].reason == "resume.verified" and not checks[0].command_id
        and checks[0].unit == carried[-1].unit and checks[0].result_ref == carried[-1].result_ref)),
        "resume.recheck_required")
    return checks


def seal_milestones(directory, state, *, context, complete=False):
    """A clean interruption can carry a closed prefix only. All other effects block continuation."""
    progress = state["progress"]
    carried = [Milestone.read(row) for row in progress["carried"]]
    local = [Milestone.read(row) for row in progress["completed"]]
    units = progress["units"]
    points = carried + local
    _checked(points, units)
    require(not progress["open_effects"], "resume.uncheckpointed_effect")
    require(local and (len(points) == len(units) if complete else len(points) < len(units)),
            "resume.no_progress")
    require(hex_string(progress["contract"]) and progress["next"] == (None if complete else units[len(points)])
            and all(m.run_id in progress["ancestors"] and m.run_id != state["run_id"] for m in carried)
            and all(m.run_id == state["run_id"] and m.grant == state["grant"] for m in local)
            and (complete or (type(progress["interrupted_ns"]) is int and progress["interrupted_ns"] > 0)),
            "resume.invalid_progress")
    checkpoints = _checks(progress, carried) + [point for m in local for point in m.points]
    history = HistoryView(directory / "history.sqlite3", run_id=state["run_id"])
    proof = checkpoint_digest(history, session_id=state["session_id"], context=context, checkpoints=checkpoints,
                              interruption_step=None if complete else state["events"][-1]["step_id"],
                              reason=None if complete else state["reason"])
    return digest(dict(history=proof, progress=progress))


def checked_attempt(entry, result, state, units, carried):
    """A durable boundary is mandatory even if the device individually confirmed a later command."""
    points = tuple(Milestone.read(row) for row in entry.points)
    _checked((*carried, *points), units)
    require(all(p.run_id == entry.admission.run and p.grant == entry.grant for p in points),
            "resume.milestone_changed")
    commands = result["commands"]
    expected = effects(points)
    require(len(commands) == len(expected), "resume.uncheckpointed_effect")
    for row, point in zip(commands, expected):
        require(row["outcome"] == "effect_confirmed" and
                (row["operation"], row["step"], row["id"], row["frame"]) ==
                (point.unit, point.step_id, point.command_id, point.frame_id), "resume.command_changed")
    checks = _checks(state["progress"], carried) if points else []
    return points, checks + [point for m in points for point in m.points]
