"""An exit observer can release a control. Only the independent reviewer can settle the effect."""

import json
from types import SimpleNamespace

import pytest

from runtime.host_execution.ledger import Ledger, _review_transaction
from runtime.host_execution.protocol import DESKTOP_RESOURCE, Grant, Refused, outcome
from runtime.host_execution.release_witness import after_exit, binding
from runtime.host_execution.window_guard import WindowGuard
from runtime.host_execution.liveness import ControlLoss
from tests.test_runtime_reconciliation import Management, assigned, propose

TICKET = "c" * 64


def interrupted(path, phase="applying"):
    grant = Grant("one", "test.1", "f" * 64, DESKTOP_RESOURCE, "1" * 32, ("drag",), (), 100)
    ledger = Ledger(path, DESKTOP_RESOURCE)
    origin = dict(node="workcell", resource=grant.resource, operation="drag", run_id="one",
                  binding=grant.binding, instance_id="surface", release=grant.release,
                  release_guard=binding(grant.identity, TICKET), condition_required=False)
    receipt = outcome("cmd", "unknown", phase, 0, "execution.interrupted", release="unknown")
    ledger.insert(grant.identity, "d" * 64, receipt, settled=False, origin=origin)
    ledger.close()
    return grant, receipt


@pytest.mark.parametrize("phase,send", [("applying", True), ("moving", False), ("reserved", False)])
def test_exit_is_proof_for_review_only(tmp_path, phase, send):
    grant, receipt = interrupted(tmp_path, phase)
    actor = assigned(tmp_path, resource=grant.resource)
    channel = Management(tmp_path)
    assert actor.exchange(channel, "pending", {})["needs"] == "resource_owner"
    calls = []

    def neutralize(release):
        calls.append(release)
        return 12

    proof = after_exit(tmp_path, grant, TICKET, 10, neutralize, now=iter((11, 13)).__next__)
    assert proof["phase"] == phase and proof["release_observed_ns"] == 12
    with pytest.raises(Refused, match="already_observed"):
        after_exit(tmp_path, grant, TICKET, 14, neutralize)
    assert calls == [send]
    Ledger(tmp_path, grant.resource).close()
    pending = actor.exchange(channel, "pending", {})
    assert pending["release_witness"] == proof and pending["needs"] == "operator"
    assert not pending["settled"] and not pending["owner_closed_at_ns"] and pending["stop_report"] is None
    assert pending["receipt"] == receipt and pending["evidence_types"] == ["receiver"]
    decision = actor.exchange(channel, "decide", propose(pending, "no_effect"))
    assert decision["settled"] and decision["receipt"] == receipt and decision["release_witness"] == proof
    Ledger(tmp_path, grant.resource).close()


def test_unbound_observer_failed_release_and_changed_proof_fail_closed(tmp_path):
    grant, _ = interrupted(tmp_path)
    actor = assigned(tmp_path, resource=grant.resource)
    channel = Management(tmp_path)
    with pytest.raises(Refused, match="wrong_exit_owner"):
        after_exit(tmp_path, grant, "b" * 64, 10, lambda _: pytest.fail("unbound"))
    calls = []

    def failed(send):
        calls.append(send)
        raise Refused("execution.resource_busy")

    with pytest.raises(Refused, match="resource_busy"):
        after_exit(tmp_path, grant, TICKET, 10, failed)
    assert calls == [True]
    assert actor.exchange(channel, "pending", {})["needs"] == "resource_owner"
    proof = after_exit(tmp_path, grant, TICKET, 10, lambda _: 12, now=iter((11, 13)).__next__)
    with _review_transaction(tmp_path, grant.resource) as db:
        db.execute("UPDATE release_witnesses SET evidence=?", (json.dumps(dict(proof, command_id="other")),))
    with pytest.raises(Refused, match="invalid_release_witness"):
        actor.exchange(channel, "pending", {})
    Ledger(tmp_path, grant.resource).close()


def test_pinned_observer_never_opens_a_substitute_device(monkeypatch):
    from screph_input.windows_native import faker_input_transport as native
    from tests.test_input_faker_cleanup_ownership import Api

    monkeypatch.setattr(native, "_worker_collection", None)
    native.pin_worker_collection(native.collection_digest("SYNTHETIC-FAKER"))
    api = Api()
    device = native.FakerInputTransport(api)
    device.open()
    device.close(send_release=False)
    assert not api.live and not api.reports
    for paths in (["other"], ["synthetic-faker", "other"]):
        api.enumerate_control_paths = lambda: paths
        with pytest.raises(native.FakerInputError, match="Assigned control"):
            device.open()
    assert api.opened == 1 and not api.reports


def test_external_motion_is_a_veto_even_during_an_owned_drag(monkeypatch):
    from screph_input.input_devices.pause import InputPauseController
    from screph_input.input_devices import desktop

    for name in ("foreground_identity", "input_activity", "window_identity"):
        monkeypatch.setattr(desktop, name, lambda *_: 77)
    guard = WindowGuard(77, "faker_input", "window")
    pause = InputPauseController()
    guard.observe_pause(pause)
    loss = ControlLoss("window.operator_active", 45)
    guard.observer = SimpleNamespace(loss=lambda: loss)
    with pause.cursor_motion():
        assert guard.control_loss() == loss
        with pytest.raises(Refused, match="operator_active"):
            guard.require_control()
