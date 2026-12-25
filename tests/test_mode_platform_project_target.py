"""Target intent crosses canonical Save and immutable Code context unchanged."""
from copy import deepcopy
from pathlib import Path
from types import SimpleNamespace
import json
import shutil

import pytest

from mode_plugins.api import PluginSpec
from mode_plugins.catalog import PluginRegistry, PluginUnavailable
from mode_plugins.platforms import PlatformSpec
from mode_plugins.project_target import (
    ProjectTargetService, capture_target_for_save, target_handoff_objective, validate_target_state,
)
from screen_selector.selector.application.save_profile_service import get_default_save_profile, save_profile_to_dict
from tests.project_state_test_double import ProjectStateRecorder


@pytest.fixture
def target_owner(monkeypatch):
    registry = PluginRegistry((PluginSpec(
        id="fixture", mode="industrial", title="Fixture", platforms=(
            PlatformSpec("alpha", "Alpha", "Review", guidance="Use Alpha's exact protocol"),
            PlatformSpec("beta", "Beta", "Review", guidance="Use Beta's exact protocol"),
        ), default_platform="alpha",
    ),))
    monkeypatch.setattr("mode_plugins.catalog.get_registry", lambda: registry)
    calls = []
    manager = SimpleNamespace(current_platform_target={}, current_project_id="fixture-project",
                              trigger_auto_save=lambda: calls.append("autosave"))
    window = SimpleNamespace(
        canvas_controller=SimpleNamespace(data_manager=manager), mark_dirty=lambda: calls.append("dirty"),
        settings_manager=SimpleNamespace(get_setting=lambda _key, default, **_kwargs: default),
    )
    handler = SimpleNamespace(main_window_ref=window, refresh_save_profile_ui=lambda: calls.append("refresh"),
                              save_only=lambda: calls.append("prepare") or True, default_save_dir="unused")
    window.action_handler = handler
    active = {"value": True, "busy": False}
    def guard():
        if not active["value"]:
            raise RuntimeError("extension_context_inactive")
    panel = SimpleNamespace(mw=window, extension_host=SimpleNamespace(
        transition_blocker=lambda: "operation_active" if active["busy"] else None))
    service = ProjectTargetService(panel, guard=guard, context=("industrial", "default"))
    return service, manager, handler, calls, active, registry


def test_passive_default_then_explicit_selection_is_project_owned(target_owner):
    service, manager, handler, calls, _, _ = target_owner
    assert service.current()["platform_id"] == "alpha"
    assert service.project_identity() == "fixture-project"
    assert not manager.current_platform_target
    assert not calls
    selected = service.select({"platform_id": "beta"})
    assert selected["guidance"] == "Use Beta's exact protocol"
    assert calls == ["dirty", "autosave", "refresh"]
    calls.clear()
    service.select({"platform_id": "beta"})
    assert not calls
    effective = capture_target_for_save(handler, get_default_save_profile(), "industrial")
    assert effective.project_target_by_mode["industrial"] == "screph_cv"
    assert manager.current_platform_target["active"]["platform_id"] == "beta"


def test_removed_selection_is_retained_and_blocks_output(target_owner):
    service, manager, handler, _, _, registry = target_owner
    service.select({"platform_id": "beta"})
    before = deepcopy(manager.current_platform_target)
    registry._plugins[("industrial", "default")] = PluginSpec(
        id="fixture", mode="industrial", title="Fixture", platforms=(
            PlatformSpec("alpha", "Alpha", "Review"),), default_platform="alpha")
    assert service.current()["platform_id"] == "beta"
    with pytest.raises(PluginUnavailable, match="unavailable:beta"):
        service.prepare()
    with pytest.raises(PluginUnavailable):
        capture_target_for_save(handler, get_default_save_profile(), "industrial")
    assert manager.current_platform_target == before


def test_cached_port_and_busy_work_refuse_target_mutation(target_owner):
    service, manager, _, calls, active, _ = target_owner
    active["busy"] = True
    with pytest.raises(RuntimeError, match="operation_active"):
        service.select({"platform_id": "beta"})
    with pytest.raises(RuntimeError, match="operation_active"):
        service.prepare()
    assert not manager.current_platform_target and not calls
    active["value"] = False
    with pytest.raises(RuntimeError, match="context_inactive"):
        service.current()
    with pytest.raises(RuntimeError, match="context_inactive"):
        service.open_code()
    with pytest.raises(RuntimeError, match="context_inactive"):
        service.project_identity()


def test_open_code_prepares_draft_with_agent_autostart_disabled(target_owner, monkeypatch):
    service, _, handler, _, _, _ = target_owner
    calls = []
    monkeypatch.setattr("screen_selector.selector.application.project_save_flow_service.save_with_current_profile",
                        lambda owner, **kwargs: calls.append((owner, kwargs)) or True)
    assert service.open_code()
    assert calls == [(handler, {"default_project_dir": "unused", "explicit_handoff": True,
                                "auto_start_code_agent_override": False})]


def test_published_package_opens_existing_code_owner_without_generation(target_owner, tmp_path, monkeypatch):
    service, _, handler, _, active, _ = target_owner
    calls = []
    monkeypatch.setattr("screen_selector.selector.application.code_tool_service.launch_code_tool",
                        lambda owner, path, **kwargs: calls.append((owner, path, kwargs)))
    service.open_package(tmp_path)
    assert calls == [(handler, str(tmp_path.resolve()), {"workspace_dir": str(tmp_path.resolve()), "for_generation": False})]
    with pytest.raises(ValueError, match="directory_unavailable"):
        service.open_package(tmp_path / "missing")
    active["busy"] = True
    with pytest.raises(RuntimeError, match="operation_active"):
        service.open_package(tmp_path)
    assert len(calls) == 1


def _empty_canvas():
    from PySide6.QtGui import QImage
    from tests.selector_project_load_support import ProjectLoadTestHost
    class Canvas(ProjectLoadTestHost, SimpleNamespace):
        __hash__ = object.__hash__
    canvas = Canvas(
        elements_map={}, graph_manager=SimpleNamespace(elements={}, edge_objects={}),
        canvas_view=SimpleNamespace(base_pixmap=QImage(), screen=lambda: None),
        main_window_logic=SimpleNamespace(settings_manager=SimpleNamespace(get_setting=lambda key, default=None: default)),
        tree_modules_for_project=lambda: [], feature_operation_history_for_project=lambda: [],
        project_canvas_object_state=lambda: {"hidden_ids": {"element": [], "feature": [], "edge": []}, "locked_objects": []},
        project_canvas_layer_state=lambda: {"layers": [{"id": name, "visible": True, "opacity": 1.0}
            for name in ("base", "cv", "annotations", "features", "agent", "measurements")]},
        restore_project_canvas_object_state=lambda _: None, restore_project_canvas_layer_state=lambda _: None,
        clear_all_data=lambda: None, set_base_image=lambda _: None,
    )
    canvas.initialize_project_load_host()
    return canvas


def test_custom_target_save_open_save_as_and_frozen_autosave(qapp, tmp_path, target_owner):
    from screen_selector.selector.persistence.data_manager import DataManager
    from screen_selector.selector.persistence.agent_document_adapter import build_agent_document_projection, load_agent_document_projection
    service, manager, handler, _, _, _ = target_owner
    instructions = "Use exact frame convention and custom transport. " * 130
    service.select({"platform_id": "custom", "custom_name": "Factory target", "custom_instructions": instructions})
    original = deepcopy(manager.current_platform_target)
    objective = target_handoff_objective(original)
    assert json.loads(objective.split("\n", 1)[1])["platform_id"] == "custom"
    assert "platform_target.active" in objective
    data = DataManager(_empty_canvas())
    handler.main_window_ref.canvas_controller.data_manager = data
    original_identity = service.project_identity()
    data.current_platform_target = deepcopy(original)
    saved_profile = save_profile_to_dict(get_default_save_profile())
    projection_profile = saved_profile["result_project"]["agent_documents"]
    projection_profile.update(enabled=True, max_text_chars=128)
    data.set_current_save_profile_payload(saved_profile)
    snapshot = data.capture_auto_save_snapshot()
    data.current_platform_target["active"]["title"] = "New live edit"
    path = tmp_path / "project.json"
    assert data.save_annotations_from_snapshot(snapshot, str(path))
    payload = json.loads(path.read_bytes())
    assert payload["platform_target"] == original
    restored = DataManager(_empty_canvas())
    restored.load_annotations(str(path))
    handler.main_window_ref.canvas_controller.data_manager = restored
    assert service.project_identity() == original_identity
    assert restored.current_platform_target == original
    moved = tmp_path / "renamed.json"
    assert restored.save_annotations(str(moved), project_name="Renamed")
    assert service.project_identity() == original_identity
    assert json.loads(moved.read_bytes())["platform_target"] == original
    build_agent_document_projection(moved, projection_profile)
    projected = load_agent_document_projection(moved)
    assert projected.context["project"]["platform_target"] == original["active"]
    assert projected.context["project"]["platform_target"]["custom_instructions"] == instructions
    from ide_interaction.agent_handoff_v2 import prepare_agent_handoff
    from ide_interaction.agent_handoff_v2.adapters import load_and_validate_delivery_bundle
    from ide_interaction.agent_handoff_v2.control_store import ControlStore
    handoff = prepare_agent_handoff(
        workspace=tmp_path, canonical_project_path=moved,
        adapter_profile_id="codex_vscode_manual_bridge", objective=objective,
        control_store=ControlStore(tmp_path / "handoff.sqlite3"),
    )
    delivered = handoff.bundle.resource_paths("agent_document_projection")
    assert len(delivered) == 1
    assert json.loads(delivered[0].read_bytes())["project"]["platform_target"] == original["active"]
    _, task, _ = load_and_validate_delivery_bundle(
        transport_path=handoff.bundle.transport_path, workspace=tmp_path, expected_task=handoff.intent.task,
    )
    assert task.objective == objective
    other = DataManager(_empty_canvas())
    other_path = tmp_path / "other.json"
    assert other.save_annotations(str(other_path))
    restored.load_annotations(str(other_path))
    assert service.project_identity() == other.current_project_id != original_identity
    loaded_identity = service.project_identity()
    restored._reset_current_manifest_state()
    assert restored.current_platform_target == {}
    assert service.project_identity() != loaded_identity


def test_ordinary_save_materializes_selected_platform_and_required_agent_brief(qapp, tmp_path, target_owner, monkeypatch):
    from screen_selector.selector.persistence.data_manager import DataManager
    from screen_selector.selector.application import project_save_flow_service as flow
    service, source_manager, handler, _, _, _ = target_owner
    service.select({"platform_id": "beta"})
    canvas = _empty_canvas()
    manager = DataManager(canvas)
    manager.current_platform_target = deepcopy(source_manager.current_platform_target)
    canvas.data_manager = manager
    window = handler.main_window_ref
    window.canvas_controller = canvas
    window.translation_manager = SimpleNamespace(get_current_language=lambda: "en_US")
    window.selection_manager = SimpleNamespace(get_all_elements_flat=lambda: [])
    window.project_state = ProjectStateRecorder()
    window.mark_clean = window.refresh_project_identity = lambda: None
    handler._validate_elements = lambda: True
    handler._current_program_mode = lambda: "industrial"
    handler.get_save_profile = get_default_save_profile
    handler._copy_guide = lambda directory, source, name: shutil.copyfile(source, Path(directory) / name)
    monkeypatch.setattr(flow, "_prepare_python_environment_after_save", lambda *_args, **_kwargs: None)
    monkeypatch.setattr(flow, "_update_project_diagnostics_after_save", lambda *_args, **_kwargs: None)
    monkeypatch.setattr(flow.notifications, "critical", lambda _parent, _title, message: pytest.fail(message))
    root = tmp_path / "output"
    assert flow.save_with_current_profile(
        handler, default_project_dir=str(tmp_path), destination=(str(root), "output", str(root / "output.json")),
        suppress_handoff=True,
    )
    source = root / "SCREPH_SOURCE_PROJECT" / "output.json"
    payload = json.loads(source.read_bytes())
    assert payload["platform_target"]["active"]["platform_id"] == "beta"
    assert payload["save_profile"]["target_id"] == "screph_cv"
    assert "Use Beta's exact protocol" in (root / "PROJECT.md").read_text(encoding="utf-8")
    assert "Сохранённый выбор платформы обязателен" in (root / "PROJECT.md").read_text(encoding="utf-8")


def test_invalid_target_rejected_before_loading_other_project_state(qapp, tmp_path, target_owner):
    from screen_selector.selector.persistence.data_manager import DataManager
    from screen_selector.selector.persistence.project_package_reader import ProjectPackageReader
    service, manager, _, _, _, _ = target_owner
    service.select({"platform_id": "alpha"})
    data = DataManager(_empty_canvas())
    data.current_platform_target = manager.current_platform_target
    path = tmp_path / "project.json"
    assert data.save_annotations(str(path))
    payload = json.loads(path.read_bytes())
    from schemas.project_validation import validate_canonical_project_schema
    assert not validate_canonical_project_schema(payload)
    canonical_schema = json.loads(Path("schemas/screph-project-0.3.0.schema.json").read_bytes())
    assert "platform_target" not in canonical_schema["properties"]
    future = deepcopy(payload)
    future["platform_target"]["schema_version"] = 2
    assert any("platform_target" in error for error in validate_canonical_project_schema(future))
    malformed = deepcopy(payload)
    malformed["platform_target"]["active"]["unknown"] = "not allowed"
    assert any("platform_target" in error for error in validate_canonical_project_schema(malformed))
    payload["platform_target"]["active"]["platform_id"] = "beta"
    path.write_text(json.dumps(payload), encoding="utf-8")
    result = ProjectPackageReader().read(str(path))
    assert not result.ok
    assert "platform_target_selection_mismatch" in result.error_detail
    with pytest.raises(ValueError):
        validate_target_state(payload["platform_target"])
