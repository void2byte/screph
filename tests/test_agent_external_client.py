"""External lease transport: private credentials, bounded MCP and revocation."""

from collections import namedtuple
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from io import BytesIO
import json
import os
from pathlib import Path
import queue
import socket
import subprocess
import sys
import threading
import time

import pytest

from ai_agent.external import client as client_module
from ai_agent.external.client import ClientError, ScrephClient, serve_stdio
from ai_agent.external.connection import (
    ConnectionDescriptor, ConnectionError, read_connection, remove_connection,
    validate_url, write_connection,
)


@contextmanager
def application_endpoint(tmp_path, *, status=200, response=None):
    requests = []
    bearer = "external-test-private-token"

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *_args):
            pass

        def do_POST(self):
            assert self.headers["Authorization"] == "Bearer " + bearer
            request = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            if self.path == "/signal/":  # an application without a receiver of client signals
                self.send_response(400)
                self.end_headers()
                return
            requests.append(request)
            body = json.dumps(response if response is not None else {
                "jsonrpc": "2.0", "id": request["id"], "result": {"observed": request["params"]},
            }).encode()
            self.send_response(status)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Location", "http://192.0.2.1/stolen")
            self.end_headers()
            self.wfile.write(body)

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.01}, daemon=True)
    thread.start()
    config = {"url": f"http://127.0.0.1:{server.server_port}/mcp",
              "http_headers": {"Authorization": "Bearer " + bearer}}
    path = write_connection(tmp_path / "private" / "connection.json", config)
    try:
        yield path, config, requests
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=3)


PATIENCE = 60  # a loaded computer can leave a test process without processor time for many seconds
Call = namedtuple("Call", "name arguments number session")


class LoopbackApplication:
    """An application whose tools the test holds; it understands the stdio wrapper's signals."""

    def __init__(self, directory, *, identity="a" * 32, tools=("screph_app_status",)):
        self.identity, self.tools = identity, tools
        self.calls, self.signals = [], []
        self.hold = {}  # tool name -> Event that lets the tool answer
        self.lose = set()  # tools that work, but whose answer is lost
        self.status = {"status": "ready", "ui_ready": True, "instance_id": identity, "pid": os.getpid()}
        application = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *_args):
                pass

            def do_POST(self):
                body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                if self.headers["Authorization"] != "Bearer " + identity:
                    self.send_error(403)
                elif self.path == "/signal/":
                    application.signals.append({**body, "session": self.headers["Screph-Client-Session"]})
                    self.send_response(204)
                    self.end_headers()
                else:
                    self.reply(body, application.answer(self, body))

            def reply(self, request, result):
                if result is None:
                    self.connection.shutdown(socket.SHUT_RDWR)
                    self.close_connection = True
                    return
                body = json.dumps({"jsonrpc": "2.0", "id": request["id"], "result": result}).encode()
                self.send_response(200)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                try:
                    self.wfile.write(body)
                except OSError:  # the process that asked has ended
                    pass

        class Server(ThreadingHTTPServer):
            daemon_threads, block_on_close, request_queue_size = True, False, 64

        self.server = Server(("127.0.0.1", 0), Handler)
        threading.Thread(target=self.server.serve_forever, kwargs={"poll_interval": 0.01}, daemon=True).start()
        self.descriptor = write_connection(directory / "connection.json", {
            "url": f"http://127.0.0.1:{self.server.server_port}/mcp/",
            "http_headers": {"Authorization": "Bearer " + identity}})

    def answer(self, handler, request):
        method, params = request["method"], request.get("params", {})
        if method == "initialize":
            return {"protocolVersion": "2025-06-18", "capabilities": {"tools": {"listChanged": False}},
                    "instructions": "Rules of " + self.identity}
        if method == "tools/list":
            return {"tools": [{"name": name, "description": "Tool", "inputSchema": {"type": "object"}}
                              for name in self.tools]}
        if method != "tools/call":
            return {}
        call = Call(params["name"], params.get("arguments", {}),
                    handler.headers["Screph-Client-Call"], handler.headers["Screph-Client-Session"])
        self.calls.append(call)
        held = self.hold.get(call.name)
        while held is not None and not held.wait(0.01):
            if self.withdrawn(call):
                break
        if call.name in self.lose:
            return None
        payload = self.status if call.name == "screph_app_status" else {"done": call.name}
        return {"content": [{"type": "text", "text": json.dumps(payload)}]}

    def withdrawn(self, call):
        return any(row["kind"] == "cancel" and (row["session"], row["call"]) == (call.session, call.number)
                   for row in tuple(self.signals))

    def named(self, name):
        return [call for call in tuple(self.calls) if call.name == name]

    def close(self, *, crash=False):
        if not crash:
            remove_connection(self.descriptor)
        self.server.shutdown()
        self.server.server_close()


class StdioClient:
    """The agent's side of one stdio process: sends lines and reads the answers as they come."""

    def __init__(self, server):
        self.messages, self.code = [], None
        self._lines = queue.Queue()
        self._news = threading.Condition()
        self._thread = threading.Thread(target=self._serve, args=(server,), daemon=True)
        self._thread.start()

    def _serve(self, server):
        self.code = serve_stdio(server, self, self)

    def readline(self, _limit):
        return self._lines.get()

    def write(self, data):
        assert data.endswith(b"\n") and data.count(b"\n") == 1  # one whole message at a time
        with self._news:
            self.messages.append(json.loads(data))
            self._news.notify_all()

    def flush(self):
        pass

    def send(self, method, request_id=None, **params):
        message = {"jsonrpc": "2.0", "method": method, "params": params}
        if request_id is not None:
            message["id"] = request_id
        self._lines.put(json.dumps(message).encode() + b"\n")

    def tool(self, request_id, name, /, **arguments):
        self.send("tools/call", request_id, name=name, arguments=arguments)

    def answer(self, request_id):
        def found():
            return next((row for row in self.messages
                         if type(row.get("id")) is type(request_id) and row["id"] == request_id), None)
        with self._news:
            assert self._news.wait_for(found, PATIENCE), f"no answer to {request_id!r}"
            return found()

    def payload(self, request_id):
        return json.loads(self.answer(request_id)["result"]["content"][0]["text"])

    def close(self):
        self._lines.put(b"")
        self._thread.join(PATIENCE)
        assert not self._thread.is_alive(), "the process did not end"
        return self.code


def wait_until(condition):
    deadline = time.monotonic() + PATIENCE
    while not condition():
        assert time.monotonic() < deadline, "the expected state did not come"
        time.sleep(0.01)


@pytest.fixture(autouse=True)
def patient(monkeypatch):
    monkeypatch.setattr(client_module, "SIGNAL_TIMEOUT", PATIENCE, raising=False)
    monkeypatch.setattr(client_module, "WAIT_RELEASE_SECONDS", PATIENCE, raising=False)


@pytest.fixture
def application(tmp_path):
    application = LoopbackApplication(tmp_path / "application")
    yield application
    application.close()


@pytest.mark.parametrize("url", [
    "https://127.0.0.1:1/mcp", "http://192.0.2.1:1/mcp", "http://localhost:1/mcp",
    "http://127.0.0.1/mcp", "http://user:pass@127.0.0.1:1/mcp",
    "http://127.0.0.1:1/mcp?bearer=x", "http://127.0.0.1:1/mcp#fragment",
    "http://[::ffff:192.0.2.1]:1/mcp", "http://127.0.0.1:1/\nheader", 123,
])
def test_descriptor_rejects_non_loopback_and_ambiguous_endpoints(url):
    with pytest.raises(ConnectionError):
        validate_url(url)


def test_private_descriptor_roundtrip_and_revocation(tmp_path):
    with application_endpoint(tmp_path) as (path, config, _requests):
        descriptor = read_connection(path)
        assert descriptor.url == config["url"]
        assert descriptor.bearer == "external-test-private-token"
        assert descriptor.bearer not in repr(descriptor)
        assert descriptor.bearer not in path.read_text()
        if os.name != "nt":
            assert path.stat().st_mode & 0o777 == 0o600
            assert path.parent.stat().st_mode & 0o777 == 0o700
        else:
            assert json.loads(path.read_text())["protection"] == "windows-dpapi"
        client = ScrephClient(path)
        client.catalog()
        remove_connection(path)
        remove_connection(path)
        with pytest.raises(ConnectionError):
            client.catalog()


def test_descriptor_never_replaces_an_existing_file(tmp_path):
    path = tmp_path / "private" / "connection.json"
    descriptor = ConnectionDescriptor("http://127.0.0.1:7777/mcp", "token")
    write_connection(path, descriptor)
    original = path.read_bytes()
    with pytest.raises(FileExistsError):
        write_connection(path, descriptor)
    assert path.read_bytes() == original


@pytest.mark.skipif(os.name == "nt", reason="POSIX permissions")
def test_descriptor_denies_public_permissions_and_symlinks(tmp_path):
    path = write_connection(tmp_path / "private" / "connection.json",
                            ConnectionDescriptor("http://127.0.0.1:7777/mcp", "token"))
    path.chmod(0o644)
    with pytest.raises(ConnectionError):
        read_connection(path)
    path.chmod(0o600)
    alias = path.parent / "alias.json"
    alias.symlink_to(path)
    with pytest.raises(ConnectionError):
        read_connection(alias)
    path.parent.chmod(0o755)
    with pytest.raises(ConnectionError):
        read_connection(path)


def test_sdk_routes_current_tool_names_and_does_not_use_environment_proxy(tmp_path, monkeypatch):
    monkeypatch.setenv("HTTP_PROXY", "http://192.0.2.1:1")
    monkeypatch.setenv("NO_PROXY", "")
    with application_endpoint(tmp_path) as (path, _config, requests):
        client = ScrephClient(path)
        client.context()
        client.catalog()
        client.status()
        client.call("canvas.inspect", {"id": "x"})
        client.tool("screph_skills", {"query": "canvas"})
        assert [row["params"]["name"] for row in requests] == [
            "screph_context", "screph_catalog", "screph_status", "screph_call", "screph_skills"]
        assert requests[3]["params"]["arguments"] == {
            "name": "canvas.inspect", "arguments": {"id": "x"}}


def test_transport_does_not_follow_redirect_or_retry_mutation(tmp_path):
    with application_endpoint(tmp_path, status=302) as (path, _config, requests):
        with pytest.raises(ClientError):
            ScrephClient(path).call("canvas.rename", {"name": "one"})
        assert len(requests) == 1


@pytest.mark.parametrize("response", [
    {"jsonrpc": "2.0", "id": 2, "result": {}},
    {"jsonrpc": "2.0", "id": 1, "result": {}, "error": {}},
    {"jsonrpc": "2.0", "id": 1, "error": {"message": "external-test-private-token"}},
])
def test_invalid_or_error_response_is_sanitized(tmp_path, response):
    with application_endpoint(tmp_path, response=response) as (path, _config, _requests):
        with pytest.raises(ClientError) as failure:
            ScrephClient(path).catalog()
        assert "external-test-private-token" not in str(failure.value)


def test_version_negotiation_preserves_required_error_data_without_diagnostics(tmp_path):
    response = {"jsonrpc": "2.0", "id": "unsupported", "error": {
        "code": -32022, "message": "external-test-private-token", "data": {
            "supported": ["2026-07-28"], "requested": "2030-01-01", "secret": "private"}}}
    with application_endpoint(tmp_path, status=400, response=response) as (path, _config, _requests):
        reply = ScrephClient(path).exchange({"jsonrpc": "2.0", "id": "unsupported", "method": "server/discover",
            "params": {"_meta": {"io.modelcontextprotocol/protocolVersion": "2030-01-01"}}})
        assert reply["error"] == {"code": -32022, "message": "Screph MCP request rejected.",
                                   "data": {"supported": ["2026-07-28"], "requested": "2030-01-01"}}


def test_stdio_preserves_ids_skips_notifications_and_never_logs_secrets(tmp_path):
    with application_endpoint(tmp_path) as (path, _config, requests):
        source = BytesIO(b'\n'.join([
            b'{"jsonrpc":"2.0","method":"notifications/initialized"}',
            b'{"jsonrpc":"2.0","id":"init","method":"initialize","params":{"protocolVersion":"2025-03-26"}}',
            b'{"jsonrpc":"2.0","id":7,"method":"tools/list"}',
            b'{"jsonrpc":"2.0","id":8,"method":"tools/call","params":{"name":"screph_catalog","arguments":{}}}',
            b'{"jsonrpc":"2.0","id":9,"method":"unknown"}',
            b'not json',
        ]) + b'\n')
        output = BytesIO()
        assert serve_stdio(ScrephClient(path), source, output) == 0
        rows = [json.loads(row) for row in output.getvalue().splitlines()]
        # Reading does not wait for a change, so only initialize has a fixed place.
        assert rows[0]["id"] == "init"
        rows = {row["id"]: row for row in rows}
        assert set(rows) == {"init", 7, 8, 9, None}
        assert rows[9]["error"]["code"] == -32601
        assert rows[None]["error"]["code"] == -32600
        assert len(requests) == 3
        assert b"external-test-private-token" not in output.getvalue()


def test_stdio_limits_input_without_calling_server(monkeypatch):
    monkeypatch.setattr("ai_agent.external.client.MAX_REQUEST_BYTES", 20)
    output = BytesIO()
    assert serve_stdio(ScrephClient("absent"), BytesIO(b"x" * 21), output) == 2
    assert output.getvalue() == b""


def test_stdio_preserves_existing_image_responses_larger_than_eight_mib(tmp_path):
    # Simulate base64 image transport; decoding or an image/model provider is
    # outside this proxy. A real allowed 16 MiB PNG encodes to about 22 MiB.
    image_data = "A" * (9 * 1024 * 1024)
    response = {"jsonrpc": "2.0", "id": 21, "result": {"content": [
        {"type": "image", "data": image_data, "mimeType": "image/png"}]}}
    with application_endpoint(tmp_path, response=response) as (path, _config, requests):
        output = BytesIO()
        request = b'{"jsonrpc":"2.0","id":21,"method":"tools/call","params":{"name":"screph_context","arguments":{}}}\n'
        assert serve_stdio(ScrephClient(path), BytesIO(request), output) == 0
        assert len(output.getvalue()) > 8 * 1024 * 1024
        reply = json.loads(output.getvalue())
        assert reply["id"] == 21
        assert reply["result"]["content"][0]["data"] == image_data
        assert len(requests) == 1


def test_stdio_preserves_modern_envelope_id_and_capabilities(tmp_path):
    request = {"jsonrpc": "2.0", "id": "discover-1", "method": "server/discover",
               "params": {"_meta": {"io.modelcontextprotocol/protocolVersion": "2026-07-28",
                                    "io.modelcontextprotocol/clientCapabilities": {"roots": {}},
                                    "io.modelcontextprotocol/clientInfo": {"name": "external", "version": "1"}}},
               "_meta": {"trace": "preserve-top-level"}}
    with application_endpoint(tmp_path) as (path, _config, requests):
        output = BytesIO()
        assert serve_stdio(ScrephClient(path), BytesIO(json.dumps(request).encode() + b"\n"), output) == 0
        assert json.loads(output.getvalue())["id"] == "discover-1"
        assert requests == [request]


def test_client_uses_actual_stateless_application_mcp_transport(tmp_path, monkeypatch):
    from runtime.agent_hosts.mcp_server import AuthenticatedLoopbackMcpServer, McpToolSpec

    # Uvicorn's platform query uses Windows WMI; transport coverage needs no hardware discovery.
    monkeypatch.setattr("platform.system", lambda: "Windows" if os.name == "nt" else "Linux")
    calls = []

    def call(name, arguments, received):
        calls.append((name, arguments, received.client.name))
        return {"status": "ok", "tools": ["canvas.inspect"]}

    with AuthenticatedLoopbackMcpServer(
        server_name="screph_external_client_test",
        catalog=lambda: (McpToolSpec("screph_catalog", "Read catalog", {"type": "object"}),),
        call_tool=call, pass_call=True,
    ) as server:
        path = write_connection(tmp_path / "private" / "connection.json", server.config)
        client = ScrephClient(path)
        assert "protocolVersion" in client.rpc("initialize", {
            "protocolVersion": "2025-03-26", "capabilities": {},
            "clientInfo": {"name": "screph_external", "version": "1"}})
        assert client.rpc("tools/list")["tools"][0]["name"] == "screph_catalog"
        result = client.catalog()
        assert not result.get("isError")
        assert json.loads(result["content"][0]["text"])["tools"] == ["canvas.inspect"]
        # The application learns the name the client gave itself.
        assert calls == [("screph_catalog", {}, "screph_external")]
        modern_meta = {"io.modelcontextprotocol/protocolVersion": "2026-07-28",
                       "io.modelcontextprotocol/clientCapabilities": {},
                       "io.modelcontextprotocol/clientInfo": {"name": "external", "version": "1"}}
        discovery = client.exchange({"jsonrpc": "2.0", "id": "discover-real", "method": "server/discover",
                                     "params": {"_meta": modern_meta}})
        assert "2026-07-28" in discovery["result"]["supportedVersions"]
        modern_catalog = client.exchange({"jsonrpc": "2.0", "id": "modern-call", "method": "tools/call",
                                          "params": {"name": "screph_catalog", "arguments": {}, "_meta": modern_meta}})
        assert not modern_catalog["result"].get("isError")
        # The modern envelope names the client on the call itself.
        assert calls[-1] == ("screph_catalog", {}, "external")
        server.close()
        with pytest.raises(ClientError):
            client.catalog()


def test_reading_does_not_wait_for_a_change_or_another_wait(application):
    release = application.hold["screph_app_open_document"] = application.hold["screph_app_inbox"] = threading.Event()
    agent = StdioClient(ScrephClient(application.descriptor))
    agent.tool(1, "screph_app_open_document")
    agent.tool(2, "screph_app_inbox", timeout_seconds=20)
    wait_until(lambda: len(application.calls) == 2)
    agent.tool(3, "screph_app_status")
    agent.tool(4, "screph_app_task_tool", task_id="t", tool="screph_status", arguments={})
    agent.send("tools/list", 5)
    assert "result" in agent.answer(3) and "result" in agent.answer(4) and "result" in agent.answer(5)
    agent.tool(6, "screph_context")
    agent.tool(7, "screph_app_task_tool", task_id="t", tool="screph_context", arguments={})
    agent.tool(8, "screph_app_project_vcs", operation="preview_merge")
    assert all("result" in agent.answer(n) for n in (6, 7, 8))
    assert not release.is_set() and len(agent.messages) == 6
    release.set()
    assert "result" in agent.answer(1) and "result" in agent.answer(2)
    assert agent.close() == 0


def test_changes_run_one_at_a_time_in_the_order_of_the_client(application):
    release = application.hold["screph_app_task_tool"] = threading.Event()
    agent = StdioClient(ScrephClient(application.descriptor))
    names = ["screph_app_task_tool", "screph_app_save_document", "screph_call", "screph_app_new_tool"]
    # A domain action and an unknown tool must both keep their place.
    for number, name in enumerate(names):
        agent.tool(number, name, tool="screph_call")
    wait_until(lambda: application.calls)
    agent.tool("read", "screph_app_status")
    agent.answer("read")
    assert [call.name for call in application.calls] == ["screph_app_task_tool", "screph_app_status"]
    release.set()
    agent.answer(3)
    assert [call.name for call in application.calls if call.name != "screph_app_status"] == names
    assert agent.close() == 0


def test_client_withdraws_a_waiting_and_a_running_call(application):
    release = application.hold["screph_app_open_document"] = threading.Event()
    application.hold["screph_app_inbox"] = threading.Event()
    agent = StdioClient(ScrephClient(application.descriptor))
    agent.tool(1, "screph_app_open_document")
    agent.tool("1", "screph_app_save_document")
    agent.tool(2, "screph_app_new_document")
    agent.tool(3, "screph_app_inbox", timeout_seconds=20)
    wait_until(lambda: len(application.calls) == 2)
    agent.send("notifications/cancelled", requestId="1")
    agent.send("notifications/cancelled", requestId=3)
    for unknown in (99, None, ["1"], {"id": 1}):
        agent.send("notifications/cancelled", requestId=unknown)
    wait_until(lambda: application.signals)
    wait, = application.named("screph_app_inbox")
    assert {row["kind"] for row in application.signals} == {"cancel"}
    assert {(row["session"], row["call"]) for row in application.signals} == {(wait.session, wait.number)}
    release.set()
    agent.answer(2)  # the change behind the withdrawn one keeps its place
    agent.send("notifications/cancelled", requestId=2)  # already answered
    assert agent.close() == 0
    assert {row["id"] for row in agent.messages} == {1, 2}
    assert not application.named("screph_app_save_document")


def test_stop_and_withdrawal_pass_when_every_parallel_place_is_taken(application):
    application.hold["screph_app_inbox"] = threading.Event()
    agent = StdioClient(ScrephClient(application.descriptor))
    for number in range(16):
        agent.tool(number, "screph_app_inbox", timeout_seconds=20)
    wait_until(lambda: len(application.calls) == 16)
    agent.tool("read", "screph_app_status")
    agent.tool("stop", "screph_app_cancel_task", task_id="t")
    agent.tool("input", "screph_app_input_emergency_stop")
    agent.answer("stop"), agent.answer("input")
    assert not application.named("screph_app_status")
    agent.send("notifications/cancelled", requestId=5)
    agent.answer("read")  # takes the place the withdrawn wait has freed
    assert agent.close() == 0


def test_process_reports_presence_until_the_input_closes(application, monkeypatch):
    monkeypatch.setattr(client_module, "SIGNAL_SECONDS", 0.05)
    agent = StdioClient(ScrephClient(application.descriptor))
    agent.tool(1, "screph_app_status")
    agent.answer(1)
    assert application.signals == []  # the client has not introduced itself yet
    agent.send("initialize", 2, protocolVersion="2025-06-18", clientInfo={"name": "agent"})
    wait_until(lambda: len(application.signals) >= 3)
    agent.tool(3, "screph_app_save_document")
    agent.answer(3)
    assert agent.close() == 0
    kinds = [row["kind"] for row in application.signals]
    assert kinds == ["alive"] * (len(kinds) - 1) + ["bye"]
    first, second = application.calls
    assert len(first.session) == 32 and first.number != second.number
    assert {row["session"] for row in application.signals} == {first.session, second.session} == {first.session}
    ScrephClient(application.descriptor).tool("screph_app_status")  # a single command is not a session
    assert application.calls[-1].session is None and application.calls[-1].number is None


def test_closing_input_finishes_accepted_calls_and_releases_waits(application):
    release = application.hold["screph_app_open_document"] = threading.Event()
    application.hold["screph_app_inbox"] = threading.Event()
    agent = StdioClient(ScrephClient(application.descriptor))
    agent.send("initialize", 0)
    agent.tool(1, "screph_app_open_document")
    agent.tool(2, "screph_app_save_document")
    agent.tool(3, "screph_app_inbox", timeout_seconds=25)
    wait_until(lambda: application.named("screph_app_inbox") and application.named("screph_app_open_document"))
    threading.Timer(0.3, release.set).start()
    assert agent.close() == 0
    assert {row["id"] for row in agent.messages} == {0, 1, 2, 3}
    assert application.signals[-1]["kind"] == "bye"


def test_a_wait_that_ignores_the_signal_does_not_hold_the_exit(tmp_path, monkeypatch):
    monkeypatch.setattr(client_module, "WAIT_RELEASE_SECONDS", 0.2)
    application = LoopbackApplication(tmp_path / "application")
    release = application.hold["screph_app_inbox"] = threading.Event()
    monkeypatch.setattr(application, "withdrawn", lambda _call: False)
    try:
        agent = StdioClient(ScrephClient(application.descriptor))
        agent.tool(1, "screph_app_inbox", timeout_seconds=25)
        wait_until(lambda: application.calls)
        assert agent.close() == 0
        assert agent.messages == []
    finally:
        release.set()
        application.close()


def test_failed_call_does_not_stop_the_changes_behind_it():
    class Broken(ScrephClient):
        def exchange(self, request, call=None):
            if request["id"] == 1:
                raise KeyError("unexpected")
            return {"jsonrpc": "2.0", "id": request["id"], "result": {}}

    agent = StdioClient(Broken("absent"))
    agent.tool(1, "screph_call")
    agent.tool(2, "screph_call")
    assert agent.answer(1)["error"]["code"] == -32000
    assert agent.answer(2)["result"] == {}
    assert agent.close() == 0


@pytest.mark.parametrize("reader", ["leaves", "stays"])
def test_process_ends_quietly_with_its_client(application, reader):
    # The client of a stdio server can disappear while its input pipe stays open.
    process = subprocess.Popen(
        [sys.executable, "-S", str(Path(client_module.__file__)), "--connection", str(application.descriptor), "--stdio"],
        stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    try:
        process.stdin.write(b'{"jsonrpc":"2.0","id":1,"method":"initialize"}\n')
        process.stdin.flush()
        assert json.loads(process.stdout.readline())["id"] == 1
        if reader == "leaves":
            process.stdout.close()
            process.stdin.write(b'{"jsonrpc":"2.0","id":2,"method":"tools/list"}\n')
            process.stdin.flush()
        else:
            process.stdin.close()
        assert process.wait(PATIENCE) == 0
        assert process.stderr.read() == b""
    finally:
        process.kill()
        for stream in (process.stdin, process.stdout, process.stderr):
            try:
                stream.close()
            except OSError:
                pass
        process.wait()


def test_errors_tell_a_closed_application_from_a_lost_answer(application):
    from ai_agent.external.client import ApplicationClosed, ResultUnknown

    client = ScrephClient(application.descriptor)
    application.lose.add("screph_app_save_document")
    with pytest.raises(ResultUnknown):
        client.tool("screph_app_save_document")
    assert len(application.named("screph_app_save_document")) == 1  # never repeated
    assert client.signal("alive")
    application.close(crash=True)
    with pytest.raises(ApplicationClosed):
        client.tool("screph_app_save_document")
    assert not client.signal("alive")


def test_signals_reach_the_actual_application_server(tmp_path, monkeypatch):
    from runtime.agent_hosts.mcp_server import AuthenticatedLoopbackMcpServer, McpToolSpec

    monkeypatch.setattr("platform.system", lambda: "Windows" if os.name == "nt" else "Linux")
    waits, signals = [], []

    def call(name, arguments, call):
        waits.append(call)
        return {"withdrawn": call.cancelled.wait(PATIENCE)}

    with AuthenticatedLoopbackMcpServer(
        server_name="screph_signal_test", call_tool=call, pass_call=True,
        catalog=lambda: (McpToolSpec("screph_app_inbox", "Wait", {"type": "object"}),),
        client_signal=lambda client, kind: signals.append((client, kind)),
    ) as server:
        path = write_connection(tmp_path / "private" / "connection.json", server.config)
        agent = StdioClient(ScrephClient(path))
        agent.send("initialize", 1, protocolVersion="2025-06-18", capabilities={},
                   clientInfo={"name": "agent", "version": "1"})
        agent.answer(1)
        agent.tool(2, "screph_app_inbox", timeout_seconds=20)
        wait_until(lambda: waits)
        agent.send("notifications/cancelled", requestId=2)
        wait_until(lambda: waits[0].cancelled.is_set())
        assert agent.close() == 0
        assert [row["id"] for row in agent.messages] == [1]
    assert {kind for _client, kind in signals} == {"alive", "bye"} and signals[-1][1] == "bye"
    assert {client for client, _kind in signals} == {waits[0].client}
    assert waits[0].client.name == "agent"
