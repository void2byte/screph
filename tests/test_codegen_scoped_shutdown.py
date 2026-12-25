"""Explicit Code close uses registry identity and native graceful delivery only."""
from dataclasses import asdict, replace
import json
import os
from pathlib import Path
from threading import get_ident
from types import SimpleNamespace

import pytest
from PySide6.QtCore import QObject

from ai_agent.external.bootstrap import ApplicationControl
from ai_agent.external.client import ScrephClient
from ide_interaction.codegen import agent_runtime as runtime, pro_agent_server as server
from optional_features import codegen, pro_agent
from tests.test_agent_external_session import remote, payload


@pytest.fixture
def registry(tmp_path, monkeypatch):
    records = tmp_path / "instances"
    records.mkdir()
    monkeypatch.setattr(runtime, "CODEGEN_INSTANCES_DIR", records)
    instances = [runtime.CodegenInstance(
        pid=12001 + n, process_create_time=1000.0 + n,
        instance_id=letter * 32, session_id=f"session-{n}",
        shutdown_request_path=str(tmp_path / f"shutdown-{n}.json"))
        for n, letter in enumerate("abc")]
    alive = {item.pid: item.process_create_time for item in instances}
    def process(pid):
        if pid not in alive:
            raise runtime.psutil.NoSuchProcess(pid)
        return SimpleNamespace(create_time=lambda: alive[pid], is_running=lambda: True)
    monkeypatch.setattr(runtime.psutil, "Process", process)
    monkeypatch.setattr(server, "terminate_codegen_instances",
                        lambda *_: pytest.fail("Graceful close must not terminate"))
    monkeypatch.setattr(server, "ensure_codegen_session",
                        lambda *_: pytest.fail("Shutdown must not create a session"))
    def publish(instance):
        (records / f"{instance.instance_id}.json").write_text(
            json.dumps({"registry_version": 1, **asdict(instance)}), encoding="utf-8")
    for item in instances:
        publish(item)
    return SimpleNamespace(instances=instances, alive=alive, publish=publish, directory=records)


def request(instances):
    return {"instances": [item.reference() for item in instances], "reason": "Close selected Code windows"}


def test_exact_batch_only_and_shared_mailbox_cannot_close_unselected_instance(registry):
    first, second, keeper = registry.instances
    shared = first.shutdown_request_path
    second = replace(second, shutdown_request_path=shared)
    keeper = replace(keeper, shutdown_request_path=shared)
    registry.publish(second)
    registry.publish(keeper)
    before = {path: path.read_bytes() for path in registry.directory.iterdir()}
    receipt = server.handle_codegen_instances_request_shutdown(request([first, second]))
    stored = runtime.get_codegen_shutdown_request_from_path(Path(shared))
    assert receipt["status"] == "shutdown_requested" and receipt["closure_status"] == "unknown"
    assert receipt["published_instances"] == [first.reference(), second.reference()]
    assert not receipt["issues"] and not receipt["unknown_instances"] and not receipt["not_dispatched_instances"]
    assert stored.target_instance_ids == (first.instance_id, second.instance_id)
    assert keeper.instance_id not in stored.target_instance_ids
    assert {path: path.read_bytes() for path in registry.directory.iterdir()} == before


@pytest.mark.parametrize("field,value", [
    ("pid", 7777), ("process_create_time", 1234.0),
    ("instance_id", "d" * 32), ("session_id", "different-session"),
])
def test_one_stale_reference_rejects_entire_batch_before_first_dispatch(registry, field, value):
    first, second, _ = registry.instances
    args = request([first, second])
    args["instances"][1][field] = value
    response = server.dispatch_json_rpc_request({"jsonrpc": "2.0", "id": "stale",
        "method": "codegen.instances.request_shutdown", "params": args})
    assert "error" in response
    assert not list(registry.directory.parent.glob("shutdown-*.json"))


@pytest.mark.parametrize("invalid", [
    {}, {"reason": "all"}, {"instances": []}, {"instances": [{"pid": 12001}]},
    {"instances": [{}] * 33}, {"instances": [], "session_id": "all"},
])
def test_missing_broad_or_unbounded_targets_never_dispatch(registry, invalid):
    with pytest.raises((ValueError, TypeError)):
        server.handle_codegen_instances_request_shutdown(invalid)
    assert not list(registry.directory.parent.glob("shutdown-*.json"))


def test_duplicate_or_extra_reference_fields_are_rejected(registry):
    item = registry.instances[0]
    for args in (request([item, item]),
                 {"instances": [{**item.reference(), "shutdown_request_path": "forged.json"}]},
                 {**request([item]), "reason": "\0"},
                 {**request([item]), "reason": "x" * 513}):
        with pytest.raises((ValueError, TypeError)):
            server.handle_codegen_instances_request_shutdown(args)
    assert not list(registry.directory.parent.glob("shutdown-*.json"))


def test_pid_reuse_between_listing_and_request_is_rejected(registry):
    first = registry.instances[0]
    registry.alive[first.pid] += 1
    with pytest.raises(runtime.CodegenRegistryError):
        server.handle_codegen_instances_request_shutdown(request([first]))
    assert not Path(first.shutdown_request_path).exists()


def test_late_identity_change_reports_partial_and_never_dispatches_stale_mailbox(registry, monkeypatch):
    first, second, _ = registry.instances
    writer = server.write_codegen_shutdown_request_file
    def publish_then_replace(path, message):
        result = writer(path, message)
        registry.alive[second.pid] += 1
        return result
    monkeypatch.setattr(server, "write_codegen_shutdown_request_file", publish_then_replace)
    receipt = server.handle_codegen_instances_request_shutdown(request([first, second]))
    assert receipt["status"] == "partial_dispatch"
    assert receipt["published_instances"] == [first.reference()]
    assert receipt["not_dispatched_instances"] == [second.reference()]
    assert receipt["closure_status"] == "unknown" and receipt["issues"][0]["code"] == "codegen.instance_changed"
    assert not Path(second.shutdown_request_path).exists()


def test_publication_failure_preserves_unknown_and_never_retries_or_uses_force(registry, monkeypatch):
    writer, calls = server.write_codegen_shutdown_request_file, []
    def fail_second(path, message):
        calls.append(path)
        if len(calls) == 2:
            raise OSError("mailbox publication failure")
        return writer(path, message)
    monkeypatch.setattr(server, "write_codegen_shutdown_request_file", fail_second)
    a, b, c = registry.instances
    receipt = server.handle_codegen_instances_request_shutdown(request([a, b, c]))
    assert receipt["status"] == "dispatch_unknown" and receipt["closure_status"] == "unknown"
    assert receipt["published_instances"] == [a.reference()]
    assert receipt["unknown_instances"] == [b.reference()]
    assert receipt["not_dispatched_instances"] == [c.reference()]
    assert len(calls) == 2 and "mailbox publication failure" in receipt["issues"][0]["message"]


@pytest.fixture
def owner_rpc(registry, monkeypatch):
    calls = []
    def invoke(method, params):
        calls.append((method, params, get_ident()))
        response = server.dispatch_json_rpc_request({"jsonrpc": "2.0", "id": "test",
                                                     "method": method, "params": params})
        if "error" in response:
            raise pro_agent.ProAgentError(response["error"]["message"])
        return response["result"]
    monkeypatch.setattr(pro_agent, "invoke_pro_agent", invoke)
    monkeypatch.setattr(codegen, "get_codegen_runtime_status", lambda: codegen.OptionalCapabilityStatus(True))
    return calls


def test_client_and_facade_forward_exact_refs_and_owner_unknown_outcome(registry, owner_rpc, monkeypatch):
    refs = [pro_agent.ProAgentCodegenInstance.from_reference(item.reference()) for item in registry.instances]
    monkeypatch.setattr(server, "write_codegen_shutdown_request_file",
                        lambda *_: (_ for _ in ()).throw(OSError("publication outcome unknown")))
    receipt = codegen.request_codegen_instances_shutdown(refs[:2], reason="reviewed close")
    assert receipt["status"] == "dispatch_unknown" and receipt["closure_status"] == "unknown"
    assert owner_rpc[-1][0] == "codegen.instances.request_shutdown"
    assert owner_rpc[-1][1] == {"instances": [item.reference() for item in refs[:2]], "reason": "reviewed close"}


@pytest.mark.parametrize("corruption", ["closed", "target", "missing"])
def test_client_rejects_forged_or_incomplete_close_receipt(registry, monkeypatch, corruption):
    first = registry.instances[0]
    receipt = server.handle_codegen_instances_request_shutdown(request([first]))
    if corruption == "closed":
        receipt["closure_status"] = "closed"
    elif corruption == "target":
        receipt["published_instances"] = [registry.instances[1].reference()]
    else:
        receipt["published_instances"] = []
    monkeypatch.setattr(pro_agent, "invoke_pro_agent", lambda *_: receipt)
    with pytest.raises(pro_agent.ProAgentError, match="unknown"):
        pro_agent.request_pro_agent_codegen_instances_shutdown(
            [pro_agent.ProAgentCodegenInstance.from_reference(first.reference())],
            reason="Close selected Code windows")


@pytest.fixture
def broker(qapp, qtbot, tmp_path):
    app = QObject()
    app.app = qapp
    directory = tmp_path / "control"
    directory.mkdir()
    control = ApplicationControl(app, directory)
    control.mark_ready()
    yield control
    control.close()
    qtbot.waitUntil(lambda: not control._cleanup.is_alive(), timeout=20000)


def test_mcp_uses_rpc_worker_and_exact_registry_refs_without_gui_dispatch(broker, owner_rpc, registry, qtbot):
    gui_thread = get_ident()
    gui_calls = []
    broker.requested.connect(lambda *_: gui_calls.append(True))
    client = ScrephClient(broker.descriptor)
    listed = payload(remote(qtbot, lambda: client.tool("screph_app_code_instances")))
    assert listed["status"] == "observed" and len(listed["instances"]) == 3
    ref = listed["instances"][0]["reference"]
    receipt = payload(remote(qtbot, lambda: client.tool("screph_app_code_request_shutdown", {"instances": [ref]})))
    assert receipt["status"] == "shutdown_requested" and receipt["closure_status"] == "unknown"
    assert receipt["published_instances"] == [ref] and not receipt["detached_dialogs_accessible"]
    assert all(thread != gui_thread for _method, _args, thread in owner_rpc)
    assert owner_rpc[0][1] == {"clean_stale": False}
    assert not gui_calls
    # A sent request leaves the still-live instance registered; no closed claim.
    still = payload(remote(qtbot, lambda: client.tool("screph_app_code_instances")))
    assert ref in [row["reference"] for row in still["instances"]]


def test_mcp_rejects_pid_only_and_main_process_before_owner_dispatch(broker, owner_rpc, qtbot):
    client = ScrephClient(broker.descriptor)
    invalid = remote(qtbot, lambda: client.tool("screph_app_code_request_shutdown", {"instances": [{"pid": 42}]}))
    assert invalid["isError"] and not owner_rpc
    keeper = {"pid": os.getpid(), "process_create_time": 1000.0,
              "instance_id": "a" * 32, "session_id": "keeper-main"}
    denied = payload(remote(qtbot, lambda: client.tool("screph_app_code_request_shutdown", {"instances": [keeper]})))
    assert denied["error_code"] == "agent.control.codegen_owner_error"
    assert "application process" in denied["owner_error"] and not owner_rpc


def test_registry_and_availability_errors_reach_mcp_instead_of_empty_success(broker, qtbot, monkeypatch):
    monkeypatch.setattr(codegen, "get_codegen_runtime_status", lambda: codegen.OptionalCapabilityStatus(False, "registry unavailable"))
    client = ScrephClient(broker.descriptor)
    error = payload(remote(qtbot, lambda: client.tool("screph_app_code_instances")))
    assert error["status"] == "blocked" and error["owner_error"] == "registry unavailable"
    assert "instances" not in error
    monkeypatch.setattr(codegen, "get_codegen_runtime_status", lambda: codegen.OptionalCapabilityStatus(True))
    def inaccessible(**_kwargs):
        raise pro_agent.ProAgentError("registry record cannot be verified")
    monkeypatch.setattr(codegen, "list_codegen_instances", inaccessible)
    error = payload(remote(qtbot, lambda: client.tool("screph_app_code_instances")))
    assert error["owner_error"] == "registry record cannot be verified" and "instances" not in error
