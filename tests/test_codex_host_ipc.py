"""Cross-process host borrowing without a second Codex process or raw RPC."""

from concurrent.futures import ThreadPoolExecutor
import json
from pathlib import Path
import subprocess
import sys
import time

import pytest

from runtime.agent_hosts.codex.client import CodexClient
from runtime.agent_hosts.codex.discovery import HostPublication
from runtime.agent_hosts.codex.errors import CodexError
from runtime.agent_hosts.codex.ipc import HostEndpoint, RemoteHost
from test_codex_shared_host import host_factory, start, turn


def test_another_python_process_borrows_existing_host_and_releases_only_its_chat(host_factory, tmp_path):
    host = host_factory[0]()
    endpoint = HostEndpoint(host, "ephemeral-test-credential")
    endpoint.start()
    try:
        with CodexClient(host, "coding") as code:
            tid = start(code, tmp_path)
            turn(code, tid)
            settings = {"port": endpoint.port, "token": endpoint.token, "epoch": host.epoch, "identity": host.identity}
            completed = subprocess.run([sys.executable, str(Path(__file__).parent / "fixtures/codex_host_borrower.py")],
                input=json.dumps(settings), text=True, capture_output=True, timeout=15,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
            assert completed.returncode == 0, completed.stderr
            result = json.loads(completed.stdout)
            assert result["pid"] == code.pid
            assert result["closed"] and code.running
            assert len(host_factory[1]) == 1
            with pytest.raises(CodexError):
                RemoteHost(**{**settings, "token": "wrong"}).info()
    finally:
        endpoint.close()


def test_remote_scope_and_client_loss_cleanup(host_factory, tmp_path):
    host = host_factory[0]()
    endpoint = HostEndpoint(host, "test-credential", lease_timeout=.05)
    endpoint.start()
    remote = RemoteHost(port=endpoint.port, token=endpoint.token, epoch=host.epoch, identity=host.identity)
    try:
        lease = remote.acquire("agent")
        tid = remote.request(lease, "thread/start", {"cwd": str(tmp_path), "model": "fixture"})["thread"]["id"]
        remote.request(lease, "turn/start", {"threadId": tid, "input": [{"type": "text", "text": "wait"}]})
        with pytest.raises(CodexError) as error:
            remote.request(lease, "process/spawn", {"command": "disallowed"})
        assert error.value.code == "scope_mismatch"
        deadline = time.monotonic() + 5
        while host.in_use and time.monotonic() < deadline:
            time.sleep(.05)
        assert not host.in_use and host.running
    finally:
        endpoint.close()


def test_registry_is_secret_free_and_live_incompatible_owner_is_never_replaced(host_factory, tmp_path):
    class Secrets:
        def __init__(self): self.values = {}
        def get_secret(self, key): return self.values.get(key, "")
        def set_secret(self, key, value): self.values[key] = value; return True
        def delete_secret(self, key): self.values.pop(key, None); return True

    host = host_factory[0]()
    secrets = Secrets()
    owner = HostPublication(tmp_path, host.identity, secrets_store=secrets)
    assert owner.existing_or_claim() is None
    owner.publish(host)
    try:
        registry = owner.registry.read_text()
        assert all(secret not in registry for secret in secrets.values.values())
        borrower = HostPublication(tmp_path, host.identity, secrets_store=secrets).existing_or_claim()
        assert borrower.info()["pid"] == host.info()["pid"]
        with pytest.raises(CodexError) as error:
            HostPublication(tmp_path, "different-runtime", secrets_store=secrets).existing_or_claim()
        assert error.value.code == "runtime_incompatible"
        assert len(host_factory[1]) == 1
    finally:
        owner.close()


def test_cancel_before_request_and_replay_never_dispatch_native_work(host_factory, tmp_path):
    host = host_factory[0]()
    endpoint = HostEndpoint(host, "test-token")
    endpoint.start()
    try:
        lease = endpoint.dispatch({"epoch": host.epoch, "operation": "acquire", "role": "agent"})
        scope = {"epoch": host.epoch, "lease_id": lease, "call_id": "cancelled-request"}
        endpoint.dispatch({**scope, "operation": "cancel"})
        packet = {**scope, "operation": "request", "method": "thread/start", "params": {"model": "fixture"}}
        with pytest.raises(CodexError) as cancelled:
            endpoint.dispatch(packet)
        assert cancelled.value.code == "cancelled"
        with pytest.raises(CodexError) as replay:
            endpoint.dispatch(packet)
        assert replay.value.code == "duplicate_request"
        assert all(row["method"] != "thread/start" for row in host.rpc.request("fixture/inspect")["requests"])
    finally:
        endpoint.close()


def test_remote_shutdown_detaches_borrower_without_stopping_owner(host_factory, tmp_path):
    host = host_factory[0]()
    endpoint = HostEndpoint(host, "test-token")
    endpoint.start()
    remote = RemoteHost(port=endpoint.port, token=endpoint.token, epoch=host.epoch, identity=host.identity)
    try:
        with CodexClient(host, "coding") as code:
            tid = start(code, tmp_path)
            turn(code, tid)
            borrower = CodexClient(remote, "agent")
            try:
                assert remote.shutdown() is True
                assert not remote.running
                assert code.running and host.running
                assert borrower.close() is True
                assert code.lease_id in host._leases
            finally:
                borrower.close()
    finally:
        endpoint.close()
