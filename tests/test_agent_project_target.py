"""Reviewed project.target access: real owner, HTTP, Save and immutable Code input."""
from dataclasses import replace
import json
from pathlib import Path
from types import SimpleNamespace

from jsonschema import Draft202012Validator
import pytest

from ai_agent.adapters.project_target import ProjectTargetAgentAdapter, project_target_specs
from ai_agent.contracts import ActionRequest, ActionStatus
from tests.test_mode_platform_project_target import target_owner
from tests.test_ai_agent_element_commands import commands


def _adapter(target_owner):
    service, manager, handler, calls, active, registry = target_owner
    service.panel.execution_context = SimpleNamespace(method_catalog_mode="industrial", method_catalog_submode="default")
    return ProjectTargetAgentAdapter(panel=service.panel,
        canvas_controller=service.handler.main_window_ref.canvas_controller), service, manager, calls


def _read(adapter):
    spec = project_target_specs()[0]
    result = adapter.apply(ActionRequest(spec.kind), spec)
    assert result.status is ActionStatus.APPLIED, result
    return result.output_payload


def _selection(snapshot):
    return {key: snapshot[key] for key in ("project_id", "mode", "context")} | {
        "expected_revision": snapshot["revision"], "selection": {"platform_id": "beta"}}


def test_target_schemas_and_reviewed_exact_owner_receipt(target_owner):
    adapter, service, manager, calls = _adapter(target_owner)
    for spec in project_target_specs():
        Draft202012Validator.check_schema(spec.input_schema)
    current = _read(adapter)
    assert current["selection"]["platform_id"] == "alpha" and not calls
    spec = project_target_specs()[2]
    arguments = _selection(current)
    Draft202012Validator(spec.input_schema).validate(arguments)
    request = ActionRequest(spec.kind, arguments, request_id="owned-target-review")
    preview = adapter.preview(request, spec)
    assert preview.status is ActionStatus.PREVIEW and preview.preview_token
    assert not calls and not manager.current_platform_target
    applied_request = replace(request, confirmed=True, preview_token=preview.preview_token)
    result = adapter.apply(applied_request, spec)
    assert result.status is ActionStatus.APPLIED
    receipt = result.output_payload["selection_receipt"]
    assert receipt["target"] == service.describe()
    assert receipt["before_revision"] == current["revision"]
    assert receipt["revision"] == _read(adapter)["revision"]
    assert receipt["changed"] and result.output_payload["execution_started"] is False
    assert calls == ["dirty", "autosave", "refresh"]
    assert adapter.apply(applied_request, spec).status is ActionStatus.BLOCKED
    assert calls == ["dirty", "autosave", "refresh"]


@pytest.mark.parametrize("change", ["project", "manager", "canvas", "generation", "mode", "context", "catalog", "target", "request_context", "payload", "busy"])
def test_target_preview_refuses_changed_owner_or_request(target_owner, change):
    from ai_agent.contracts import AgentContextSnapshot
    from mode_plugins.api import PluginSpec
    from mode_plugins.platforms import PlatformSpec
    adapter, service, manager, calls = _adapter(target_owner)
    spec = project_target_specs()[2]
    request = ActionRequest(spec.kind, _selection(_read(adapter)), request_id="target-review",
        context=AgentContextSnapshot(source="selector", session_id="one"))
    preview = adapter.preview(request, spec)
    assert preview.status is ActionStatus.PREVIEW
    if change == "project":
        manager.current_project_id = "different-project"
    elif change == "manager":
        service.handler.main_window_ref.canvas_controller.data_manager = SimpleNamespace(**manager.__dict__)
    elif change == "canvas":
        service.handler.main_window_ref.canvas_controller = SimpleNamespace(data_manager=manager)
    elif change == "generation":
        service.handler.main_window_ref.canvas_controller._project_generation = 1
    elif change in {"mode", "context"}:
        setattr(service.panel.execution_context, "method_catalog_" + ("mode" if change == "mode" else "submode"), "different")
    elif change == "catalog":
        target_owner[-1]._plugins[("industrial", "default")] = PluginSpec(id="fixture", mode="industrial", title="Fixture",
            platforms=(PlatformSpec("alpha", "Changed target contract", "Review"), PlatformSpec("beta", "Beta", "Review")), default_platform="alpha")
    elif change == "target":
        service.select({"platform_id": "custom", "custom_name": "Other target"})
    elif change == "request_context":
        request = replace(request, context=AgentContextSnapshot(source="selector", session_id="other"))
    elif change == "payload":
        request = replace(request, input_payload={**request.input_payload, "selection": {"platform_id": "alpha"}})
    elif change == "busy":
        target_owner[-2]["busy"] = True
    calls.clear()
    result = adapter.apply(replace(request, preview_token=preview.preview_token, confirmed=True), spec)
    assert result.status is ActionStatus.BLOCKED, result
    assert not calls


def test_removed_target_remains_visible_without_default_replacement(target_owner):
    from mode_plugins.api import PluginSpec
    from mode_plugins.platforms import PlatformSpec
    adapter, service, manager, calls = _adapter(target_owner)
    service.select({"platform_id": "beta"})
    target_owner[-1]._plugins[("industrial", "default")] = PluginSpec(id="fixture", mode="industrial", title="Fixture",
        platforms=(PlatformSpec("alpha", "Alpha", "Review"),), default_platform="alpha")
    calls.clear()
    current = _read(adapter)
    assert current["selection"]["platform_id"] == "beta" and current["available"] is False
    assert not calls and manager.current_platform_target["active"]["platform_id"] == "beta"


def test_target_requires_explicit_shared_selector_attachment(target_owner):
    _adapter_instance, service, _manager, calls = _adapter(target_owner)
    spec = project_target_specs()[0]
    result = ProjectTargetAgentAdapter(panel=service.panel).apply(ActionRequest(spec.kind), spec)
    assert result.status is ActionStatus.BLOCKED
    assert not calls


def test_external_target_read_select_receipt_then_save_and_handoff(commands, qtbot, tmp_path, monkeypatch):
    from tests.test_agent_external_cv_code_chain import _cv_owner, _External
    from tests.agent_observable_code_fixture import FixtureCodeReceiver
    from mode_plugins.api import PluginSpec
    from mode_plugins.catalog import PluginRegistry
    from mode_plugins.platforms import PlatformSpec
    from screen_selector.selector.application import project_save_flow_service as flow, code_tool_service
    from tests.test_agent_external_session import remote, payload
    registry = PluginRegistry((PluginSpec(id="fixture", mode="general", title="Fixture",
        cv_profile={"surface": "general_cv_workspace"}, platforms=(
        PlatformSpec("alpha", "Alpha", "Review"), PlatformSpec("beta", "Beta", "Review", guidance="Preserve Beta target exactly")), default_platform="alpha"),))
    monkeypatch.setattr("mode_plugins.catalog.get_registry", lambda: registry)
    # These owner modules bind catalog discovery at import time. Keep this
    # controlled plugin fixture coherent even when earlier tests imported them.
    monkeypatch.setattr("screen_selector.program_submode.get_registry", lambda: registry)
    monkeypatch.setattr("screen_selector.cv.extension_policy.get_registry", lambda: registry)
    owner = _cv_owner(commands, qtbot, tmp_path)
    adapter = commands.runtime.action_router.adapters["project_target"]
    assert adapter.panel is owner.panel and adapter.canvas_controller is commands.canvas
    for spec in project_target_specs():
        assert commands.runtime.action_router.registry.get(spec.kind) is not None
    monkeypatch.setattr(flow, "_build_agent_documents_after_save", lambda *_: None)
    monkeypatch.setattr(flow, "_rebuild_result_after_save", lambda *_: None)
    monkeypatch.setattr(flow, "_update_project_diagnostics_after_save", lambda *_args, **_kwargs: None)
    receiver = FixtureCodeReceiver(tmp_path, monkeypatch)
    monkeypatch.setattr(code_tool_service, "_resolve_backend", lambda _, *, selection=None: receiver)
    root = tmp_path / "host-output"
    root.mkdir()
    external = _External(commands, replace(commands.context, metadata={"delegated_output_root": str(root)},
                                           connected_agent=True),
        qtbot, tmp_path, "Choose Beta explicitly, save the project and preserve the target in Code input.")
    try:
        catalog = external.call("project.target.catalog", {})
        assert {row["id"] for row in catalog["platforms"]} == {"alpha", "beta"}
        current = external.call("project.target.current", {})
        assert current["revision"] == catalog["revision"]
        selected = external.call("project.target.select", _selection(current), mutate=True)
        assert selected["selection_receipt"]["target"]["platform_id"] == "beta"
        assert selected["execution_started"] is False
        objects = external.call("canvas.inspect_objects", {})
        saved = external.call("project.save_current", {"name": "target_project", "expected_revision": objects["revision"]}, mutate=True)
        canonical = commands.canvas.current_project_file_path
        state = json.loads(Path(canonical).read_bytes())["platform_target"]
        assert state == owner.manager.current_platform_target
        assert state["active"]["platform_id"] == "beta"
        objects = external.call("canvas.inspect_objects", {})
        external.call("project.handoff_to_code", {"saved_receipt": saved["saved_receipt"],
            "expected_revision": objects["revision"], "objective": "Preserve the saved target."}, mutate=True)
        assert json.loads(receiver.prepared.bundle.canonical_path.read_bytes())["platform_target"] == state
        assert not hasattr(receiver, "worker")  # delivery is not execution
        current = external.call("project.target.current", {})
        # The switch of Screph's own agent does not concern a connected one; the access of connected agents does.
        commands.settings.set_setting("ai_agent.enabled", False)
        current = external.call("project.target.current", {})
        commands.settings.set_setting("ai_agent.connected_agents.enabled", False)
        result = payload(remote(qtbot, lambda: external.client.call("project.target.select", _selection(current))))
        assert result["status"] == "blocked" and result["error_code"] == "agent.connected_agents_disabled", result
    finally:
        external.close()
        owner.panel.close()
