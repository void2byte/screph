"""One residual assignment for a bounded, non-linear window program."""

from __future__ import annotations

from collections import Counter
from dataclasses import dataclass, replace
import json

from runtime.host_capture.protocol import number

from .liveness import StopReport
from .protocol import digest, hex_string, require
from .window_plan import ResumedWindow


@dataclass(frozen=True, slots=True)
class GrantDebit:
    """A compact reference to all effects of one closed grant, in the original catalogue order."""

    run_id: str
    grant: str
    counts: tuple[int, ...]
    evidence: str

    def __post_init__(self):
        require(hex_string(self.run_id, 32) and hex_string(self.grant) and hex_string(self.evidence)
                and isinstance(self.counts, tuple) and all(number(n) for n in self.counts),
                "resume.invalid_budget")

    @classmethod
    def read(cls, row):
        require(isinstance(row, dict) and isinstance(row.get("counts"), (list, tuple)), "resume.invalid_budget")
        return cls(**dict(row, counts=tuple(row["counts"])))

    @classmethod
    def from_effects(cls, run_id, grant, catalogue, effects):
        counts = Counter(op for op, step, command, frame in effects)
        require(not counts.keys() - {op.name for op in catalogue}, "resume.changed_assignment")
        return cls(run_id, grant, tuple(counts[op.name] for op in catalogue), digest(effects))

    def verify(self, db, plan):
        """Under the desktop lease, count actual settled commands, never caller-supplied totals alone."""
        row = db.execute("SELECT report FROM terminations WHERE grant_id=?", (self.grant,)).fetchone()
        require(row, "resume.release_unverified")
        report = StopReport.read(json.loads(row[0]), self.grant)
        from .attempts import REVIEWABLE_TERMINATIONS

        require(report.reason in REVIEWABLE_TERMINATIONS and report.cancellation == "returned"
                and report.release != "unknown", "resume.owner_stopped")
        effects = []
        rows = db.execute("SELECT c.id,c.receipt,c.settled,o.context FROM commands c "
                          "LEFT JOIN origins o ON o.id=c.id WHERE c.grant_id=? ORDER BY c.rowid", (self.grant,))
        for command, raw, settled, origin in rows:
            receipt, context = json.loads(raw), json.loads(origin)
            require(settled and receipt["id"] == command and receipt["status"] == "completed"
                    and receipt["evidence"]["release"] in ("confirmed", "not_held")
                    and (context["run_id"], context["node"], context["slot"], context["resource"]) ==
                    (self.run_id, plan.node, plan.slot, plan.resource), "resume.command_changed")
            confirmation = db.execute("SELECT evidence FROM confirmations WHERE id=?", (command,)).fetchone()
            require(confirmation, "resume.command_review_required")
            proof = json.loads(confirmation[0])
            require(proof["timestamp"] > receipt["evidence"]["boundary_ns"], "resume.command_changed")
            effects.append((context["operation"], context["step_id"], command, proof["frame"]))
        require(report.command_id == (effects[-1][2] if effects else None)
                and self == self.from_effects(self.run_id, self.grant, plan.capabilities, effects),
                "resume.budget_changed")


def check_catalogue(plan):
    require(plan.capabilities and not plan.manual and not plan.conditions
            and all(op.max_uses is not None and op.order is None for op in plan.capabilities),
            "resume.unsupported_plan")


@dataclass(frozen=True, slots=True, kw_only=True)
class MilestoneWindow(ResumedWindow):
    """The owner keeps the full bounded catalogue but grants only the unspent operations."""

    boundary: str
    debits: tuple[GrantDebit, ...]
    original_grants: int

    def _check_limits(self):
        check_catalogue(self)
        require(hex_string(self.boundary) and isinstance(self.debits, tuple) and 1 <= len(self.debits) <= 16
                and number(self.original_grants, 1, len(self.debits))
                and all(type(d) is GrantDebit and len(d.counts) == len(self.capabilities) for d in self.debits)
                and len({d.run_id for d in self.debits}) == len({d.grant for d in self.debits}) == len(self.debits),
                "resume.invalid_budget")
        require(self.permitted, "resume.budget_exhausted")

    @property
    def permitted(self):
        result = []
        for i, op in enumerate(self.capabilities):
            left = op.max_uses - sum(debit.counts[i] for debit in self.debits)
            require(left >= 0, "resume.budget_exceeded")
            if left:
                result.append(replace(op, max_uses=left))
        return tuple(result)
