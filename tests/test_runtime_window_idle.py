"""A live control lane, not commands or diagnostic traffic, owns the window lease."""

from contextlib import ExitStack
from multiprocessing import Pipe
from queue import Queue
from threading import Thread
from types import SimpleNamespace

import pytest

from runtime.host_execution import bridge
from runtime.host_execution.liveness import Watchdog
from runtime.host_execution.protocol import Refused, invoke
from runtime.host_execution.testing import LocalLane, PeerLane, offer
from tests.test_runtime_host_execution import node


def test_silent_command_lane_can_finish_after_idle_without_a_second_open_or_input(tmp_path, monkeypatch):
    # Production relay, bound OS pipes and TLS. Shorten only the test responder's idle interval.
    owner = node(tmp_path)
    local, remote = Pipe()
    monkeypatch.setattr(bridge, "worker_connection", lambda *args: remote)
    monkeypatch.setattr(bridge, "relay_connection", lambda *args: local)
    monkeypatch.setattr(bridge, "require_console", lambda pid: None)
    contact = bridge.WorkerContact()
    checks = Queue()

    def active():
        ok = contact.active()
        checks.put(ok)
        return ok

    with ExitStack() as stack:
        stack.callback(owner.close)
        worker = Thread(target=bridge._service, args=(owner, "commands", dict(ticket="", pid=123)), daemon=True)
        worker.start()
        stack.callback(worker.join, 3)
        stack.callback(local.close)
        handler = bridge.relay(stack, "commands", "window", None, contact=contact)
        assert not contact.active()
        lane = PeerLane(offer(stack, handler, idle=.5, active_lease=active))
        stack.callback(lane.close)
        invoke(lane, "prepare")
        grant = invoke(lane, "open", run=owner.grant.run, release=owner.grant.release, binding=owner.binding.digest)
        assert grant["generation"] == owner.grant.generation
        pulse = LocalLane(owner, "control")
        invoke(pulse, "pulse", grant=owner.grant.identity, serial=1)
        assert checks.get(timeout=3)
        invoke(pulse, "pulse", grant=owner.grant.identity, serial=2)
        assert checks.get(timeout=3)
        assert not owner.device.calls and not owner.watch.stopped.is_set()
        assert invoke(pulse, "stop", grant=owner.grant.identity, cause="finished") == "revoked"
        assert invoke(lane, "end", grant=owner.grant.identity) == "ended"
        assert owner.watch.report(owner.grant.identity)["reason"] == "execution.finished"
        assert not owner.device.calls


def test_worker_idle_probe_never_renews_a_grant_or_becomes_a_capture(monkeypatch):
    now = [100]
    from runtime.host_execution.liveness import ControlLoss
    loss = ControlLoss("window.operator_active", now[0])
    watch = Watchdog(15, lambda: None, now=lambda: now[0], interlock=lambda: loss, pausable=True)
    owner = SimpleNamespace(watch=watch)
    monkeypatch.setattr(bridge, "require_console", lambda pid: None)
    outputs = []
    polls = iter((False, True, True, True))
    messages = iter((bridge._CHECK_LEASE, b"actual-frame-request", bridge._CHECK_LEASE))
    pipe = SimpleNamespace(poll=lambda timeout: next(polls), recv_bytes=lambda limit: next(messages),
                           send_bytes=outputs.append)
    try:
        watch.check(1)
        now[0] = 114
        assert bridge._read_bound(pipe, owner, 128) == b"actual-frame-request"
        assert outputs == [bridge._LEASE_ACTIVE]
        now[0] = 115
        with pytest.raises(Refused, match="lease_expired"):
            bridge._read_bound(pipe, owner, 128)
        report = watch.report("grant")
        assert report["last_contact_ns"] == 100 and report["deadline_ns"] == 115
        assert outputs == [bridge._LEASE_ACTIVE]
    finally:
        watch.close()


def test_idle_probe_is_local_only_and_requires_a_responsive_worker():
    contact = bridge.WorkerContact()
    with ExitStack() as stack:
        for lane in ("frames", "commands", "control"):
            handle = bridge.relay(stack, lane, "window", None, contact=contact)
            with pytest.raises(Refused, match="invalid_message"):
                handle(bridge._CHECK_LEASE)
    assert not contact.active()
    contact.bind(SimpleNamespace(send_bytes=lambda _: None, poll=lambda _: False))
    assert not contact.active()
    with pytest.raises(Refused, match="execution.route"):
        contact.bind(object())
