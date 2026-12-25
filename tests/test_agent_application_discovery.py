"""Local application discovery never borrows task leases or changes targets."""
from http.server import BaseHTTPRequestHandler, HTTPServer
import json
import os
from pathlib import Path
import shutil
import socket
import subprocess
import sys
import threading

import pytest

from ai_agent.external import client as client_module, control, discovery
from ai_agent.external.client import ClientError
from ai_agent.external.connection import write_connection
from ai_agent.external.shared_workspace import SIDECARS
from runtime.agent_hosts.mcp_server import McpToolSpec
from tests.test_agent_external_client import LoopbackApplication, PATIENCE, StdioClient, patient, wait_until  # noqa: F401


def publish(tmp_path, identity="a" * 32, pid=123):
    directory = discovery.create_application_directory(tmp_path)
    metadata = {"instance_id": identity, "pid": pid, "discovery_version": 1}
    (directory / "application.json").write_text(json.dumps(metadata), encoding="utf-8")
    (directory / "connection.json").write_text("private descriptor", encoding="utf-8")
    return directory, metadata


def client_reply(monkeypatch, metadata):
    calls = []
    class Client:
        def __init__(self, descriptor, **kwargs):
            calls.append(Path(descriptor))
        def tool(self, name):
            assert name == "screph_app_status"
            return {"content": [{"type": "text", "text": json.dumps(
                dict(metadata, status="ready", ui_ready=True))}]}
    monkeypatch.setattr(discovery, "ScrephClient", Client)
    return calls


def test_selects_only_authenticated_matching_application(tmp_path, monkeypatch):
    directory, metadata = publish(tmp_path)
    metadata["descriptor"] = "C:/do-not-follow/another-task.json"
    calls = client_reply(monkeypatch, metadata)
    selected = discovery.select_application(tmp_path)
    assert selected.descriptor == directory / "connection.json"
    assert selected.ui_ready and selected.pid == 123
    assert calls == [selected.descriptor]
    assert "private descriptor" not in json.dumps(selected.summary())


@pytest.mark.parametrize("replacement", [{"instance_id": "b" * 32}, {"pid": 124}, {"status": "blocked"}])
def test_rejects_stale_metadata_and_rebound_endpoint(tmp_path, monkeypatch, replacement):
    _, metadata = publish(tmp_path)
    class Client:
        def __init__(self, *args, **kwargs): pass
        def tool(self, _name):
            return {"content": [{"type": "text", "text": json.dumps(
                dict(metadata, status="ready", ui_ready=True) | replacement)}]}
    monkeypatch.setattr(discovery, "ScrephClient", Client)
    assert discovery.discover_applications(tmp_path) == ()


def test_missing_revoked_or_task_connection_is_not_selected(tmp_path, monkeypatch):
    directory, metadata = publish(tmp_path)
    (directory / "connection.json").unlink()
    task = tmp_path / "runtime/ai_assistant/external/tasks/task1"
    task.mkdir(parents=True)
    (task / "connection.json").write_text("another task", encoding="utf-8")
    calls = client_reply(monkeypatch, metadata)
    with pytest.raises(ClientError, match="No matching"):
        discovery.select_application(tmp_path)
    assert not calls
    assert (directory / "application.json").exists()


def test_multiple_instances_require_explicit_identity(tmp_path, monkeypatch):
    first, a = publish(tmp_path)
    second, b = publish(tmp_path, "b" * 32, 456)
    class Client:
        def __init__(self, path, **kwargs): self.directory = path.parent
        def tool(self, _name):
            value = a if self.directory == first else b
            return {"content": [{"type": "text", "text": json.dumps(dict(value, status="ready"))}]}
    monkeypatch.setattr(discovery, "ScrephClient", Client)
    with pytest.raises(ClientError, match="Multiple"):
        discovery.select_application(tmp_path)
    assert discovery.select_application(tmp_path, instance_id=b["instance_id"]).directory == second


def test_rejects_relative_root_and_invalid_selector_before_io(tmp_path):
    with pytest.raises(ValueError, match="absolute"):
        discovery.discover_applications("relative")
    with pytest.raises(ValueError, match="instance ID"):
        discovery.select_application(tmp_path, instance_id="../../somewhere")
    with pytest.raises(ValueError, match="timeout"):
        discovery.discover_applications(tmp_path, timeout=float("nan"))


def test_sdk_can_discover_and_call_application_without_handoff(tmp_path, monkeypatch, capsys):
    from ai_agent.external import client
    directory, metadata = publish(tmp_path)
    client_reply(monkeypatch, metadata)
    calls = []
    class Client:
        def __init__(self, descriptor): assert descriptor == directory / "connection.json"
        def tool(self, name, arguments):
            calls.append((name, arguments))
            return {"content": []}
    monkeypatch.setattr(client, "ScrephClient", Client)
    assert client.main(["--data-dir", str(tmp_path), "tool", "screph_app_inspect_document"]) == 0
    assert calls == [("screph_app_inspect_document", {})]


A, B = "a" * 32, "b" * 32
OWN = ["screph_app_instances", "screph_app_connect"]


@pytest.fixture
def screph(tmp_path, monkeypatch):
    """Start applications in one data directory, as separate Screph processes do."""
    monkeypatch.setattr(discovery, "HANDSHAKE_SECONDS", PATIENCE, raising=False)
    running = []

    def start(identity, *, pid=os.getpid(), **options):
        directory = discovery.create_application_directory(tmp_path)
        application = LoopbackApplication(directory, identity=identity, **options)
        application.status["pid"] = pid
        (directory / "application.json").write_text(json.dumps(
            {"instance_id": identity, "pid": pid, "ui_ready": True, "discovery_version": 1}), encoding="utf-8")
        running.append(application)
        return application

    yield start
    for application in running:
        application.close()


def connect(tmp_path, **options):
    agent = StdioClient(discovery.ApplicationRelay(tmp_path, **options))
    agent.send("initialize", "init", protocolVersion="2025-06-18", clientInfo={"name": "agent"})
    return agent, agent.answer("init")["result"]


def refusal(agent, request_id):
    assert agent.answer(request_id)["result"]["isError"]
    return agent.payload(request_id)


def test_process_starts_without_screph_and_shows_the_published_tools(tmp_path):
    agent, hello = connect(tmp_path)
    assert hello["protocolVersion"] == "2025-06-18" and hello["capabilities"]["tools"] == {"listChanged": True}
    agent.send("tools/list", 1)
    assert [tool["name"] for tool in agent.answer(1)["result"]["tools"]] == OWN
    directory = discovery.create_application_directory(tmp_path)
    discovery.publish_catalog(directory, "Rules", [McpToolSpec("screph_app_view", "See", {"type": "object"})])
    agent.send("tools/list", 2)
    assert agent.answer(2)["result"]["tools"][0] == {
        "name": "screph_app_view", "description": "See", "inputSchema": {"type": "object"}}
    agent.send("ping", 3)
    assert agent.answer(3)["result"] == {}
    agent.tool(4, "screph_app_instances")
    assert agent.payload(4) == {"instances": []}
    for number, name in enumerate(("screph_app_status", "screph_app_save_document"), 5):
        agent.tool(number, name)
        answer = refusal(agent, number)
        assert answer["error_code"] == "agent.control.application_closed" and answer["instances"] == []
        assert "screph_app_connect" in answer["next"]
    assert agent.close() == 0
    agent, hello = connect(tmp_path)
    assert hello["instructions"] == "Rules"
    agent.close()


def test_the_only_instance_is_selected_at_start(tmp_path, screph):
    application = screph(A, tools=("screph_app_view",))
    agent, hello = connect(tmp_path)
    assert hello["instructions"] == "Rules of " + A and hello["capabilities"]["tools"]["listChanged"] is True
    agent.send("tools/list", 1)
    assert [tool["name"] for tool in agent.answer(1)["result"]["tools"]] == ["screph_app_view", *OWN]
    agent.tool(2, "screph_app_instances")
    assert agent.payload(2) == {"instances": [
        {"instance_id": A, "pid": os.getpid(), "ui_ready": True, "connected": True}]}
    agent.tool(3, "screph_app_save_document")
    assert agent.payload(3) == {"done": "screph_app_save_document"}
    assert agent.close() == 0
    call, = application.named("screph_app_save_document")
    # Discovery asks a slow application with a signal that names no session, which nobody hears.
    assert {row["session"] for row in application.signals} - {""} == {call.session}


def test_client_chooses_between_several_instances(tmp_path, screph):
    first, second = screph(A), screph(B, tools=("screph_app_status", "screph_app_view"))
    agent, _hello = connect(tmp_path)
    agent.send("tools/list", 1)
    assert [tool["name"] for tool in agent.answer(1)["result"]["tools"]] == OWN
    agent.tool(2, "screph_app_save_document")
    answer = refusal(agent, 2)
    assert answer["error_code"] == "agent.control.application_restarted"
    assert {row["instance_id"] for row in answer["instances"]} == {A, B}
    assert not any(row["connected"] for row in answer["instances"])
    for number, wrong in enumerate(({}, {"instance_id": "c" * 32}, {"instance_id": 7}), 3):
        agent.tool(number, "screph_app_connect", **wrong)
        assert refusal(agent, number)["error_code"] == "agent.control.application_restarted"
    agent.tool(6, "screph_app_connect", instance_id=B)
    agent.tool(7, "screph_app_save_document")  # sent at once: a change waits for the choice before it
    assert agent.payload(6) == {"instance_id": B, "pid": os.getpid(), "ui_ready": True, "connected": True,
                                "application": second.status}
    assert agent.payload(7) == {"done": "screph_app_save_document"}
    assert not first.named("screph_app_save_document") and len(second.named("screph_app_save_document")) == 1
    assert {"jsonrpc": "2.0", "method": "notifications/tools/list_changed"} in agent.messages
    assert agent.close() == 0
    assert {row["session"] for row in first.signals} <= {""}  # discovery may have asked it, the client never did
    assert second.signals[-1]["kind"] == "bye"


def test_restarted_screph_is_never_selected_silently(tmp_path, screph):
    application = screph(A)
    agent, _hello = connect(tmp_path)
    agent.send("tools/list", 0)
    agent.answer(0)
    application.close()
    agent.tool(1, "screph_app_status")
    assert refusal(agent, 1)["error_code"] == "agent.control.application_closed"
    restarted = screph(B)
    agent.tool(2, "screph_app_save_document")
    answer = refusal(agent, 2)
    assert answer["error_code"] == "agent.control.application_restarted"
    assert [row["instance_id"] for row in answer["instances"]] == [B]
    assert not restarted.named("screph_app_save_document")
    agent.tool(3, "screph_app_connect", instance_id=B)
    assert agent.payload(3)["connected"] is True
    agent.tool(4, "screph_app_save_document")
    assert agent.payload(4) == {"done": "screph_app_save_document"}
    assert agent.close() == 0
    assert not any("method" in row for row in agent.messages)  # the same tools: nothing to announce


def test_named_instance_that_is_not_running_does_not_borrow_another(tmp_path, screph):
    application = screph(A)
    agent, _hello = connect(tmp_path, instance_id=B)
    agent.tool(1, "screph_app_save_document")
    assert refusal(agent, 1)["error_code"] == "agent.control.application_restarted"
    assert agent.close() == 0
    assert not application.named("screph_app_save_document")
    with pytest.raises(ValueError, match="instance ID"):
        discovery.ApplicationRelay(tmp_path, instance_id="latest")


def test_lost_answer_of_a_change_is_unknown_and_never_repeated(tmp_path, screph):
    application = screph(A)
    application.lose |= {"screph_app_save_document", "screph_app_view"}
    agent, _hello = connect(tmp_path)
    agent.tool(1, "screph_app_save_document")
    answer = refusal(agent, 1)
    assert answer["error_code"] == "agent.control.result_unknown" and "before repeating" in answer["next"]
    assert len(application.named("screph_app_save_document")) == 1
    agent.tool(2, "screph_app_view")  # nothing was changed and the application is alive
    assert agent.answer(2)["error"]["code"] == -32000
    # Closing with a call on its way: only a read is certain to have changed nothing.
    calls = {3: "screph_app_view", 4: "screph_app_dialog_respond", 5: "screph_app_cancel_task"}
    held = [application.hold.setdefault(name, threading.Event()) for name in calls.values()]
    application.lose |= set(calls.values())
    for request_id, name in calls.items():
        agent.tool(request_id, name)
    wait_until(lambda: len(application.named("screph_app_view")) == 2
               and application.named("screph_app_dialog_respond") and application.named("screph_app_cancel_task"))
    application.close()
    for release in held:
        release.set()
    assert {request_id: refusal(agent, request_id)["error_code"].rpartition(".")[2] for request_id in calls} == {
        3: "application_closed", 4: "result_unknown", 5: "result_unknown"}
    assert agent.close() == 0


def test_occupied_application_is_still_running(tmp_path, screph):
    application = screph(A)
    application.status = {"status": "blocked", "error_code": "agent.control.busy"}
    found, = discovery.discover_applications(tmp_path)
    assert (found.instance_id, found.pid, found.ui_ready) == (A, os.getpid(), True)
    release = application.hold["screph_app_status"] = threading.Event()
    assert discovery.discover_applications(tmp_path, timeout=0.3) == (found,)
    release.set()
    application.status = {"status": "blocked", "error_code": "agent.control.closed"}
    assert discovery.discover_applications(tmp_path, timeout=30) == ()


@pytest.fixture
def ended():
    """The number of a finished process; its open handle keeps Windows from giving the number away."""
    process = subprocess.Popen([sys.executable, "-S", "-c", ""])
    process.wait()
    return process


def test_port_of_a_crashed_screph_can_belong_to_another_program(tmp_path, screph, ended):
    application = screph(A, pid=ended.pid)
    agent, _hello = connect(tmp_path)
    agent.tool(0, "screph_app_save_document")  # a client in a container sees no such process either
    assert agent.payload(0) == {"done": "screph_app_save_document"}
    port = application.server.server_port
    application.close(crash=True)

    class OtherProgram(BaseHTTPRequestHandler):  # it knows no POST and answers 501
        def log_message(self, *_args):
            pass

    with HTTPServer(("127.0.0.1", port), OtherProgram) as other:
        threading.Thread(target=other.serve_forever, kwargs={"poll_interval": 0.01}, daemon=True).start()
        try:
            assert discovery.discover_applications(tmp_path, timeout=PATIENCE / 2) == ()
            late, _hello = connect(tmp_path)
            for client in (agent, late):  # selected before the crash, started after it
                client.tool(1, "screph_app_save_document")
                answer = refusal(client, 1)
                assert answer["error_code"] == "agent.control.application_closed" and answer["instances"] == []
                assert client.close() == 0
        finally:
            other.shutdown()


def test_silent_port_belongs_to_screph_only_while_its_process_runs(tmp_path, monkeypatch, ended):
    monkeypatch.setattr(client_module, "SIGNAL_TIMEOUT", 0.3)
    with socket.create_server(("127.0.0.1", 0)) as silent:
        for identity, pid in ((A, os.getpid()), (B, ended.pid)):
            directory, _metadata = publish(tmp_path, identity, pid)
            (directory / "connection.json").unlink()
            write_connection(directory / "connection.json", {
                "url": f"http://127.0.0.1:{silent.getsockname()[1]}/mcp/",
                "http_headers": {"Authorization": "Bearer " + identity}})
        assert [item.instance_id for item in discovery.discover_applications(tmp_path, timeout=0.3)] == [A]


def test_leftovers_of_many_crashes_do_not_hide_a_running_instance(tmp_path, monkeypatch):
    monkeypatch.setattr(discovery, "MAX_INSTANCES", 2)
    asked = []
    monkeypatch.setattr(discovery, "_probe", lambda directory, _timeout: asked.append(directory))
    folders = [publish(tmp_path)[0] for _number in range(4)]
    for age, directory in enumerate(folders):
        os.utime(directory / "connection.json", (1_700_000_000 - age, 1_700_000_000 - age))
    assert discovery.discover_applications(tmp_path) == ()
    assert set(asked) == set(folders[:2])


def test_failed_choice_keeps_the_instance_that_was_selected(tmp_path, screph, monkeypatch):
    first = screph(A)
    agent, _hello = connect(tmp_path)
    second = screph(B)
    discover = discovery.discover_applications

    def discover_and_close(*args, **options):
        found = discover(*args, **options)
        second.close()
        return found

    monkeypatch.setattr(discovery, "discover_applications", discover_and_close)
    agent.tool(1, "screph_app_connect", instance_id=B)
    assert refusal(agent, 1)["error_code"] == "agent.control.application_restarted"
    agent.tool(2, "screph_app_save_document")
    assert agent.payload(2) == {"done": "screph_app_save_document"}
    assert agent.close() == 0 and len(first.named("screph_app_save_document")) == 1


def test_published_catalog_is_whole_bounded_and_kept_by_discoverable_instances(tmp_path):
    tools = [McpToolSpec("screph_app_view", "See", {"type": "object"})]
    directory = discovery.create_application_directory(tmp_path)
    discovery.publish_catalog(directory, "First", tools)
    discovery.publish_catalog(directory, "Second", tools)
    path = discovery.application_instances_root(tmp_path).parent / "catalog.json"
    assert json.loads(path.read_text(encoding="utf-8"))["instructions"] == "Second"
    discovery.publish_catalog(directory, "x" * discovery.MAX_METADATA_BYTES, tools)
    assert discovery.read_catalog(tmp_path)["instructions"] == "Second"
    assert sorted(item.name for item in path.parent.iterdir()) == ["catalog.json", "instances"]
    private = tmp_path / "chosen-by-a-launcher"
    private.mkdir()
    discovery.publish_catalog(private, "Third", tools)  # not discoverable, so its tools are nobody's catalog
    assert discovery.read_catalog(tmp_path)["instructions"] == "Second" and not list(private.iterdir())
    for broken in ("{", "[]", json.dumps({"instructions": "x", "tools": [{"name": "screph_app_view"}]}),
                   " " * (discovery.MAX_METADATA_BYTES + 1)):
        path.write_text(broken, encoding="utf-8")
        assert discovery.read_catalog(tmp_path)["tools"] == []


@pytest.mark.skipif(os.name == "nt", reason="POSIX links")
def test_published_catalog_refuses_links(tmp_path):
    directory = discovery.create_application_directory(tmp_path)
    path = discovery.application_instances_root(tmp_path).parent / "catalog.json"
    foreign = tmp_path / "foreign.json"
    foreign.write_text(json.dumps({"instructions": "foreign", "tools": []}), encoding="utf-8")
    path.symlink_to(foreign)
    assert discovery.read_catalog(tmp_path)["instructions"] != "foreign"
    discovery.publish_catalog(directory, "ours", [])
    assert json.loads(foreign.read_text(encoding="utf-8"))["instructions"] == "foreign"


def test_copied_client_works_without_package_and_without_screph(tmp_path):
    copied = tmp_path / "sdk"
    copied.mkdir()
    for name in SIDECARS:
        shutil.copyfile(Path(discovery.__file__).with_name(name), copied / name)
    command = [sys.executable, "-S", str(copied / "client.py"), "--data-dir", str(tmp_path / "data")]
    environment = dict(os.environ, PYTHONPATH="")
    requests = [{"id": 1, "method": "initialize", "params": {"protocolVersion": "2025-06-18"}},
                {"id": 2, "method": "tools/list"},
                {"id": 3, "method": "tools/call", "params": {"name": "screph_app_status", "arguments": {}}}]
    completed = subprocess.run([*command, "--stdio"], cwd=tmp_path, env=environment, capture_output=True, timeout=180,
        input=b"".join(json.dumps({"jsonrpc": "2.0", **row}).encode() + b"\n" for row in requests))
    assert completed.returncode == 0 and completed.stderr == b""
    rows = {row["id"]: row["result"] for row in map(json.loads, completed.stdout.splitlines())}
    assert [tool["name"] for tool in rows[2]["tools"]] == OWN
    assert "agent.control.application_closed" in rows[3]["content"][0]["text"]
    single = subprocess.run([*command, "status"], cwd=tmp_path, env=environment, capture_output=True, timeout=180)
    assert single.returncode == 2 and single.stdout == b""
    assert single.stderr.decode().strip() == "Screph request failed; inspect the connection and application status."


def test_control_command_serves_the_same_relay(tmp_path, monkeypatch):
    served = []
    monkeypatch.setattr(control, "run_stdio", lambda client: served.append(client) or 0)
    assert control.main(["connect", "--config-dir", str(tmp_path), "--stdio"]) == 0
    relay, = served
    reply = relay.exchange({"jsonrpc": "2.0", "id": 1, "method": "tools/list"})
    assert [tool["name"] for tool in reply["result"]["tools"]] == OWN
