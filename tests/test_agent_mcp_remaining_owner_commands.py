"""Focused source-owner evidence; no provider/model, device, or installed app calls.

CV reports consume synthetic owner state, not an inference result qualification.
Navigation and Code use explicit recording ports; Canvas/Learning/export use
their real local mutation owners and verify durable or observable effects.
"""

from dataclasses import replace
from threading import Event
from types import SimpleNamespace

import pytest

from ai_agent import AIAgentRuntime, ActionRequest
from ai_agent.action_registry import build_default_action_registry
from ai_agent.adapters.settings_dependencies import SettingsDependenciesAgentAdapter
from ai_agent.contracts import ActionStatus
from ai_agent.history import AgentHistoryStore
from tests.test_ai_agent_element_commands import commands  # noqa: F401 -- shared real owner fixture
from tests.test_application_settings_history import history_owner  # noqa: F401


def _runtime(tmp_path, settings):
    return AIAgentRuntime(settings_manager=settings, history_store=AgentHistoryStore(
        history_path=tmp_path / "audit.jsonl", mirror_project_history=False))


@pytest.mark.parametrize("command,key", [
    ("cv.industrial.explain_spatial_contract", "spatial_contract"),
    ("cv.industrial.explain_measurement", "measurement_summary"),
    ("cv.industrial.explain_tolerance_result", "tolerance_summary"),
    ("cv.industrial.summarize_run", "run_summary"),
    ("cv.industrial.list_presets", "presets"),
    ("cv.industrial.recommend_preset", "preset_selection"),
])
def test_industrial_reads_actual_provider(tmp_path, command, key):
    from tests.test_ai_agent_cv_adapter_live import (
        _industrial_policy_settings, _make_industrial_plan,
        _make_industrial_run, _make_industrial_cv_panel_snapshot_source,
    )
    plan = _make_industrial_plan(metric=True)
    panel = _make_industrial_cv_panel_snapshot_source(plan=plan, run=_make_industrial_run(plan))
    runtime = _runtime(tmp_path, _industrial_policy_settings())
    runtime.attach("cv_panel", panel)
    payload = {} if command != "cv.industrial.recommend_preset" else {
        "natural_language_task": "Count the parts in the selected area.",
        "task_card": {"task_id": "count_parts_in_roi", "source_ref": "frame",
                      "goal": "Find and count parts.", "target_type": "PART"},
    }
    result = runtime.preview_action(ActionRequest(command, payload))
    assert result.status is ActionStatus.PREVIEW, result
    assert key in result.preview_payload
    if key == "run_summary":
        assert result.preview_payload[key]["status"] == "completed"
        assert result.preview_payload[key]["artifacts"][0]["artifact_role"] == "industrial_report"
    if key == "presets":
        assert result.preview_payload[key]
    if key == "preset_selection":
        assert result.preview_payload[key]["selected_preset_id"] == "count_parts"
    assert panel.industrial_cv_plan is plan


@pytest.mark.parametrize("command", ["cv.uav.list_presets", "cv.uav.recommend_preset"])
def test_uav_preset_reads_actual_provider(tmp_path, command):
    from tests.test_ai_agent_cv_uav_adapter import _FakeSettingsManager, _plan
    settings = _FakeSettingsManager({"cv.app_mode": "uav", "selector.app_mode": "uav"})
    plan = _plan()
    panel = SimpleNamespace(settings_manager=settings, uav_cv_plan=plan)
    runtime = _runtime(tmp_path, settings)
    runtime.attach("cv_panel", panel)
    payload = {} if command.endswith("list_presets") else {
        "natural_language_task": "Find the vehicle in the selected frame.",
        "task_card": {"task_id": "vehicle", "source_ref": "frame",
                      "goal": "Find vehicles.", "target_type": "VEHICLE"},
    }
    result = runtime.preview_action(ActionRequest(command, payload))
    assert result.status is ActionStatus.PREVIEW, result
    if command.endswith("list_presets"):
        assert result.preview_payload["presets"]
    else:
        assert result.preview_payload["preset_selection"]["state"] == "selected"
    assert panel.uav_cv_plan is plan


@pytest.mark.parametrize("command,key", [
    ("cv.ground_robotics.validate_transform_contract", "validation"),
    ("cv.ground_robotics.explain_traversability", "traversability_summary"),
    ("cv.ground_robotics.explain_localization", "localization_summary"),
])
def test_robotics_readonly_synthetic_recording_context(tmp_path, command, key):
    from tests.test_ai_agent_cv_adapter_live import _FakeSettingsManager, _make_cv_panel_snapshot_source
    from tests.test_ground_robotics_agent_provider import _sensor_context
    panel = _make_cv_panel_snapshot_source()
    panel.ground_robotics_cv_sensor_context = _sensor_context()
    panel.ground_robotics_cv_run = {
        "cv_mode": "ground_robotics", "run_id": "offline-fixture", "status": "completed",
        "localization_state": "tracking", "outputs": {
            "traversability": [{"cell_id": "free", "class": "traversable"},
                               {"cell_id": "unknown", "class": "unknown"}],
            "unknown_policy": "preserve_unknown",
            "localization": {"tracking_status": "tracking", "scale_status": "metric",
                             "poses": [{"pose_id": "p1"}], "uncertainty_status": "bounded"},
        },
    }
    runtime = _runtime(tmp_path, _FakeSettingsManager())
    runtime.attach("cv_panel", panel)
    result = runtime.preview_action(ActionRequest(command))
    assert result.status is ActionStatus.PREVIEW, result
    summary = result.preview_payload[key]
    if key == "validation":
        assert summary["status"] == "ok"
    elif key == "traversability_summary":
        assert summary["unknown_count"] == 1 and summary["count"] == 2
    else:
        assert summary["pose_count"] == 1 and summary["state"] == "tracking"


def test_available_methods_reads_finite_actual_method_registry(tmp_path):
    from tests.test_ai_agent_cv_adapter_live import _FakeSettingsManager, _make_cv_panel_snapshot_source
    runtime = _runtime(tmp_path, _FakeSettingsManager())
    runtime.attach("cv_panel", _make_cv_panel_snapshot_source())
    result = runtime.preview_action(ActionRequest("cv.list_available_methods"))
    assert result.status is ActionStatus.APPLIED, result
    assert result.output_payload["methods"]
    assert all(row["method_key"] for row in result.output_payload["methods"])


@pytest.mark.parametrize("kind,arguments", [
    ("canvas.select_elements", {}),
    ("canvas.set_elements_visibility", {"visible": False}),
    ("canvas.set_elements_locked", {"locked": True}),
    ("canvas.create_selection_area", {"padding": 2}),
    ("canvas.split_element_grid", {"rows": 2, "columns": 3}),
])
def test_canvas_review_apply_readback_and_undo(commands, kind, arguments):
    from screen_selector.selector.domain.selection_subject import SelectionSubjectKind
    query = commands.service.query({"element_ids": ["1"]})
    request = ActionRequest(kind, {"query_ref": query["query_ref"], **arguments}, commands.context)
    preview = commands.runtime.preview_action(request)
    assert preview.status is ActionStatus.PREVIEW and preview.preview_token, preview
    assert set(commands.canvas.elements_cache) == {"1", "2", "3", "4"}
    assert commands.history.stack.count() == 0
    result = commands.runtime.apply_action(replace(request, confirmed=True, preview_token=preview.preview_token))
    assert result.status is ActionStatus.APPLIED, result
    if kind == "canvas.select_elements":
        assert result.output_payload["element_ids"] == ["1"]
        assert tuple(item.id for item in commands.canvas.selection_set) == ("1",)
        assert commands.history.stack.count() == 0
    elif kind == "canvas.set_elements_visibility":
        assert "1" in commands.canvas.hidden_element_ids
    elif kind == "canvas.set_elements_locked":
        assert (SelectionSubjectKind.ELEMENT, "1") in commands.canvas.locked_canvas_objects
    else:
        created = result.output_payload["created_ids"]
        assert len(created) == (6 if kind.endswith("grid") else 1)
        assert set(created) <= set(commands.canvas.elements_cache)
    if kind != "canvas.select_elements":
        assert commands.history.stack.count() == 1
        assert commands.history.undo().ok
        assert set(commands.canvas.elements_cache) == {"1", "2", "3", "4"}
        assert "1" not in commands.canvas.hidden_element_ids
        assert (SelectionSubjectKind.ELEMENT, "1") not in commands.canvas.locked_canvas_objects
    assert commands.runtime.apply_action(replace(request, confirmed=True, preview_token=preview.preview_token)).status is ActionStatus.BLOCKED


def test_learning_empty_dataset_creation_uses_real_store(tmp_path):
    from ai_agent.adapters.learning_datasets import LearningDatasetAgentAdapter
    from learning_data import DETECTION_TASK_REF
    from learning_workspace.dataset_assistant.dataset_creation import DatasetCreationSubmissions
    from tests.test_ai_agent_dataset_creation import _owner
    owner = _owner(tmp_path)
    from learning_workspace.program_mode_projection import require_action
    owner.workspace._main_window = SimpleNamespace()
    owner.workspace._program_mode_context = "general"
    owner.workspace._require_mode_action = lambda action, **kw: require_action(owner.workspace, action, **kw)
    owner.submissions = SimpleNamespace(creation=DatasetCreationSubmissions(owner))
    adapter = LearningDatasetAgentAdapter(SimpleNamespace(learning_workspace=SimpleNamespace(dataset_assistant=owner)))
    registry = build_default_action_registry()
    read = registry.get("learning.describe_dataset_creation_target")
    target = adapter.apply(ActionRequest(read.kind), read)
    assert target.status is ActionStatus.APPLIED
    assert DETECTION_TASK_REF in target.output_payload["task_refs"]
    spec = registry.get("learning.create_dataset")
    request = ActionRequest(spec.kind, {"expected_revision": target.output_payload["revision"],
        "name": "Parts", "task_ref": DETECTION_TASK_REF, "class_names": ["Bolt", "Nut"]})
    preview = adapter.preview(request, spec)
    assert preview.status is ActionStatus.PREVIEW and preview.preview_token
    assert not (tmp_path / "datasets").exists()
    result = adapter.apply(replace(request, confirmed=True, preview_token=preview.preview_token), spec)
    assert result.status is ActionStatus.APPLIED, result
    assert [item["name"] for item in result.output_payload["classes"]] == ["Bolt", "Nut"]
    assert list((tmp_path / "datasets").rglob("*.sqlite*"))
    assert adapter.apply(replace(request, confirmed=True, preview_token=preview.preview_token), spec).status is ActionStatus.BLOCKED


def test_llm_local_selection_and_settings_navigation(tmp_path):
    from tests.test_ai_agent_llm_diagnostics import _adapter, _LLMSettingsHost
    from tests.platform_action_helpers import apply_previewed
    adapter = _adapter(tmp_path, with_key=True)
    registry = build_default_action_registry()
    spec = registry.get("llm.explain_role_selection")
    read = adapter.preview(ActionRequest(spec.kind, {"role": "agent"}), spec)
    assert read.status is ActionStatus.PREVIEW
    host = _LLMSettingsHost()
    adapter.attach_host_main_window(host)
    spec = registry.get("llm.open_settings")
    result = apply_previewed(adapter, ActionRequest(spec.kind), spec)
    assert result.status is ActionStatus.APPLIED
    assert host.open_calls == 1 and host.llm_settings_tab.focus_calls == [("profiles", "agent")]


def test_cancel_owned_export_drains_without_committing_files(qtbot, tmp_path, monkeypatch):
    from tests.test_agent_capture_export_operations import _runtime as capture_runtime
    from screen_selector.capture.application import export_controller as exports
    runtime, owner, _revision = capture_runtime(qtbot, tmp_path)
    entered, release = Event(), Event()
    original = exports._write_png_export
    def controlled(*args, **kwargs):
        entered.set()
        assert release.wait(10)
        return original(*args, **kwargs)
    monkeypatch.setattr(exports, "_write_png_export", controlled)
    try:
        request = ActionRequest("capture.export_frames_png", {"directory": str(tmp_path / "png")})
        preview = runtime.preview_action(request)
        start = runtime.apply_action(replace(request, confirmed=True, preview_token=preview.preview_token))
        assert start.status is ActionStatus.APPLIED, start
        identity = start.output_payload["job_id"]
        qtbot.waitUntil(entered.is_set)
        cancel = ActionRequest("capture.cancel_export", {"job_id": identity})
        preview = runtime.preview_action(cancel)
        assert preview.status is ActionStatus.PREVIEW, preview
        result = runtime.apply_action(replace(cancel, confirmed=True, preview_token=preview.preview_token))
        assert result.status is ActionStatus.APPLIED, result
        release.set()
        qtbot.waitUntil(lambda: owner.export_operation_status(identity)["state"] == "cancelled")
        assert owner.export_operation_status(identity)["files"] == []
        assert not (tmp_path / "png" / "export_manifest.json").exists()
    finally:
        release.set()
        owner.cleanup()
        qtbot.waitUntil(lambda: not owner.is_exporting)


def test_tree_module_handoff_prepares_review_then_records_local_delivery(tmp_path, monkeypatch):
    from ai_agent.adapters import tree_modules as module
    from tests.test_ai_agent_tree_codegen_live import _make_tree_module_canvas, _FakeTreeModuleCodegenBackend
    from tests.test_ai_agent_cv_adapter_live import _FakeSettingsManager
    canvas, root, project, manifest, _code = _make_tree_module_canvas(tmp_path)
    task_path = manifest.parent / "agent_task.md"
    backend = _FakeTreeModuleCodegenBackend()  # recording transport, no Code/native process
    class TaskOwner:
        def __init__(self, **kwargs):
            pass
        def agent_context_prompt(self, entry):
            return "Review LoginForm module context."
        def create_agent_task(self, identity):
            assert identity == root.id
            task_path.write_text("# Reviewed LoginForm task", encoding="utf8")
            return SimpleNamespace(ok=True, agent_task_path=str(task_path),
                                   registry_entry=dict(canvas.tree_modules_registry[0]))
    monkeypatch.setattr(module, "create_codegen_backend", lambda **kw: backend)
    monkeypatch.setattr("screen_selector.selector.application.tree_module_service.TreeModuleService", TaskOwner)
    # An unanswered file policy choice is a modal dialog: the test would never return.
    runtime = _runtime(tmp_path, _FakeSettingsManager({"agent_handoff.ask_project_file_policy": False}))
    runtime.attach("canvas", canvas)
    request = ActionRequest("tree_module.send_to_screph_code", {"module_id": "module_login_form"})
    preview = runtime.preview_action(request)
    assert preview.status is ActionStatus.PREVIEW and preview.preview_token, preview
    assert not task_path.exists() and not backend.open_calls
    result = runtime.apply_action(replace(request, confirmed=True, preview_token=preview.preview_token))
    assert result.status is ActionStatus.APPLIED, result
    assert task_path.read_text(encoding="utf8") == "# Reviewed LoginForm task"
    assert backend.send_calls == [(project.parent.resolve(), project.resolve(), task_path.resolve())]
    assert runtime.apply_action(replace(request, confirmed=True, preview_token=preview.preview_token)).status is ActionStatus.BLOCKED


def test_uav_plan_patch_with_current_revision_changes_only_owner_draft(tmp_path):
    from tests.test_ai_agent_cv_uav_adapter import _FakeSettingsManager, _settings_with_policy, _plan
    plan = _plan()
    settings = _settings_with_policy(**{"ai_agent.policy.cv_mode_plan_mutation_enabled": True})
    panel = SimpleNamespace(uav_cv_plan=plan, settings_manager=_FakeSettingsManager(
        {"cv.app_mode": "uav", "selector.app_mode": "uav"}))
    runtime = _runtime(tmp_path, settings)
    runtime.attach("cv_panel", panel)
    context = runtime.preview_action(ActionRequest("cv.uav.explain_context"))
    replacement = plan.to_dict()
    replacement["plan_id"] = "reviewed-uav-plan"
    request = ActionRequest("cv.uav.patch_plan_draft", {"draft_plan": replacement,
        "expected_context_revision": context.preview_payload["snapshot"]["context_revision"]})
    preview = runtime.preview_action(request)
    assert preview.status is ActionStatus.PREVIEW and preview.preview_token, preview
    assert panel.uav_cv_plan is plan
    result = runtime.apply_action(replace(request, confirmed=True, preview_token=preview.preview_token))
    assert result.status is ActionStatus.APPLIED, result
    assert panel.uav_cv_plan.to_dict() == replacement
    assert runtime.revert_action(result.output_payload["revert_token"]).status is ActionStatus.APPLIED
    assert panel.uav_cv_plan.to_dict() == plan.to_dict()


def test_settings_single_store_patch_requires_fresh_review_and_readback(history_owner):
    from settings_modules.agent_settings import value_revision
    from settings_modules.settings_manager import SettingsManager
    from tests.test_application_settings_history import A, B
    manager = history_owner.manager
    before = {key: manager.get_setting(key) for key in (A, B)}
    after = {key: not value for key, value in before.items()}
    adapter = SettingsDependenciesAgentAdapter(settings_manager=manager)
    spec = build_default_action_registry().get("settings.patch_values")
    request = ActionRequest(spec.kind, {"patch": after,
        "expected_revisions": {key: value_revision(value) for key, value in before.items()}})
    preview = adapter.preview(request, spec)
    assert preview.status is ActionStatus.PREVIEW and preview.preview_token, preview
    assert {key: manager.get_setting(key) for key in before} == before
    result = adapter.apply(replace(request, confirmed=True, preview_token=preview.preview_token), spec)
    assert result.status is ActionStatus.APPLIED, result
    restarted = SettingsManager(manager.settings_path)
    assert {key: restarted.get_setting(key) for key in after} == after
    assert adapter.apply(replace(request, confirmed=True, preview_token=preview.preview_token), spec).status is ActionStatus.BLOCKED


def test_http_skill_read_and_finish_return_answer_without_owner_effect(commands, qtbot, tmp_path, monkeypatch):
    from runtime.agent_hosts.codex.account_profile import AccountProfile
    from runtime.agent_hosts.mcp_server import AuthenticatedLoopbackMcpServer
    from runtime.agent_skills import SkillLibrary
    from runtime.agent_skills.models import SkillEntry
    from ai_agent.external.session import ExternalAgentSession, external_catalog
    from ai_agent.external.client import ScrephClient
    from ai_agent.external.connection import write_connection
    from tests.test_agent_external_session import payload, remote, drain
    skill = tmp_path / "skills" / "offline-review" / "SKILL.md"
    skill.parent.mkdir(parents=True)
    skill.write_text("---\nname: offline-review\ndescription: Review fixture evidence.\n---\n"
                     "Inspect the supplied local evidence before answering.", encoding="utf8")
    rows = [SkillEntry("offline-review", "Review fixture evidence.", str(skill), "user", True)]
    monkeypatch.setattr(SkillLibrary, "_profile", lambda self: AccountProfile(tmp_path / "private-profile"))
    monkeypatch.setattr(SkillLibrary, "_catalog", lambda *a, **kw: (list(rows), [], [], "codex"))
    session = ExternalAgentSession(commands.runtime, status_provider=lambda: {})
    session.begin_turn(commands.request, commands.context)
    answers = []
    session.result.connect(answers.append)
    server = AuthenticatedLoopbackMcpServer(server_name="fixture", catalog=external_catalog, call_tool=session.call)
    before = set(commands.canvas.elements_cache)
    try:
        with server:
            connection = write_connection(tmp_path / "private" / "connection.json", server.config)
            client = ScrephClient(connection)
            listing = payload(remote(qtbot, lambda: client.tool("screph_skills", {"command": "list"})))
            current = next(row for row in listing["skills"] if row["name"] == "offline-review")
            content = payload(remote(qtbot, lambda: client.tool("screph_skills",
                {"command": "read", "skill_ref": current["skill_ref"]})))
            assert "Inspect the supplied local evidence" in content["text"]
            finished = payload(remote(qtbot, lambda: client.tool("screph_finish", {"answer": "Fixture evidence reviewed."})))
            assert finished["status"] == "completed"
            qtbot.waitUntil(lambda: bool(answers))
            assert answers[0].answer == "Fixture evidence reviewed."
            assert answers[0].status == "completed"
            assert set(commands.canvas.elements_cache) == before and commands.history.stack.count() == 0
    finally:
        drain(qtbot, session)
