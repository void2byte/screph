"""The launcher and child keep separate presentation and input authority."""
from contextlib import contextmanager
import json
import os
import subprocess
import sys
import threading
import time
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from screph_input import safety_presentation as presentation
from screph_input.safety_presentation import ENVIRONMENT, SupervisedInputPresentation


def owner():
    view = SupervisedInputPresentation(stop=Mock(), label="waiting")
    view._server = Mock(server_address=("127.0.0.1", 41931))
    view._host = Mock(spec=["assert_dispatch_ready"])
    return view


@pytest.fixture(autouse=True)
def portable_coordinator_tests(monkeypatch):
    if sys.platform != 'win32':
        from screph_input import safety_presentation as presentation
        monkeypatch.setattr(presentation, '_process_handle', lambda pid: Mock())
        monkeypatch.setattr(presentation, '_exited', lambda handle: False)


def report(ticket, *, phase="armed", state="ready", generation=0, ack=0, dialog=None, pid=None):
    return dict(action="poll", ticket=ticket, sender_pid=os.getpid() if pid is None else pid, ack=ack,
                status=dict(phase=phase, state=state, generation=generation, execution_name="child",
                            remaining_ms=0, finish_status="", release_status="confirmed", active_clients=1),
                dialog=dialog)


@pytest.mark.parametrize("platform", ["win32", "linux"])
def test_supervisor_uses_same_scaled_startup_budget_as_standalone(monkeypatch, platform):
    from screph_input import safety_ui, settings, timeout_profile

    monkeypatch.setattr(timeout_profile, '_profile', timeout_profile.InputTimeoutProfile(scale=5))
    monkeypatch.setattr(settings, 'load_input_emulation_settings',
                        lambda *, allow_missing: dict(safety_startup_timeout_s=7))
    monkeypatch.delenv(ENVIRONMENT, raising=False)
    from screph_input import safety_x11

    monkeypatch.setattr(safety_ui, "sys", SimpleNamespace(platform=platform))
    standalone = safety_ui.create_input_safety_host(Mock())
    assert standalone.startup_timeout_s == 35
    host = Mock(spec=safety_ui.WindowsInputSafetyHost)
    factory = Mock(return_value=host)
    if platform == "linux":
        monkeypatch.setattr(safety_x11, "X11InputSafetyHost", factory)
    else:
        monkeypatch.setattr(safety_ui, "WindowsInputSafetyHost", factory)
    with SupervisedInputPresentation(stop=Mock(), label='test') as view:
        factory.assert_called_once_with(view, monitor_device=None, session_view=view._view,
                                        startup_timeout_s=standalone.startup_timeout_s)
        host.start.assert_called_once()
        host.assert_dispatch_ready.assert_called_once()
    host.close.assert_called_once()


def test_child_warning_and_dispatch_need_current_presentation():
    view = owner()
    with view.child_environment() as inherited:
        _, ticket = json.loads(inherited[ENVIRONMENT])
        request = report(ticket, phase="preparing")
        assert view.exchange(request)["commands"] == []
        assert view.status().phase == "preparing"
        generation = view.status().generation
        view.publish_warning_visible(generation)
        view.publish_warning_visible(generation)
        warning, = view.exchange(request)["commands"]
        assert warning == dict(seq=1, kind="warning", generation=0)
        assert not view.exchange(dict(report(ticket, ack=1), action="dispatch"))["commands"]
        view._host.assert_dispatch_ready.assert_called_once()
        with pytest.raises(ValueError, match="Another process"):
            view.exchange(report(ticket, pid=os.getpid() + 1))
    assert view.status().phase == "idle"
    with view.child_environment() as next_environment:
        _, next_ticket = json.loads(next_environment[ENVIRONMENT])
        with pytest.raises(ValueError, match="Expired"):
            view.exchange(report(ticket))
        view.exchange(report(next_ticket, phase="preparing"))
        view.publish_warning_visible(generation)
        assert not view.exchange(report(next_ticket, phase="preparing"))["commands"]


def test_panic_during_input_is_forwarded_until_ack_and_finishes_if_child_exits():
    view = owner()
    with view.child_environment() as inherited:
        _, ticket = json.loads(inherited[ENVIRONMENT])
        view.exchange(report(ticket))
        view.latch("Escape x3")
        one, = view.exchange(report(ticket))["commands"]
        assert one["kind"] == "latch" and one["reason"] == "Escape x3"
        assert view.exchange(report(ticket))["commands"] == [one]
        assert not view.exchange(report(ticket, state="latched", ack=one["seq"], generation=1))["commands"]
        view._stop.assert_not_called()
    view._stop.assert_called_once()


@pytest.mark.parametrize("command", ["latch", "latch_by_keys"])
def test_the_child_hears_the_keys_of_the_person_and_not_a_stop_by_the_launcher(command):
    view, coordinator = owner(), Mock()
    with view.child_environment() as inherited:
        _, ticket = json.loads(inherited[ENVIRONMENT])
        view.exchange(report(ticket))
        getattr(view, command)("Escape x3")
        commands = view.exchange(report(ticket))
    child = presentation._ChildPresentation(coordinator, 1, ticket)
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(presentation, "_send", lambda *_args: None)
        patch.setattr(presentation, "_receive", lambda _stream: commands)
        coordinator.status.return_value = SimpleNamespace(**dict.fromkeys(presentation._STATUS_FIELDS, 0))
        child._exchange("poll")
    heard, silent = coordinator.latch_by_keys, coordinator.latch
    if command == "latch":
        heard, silent = silent, heard
    heard.assert_called_once_with("Escape x3")
    silent.assert_not_called()


def test_pause_across_gap_and_stop_without_child():
    view = owner()
    view.toggle_pause()
    assert view.status().phase == "manual_pause"
    with view.child_environment() as inherited:
        _, ticket = json.loads(inherited[ENVIRONMENT])
        toggle, = view.exchange(report(ticket))["commands"]
        assert toggle["kind"] == "toggle_pause"
        assert not view.exchange(report(ticket, phase="manual_pause", ack=toggle["seq"]))["commands"]
    view.latch("Escape x3")
    view.service_latch()
    view._stop.assert_called_once()


@pytest.mark.skipif(sys.platform != 'win32', reason='exact native process-handle handoff')
def test_sequential_windows_processes_share_ticket_without_overlapping_input(tmp_path, monkeypatch):
    from screph_input import safety_ui as input_safety_ui
    native = os.environ.get('SCREPH_TEST_NATIVE_PRESENTATION') == '1'
    if not native:
        host = Mock(spec=input_safety_ui.WindowsInputSafetyHost)
        monkeypatch.setattr(input_safety_ui, 'WindowsInputSafetyHost', Mock(return_value=host))
    worker = '''
import json, os, socket, sys
from screph_input.safety_presentation import _endpoint, _send, _receive
port, ticket = _endpoint()
state = dict(state="ready", generation=0, phase=sys.argv[1], remaining_ms=0, execution_name="test worker",
             release_status="confirmed", finish_status="", active_clients=1)
request = dict(ticket=ticket, sender_pid=os.getpid(), action="poll", status=state, dialog=None, ack=0)
try:
    with socket.create_connection(("127.0.0.1", port), timeout=3) as sock:
        with sock.makefile("rwb") as stream:
            _send(stream, request)
            result = _receive(stream)
            result.update(pid=os.getpid(), admitted=True)
            print(json.dumps(result), flush=True)
            sys.stdin.readline()
except (EOFError, OSError):
    print(json.dumps(dict(pid=os.getpid(), admitted=False)), flush=True)
'''
    def launch(env, phase):
        return subprocess.Popen([sys.executable, '-c', worker, phase], env=dict(os.environ, **env), text=True,
                                stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                creationflags=subprocess.CREATE_NO_WINDOW)
    def first_reply(process):
        line = process.stdout.readline()
        assert line, process.stderr.read()
        return json.loads(line)
    def end(process):
        process.communicate('\n', timeout=10)
        assert process.returncode == 0

    stop = Mock()
    view = SupervisedInputPresentation(stop=stop, label='Screph · проверка восстановления')
    with view, view.child_environment() as inherited:
        hwnd = view.indicator_hwnd if native else None
        admitted = launch(inherited, 'preparing')
        try:
            first = first_reply(admitted)
            assert first['admitted']
            owner_generation = view.status().generation
            view.publish_warning_visible(owner_generation)
            contender = launch(inherited, 'armed')
            try:
                concurrent = first_reply(contender)
                assert not concurrent['admitted']
            finally:
                end(contender)
            view.toggle_pause()
        finally:
            end(admitted)
        gap = view.status()
        assert gap.phase == 'manual_pause' and not gap.active_clients and gap.generation > owner_generation
        if native:
            import win32gui
            assert view.indicator_hwnd == hwnd and win32gui.IsWindowVisible(hwnd)
        ticket = json.loads(inherited[ENVIRONMENT])[1]
        # A long-lived recorder may bind the screen without taking the next worker's slot.
        with monkeypatch.context() as scoped:
            scoped.setattr(view, 'bind_window', Mock())
            view.exchange(dict(ticket=ticket, sender_pid=os.getpid(), action='target', hwnd=1, pid=1))
        following = launch(inherited, 'armed')
        try:
            second = first_reply(following)
            assert second['admitted'] and second['pid'] != first['pid']
            assert second['commands'] == [dict(seq=1, kind='toggle_pause')]
            view.publish_warning_visible(owner_generation)
            assert [cmd['kind'] for cmd in view._commands] == ['toggle_pause']
            view._host.assert_dispatch_ready()
        finally:
            end(following)
        assert not view.status().active_clients
        view.latch('test STOP in worker gap')
        view.service_latch()
        stop.assert_called_once()
    if native:
        assert not win32gui.IsWindow(hwnd)
    stop.assert_called_once()
    (tmp_path / 'sequential-input-presentation.json').write_text(json.dumps(
        dict(first=first, concurrent=concurrent, second=second, idle_phase=gap.phase, native_surface=native,
             surface_hwnd=hwnd, previous_generation=owner_generation, gap_generation=gap.generation,
             gap_stop_received=True, surface_closed=True if native else None, input_actions=0),
        ensure_ascii=False, indent=2), encoding='utf-8')


class _ChildCoordinator:
    def __init__(self):
        self.failures = []
        self.failed = threading.Event()

    def status(self):
        return SimpleNamespace(state="ready", generation=0, phase="armed", remaining_ms=0, execution_name="child",
                               release_status="confirmed", finish_status="", active_clients=1)

    def platform_failed(self, detail):
        self.failures.append(detail)
        self.failed.set()

    def service_latch(self):
        pass


@contextmanager
def _launcher(exchange):
    server = presentation._Server(("127.0.0.1", 0), presentation._Handler)
    server.owner = SimpleNamespace(exchange=exchange)
    thread = threading.Thread(target=server.serve_forever, kwargs={"poll_interval": .05}, daemon=True)
    thread.start()
    try:
        yield server.server_address[1]
    finally:
        server.shutdown()
        server.server_close()
        thread.join(2)


def test_busy_launcher_delays_the_child_without_stopping_it(monkeypatch):
    # Connecting has its own deadline; an answer is awaited as long as the launcher
    # awaits the child's next request, which outlasts a seconds-long stall.
    assert presentation._Handler.timeout == presentation._EXCHANGE_TIMEOUT_S >= 10
    monkeypatch.setattr(presentation, "_CONNECT_TIMEOUT_S", .2)

    def exchange(request):
        if request["action"] == "dispatch":
            time.sleep(.6)
        return {"commands": []}

    coordinator = _ChildCoordinator()
    with _launcher(exchange) as port:
        child = presentation._ChildPresentation(coordinator, port, "0" * 64)
        child.start()
        try:
            child.assert_dispatch_ready()
            time.sleep(.2)
        finally:
            child.close()
    assert coordinator.failures == []


def test_launcher_closing_the_link_still_stops_the_child():
    requests = []

    def exchange(request):
        requests.append(request["action"])
        if len(requests) > 2:
            raise ValueError("Expired input session")
        return {"commands": []}

    coordinator = _ChildCoordinator()
    with _launcher(exchange) as port:
        child = presentation._ChildPresentation(coordinator, port, "0" * 64)
        child.start()
        try:
            assert coordinator.failed.wait(5)
        finally:
            child.close()
    assert coordinator.failures
