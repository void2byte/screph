"""Full user constraints survive the owner schema and actual Code mailbox."""
from dataclasses import replace
from hashlib import sha256
import json
from types import SimpleNamespace

from jsonschema import Draft202012Validator
import pytest

from ai_agent.adapters.project_workflow import project_workflow_specs
from ai_agent.adapters.project_handoff_task import FULL_TASK_ROLE
from ai_agent.contracts import ActionRequest, ActionStatus
from tests.agent_observable_code_fixture import FixtureCodeReceiver
from tests.test_ai_agent_project_workflow import saved_owner


@pytest.mark.parametrize("objective", [
    "Task start\n" + "Keep every user constraint.\n" * 250 + "FINAL-CONSTRAINT-ASCII-UNCHANGED",
    "  Начало задачи\n" + "Сохрани каждое ограничение пользователя.\n" * 400 + "КОНЕЧНОЕ-ОГРАНИЧЕНИЕ-НЕ-ТЕРЯТЬ\n  ",
], ids=["long-inline-ascii", "verbatim-unicode-resource"])
def test_long_objective_reaches_real_code_consumer_verbatim(saved_owner, monkeypatch, tmp_path, qapp, objective):
    from screen_selector.selector.application import code_tool_service
    from ide_interaction.agent_handoff_v2.adapters import load_and_validate_delivery_bundle
    from ide_interaction.agent_handoff_v2.project_file_policy import all_project_file_policy
    monkeypatch.setattr("ide_interaction.project_handoff_choice.choose_project_file_policy", lambda *a, **k: all_project_file_policy())
    root, canvas, owner, context, project, receipt = saved_owner
    from tests.test_ai_agent_codegen_actions import _Settings
    from screen_selector.selector.application.save_profile_service import get_default_save_profile
    window = canvas.parent()
    window.canvas_controller.data_manager = SimpleNamespace(
        get_auto_save_filepath=lambda: str(tmp_path / "autosave_session.json")
    )
    window.settings_manager = _Settings()
    window.action_handler = SimpleNamespace(main_window_ref=window, get_save_profile=get_default_save_profile)
    receiver = FixtureCodeReceiver(tmp_path, monkeypatch)
    monkeypatch.setattr(code_tool_service, "_resolve_backend", lambda _, *, selection=None: receiver)
    spec = project_workflow_specs()[1]
    assert len(objective) > 6000
    arguments = {"saved_receipt": receipt, "objective": objective, "expected_revision": "a" * 64}
    Draft202012Validator(spec.input_schema).validate(arguments)
    request = ActionRequest(spec.kind, input_payload=arguments, context=context)
    preview = owner.preview(request, spec)
    assert preview.status is ActionStatus.PREVIEW, preview
    assert preview.preview_payload["objective"] == objective
    result = owner.apply(replace(request, preview_token=preview.preview_token, confirmed=True), spec)
    assert result.status is ActionStatus.APPLIED, result
    delivery = result.output_payload["delivery_id"]
    transport, task, startup = load_and_validate_delivery_bundle(
        transport_path=receiver.prepared.bundle.transport_path,
        workspace=receiver.prepared.bundle.root.parents[3])
    resources = receiver.prepared.bundle.resource_paths(FULL_TASK_ROLE)
    if len(objective.encode("utf-8")) <= 12000:
        assert not resources
        assert task.objective.startswith(objective)
        assert receiver.context["message"].startswith(objective)
    else:
        resource, = resources
        assert resource.read_bytes() == objective.encode("utf-8")
        row = next(row for row in transport["resources"] if row["semantic_role"] == FULL_TASK_ROLE)
        assert row["sha256_bytes"] == "sha256:" + sha256(objective.encode("utf-8")).hexdigest()
        assert row["size_bytes"] == len(objective.encode("utf-8"))
        assert row["availability"] == "startup" and row["necessity"] == "required"
        assert resource in startup and str(resource) in receiver.context["attachment_paths"]
        assert row["resource_id"] in receiver.context["message"]
        assert "read the whole resource" in receiver.context["message"].lower()
        assert "agent_task_full_text" in receiver.prepared.composer_message
    status = owner.apply(ActionRequest("project.handoff_status", {"saved_receipt": receipt,
        "delivery_id": delivery}, context=context), project_workflow_specs()[2])
    assert status.status is ActionStatus.APPLIED
    assert status.output_payload["task_objective"] == task.objective
    assert status.output_payload["result_observed"] is False


def test_short_objective_whitespace_is_not_lost_to_inline_contract_normalization():
    from ai_agent.adapters.project_handoff_task import objective_delivery
    text = "  Keep this exact user text.\n  "
    instruction, resources = objective_delivery(text)
    resource, = resources
    assert resource.data == text.encode("utf-8")
    assert resource.resource_id in instruction and resource.sha256_bytes in instruction
