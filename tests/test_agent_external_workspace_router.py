"""One workspace router keeps interleaved and revoked application leases separate."""

from io import BytesIO
import json
import os
from pathlib import Path
import shutil
import socket
import subprocess
import sys
import threading

from mcp_types.methods import SERVER_RESULTS
import pytest

from ai_agent.external import client as client_module
from ai_agent.external.client import ClientError, serve_stdio
from ai_agent.external.connection import remove_connection, write_connection
from ai_agent.external.shared_workspace import SIDECARS
from ai_agent.external.workspace_router import (
    MAX_CATALOG_BYTES, MAX_POINTER_BYTES, TOOL_NAMES, WorkspaceRouter,
)
from tests.test_agent_external_client import (  # noqa: F401
    LoopbackApplication, StdioClient, application_endpoint, patient, wait_until,
)


A = "a" * 32
B = "b" * 32
MODERN_META = {"io.modelcontextprotocol/protocolVersion": "2026-07-28",
               "io.modelcontextprotocol/clientCapabilities": {},
               "io.modelcontextprotocol/clientInfo": {"name": "router-test", "version": "1"}}


def setup_router(tmp_path):
    registry = tmp_path / "connections"
    registry.mkdir(mode=0o700)
    catalog = tmp_path / "catalog.json"
    catalog.write_text(json.dumps({"scope": "task", "instructions": "Use the exact handoff.", "tools": [{
        "name": name, "description": "Screph tool", "inputSchema": {
            "type": "object", "properties": {"connection_id": {
                "type": "string", "pattern": "^[0-9a-f]{32}$"}}, "required": ["connection_id"]}}
        for name in sorted(TOOL_NAMES)]}), encoding="utf-8")
    return WorkspaceRouter(registry, catalog)


def publish(router, connection_id, path):
    pointer = router.registry / (connection_id + ".json")
    pointer.write_text(json.dumps({"connection_path": str(path.absolute())}), encoding="utf-8")
    pointer.chmod(0o600)
    return pointer


def call(connection_id=A, *, name="screph_context", request_id=1, arguments=None):
    args = {"connection_id": connection_id}
    if arguments:
        args.update(arguments)
    return {"jsonrpc": "2.0", "id": request_id, "method": "tools/call",
            "params": {"name": name, "arguments": args}}


def stdio(router, requests):
    output = BytesIO()
    data = b"".join(json.dumps(request).encode() + b"\n" for request in requests)
    assert serve_stdio(router, BytesIO(data), output) == 0
    return [json.loads(line) for line in output.getvalue().splitlines()], output.getvalue()


def test_same_process_interleaves_two_endpoints_and_revokes_only_exact_lease(tmp_path):
    router = setup_router(tmp_path)
    with application_endpoint(tmp_path / "a") as (path_a, _config_a, requests_a):
        with application_endpoint(tmp_path / "b") as (path_b, _config_b, requests_b):
            publish(router, A, path_a)
            publish(router, B, path_b)
            rows, output = stdio(router, [call(A, name="screph_call", request_id="a1"),
                                          call(B, name="screph_call", request_id="b1"),
                                          call(A, name="screph_call", request_id="a2")])
            order = [row["id"] for row in rows]  # each connection keeps its own order
            assert sorted(order) == ["a1", "a2", "b1"] and order.index("a1") < order.index("a2")
            assert [request["id"] for request in requests_a] == ["a1", "a2"]
            assert [request["id"] for request in requests_b] == ["b1"]
            remove_connection(path_a)
            rows, more = stdio(router, [call(A, request_id="revoked"), call(B, request_id="b2")])
            rows = {row["id"]: row for row in rows}
            assert rows["revoked"]["error"]["code"] == -32000
            assert "result" in rows["b2"]
            assert [request["id"] for request in requests_b] == ["b1", "b2"]
            assert len(requests_a) == 2
            assert b"external-test-private-token" not in output + more
            (router.registry / (B + ".json")).unlink()
            rows, _ = stdio(router, [call(B)])
            assert "error" in rows[0]
            assert len(requests_b) == 2


@pytest.mark.parametrize("selector", [None, "", "../" + A, A.upper(), "a" * 31, "a" * 33, 3, {}, "c" * 32])
def test_missing_unknown_or_malformed_selector_never_falls_back(tmp_path, selector):
    router = setup_router(tmp_path)
    with application_endpoint(tmp_path / "a") as (path, _config, requests):
        publish(router, A, path)
        request = call(selector)
        if selector is None:
            request["params"]["arguments"].pop("connection_id")
        rows, output = stdio(router, [request])
        assert "error" in rows[0]
        assert requests == []
        assert str(path).encode() not in output


def test_forwarding_preserves_full_envelope_and_strips_only_outer_selector(tmp_path):
    router = setup_router(tmp_path)
    with application_endpoint(tmp_path / "a") as (path, _config, requests):
        publish(router, A, path)
        request = call(A, name="screph_call", request_id="modern", arguments={
            "name": "owner.tool", "arguments": {"connection_id": "domain-data", "id": 7}})
        request["params"]["_meta"] = MODERN_META
        request["_meta"] = {"trace": "top-level"}
        request["extension"] = {"preserve": True}
        original = json.loads(json.dumps(request))
        reply = router.exchange(request)
        expected = json.loads(json.dumps(request))
        del expected["params"]["arguments"]["connection_id"]
        assert requests == [expected]
        assert request == original
        assert reply["id"] == "modern"
        assert requests[0]["params"]["arguments"]["arguments"]["connection_id"] == "domain-data"


@pytest.mark.parametrize("name", sorted(TOOL_NAMES))
def test_each_tool_requires_its_own_selector(tmp_path, name):
    router = setup_router(tmp_path)
    request = call(name=name)
    del request["params"]["arguments"]["connection_id"]
    rows, _ = stdio(router, [request])
    assert "error" in rows[0]


def test_local_legacy_and_modern_discovery_do_not_need_or_select_lease(tmp_path):
    router = setup_router(tmp_path)
    initialize = router.exchange({"jsonrpc": "2.0", "id": 1, "method": "initialize",
                                  "params": {"protocolVersion": "2025-11-25"}})
    assert initialize["result"]["protocolVersion"] == "2025-11-25"
    assert initialize["result"]["serverInfo"]["name"] == "screph_workspace"
    for method in ("server/discover", "tools/list"):
        result = router.exchange({"jsonrpc": "2.0", "id": method, "method": method,
                                  "params": {"_meta": MODERN_META}})["result"]
        SERVER_RESULTS[method, "2026-07-28"].model_validate(result)  # Every field the revision requires.
        assert result["resultType"] == "complete"
        assert (result["ttlMs"], result["cacheScope"]) == (0, "private")
        assert result["_meta"]["io.modelcontextprotocol/serverInfo"]["name"] == "screph_workspace"
        if method == "server/discover":
            assert result["supportedVersions"] == ["2026-07-28"]
            assert result["instructions"] == initialize["result"]["instructions"] == "Use the exact handoff."
        else:
            assert {tool["name"] for tool in result["tools"]} == TOOL_NAMES
    legacy = router.exchange({"jsonrpc": "2.0", "id": 2, "method": "tools/list"})["result"]
    assert set(legacy) == {"tools"}  # Earlier revisions do not know the caching fields.
    assert router.exchange({"jsonrpc": "2.0", "id": 3, "method": "ping"})["result"] == {}
    unsupported = router.exchange({"jsonrpc": "2.0", "id": 4, "method": "server/discover",
                                  "params": {"_meta": {**MODERN_META,
                                      "io.modelcontextprotocol/protocolVersion": "2030-01-01"}}})
    assert unsupported["error"]["code"] == -32022


@pytest.mark.parametrize("kind", ["relative", "oversize", "extra", "malformed"])
def test_pointer_shape_absolute_path_and_size_are_required(tmp_path, kind):
    router = setup_router(tmp_path)
    pointer = publish(router, A, tmp_path / "descriptor.json")
    values = {"relative": {"connection_path": "relative/connection.json"},
              "extra": {"connection_path": str(tmp_path / "descriptor.json"), "bearer": "secret"},
              "malformed": []}
    if kind == "oversize":
        pointer.write_bytes(b" " * (MAX_POINTER_BYTES + 1))
    else:
        pointer.write_text(json.dumps(values[kind]), encoding="utf-8")
    rows, output = stdio(router, [call()])
    assert "error" in rows[0]
    assert b"secret" not in output


@pytest.mark.skipif(os.name == "nt", reason="POSIX mode and link guards")
@pytest.mark.parametrize("kind", ["directory_mode", "file_mode", "pointer_link", "registry_link"])
def test_pointer_privacy_and_link_guards(tmp_path, kind):
    router = setup_router(tmp_path)
    with application_endpoint(tmp_path / "a") as (path, _config, requests):
        pointer = publish(router, A, path)
        if kind == "directory_mode":
            router.registry.chmod(0o755)
        elif kind == "file_mode":
            pointer.chmod(0o644)
        elif kind == "pointer_link":
            original = pointer.rename(pointer.with_suffix(".original"))
            pointer.symlink_to(original)
        else:
            original = router.registry.rename(tmp_path / "original-registry")
            router.registry.symlink_to(original, target_is_directory=True)
        rows, _ = stdio(router, [call()])
        assert "error" in rows[0]
        assert requests == []


def test_catalog_read_is_bounded_and_rejects_unknown_tools(tmp_path):
    router = setup_router(tmp_path)
    router.catalog.write_bytes(b" " * (MAX_CATALOG_BYTES + 1))
    with pytest.raises(ClientError):
        router.exchange({"jsonrpc": "2.0", "id": 1, "method": "tools/list"})
    rows, _ = stdio(router, [call(name="unknown")])
    assert "error" in rows[0]


def test_client_named_in_the_handshake_is_named_to_the_application(tmp_path):
    from ai_agent.external.activity import ExternalAgentActivity
    from runtime.agent_hosts.mcp_server import AuthenticatedLoopbackMcpServer, McpToolSpec
    from ai_agent.external.connection import write_connection
    router = setup_router(tmp_path)
    activity = ExternalAgentActivity()
    names = {}
    indicator = threading.Lock()

    def observe(_name, arguments, received):
        # Reads can arrive in either order. Sample the indicator for this call.
        with indicator:
            activity.record_call("screph_context", received.client)
            names[arguments["source"]] = activity.snapshot()["current_client"]
        return {}

    with AuthenticatedLoopbackMcpServer(server_name="router-test", call_tool=observe,
            catalog=lambda: (McpToolSpec("screph_context", "Read", {"type": "object"}),),
            pass_call=True, client_signal=activity.client_signal) as server:
        path = tmp_path / "private" / "connection.json"
        write_connection(path, server.config)
        publish(router, A, path)
        modern = call(A, request_id=2, arguments={"source": "metadata"})
        modern["params"]["_meta"] = MODERN_META
        rows, _ = stdio(router, [
            {"jsonrpc": "2.0", "id": 0, "method": "initialize", "params": {
                "protocolVersion": "2025-11-25", "clientInfo": {"name": "codex-mcp-client", "version": "1"}}},
            call(A, arguments={"source": "handshake"}), modern])
        assert all("result" in row and not row["result"].get("isError") for row in rows), rows
    assert names == {"handshake": "codex-mcp-client", "metadata": "router-test"}


def test_copied_router_runs_with_stdlib_only_and_exact_selected_endpoint(tmp_path):
    router = setup_router(tmp_path)
    copied = tmp_path / "standalone"
    copied.mkdir()
    source = Path(__file__).parents[1] / "ai_agent" / "external"
    for name in SIDECARS:
        shutil.copyfile(source / name, copied / name)
    with application_endpoint(tmp_path / "a") as (path, _config, requests):
        publish(router, A, path)
        script = "import runpy,sys; sys.path.insert(0,sys.argv.pop(1)); path=sys.argv.pop(1); runpy.run_path(path,run_name='__main__')"
        completed = subprocess.run([sys.executable, "-I", "-S", "-c", script, str(copied),
            str(copied / "workspace_router.py"), "--registry", str(router.registry),
            "--catalog", str(router.catalog), "--stdio"],
            input=b"".join(json.dumps(row).encode() + b"\n" for row in (
                {"jsonrpc": "2.0", "id": "discover", "method": "server/discover", "params": {"_meta": MODERN_META}},
                call(A, request_id="standalone"))),
            stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=180, check=True)
        discovered, reply = map(json.loads, completed.stdout.splitlines())
        assert discovered["result"]["instructions"] == "Use the exact handoff."
        assert reply["id"] == "standalone"
        assert len(requests) == 1
        assert "connection_id" not in requests[0]["params"]["arguments"]
        assert completed.stderr == b""
        assert b"external-test-private-token" not in completed.stdout


def test_changes_queue_per_connection_and_presence_names_only_used_connections(tmp_path, monkeypatch):
    monkeypatch.setattr(client_module, "SIGNAL_SECONDS", 0.05)
    router = setup_router(tmp_path)
    applications = {identity: LoopbackApplication(tmp_path / identity, identity=identity) for identity in (A, B, "c" * 32)}
    first, second, unused = applications.values()
    try:
        for identity, application in applications.items():
            publish(router, identity, application.descriptor)
        release = first.hold["screph_call"] = threading.Event()
        agent = StdioClient(router)
        agent.send("initialize", 0, protocolVersion="2025-11-25")
        agent.tool(1, "screph_call", connection_id=A, name="canvas.inspect", arguments={})
        agent.tool(2, "screph_finish", connection_id=A, answer="Done")
        wait_until(lambda: first.calls)
        agent.tool(3, "screph_call", connection_id=B, name="canvas.inspect", arguments={})
        assert agent.payload(3) == {"done": "screph_call"}
        agent.tool(4, "screph_context", connection_id=A)
        assert agent.payload(4) == {"done": "screph_context"}
        assert [call.name for call in first.calls] == ["screph_call", "screph_context"]
        release.set()
        assert agent.payload(1) == {"done": "screph_call"}
        assert agent.payload(2) == {"done": "screph_finish"}
        wait_until(lambda: first.signals and second.signals)
        session = first.calls[0].session
        assert len(session) == 32 and second.calls[0].session == session
        first.close()  # an ended connection is not asked again and does not hold up the others
        seen = len(second.signals)
        wait_until(lambda: len(second.signals) > seen + 2)
        assert agent.close() == 0
        assert second.signals[-1] == {"kind": "bye", "session": session}
        assert unused.signals == []
    finally:
        for application in applications.values():
            application.close()


def test_presence_outlives_an_application_that_is_too_busy_to_answer(tmp_path, monkeypatch):
    monkeypatch.setattr(client_module, "SIGNAL_TIMEOUT", 0.3)
    router = setup_router(tmp_path)
    with socket.create_server(("127.0.0.1", 0)) as busy:
        path = write_connection(tmp_path / "busy" / "connection.json", {
            "url": f"http://127.0.0.1:{busy.getsockname()[1]}/mcp/", "http_headers": {"Authorization": "Bearer " + A}})
        publish(router, A, path)
        router._named[A] = client_module.ScrephClient(path)
        assert router.signal("alive")
        remove_connection(path)
        assert not router.signal("alive")


def test_withdrawal_goes_to_the_connection_of_the_call(tmp_path):
    router = setup_router(tmp_path)
    first, second = (LoopbackApplication(tmp_path / identity, identity=identity) for identity in (A, B))
    try:
        for identity, application in ((A, first), (B, second)):
            publish(router, identity, application.descriptor)
            application.hold["screph_call"] = threading.Event()
        agent = StdioClient(router)
        agent.tool(1, "screph_call", connection_id=A, name="wait", arguments={})
        agent.tool(2, "screph_call", connection_id=B, name="wait", arguments={})
        wait_until(lambda: first.calls and second.calls)
        agent.send("notifications/cancelled", requestId=2)
        wait_until(lambda: second.signals)
        second.hold["screph_call"].set(), first.hold["screph_call"].set()
        assert agent.close() == 0
        assert [row["id"] for row in agent.messages] == [1] and first.signals == []
        assert second.signals[0]["call"] == second.calls[0].number
    finally:
        first.close(), second.close()
