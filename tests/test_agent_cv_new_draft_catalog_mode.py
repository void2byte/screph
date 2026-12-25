"""New CV intents use the active catalog; retained recipes keep their mode."""
from copy import deepcopy
from types import SimpleNamespace

import pytest

from ai_agent import ActionRequest
from ai_agent.contracts import ActionStatus
from screen_selector.cv.app_mode import AppMode
from screen_selector.cv.pipeline.models import serialize_pipeline_spec
from screen_selector.cv.pipeline.method_graph_ui.models import serialize_graph_spec
from tests.agent_test_doubles import apply_previewed_action
from tests.test_ai_agent_cv_pipeline_mutation_apply import _pipeline_runtime
from tests.test_ai_agent_cv_graph_draft_insert_apply import _runtime_with_graph_panel


@pytest.fixture(params=["pipeline", "graph"])
def draft_owner(request):
    family = request.param
    runtime, panel = (_pipeline_runtime() if family == "pipeline"
                      else _runtime_with_graph_panel())
    getter = (panel.pipeline_editor.get_spec if family == "pipeline"
              else panel.pipeline_editor.get_graph_spec)
    serialize = serialize_pipeline_spec if family == "pipeline" else serialize_graph_spec
    return family, runtime, panel, getter, serialize


def _create_request(family, operation="gui_circular_progress"):
    payload = ({"steps": [operation]} if family == "pipeline" else
               {"nodes": ["source_image", operation, "result_output"]})
    return ActionRequest(kind=f"cv.create_{family}_draft", input_payload=payload)


def test_new_draft_uses_active_catalog_and_undo_restores_dormant_recipe(draft_owner):
    family, runtime, panel, getter, serialize = draft_owner
    panel.execution_context = SimpleNamespace(method_catalog_mode="gui_automation")
    old = deepcopy(serialize(getter()))
    assert old["cv_mode"] == "general"

    request = _create_request(family)
    preview = runtime.preview_action(request)
    assert preview.status is ActionStatus.PREVIEW, preview
    assert preview.preview_payload[f"draft_{family}_spec"]["cv_mode"] == "gui_automation"
    assert preview.preview_payload[f"previous_{family}_spec"] == old
    assert serialize(getter()) == old

    applied = apply_previewed_action(runtime, request)
    assert applied.status is ActionStatus.APPLIED, applied
    assert serialize(getter())["cv_mode"] == "gui_automation"
    reverted = runtime.revert_action(applied.output_payload["revert_token"])
    assert reverted.status is ActionStatus.APPLIED, reverted
    assert serialize(getter()) == old


def test_dormant_gui_recipe_does_not_enable_gui_operations_in_general(draft_owner):
    family, runtime, panel, getter, serialize = draft_owner
    panel.execution_context = SimpleNamespace(method_catalog_mode="general")
    getter().cv_mode = AppMode.GUI_AUTOMATION
    old = deepcopy(serialize(getter()))

    result = runtime.preview_action(_create_request(family))
    assert result.status is ActionStatus.FAILED
    assert "unknown" in result.error_code
    assert serialize(getter()) == old


def test_patch_keeps_existing_recipe_mode_when_owner_catalog_changed(draft_owner):
    family, runtime, panel, getter, serialize = draft_owner
    panel.execution_context = SimpleNamespace(method_catalog_mode="gui_automation")
    old = deepcopy(serialize(getter()))
    operation = ({"op": "append", "steps": ["canny"]} if family == "pipeline"
                 else {"op": "add_node", "node_type": "canny"})
    result = runtime.preview_action(ActionRequest(
        kind=f"cv.patch_{family}_spec", input_payload={"operations": [operation]}))
    assert result.status is ActionStatus.PREVIEW, result
    assert result.preview_payload[f"patched_{family}_spec"]["cv_mode"] == "general"
    assert serialize(getter()) == old

    restricted = ({"op": "append", "steps": ["gui_circular_progress"]}
                  if family == "pipeline" else
                  {"op": "add_node", "node_type": "gui_circular_progress"})
    result = runtime.preview_action(ActionRequest(
        kind=f"cv.patch_{family}_spec", input_payload={"operations": [restricted]}))
    assert result.status is ActionStatus.FAILED
    assert serialize(getter()) == old


def test_new_draft_rejects_unavailable_owner_catalog_without_fallback(draft_owner):
    family, runtime, panel, getter, serialize = draft_owner
    panel.execution_context = SimpleNamespace(method_catalog_mode="invalid-mode")
    old = deepcopy(serialize(getter()))
    result = runtime.preview_action(_create_request(family, "canny"))
    assert result.status is ActionStatus.FAILED
    assert result.error_code == "agent.cv.catalog_mode_unavailable"
    assert serialize(getter()) == old
