from __future__ import annotations

from ide_interaction.agent_handoff_v2.project_file_policy import all_project_file_policy

import hashlib
import json
from pathlib import Path
from types import SimpleNamespace

import jsonschema
import pytest

from ai_agent.adapters.project_workflow import ProjectWorkflowAgentAdapter, project_workflow_specs
from ai_agent.contracts import ActionRequest, ActionStatus, AgentContextSnapshot
from ide_interaction.codex_session import CodexSession


@pytest.fixture(autouse=True)
def _choose_copy_mode(monkeypatch):
    monkeypatch.setattr("ide_interaction.project_handoff_choice.choose_project_file_policy",
                        lambda *args, **kwargs: all_project_file_policy())


def _fixture(tmp_path):
    root = tmp_path / "host-selected"
    root.mkdir()
    holder = SimpleNamespace()
    canvas = SimpleNamespace(current_project_file_path="", parent=lambda: holder)
    holder.canvas_controller = canvas
    holder.action_handler = object()
    commands = SimpleNamespace(capture_turn_revision=lambda: SimpleNamespace(digest="a" * 64))
    adapter = ProjectWorkflowAgentAdapter(canvas, element_commands=commands)
    context = AgentContextSnapshot(source="test", metadata={"delegated_output_root": str(root)})
    return root, canvas, adapter, context


def _issued_receipt(adapter, canvas, project, root):
    from tests.test_agent_handoff_v2 import _canonical_payload
    project.write_text(json.dumps(_canonical_payload()), encoding="utf-8")
    canvas.current_project_file_path = str(project)
    return adapter._issue_saved_receipt(adapter._current_receipt(project), root)


@pytest.fixture
def owned_code_candidate(tmp_path, monkeypatch):
    from ide_interaction.agent_handoff_v2 import prepare_agent_handoff
    from ide_interaction.agent_handoff_v2.control_store import ControlStore
    root, canvas, adapter, context = _fixture(tmp_path)
    workspace = root / "sample"
    workspace.mkdir()
    project = workspace / "sample.json"
    receipt = _issued_receipt(adapter, canvas, project, root)
    store = ControlStore(tmp_path / "control.sqlite3")
    prepared = prepare_agent_handoff(project_file_policy=all_project_file_policy(), workspace=workspace, canonical_project_path=project,
        adapter_profile_id="screph_code", objective="Create a bounded program", control_store=store)
    delivery_id = prepared.intent.delivery.delivery_id
    dispatch = {"saved_receipt": receipt, "root": str(root), "workspace": str(workspace),
                "adapter_profile_id": "screph_code", "result": None, "cancellation": None}
    adapter._remember_delivery(delivery_id, dispatch)
    primary = workspace / prepared.intent.task.target["primary_file"]
    primary.write_bytes(b"print('generic fixture')\n")
    digest = hashlib.sha256(primary.read_bytes()).hexdigest()
    result = {"success": True, "request_id": "owned-code-request", "assistant_text": "Program created",
        "native_execution": {"backend": "codex", "request_id": "owned-code-request",
                             "thread_id": "owned-thread", "turn_id": "owned-turn"},
        "workspace_changes": [{"request_id": "owned-code-request", "path": str(primary),
            "change_status": "applied", "before_exists": False, "after_exists": True,
            "before": {"sha256_bytes": "sha256:" + hashlib.sha256(b"").hexdigest(), "size_bytes": 0},
            "after": {"sha256_bytes": "sha256:" + digest, "size_bytes": primary.stat().st_size}}]}
    store.record_external_evidence(delivery_id=delivery_id, kind="turn_completed", producer="screph_code",
                                  strength="runtime", summary={"success": True})
    store.record_agent_result(delivery_id=delivery_id, completion_status="completed",
                             result_observability="runtime", result=result)
    monkeypatch.setattr("ide_interaction.agent_handoff_v2.control_store.ControlStore", lambda: store)
    return SimpleNamespace(adapter=adapter, canvas=canvas, root=root, workspace=workspace, project=project,
        receipt=receipt, store=store, delivery_id=delivery_id, primary=primary, digest=digest, result=result,
        prepared=prepared, context=context)


def test_host_candidate_resolves_redacted_display_through_current_exact_owner(owned_code_candidate):
    from ai_agent.redaction import redact_context_payload
    from application_test_lab.journeys.code_candidate_receipt import resolve_code_candidate
    fixture = owned_code_candidate
    receipt = redact_context_payload(fixture.receipt).payload
    observation = {"kind": "project.handoff_status", "completion_status": "completed",
        "observed_state": "terminal", "result_observed": True, "delivery_id": fixture.delivery_id,
        "runnable_candidate": {"path": "[REDACTED_ABSOLUTE_PATH:main.py]", "workspace": "[REDACTED_ABSOLUTE_PATH:sample]",
            "sha256": fixture.digest, "qualification": "changed_file_only"}}
    window = SimpleNamespace(runtime=SimpleNamespace(action_router=SimpleNamespace(
        adapters={"project_workflow": fixture.adapter})))
    candidate = resolve_code_candidate(window, saved_receipt=receipt, observation=observation)
    assert candidate == {"path": str(fixture.primary), "workspace": str(fixture.workspace),
                         "sha256": fixture.digest, "qualification": "changed_file_only"}
    assert receipt["canonical_path"].startswith("[REDACTED_ABSOLUTE_PATH")
    # Display fields grant no authority, even if they name another existing file.
    observation["runnable_candidate"].update(path=str(fixture.project), workspace=str(fixture.root))
    assert resolve_code_candidate(window, saved_receipt=receipt, observation=observation) == candidate


@pytest.mark.parametrize("case", ["foreign_delivery", "foreign_adapter", "foreign_receipt", "redacted_token",
    "tampered_receipt_hash", "wrong_observed_hash", "redacted_hash", "changed_bytes", "changed_canonical",
    "new_generation", "changed_store_generation", "wrong_profile", "wrong_workspace", "wrong_bundle",
    "failed_result", "host_only_result", "native_request_mismatch", "missing_native_ids", "journal_request_mismatch",
    "duplicate_primary_journal", "journal_after_flag", "journal_hash_mismatch", "tampered_bundle"])
def test_host_candidate_rejects_spoofed_stale_or_foreign_authority(owned_code_candidate, monkeypatch, case):
    from copy import deepcopy
    from dataclasses import replace
    fixture = owned_code_candidate
    adapter, receipt, delivery_id, digest = fixture.adapter, dict(fixture.receipt), fixture.delivery_id, fixture.digest
    snapshot = fixture.store.delivery_snapshot(delivery_id)
    result = deepcopy(fixture.result)
    if case == "foreign_delivery":
        delivery_id = "0" * 26
    elif case == "foreign_adapter":
        adapter = ProjectWorkflowAgentAdapter(fixture.canvas, element_commands=fixture.adapter.element_commands)
    elif case == "foreign_receipt":
        receipt["receipt_id"] = "f" * 32
    elif case == "redacted_token":
        receipt["receipt_id"] = "[REDACTED]"
    elif case == "tampered_receipt_hash":
        receipt["canonical_sha256"] = "sha256:" + "f" * 64
    elif case == "wrong_observed_hash":
        digest = "f" * 64
    elif case == "redacted_hash":
        digest = "[REDACTED]"
    elif case == "changed_bytes":
        fixture.primary.write_bytes(b"print('edited later')\n")
    elif case == "changed_canonical":
        payload = json.loads(fixture.project.read_text(encoding="utf-8"))
        payload["project_info"]["name"] = "edited later"
        fixture.project.write_text(json.dumps(payload), encoding="utf-8")
    elif case == "new_generation":
        from ide_interaction.agent_handoff_v2.snapshot import publish_generation
        publish_generation(fixture.project)
    elif case == "changed_store_generation":
        task = fixture.prepared.intent.task
        monkeypatch.setattr(fixture.store, "task_for_delivery", lambda _: replace(task, generation_id="0" * 26))
    elif case == "wrong_profile":
        snapshot["delivery"]["adapter_profile_id"] = "codex_cli_managed"
    elif case == "wrong_workspace":
        snapshot["delivery"]["materialization_plan_json"] = json.dumps({"workspace": str(fixture.root)})
    elif case == "wrong_bundle":
        snapshot["delivery"]["bundle_path"] = str(fixture.workspace)
    elif case == "failed_result":
        snapshot["results"][-1]["completion_status"] = "failed"
    elif case == "host_only_result":
        snapshot["results"][-1]["result_observability"] = "host"
    elif case == "native_request_mismatch":
        result["native_execution"]["request_id"] = "other-request"
    elif case == "missing_native_ids":
        result["native_execution"].pop("turn_id")
    elif case == "journal_request_mismatch":
        result["workspace_changes"][0]["request_id"] = "other-request"
    elif case == "duplicate_primary_journal":
        result["workspace_changes"].append(deepcopy(result["workspace_changes"][0]))
    elif case == "journal_after_flag":
        result["workspace_changes"][0]["after_exists"] = "true"
    elif case == "journal_hash_mismatch":
        result["workspace_changes"][0]["after"]["sha256_bytes"] = "sha256:" + "f" * 64
    elif case == "tampered_bundle":
        fixture.prepared.bundle.transport_path.write_text("{}", encoding="utf-8")
    snapshot["results"][-1]["result_json"] = json.dumps(result)
    monkeypatch.setattr(fixture.store, "delivery_snapshot", lambda _: deepcopy(snapshot))
    with pytest.raises((ValueError, RuntimeError, OSError, KeyError)):
        adapter.resolve_runnable_candidate(saved_receipt=receipt, delivery_id=delivery_id, expected_sha256=digest)


@pytest.mark.parametrize("case", ["same_owner_other_receipt", "other_current_project", "primary_link",
                                  "workspace_junction", "source_edit_during_resolution"])
def test_host_candidate_preserves_live_owner_and_path_guards(owned_code_candidate, monkeypatch, case):
    fixture = owned_code_candidate
    receipt = fixture.receipt
    if case == "same_owner_other_receipt":
        receipt = fixture.adapter._issue_saved_receipt(fixture.adapter._current_receipt(fixture.project), fixture.root)
    elif case == "other_current_project":
        fixture.canvas.current_project_file_path = str(fixture.root / "other.json")
    elif case == "primary_link":
        original = Path.is_symlink
        monkeypatch.setattr(Path, "is_symlink", lambda path: path == fixture.primary or original(path))
    elif case == "workspace_junction":
        original = Path.is_junction
        monkeypatch.setattr(Path, "is_junction", lambda path: path == fixture.workspace or original(path))
    else:
        original = fixture.adapter._runnable_candidate
        def edit_source(*args):
            candidate = original(*args)
            payload = json.loads(fixture.project.read_text(encoding="utf-8"))
            payload["project_info"]["name"] = "changed during resolution"
            fixture.project.write_text(json.dumps(payload), encoding="utf-8")
            return candidate
        monkeypatch.setattr(fixture.adapter, "_runnable_candidate", edit_source)
    with pytest.raises(ValueError):
        fixture.adapter.resolve_runnable_candidate(saved_receipt=receipt, delivery_id=fixture.delivery_id,
                                                  expected_sha256=fixture.digest)


def test_save_uses_host_root_and_selector_owner_without_auto_code(tmp_path, monkeypatch):
    root, canvas, adapter, context = _fixture(tmp_path)
    spec = project_workflow_specs()[0]
    args = {"name": "sample", "expected_revision": "a" * 64}
    request = ActionRequest(kind=spec.kind, input_payload=args, context=context)
    preview = adapter.preview(request, spec)
    assert preview.status is ActionStatus.PREVIEW
    assert Path(preview.preview_payload["canonical_path"]).is_relative_to(root)
    calls = []

    def save(handler, **kwargs):
        calls.append(kwargs)
        canvas.current_project_file_path = kwargs["destination"][2]
        from tests.test_agent_handoff_v2 import _canonical_payload
        path = Path(canvas.current_project_file_path)
        path.parent.mkdir(parents=True)
        path.write_text(json.dumps(_canonical_payload()), encoding="utf-8")
        return True

    monkeypatch.setattr("screen_selector.selector.application.project_save_flow_service.save_with_current_profile", save)
    applied = adapter.apply(ActionRequest(kind=spec.kind, input_payload=args,
                                          context=context, preview_token=preview.preview_token), spec)
    assert applied.status is ActionStatus.APPLIED
    assert applied.output_payload["saved_project_path"] == calls[0]["destination"][2]
    assert calls[0]["agent_mode"] is True
    assert calls[0]["destination"][0] == str(root / "sample")
    assert adapter.apply(ActionRequest(kind=spec.kind, input_payload=args,
                                       context=context, preview_token=preview.preview_token), spec).status is ActionStatus.BLOCKED


@pytest.mark.parametrize("name", ["Заказы", "订单", "Смена 2 (копия)"])
def test_save_accepts_a_name_in_any_language(tmp_path, name):
    root, _canvas, adapter, context = _fixture(tmp_path)
    spec = project_workflow_specs()[0]
    args = {"name": name, "expected_revision": "a" * 64}
    jsonschema.validate(args, spec.input_schema)
    preview = adapter.preview(ActionRequest(kind=spec.kind, input_payload=args, context=context), spec)
    assert preview.status is ActionStatus.PREVIEW
    assert Path(preview.preview_payload["canonical_path"]) == (
        root / name / "SCREPH_SOURCE_PROJECT" / f"{name}.json")


def test_a_refused_name_tells_the_agent_why(tmp_path):
    _root, _canvas, adapter, context = _fixture(tmp_path)
    spec = project_workflow_specs()[0]
    result = adapter.preview(ActionRequest(kind=spec.kind, context=context, input_payload={
        "name": "a:b", "expected_revision": "a" * 64}), spec)
    assert result.status is ActionStatus.BLOCKED
    assert result.output_payload["reason"] == "invalid_project_name: forbidden_character"


def test_save_rejects_model_path_and_stale_revision(tmp_path):
    _root, _canvas, adapter, context = _fixture(tmp_path)
    spec = project_workflow_specs()[0]
    for args in (
        {"name": "sample", "expected_revision": "a" * 64, "output_path": str(tmp_path / "elsewhere")},
        {"name": "sample", "expected_revision": "b" * 64},
        {"name": "../escape", "expected_revision": "a" * 64},
    ):
        result = adapter.preview(ActionRequest(kind=spec.kind, input_payload=args, context=context), spec)
        assert result.status is ActionStatus.BLOCKED


def test_status_is_scoped_to_saved_generation(tmp_path, monkeypatch):
    root, canvas, adapter, context = _fixture(tmp_path)
    project = root / "sample" / "SCREPH_SOURCE_PROJECT" / "sample.json"
    project.parent.mkdir(parents=True)
    project.write_text("{}", encoding="utf-8")
    canvas.current_project_file_path = str(project)
    receipt = _issued_receipt(adapter, canvas, project, root)
    spec = project_workflow_specs()[2]
    class Store:
        def task_for_delivery(self, delivery_id):
            assert delivery_id == "delivery"
            return SimpleNamespace(project_id="other", generation_id=receipt["generation_id"], manifest_sha256_bytes=receipt["manifest_sha256"])

    monkeypatch.setattr("ide_interaction.agent_handoff_v2.control_store.ControlStore", Store)
    request = ActionRequest(kind=spec.kind, context=context,
                            input_payload={"saved_receipt": receipt, "delivery_id": "delivery"})
    assert adapter.apply(request, spec).status is ActionStatus.BLOCKED


def test_status_exposes_only_journalled_primary_file_candidate(tmp_path, monkeypatch):
    root, canvas, adapter, context = _fixture(tmp_path)
    project = root / "sample" / "SCREPH_SOURCE_PROJECT" / "sample.json"
    project.parent.mkdir(parents=True)
    project.write_text("{}", encoding="utf-8")
    canvas.current_project_file_path = str(project)
    workspace = root / "sample" / "code"
    workspace.mkdir()
    primary = workspace / "main.py"
    primary.write_text("print('model output')\n", encoding="utf-8")
    receipt = _issued_receipt(adapter, canvas, project, root)
    task = SimpleNamespace(project_id=receipt["project_id"], generation_id=receipt["generation_id"], manifest_sha256_bytes=receipt["manifest_sha256"],
                           objective="Emit JSON for the supplied image.",
                           target={"primary_file": "main.py"})
    report = {"success": True, "assistant_text": "Generated the program.",
              "native_execution": {"backend": "codex", "thread_id": "owned-thread", "turn_id": "owned-turn",
                  "request_id": "request", "profile_id": "profile", "model": "selected-model",
                  "usage": {"total_tokens": 42, "usage_complete": True}},
              "workspace_changes": [{"path": str(primary), "change_status": "applied", "after_exists": True,
                  "before_exists": False,
                  "before": {"sha256_bytes": "sha256:" + hashlib.sha256(b"").hexdigest(), "size_bytes": 0},
                  "after": {"sha256_bytes": "sha256:" + hashlib.sha256(primary.read_bytes()).hexdigest(),
                            "size_bytes": primary.stat().st_size}}]}

    class Store:
        def task_for_delivery(self, delivery_id):
            return task

        def delivery_snapshot(self, delivery_id):
            return {"observed_state": "terminal", "delivery": {
                "state": "terminal", "adapter_profile_id": "screph_code",
                "materialization_plan_json": json.dumps({"workspace": str(workspace)})},
                "results": [{"result_json": json.dumps(report), "completion_status": "completed"}]}

    monkeypatch.setattr("ide_interaction.agent_handoff_v2.control_store.ControlStore", Store)
    spec = project_workflow_specs()[2]
    from ai_agent.redaction import redact_context_payload
    request = ActionRequest(kind=spec.kind, context=context,
                            input_payload={"saved_receipt": redact_context_payload(receipt).payload, "delivery_id": "delivery"})
    status = adapter.apply(request, spec)
    assert status.status is ActionStatus.APPLIED
    assert status.output_payload["result_text"] == "Generated the program."
    assert status.output_payload["task_objective"] == "Emit JSON for the supplied image."
    assert status.output_payload["native_execution"] == report["native_execution"]
    assert status.output_payload["runnable_candidate"] == {
        "path": str(primary),
        "sha256": hashlib.sha256(primary.read_bytes()).hexdigest(),
        "workspace": str(workspace), "qualification": "changed_file_only",
    }


@pytest.mark.parametrize("completion_status", ["failed", "cancelled"])
@pytest.mark.parametrize("apply", [False, True])
def test_status_exposes_redacted_terminal_details_without_assistant_text(owned_code_candidate, completion_status, apply):
    fixture = owned_code_candidate
    report = {**fixture.result, "success": False, "assistant_text": "",
        "details": ("Codex server_overloaded; password=private-password api_key=private-key "
                    "Authorization: Bearer private-bearer-token " + "x" * 5000),
        "workspace_changes": [{"path": "main.py", "change_status": "rolled_back"}]}
    fixture.store.record_agent_result(delivery_id=fixture.delivery_id, completion_status=completion_status,
                                     result_observability="runtime", result=report)
    spec = project_workflow_specs()[2]
    request = ActionRequest(kind=spec.kind, context=fixture.context,
        input_payload={"saved_receipt": fixture.receipt, "delivery_id": fixture.delivery_id})
    result = fixture.adapter.apply(request, spec) if apply else fixture.adapter.preview(request, spec)
    assert result.status is (ActionStatus.APPLIED if apply else ActionStatus.PREVIEW)
    observed = result.output_payload if apply else result.preview_payload
    assert observed["completion_status"] == completion_status and observed["result_text"] == ""
    assert observed["result_details"].startswith("Codex server_overloaded;")
    assert len(observed["result_details"]) == 4096
    assert all(secret not in observed["result_details"]
               for secret in ("private-password", "private-key", "private-bearer-token"))
    assert observed["workspace_changes"] == report["workspace_changes"]
    assert observed["runnable_candidate"] is None
    assert observed["native_execution"] == report["native_execution"]


@pytest.mark.parametrize("case", ["completed", "nonterminal", "no_result", "non_string_details", "empty_details"])
def test_status_details_are_terminal_failure_diagnostics_only(owned_code_candidate, monkeypatch, case):
    fixture = owned_code_candidate
    snapshot = fixture.store.delivery_snapshot(fixture.delivery_id)
    report = {**fixture.result, "details": "Provider diagnostics"}
    if case != "completed":
        report.update(success=False, assistant_text="")
        snapshot["results"][-1]["completion_status"] = "failed"
    if case == "nonterminal":
        snapshot["observed_state"] = "running"
    if case == "non_string_details":
        report["details"] = {"password": "private-value"}
    if case == "empty_details":
        report["details"] = ""
    snapshot["results"][-1]["result_json"] = json.dumps(report)
    if case == "no_result":
        snapshot["results"] = []
    monkeypatch.setattr(fixture.store, "delivery_snapshot", lambda _delivery: snapshot)
    spec = project_workflow_specs()[2]
    result = fixture.adapter.apply(ActionRequest(kind=spec.kind, context=fixture.context,
        input_payload={"saved_receipt": fixture.receipt, "delivery_id": fixture.delivery_id}), spec)
    assert result.status is ActionStatus.APPLIED
    assert "result_details" not in result.output_payload
    if case == "completed":
        assert result.output_payload["result_text"] == "Program created"
        assert result.output_payload["runnable_candidate"]


@pytest.mark.parametrize("case", ["valid", "foreign_edit", "missing_before", "missing_after", "bad_after_hash",
    "bad_after_size", "bad_before_hash", "bad_before_size", "unchanged", "invented_absent", "unknown_profile"])
def test_embedded_candidate_requires_exact_journal_before_and_after(tmp_path, case):
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    primary = workspace / "main.py"
    source = b"print('native authored')\n"
    primary.write_bytes(source)
    before = b"print('old revision')\n"
    change = {"path": str(primary), "change_status": "applied", "after_exists": True, "before_exists": True,
        "before": {"sha256_bytes": "sha256:" + hashlib.sha256(before).hexdigest(), "size_bytes": len(before)},
        "after": {"sha256_bytes": "sha256:" + hashlib.sha256(source).hexdigest(), "size_bytes": len(source)}}
    profile = "screph_code"
    if case == "foreign_edit":
        primary.write_bytes(b"print('foreign bytes')\n")
    elif case == "missing_before":
        change.pop("before")
    elif case == "missing_after":
        change.pop("after")
    elif case == "bad_after_hash":
        change["after"]["sha256_bytes"] = "sha256:" + "0" * 64
    elif case == "bad_after_size":
        change["after"]["size_bytes"] += 1
    elif case == "bad_before_hash":
        change["before"]["sha256_bytes"] = "not-a-fingerprint"
    elif case == "bad_before_size":
        change["before"]["size_bytes"] = True
    elif case == "unchanged":
        change["before"] = dict(change["after"])
    elif case == "invented_absent":
        change["before_exists"] = False
    elif case == "unknown_profile":
        profile = "foreign_code_tool"
    task = SimpleNamespace(target={"primary_file": "main.py"})
    snapshot = {"observed_state": "terminal", "delivery": {"adapter_profile_id": profile,
        "materialization_plan_json": json.dumps({"workspace": str(workspace)})}}
    result = {"success": True, "workspace_changes": [change]}
    candidate = ProjectWorkflowAgentAdapter._runnable_candidate(task, snapshot, result)
    assert (candidate is not None) is (case == "valid")
    if candidate:
        assert candidate["sha256"] == hashlib.sha256(source).hexdigest()


def test_managed_codex_dispatch_waits_for_correlated_delivery_and_result(tmp_path, monkeypatch):
    root, canvas, adapter, context = _fixture(tmp_path)
    project = root / "sample" / "SCREPH_SOURCE_PROJECT" / "sample.json"
    project.parent.mkdir(parents=True)
    project.write_text("{}", encoding="utf-8")
    canvas.current_project_file_path = str(project)
    workspace = project.parent.parent / "code"
    workspace.mkdir()
    primary = workspace / "main.py"
    primary.write_text("print('generated')\n", encoding="utf-8")
    receipt = _issued_receipt(adapter, canvas, project, root)
    from screen_selector.selector.application import code_tool_service, project_save_flow_service
    from screen_selector.selector.application.code_tool_service import CodeToolDispatchResult
    backend = SimpleNamespace(mode="codex_cli", settings_manager=object())
    monkeypatch.setattr(code_tool_service, "_resolve_backend", lambda _handler: backend)
    monkeypatch.setattr("runtime.agent_hosts.codex.settings.use_desktop_ui", lambda _settings: False)
    monkeypatch.setattr(project_save_flow_service, "resolve_code_tool_workspace_dir",
                        lambda _handler, _project: str(workspace))
    callbacks = []
    cancellations = []

    def send(_handler, *_args, **kwargs):
        callbacks.append(kwargs["on_dispatch"])
        cancellations.append(kwargs["cancelled"])
        return CodeToolDispatchResult(status="starting", code="preparing")

    monkeypatch.setattr(code_tool_service, "send_code_context", send)
    spec = project_workflow_specs()[1]
    args = {"saved_receipt": receipt, "objective": "Generate a Python program.",
            "expected_revision": "a" * 64}
    preview = adapter.preview(ActionRequest(kind=spec.kind, input_payload=args, context=context), spec)
    handoff = adapter.apply(ActionRequest(kind=spec.kind, input_payload=args, context=context,
                                          preview_token=preview.preview_token), spec)
    assert handoff.status is ActionStatus.APPLIED
    assert handoff.output_payload["observed_state"] == "dispatching"
    assert not cancellations[0]()
    token = handoff.output_payload["dispatch_token"]
    status_spec = project_workflow_specs()[2]
    token_args = {"saved_receipt": receipt, "dispatch_token": token}
    request = ActionRequest(kind=status_spec.kind, input_payload=token_args, context=context)
    assert adapter.apply(request, status_spec).output_payload["observed_state"] == "dispatching"
    transport = workspace / "screph_agent_handoff" / "v2" / "deliveries" / "delivery" / "transport.json"
    transport.parent.mkdir(parents=True)
    transport.write_text(json.dumps({"delivery_id": "delivery"}), encoding="utf-8")
    task = SimpleNamespace(project_id=receipt["project_id"], generation_id=receipt["generation_id"], manifest_sha256_bytes=receipt["manifest_sha256"],
                           objective="Generate a Python program.", target={"primary_file": "main.py"})
    report = {"status": "completed", "success": True, "result": "Done.",
              "workspace_changes": [{"path": str(primary), "change_status": "observed_changed",
                                     "before_exists": False, "before_sha256": "",
                                     "after_exists": True,
                                     "after_sha256": hashlib.sha256(primary.read_bytes()).hexdigest()}]}

    class Store:
        def task_for_delivery(self, delivery_id):
            assert delivery_id == "delivery"
            return task

        def delivery_snapshot(self, delivery_id):
            return {"observed_state": "terminal", "delivery": {
                "state": "terminal", "adapter_profile_id": "codex_cli_managed",
                "materialization_plan_json": json.dumps({"workspace": str(workspace)})},
                "results": [{"result_json": json.dumps(report), "completion_status": "completed"}]}

    monkeypatch.setattr("ide_interaction.agent_handoff_v2.control_store.ControlStore", Store)
    callbacks[0](CodeToolDispatchResult(status="queued", request_path=transport))
    ready = adapter.apply(request, status_spec).output_payload
    assert ready["delivery_id"] == "delivery"
    observed = adapter.apply(ActionRequest(kind=status_spec.kind, context=context,
                                           input_payload={"saved_receipt": receipt,
                                                          "delivery_id": "delivery"}), status_spec).output_payload
    assert observed["result_text"] == "Done."
    assert observed["runnable_candidate"]["qualification"] == "observed_changed_file"
    assert not adapter.cancel_owned_handoff({"saved_receipt": receipt, "delivery_id": "foreign"})
    assert not adapter.cancel_owned_handoff({"saved_receipt": {**receipt, "generation_id": "other"},
                                             "delivery_id": "delivery"})
    assert not cancellations[0]()
    assert adapter.cancel_owned_handoff({"saved_receipt": receipt, "delivery_id": "delivery"})
    assert cancellations[0]()


@pytest.mark.parametrize("case", ["valid", "wrong_selected_parent", "wrong_selected_sibling",
    "missing_source_marker", "wrong_request_path", "wrong_plan_workspace", "missing_host_evidence", "wrong_session_evidence",
    "wrong_host_path_evidence",
    "wrong_context_workspace", "wrong_transport_path", "wrong_task", "wrong_bundle"])
def test_existing_source_root_handoff_binds_declared_workspace_and_real_code_mailbox(tmp_path, monkeypatch, case):
    from dataclasses import replace
    from ide_interaction.agent_handoff_v2 import prepare_agent_handoff
    from ide_interaction.agent_handoff_v2.control_store import ControlStore
    from ide_interaction.codegen.pro_agent_server import handle_codegen_send_task_v2
    from screen_selector.selector.application import code_tool_service, project_save_flow_service
    from screen_selector.selector.application.code_tool_service import CodeToolDispatchResult
    from ai_agent.redaction import redact_context_payload

    _root, canvas, adapter, _context = _fixture(tmp_path)
    workspace = tmp_path / "existing-project"
    project = workspace / "SCREPH_SOURCE_PROJECT" / "sample.json"
    project.parent.mkdir(parents=True)
    (project.parent / "SOURCE_PROJECT.json").write_text(json.dumps({"schema_version": "1.0.0",
        "role": "canonical_source_project", "project_file": project.name}), encoding="utf-8")
    receipt = _issued_receipt(adapter, canvas, project, project.parent)
    if case == "missing_source_marker":
        (project.parent / "SOURCE_PROJECT.json").unlink()
    context = AgentContextSnapshot(source="selector", metadata={"delegated_output_root": str(project.parent)})
    store = ControlStore(tmp_path / "control.sqlite")
    monkeypatch.setattr("ide_interaction.agent_handoff_v2.control_store.ControlStore", lambda: store)
    monkeypatch.setattr("ide_interaction.codegen.session_runtime.get_codegen_sessions_root",
                        lambda: tmp_path / "code-mailboxes")
    selected = workspace
    if case == "wrong_selected_parent":
        selected = tmp_path
    elif case == "wrong_selected_sibling":
        selected = tmp_path / "unrelated-project"
        selected.mkdir()
    monkeypatch.setattr(project_save_flow_service, "resolve_code_tool_workspace_dir",
                        lambda _handler, _project: str(selected))
    monkeypatch.setattr(code_tool_service, "_resolve_backend", lambda _handler:
                        SimpleNamespace(mode="codegen", settings_manager=None))
    calls = []

    def send(_handler, project_dir, canonical_path, _guide, **kwargs):
        assert Path(project_dir) == workspace and Path(canonical_path) == project
        assert Path(kwargs["workspace_dir"]) == workspace
        calls.append(kwargs)
        preparation = prepare_agent_handoff(project_file_policy=all_project_file_policy(), workspace=workspace, canonical_project_path=project,
            adapter_profile_id="screph_code", objective=kwargs["objective"], control_store=store)
        delivery = preparation.intent.delivery.delivery_id
        claimed = store.claim_delivery(delivery, lease_owner="screph-pro-agent")
        result = handle_codegen_send_task_v2({"contract_version": "2.0.0",
            "task": preparation.intent.task.to_dict(), "workspace": str(workspace),
            "transport_path": str(preparation.bundle.transport_path), "session_id": "owned-code-session",
            "auto_generate": True})
        mailbox = Path(result["request_path"])
        if case != "missing_host_evidence":
            store.add_evidence(claimed=claimed, kind="transport_accepted", producer="screph-pro-agent", strength="host",
                summary={"session_id": "foreign-session" if case == "wrong_session_evidence" else "owned-code-session",
                         "request_path": str(project) if case == "wrong_host_path_evidence" else str(mailbox)})
        store.complete_attempt(claimed, delivery_state="adapter_accepted", transport_request_id="owned-code-session")
        payload = json.loads(mailbox.read_text(encoding="utf-8"))
        if case == "wrong_context_workspace":
            payload["output_dir"] = str(tmp_path)
        elif case == "wrong_transport_path":
            payload["project_handoff"]["transport_path"] = str(project)
        elif case == "wrong_task":
            payload["project_handoff"]["task"]["objective"] = "Other objective"
        elif case == "wrong_bundle":
            payload["project_handoff"]["transport"]["task_sha256_bytes"] = "sha256:" + "0" * 64
        mailbox.write_text(json.dumps(payload), encoding="utf-8")
        if case == "wrong_request_path":
            unrelated = project.parent / "context.json"
            unrelated.write_text(json.dumps(payload), encoding="utf-8")
            mailbox = unrelated
        if case == "wrong_plan_workspace":
            snapshot = store.delivery_snapshot
            def changed_snapshot(delivery_id):
                captured = snapshot(delivery_id)
                captured["delivery"]["materialization_plan_json"] = json.dumps({"workspace": str(tmp_path)})
                return captured
            monkeypatch.setattr(store, "delivery_snapshot", changed_snapshot)
        return CodeToolDispatchResult(status="queued", request_path=mailbox)

    monkeypatch.setattr(code_tool_service, "send_code_context", send)
    spec = project_workflow_specs()[1]
    arguments = {"saved_receipt": redact_context_payload(receipt).payload,
        "objective": "Complete the saved project program.", "expected_revision": "a" * 64}
    request = ActionRequest(spec.kind, input_payload=arguments, context=context)
    preview = adapter.preview(request, spec)
    if case == "missing_source_marker":
        # Removing a published ownership marker invalidates its saved generation
        # before any workspace resolution or dispatch can lend new authority.
        assert preview.status is ActionStatus.BLOCKED and not calls
        assert adapter._issued_receipts[receipt["receipt_id"]]["root"] == str(project.parent)
        return
    assert preview.status is ActionStatus.PREVIEW
    result = adapter.apply(replace(request, preview_token=preview.preview_token), spec)
    assert (result.status is ActionStatus.APPLIED) is (case == "valid"), result
    assert bool(calls) is (case not in {"wrong_selected_parent", "wrong_selected_sibling", "missing_source_marker"})
    assert adapter._issued_receipts[receipt["receipt_id"]]["root"] == str(project.parent)
    if case == "valid":
        assert result.output_payload["observed_state"] == "adapter_accepted"
        assert adapter._owned_deliveries[result.output_payload["delivery_id"]]["workspace"] == str(workspace)


def test_managed_codex_journal_observes_changed_primary_bytes_without_file_event(tmp_path):
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    preparation = SimpleNamespace(intent=SimpleNamespace(task=SimpleNamespace(
        target={"primary_file": "main.py"})))
    session = CodexSession(workspace=workspace,
                           settings=SimpleNamespace(get_setting=lambda key, default=None: default), model="test",
                           preparation=preparation, claimed=None, prompt="")
    primary = workspace / "main.py"
    primary.write_text("print('generated')\n", encoding="utf-8")
    changes = session._primary_change({"changes": []})
    assert changes[0]["change_status"] == "observed_changed"
    assert changes[0]["after_sha256"] == hashlib.sha256(primary.read_bytes()).hexdigest()
    assert changes[0]["file_change_event_observed"] is False
    assert session._primary_change({"changes": [str(primary)]})[0]["file_change_event_observed"] is True


def test_async_dispatch_failure_has_terminal_status(tmp_path, monkeypatch):
    root, canvas, adapter, context = _fixture(tmp_path)
    project = root / "sample" / "SCREPH_SOURCE_PROJECT" / "sample.json"
    project.parent.mkdir(parents=True)
    project.write_text("{}", encoding="utf-8")
    canvas.current_project_file_path = str(project)
    receipt = _issued_receipt(adapter, canvas, project, root)
    token = "d" * 32
    from screen_selector.selector.application.code_tool_service import CodeToolDispatchResult
    adapter._dispatches[token] = {"saved_receipt": receipt, "root": str(root),
                                  "adapter_profile_id": "codex_cli_managed",
                                  "result": CodeToolDispatchResult(status="failed", code="codex_launch_failed")}
    spec = project_workflow_specs()[2]
    request = ActionRequest(kind=spec.kind, context=context,
                            input_payload={"saved_receipt": receipt, "dispatch_token": token})
    status = adapter.apply(request, spec)
    assert status.output_payload["observed_state"] == "dispatch_failed"
    assert status.output_payload["completion_status"] == "dispatch_failed"
    assert status.output_payload["dispatch_code"] == "codex_launch_failed"


@pytest.fixture
def saved_owner(tmp_path):
    root, canvas, adapter, context = _fixture(tmp_path)
    project = root / "sample" / "SCREPH_SOURCE_PROJECT" / "sample.json"
    project.parent.mkdir(parents=True)
    receipt = _issued_receipt(adapter, canvas, project, root)
    return root, canvas, adapter, context, project, receipt


def test_redacted_saved_path_roundtrips_through_same_owner_and_preview(saved_owner, monkeypatch):
    from ai_agent.redaction import redact_context_payload
    from ai_agent.contracts import ActionResult
    root, _canvas, adapter, context, project, receipt = saved_owner
    displayed = redact_context_payload(receipt).payload
    assert displayed["canonical_path"].startswith("[REDACTED_ABSOLUTE_PATH")
    assert displayed["receipt_id"] == receipt["receipt_id"]
    assert adapter._verify_receipt(displayed, root) == receipt
    seen = []
    def handoff(spec, args, scoped_root, *, coding_scope):
        assert coding_scope is None
        seen.append((dict(args["saved_receipt"]), scoped_root))
        return ActionResult(status=ActionStatus.APPLIED, kind=spec.kind, competence=spec.competence)
    monkeypatch.setattr(adapter, "_handoff", handoff)
    spec = project_workflow_specs()[1]
    args = {"saved_receipt": displayed, "objective": "Produce a program", "expected_revision": "a" * 64}
    preview = adapter.preview(ActionRequest(spec.kind, input_payload=args, context=context), spec)
    assert preview.status is ActionStatus.PREVIEW
    # Display redaction may differ between preparation and apply. Authority does not.
    applied = adapter.apply(ActionRequest(spec.kind, input_payload={**args, "saved_receipt": receipt},
        context=context, preview_token=preview.preview_token), spec)
    assert applied.status is ActionStatus.APPLIED
    assert seen == [(receipt, root)]
    assert receipt["canonical_path"] == str(project)


@pytest.mark.parametrize("field", ["receipt_id", "project_id", "canonical_sha256", "generation_id", "manifest_sha256"])
def test_issued_receipt_rejects_tampered_authority_fields(saved_owner, field):
    root, _canvas, adapter, _context, _project, receipt = saved_owner
    altered = {**receipt, field: "0" * 32 if field == "receipt_id" else "changed"}
    with pytest.raises(ValueError):
        adapter._verify_receipt(altered, root)


def test_receipt_is_scoped_to_adapter_and_exact_host_root(saved_owner):
    root, canvas, adapter, _context, _project, receipt = saved_owner
    other = ProjectWorkflowAgentAdapter(canvas, element_commands=adapter.element_commands)
    with pytest.raises(ValueError, match="not_owned"):
        other._verify_receipt(receipt, root)
    with pytest.raises(ValueError, match="not_owned"):
        adapter._verify_receipt(receipt, root.parent)
    old_contract = {key: value for key, value in receipt.items() if key != "receipt_id"}
    with pytest.raises(ValueError, match="saved_receipt_invalid"):
        adapter._verify_receipt(old_contract, root)


@pytest.mark.parametrize("case", ["changed", "deleted", "different_current"])
def test_issued_receipt_rejects_changed_or_missing_current_canonical(saved_owner, case):
    root, canvas, adapter, _context, project, receipt = saved_owner
    if case == "changed":
        payload = json.loads(project.read_text(encoding="utf-8"))
        payload["project_info"]["name"] = "changed by another actor"
        project.write_text(json.dumps(payload), encoding="utf-8")
    elif case == "deleted":
        project.unlink()
    else:
        canvas.current_project_file_path = str(project.with_name("other.json"))
    with pytest.raises((ValueError, RuntimeError, OSError)):
        adapter._verify_receipt(receipt, root, require_current_generation=False)


def test_status_revalidates_frozen_generation_integrity(saved_owner):
    root, _canvas, adapter, _context, _project, receipt = saved_owner
    published = adapter._issued_receipts[receipt["receipt_id"]]["published"]
    published.manifest_path.write_text("{}", encoding="utf-8")
    with pytest.raises(RuntimeError, match="manifest changed"):
        adapter._verify_receipt(receipt, root, require_current_generation=False)


def test_new_handoff_requires_current_generation_but_old_status_keeps_exact_snapshot(saved_owner):
    root, _canvas, adapter, _context, project, receipt = saved_owner
    guide = project.parent.parent / "AGENT_INSTRUCTIONS.md"
    guide.write_text("New instructions\n", encoding="utf-8")
    updated = adapter._current_receipt(project)
    assert updated["generation_id"] != receipt["generation_id"]
    assert adapter._verify_receipt(receipt, root, require_current_generation=False) == receipt
    with pytest.raises(ValueError, match="saved_generation_stale"):
        adapter._verify_receipt(receipt, root)


def test_cancel_redacted_exact_owned_receipt_after_source_deletion(saved_owner):
    from threading import Event
    from ai_agent.redaction import redact_context_payload
    root, _canvas, adapter, _context, project, receipt = saved_owner
    cancellation = Event()
    dispatch = {"saved_receipt": dict(receipt), "root": str(root), "cancellation": cancellation}
    adapter._dispatches["owned-token"] = dispatch
    adapter._remember_delivery("owned-delivery", dispatch)
    display = redact_context_payload(receipt).payload
    assert not adapter.cancel_owned_handoff({"saved_receipt": {**display, "manifest_sha256": "changed"}, "dispatch_token": "owned-token"})
    assert not adapter.cancel_owned_handoff({"saved_receipt": display, "delivery_id": "foreign-delivery"})
    assert not cancellation.is_set()
    project.unlink()
    assert adapter.cancel_owned_handoff({"saved_receipt": display, "dispatch_token": "owned-token"})
    assert cancellation.is_set()
    cancellation.clear()
    assert adapter.cancel_owned_handoff({"saved_receipt": display, "delivery_id": "owned-delivery"})
    assert cancellation.is_set()


def test_receipt_capacity_rejects_new_identity_without_evicting_owned_cancel(saved_owner, monkeypatch):
    from threading import Event
    from ai_agent.adapters import project_workflow
    root, _canvas, adapter, _context, project, receipt = saved_owner
    monkeypatch.setattr(project_workflow, "_ISSUED_RECEIPT_LIMIT", 2)
    adapter._issue_saved_receipt(adapter._current_receipt(project), root)
    with pytest.raises(ValueError, match="capacity_exhausted"):
        adapter._issue_saved_receipt(adapter._current_receipt(project), root)
    assert len(adapter._issued_receipts) == 2
    cancellation = Event()
    adapter._remember_delivery("owned", {"saved_receipt": receipt, "root": str(root), "cancellation": cancellation})
    assert adapter.cancel_owned_handoff({"saved_receipt": receipt, "delivery_id": "owned"})
    assert cancellation.is_set()


def test_waiter_stop_preserves_redacted_opaque_identity_after_source_deletion(saved_owner, qtbot):
    from threading import Event
    from PySide6.QtWidgets import QWidget
    from ai_agent.redaction import redact_context_payload
    from ai_agent.ui.task_job_wait import AgentTaskJobWait
    root, _canvas, adapter, context, project, receipt = saved_owner
    cancellation = Event()
    adapter._remember_delivery("owned-delivery", {"saved_receipt": dict(receipt), "root": str(root), "cancellation": cancellation})
    window = QWidget()
    qtbot.addWidget(window)
    window.context = context
    spec = project_workflow_specs()[2]
    window.runtime = SimpleNamespace(action_router=SimpleNamespace(
        registry=SimpleNamespace(get=lambda kind: spec if kind == spec.kind else None),
        adapters={"project_workflow": adapter}))
    waiter = AgentTaskJobWait(window)
    displayed = redact_context_payload(receipt).payload
    waiter.start(spec.kind, {"saved_receipt": displayed, "delivery_id": "owned-delivery"})
    assert waiter.observation["arguments"]["saved_receipt"]["receipt_id"] == receipt["receipt_id"]
    project.unlink()
    waiter.cancel(cancel_owner=True)
    assert cancellation.is_set()
    assert not waiter.active
