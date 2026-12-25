"""A process that still holds a lane gets lane_in_use instead of a long zenoh_open timeout."""

from types import SimpleNamespace

import pytest

from runtime.transport import zenoh_link as link
from runtime.host_execution.assigned_channel import opening_reason


class Session:
    closed = False

    def close(self):
        self.closed = True


def _requester(monkeypatch, opened):
    def fake_open(*args, **kwargs):
        opened.append(args[:2])
        return Session()

    monkeypatch.setattr(link, "_open", fake_open)
    monkeypatch.setattr(link, "_Peer", lambda session, host: SimpleNamespace(verify=lambda: None, close=lambda: None))
    monkeypatch.setattr(link.Requester, "_monitor", lambda self: None)

    class Probe:
        def __init__(self):
            self.matching_status = SimpleNamespace(matching=True)

        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

    monkeypatch.setattr(Session, "declare_querier", lambda self, key: Probe(), raising=False)
    return lambda port=7001: link.Requester("10.0.0.5", port, "a" * 32, {}, "trust")


def test_second_open_of_a_held_lane_names_the_cause_and_a_closed_lane_reopens(monkeypatch):
    opened = []
    make = _requester(monkeypatch, opened)
    monkeypatch.setattr(link, "sleep", lambda s: None)
    clock = iter(range(0, 100))
    monkeypatch.setattr(link, "monotonic", lambda: next(clock))
    first = make()
    other = make(7002)
    with pytest.raises(link.LinkError, match="lane_in_use"):
        make()
    assert opened == [("10.0.0.5", 7001), ("10.0.0.5", 7002)]
    first.close()
    again = make()
    assert opened[-1] == ("10.0.0.5", 7001)
    for item in (again, other):
        item.close()
    assert opening_reason("lane_in_use") == "lane_in_use"


def test_failed_open_releases_the_lane(monkeypatch):
    opened = []
    make = _requester(monkeypatch, opened)

    def failing(*args, **kwargs):
        raise link.LinkError("zenoh_open")

    monkeypatch.setattr(link, "_open", failing)
    with pytest.raises(link.LinkError, match="zenoh_open"):
        make()
    monkeypatch.setattr(link, "_open", lambda *a, **k: Session())
    make().close()


def test_a_close_that_times_out_keeps_the_reason_of_the_lost_link(monkeypatch):
    make = _requester(monkeypatch, [])

    def close(self):
        raise link._lib().ZError("close operation timed out!")

    monkeypatch.setattr(Session, "close", close)
    lost = make()

    def verify():
        raise link.LinkError("disconnected")

    lost.peer.verify = verify
    with pytest.raises(link.LinkError, match="disconnected"):
        lost.exchange(b"{}", 1, None, limit=100)
    assert lost.closed
    make().closed = True  # the lane is free again


def test_an_owner_survives_a_close_that_times_out(monkeypatch):
    def late(*args):
        raise link._lib().ZError("close operation timed out!")

    monkeypatch.setattr(link, "_open", lambda *a, **k: SimpleNamespace(
        close=late, declare_queryable=lambda key, handler: SimpleNamespace(undeclare=late)))
    monkeypatch.setattr(link, "_Peer", lambda session, client: SimpleNamespace(close=lambda: None))
    link.Responder(None, 7001, "a" * 32, {}, "trust", client=None, limit=10).close()
