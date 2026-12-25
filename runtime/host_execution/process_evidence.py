"""Validate a process transition and keep late exit evidence separate from dispatch receipts."""

from dataclasses import asdict

from .ledger import Ledger
from .liveness import StopReport
from .process_contract import ProcessGrant
from .process_contract import HEARTBEAT_NS, MAX_AGE_NS, ProcessCommand, ProcessObservation, RESOURCE, START, STOP
from .protocol import digest, hex_string, outcome, require


def closed_process(journal, grant, command_id, operation):
    require(operation in (START, STOP) and hex_string(grant) and hex_string(command_id, 32),
            "session.invalid_start")
    identity, origin, receipt, proof, termination = Ledger.confirmed_process(
        journal, grant, command_id, exited=operation == STOP)
    report = StopReport.read(termination, grant)
    require(report.reason == "execution.finished" and report.cancellation == "returned"
            and report.command_id == command_id and report.release == "not_held"
            and origin["resource"] == RESOURCE and origin["operation"] == operation
            and receipt["id"] == command_id and receipt["status"] == "completed", "session.start_changed")
    after = ProcessObservation.read(proof, grant)
    before = ProcessObservation.read(origin["before"], grant)
    command = ProcessCommand(command_id, origin["step_id"], origin["run_id"], operation, before)
    command.check_result(after, receipt["evidence"]["boundary_ns"])
    return identity, origin, after


def exit_reference(command, *, release, generation, receipt, termination):
    """Both journals must describe the same closed, uncertain stop-only attempt."""
    grant = command.before.grant
    binding = digest(dict(resource=RESOURCE, release=release, operations=(STOP,)))
    assigned = ProcessGrant(command.run, release, binding, RESOURCE, generation, (STOP,), (STOP,),
                     HEARTBEAT_NS, max_age_ns=MAX_AGE_NS)
    report = StopReport.read(termination, grant)
    require(command.operation == STOP and assigned.identity == grant and report.command_id == command.id
            and report.reason == "execution.uncertain" and report.cancellation == "returned"
            and report.release == "not_held" and report.release_observed_ns >= command.before.observed_ns
            and receipt == outcome(command.id, "unknown", "applying", 0, "process.exit_unconfirmed"),
            "session.exit_unverified")
    return digest(dict(intent=asdict(command), receipt=receipt, termination=asdict(report)))


def exit_intent(record, grant, command_id):
    """Verify the original owner record without manufacturing a completed command or a boundary."""
    origin = record["origin"]
    before = ProcessObservation.read(origin["before"], grant)
    command = ProcessCommand(command_id, origin["step_id"], origin["run_id"], STOP, before)
    require(origin["resource"] == RESOURCE and origin["operation"] == STOP
            and origin["instance_id"] == before.instance_id and origin["condition_required"] is True
            and origin["binding"] == digest(dict(resource=RESOURCE, release=origin["release"], operations=(STOP,)))
            and record["fingerprint"] == digest(dict(grant=grant, intent=asdict(command))),
            "session.exit_unverified")
    return exit_reference(command, release=origin["release"], generation=origin["session_id"],
                          receipt=record["receipt"], termination=record["report"])


def verify_exit_decision(record, receiver, grant, observed_at_ns):
    """Require the independent review protocol's committed decision for this local receiver record."""
    decision = record["decision"]
    request = decision["request"]
    require(hex_string(decision["authority"]) and decision["operator"]
            and decision["decided_at_ns"] >= observed_at_ns >= record["closed_at_ns"]
            and request["outcome"] == "effect_confirmed" and request["command_id"] == receiver["command_id"]
            and request["grant"] == grant and request["fingerprint"] == record["fingerprint"]
            and request["evidence"] == dict(kind="receiver", artifact_sha256=digest(receiver),
                                           command_id=receiver["command_id"], instance_id=receiver["instance_id"],
                                           reference=receiver["reference"], outcome="effect_confirmed"),
            "session.exit_unverified")
