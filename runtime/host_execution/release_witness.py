"""An exit witness is evidence for review, never a command receipt or a new lease."""

from __future__ import annotations

from contextlib import ExitStack, contextmanager
import json
from time import perf_counter_ns, sleep, time_ns

from .ledger import _review_transaction
from .protocol import DESKTOP_RESOURCE, Refused, digest, hex_string, number, require


def binding(grant, ticket):
    require(hex_string(grant) and hex_string(ticket), "execution.invalid_release_guard")
    return digest(dict(grant=grant, ticket=ticket))


@contextmanager
def _locked(directory):
    limit = perf_counter_ns() + 250_000_000
    with ExitStack() as stack:
        while True:
            try:
                db = stack.enter_context(_review_transaction(directory, DESKTOP_RESOURCE))
                break
            except Refused as error:
                if error.code != "execution.resource_busy" or perf_counter_ns() >= limit:
                    raise
                sleep(.005)
        yield db


def after_exit(directory, grant, ticket, signal_ns, neutralize, *, now=perf_counter_ns):
    """Only after the exact OS process handle signals. Contention retries never include the release."""
    with _locked(directory) as db:
        rows = db.execute(
            "SELECT c.id,c.fingerprint,c.receipt,o.context,o.closed_at_ns FROM commands c "
            "JOIN origins o ON o.id=c.id WHERE c.grant_id=? AND c.settled=0 ORDER BY c.rowid DESC LIMIT 1",
            (grant.identity,)
        ).fetchall()
        if not rows:
            return None
        # Effects are serialized. Earlier physical releases may still lack
        # an application outcome and must not hide an interrupted last press.
        cid, fingerprint, raw, context, closed = rows[0]
        origin, receipt = json.loads(context), json.loads(raw)
        require(closed is None and not db.execute("SELECT 1 FROM terminations WHERE grant_id=?",
                                                 (grant.identity,)).fetchone(), "execution.already_closed")
        require(grant.resource == DESKTOP_RESOURCE == origin["resource"]
                and origin["run_id"] == grant.run and origin["release"] == grant.release
                and origin["binding"] == grant.binding and origin["operation"] in grant.operations
                and origin.get("release_guard") == binding(grant.identity, ticket)
                and receipt["id"] == cid, "execution.wrong_exit_owner")
        db.execute("CREATE TABLE IF NOT EXISTS release_witnesses (id TEXT PRIMARY KEY, evidence TEXT NOT NULL)")
        require(not db.execute("SELECT 1 FROM release_witnesses WHERE id=?", (cid,)).fetchone(),
                "execution.release_already_observed")
        evidence = receipt["evidence"]
        phase = evidence["phase"]
        # The worker journals 'applying' before a press. Moving alone cannot have held a button.
        send = receipt["status"] == "unknown" and evidence["release"] == "unknown" and phase == "applying"
        started = now()
        observed = neutralize(send)
        proof = dict(grant=grant.identity, command_id=cid, fingerprint=fingerprint,
                     guard=origin["release_guard"], receipt_digest=digest(receipt),
                     clock="node.perf_counter_ns", signal_ns=signal_ns, cancel_started_ns=started,
                     release_observed_ns=observed, closed_ns=now(), closed_at_ns=time_ns(),
                     method="release_only" if send else "observed", phase=phase)
        check_witness(proof, grant.identity, fingerprint, receipt, origin)
        db.execute("INSERT INTO release_witnesses VALUES (?,?)", (cid, json.dumps(proof)))
        return proof


def check_witness(proof, grant, fingerprint, receipt, origin):
    require(proof["grant"] == grant and proof["command_id"] == receipt["id"]
            and proof["fingerprint"] == fingerprint and proof["receipt_digest"] == digest(receipt)
            and hex_string(proof["guard"]) and proof["guard"] == origin.get("release_guard")
            and origin["resource"] == DESKTOP_RESOURCE and proof["phase"] == receipt["evidence"]["phase"]
            and proof["method"] in ("observed", "release_only")
            and proof["clock"] == "node.perf_counter_ns" and number(proof["closed_at_ns"], 1),
            "review.invalid_release_witness")
    times = (proof["signal_ns"], proof["cancel_started_ns"], proof["release_observed_ns"], proof["closed_ns"])
    require(all(number(t, 1) for t in times) and times == tuple(sorted(times)), "review.invalid_release_witness")


def read_witness(db, grant, fingerprint, receipt, origin):
    if not origin or not origin.get("release_guard"):
        return None
    if not db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='release_witnesses'").fetchone():
        return None
    row = db.execute("SELECT evidence FROM release_witnesses WHERE id=?", (receipt["id"],)).fetchone()
    if not row:
        return None
    proof = json.loads(row[0])
    check_witness(proof, grant, fingerprint, receipt, origin)
    return proof
