"""The approved owner alone can exclude a late start and account for a closed attempt."""

from contextlib import closing
from dataclasses import asdict
import json
import sqlite3

from .attempts import INPUT_PAUSES, REVIEWABLE_TERMINATIONS, check_observation_result, check_result, refused
from .ledger import Ledger, _review_transaction
from .liveness import StopReport
from .milestone_plan import MilestoneWindow
from .protocol import DESKTOP_RESOURCE, Refused, require
from .reservation import ResourceReservation
from .window_plan import WindowPlan, plan_admission


class OwnerAttempt(ResourceReservation):
    """Additional constraints for pilot plans and their continuation journals."""

    def __init__(self, directory, plan, run):
        super().__init__(directory, plan_admission(plan, run))
        self.plan = plan

    def _check_previous(self, entries):
        if isinstance(self.plan, MilestoneWindow):
            extra = self.plan.debits[self.plan.original_grants:]
            previous = {e.grant: e.admission.run for e in entries if e.grant and e.resolution}
            require(all(previous.get(d.grant) == d.run_id for d in extra)
                    and all(not e.resolution or not e.resolution["commands"]
                            or e.grant in {d.grant for d in extra} for e in entries),
                    "resume.budget_changed")
        else:
            for entry in entries:
                if entry.resolution:
                    require(not any(c["outcome"] == "effect_confirmed" and c["operation"] in self.plan.operations
                                    for c in entry.resolution["commands"]), "resume.effect_already_confirmed")

    def required_boundary(self, ledger):
        """Under the ordinary desktop lock, verify every prior debit before opening the source."""
        if not isinstance(self.plan, MilestoneWindow):
            return None
        try:
            with closing(ledger._connect()) as db:
                for debit in self.plan.debits:
                    debit.verify(db, self.plan)
        except (sqlite3.Error, OSError, TypeError, KeyError, ValueError):
            raise Refused("resume.owner_unverified") from None
        return self.plan.boundary

    def rejected_admission(self):
        """Only one immutable pre-dispatch refusal, independently closed by both journals."""
        entries = self.journal.entries()
        require(len(entries) == 1 and entries[0].admission == self.admission
                and entries[0].grant and entries[0].closed and not entries[0].resolution,
                "resume.release_unverified")
        grant = entries[0].grant
        cid, receipt, origin, report = Ledger.rejected_admission(self.directory, grant)
        plan = self.plan
        require(receipt["id"] == cid and receipt["status"] == "rejected"
                and (origin["node"], origin["slot"], origin["run_id"], origin["release"], origin["resource"])
                == (plan.node, plan.slot, self.admission.run, plan.release, DESKTOP_RESOURCE)
                and origin["instance_id"] == plan.instance_id and plan.operations == (origin["operation"],),
                "session.invalid_rejection")
        return receipt, origin, StopReport.read(report, grant)

    def inspect(self, *, resolve=False, closure_only=False):
        """Inspection is read only. Explicit resolution can durably fence an offer that never arrived."""
        require(type(closure_only) is bool and (not closure_only or
                (resolve and type(self.plan) is WindowPlan and not self.plan.operations
                 and not self.plan.verification)), "window.reader_required")
        with self._fence():
            admission = self.admission
            entries = self.journal.entries()
            if len(entries) < admission.number:
                require(resolve, "resume.no_owner_record")
                # The fence excludes a concurrent opening. An offer arriving later will lose the CAS.
                self.journal.append(admission, "reserved")
                entries = self.journal.entries()
            entry = entries[-1]
            require(entry.admission == admission, "resume.wrong_attempt")
            if self.plan.manual:
                require(resolve and entry.grant is None, "window.manual_grant_started")
            if entry.resolution:
                return entry.resolution
            require(resolve, "resume.review_required")
            if entry.grant is None:
                result = refused(admission, "resume.fenced")
            else:
                require(entry.closed, "resume.release_unverified")
                try:
                    result = self._closed(entry.grant, closure_only=closure_only)
                except (sqlite3.Error, OSError, TypeError, KeyError, ValueError):
                    raise Refused("resume.owner_unverified") from None
                if result["status"] == "closed":
                    # Preserve the terminal fence. A STOP never becomes a resume resolution.
                    check_observation_result(admission, result)
                    return result
            check_result(admission, result)
            self.journal.append(admission, "resolved", result)
            return result

    def _closed(self, grant, *, closure_only):
        with _review_transaction(self.directory, self.plan.resource) as db:
            termination = db.execute("SELECT report FROM terminations WHERE grant_id=?", (grant,)).fetchone()
            require(termination, "resume.release_unverified")
            report = StopReport.read(json.loads(termination[0]), grant)
            require(report.cancellation == "returned" and report.release != "unknown", "resume.release_unverified")
            rows = db.execute("SELECT id, receipt, settled FROM commands WHERE grant_id=? ORDER BY rowid",
                              (grant,)).fetchall()
            if closure_only and report.reason not in REVIEWABLE_TERMINATIONS:
                require(not rows, "resume.command_changed")
                return dict(attempt=self.admission.reference, status="closed", reason=report.reason,
                            grant=grant, commands=[], stop=asdict(report))
            require(report.reason in REVIEWABLE_TERMINATIONS
                    and (report.reason not in INPUT_PAUSES or self.plan.backend), "resume.owner_stopped")
            commands = [self._command(db, cid, json.loads(raw), settled) for cid, raw, settled in rows]
            require(report.command_id is None or any(c["id"] == report.command_id for c in commands),
                    "resume.command_changed")
            return dict(attempt=self.admission.reference, status="released", reason=report.reason,
                        grant=grant, commands=commands)

    def _command(self, db, cid, receipt, settled):
        origin = db.execute("SELECT context FROM origins WHERE id=?", (cid,)).fetchone()
        require(origin and receipt["id"] == cid, "resume.command_changed")
        ctx = json.loads(origin[0])
        require(ctx["run_id"] == self.admission.run and ctx["release"] == self.admission.release
                and ctx["instance_id"] == self.plan.instance_id and ctx["resource"] == self.plan.resource
                and ctx["operation"] in self.plan.operations, "resume.command_changed")
        require(settled and receipt["evidence"]["release"] in ("confirmed", "not_held"),
                "resume.command_review_required")
        decision = db.execute("SELECT record FROM decisions WHERE id=?", (cid,)).fetchone()
        if decision:
            # Only the existing separately authorized review path can settle a lost or uncertain effect.
            request = json.loads(decision[0])["request"]
            require(request["command_id"] == cid, "resume.command_changed")
            outcome = request["outcome"]
            require(outcome in ("effect_confirmed", "no_effect"), "resume.command_review_required")
            frame = request["evidence"].get("frame_id", ctx["frame_id"])
        elif receipt["status"] == "rejected":
            require(receipt["evidence"]["phase"] == "admission", "resume.command_review_required")
            outcome, frame = "no_effect", ctx.get("frame_id", "admission")
        else:
            require(receipt["status"] == "completed", "resume.command_review_required")
            proof = db.execute("SELECT evidence FROM confirmations WHERE id=?", (cid,)).fetchone()
            require(proof, "resume.command_review_required")
            observed = json.loads(proof[0])
            require(observed["timestamp"] > receipt["evidence"]["boundary_ns"]
                    and observed["frame"] != ctx["frame_id"], "resume.command_changed")
            outcome, frame = "effect_confirmed", observed["frame"]
        return dict(id=cid, step=ctx["step_id"], operation=ctx["operation"], outcome=outcome, frame=frame)
