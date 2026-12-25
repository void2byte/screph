"""Validate a single verification frame after an interruption. The program cannot reassign an executor."""

from __future__ import annotations

from dataclasses import asdict, dataclass
import json
from pathlib import Path
import re
import sqlite3

from runtime.program.history import HistoryError, HistoryView

from .liveness import StopReport
from .protocol import Refused, hex_string, require
from .window_identity import read_document
from .window_plan import VerificationRequest, WindowPlan


@dataclass(frozen=True, slots=True)
class Interruption:
    """The application identifies a specific local observation and the code approved to check it."""
    revision: str
    reference: str

    def __post_init__(self):
        require(all(isinstance(x, str) and re.fullmatch("[0-9a-f]{64}", x)
                    for x in (self.revision, self.reference)), "window.invalid_interruption")

    @classmethod
    def recorded(cls, root, *, run_id, reference, component):
        """Recover the evidence revision, never the active code revision, from a closed interrupted run."""
        require(hex_string(run_id, 32) and isinstance(component, str) and component, "window.invalid_request")
        directory = Path(root).absolute() / run_id
        try:
            request = VerificationRequest.from_document(read_document(directory / "verification-request.json"))
            require(request.previous_run == run_id, "window.verification_mismatch")
            incident = cls(request.revision, reference)
            path = directory / "status.json"
            require(path.resolve() == path, "window.verification_mismatch")
            state = json.loads(path.read_bytes())
            capture = state["placement"]["capture"]
            require(state["verification_request"] == asdict(request), "window.verification_mismatch")
            interrupted_run(root, run_id=run_id, client_id=request.client_id, node=capture["node"],
                            slot=capture["source"], revision=incident.revision, interruption_ref=reference)
            history = HistoryView(directory / "history.sqlite3", run_id=run_id).events(limit=1)
            require(history["versions"].get(component) == incident.revision, "window.evidence_revision_changed")
            return incident
        except (AttributeError, KeyError, TypeError, ValueError, OSError, sqlite3.Error, HistoryError):
            raise Refused("window.interruption_unverified") from None


def verification_plan(path, expected, placement, *, instance):
    """Match the new read to the still-configured old instance. Never rewrite a deployment."""
    try:
        path = Path(path)
        require(path.is_file() and path.stat().st_size <= 16384, "window.invalid_verification")
        plan = WindowPlan.from_document(json.loads(path.read_bytes()))
    except (OSError, ValueError):
        raise Refused("window.invalid_verification") from None
    claim = plan.verification
    require(claim and not expected.verification and not expected.operations and placement.resource is None
            and claim.client_id == placement.client_id and claim.previous_instance == expected.instance_id
            and claim.instance == instance
            and ((plan.pid, plan.created_at) == (expected.pid, expected.created_at) if instance == "current"
                 else plan.created_at > expected.created_at)
            and all(getattr(plan, k) == getattr(expected, k)
                    for k in ("node", "slot", "title_prefix", "width", "height", "revision")),
            "window.verification_mismatch")
    return plan


def request_fields(state, revision):
    """Public correlation fields to give the local owner. No candidate, permit or route."""
    recovery = state["recovery"]
    stop = state.get("stop_report") or {}
    capture = state["placement"]["capture"]
    if (recovery["cause"] not in ("client_disconnected", "service_pause")
            or state["status"] != "blocked" or state["review"] or "verification" in state or "launcher" in state
            or not state.get("revoked") or not state["cleanup_complete"] or not capture["client_id"]
            or stop.get("reason") != "execution.finished" or stop["cancellation"] != "returned"
            or stop["release"] == "unknown" or not state["events"] or state["events"][-1]["command_id"]
            or ("readiness" in state and (state["readiness"]["status"] != "ready"
                                         or not state["readiness"]["cleanup_complete"]))):
        return None
    return asdict(VerificationRequest(capture["client_id"], state["run_id"], state["release"], revision))


def _check_history(directory, state, reason, checkpoint):
    view = HistoryView(directory / "history.sqlite3", run_id=state["run_id"])
    latest = view.activity(limit=1)["steps"][0]
    require(latest["session_id"] == state["session_id"] and latest["status"] == "blocked"
            and latest["issue"] == reason and not latest["command_id"], "window.interruption_unverified")
    event = state["events"][-1]
    require(event["step_id"] == latest["step_id"] and event["reason"] == reason,
            "window.interruption_unverified")
    page = view.step(latest["step_id"], session_id=latest["session_id"])
    context = page["events"][0]["data"]["context"]
    require(context["instance_id"] == state["bound_source"]["instance_id"]
            and context["placement"] == state["placement"] and context["release"] == state["release"],
            "window.interruption_unverified")
    if checkpoint:
        confirmed = view.step(checkpoint["step_id"], session_id=state["session_id"], limit=100)
        while confirmed["more"]:
            confirmed = view.step(checkpoint["step_id"], session_id=state["session_id"],
                                  after=confirmed["cursor"], limit=100)
        tail = confirmed["events"][-1]
        require(tail["seq"] < latest["seq"] and tail["data"]["status"] == "confirmed"
                and tail["data"]["command_id"] == checkpoint["command_id"]
                and tail["data"]["frame_id"] == checkpoint["frame_id"], "window.checkpoint_unverified")
    if "session_run" in context:
        ancestors = context["stop_ancestors"]
        require(isinstance(ancestors, list) and ancestors and ancestors[0] == context["session_run"],
                "window.interruption_unverified")
        return ancestors
    return []


def interruption_ancestors(origin):
    """Retain the complete STOP chain, including a new task started on an earlier restoration."""
    if origin is None:
        return ()
    runs = (origin["previous_run"], *origin.get("stop_ancestors", ()))
    require(all(hex_string(r, 32) for r in runs) and len(set(runs)) == len(runs), "window.invalid_request")
    return runs


def verified_interruption(root, *, run_id, client_id, node, slot, revision, interruption_ref):
    """Check the same closed window run for both process control and one-frame observation."""
    require(isinstance(run_id, str) and re.fullmatch("[a-f0-9]{32}", run_id), "window.invalid_request")
    directory = Path(root).absolute() / run_id
    try:
        require(all((directory / name).resolve() == directory / name
                    for name in ("status.json", "history.sqlite3", "STOP")), "window.verification_mismatch")
        require(not (directory / "STOP").exists(), "execution.stopped")
        state = json.loads((directory / "status.json").read_bytes())
        from .start_recovery import PROOF, verified_start

        if (directory / PROOF).exists():
            return verified_start(directory, state, client_id=client_id, node=node, slot=slot, revision=revision,
                                  interruption_ref=interruption_ref)
        require(state["terminal"] is True, "window.interruption_unverified")
        require(interruption_ref is not None and state["interruption_ref"] == interruption_ref,
                "window.interruption_changed")
        capture = state["placement"]["capture"]
        require(state["run_id"] == run_id and capture["node"] == node and capture["source"] == slot
                and capture["client_id"] == client_id, "window.verification_mismatch")
        report = StopReport.read(state["stop_report"], state["grant"])
        recovery = state["recovery"]
        checkpoint = recovery["last_confirmed"]
        requested = request_fields(state, revision)
        require(requested and state["verification_request"] == requested and state["ok"] is False
                and report.command_id == (checkpoint["command_id"] if checkpoint else None)
                and recovery["code"] == state["reason"] and recovery["retry_permitted"] is False,
                "window.verification_blocked")
        ancestors = _check_history(directory, state, state["reason"], checkpoint)
        previous = dict(previous_run=run_id, previous_release=state["release"],
                        previous_instance=state["bound_source"]["instance_id"], interruption_ref=interruption_ref,
                        evidence_revision=revision,
                        previous_step=checkpoint["step_id"] if checkpoint else None, reason=state["reason"])
        if ancestors:
            previous["stop_ancestors"] = ancestors
            require(all(not (directory.parent / r / "STOP").exists() for r in interruption_ancestors(previous)),
                    "execution.stopped")
        if "checkpoint_ref" in state:
            from .continuation import seal_checkpoint

            require(state["checkpoint_ref"] == seal_checkpoint(directory, state), "resume.checkpoint_changed")
            require(hex_string(state.get("definition_ref")), "resume.unverified")
            previous.update(checkpoint_ref=state["checkpoint_ref"], definition_ref=state["definition_ref"])
            progress = state["progress"]
            prefix = progress["carried"] + progress["completed"]
            if prefix:
                previous["started_contract"] = progress["contract"]
            previous["assigned_operations"] = list(state["operations"])
            if progress.get("kind") == "milestones":
                prefix = [effect for point in prefix for effect in point["effects"]]
            previous["confirmed_operations"] = [p["unit"] for p in prefix if p["command_id"]]
        elif checkpoint or (state.get("operations") and state.get("progress")):
            # Recovery may still diagnose the surface after a failed seal. It cannot certify a safe suffix.
            previous["actions_unverified"] = True
        return previous, state.get("progress")
    except (AttributeError, IndexError, KeyError, TypeError, ValueError, OSError, sqlite3.Error, HistoryError):
        raise Refused("window.interruption_unverified") from None


def interrupted_run(root, **fields):
    previous, _ = verified_interruption(root, **fields)
    return previous


def predecessor(root, plan, placement, interruption_ref):
    """A handoff is neither a command nor proof of application identity."""
    claim = plan.verification
    require(claim.client_id == placement.client_id and placement.resource is None and not plan.operations,
            "window.verification_mismatch")
    previous = interrupted_run(root, run_id=claim.previous_run, client_id=claim.client_id, node=plan.node,
                               slot=plan.slot, revision=plan.revision, interruption_ref=interruption_ref)
    require(previous["previous_release"] == claim.previous_release
            and previous["previous_instance"] == claim.previous_instance, "window.verification_mismatch")
    return dict(previous, instance=claim.instance, verification_only=True, retry_permitted=False)
