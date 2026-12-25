"""A paired caller discovers current application windows without specifying a prior process or action plan."""

from contextlib import ExitStack
from dataclasses import asdict
from types import SimpleNamespace

import pytest

from runtime.host_execution import window_console, window_service, window_route
from runtime.host_execution.protocol import DESKTOP_RESOURCE, Refused, invoke, window_instance
from runtime.host_execution.window_access import LANES
from runtime.host_execution.window_port import WindowResource, find_windows
from runtime.host_execution.window_actions import CLICK, FOCUS


def test_window_catalog_needs_no_previous_handle_or_session(monkeypatch):
    node, slot = "bench", "assigned-window"
    binding = SimpleNamespace(node=node)
    owner = SimpleNamespace(binding=binding, pairing="d" * 64)
    route = window_route.ResidentWindow(owner, DESKTOP_RESOURCE)
    sent, closed = [], []

    def discover(journal, fields, *, pairing):
        assert pairing == owner.pairing and fields == dict(node=node, slot=slot, executable="Meter.exe")
        return rows

    def channel(self, lane):
        send = window_service._session(stack, owner, lane, contact=None)
        connection = SimpleNamespace(exchange=lambda body, *a: send(body), close=lambda: closed.append(lane))
        invoke(connection, "window.bind", lane=lane, pairing=owner.pairing, purpose="run")
        sent.append(lane)
        return connection

    monkeypatch.setattr(window_route.ResidentWindow, "channel", channel)
    monkeypatch.setattr("runtime.host_execution.window_catalog.discover", discover)
    monkeypatch.setattr(window_console, "journal_directory", lambda: None)
    with ExitStack() as stack:
        rows = []
        for executable in ("", "*.exe", "../Meter.exe", "C:\\Meter.exe", "Meter.exe /x", "cmd.exe:run.exe"):
            with pytest.raises(Refused, match="invalid_executable"):
                find_windows(route, executable=executable)
        assert not sent
        assert find_windows(route, executable="Meter.exe") == ()
        resource = WindowResource(node, slot, window_instance(node, slot, 123, 12345), 300, 240,
                                  (FOCUS, CLICK), "b" * 64)
        rows.append(dict(title="private title", pid=123, created_at=12345, native_id=55, foreground=True,
                         window_class="meter", resource=asdict(resource)))
        found, = find_windows(route, executable="Meter.exe")
        assert found.resource == resource and found.pid == 123 and found.native_id == 55
        assert found.title == "private title" and found.title not in repr(found)
        rows.append(dict(rows[0], native_id=66, foreground=False))
        assert len(find_windows(route, executable="Meter.exe")) == 2
        rows[1]["native_id"] = 55
        with pytest.raises(Refused, match="invalid_catalog"):
            find_windows(route, executable="Meter.exe")
        rows.pop()
        rows[0]["created_at"] += 1
        with pytest.raises(Refused, match="assignment_changed"):
            find_windows(route, executable="Meter.exe")
        assert sent == closed == ["control"] * 5
        for lane in set(LANES) - {"control"}:
            with pytest.raises(Refused):
                invoke(channel(route, lane), "window.find", node=node, slot=slot, executable="Meter.exe")


def test_dynamic_installation_leaves_instance_and_size_to_the_live_selection(monkeypatch):
    from runtime.host_execution import application
    from runtime.program.placement import PlacementError

    profile = dict(application=dict(node="host", placement="server"),
                   capture=dict(node="bench", source="assigned-window"),
                   recognition=dict(mode="embedded"),
                   executor=dict(node="bench", resource=DESKTOP_RESOURCE))
    client = SimpleNamespace(node="bench", id="a" * 32, check_mapping=lambda entries: None)
    monkeypatch.setattr(application.Client, "resolve", lambda _: client)
    monkeypatch.setattr(window_route, "window_route", lambda *a, **k: object())
    settings = dict(node="host", windows=dict(bench=dict(backend="hid", installation={})))
    assert application.window_installation(profile, settings).spec == {"backend": "hid"}
    assert application.assigned_window(profile, settings, access="input", from_session=True)[2] == {"backend": "hid"}
    with pytest.raises(PlacementError, match="invalid_window"):
        application.assigned_window(profile, settings, access="input")
