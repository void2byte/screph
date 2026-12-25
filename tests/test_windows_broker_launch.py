"""Durable broker contracts; the native SDK check is explicitly opt-in."""
import hashlib
import json
import os
from pathlib import Path
import sys
import threading
import time
import types
import weakref

import pytest

from screph_process import windows_broker_launch as broker
from utils.windows_wmi_process import create_process_through_wmi


CALLER = dict(pid=10, created_at=100, session_id=1, user_sid='fixture', running=True)
LAUNCHER = dict(CALLER, pid=20, created_at=200)
NONCE = 'a' * 32
DIGEST = 'b' * 64


def options(tmp_path):
    return dict(cwd=str(tmp_path.resolve()), environment={'PATH': 'fixture'},
                receipt_path=tmp_path / 'receipt.json', launch_nonce=NONCE,
                descriptor_sha256=DIGEST, timeout_sec=1, expected_context=CALLER)


def test_broker_confirms_exact_launcher_and_no_environment_in_receipt(tmp_path, monkeypatch):
    opts = dict(options(tmp_path), create_process=lambda *a: (0, 20))
    monkeypatch.setattr(broker, 'process_context', lambda pid=None: LAUNCHER)
    receipt = broker.launch_brokered_process([sys.executable, '-V'], **opts)
    assert receipt['status'] == 'created' and receipt['launcher'] == LAUNCHER
    assert 'environment' not in receipt
    with pytest.raises(broker.BrokerLaunchError, match='already has a receipt'):
        broker.launch_brokered_process([sys.executable, '-V'], **opts)


def test_timeout_keeps_same_pending_dispatch_until_its_late_receipt(tmp_path, monkeypatch):
    released = threading.Event()
    calls = []
    def create(*a):
        calls.append(1)
        released.wait(2)
        return 0, 20
    monkeypatch.setattr(broker, 'process_context', lambda pid=None: LAUNCHER)
    opts = dict(options(tmp_path), create_process=create, timeout_sec=.01)
    try:
        with pytest.raises(broker.BrokerLaunchError, match='pending after deadline'):
            broker.launch_brokered_process([sys.executable], **opts)
        assert json.loads(opts['receipt_path'].read_text())['status'] == 'dispatch_pending'
        with pytest.raises(broker.BrokerLaunchError, match='already has a receipt'):
            broker.launch_brokered_process([sys.executable], **opts)
        assert calls == [1]
    finally:
        released.set()
    deadline = time.monotonic() + 2
    while json.loads(opts['receipt_path'].read_text())['status'] != 'created':
        assert time.monotonic() < deadline
        time.sleep(.01)


@pytest.mark.parametrize('result,status', [((2, 0), 'rejected'), ((0, 20), 'unknown')])
def test_rejection_and_missing_identity_never_fall_back(tmp_path, monkeypatch, result, status):
    monkeypatch.setattr(broker, 'process_context', lambda pid=None: None)
    opts = dict(options(tmp_path), create_process=lambda *a: result)
    with pytest.raises(broker.BrokerLaunchError):
        broker.launch_brokered_process([sys.executable], **opts)
    receipt = json.loads(opts['receipt_path'].read_text())
    assert receipt['status'] == status


def claim_receipt(tmp_path):
    path = tmp_path / 'receipt.json'
    broker.atomic_json(path, dict(status='created', caller=CALLER, launcher=LAUNCHER,
                                 launch_nonce=NONCE, descriptor_sha256=DIGEST))
    return path


def test_claim_accepts_exact_native_venv_child(tmp_path, monkeypatch):
    monkeypatch.setattr(broker, 'process_context', lambda pid=None: dict(LAUNCHER, pid=30, created_at=300))
    monkeypatch.setattr(broker.os, 'getppid', lambda: 20)
    monkeypatch.setattr(broker, 'observe_exact_process', lambda identity: {'exited': False})
    result = broker.verify_broker_claim(claim_receipt(tmp_path), launch_nonce=NONCE,
                                       descriptor_sha256=DIGEST, timeout_sec=1)
    assert result['host']['pid'] == 30 and result['launcher'] == LAUNCHER


@pytest.mark.parametrize('case', ['nonce', 'digest', 'parent', 'session', 'reused_launcher'])
def test_claim_rejects_wrong_origin(tmp_path, monkeypatch, case):
    current = dict(LAUNCHER, pid=30, created_at=300)
    if case == 'session':
        current['session_id'] = 2
    monkeypatch.setattr(broker, 'process_context', lambda pid=None: current)
    monkeypatch.setattr(broker.os, 'getppid', lambda: 21 if case == 'parent' else 20)
    monkeypatch.setattr(broker, 'observe_exact_process', lambda identity: {'exited': case == 'reused_launcher'})
    with pytest.raises(broker.BrokerLaunchError):
        broker.verify_broker_claim(claim_receipt(tmp_path), launch_nonce='c' * 32 if case == 'nonce' else NONCE,
                                   descriptor_sha256='c' * 64 if case == 'digest' else DIGEST, timeout_sec=1)


def test_pid_reuse_proves_old_identity_exit_without_signalling_new_process(monkeypatch):
    monkeypatch.setattr(broker, 'process_context', lambda pid: dict(LAUNCHER, created_at=201))
    receipt = broker.observe_exact_process(LAUNCHER)
    assert receipt['exited'] and receipt['evidence'] == 'pid_reused'


def test_unknown_service_pending_marker_never_dispatches(tmp_path, monkeypatch):
    from vision import ocr_service as service
    from vision.ocr_service_contracts import ServiceIdentity, GameIdentity, OCRServiceError
    identity = ServiceIdentity(str(tmp_path.resolve()), GameIdentity(1, 2, 3), 'd' * 64, 'rapidocr_ppocrv6_small')
    monkeypatch.setattr(service, 'service_directory', lambda _: tmp_path)
    (tmp_path / 'pending-launch.json').write_text('{}')
    monkeypatch.setattr(broker, 'launch_brokered_process', lambda *a, **kw: pytest.fail('second dispatch'))
    with pytest.raises(OCRServiceError, match='Pending broker launch'):
        service.ensure_service(identity, command=[sys.executable])


def test_descriptor_hash_rejects_substituted_bytes(tmp_path):
    path = tmp_path / 'descriptor.json'
    path.write_bytes(b'{"fixture":1}')
    digest = hashlib.sha256(path.read_bytes()).hexdigest()
    assert broker.read_verified_descriptor(path, digest) == {'fixture': 1}
    path.write_bytes(b'{"fixture":2}')
    with pytest.raises(broker.BrokerLaunchError, match='digest'):
        broker.read_verified_descriptor(path, digest)


@pytest.mark.parametrize('fail_at', [None, 'create', 'result'])
def test_com_proxies_release_before_apartment_shutdown(monkeypatch, fail_at):
    live = weakref.WeakSet()
    events = []
    class Proxy:
        def __init__(self, kind):
            self.kind = kind
            live.add(self)
        def ConnectServer(self, *a):
            return Proxy('service')
        @property
        def Security_(self):
            return Proxy('security')
        def Get(self, name):
            return Proxy(name)
        def SpawnInstance_(self):
            return Proxy('instance')
        def Methods_(self, name):
            return Proxy('method')
        @property
        def InParameters(self):
            return Proxy('parameters')
        def ExecMethod(self, *a):
            if fail_at == 'create':
                raise RuntimeError('fixture COM failure')
            return Proxy('result')
        @property
        def ReturnValue(self):
            if fail_at == 'result':
                raise RuntimeError('fixture COM result failure')
            return 0
        @property
        def ProcessId(self):
            return 20
    def uninitialize():
        events.append(('uninitialize', [proxy.kind for proxy in live]))
    fake_com = types.SimpleNamespace(COINIT_MULTITHREADED=0,
        CoInitializeEx=lambda flags: events.append(('initialize', flags)), CoUninitialize=uninitialize)
    fake_client = types.ModuleType('win32com.client')
    fake_client.Dispatch = lambda name: Proxy('locator')
    fake_package = types.ModuleType('win32com')
    fake_package.client = fake_client
    monkeypatch.setitem(sys.modules, 'pythoncom', fake_com)
    monkeypatch.setitem(sys.modules, 'win32com', fake_package)
    monkeypatch.setitem(sys.modules, 'win32com.client', fake_client)
    if fail_at is None:
        assert create_process_through_wmi([sys.executable], str(Path.cwd()), {}) == (0, 20)
    else:
        with pytest.raises(RuntimeError, match='fixture COM'):
            create_process_through_wmi([sys.executable], str(Path.cwd()), {})
    assert events == [('initialize', 0), ('uninitialize', [])]
    assert not live


@pytest.mark.skipif(os.name != 'nt' or os.environ.get('SCREPH_TEST_BROKER_NATIVE') != '1',
                    reason='explicit native fixture only; no real OCR/Capture/input')
def test_native_broker_survives_real_stdio_cleanup_then_closes_with_exact_window(tmp_path):
    import anyio
    import subprocess
    from mcp import ClientSession, StdioServerParameters
    from mcp.client.stdio import stdio_client

    fixture = Path(__file__).with_name('windows_broker_lifetime_fixture.py')
    source = Path(__file__).resolve().parents[1]
    env = dict(os.environ, PYTHONPATH=str(source))
    game = subprocess.Popen([sys.executable, '-B', str(fixture), 'game', str(tmp_path)], env=env,
                            stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE,
                            creationflags=subprocess.CREATE_NO_WINDOW)
    result = {'schema': 'screph.broker-native-test.v1', 'models_loaded': 0, 'capture_calls': 0, 'input_calls': 0}
    def wait_json(name, predicate=lambda x: True, timeout=60):
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            path = tmp_path / name
            if path.exists():
                value = json.loads(path.read_text(encoding='utf-8'))
                if predicate(value):
                    return value
            time.sleep(.05)
        raise AssertionError('Fixture deadline: ' + name)

    try:
        result['game'] = wait_json('game.json')
        async def session():
            params = StdioServerParameters(command=sys.executable,
                args=['-B', str(fixture), 'server', str(tmp_path)], env=env)
            with (tmp_path / 'mcp.stderr.log').open('w', encoding='utf-8') as err:
                async with stdio_client(params, errlog=err) as (read, write):
                    async with ClientSession(read, write) as client:
                        await client.initialize()
                        reply = await client.call_tool('launch_fixture', {})
                        assert not reply.is_error, reply
                        result['before_mcp_close'] = await anyio.to_thread.run_sync(
                            lambda: wait_json('owner.json', lambda x: x['status'] == 'watching'))
                result['sdk_context_closed'] = True
        anyio.run(session)
        before = result['before_mcp_close']
        # The SDK has closed its actual Windows Job here. Wait for a new host
        # heartbeat, not merely a stale file or an unrelated reused PID.
        after = wait_json('owner.json', lambda x: x['status'] == 'watching' and
                          x['heartbeat_ns'] > before['heartbeat_ns'])
        assert after['claim']['host'] == before['claim']['host']
        assert not broker.observe_exact_process(after['claim']['host'])['exited']
        result['after_mcp_close'] = after
        result['same_host_survived'] = True
        (tmp_path / 'close-game').write_text('explicit fixture close')
        game.wait(timeout=15)
        closed = wait_json('owner.json', lambda x: x['status'] == 'closed', timeout=15)
        assert closed['cleanup_complete'] is True
        deadline = time.monotonic() + 15
        while not broker.observe_exact_process(after['claim']['host'])['exited']:
            assert time.monotonic() < deadline
            time.sleep(.05)
        result['owner_closed'] = closed
        result['host_exit'] = broker.observe_exact_process(after['claim']['host'])
        result['passed'] = True
    finally:
        (tmp_path / 'close-game').write_text('fixture finalizer')
        try:
            game.wait(timeout=15)
        except subprocess.TimeoutExpired:
            game.terminate(); game.wait(timeout=15)
        result['game_exit_code'] = game.returncode
        output = os.environ.get('SCREPH_TEST_BROKER_REPORT')
        if output:
            broker.atomic_json(Path(output), dict(result, artifact_directory=str(tmp_path)))
        if game.stderr is not None:
            game.stderr.close()
