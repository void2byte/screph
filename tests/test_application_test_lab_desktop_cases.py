"""Offline fixture and evidence regressions; never a Desktop qualification."""
from copy import deepcopy
import json
from threading import RLock
from types import SimpleNamespace

import pytest

from application_test_lab.agent_codex_desktop_cases import (
    TASK_CASES, CASE_READS, SETTING_KEY, case_arguments, inspection_prompt,
    owner_observations,
)
from application_test_lab.agent_codex_desktop_evidence import (
    INSPECTION_PATHS, DesktopCallEvidence, inspection_projection, verify_inspection_flow,
)
from application_test_lab.journeys.base import PrerequisiteUnavailable
from tests.test_ai_agent_element_commands import commands


def _rows(*, skills=False):
    expected = {"canvas.query_elements": {"total_count": 1}}
    rows = [
        {"name": "screph_context", "request_id": "request", "context_request_id": "request"},
        {"name": "screph_status", "request_id": "request", "current_request_id": "request", "ready": True},
        {"name": "screph_catalog", "request_id": "request", "tools": list(expected)},
        {"name": "screph_call", "request_id": "request", "tool": "canvas.query_elements", "status": "applied",
         "observation": expected["canvas.query_elements"]},
    ]
    answer = {"request_id": "request", "observations": deepcopy(expected)}
    if skills:
        rows += [
            {"name": "screph_skills", "request_id": "request", "command": "list",
             "skills": [{"name": "gui-visual-targets", "skill_ref": "skill:current"}]},
            {"name": "screph_skills", "request_id": "request", "command": "read", "skill_ref": "skill:current",
             "skill_read": {"name": "gui-visual-targets", "skill_ref": "skill:current", "relative_path": "",
                            "bytes": 25, "sha256": "a" * 64}},
        ]
        answer["skill_name"] = "gui-visual-targets"
    rows.append({"name": "screph_finish", "request_id": "request", "status": "completed", "answer": answer})
    return rows, expected


@pytest.mark.parametrize("skills", [False, True])
def test_inspection_audit_requires_actual_reads_and_matching_finish(skills):
    rows, expected = _rows(skills=skills)
    verify_inspection_flow(rows, expected=expected, request_id="request", skills=skills)


@pytest.mark.parametrize("defect", ["missing_domain", "bad_owner_result", "invented_answer", "stale_request",
    "missing_catalog", "missing_context", "missing_status", "not_ready", "mutating_call", "failed_call",
    "continued_after_finish", "missing_skill_list", "missing_skill_read", "stale_skill", "empty_skill", "reference_only"])
def test_inspection_audit_rejects_unproven_or_unsafe_model_claims(defect):
    rows, expected = _rows(skills=True)
    if defect == "missing_domain":
        rows.pop(3)
    elif defect == "bad_owner_result":
        rows[3]["observation"] = {"total_count": 0}
    elif defect == "invented_answer":
        rows[-1]["answer"]["observations"]["canvas.query_elements"]["total_count"] = 0
    elif defect == "stale_request":
        rows[3]["request_id"] = "old"
    elif defect == "missing_catalog":
        rows.pop(2)
    elif defect == "missing_context":
        rows.pop(0)
    elif defect == "missing_status":
        rows.pop(1)
    elif defect == "not_ready":
        rows[1]["ready"] = False
    elif defect == "mutating_call":
        rows[3]["tool"] = "canvas.move_objects"
    elif defect == "failed_call":
        rows[3]["status"] = "blocked"
    elif defect == "continued_after_finish":
        rows.append(deepcopy(rows[0]))
    elif defect == "missing_skill_list":
        rows.pop(4)
    elif defect == "missing_skill_read":
        rows.pop(5)
    elif defect == "stale_skill":
        rows[5]["skill_read"]["skill_ref"] = "skill:other-turn"
    elif defect == "empty_skill":
        rows[5]["skill_read"]["bytes"] = 0
    else:
        rows[5]["skill_read"]["relative_path"] = "references/example.md"
    with pytest.raises(AssertionError):
        verify_inspection_flow(rows, expected=expected, request_id="request", skills=True)


def test_real_callback_observer_records_skill_provenance_without_text_or_private_data():
    payloads = {
        "screph_skills:list": {"skills": [{"name": "visual", "skill_ref": "skill:live", "path": "private-path"}]},
        "screph_skills:read": {"name": "visual", "skill_ref": "skill:live", "relative_path": "",
                              "text": "private-skill-body"},
        "screph_call:": {"status": "applied", "output": {"total_count": 7, "private": "secret"}},
    }

    class Session:
        request = SimpleNamespace(request_id="request")
        bundle = object()

        def call(self, name, arguments):
            return payloads[name + ":" + arguments.get("command", "")]

    session = Session()
    session.server = SimpleNamespace(_state=RLock(), _active_callbacks=0, _call_callback=session.call)
    observer = DesktopCallEvidence("")
    assert observer.attach(session)
    for name, arguments in (("screph_skills", {"command": "list"}),
                            ("screph_skills", {"command": "read", "skill_ref": "skill:live"}),
                            ("screph_call", {"name": "canvas.query_elements", "arguments": {}})):
        assert session.server._call_callback(name, arguments) is payloads[name + ":" + arguments.get("command", "")]
    rows = observer.snapshot()
    assert rows[1]["skill_read"]["bytes"] == len("private-skill-body")
    assert rows[2]["observation"] == {"total_count": 7}
    encoded = json.dumps(rows)
    assert all(text not in encoded for text in ("private-path", "private-skill-body", "secret"))


def test_case_prompts_specify_output_contract_without_evaluator_answers():
    assert len(TASK_CASES) == 6 and set(TASK_CASES[1:]) == set(CASE_READS)
    for case in CASE_READS:
        arguments = case_arguments(case)
        prompt = inspection_prompt(case, arguments)
        assert all(kind in prompt for kind in arguments)
        assert "screph_context" in prompt and "screph_status" in prompt and "screph_finish" in prompt
        assert "expected" not in prompt and '"observations":' not in prompt
        if case == "canvas_skills":
            assert "command=list" in prompt and "command=read" in prompt
    with pytest.raises(ValueError):
        case_arguments("arbitrary")


def test_case_catalog_has_finite_selection_and_preserves_default_move():
    from application_test_lab.catalog import scenario_catalog
    from application_test_lab.plans import RunPlan
    scenario_id = "agent.codex-desktop.external"
    definition = next(item for item in scenario_catalog() if item.scenario_id == scenario_id)
    choice = next(item for item in definition.parameters if item.name == "task_case")
    assert choice.choices == TASK_CASES and choice.default == "canvas_move"
    assert RunPlan((scenario_id,)).validated().parameters[scenario_id]["task_case"] == "canvas_move"
    with pytest.raises(ValueError):
        RunPlan((scenario_id,), {scenario_id: {"task_case": "arbitrary"}}).validated()


@pytest.mark.parametrize("kind", ["project.explain_schema_status", "project.explain_artifact_validation"])
def test_saved_project_diagnostics_block_before_low_risk_owner_can_write(tmp_path, kind):
    from ai_agent.action_router import AgentActionRouter
    from ai_agent.adapters.project_data import ProjectDataAgentAdapter
    from ai_agent.contracts import AgentContextSnapshot
    router = AgentActionRouter(adapters={"project_data": ProjectDataAgentAdapter()})
    window = SimpleNamespace(runtime=SimpleNamespace(action_router=router),
                             context=AgentContextSnapshot("offline-desktop-fixture"))
    arguments = {kind: {"project_path": str(tmp_path / "fixture.json")}}
    # Current owner labels these diagnostics LOW. The production tool session
    # therefore proposes them for review; a read-only Desktop case must block
    # before spending a native turn rather than silently bypassing that boundary.
    with pytest.raises(PrerequisiteUnavailable, match="read-only action"):
        owner_observations(window, arguments)
    assert not list(tmp_path.iterdir())


from tests.test_mode_platform_project_target import target_owner


def test_project_target_case_preflights_existing_owner_without_selection(target_owner):
    from ai_agent.action_router import AgentActionRouter
    from ai_agent.action_registry import AgentActionRegistry
    from ai_agent.adapters.project_target import ProjectTargetAgentAdapter, project_target_specs
    from ai_agent.contracts import AgentContextSnapshot
    service, manager, handler, calls, active, registry = target_owner
    service.panel.execution_context = SimpleNamespace(method_catalog_mode="industrial", method_catalog_submode="default")
    adapter = ProjectTargetAgentAdapter(panel=service.panel, canvas_controller=handler.main_window_ref.canvas_controller)
    registry = AgentActionRegistry()
    for spec in project_target_specs():
        registry.register(spec)
    router = AgentActionRouter(registry=registry, adapters={"project_target": adapter})
    window = SimpleNamespace(runtime=SimpleNamespace(action_router=router),
                             context=AgentContextSnapshot("offline-desktop-fixture"))
    before = deepcopy(manager.current_platform_target)
    observed = owner_observations(window, case_arguments("project_inspection"))
    assert observed["project.target.current"]["platform_id"] == "alpha"
    assert observed["project.target.catalog"]["platform_count"] == 2
    assert observed["project.target.current"]["revision"] == observed["project.target.catalog"]["revision"]
    assert manager.current_platform_target == before and not calls


def test_cv_and_capture_cases_preflight_real_adapter_output_contracts(qapp):
    from PySide6.QtWidgets import QComboBox
    from ai_agent.action_router import AgentActionRouter
    from ai_agent.adapters.cv import CVAgentAdapter
    from ai_agent.adapters.capture import CaptureAgentAdapter
    from ai_agent.contracts import AgentContextSnapshot
    mode = QComboBox()
    mode.addItem("Threshold", "threshold")
    panel = SimpleNamespace(mode_box=mode, single_method_box=mode)
    capture = SimpleNamespace(controller=SimpleNamespace(model=SimpleNamespace()))
    router = AgentActionRouter(adapters={"cv": CVAgentAdapter(panel), "capture": CaptureAgentAdapter(capture)})
    window = SimpleNamespace(runtime=SimpleNamespace(action_router=router),
                             context=AgentContextSnapshot("offline-desktop-fixture"))
    cv = owner_observations(window, case_arguments("cv_inspection"))
    assert cv["cv.explain_current_state"]["method"] == "threshold"
    assert cv["cv.explain_pipeline"]["linear_steps"] == 0
    observed = owner_observations(window, case_arguments("capture_inspection"))
    assert observed["capture.explain_state"]["frame_count"] == 0
    assert observed["capture.summarize_timeline_selection"]["selected_frame_count"] == 0


def test_missing_owner_is_explicit_prerequisite_instead_of_expected_answer():
    router = SimpleNamespace(registry=SimpleNamespace(get=lambda kind: None))
    with pytest.raises(PrerequisiteUnavailable, match="read-only action"):
        owner_observations(SimpleNamespace(runtime=SimpleNamespace(action_router=router)),
                           case_arguments("cv_inspection"))


def test_canvas_oracle_reads_real_selector_output_and_matches_production_tool_projection(commands):
    window = SimpleNamespace(runtime=commands.runtime, context=commands.context)
    arguments = case_arguments("canvas_skills")
    expected = owner_observations(window, arguments)
    session = commands.runtime.create_tool_session(commands.request, commands.context)
    try:
        result = session.invoke("canvas.query_elements", {})
        assert result.payload["status"] == "applied"
        assert expected == {"canvas.query_elements": inspection_projection("canvas.query_elements", result.payload["output"])}
        assert expected["canvas.query_elements"]["total_count"] == len(commands.canvas.elements_map)
    finally:
        session.cancel()


def test_owner_projection_shape_error_is_failed_setup_not_missing_prerequisite():
    from ai_agent.contracts import ActionResult, ActionRiskLevel, ActionSpec, ActionStatus
    kind = "canvas.query_elements"
    spec = ActionSpec(kind, "canvas", "Canvas read", risk_level=ActionRiskLevel.READ_ONLY)
    router = SimpleNamespace(registry=SimpleNamespace(get=lambda name: spec),
        adapters={"canvas": object()},
        apply=lambda request: ActionResult(ActionStatus.APPLIED, kind, "canvas", output_payload={"wrong_shape": 1}))
    with pytest.raises(AssertionError, match="projection does not match owner contract"):
        owner_observations(SimpleNamespace(runtime=SimpleNamespace(action_router=router), context=None), {kind: {}})


def test_readonly_case_rejects_shared_followup_before_preparing_ui():
    from application_test_lab.agent_codex_desktop_cases import inspection_journey
    flow = inspection_journey(SimpleNamespace(parameters={"task_case": "cv_inspection", "check_shared_workspace": True}))
    with pytest.raises(ValueError, match="only by canvas_move"):
        next(flow)


def test_settings_case_preflights_real_registry_and_nonsecret_value(qapp):
    from ai_agent.action_router import AgentActionRouter
    from ai_agent.adapters.settings_dependencies import SettingsDependenciesAgentAdapter
    from ai_agent.contracts import AgentContextSnapshot
    from tests.settings_test_double import MutableSettingsTestDouble

    class Settings(MutableSettingsTestDouble):
        def get_setting(self, key, default=None, **kwargs):
            return True if key == SETTING_KEY else default

    manager = Settings()
    router = AgentActionRouter(adapters={"settings_dependencies": SettingsDependenciesAgentAdapter(settings_manager=manager)})
    window = SimpleNamespace(runtime=SimpleNamespace(action_router=router),
                             context=AgentContextSnapshot("offline-desktop-fixture"))
    observed = owner_observations(window, case_arguments("settings_inspection"))
    assert observed["settings.read_value"]["value"] is True
    assert observed["settings.explain_registry"]["spec_count"] > 0


def test_evidence_projection_rejects_raw_objects_and_nonfinite_numbers():
    with pytest.raises(ValueError):
        inspection_projection("canvas.query_elements", {"total_count": {"secret": "private"}})
    with pytest.raises(ValueError):
        inspection_projection("canvas.query_elements", {"total_count": float("nan")})
