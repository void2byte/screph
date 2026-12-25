"""Paired resident window access. A health check never creates a window or an input lease."""

from contextlib import ExitStack, closing, contextmanager
from dataclasses import replace
import json
import sys
from threading import Event, Thread
from types import SimpleNamespace

import pytest

from runtime.transport import zenoh_link as link
from runtime.host_capture.protocol import CaptureError
from runtime.host_execution import bridge, window_service as service
from runtime.host_execution.protocol import Refused, invoke
from runtime.host_execution.window_access import Binding, LANES, WindowAccess, pair, prepare
from runtime.host_execution.window_port import InputState, WindowConnectError, WindowResource, input_probe
from runtime.host_execution.window_route import ResidentWindow


def test_presentation_remains_owned_by_the_program_between_worker_connections(monkeypatch, tmp_path):
    from runtime.host_execution import ledger, window_resource_node
    from screph_input import safety_presentation

    opened = []

    class Presentation:
        def __init__(self, *, stop, label):
            self.stop, self.label = stop, label
            self.closed = False
            self.children = 0

        def __enter__(self):
            opened.append(self)
            return self

        def __exit__(self, *exc):
            self.closed = True

        def bind_window(self, hwnd, pid):
            return (hwnd, pid) == (42, 17)

        def set_phase(self, label):
            self.label = label

        @contextmanager
        def child_environment(self):
            self.children += 1
            yield {"connection": "fixture"}

    monkeypatch.setattr(safety_presentation, "SupervisedInputPresentation", Presentation)
    monkeypatch.setattr(ledger, "journal_directory", lambda: tmp_path)
    monkeypatch.setattr(window_resource_node, "mount", lambda *a, **k: SimpleNamespace(
        endpoint=SimpleNamespace(access=k["release"]), check_live=lambda: None,
        surface=SimpleNamespace(hwnd=42), pid=17))
    presentation = service.ResidentWindowPresentation()
    first = dict(presentation_run="program", node="node", owner_pairing="peer", release="input")
    try:
        with presentation.worker(first) as environment:
            assert environment == {"connection": "fixture"}
            assert opened[0].label.endswith("подготовка ввода")
        assert opened[0].closed, "the overlay never outlives its lease"
        with presentation.worker(dict(first, release="focus")):
            assert opened[1].label.endswith("восстанавливаю фокус приложения")
        with presentation.worker(first):
            assert opened[2].label.endswith("восстановление связи")
        assert len(opened) == 3 and all(p.closed and p.children == 1 for p in opened)
        opened[2].stop()
        with pytest.raises(CaptureError, match="execution.stopped"), presentation.worker(first):
            pytest.fail("STOP cannot open another worker in this program")
        with presentation.worker(dict(first, presentation_run="next")):
            assert len(opened) == 4 and not opened[3].closed
    finally:
        presentation.close()
    assert opened[-1].closed


@pytest.fixture
def paired(tmp_path):
    ports = set()
    while len(ports) < 3:
        ports.add(link.free_port(link.LOOPBACK))
    binding = Binding("client-a", "warp", link.LOOPBACK, link.LOOPBACK, *ports)
    owner, caller = tmp_path / "owner", tmp_path / "caller"
    prepare(owner, binding, owner=True)
    prepare(caller, binding, owner=False)
    for folder in (owner, caller):
        public = json.loads((folder / "public.json").read_bytes())
        assert set(public) == {"owner", "schema", "kit", "binding", "certificate"}
        with pytest.raises(Refused, match="wrong_peer"):
            pair(folder, folder / "public.json")
    pair(owner, caller / "public.json")
    pair(caller, owner / "public.json")
    with pytest.raises(Refused, match="invalid_access"):
        WindowAccess.load(owner / "access.bin", owner=False)
    assert not any(tmp_path.glob("*/pending.bin"))
    return (WindowAccess.load(owner / "access.bin", owner=True),
            WindowAccess.load(caller / "access.bin", owner=False))


@pytest.mark.parametrize("advertised", [False, True])
def test_presentation_is_selected_on_the_bound_frames_lane_before_prepare(paired, monkeypatch, advertised):
    from runtime.host_execution import window_route
    from runtime.host_execution.protocol import DESKTOP_RESOURCE, respond

    owner, caller = paired
    prepared = []
    closed = []
    lanes = iter(("commands", "control", "frames"))

    class Channel:
        def __init__(self, *args, **kwargs):
            self.name = next(lanes)
            host = object() if advertised and self.name == "frames" else None
            self.dispatch = service._session(None, owner, self.name, contact=None, presentation=host)

        def exchange(self, request, timeout, stop):
            return self.dispatch(request)

        def close(self):
            closed.append(self.name)

    def relay(stack, lane, endpoint, validate, *args, **kwargs):
        def handle(op, fields):
            assert op == "prepare"
            if lane != "frames":
                return {"pid": 1 if lane == "commands" else 2, "ticket": ("1" if lane == "commands" else "2") * 32}
            prepared.append(validate(fields))
            raise Refused("test.before_open")

        return lambda body: respond(body, handle)

    monkeypatch.setattr(service, "AssignedChannel", Channel)
    monkeypatch.setattr(bridge, "relay", relay)
    route = ResidentWindow(caller, DESKTOP_RESOURCE)
    ref = WindowResource("client-a", "left", "a" * 64, 5, 4, ("gui.click",), "b" * 64)
    with pytest.raises(Refused, match="test.before_open"):
        window_route.open_window(route, "a" * 32, ref.select("input"), presentation_run="program")
    assert len(prepared) == 1
    assert prepared[0].get("presentation_run") == ("program" if advertised else None)
    assert prepared[0]["run"] == "a" * 32
    assert closed == ["frames", "control", "commands"]


def test_process_review_is_separate_from_desktop_and_never_opens_a_worker(paired, tmp_path, monkeypatch):
    from runtime.host_execution.ledger import Ledger, journal_directory
    from runtime.host_execution.protocol import PROCESS_RESOURCE
    from runtime.host_execution.reconcile import Operator, management_channel, prepare_assignment
    from runtime.host_execution.review_policy import POLICY

    owner, caller = paired
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    root = journal_directory()
    with closing(Ledger(root, PROCESS_RESOURCE)):
        pass
    key = tmp_path / "process-review"
    prepare_assignment(key, node=owner.binding.node, resource=PROCESS_RESOURCE, operator="operator",
                       permission="inspect", duration_s=60)
    (key / POLICY).replace(root / POLICY)
    actor = Operator(key / "operator.json")
    monkeypatch.setattr(bridge, "relay", lambda *a, **k: pytest.fail("unexpected worker"))
    with ExitStack() as stack:
        def connect(access, lane, *, purpose, address=None):
            exchange = service._session(stack, owner, lane, contact=bridge.WorkerContact())
            channel = type("Local", (), {"exchange": lambda self, body, timeout, stop: exchange(body),
                                         "close": lambda self: None})()
            invoke(channel, "window.bind", lane=lane, pairing=access.pairing, purpose=purpose)
            return channel

        monkeypatch.setattr(service, "connect", connect)
        with management_channel(ResidentWindow(caller, PROCESS_RESOURCE), actor.policy) as channel:
            assert actor.exchange(channel, "pending", {}) is None
            with pytest.raises(Refused, match="not_authorized"):
                actor.exchange(channel, "decide", {})
        with pytest.raises(Refused, match="wrong_resource"):
            actor.exchange(connect(caller, "control", purpose="review"), "pending", {})
        with pytest.raises(Refused, match="invalid_purpose"):
            connect(caller, "commands", purpose="process-review")


def test_check_owner_reports_missing_input_package_without_private_paths(monkeypatch, capsys):
    from types import SimpleNamespace
    from screph_input import backend_qualification

    monkeypatch.setattr(service, "check_owner", lambda _: SimpleNamespace(binding=SimpleNamespace(node="client")))
    issue = SimpleNamespace(code="python_import_unavailable", component="defusedxml", detail="private path")
    monkeypatch.setattr(backend_qualification, "qualify_gui_input_backend",
                        lambda _: SimpleNamespace(ready=False, issues=[issue]))
    assert service.main(["check-owner", "access", "--backend", "faker_input"]) == 2
    result = json.loads(capsys.readouterr().out)
    assert not result["ready"] and not result["device_opened"]
    assert result["issues"] == [dict(code=issue.code, component="defusedxml")]


def test_pair_has_three_pinned_lanes_and_no_shell(paired):
    owner, caller = paired
    assert owner.pairing == caller.pairing
    assert len({owner.lane(name)[2] for name in LANES}) == 3
    assert all(caller.lane(name)[:3] == owner.lane(name)[:3] for name in LANES)
    assert "private_key" not in repr(owner)
    with pytest.raises(Refused):
        caller.lane("other")
    with pytest.raises(Refused):
        replace(caller.binding, control=caller.binding.frames)
    with pytest.raises(Refused):
        replace(caller.binding, host="0.0.0.0")
    with pytest.raises(Refused):
        service.connect(owner, "frames")


def test_health_cannot_turn_into_a_run_and_peer_close_revokes_lane(paired, monkeypatch):
    owner, caller = paired
    monkeypatch.setattr("runtime.host_execution.bridge.relay", lambda *args: pytest.fail("unexpected relay"))
    errors = []

    def listen(ready, stopped):
        try:
            service.serve_once(owner, "commands", stopped, ready=ready)
        except Exception as error:
            errors.append(error)

    for _ in range(2):
        ready, stopped = Event(), Event()
        worker = Thread(target=listen, args=(ready, stopped), daemon=True)
        worker.start()
        try:
            assert ready.wait(8), errors
            with closing(service.connect(caller, "commands", purpose="health")) as channel:
                with pytest.raises(Refused, match="already_bound"):
                    invoke(channel, "prepare")
            worker.join(5)
            assert not worker.is_alive() and not errors
        finally:
            stopped.set()
            worker.join(2)


def test_input_probe_uses_one_real_control_connection_for_fresh_samples(paired, monkeypatch):
    from runtime.host_execution import window_console
    from runtime.host_execution.protocol import DESKTOP_RESOURCE

    owner, caller = paired
    resource = WindowResource("client-a", "left", "a" * 64, 5, 4, ("gui.click",), "b" * 64)
    route = ResidentWindow(caller, DESKTOP_RESOURCE)
    readings = []

    def sample(op, fields, *, pairing):
        assert pairing == owner.pairing and op == "window.input_state"
        assert fields == dict(node=resource.node, release=resource.select("input").release)
        readings.append(op)
        return dict(instance_id=resource.instance_id, release=fields["release"],
                    operator_active=len(readings) < 3, foreground=len(readings) == 1)

    monkeypatch.setattr(window_console, "_query", sample)
    ready, stopped = Event(), Event()
    worker = Thread(target=service.serve_once, args=(owner, "control", stopped), kwargs=dict(ready=ready), daemon=True)
    worker.start()
    try:
        assert ready.wait(8)
        with input_probe(route, resource) as read:
            assert read() == InputState(True, True)
            assert read() == InputState(True, False)
            assert read() == InputState(False, False)
        with pytest.raises(Refused, match="window.probe_closed"):
            read()
        assert len(readings) == 3
        worker.join(5)
        assert not worker.is_alive()
    finally:
        stopped.set()
        worker.join(2)


@pytest.mark.parametrize(("cause", "reason"), [
    ("zenoh_open", "zenoh_open"), ("unassigned", "unassigned"), ("disconnected", "disconnected"),
    ("private: details", "unavailable"), ("bind", "bind_disconnected"), ("timeout", "bind_deadline"),
])
def test_before_prepare_failure_is_local_bounded_and_never_resends(paired, monkeypatch, cause, reason):
    from runtime.host_execution.protocol import read

    calls = []

    class Peer:
        def __init__(self, *args):
            calls.append("connect")
            if cause not in ("bind", "timeout"):
                raise link.LinkError(cause)

        def exchange(self, request, *args, **kwargs):
            calls.append(read(request)["op"])
            raise link.LinkError("deadline" if cause == "timeout" else "disconnected")

        def close(self):
            calls.append("close")

    monkeypatch.setattr(link, "Requester", Peer)
    with pytest.raises(WindowConnectError) as failure:
        service.connect(paired[1], "control")
    assert failure.value.code == "window.connect.control." + reason
    assert (failure.value.lane, failure.value.reason) == ("control", reason)
    assert calls == (["connect", "window.bind", "close"] if cause in ("bind", "timeout") else ["connect"])


def test_post_bind_failure_or_remote_code_cannot_attest_no_effect(paired, monkeypatch):
    from runtime.host_capture.protocol import CaptureError
    from runtime.host_execution.protocol import DESKTOP_RESOURCE, respond

    owner, caller = paired
    resource = WindowResource("client-a", "left", "a" * 64, 5, 4, ("gui.click",), "b" * 64)
    route = ResidentWindow(caller, DESKTOP_RESOURCE)
    calls = []

    class Channel:
        def __init__(self, *args, **kwargs):
            self.dispatch = service._session(None, owner, "control", contact=None)

        def exchange(self, request, timeout, stop):
            if not calls:
                calls.append("bind")
                return self.dispatch(request)
            calls.append("exchange")
            if len(calls) == 2:
                raise CaptureError("capture.disconnected")

            def refuse(op, fields):
                raise Refused("window.connect.control.disconnected")
            return respond(request, refuse)

        def close(self):
            calls.append("closed")

    monkeypatch.setattr(service, "AssignedChannel", Channel)
    with pytest.raises(CaptureError, match="disconnected"), input_probe(route, resource) as read:
        read()
    with pytest.raises(Refused, match="window.connect.control.disconnected") as error:
        with input_probe(route, resource):
            pytest.fail("unexpected probe")
    assert not isinstance(error.value, WindowConnectError)
    assert calls == ["bind", "exchange", "closed", "exchange", "closed"]


def test_wrong_lane_wrong_node_and_supplied_code_are_rejected_before_start(paired, monkeypatch):
    owner, caller = paired
    monkeypatch.setattr("runtime.host_capture.console.relay", lambda *a, **k: pytest.fail("unexpected worker"))
    with ExitStack() as stack:
        def bind(lane, purpose="run"):
            exchange = service._session(stack, owner, "frames", contact=bridge.WorkerContact())
            channel = type("Local", (), {"exchange": lambda self, body, timeout, stop: exchange(body)})()
            invoke(channel, "window.bind", lane=lane, pairing=caller.pairing, purpose=purpose)
            return channel

        with pytest.raises(Refused, match="wrong_peer"):
            bind("commands")
        with pytest.raises(Refused, match="invalid_purpose"):
            bind("frames", "review")
        fields = dict(node="client-a", run="run", driver="warp", encoding="zstd",
                      release="observe.4." + "a" * 64, commands=dict(pid=1, ticket="1" * 32),
                      control=dict(pid=2, ticket="2" * 32))
        for change in (dict(node="other"), dict(driver="hardware"), dict(encoding="raw"), dict(command="ignored")):
            with pytest.raises(Refused, match="assignment"):
                invoke(bind("frames"), "prepare", **dict(fields, **change))
        with pytest.raises(Refused, match="window.invalid_presentation_run"):
            invoke(bind("frames"), "prepare", **dict(fields, presentation_run="probe"))


def test_address_is_optional_and_comes_from_the_program(tmp_path):
    """A Hyper-V host restart moves the guest to another subnet. The pinned keys still name the machine."""
    from runtime.host_execution.window_access import Binding, WindowAccess, pair, prepare

    def make(name, host, caller):
        ports = set()
        while len(ports) < 3:
            ports.add(link.free_port(link.LOOPBACK))
        sides = [tmp_path / f"{name}-{side}" for side in ("owner", "caller")]
        for folder, owner in zip(sides, (True, False)):
            prepare(folder, Binding("guest", "warp", host, caller, *ports), owner=owner)
        pair(sides[0], sides[1] / "public.json")
        pair(sides[1], sides[0] / "public.json")
        return tuple(WindowAccess.load(s / "access.bin", owner=o) for s, o in zip(sides, (True, False)))

    owner, caller = make("old", "172.26.233.234", "172.26.224.1")
    assert owner.lane("control")[0] is None and caller.lane("control")[0] == "172.26.233.234"
    assert caller.lane("control", "172.30.240.9")[0] == "172.30.240.9"
    _, bare = make("bare", None, None)
    with pytest.raises(Refused, match="address_required"):
        bare.lane("control")
    _, other = make("other", "172.26.233.234", "172.26.224.1")

    host = next(ip for ip in __import__("socket").gethostbyname_ex(__import__("socket").gethostname())[2]
                if ip.startswith(("192.168.", "172.", "10.")))
    stopped = Event()
    worker = Thread(target=service.serve_once, args=(owner, "control", stopped), daemon=True)
    worker.start()
    try:
        until = __import__("time").monotonic() + 10
        while True:
            try:
                service.connect(caller, "control", purpose="health", address=host).close()
                break
            except service.WindowConnectError:
                assert __import__("time").monotonic() < until
    finally:
        stopped.set()
        worker.join(10)
    stopped = Event()
    worker = Thread(target=service.serve_once, args=(owner, "control", stopped), daemon=True)
    worker.start()
    try:
        stranger = replace(caller, identity=other.identity)
        with pytest.raises(service.WindowConnectError):
            service.connect(stranger, "control", purpose="health", address=host)
    finally:
        stopped.set()
        worker.join(10)


def test_release_virtual_input_sends_an_unconditional_all_up_and_never_raises(monkeypatch):
    from screph_input.windows_native import faker_input_transport

    calls = []

    class Transport:
        def open(self):
            calls.append("open")

        def close(self, *, send_release):
            calls.append(("close", send_release))

    monkeypatch.setattr(sys, "platform", "win32")
    monkeypatch.setattr(faker_input_transport, "FakerInputTransport", Transport)
    assert service.release_virtual_input() is True and calls == ["open", ("close", True)]

    class Missing(Transport):
        def open(self):
            raise OSError("not installed")

    monkeypatch.setattr(faker_input_transport, "FakerInputTransport", Missing)
    assert service.release_virtual_input() is False


@pytest.mark.parametrize("failures, survives", [(2, True), (99, False)])
def test_a_resident_lane_reopens_after_a_lost_link_still_holds_its_port(monkeypatch, tmp_path, failures, survives):
    calls = []

    class Stopped(Event):
        def wait(self, timeout=None):
            return self.is_set()

    def serve_once(access, lane, stopped, *, presentation=None):
        calls.append(lane)
        if 1 < len(calls) <= 1 + failures:
            raise link.LinkError("zenoh_open")
        if len(calls) > 1 + failures:
            stopped.set()

    monkeypatch.setattr(service, "Event", Stopped)
    monkeypatch.setattr(service, "REOPEN_TRIES", 5)
    monkeypatch.setattr(service, "serve_once", serve_once)
    monkeypatch.setattr(service, "check_owner", lambda path: None)
    monkeypatch.setattr(service.WindowAccess, "load", staticmethod(lambda path, owner: None))
    monkeypatch.setattr("runtime.host_capture._interactive.require_console", lambda pid: None)
    monkeypatch.setattr("screph_process.platform_support.raise_process_priority", lambda: None)
    if survives:
        service.serve(tmp_path, "control")
        assert len(calls) == 4
    else:
        with pytest.raises(link.LinkError):
            service.serve(tmp_path, "control")
        assert len(calls) == 7
