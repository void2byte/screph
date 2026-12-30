from concurrent.futures import ThreadPoolExecutor
from http.client import HTTPConnection
from urllib.parse import urlsplit

import pytest

from ide_interaction.codex_vscode import bridge_log_server as bridge


@pytest.fixture(autouse=True)
def isolated_listener(monkeypatch):
    monkeypatch.setattr(bridge, "_RUNNING", None)
    try:
        yield
    finally:
        bridge.stop_codex_bridge_log_server()


def test_concurrent_handoffs_share_a_listener_until_process_cleanup():
    with ThreadPoolExecutor(max_workers=4) as pool:
        endpoints = list(pool.map(lambda _: bridge.start_codex_bridge_log_server(), range(8)))
    assert len(set(endpoints)) == 1
    address = urlsplit(endpoints[0])
    assert address.hostname == "127.0.0.1"
    assert address.path == "/codex-bridge-log"
    server, thread = bridge._RUNNING

    # The editor sends logs after the original handoff has returned.
    connection = HTTPConnection(address.hostname, address.port, timeout=3)
    try:
        connection.request("POST", address.path, body=b'{"message":"delayed"}')
        assert connection.getresponse().status == 200
    finally:
        connection.close()

    bridge.stop_codex_bridge_log_server()
    bridge.stop_codex_bridge_log_server()
    assert not thread.is_alive()
    assert server.fileno() == -1
    assert bridge._RUNNING is None
    assert bridge.start_codex_bridge_log_server()
    assert bridge._RUNNING[0] is not server


def test_thread_start_failure_closes_bound_socket_and_allows_retry(monkeypatch):
    servers = []
    create = bridge.ThreadingHTTPServer

    def record_server(*args):
        servers.append(create(*args))
        return servers[-1]

    def fail_start(self):
        raise RuntimeError("thread unavailable")

    with monkeypatch.context() as patch:
        patch.setattr(bridge, "ThreadingHTTPServer", record_server)
        patch.setattr(bridge.threading.Thread, "start", fail_start)
        assert bridge.start_codex_bridge_log_server() is None
    assert servers[0].fileno() == -1
    assert bridge._RUNNING is None
    assert bridge.start_codex_bridge_log_server()
