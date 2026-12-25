"""Handoff carries only observed native turn facts from its exact result."""

from copy import deepcopy

import pytest

from ide_interaction.codegen.native_result_evidence import (
    native_execution_evidence_from_result, sanitize_native_execution_evidence,
)


def _result():
    return {"runtime_backend": "codex", "request_id": "owned-request",
        "recovery": {"native_thread_id": "owned-thread", "native_turn_id": "owned-turn"},
        "llm_metrics": {"profile_id": "saved-profile", "model": "selected-model",
            "usage": {"prompt_tokens": 10, "completion_tokens": 20, "total_tokens": 30,
                "cache_read_tokens": None, "usage_complete": True, "private_content": "must not persist"}}}


def test_projection_retains_actual_identity_usage_without_inventing_values():
    result = _result()
    projection = native_execution_evidence_from_result(result)
    assert projection == {"backend": "codex", "thread_id": "owned-thread", "turn_id": "owned-turn",
        "request_id": "owned-request", "profile_id": "saved-profile", "model": "selected-model",
        "usage": {"prompt_tokens": 10, "completion_tokens": 20, "total_tokens": 30,
                  "cache_read_tokens": None, "usage_complete": True}}
    assert sanitize_native_execution_evidence(projection) == projection
    result["llm_metrics"]["usage"] = {"usage_complete": False}
    assert native_execution_evidence_from_result(result)["usage"] == {"usage_complete": False}
    result["llm_metrics"] = {}
    assert "usage" not in native_execution_evidence_from_result(result)
    assert "model" not in native_execution_evidence_from_result(result)


@pytest.mark.parametrize("change", ["other_backend", "missing_ids", "long_id", "invalid_usage"])
def test_projection_rejects_unobserved_identity_and_invalid_usage(change):
    result = _result()
    if change == "other_backend":
        result["runtime_backend"] = "openhands"
    elif change == "missing_ids":
        result["recovery"] = {}
    elif change == "long_id":
        result["recovery"]["native_turn_id"] = "x" * 257
    else:
        result["llm_metrics"]["usage"] = {"total_tokens": -1, "prompt_tokens": True, "usage_complete": "yes"}
    projected = native_execution_evidence_from_result(result)
    if change == "invalid_usage":
        assert "usage" not in projected
    else:
        assert projected == {}


def test_worker_persists_projection_in_exact_delivery_terminal_result(qapp, tmp_path, monkeypatch):
    from ide_interaction.codegen.gui.workers import CodegenChatWorker
    request, store, delivery_id = _handoff_request(tmp_path)
    result = _result()
    result.update(handoff_delivery_id=delivery_id, success=True, text="Completed", workspace_changes=[])
    worker = CodegenChatWorker(request)
    worker._record_handoff_terminal(success=True, result=result)
    import json
    saved = store.delivery_snapshot(delivery_id)["results"]
    assert saved[0]["completion_status"] == "completed"
    payload = json.loads(saved[0]["result_json"])
    assert payload["native_execution"] == native_execution_evidence_from_result(result)
    assert "private_content" not in str(saved)


def test_worker_keeps_native_blocker_and_usage_when_handoff_verification_fails(qapp, tmp_path, monkeypatch):
    import json
    from types import SimpleNamespace
    from ide_interaction.codegen.gui import workers

    request, store, delivery_id = _handoff_request(tmp_path)
    result = _result()
    blocker = "Existing package is outside the workspace; no files were changed."
    error = "verification target does not exist: main.py"
    result.update(handoff_delivery_id=delivery_id, success=False, text=blocker,
                  details=error, workspace_changes=[])
    monkeypatch.setattr(workers, "inspect_agent_runtime_selection", lambda **kwargs: SimpleNamespace(
        selected_backend="codex", requested=True, vendored_sdk_present=False, runtime_ready=True,
        reasons=(), missing_modules=(), import_error=""))
    monkeypatch.setattr(workers, "create_chat_backend", lambda **kwargs: SimpleNamespace(
        backend_name="codex", execute_chat=lambda **kwargs: result))
    worker = workers.CodegenChatWorker(request)
    outcomes = []
    worker.finished_signal.connect(outcomes.append)
    worker.run()

    assert len(outcomes) == 1 and outcomes[0].success is False
    assert outcomes[0].error == error
    assert outcomes[0].payload["text"] == blocker
    assert outcomes[0].payload["llm_metrics"] == result["llm_metrics"]
    snapshot = store.delivery_snapshot(delivery_id)
    assert snapshot["delivery"]["state"] == "terminal"
    saved = snapshot["results"][0]
    assert saved["completion_status"] == "failed"
    assert saved["result_observability"] == "runtime"
    receipt = json.loads(saved["result_json"])
    assert receipt["success"] is False and receipt["assistant_text"] == blocker
    assert receipt["details"] == error and receipt["workspace_changes"] == []
    assert receipt["native_execution"] == native_execution_evidence_from_result(result)
    assert "private_content" not in str(snapshot)


def _handoff_request(tmp_path):
    import json
    from ide_interaction.agent_handoff_v2 import prepare_agent_handoff
    from ide_interaction.agent_handoff_v2.control_store import ControlStore
    from ide_interaction.codegen.agent_core.contracts import CodegenChatRequest
    from tests.test_agent_handoff_v2 import _canonical_payload
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    canonical = workspace / "project.json"
    canonical.write_text(json.dumps(_canonical_payload()), encoding="utf-8")
    store = ControlStore(tmp_path / "control.sqlite")
    prepared = prepare_agent_handoff(workspace=workspace, canonical_project_path=canonical,
        adapter_profile_id="screph_code", objective="Create a program", control_store=store)
    request = CodegenChatRequest(system_prompt="", user_message="Create a program", turn_id="owned-request",
        workspace_root=workspace, output_dir=workspace, preferred_backend="codex",
        handoff_control_store_path=store.path, project_handoff={"schema": "screph.agent_handoff.v2",
            "schema_version": "2.0.0", "task": prepared.intent.task.to_dict(),
            "transport": dict(prepared.bundle.transport), "transport_path": str(prepared.bundle.transport_path)})
    return request, store, prepared.intent.delivery.delivery_id


@pytest.mark.parametrize("phase", ["selection", "factory", "early_cancel"])
def test_worker_early_failure_is_host_observed_terminal_without_native_facts(qapp, tmp_path, monkeypatch, caplog, phase):
    import json
    import logging
    from types import SimpleNamespace
    from ide_interaction.codegen.gui import workers
    request, store, delivery_id = _handoff_request(tmp_path)
    def fail(**kwargs):
        raise RuntimeError("runtime preparation unavailable")
    if phase == "selection":
        monkeypatch.setattr(workers, "inspect_agent_runtime_selection", fail)
    else:
        monkeypatch.setattr(workers, "inspect_agent_runtime_selection", lambda **kwargs: SimpleNamespace(
            selected_backend="codex", requested=True, vendored_sdk_present=False, runtime_ready=True,
            reasons=(), missing_modules=(), import_error=""))
        monkeypatch.setattr(workers, "create_chat_backend", fail)
    worker = workers.CodegenChatWorker(request)
    if phase == "early_cancel":
        monkeypatch.setattr(worker, "isInterruptionRequested", lambda: True)
    outcomes = []
    worker.finished_signal.connect(outcomes.append)
    with caplog.at_level(logging.INFO, logger=workers.__name__):
        worker.run()
    assert len(outcomes) == 1
    snapshot = store.delivery_snapshot(delivery_id)
    assert snapshot["delivery"]["state"] == "terminal"
    result = snapshot["results"][0]
    assert result["completion_status"] == ("cancelled" if phase == "early_cancel" else "failed")
    assert result["result_observability"] == "host"
    payload = json.loads(result["result_json"])
    assert payload["success"] is False and payload["request_id"] == request.turn_id
    assert "native_execution" not in payload and payload["workspace_changes"] == []
    assert payload["host_phase"] == {"selection": "runtime_selection_started", "factory": "backend_creation_started",
                                    "early_cancel": "worker_started"}[phase]
    assert not any(row["kind"] == "turn_completed" for row in snapshot["evidence"])
    assert payload["host_phase"] in caplog.text


@pytest.mark.parametrize("case", ["foreign_delivery", "foreign_request", "tampered_task", "tampered_transport",
    "wrong_profile", "wrong_workspace", "wrong_bundle", "success_without_identity", "ordinary_request"])
def test_worker_terminal_refuses_unverified_or_foreign_authority(qapp, tmp_path, case):
    import json
    import sqlite3
    from dataclasses import replace
    from ide_interaction.codegen.gui.workers import CodegenChatWorker
    request, store, delivery_id = _handoff_request(tmp_path)
    result = {}
    success = False
    if case == "foreign_delivery":
        result["handoff_delivery_id"] = "another-delivery"
    elif case == "foreign_request":
        result["request_id"] = "another-request"
    elif case in {"tampered_task", "tampered_transport"}:
        handoff = deepcopy(request.project_handoff)
        if case == "tampered_task":
            handoff["task"]["objective"] = "Another objective"
        else:
            handoff["transport"]["delivery_id"] = "0" * 26
        request = replace(request, project_handoff=handoff)
    elif case in {"wrong_profile", "wrong_workspace", "wrong_bundle"}:
        with sqlite3.connect(store.path) as connection:
            if case == "wrong_profile":
                connection.execute("UPDATE deliveries SET adapter_profile_id=? WHERE delivery_id=?", ("managed_codex", delivery_id))
            elif case == "wrong_workspace":
                connection.execute("UPDATE deliveries SET materialization_plan_json=? WHERE delivery_id=?",
                    (json.dumps({"workspace": str(tmp_path)}), delivery_id))
            else:
                connection.execute("UPDATE deliveries SET bundle_path=? WHERE delivery_id=?", (str(tmp_path), delivery_id))
    elif case == "success_without_identity":
        success = True
    else:
        request = replace(request, project_handoff={})
        result["handoff_delivery_id"] = delivery_id
    CodegenChatWorker(request)._record_handoff_terminal(success=success, result=result)
    assert store.delivery_snapshot(delivery_id)["results"] == []


def test_detached_native_budget_guard_reports_failed_handoff_before_any_engine_call(qapp, tmp_path, monkeypatch):
    import json
    from types import SimpleNamespace
    from ide_interaction.codegen.agent_core.codex_backend import CodexCodegenChatBackend
    from ide_interaction.codegen.gui import workers
    request, store, delivery_id = _handoff_request(tmp_path)
    monkeypatch.setenv("SCREPH_MODEL_EXECUTION_POLICY_REQUIRED", "1")
    monkeypatch.setattr("llm.core.execution_policy.current_execution_policy", lambda: None)
    monkeypatch.setattr(workers, "inspect_agent_runtime_selection", lambda **kwargs: SimpleNamespace(
        selected_backend="codex", requested=True, vendored_sdk_present=False, runtime_ready=True,
        reasons=(), missing_modules=(), import_error=""))
    monkeypatch.setattr(workers, "create_chat_backend", lambda **kwargs: CodexCodegenChatBackend(
        project_json=None, output_dir=request.output_dir, settings_manager=None))
    def forbidden(*args, **kwargs):
        pytest.fail("budget guard must reject before account/native runtime access")
    monkeypatch.setattr("ide_interaction.codegen.agent_core.codex_backend.resolve_route", forbidden)
    monkeypatch.setattr("ide_interaction.codegen.agent_core.codex_backend.connect", forbidden)
    workers.CodegenChatWorker(request).run()
    snapshot = store.delivery_snapshot(delivery_id)
    result = snapshot["results"][0]
    assert result["completion_status"] == "failed" and result["result_observability"] == "host"
    payload = json.loads(result["result_json"])
    assert payload["host_phase"] == "backend_execution_started"
    assert "no model budget owner" in payload["details"]
    assert "native_execution" not in payload


def test_codex_preparation_failure_with_delivery_identity_is_only_host_evidence(qapp, tmp_path):
    from ide_interaction.codegen.gui.workers import CodegenChatWorker
    request, store, delivery_id = _handoff_request(tmp_path)
    CodegenChatWorker(request)._record_handoff_terminal(success=False,
        result={"handoff_delivery_id": delivery_id, "request_id": request.turn_id, "runtime_backend": "codex"},
        details="Selected model unavailable before native dispatch")
    snapshot = store.delivery_snapshot(delivery_id)
    assert snapshot["results"][0]["completion_status"] == "failed"
    assert snapshot["results"][0]["result_observability"] == "host"
    assert not any(row["kind"] == "turn_completed" for row in snapshot["evidence"])
