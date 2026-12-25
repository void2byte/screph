"""A management session can adjudicate evidence. It can never create or repeat an effect."""

from contextlib import closing
import json
from pathlib import Path
import shutil
import sqlite3
import subprocess
import sys
from zipfile import ZipFile

import pytest

from runtime.host_execution.ledger import Ledger, journal_directory
from runtime.host_execution.protocol import Interrupted, Refused, invoke
from runtime.host_execution.reconcile import Operator, decision, main, prepare_assignment, receiver_evidence
from runtime.host_execution.review_node import ReviewService
from runtime.host_execution.review_policy import POLICY
from runtime.host_execution.testing import RecordingDrag, connect
from tests.test_runtime_host_execution import issue, node


class Management:
    def __init__(self, directory):
        self.service = ReviewService(directory)

    def exchange(self, request, timeout, stop):
        self.last = request
        return self.service.exchange(request)


def assigned(root, *, directory=None, resource="fixture.pointer", permission="reconcile", user="operator"):
    directory = directory or root
    client = root / user
    prepare_assignment(client, node="workcell", resource=resource, operator=user,
                       permission=permission, duration_s=300)
    (directory / POLICY).write_bytes((client / POLICY).read_bytes())
    return Operator(client / "operator.json")


def completed(directory, *, device=None):
    owner = node(directory, device=device)
    with connect(owner) as link:
        cmd = issue(link)
        receipt = link.executor.submit(cmd)
        assert receipt.status == "completed"
        grant = link.executor.grant.identity
    return grant, owner.device


def receiver(row, result="effect_confirmed"):
    return dict(command_id=row["command_id"], outcome=result, reference="reading.3",
                **{k: row["origin"][k] for k in ("node", "resource", "instance_id")})


def propose(row, result="effect_confirmed"):
    proof = receiver_evidence(row, receiver(row, result), result)
    return decision(row, outcome=result, reason="workcell.readback", evidence=proof)


def test_close_once_after_independent_review_preserves_receipt_and_requires_fresh_lease(tmp_path):
    actor = assigned(tmp_path)
    channel = Management(tmp_path)
    owner = node(tmp_path)
    with connect(owner) as link:
        cmd = issue(link)
        assert link.executor.submit(cmd).status == "completed"
        with pytest.raises(Refused, match="resource_busy"):
            actor.exchange(channel, "pending", {})
        with pytest.raises(Refused, match="control_only"):
            invoke(link.executor._control, "decide", grant=link.executor.grant.identity)
    saved = Ledger.inspect(tmp_path, owner.device.resource, "cmd")
    row = actor.exchange(channel, "pending", {})
    assert row["grant"] == saved["grant"] and row["receipt"] == saved["receipt"]
    assert row["origin"]["operation"] == cmd.decision.operation and row["origin"]["frame_id"] == cmd.frame.frame_id
    assert row["owner_closed_at_ns"] and not row["blockers"]
    proposal = propose(row)
    for field, value, reason in (("revision", "0" * 64, "stale"), ("fingerprint", "f" * 64, "fingerprint_changed"),
                                 ("command_id", "other", "command_not_found"), ("grant", "f" * 64, "command_not_found"),
                                 ("evidence", dict(proposal["evidence"], instance_id="other"), "wrong_instance")):
        with pytest.raises(Refused, match=reason):
            actor.exchange(channel, "decide", dict(proposal, **{field: value}))
    # A new owner may open without clearing the old receipt.
    node(tmp_path).close()
    # The first response can be lost. Repeating only the identical signed finding gets the original record.
    answer = actor.exchange(channel, "decide", proposal)
    assert answer["settled"] and answer["decision"]["operator"] == "operator"
    assert actor.exchange(Management(tmp_path), "decide", proposal) == answer
    with pytest.raises(Refused, match="conflict"):
        actor.exchange(channel, "decide", propose(row, "no_effect"))
    assert actor.exchange(channel, "pending", {}) is None
    assert Ledger.inspect(tmp_path, owner.device.resource, "cmd") == dict(saved, settled=True)
    with connect(node(tmp_path)) as new:
        assert new.executor.grant.identity != row["grant"] and new.read_next(1).frame_ref != cmd.frame
    assert len(owner.device.calls) == 1


def test_approval_is_separate_from_session_and_is_rechecked_for_each_request(tmp_path, monkeypatch):
    _, device = completed(tmp_path)
    channel = Management(tmp_path)
    with pytest.raises(Refused, match="not_authorized"):
        invoke(channel, "pending")
    reader = assigned(tmp_path, permission="inspect", user="reader")
    row = reader.exchange(channel, "pending", {})
    with pytest.raises(Refused, match="not_authorized"):
        reader.exchange(channel, "decide", propose(row))
    actor = assigned(tmp_path)
    with pytest.raises(Refused, match="not_authorized"):
        reader.exchange(channel, "pending", {})
    actor.exchange(channel, "pending", {})
    replay = channel.last
    from runtime.host_execution.protocol import read
    assert read(channel.service.exchange(replay))["error"] == "review.not_authorized"
    monkeypatch.setattr("runtime.host_execution.review_policy.time", lambda: actor.policy.expires_at)
    with pytest.raises(Refused, match="authorization_expired"):
        actor.exchange(channel, "pending", {})
    assert not Ledger.inspect(tmp_path, device.resource, "cmd")["settled"]


def test_frame_finding_requires_same_instance_and_a_later_observation(tmp_path):
    completed(tmp_path)
    actor = assigned(tmp_path)
    channel = Management(tmp_path)
    row = actor.exchange(channel, "pending", {})
    source = row["origin"]
    boundary = row["receipt"]["evidence"]["boundary_ns"]
    proof = dict(kind="frame", reference="other.run", frame_id="independent.2",
                 artifact_sha256="f" * 64, captured_at_ns=boundary + 1, xxh3_128="2" * 32,
                 **{k: source[k] for k in ("node", "slot", "clock", "timestamp_origin", "instance_id")})
    request = decision(row, outcome="no_effect", reason="view.absent", evidence=proof)
    for changes in (dict(node="other"), dict(clock="host"), dict(frame_id=source["frame_id"]),
                    dict(instance_id="replaced"), dict(captured_at_ns=boundary), dict(slot="other")):
        with pytest.raises(Refused):
            actor.exchange(channel, "decide", dict(request, evidence=dict(proof, **changes)))
    answer = actor.exchange(channel, "decide", request)
    assert answer["settled"] and answer["decision"]["request"]["outcome"] == "no_effect"
    owner = node(tmp_path)
    with connect(owner):
        assert not owner.device.calls


@pytest.mark.parametrize("phase", ["reserved", "applying"])
def test_crash_cannot_be_cleared_even_if_an_operator_claims_success(tmp_path, phase):
    child = """
import os, sys
from pathlib import Path
from tests.test_runtime_host_execution import RecordingDrag, connect, issue, node
class Quit(RecordingDrag):
    def perform(self, operation, arguments, binding, checkpoint):
        if sys.argv[2] == "applying":
            checkpoint("applying")
        os._exit(73)
with connect(node(Path(sys.argv[1]), device=Quit())) as link:
    link.executor.submit(issue(link))
"""
    assert subprocess.run([sys.executable, "-B", "-c", child, str(tmp_path), phase], timeout=40).returncode == 73
    actor = assigned(tmp_path)
    channel = Management(tmp_path)
    row = actor.exchange(channel, "pending", {})
    assert row["receipt"]["evidence"]["phase"] == phase
    assert row["blockers"] == ["review.owner_unconfirmed", "review.release_unknown"]
    with pytest.raises(Refused, match="owner_unconfirmed"):
        actor.exchange(channel, "decide", propose(dict(row, blockers=[])))
    # A new owner may open without clearing the old receipt.
    node(tmp_path).close()


def test_unknown_hardware_release_blocks_review_after_normal_shutdown(tmp_path):
    class Lost(RecordingDrag):
        def perform(self, operation, arguments, binding, checkpoint):
            checkpoint("applying")
            raise Interrupted("device.disconnected", "applying", "unknown")

    with connect(node(tmp_path, device=Lost())) as link:
        assert link.executor.submit(issue(link)).status == "unknown"
    actor = assigned(tmp_path)
    channel = Management(tmp_path)
    row = actor.exchange(channel, "pending", {})
    assert row["owner_closed_at_ns"] and row["blockers"] == ["review.release_unknown"]
    assert row["stop_report"]["cancellation"] == "returned"
    assert row["stop_report"]["release"] == "unknown" and row["stop_report"]["release_observed_ns"] is None
    with pytest.raises(Refused, match="release_unknown"):
        actor.exchange(channel, "decide", propose(dict(row, blockers=[])))


def test_cancel_failure_leaves_confirmation_with_resource_owner(tmp_path):
    class BadCancel(RecordingDrag):
        def cancel(self):
            raise RuntimeError("unavailable")

        def close(self):
            pass

    with pytest.raises(Refused):
        completed(tmp_path, device=BadCancel())
    actor = assigned(tmp_path)
    row = actor.exchange(Management(tmp_path), "pending", {})
    assert row["receipt"]["evidence"]["release"] == "confirmed"
    assert row["stop_report"]["cancellation"] == "failed"
    assert row["needs"] == "resource_owner" and row["blockers"] == ["review.owner_unconfirmed"]
    assert row["evidence_types"] == []


def test_failed_settlement_transaction_does_not_publish_a_decision(tmp_path):
    grant, device = completed(tmp_path)
    actor = assigned(tmp_path)
    channel = Management(tmp_path)
    row = actor.exchange(channel, "pending", {})
    path, = tmp_path.glob("*.sqlite3")
    with closing(sqlite3.connect(path)) as db:
        db.execute("CREATE TRIGGER reject_update BEFORE UPDATE OF settled ON commands "
                   "BEGIN SELECT RAISE(ABORT, 'stop'); END")
    with pytest.raises(Refused, match="execution.node_error"):
        actor.exchange(channel, "decide", propose(row))
    same = actor.exchange(channel, "inspect", dict(grant=grant, command_id="cmd"))
    assert same == row and same["decision"] is None and not same["settled"]
    assert len(device.calls) == 1


def test_postcondition_owned_by_a_device_cannot_be_settled_using_pixels_only(tmp_path):
    from tests.test_runtime_host_execution import CheckedDevice

    with connect(node(tmp_path, device=CheckedDevice())) as link:
        cmd = issue(link)
        assert not link.executor.condition(cmd.decision.operation, cmd.frame)
        assert link.executor.submit(cmd).status == "completed"
    actor = assigned(tmp_path)
    channel = Management(tmp_path)
    row = actor.exchange(channel, "pending", {})
    assert row["evidence_types"] == ["receiver"]
    proof = dict(kind="frame", reference="other.run", frame_id="independent.2",
                 artifact_sha256="e" * 64, xxh3_128="2" * 32, captured_at_ns=500,
                 **{k: row["origin"][k] for k in ("node", "slot", "clock", "timestamp_origin", "instance_id")})
    with pytest.raises(Refused, match="receiver_required"):
        actor.exchange(channel, "decide", dict(propose(row), evidence=proof))
    with pytest.raises(Refused, match="wrong_receiver_receipt"):
        actor.exchange(channel, "decide", dict(propose(row), outcome="no_effect"))
    assert actor.exchange(channel, "decide", propose(row))["settled"]


def test_lost_confirmation_reply_is_discoverable_without_a_second_decision(tmp_path):
    with connect(node(tmp_path)) as link:
        cmd = issue(link)
        link.executor.submit(cmd)
        link.executor.confirm(cmd, link.read_next(1).frame_ref)
        ref = dict(command_id=cmd.command_id, grant=link.executor.grant.identity)
    actor = assigned(tmp_path)
    channel = Management(tmp_path)
    assert actor.exchange(channel, "pending", {}) is None
    row = actor.exchange(channel, "inspect", ref)
    assert row["settled"] and row["decision"] is None and row["receipt"]["status"] == "completed"
    with pytest.raises(Refused, match="already_settled"):
        actor.exchange(channel, "decide", propose(dict(row, settled=False)))


def test_operator_cli_uses_only_the_extracted_management_process(tmp_path, monkeypatch, capsys):
    import zenoh
    import xxhash
    from scripts.dev.build_executor_node import build

    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "owner"))
    root = journal_directory()
    grant, device = completed(root, device=RecordingDrag("desktop.pointer"))
    assigned(tmp_path, directory=root, resource=device.resource)
    install = tmp_path / "kit"
    archive = tmp_path / "window.zip"
    build(archive, window=True)
    with ZipFile(archive) as kit:
        manifest = json.loads(kit.read("window-node.json"))
        assert "cryptography>=42" in manifest["requires"]
        assert "defusedxml>=0.7.1" in manifest["requires"]
        assert "runtime/host_execution/practice_retirement.py" not in manifest["files"]
        private = ("operator.json", POLICY, "/reconcile.py", "/authorize_practice_retirement.py", "practice-retirement.json")
        assert not any(name.endswith(private) for name in kit.namelist())
        kit.extractall(install)
    for package in (zenoh, xxhash):
        shutil.copytree(Path(package.__file__).parent, install / package.__name__)
    # Remove the worker, camera and device files. A review has no dependency on opening them.
    for module in ("window_device", "owner", "bridge"):
        (install / "runtime/host_execution" / (module + ".py")).unlink()
    route = dict(root=str(install), python=sys.executable, driver="hardware")
    settings = tmp_path / "settings.json"
    settings.write_text(json.dumps(dict(runtime=dict(node="workcell", windows={"workcell": dict(installation=route)}))))
    common = ["--settings", str(settings), "--operator-file", str(tmp_path / "operator/operator.json")]

    def call(op, *args):
        result = main([op, *common, *args])
        value = json.loads(capsys.readouterr().out)
        assert result == 0, value
        return value

    current = call("pending")
    row = current["result"]
    assert row["grant"] == grant and not row["settled"]
    snapshot, proof = tmp_path / "record.json", tmp_path / "evidence.json"
    snapshot.write_text(json.dumps(current))
    proof.write_text(json.dumps(receiver(row)))
    answer = call("decide", "--snapshot", str(snapshot), "--receiver", str(proof),
                  "--reason", "fixture.seen", "--outcome", "effect_confirmed")
    assert answer["result"]["settled"] and len(device.calls) == 1
    assert call("inspect", "--command-id", "cmd", "--grant", grant) == answer
    assert Ledger.inspect(root, device.resource, "cmd")["settled"]
