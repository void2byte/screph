"""Bounded management of one node-owned journal. Never starts capture or opens a device."""

from __future__ import annotations

import json
from threading import Lock
from time import time_ns
from uuid import uuid4

from runtime.host_capture.protocol import number, token
from runtime.portable_values import valid_code

from .ledger import _review_transaction, journal_directory
from .protocol import Refused, digest, hex_string, require, respond
from .release_witness import read_witness
from .review_policy import POLICY, ReviewPolicy


def _snapshot(db, policy, fields):
    if fields:
        require(set(fields) == {"command_id", "grant"} and token(fields["command_id"])
                and hex_string(fields["grant"]), "review.invalid_reference")
        query, args = "id=? AND grant_id=?", (fields["command_id"], fields["grant"])
    else:
        query, args = "NOT settled", ()
    rows = db.execute("SELECT id, grant_id, fingerprint, receipt, settled FROM commands WHERE " + query
                      + " LIMIT 2", args).fetchall()
    require(len(rows) <= 1, "review.ambiguous")
    if not rows:
        require(not fields, "review.command_not_found")
        return None
    cid, grant, fingerprint, raw, settled = rows[0]
    receipt = json.loads(raw)
    origin = db.execute("SELECT context, closed_at_ns FROM origins WHERE id=?", (cid,)).fetchone()
    decision = db.execute("SELECT record FROM decisions WHERE id=?", (cid,)).fetchone()
    termination = db.execute("SELECT report FROM terminations WHERE grant_id=?", (grant,)).fetchone()
    context, closed = (json.loads(origin[0]), origin[1]) if origin else (None, None)
    if context:
        require(context["node"] == policy.node and context["resource"] == policy.resource,
                "review.wrong_resource")
    witness = read_witness(db, grant, fingerprint, receipt, context)
    require(not witness or not (closed or termination), "review.conflicting_owner")
    blockers = []
    if not settled and not witness:
        if not context:
            blockers.append("review.origin_missing")
        if not closed:
            blockers.append("review.owner_unconfirmed")
        if receipt.get("evidence", {}).get("release") not in ("confirmed", "not_held"):
            blockers.append("review.release_unknown")
    evidence = []
    if not settled and not blockers:
        evidence.append("receiver")
        if receipt["status"] == "completed" and not context["condition_required"]:
            evidence.append("frame")
    record = dict(command_id=cid, grant=grant, fingerprint=fingerprint, receipt=receipt, origin=context,
                  evidence_types=evidence, needs=None if settled else ("resource_owner" if blockers else "operator"),
                  owner_closed_at_ns=closed, settled=bool(settled), blockers=blockers,
                  stop_report=json.loads(termination[0]) if termination else None,
                  decision=json.loads(decision[0]) if decision else None)
    if witness:
        record["release_witness"] = witness
    if db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='confirmations'").fetchone():
        proof = db.execute("SELECT evidence FROM confirmations WHERE id=?", (cid,)).fetchone()
        if proof:
            record["confirmation"] = json.loads(proof[0])
    if db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='exit_confirmations'").fetchone():
        exit_proof = db.execute("SELECT evidence FROM exit_confirmations WHERE id=?", (cid,)).fetchone()
        if exit_proof:
            record["exit_confirmation"] = json.loads(exit_proof[0])
    return dict(record, revision=digest(record))


def _proof(row, proof, outcome):
    """Check attribution and time. The assigned operator is responsible for the substantive finding."""
    origin = row["origin"]
    require(isinstance(proof, dict) and proof.get("instance_id") == origin["instance_id"],
            "review.wrong_instance")
    keys = {"kind", "instance_id", "reference", "artifact_sha256"}
    require(token(proof.get("reference")) and hex_string(proof.get("artifact_sha256")), "review.proof_required")
    if proof.get("kind") == "receiver":
        record = dict(command_id=row["command_id"], outcome=outcome, reference=proof["reference"],
                      **{k: origin[k] for k in ("instance_id", "node", "resource")})
        require(set(proof) == keys | {"command_id", "outcome"} and proof["command_id"] == row["command_id"]
                and proof["outcome"] == outcome and proof["artifact_sha256"] == digest(record),
                "review.wrong_receiver_receipt")
        return
    require(proof.get("kind") == "frame" and set(proof) == keys | {
        "node", "slot", "frame_id", "clock", "timestamp_origin", "captured_at_ns", "xxh3_128"},
        "review.invalid_proof")
    require("frame" in row["evidence_types"], "review.receiver_required")
    boundary = row["receipt"]["evidence"]["boundary_ns"]
    require(row["receipt"]["status"] == "completed" and number(boundary, 1), "review.receiver_required")
    require(all(proof[k] == origin[k] for k in ("node", "slot", "clock", "timestamp_origin"))
            and token(proof["frame_id"]) and proof["frame_id"] != origin["frame_id"]
            and hex_string(proof["xxh3_128"], 32) and number(proof["captured_at_ns"], boundary + 1),
            "review.wrong_observation")


def _decide(db, policy, request):
    require(set(request) == {"command_id", "grant", "fingerprint", "revision", "outcome", "reason", "evidence"}
            and request["outcome"] in ("effect_confirmed", "no_effect")
            and valid_code(request["reason"]), "review.invalid_decision")
    row = _snapshot(db, policy, {k: request[k] for k in ("command_id", "grant")})
    require(request["fingerprint"] == row["fingerprint"], "review.fingerprint_changed")
    if row["settled"]:
        saved = row["decision"]
        require(saved is not None, "review.already_settled")
        require(saved["operator"] == policy.operator and digest(saved["request"]) == digest(request),
                "review.conflict")
        return row
    require(row["revision"] == request["revision"], "review.stale")
    if row["blockers"]:
        raise Refused(row["blockers"][0])
    _proof(row, request["evidence"], request["outcome"])
    policy.check("decide")
    record = dict(operator=policy.operator, authority=policy.identity, decided_at_ns=time_ns(), request=request)
    record_decision(db, row, record)
    return _snapshot(db, policy, {k: row[k] for k in ("command_id", "grant")})


def record_decision(db, row, record):
    """Commit a verified owner's disposition in the caller's exclusive review transaction."""
    request = record["request"]
    require(db.in_transaction and not row["settled"] and not row["blockers"]
            and all(row[k] == request[k] for k in ("command_id", "grant", "fingerprint", "revision")),
            "review.stale")
    db.execute("INSERT INTO decisions (id, record) VALUES (?,?)",
               (row["command_id"], json.dumps(record, sort_keys=True)))
    update = db.execute("UPDATE commands SET settled=1 WHERE id=? AND grant_id=? AND fingerprint=? AND NOT settled",
                        (row["command_id"], row["grant"], row["fingerprint"]))
    require(update.rowcount == 1, "execution.journal_changed")


class ReviewService:
    """One challenge per request on a dedicated, private management connection."""

    def __init__(self, directory, *, assigned=None):
        self._directory = directory
        self._assigned = assigned
        self._lock = Lock()
        self._challenge = None

    def exchange(self, body, timeout=None, stop=None):
        with self._lock:
            return respond(body, self._handle)

    def _handle(self, op, fields):
        if op == "challenge" and not fields:
            self._challenge = uuid4().hex
            return self._challenge
        challenge, self._challenge = self._challenge, None
        require(challenge and set(fields) == {"signature", "request_body"} and
                isinstance(fields["request_body"], dict), "review.not_authorized")
        request = fields["request_body"]
        policy = ReviewPolicy.load(self._directory / POLICY)
        require(self._assigned is None or self._assigned == (policy.node, policy.resource), "review.wrong_resource")
        policy.verify(challenge, op, request, fields["signature"])
        with _review_transaction(self._directory, policy.resource) as db:
            require(ReviewPolicy.load(self._directory / POLICY) == policy, "review.assignment_changed")
            policy.check(op)
            if op == "decide":
                answer = _decide(db, policy, request)
                # Recheck before committing if the owner revoked the assignment during arbitration.
                require(ReviewPolicy.load(self._directory / POLICY) == policy, "review.assignment_changed")
                policy.check(op)
                return answer
            require((op == "pending") == (not request), "review.invalid_reference")
            return _snapshot(db, policy, request)


if __name__ == "__main__":
    from runtime.host_capture.zenoh_owner import serve_exchange

    serve_exchange(ReviewService(journal_directory()).exchange)
