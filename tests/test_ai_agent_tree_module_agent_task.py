from __future__ import annotations

from types import SimpleNamespace

import pytest
from PySide6.QtGui import QPixmap

from ai_agent import AIAgentRuntime, AgentContextSnapshot
from ai_agent.action_registry import build_default_action_registry
from ai_agent.adapters.tree_modules import TreeModulesAgentAdapter
from ai_agent.contracts import ActionRequest, ActionStatus
from screen_selector.selector.application.undo.project_undo_service import ProjectUndoService
from screen_selector.selector.domain.models import ScreenElement
from tests.platform_action_helpers import apply_previewed
from tests.settings_test_double import MutableSettingsTestDouble
from tests.test_selector_canvas_selection_area_multi_selection import _make_controller

_LOGIN_ROOT_ID = "1"
_NEW_ROOT_ID = "2"


class _Settings(MutableSettingsTestDouble):
    def get_setting(self, _key, default=None, **_kwargs):
        if _key == "ai_agent.enabled":
            return True
        return default


@pytest.fixture
def canvas(tmp_path, qtbot):
    controller, view, login, _ = _make_controller()
    qtbot.addWidget(view)
    controller.main_window_logic.project_undo_service = ProjectUndoService(project_generation=0)
    controller.image_source = QPixmap(100, 100)
    controller.data_manager = SimpleNamespace(trigger_auto_save=lambda: None)
    assert login.id == _LOGIN_ROOT_ID
    element = ScreenElement(50, 5, 90, 40, id=_NEW_ROOT_ID, uuid_val="root_key")
    element.properties["geometry_source_revision"] = controller.geometry_source_revision_token()
    assert controller.graph_manager.add_element(element) == _NEW_ROOT_ID
    project = tmp_path / "project"
    project.mkdir()
    project_json = project / "project.json"
    project_json.write_text('{"json_role":"canonical_project"}', encoding="utf-8")
    controller.current_project_file_path = str(project_json)
    controller.tree_modules_registry = [
        {
            "module_id": "module_login",
            "root_element_id": _LOGIN_ROOT_ID,
            "module_slug": "login",
            "module_json_ref": "artifacts/modules/login/module.json",
            "freshness": "fresh",
        }
    ]
    return controller


def test_create_agent_task_preview_does_not_write(monkeypatch, canvas):
    calls = []

    class _Service:
        def __init__(self, **_kwargs):
            pass

        def agent_context_prompt(self, entry):
            calls.append(("prompt", entry["module_id"]))
            return "Use canonical project and module.json"

        def create_agent_task(self, _root_element_id):
            raise AssertionError("preview must not create agent_task.md")

    monkeypatch.setattr(
        "screen_selector.selector.application.tree_module_service.TreeModuleService",
        _Service,
    )
    adapter = TreeModulesAgentAdapter(canvas_controller=canvas)
    spec = build_default_action_registry().get("tree_module.create_agent_task")

    result = adapter.preview(
        ActionRequest(
            kind=spec.kind,
            input_payload={"module_id": "module_login"},
        ),
        spec,
    )

    assert result.status is ActionStatus.PREVIEW
    assert result.requires_confirmation is True
    assert result.preview_payload["context_prompt"] == "Use canonical project and module.json"
    assert calls == [("prompt", "module_login")]


def test_create_agent_task_apply_uses_tree_module_service(monkeypatch, tmp_path, canvas):
    calls = []

    class _Service:
        def __init__(self, **_kwargs):
            pass

        def agent_context_prompt(self, entry):
            return "Approved module task"

        def create_agent_task(self, root_element_id):
            calls.append(root_element_id)
            return SimpleNamespace(
                ok=True,
                agent_task_path=str(tmp_path / "agent_task.md"),
                agent_task_ref="artifacts/modules/login/agent_task.md",
                registry_entry=canvas.tree_modules_registry[0],
            )

    monkeypatch.setattr(
        "screen_selector.selector.application.tree_module_service.TreeModuleService",
        _Service,
    )
    adapter = TreeModulesAgentAdapter(canvas_controller=canvas)
    spec = build_default_action_registry().get("tree_module.create_agent_task")

    result = apply_previewed(adapter,
        ActionRequest(
            kind=spec.kind,
            input_payload={"module_id": "module_login"},
        ),
        spec,
    )

    assert result.status is ActionStatus.APPLIED
    assert calls == [_LOGIN_ROOT_ID]
    assert result.output_payload["write_result"]["agent_task_ref"].endswith(
        "agent_task.md"
    )


def test_runtime_routes_create_agent_task(canvas):
    runtime = AIAgentRuntime(settings_manager=_Settings())
    runtime.attach("selector_canvas", canvas)
    context = AgentContextSnapshot(
        source="tree_module",
        competence="tree_modules",
        subject_type="tree_module",
        subject_id="module_login",
        metadata={"module_id": "module_login"},
    )

    response = runtime.accept_user_task(
        "создай agent_task для tree module",
        source="tree_module",
        context=context,
    )

    assert response.proposed_actions[0].kind == "tree_module.create_agent_task"
    assert response.diagnostics["code"] == (
        "agent.tree_module.create_agent_task_suggested"
    )


def test_copy_agent_context_preview_and_apply(monkeypatch, canvas):
    copied = []

    class _Service:
        def __init__(self, **_kwargs):
            pass

        def agent_context_prompt(self, entry):
            return f"Context for {entry['module_id']}"

        def copy_agent_context_prompt(self, root_element_id):
            copied.append(root_element_id)
            return "Context for module_login"

    monkeypatch.setattr(
        "screen_selector.selector.application.tree_module_service.TreeModuleService",
        _Service,
    )
    adapter = TreeModulesAgentAdapter(canvas_controller=canvas)
    spec = build_default_action_registry().get("tree_module.copy_agent_context")
    request = ActionRequest(
        kind=spec.kind,
        input_payload={"module_id": "module_login"},
    )

    preview = adapter.preview(request, spec)
    applied = apply_previewed(adapter, request, spec)

    assert preview.status is ActionStatus.PREVIEW
    assert preview.requires_confirmation is True
    assert preview.preview_payload["character_count"] == 24
    assert applied.status is ActionStatus.APPLIED
    assert applied.output_payload["character_count"] == 24
    assert copied == [_LOGIN_ROOT_ID]


def test_runtime_prioritizes_copy_context_over_summary(canvas):
    runtime = AIAgentRuntime(settings_manager=_Settings())
    runtime.attach("selector_canvas", canvas)
    context = AgentContextSnapshot(
        source="tree_module",
        competence="tree_modules",
        subject_type="tree_module",
        subject_id="module_login",
        metadata={"module_id": "module_login"},
    )

    response = runtime.accept_user_task(
        "скопируй контекст tree module в буфер",
        source="tree_module",
        context=context,
    )

    assert response.proposed_actions[0].kind == "tree_module.copy_agent_context"
    assert response.diagnostics["code"] == (
        "agent.tree_module.copy_agent_context_suggested"
    )


@pytest.mark.parametrize("root", [_NEW_ROOT_ID, "root_key"])
def test_create_tree_module_preview_and_apply(monkeypatch, tmp_path, canvas, root):
    calls = []

    class _Service:
        def __init__(self, **_kwargs):
            pass

        def create_or_update_module(self, **kwargs):
            calls.append(kwargs)
            return SimpleNamespace(
                ok=True,
                module_id="module_new",
                module_slug="new_module",
                module_json_path=str(tmp_path / "module.json"),
                registry_entry={
                    "module_id": "module_new",
                    "root_element_id": kwargs["root_element_id"],
                    "module_slug": "new_module",
                },
            )

    monkeypatch.setattr(
        "screen_selector.selector.application.tree_module_service.TreeModuleService",
        _Service,
    )
    adapter = TreeModulesAgentAdapter(canvas_controller=canvas)
    spec = build_default_action_registry().get("tree_module.create")
    request = ActionRequest(
        kind=spec.kind,
        input_payload={
            "root_element_id": root,
            "name": "New Module",
            "class_name": "NewModule",
            "asset_mode": "self_contained",
        },
    )

    preview = adapter.preview(request, spec)
    assert preview.status is ActionStatus.PREVIEW
    assert preview.requires_confirmation is True
    assert calls == []

    applied = apply_previewed(adapter, request, spec)
    assert applied.status is ActionStatus.APPLIED
    assert calls == [
        {
            "root_element_id": _NEW_ROOT_ID,
            "name": "New Module",
            "class_name": "NewModule",
            "description": "",
            "asset_mode": "self_contained",
        }
    ]


def test_create_tree_module_refuses_a_missing_root_before_confirmation(canvas):
    spec = build_default_action_registry().get("tree_module.create")
    result = TreeModulesAgentAdapter(canvas_controller=canvas).preview(ActionRequest(
        kind=spec.kind, input_payload={"root_element_id": "gone", "name": "M", "class_name": "M"}), spec)
    assert result.status is ActionStatus.BLOCKED
    assert result.error_code == "agent.canvas.missing_subject" and "gone" in result.output_payload["reason"]


def test_create_tree_module_rejects_invalid_asset_mode(canvas):
    adapter = TreeModulesAgentAdapter(canvas_controller=canvas)
    spec = build_default_action_registry().get("tree_module.create")

    result = adapter.preview(
        ActionRequest(
            kind=spec.kind,
            input_payload={
                "root_element_id": _NEW_ROOT_ID,
                "name": "New Module",
                "class_name": "NewModule",
                "asset_mode": "external_assets",
            },
        ),
        spec,
    )

    assert result.status is ActionStatus.FAILED
    assert result.error_code == "agent.tree_module.asset_mode_invalid"


def test_runtime_routes_create_tree_module_without_existing_binding(canvas):
    runtime = AIAgentRuntime(settings_manager=_Settings())
    runtime.attach("selector_canvas", canvas)
    context = AgentContextSnapshot(
        source="tree_module",
        competence="tree_modules",
        subject_type="element",
        subject_id=_NEW_ROOT_ID,
        metadata={"name": "New Module", "class_name": "NewModule"},
    )

    response = runtime.accept_user_task(
        "создай tree module",
        source="tree_module",
        context=context,
    )

    assert response.proposed_actions[0].kind == "tree_module.create"
    assert response.proposed_actions[0].input_payload["root_element_id"] == _NEW_ROOT_ID
    assert response.diagnostics["code"] == "agent.tree_module.create_suggested"


def test_bulk_refresh_preview_and_apply(monkeypatch, canvas):
    calls = []

    class _Service:
        def __init__(self, **_kwargs):
            pass

        def modules_needing_refresh(self):
            return [
                {
                    "module_id": "module_stale",
                    "root_element_id": "root_stale",
                    "module_json_ref": "artifacts/modules/stale/module.json",
                    "freshness": "stale",
                }
            ]

        def update_stale_modules(self):
            calls.append("update")
            return SimpleNamespace(
                ok=True,
                updated_count=1,
                failed_count=0,
                skipped_count=0,
                results=[],
                errors=[],
            )

    monkeypatch.setattr(
        "screen_selector.selector.application.tree_module_service.TreeModuleService",
        _Service,
    )
    adapter = TreeModulesAgentAdapter(canvas_controller=canvas)
    spec = build_default_action_registry().get("tree_module.bulk_refresh_stale")
    request = ActionRequest(kind=spec.kind, input_payload={})

    preview = adapter.preview(request, spec)
    assert preview.status is ActionStatus.PREVIEW
    assert preview.requires_confirmation is True
    assert preview.preview_payload["candidate_count"] == 1
    assert calls == []

    applied = apply_previewed(adapter, request, spec)
    assert applied.status is ActionStatus.APPLIED
    assert applied.output_payload["updated_count"] == 1
    assert calls == ["update"]


def test_bulk_refresh_reports_partial_failure(monkeypatch, canvas):
    class _Service:
        def __init__(self, **_kwargs):
            pass

        def modules_needing_refresh(self):
            return [{"module_id": "module_login", "root_element_id": _LOGIN_ROOT_ID}]

        def update_stale_modules(self):
            return SimpleNamespace(
                ok=False,
                updated_count=1,
                failed_count=1,
                skipped_count=0,
                results=[],
                errors=[{"module_id": "module_bad", "error": "write_failed"}],
            )

    monkeypatch.setattr(
        "screen_selector.selector.application.tree_module_service.TreeModuleService",
        _Service,
    )
    adapter = TreeModulesAgentAdapter(canvas_controller=canvas)
    spec = build_default_action_registry().get("tree_module.bulk_refresh_stale")

    result = apply_previewed(adapter, ActionRequest(kind=spec.kind, input_payload={}), spec)

    assert result.status is ActionStatus.FAILED
    assert result.error_code == "agent.tree_module.bulk_refresh_failed"
    assert result.output_payload["updated_count"] == 1
    assert result.output_payload["failed_count"] == 1


def test_runtime_routes_bulk_refresh_without_module_id(canvas, monkeypatch):
    class _Service:
        def __init__(self, **_kwargs):
            pass

        def modules_needing_refresh(self):
            return []

    monkeypatch.setattr(
        "screen_selector.selector.application.tree_module_service.TreeModuleService",
        _Service,
    )
    runtime = AIAgentRuntime(settings_manager=_Settings())
    runtime.attach("selector_canvas", canvas)
    context = AgentContextSnapshot(
        source="tree_module",
        competence="tree_modules",
        subject_type="project",
        subject_id="project",
        metadata={},
    )

    response = runtime.accept_user_task(
        "обнови все устаревшие tree modules",
        source="tree_module",
        context=context,
    )

    assert response.proposed_actions[0].kind == "tree_module.bulk_refresh_stale"
    assert response.diagnostics["code"] == (
        "agent.tree_module.bulk_refresh_stale_suggested"
    )


def test_remove_registry_binding_preserves_files(monkeypatch, canvas):
    calls = []

    class _Service:
        def __init__(self, **_kwargs):
            pass

        def remove_binding(self, root_element_id):
            calls.append(root_element_id)
            return SimpleNamespace(ok=True)

    monkeypatch.setattr(
        "screen_selector.selector.application.tree_module_service.TreeModuleService",
        _Service,
    )
    adapter = TreeModulesAgentAdapter(canvas_controller=canvas)
    spec = build_default_action_registry().get("tree_module.remove_registry_binding")
    request = ActionRequest(
        kind=spec.kind,
        input_payload={"module_id": "module_login"},
    )

    preview = adapter.preview(request, spec)
    assert preview.status is ActionStatus.PREVIEW
    assert preview.requires_confirmation is True
    assert preview.preview_payload["files_preserved"] is True
    assert calls == []

    applied = apply_previewed(adapter, request, spec)
    assert applied.status is ActionStatus.APPLIED
    assert applied.output_payload["files_preserved"] is True
    assert calls == [_LOGIN_ROOT_ID]


def test_remove_registry_binding_reports_service_failure(monkeypatch, canvas):
    class _Service:
        def __init__(self, **_kwargs):
            pass

        def remove_binding(self, _root_element_id):
            return SimpleNamespace(
                ok=False,
                error="registry_save_failed",
                user_message="Project save failed",
            )

    monkeypatch.setattr(
        "screen_selector.selector.application.tree_module_service.TreeModuleService",
        _Service,
    )
    adapter = TreeModulesAgentAdapter(canvas_controller=canvas)
    spec = build_default_action_registry().get("tree_module.remove_registry_binding")

    result = apply_previewed(adapter,
        ActionRequest(
            kind=spec.kind,
            input_payload={"module_id": "module_login"},
        ),
        spec,
    )

    assert result.status is ActionStatus.FAILED
    assert result.error_code == "agent.tree_module.remove_binding_failed"
    assert result.message == "Project save failed"


def test_runtime_routes_remove_registry_binding(canvas):
    runtime = AIAgentRuntime(settings_manager=_Settings())
    runtime.attach("selector_canvas", canvas)
    context = AgentContextSnapshot(
        source="tree_module",
        competence="tree_modules",
        subject_type="tree_module",
        subject_id="module_login",
        metadata={"module_id": "module_login"},
    )

    response = runtime.accept_user_task(
        "удали registry binding tree module",
        source="tree_module",
        context=context,
    )

    assert response.proposed_actions[0].kind == "tree_module.remove_registry_binding"
    assert response.diagnostics["code"] == (
        "agent.tree_module.remove_registry_binding_suggested"
    )
