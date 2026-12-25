"""Seal a failed first window grant without changing the original status, history or command receipts."""

from __future__ import annotations

from dataclasses import asdict
import json
from pathlib import Path

from .attempt_review import preflight_review, verified_attempt
from .attempts import Admission, AttemptJournal, Entry, InitialBinding
from .protocol import Refused, digest, hex_string, require
from .scenario_store import ScenarioDefinition
from .window_identity import create_document

PROOF = "start-recovery.json"


def _checked(directory, state, proof, *, client_id, node, slot, revision, interruption_ref):
    """Rebuild the same prefix before process control, restoration, and every new plan."""
    run_id = directory.name
    ticket = proof["admission"]
    admission = Admission(**dict(ticket, rights=tuple(ticket["rights"])))
    capture = state["placement"]["capture"]
    require(proof["schema"] == "screph.scenario.recovery.1" and admission.resume is None
            and admission.run == run_id and state["attempt_ref"] == admission.reference
            and state["start_ref"] == proof["start_ref"] and proof["status_ref"] == digest(state)
            and (capture["client_id"], capture["node"], capture["source"]) == (client_id, node, slot)
            and proof["revision"] == revision and proof["interruption_ref"] == interruption_ref
            and hex_string(proof["history_ref"]) and isinstance(proof["recorded"], list)
            and hex_string(interruption_ref) and hex_string(revision), "resume.start_changed")
    result = proof["resolution"]
    source = state["bound_source"]["instance_id"]
    require(result["status"] == "released" and result["grant"] == state["grant"] and hex_string(source)
            and type(proof["interrupted_ns"]) is int and proof["interrupted_ns"] > 0, "resume.release_unverified")
    entry = Entry(admission, proof["interrupted_ns"], grant=state["grant"], history=proof["history_ref"],
                  points=proof["recorded"])
    progress = state["progress"]
    require(progress["attempt"] == 1 and not progress["carried"] and not progress["ancestors"]
            and not progress["rechecked"], "resume.invalid_progress")
    points, _ = verified_attempt(directory.parent, entry, result, source, progress["contract"],
                                 tuple(progress["units"]), ())
    require(len(points) < len(progress["units"]), "resume.effects_complete")
    ancestors = state["stop_ancestors"]
    require(all(hex_string(r, 32) and not (directory.parent / r / "STOP").exists() for r in ancestors),
            "execution.stopped")
    progress = dict(progress, completed=[asdict(p) for p in points],
                    next=progress["units"][len(points)], interrupted_ns=proof["interrupted_ns"])
    if progress.get("kind") == "milestones":
        from .milestone_evidence import effects

        commands = effects(points)
    else:
        commands = [p for p in points if p.command_id]
    origin = dict(previous_run=run_id, previous_release=state["release"], previous_instance=source,
                  interruption_ref=interruption_ref, previous_step=commands[-1].step_id if commands else None,
                  reason="resume.start_reconciled", stop_ancestors=ancestors, checkpoint_ref=digest(proof),
                  assigned_operations=state["operations"], confirmed_operations=[p.unit for p in commands],
                  recovery_grant=state["grant"], resolution_ref=digest(result), recovery_revision=revision,
                  recovery_history=proof["history_ref"], interrupted_ns=proof["interrupted_ns"],
                  admission_ref=admission.reference, start_ref=proof["start_ref"])
    if points:
        origin["started_contract"] = progress["contract"]
    return origin, progress


def verified_start(directory, state, **binding):
    try:
        path = directory / PROOF
        require(path.resolve() == path, "resume.invalid_storage")
        record = json.loads(path.read_bytes())
        origin, progress = _checked(directory, state, record["proof"], **binding)
        require(record["checkpoint_ref"] == origin["checkpoint_ref"] and hex_string(record["definition_ref"]),
                "resume.checkpoint_changed")
        return dict(origin, definition_ref=record["definition_ref"]), progress
    except (AttributeError, IndexError, KeyError, TypeError, ValueError, OSError, RecursionError):
        raise Refused("resume.start_changed") from None


def check_pending(workspace, origin):
    """Match the checked public proof to the first admission and private draft under the client lock."""
    pending = ScenarioDefinition.pending(workspace)
    if not origin or not origin.get("recovery_grant"):
        require(pending is None, "resume.start_review_required")
        return
    require(pending == origin["previous_run"], "resume.start_changed")
    saved, ancestors, reference = ScenarioDefinition.active(workspace, pending)
    journal = AttemptJournal(workspace.home, InitialBinding(pending))
    require(journal.path.is_file(), "resume.start_missing")
    entries = journal.entries()
    require(len(entries) == 1, "resume.start_changed")
    entry = entries[0]
    require(entry.grant == origin["recovery_grant"] and entry.resolution
            and digest(entry.resolution) == origin["resolution_ref"]
            and entry.history == origin["recovery_history"] and entry.admission.reference == origin["admission_ref"]
            and (entry.last_activity_ns or entry.reserved_ns) == origin["interrupted_ns"]
            and reference == origin["start_ref"] and list(ancestors) == origin["stop_ancestors"],
            "resume.start_changed")
    private = ScenarioDefinition.load(workspace, pending, checkpoint=origin["checkpoint_ref"],
                                      reference=origin["definition_ref"])
    require(private.reference == saved.reference, "resume.definition_changed")


def resolve_start(progress, route, run_id, *, interruption):
    """The application holds its client lock. This operation never opens a source or dispatches input."""
    from .verification import Interruption
    from .window_route import review_attempt

    definition = progress.definition
    workspace = definition.workspace
    root = Path(workspace.runs).absolute()
    saved, ancestors, reference = ScenarioDefinition.active(workspace, run_id, contract=progress.contract)
    require(not progress.resume and saved.reference == definition.reference, "resume.definition_changed")
    directory = root / run_id
    plan = progress.full
    journal = AttemptJournal(workspace.home, InitialBinding(run_id))
    require(journal.path.is_file(), "resume.start_missing")
    entries = journal.entries()
    require(len(entries) == 1, "resume.start_missing")
    entry = entries[0]
    state = preflight_review(root, entry, plan, progress.contract, (), ancestors)
    require(state.get("start_ref") == reference and state.get("stop_ancestors") == list(ancestors)
            and state["placement"] == progress.placement.describe()
            and state["progress"]["units"] == list(progress.units), "resume.start_changed")
    result = entry.resolution or review_attempt(route, run_id, plan, resolve=True)
    points, history = verified_attempt(root, entry, result, plan.instance_id, progress.contract, progress.units, ())
    progress.verify_results(points)
    require(not any((root / r / "STOP").exists() for r in (run_id, *ancestors)), "execution.stopped")
    if entry.resolution is None:
        journal.append(entry.admission, "resolved", result, history=history)
    answer = dict(run_id=run_id, status=result["status"], reason=result["reason"], history_ref=history,
                  resolution_ref=digest(result), reconciled=result["commands"], input_authorized=False,
                  retry_permitted=False)
    if not state.get("session_id") or ((interruption is None or state["progress"].get("kind") == "milestones")
                                       and not result["commands"] and not points):
        require(not result["commands"] and not points, "resume.invalid_refusal")
        definition.retire(run_id, reference)
        return dict(answer, next="prepare_initial_plan")
    if len(points) == len(progress.units):
        definition.retire(run_id, reference)
        return dict(answer, next="effects_accounted", completed=[asdict(point) for point in points])
    require(isinstance(interruption, Interruption), "resume.application_state_required")
    proof = dict(schema="screph.scenario.recovery.1", status_ref=digest(state), start_ref=reference,
                 admission=asdict(entry.admission), resolution=result, recorded=entry.points, history_ref=history,
                 interrupted_ns=entry.last_activity_ns or entry.reserved_ns,
                 revision=interruption.revision, interruption_ref=interruption.reference)
    binding = dict(client_id=progress.placement.client_id, node=plan.node, slot=plan.slot,
                   revision=interruption.revision, interruption_ref=interruption.reference)
    origin, completed = _checked(directory, state, proof, **binding)
    checkpoint = origin["checkpoint_ref"]
    private = definition.ensure(run_id, checkpoint)
    path = directory / PROOF
    if not path.exists():
        create_document(path, dict(proof=proof, checkpoint_ref=checkpoint, definition_ref=private))
    verified, _ = verified_start(directory, state, **binding)
    require(verified == dict(origin, definition_ref=private), "resume.start_changed")
    answer.update(checkpoint_ref=checkpoint, definition_ref=private, progress=completed)
    return dict(answer, next="restore_session")
