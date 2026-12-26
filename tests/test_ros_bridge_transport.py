"""Protocol and process-lifecycle evidence without a ROS installation."""

from concurrent.futures import ThreadPoolExecutor
import os
from pathlib import Path
import sys
import threading
import time

import pytest

from ros_integration.bridge.transport import (
    BridgeError, MAX_JSON_LINE, MAX_STDERR_BYTES, RosBridgeClient,
)


FAKE_WORKER = r'''
import json, os, sys, time
def send(value):
    print(json.dumps(value), flush=True)
for line in sys.stdin:
    request = json.loads(line)
    identifier, op, args = request['id'], request['op'], request['args']
    result = args
    if op == 'hello':
        result = {'protocol_version': 1, 'available': True, 'diagnostic': ''}
    elif op == 'domain':
        result = os.environ.get('ROS_DOMAIN_ID')
    elif op == 'malformed':
        print('this is not json', flush=True)
        continue
    elif op == 'oversize':
        sys.stdout.write('x' * (24 * 1024 * 1024 + 1) + '\n')
        sys.stdout.flush()
        continue
    elif op == 'unknown_id':
        send({'id': identifier + 100, 'ok': True, 'result': None})
        continue
    elif op == 'nan':
        print('{"id": %d, "ok": true, "result": NaN}' % identifier, flush=True)
        continue
    elif op == 'error':
        send({'id': identifier, 'ok': False, 'error': {'code': 'example', 'message': 'bounded error'}})
        continue
    elif op == 'stderr':
        sys.stderr.write('z' * 70000 + 'tail-marker\n')
        sys.stderr.flush()
    elif op == 'delay':
        time.sleep(args.get('seconds', 0.2))
    elif op == 'receipt':
        with open(args['path'], 'w') as stream:
            stream.write('received')
    elif op == 'hang':
        time.sleep(30)
    elif op == 'crash':
        sys.exit(2)
    elif op == 'flood':
        for frame in range(100):
            for sub in range(4):
                send({'event': 'image', 'subscription_id': str(sub),
                      'image': {'data_base64': 'AA==', 'frame': frame}})
    elif op == 'shutdown':
        send({'id': identifier, 'ok': True, 'result': {'stopped': True}})
        break
    send({'id': identifier, 'ok': True, 'result': result})
'''


@pytest.fixture
def client(tmp_path):
    worker = tmp_path / "fake worker.py"
    worker.write_text(FAKE_WORKER, encoding="utf-8")
    instance = RosBridgeClient(sys.executable, worker_path=worker)
    instance.start(timeout=5)
    yield instance
    instance.stop(timeout=0.2)


def test_child_domain_and_parent_environment_are_separate(tmp_path, monkeypatch):
    worker = tmp_path / "worker.py"
    worker.write_text(FAKE_WORKER, encoding="utf-8")
    monkeypatch.setenv("ROS_DOMAIN_ID", "91")
    instance = RosBridgeClient(sys.executable, worker_path=worker, domain_id=42)
    try:
        assert instance.start()["available"] is True
        assert instance.request("domain") == "42"
        assert os.environ["ROS_DOMAIN_ID"] == "91"
    finally:
        instance.stop()


@pytest.mark.parametrize("domain", [-1, 233, True, "1"])
def test_domain_range(domain):
    with pytest.raises(ValueError):
        RosBridgeClient(sys.executable, domain_id=domain)


def test_concurrent_requests_match_responses(client):
    with ThreadPoolExecutor(max_workers=4) as pool:
        results = list(pool.map(lambda number: client.request("echo", {"number": number}), range(12)))
    assert results == [{"number": number} for number in range(12)]
    assert client._pending == {}


def test_event_queue_retains_latest_frame_per_subscription(client):
    client.request("flood")
    events = client.poll_events()
    assert len(events) == 4
    assert {event["subscription_id"] for event in events} == {"0", "1", "2", "3"}
    assert all(event["image"]["frame"] == 99 for event in events)
    assert client.poll_events() == []


def test_stderr_is_capped(client):
    client.request("stderr")
    deadline = time.monotonic() + 2
    while "tail-marker" not in client.stderr_tail and time.monotonic() < deadline:
        time.sleep(0.01)
    assert client.stderr_tail.rstrip("\r\n").endswith("tail-marker")
    assert len(client.stderr_tail.encode()) == MAX_STDERR_BYTES


def test_late_response_cannot_complete_new_request(client):
    with pytest.raises(BridgeError, match="timed out") as error:
        client.request("delay", {"seconds": 0.15}, timeout=0.02)
    assert error.value.code == "timeout"
    assert client.request("echo", {"after": "timeout"}) == {"after": "timeout"}
    assert client._pending == {}


@pytest.mark.parametrize("operation,code", [
    ("malformed", "invalid_response"), ("oversize", "message_too_large"),
    ("unknown_id", "unexpected_response"), ("nan", "invalid_response"),
    ("crash", "disconnected"),
])
def test_bad_peer_fails_pending_calls_and_can_be_reaped(client, operation, code):
    with pytest.raises(BridgeError) as error:
        client.request(operation, timeout=5)
    assert error.value.code == code
    assert client._pending == {}
    process = client._process
    threads = list(client._threads)
    client.stop(timeout=0.2)
    assert process.poll() is not None
    assert all(not thread.is_alive() for thread in threads)


def test_error_code_is_preserved(client):
    with pytest.raises(BridgeError) as error:
        client.request("error")
    assert error.value.code == "example"
    assert str(error.value) == "bounded error"


def test_request_size_is_checked_before_pipe_write(client):
    with pytest.raises(BridgeError) as error:
        client.request("echo", {"text": "x" * MAX_JSON_LINE})
    assert error.value.code == "message_too_large"
    assert client._pending == {}
    assert client.request("echo", {"still": "alive"}) == {"still": "alive"}


def test_stop_cancels_concurrent_request_and_joins_threads(client):
    process = client._process
    threads = list(client._threads)
    with ThreadPoolExecutor(max_workers=1) as pool:
        future = pool.submit(client.request, "hang", timeout=10)
        deadline = time.monotonic() + 1
        while not client._pending and time.monotonic() < deadline:
            time.sleep(0.01)
        started = time.monotonic()
        client.stop(timeout=0.1)
        assert time.monotonic() - started < 2
        with pytest.raises(BridgeError):
            future.result(timeout=1)
    assert client._pending == {}
    assert process.poll() is not None
    assert all(not thread.is_alive() for thread in threads)
    client.stop(timeout=0.1)


def test_blocked_pipe_write_has_bounded_timeout_and_stop(client):
    with ThreadPoolExecutor(max_workers=1) as pool:
        hanging = pool.submit(client.request, "hang", timeout=10)
        deadline = time.monotonic() + 1
        while not client._pending and time.monotonic() < deadline:
            time.sleep(0.01)
        started = time.monotonic()
        with pytest.raises(BridgeError) as error:
            client.request("echo", {"large": "x" * (8 * 1024 * 1024)}, timeout=0.1)
        assert error.value.code == "timeout"
        assert time.monotonic() - started < 2
        threads = list(client._threads)
        client.stop(timeout=0.1)
        with pytest.raises(BridgeError):
            hanging.result(timeout=1)
    assert all(not thread.is_alive() for thread in threads)


def test_pending_requests_are_bounded(client):
    with ThreadPoolExecutor(max_workers=8) as pool:
        calls = [pool.submit(client.request, "hang", timeout=10) for _ in range(8)]
        deadline = time.monotonic() + 2
        while len(client._pending) < 8 and time.monotonic() < deadline:
            time.sleep(0.01)
        assert len(client._pending) == 8
        with pytest.raises(BridgeError) as error:
            client.request("echo")
        assert error.value.code == "busy"
        client.stop(timeout=0.1)
        for call in calls:
            with pytest.raises(BridgeError):
                call.result(timeout=1)


def test_cancel_pending_does_not_wait_for_hung_process_and_rejects_future_calls(client):
    with ThreadPoolExecutor(max_workers=2) as pool:
        calls = [pool.submit(client.request, "hang", timeout=10),
                 pool.submit(client.request, "echo", {"queued": True}, timeout=10)]
        deadline = time.monotonic() + 1
        while len(client._pending) < 2 and time.monotonic() < deadline:
            time.sleep(0.01)
        started = time.monotonic()
        client.cancel_pending()
        assert time.monotonic() - started < 0.1
        for call in calls:
            with pytest.raises(BridgeError) as error:
                call.result(timeout=1)
            assert error.value.code == "cancelled"
        with pytest.raises(BridgeError) as error:
            client.request("publish_text", {"topic": "/screph/status", "text": "cancelled"})
        assert error.value.code == "cancelled"
    assert client._pending == {}
    client.stop(timeout=0.1)


def test_cancel_before_start_latches_connection():
    instance = RosBridgeClient(sys.executable)
    instance.cancel_pending()
    with pytest.raises(BridgeError) as error:
        instance.start()
    assert error.value.code == "cancelled"
    assert instance._process is None


def test_cancelled_responsive_worker_exits_cleanly_on_eof(client):
    process = client._process
    threads = tuple(client._threads)
    client.cancel_pending()
    client.stop(timeout=2)
    assert process.returncode == 0
    assert not any(thread.is_alive() for thread in threads)


def test_small_dispatch_reaches_pipe_before_flush_or_cancelled_close(client, tmp_path):
    """EOF must not flush a command buffered invisibly across cancellation."""
    entered = threading.Event()
    release = threading.Event()
    original = client._process.stdin
    receipt = tmp_path / "dispatch-receipt.txt"

    class HoldAfterWrite:
        def write(self, value):
            written = original.write(value)
            entered.set()
            release.wait(5)
            return written

        def flush(self):
            original.flush()

        def close(self):
            original.close()

    client._process.stdin = HoldAfterWrite()
    with ThreadPoolExecutor(max_workers=1) as pool:
        future = pool.submit(client.request, "receipt", {"path": str(receipt)}, timeout=5)
        try:
            assert entered.wait(2)
            client.cancel_pending()
            # The command began its OS write before cancellation. It must
            # already reach the child while explicit flush/close are blocked.
            deadline = time.monotonic() + 2
            while time.monotonic() < deadline:
                if receipt.exists() and receipt.read_text() == "received":
                    break
                time.sleep(0.01)
            assert receipt.read_text() == "received"
        finally:
            release.set()
            client.stop(timeout=2)
        # Receipt may beat cancellation; either is valid for dispatched work.
        try:
            future.result(timeout=2)
        except BridgeError as error:
            assert error.code == "cancelled"


def test_cancel_while_start_is_materializing_source(tmp_path, monkeypatch):
    from ros_integration.bridge import transport
    entered = threading.Event()
    release = threading.Event()
    original_files = transport.files

    def delayed_files(package):
        entered.set()
        release.wait(2)
        return original_files(package)

    monkeypatch.setattr(transport, "files", delayed_files)
    instance = RosBridgeClient(sys.executable)
    with ThreadPoolExecutor(max_workers=1) as pool:
        future = pool.submit(instance.start)
        assert entered.wait(1)
        instance.cancel_pending()
        release.set()
        with pytest.raises(BridgeError) as error:
            future.result(timeout=3)
        assert error.value.code == "cancelled"
    assert instance._process is None
    assert instance._source_dir is None


def test_source_asset_materialized_and_cleaned_without_ros():
    instance = RosBridgeClient(sys.executable)
    try:
        hello = instance.start(timeout=15)
        temporary = Path(instance._source_dir.name)
        assert (temporary / "worker.py").is_file()
        assert hello["protocol_version"] == 1
        # This source smoke is valid in either a configured ROS or non-ROS Python.
        assert isinstance(hello["available"], bool)
        if not hello["available"]:
            assert "rclpy" in hello["diagnostic"]
            with pytest.raises(BridgeError) as error:
                instance.request("topics")
            assert error.value.code == "runtime_missing"
        assert isinstance(instance.request("status"), dict)
    finally:
        instance.stop()
    assert not temporary.exists()
    assert not any(thread.name.startswith("ros-client-") for thread in threading.enumerate())


def test_native_worker_materialization_uses_only_selected_python_and_cleans_up(tmp_path, monkeypatch):
    """A Python worker stand-in tests dispatch/lifecycle, not compiled module loading."""
    from ros_integration.bridge import transport
    selected = str(Path(sys.executable).absolute())
    # Keep the native branch and real protocol process; only replace the binary
    # with an importable stand-in so this source test does not compile a worker.
    monkeypatch.setattr(transport, 'NATIVE_WORKER_NAME', 'bridge_worker.py')
    assert b'CPython 3.12' in transport.ABI_GUARD_SOURCE
    monkeypatch.setattr(transport, 'ABI_GUARD_SOURCE', b'# portable stand-in\n')
    source = 'def main():\n' + ''.join('    ' + line + '\n' for line in FAKE_WORKER.splitlines())
    monkeypatch.setattr(transport, 'payload_files', lambda group: {'bridge_worker.py': source.encode()})
    def no_raw_source(package):
        raise AssertionError('Native bridge must not read its worker source asset')
    monkeypatch.setattr(transport, 'files', no_raw_source)
    instance = RosBridgeClient(selected)
    try:
        assert instance.start()['available'] is True
        root = Path(instance._source_dir.name)
        assert not (root / 'worker.py').exists()
        assert b'from bridge_worker import main' in (root / 'launch.py').read_bytes()
        assert (root / 'launch.py').read_bytes().startswith(transport.ABI_GUARD_SOURCE)
        assert instance._process.args[0] == selected
        assert instance.request('status') == {}
    finally:
        instance.stop()
    assert not root.exists()


def test_missing_packed_native_bridge_does_not_fall_back_to_source(monkeypatch):
    from ros_integration.bridge import transport
    from runtime.native_payload import NativePayloadError
    def missing(group):
        assert group == 'ros-bridge'
        raise NativePayloadError('Missing native payload receipt: ros-bridge')
    monkeypatch.setattr(transport, 'payload_files', missing)
    monkeypatch.setattr(transport, 'files', lambda package: pytest.fail('Missing native worker used source fallback'))
    instance = RosBridgeClient(sys.executable)
    with pytest.raises(BridgeError) as error:
        instance.start()
    assert error.value.code == 'native_payload_missing'
    assert 'Missing native payload receipt' in str(error.value)
    assert instance._process is None and instance._source_dir is None


def test_native_bridge_reports_selected_runtime_abi_error(monkeypatch):
    from ros_integration.bridge import transport
    monkeypatch.setattr(transport, 'NATIVE_WORKER_NAME', 'bridge_worker.py')
    source = ("import sys\ndef main():\n"
              "    sys.stderr.write('This Screph native export requires CPython 3.12 / Linux x86_64')\n"
              "    return 1\n")
    monkeypatch.setattr(transport, 'payload_files', lambda group: {'bridge_worker.py': source.encode()})
    instance = RosBridgeClient(sys.executable)
    with pytest.raises(BridgeError) as error:
        instance.start(timeout=5)
    assert error.value.code == 'native_runtime_incompatible'
    assert 'CPython 3.12 / Linux x86_64' in str(error.value)
    assert instance._process is None and instance._source_dir is None


def test_native_ros_stdout_is_reserved_for_protocol(tmp_path):
    """An explicitly fake ROS installation tests fd isolation, not ROS readiness."""
    source = Path(__file__).resolve().parents[1] / "ros_integration/bridge/assets/worker.py.txt"
    worker = tmp_path / "worker.py"
    worker.write_bytes(source.read_bytes())
    packages = {
        "rclpy/__init__.py": '''
import os
print("python ROS log", flush=True)
os.write(1, b"native ROS log\\n")
initialized = False
def init(args):
    global initialized
    initialized = True
def create_node(name):
    class Node:
        def destroy_node(self): pass
    return Node()
def spin_once(node, timeout_sec): pass
def ok(): return initialized
def shutdown():
    global initialized
    initialized = False
''',
        "rclpy/qos.py": '''
class QoSProfile:
    def __init__(self, **kwargs): pass
class ReliabilityPolicy:
    RELIABLE = 1
qos_profile_sensor_data = object()
''',
        "sensor_msgs/__init__.py": "",
        "sensor_msgs/msg/__init__.py": "class Image: pass\n",
        "std_msgs/__init__.py": "",
        "std_msgs/msg/__init__.py": "class String: pass\n",
    }
    for relative, content in packages.items():
        path = tmp_path / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content, encoding="utf-8")
    instance = RosBridgeClient(sys.executable, worker_path=worker)
    try:
        assert instance.start()["available"] is True
        assert instance.request("status")["available"] is True
    finally:
        instance.stop()
    assert "python ROS log" in instance.stderr_tail
    assert "native ROS log" in instance.stderr_tail


def test_selected_python_is_not_replaced_on_launch_failure(tmp_path):
    instance = RosBridgeClient(tmp_path / "missing-python.exe")
    with pytest.raises(BridgeError) as error:
        instance.start(timeout=0.1)
    assert error.value.code == "launch_failed"
    assert instance._process is None
    assert instance._source_dir is None


def test_bad_handshake_is_cleaned_up(tmp_path):
    worker = tmp_path / "worker.py"
    worker.write_text(FAKE_WORKER.replace("'protocol_version': 1", "'protocol_version': 2"))
    instance = RosBridgeClient(sys.executable, worker_path=worker)
    with pytest.raises(BridgeError) as error:
        instance.start(timeout=15)
    assert error.value.code == "protocol_version"
    assert instance._process is None
