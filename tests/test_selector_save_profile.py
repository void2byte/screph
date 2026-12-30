from __future__ import annotations

from ui_common import notifications

import json
import hashlib
import logging
import os
import shutil
import time
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from jsonschema import Draft202012Validator
from PySide6.QtGui import QColor, QImage, QPixmap
from PySide6.QtWidgets import QApplication, QWidget

from screen_selector.capture.domain.project_timeline_state import (
    normalize_project_timeline_state, read_project_timeline_state,
)
from screen_selector.selector.application import project_save_flow_service
from screen_selector.selector.application import project_file_service
from screen_selector.selector.application import code_tool_service
from screen_selector.selector.application import project_diagnostics_service
from screen_selector.selector.application.save_profile_service import (
    DEFAULT_SAVE_PROFILE,
    SAVE_SCOPE_SUBPROJECT,
    SAVE_PROFILE_SETTINGS_KEY,
    SaveProfile,
    format_save_profile_view,
    get_default_save_profile,
    load_user_save_profile,
    normalize_save_profile,
    save_profile_to_settings_dict,
    save_user_save_profile,
    saving_prepares_environment,
)
from screen_selector.selector.domain.features import (
    FeatureGeometry,
    FeatureKind,
    FeatureMatch,
    FeaturePoint,
    ImagePrimitiveFeature,
)
from screen_selector.selector.domain.image_coordinates import CanvasImageContext
from screen_selector.selector.domain.models import (
    Edge,
    EdgeEndpoint,
    EdgeType,
    ImageAnnotationEntry,
    ScreenElement,
)
from screen_selector.selector.domain.markup_groups import (
    MarkupGroup,
    MarkupGroupMember,
)
from screen_selector.selector.persistence.artifact_index_validator import (
    ArtifactValidationReport,
    ArtifactIndexValidator,
)
from project_core.storage import ArtifactStore
from screen_selector.selector.persistence.data_manager import DataManager
from screen_selector.selector.application.temporal_markup_service import (
    temporal_markup_path,
)
from tests.project_state_test_double import ProjectStateRecorder
from screen_selector.selector.persistence.diagnostic_reports import DiagnosticsSummary
from screen_selector.selector.persistence.project_artifact_storage_preparer import (
    ProjectArtifactStoragePreparer,
)
from screen_selector.selector.persistence.project_canvas_image_loader import (
    ProjectCanvasImageLoader,
)
from screen_selector.selector.persistence.project_package_reader import (
    ProjectPackageReadResult,
    ProjectPackageReader,
)
from screen_selector.selector.persistence.project_cv_store import qimage_to_png_bytes
from screen_selector.selector.persistence.result_export_service import (
    ResultExportService,
)
from screen_selector.selector.persistence.source_image_context_writer import (
    SourceImageContextWriter,
)
from schemas.project_validation import canonical_project_schema_validator
from screen_selector.selector.persistence.feature_schema_validation import (
    feature_schema_validator,
)
from screen_selector.capture.domain.external_sources import (
    SOURCE_KIND_IMAGE_FILE,
    MediaSourceSpec,
)
from screen_selector.capture.domain.project_timeline_state import (
    missing_project_timeline_source_paths,
    project_timeline_state_path,
    read_project_timeline_state,
)
from application_test_lab.guided_tour.saved_project import BUNDLED, copy_snapshot
from settings_modules.settings_manager import SettingsManager
from settings_modules.settings_registry import build_settings_registry


pytestmark = pytest.mark.usefixtures("qapp")


def _project_targets(*, gui: str = "screph_automate") -> dict[str, str]:
    return {
        "general": "screph_cv",
        "gui_automation": gui,
        "industrial": "screph_cv",
        "uav": "screph_cv",
        "ground_robotics": "screph_cv",
    }


@pytest.fixture
def workspace_tmp_path(tmp_path: Path) -> Path:
    path = tmp_path / "test_selector_save_profile"
    path.mkdir()
    return path


@pytest.fixture
def prepared_python_environment(monkeypatch):
    """Save/Code policy tests do not install or probe machine dependencies."""
    from screen_selector.selector.persistence import project_python_environment_adapter as adapter

    calls = []

    def prepare(*, project_dir, workspace_root, project_name, project_target,
                profile, language_code, settings_manager=None):
        calls.append(dict(project_dir=Path(project_dir), workspace_root=Path(workspace_root),
                          project_name=project_name, project_target=project_target,
                          profile=profile, language_code=language_code))
        return adapter.ProjectPythonEnvironmentPreparation(
            status="ready", message="Prepared test environment", manager="test",
            project_root=Path(project_dir), workspace_root=Path(workspace_root),
        )

    monkeypatch.setattr(adapter, "prepare_project_python_environment", prepare)
    return calls


class _DummyPixmap:
    def isNull(self):
        return True


class _DummyCanvasView:
    def __init__(self):
        self.base_pixmap = _DummyPixmap()

    def screen(self):
        return None


class _DummySettingsManager:
    def get_setting(self, _key, default=None, **_kwargs):
        return default


class _DummyMainWindowLogic:
    def __init__(self):
        self.settings_manager = _DummySettingsManager()




def _empty_canvas_object_state() -> dict:
    return {
        "hidden_ids": {
            "element": [],
            "feature": [],
            "edge": [],
        },
        "locked_objects": [],
    }


def _default_canvas_layer_state() -> dict:
    return {
        "layers": [
            {"id": layer_id, "visible": True, "opacity": 1.0}
            for layer_id in (
                "base", "cv", "annotations", "features", "agent", "measurements"
            )
        ]
    }


from screen_selector.selector.domain.graph import GraphManager
from tests.selector_project_load_support import ProjectLoadTestHost


class _DummyCanvasController(ProjectLoadTestHost):
    def __init__(self, elements_map=None):
        self.graph_manager = GraphManager()
        self.canvas_view = _DummyCanvasView()
        self.main_window_logic = _DummyMainWindowLogic()
        self.elements_map = dict(elements_map or {})
        self.graph_manager.elements = self.elements_map
        self.features_map = {}
        self.feature_matches_map = {}
        self.markup_groups_map = {}
        self.current_project_file_path = None
        self.current_project_name = None
        self.initialize_project_load_host()

    def clear_all_data(self):
        self.graph_manager.clear_all_data()
        self.elements_map = self.graph_manager.elements
        self.features_map = {}
        self.feature_matches_map = {}
        self.markup_groups_map = {}

    def set_base_image(self, _pixmap):
        self.canvas_view.base_pixmap = _pixmap

    def project_canvas_object_state(self) -> dict:
        return _empty_canvas_object_state()

    def tree_modules_for_project(self):
        return []

    def feature_operation_history_for_project(self):
        return []

    def restore_project_canvas_object_state(self, payload) -> None:
        assert payload == _empty_canvas_object_state()

    def project_canvas_layer_state(self) -> dict:
        return _default_canvas_layer_state()

    def restore_project_canvas_layer_state(self, payload) -> None:
        assert payload == _default_canvas_layer_state()


def test_data_manager_without_autosave_directory_does_not_log_warning(caplog):
    with caplog.at_level(logging.DEBUG):
        DataManager(_DummyCanvasController())

    assert not any(record.levelno >= logging.WARNING for record in caplog.records)


def _build_element() -> ScreenElement:
    return ScreenElement(
        id="1",
        uuid_val="uuid-1",
        name="Button",
        x1=10,
        y1=20,
        x2=110,
        y2=60,
        properties={
            "geometry_source_revision": "test-source@presentation:1",
            "geometry_source_size_px": {"w": 120, "h": 80},
        },
    )


def _rect_geometry_payload(x: int, y: int, w: int, h: int) -> dict:
    return {
        "schema_version": "screph.geometry.v1",
        "type": "rect",
        "space": "screenshot_raw_px",
        "units": "px",
        "origin": "top_left",
        "bbox": {"x": x, "y": y, "w": w, "h": h},
        "closed": True,
        "geometry_revision": 0,
        "source": {"revision": "test-source@presentation:1"},
    }


def _install_region_capture_context(
    manager: DataManager,
    controller: _DummyCanvasController,
    *,
    source_image_path: Path | None = None,
) -> dict:
    image = QImage(120, 80, QImage.Format.Format_RGB32)
    image.fill(QColor(20, 40, 60))
    controller.canvas_view.base_pixmap = image
    source_bytes = qimage_to_png_bytes(image)
    # A live capture context identifies its pixels (ADR-050), not PNG bytes.
    from screen_selector.selector.persistence.source_material_identity import image_identity

    source_hash = image_identity(image)
    context = {
        "capture_provenance": "test_capture_context",
        "capture_origin": {"x": -300, "y": 40},
        "source_image_hash": source_hash,
        "raw_size_px": {"w": 120, "h": 80},
        "capture_target": {
            "kind": "region",
            "coordinate_space": "screen_physical_px",
            "rect": {"x": -300, "y": 40, "w": 120, "h": 80},
        },
    }
    if source_image_path is not None:
        source_image_path.write_bytes(source_bytes)
        context["source_image_ref"] = str(source_image_path)
    manager.set_current_capture_context(context)
    return context


def test_default_save_profile_summary_is_compact_and_editable():
    line1, line2, action = format_save_profile_view(DEFAULT_SAVE_PROFILE)

    assert line1 == "Auto · SCode"
    assert line2 == "manual · cur"
    assert action == "Изменить..."


def test_save_profile_settings_key_is_provider_declared():
    spec = build_settings_registry().get(SAVE_PROFILE_SETTINGS_KEY)

    assert spec is not None
    assert spec.owner == "screen_selector"
    assert spec.value_type is dict


def test_default_save_profile_satisfies_registered_settings_validator():
    spec = build_settings_registry().get(SAVE_PROFILE_SETTINGS_KEY)
    payload = save_profile_to_settings_dict(get_default_save_profile())

    assert spec is not None
    assert spec.validate(payload) == payload


def test_user_save_profile_survives_settings_manager_restart(tmp_path: Path):
    settings_path = tmp_path / "settings.json"
    profile_payload = {
        "project_target_by_mode": _project_targets(gui="pyautogui"),
        "code_tool_mode": "codex_vscode",
        "open_code_tool_after_save": False,
        "save_scope": SAVE_SCOPE_SUBPROJECT,
        "feature_output_profile": {
            "mode": "llm",
            "coordinate_space": "window_logical_px",
            "include_color_formats": ["hex"],
            "include_assets": False,
            "include_summary": False,
            "include_owner_links": False,
            "include_debug": True,
        },
    }

    first_manager = SettingsManager(settings_file=str(settings_path))
    assert save_user_save_profile(first_manager, profile_payload)

    on_disk = json.loads(settings_path.read_text(encoding="utf-8"))
    assert on_disk[SAVE_PROFILE_SETTINGS_KEY]["project_target_by_mode"] == (
        _project_targets(gui="pyautogui")
    )
    assert on_disk[SAVE_PROFILE_SETTINGS_KEY]["feature_output_profile"][
        "include_color_formats"
    ] == ["hex"]

    restarted_manager = SettingsManager(settings_file=str(settings_path))
    restored_profile = load_user_save_profile(restarted_manager)

    assert restored_profile.project_target_by_mode["gui_automation"] == "pyautogui"
    assert restored_profile.code_tool_mode == "codex_vscode"
    assert restored_profile.open_code_tool_after_save is False
    assert restored_profile.save_scope == SAVE_SCOPE_SUBPROJECT
    assert restored_profile.feature_output_profile.mode == "llm"
    assert (
        restored_profile.feature_output_profile.coordinate_space
        == "window_logical_px"
    )
    assert restored_profile.feature_output_profile.include_color_formats == ("hex",)
    assert restored_profile.feature_output_profile.include_assets is False
    assert restored_profile.feature_output_profile.include_summary is False
    assert restored_profile.feature_output_profile.include_owner_links is False
    assert restored_profile.feature_output_profile.include_debug is True


def test_action_handler_uses_user_save_profile_settings(monkeypatch):
    from screen_selector.selector import actions as actions_module

    saved_payload = {
        "project_target_by_mode": _project_targets(gui="pyautogui"),
        "code_tool_mode": "codex_vscode",
        "open_code_tool_after_save": False,
        "save_scope": SAVE_SCOPE_SUBPROJECT,
        "feature_output_profile": {
            "mode": "automation",
            "coordinate_space": "screen_physical_px",
            "include_color_formats": ["rgb", "hsv"],
        },
    }

    class _MemoryProfileSettingsManager:
        def __init__(self):
            self.values = {SAVE_PROFILE_SETTINGS_KEY: dict(saved_payload)}
            self.saved = []
            self.flush_count = 0

        def get_setting(self, key, default=None, **_kwargs):
            return self.values.get(key, default)

        def set_setting(self, key, value):
            self.values[key] = value
            self.saved.append((key, value))
            return True

        def flush_pending_save(self):
            self.flush_count += 1

    class _ProfileDataManager:
        def __init__(self):
            self.payload = {}

        def set_current_save_profile_payload(self, payload):
            self.payload = dict(payload or {})

        def get_current_save_profile_payload(self):
            return dict(self.payload or {})

    class _ToolsPanel:
        def set_save_profile_view(self, **kwargs):
            self.save_profile_view = kwargs

        def set_code_tool_view(self, **kwargs):
            self.code_tool_view = kwargs

    settings_manager = _MemoryProfileSettingsManager()
    data_manager = _ProfileDataManager()
    main_window = SimpleNamespace(
        settings_manager=settings_manager,
        canvas_controller=SimpleNamespace(data_manager=data_manager),
        tools_panel=_ToolsPanel(),
    )
    monkeypatch.setattr(
        "ide_interaction.code_interaction.create_backend",
        lambda *a, **kw: pytest.fail("loading a save profile must not prepare an editor"),
    )
    handler = actions_module.MainWindowActionHandler(main_window)

    assert handler.get_save_profile().project_target_by_mode["gui_automation"] == (
        "pyautogui"
    )
    assert handler.get_save_profile().code_tool_mode == "codex_vscode"

    handler.set_save_profile(
        {
            "project_target_by_mode": _project_targets(gui="pyautogui"),
            "code_tool_mode": "pearai",
            "open_code_tool_after_save": True,
            "save_scope": "current_project",
        }
    )
    assert settings_manager.values[SAVE_PROFILE_SETTINGS_KEY][
        "project_target_by_mode"
    ] == _project_targets(gui="pyautogui")
    assert data_manager.payload["project_target_by_mode"] == _project_targets(
        gui="pyautogui"
    )
    assert settings_manager.flush_count == 1
    assert handler.get_save_profile().code_tool_mode == "pearai"

    settings_manager.saved.clear()
    settings_manager.values[SAVE_PROFILE_SETTINGS_KEY] = dict(saved_payload)
    data_manager.payload = {}
    handler.refresh_save_profile_from_project()

    assert handler.get_save_profile().project_target_by_mode["gui_automation"] == (
        "pyautogui"
    )
    assert data_manager.payload["project_target_by_mode"] == _project_targets(
        gui="pyautogui"
    )
    assert settings_manager.saved == []
    assert handler.get_save_profile().code_tool_mode == "codex_vscode"


_ENVIRONMENT_CASES = (
    pytest.param(True, "screph_cv", True, id="enabled"),
    pytest.param(False, "screph_cv", False, id="disabled"),
    # ROS 2 uses its external environment, so Save has nothing to prepare.
    pytest.param(True, "ros2", False, id="ros2"),
)


@pytest.mark.parametrize(("enabled", "target", "prepares"), _ENVIRONMENT_CASES)
def test_the_panel_learns_whether_saving_prepares_a_python_environment(
    enabled, target, prepares,
):
    from screen_selector.selector import actions as actions_module

    payload = {
        "project_target_by_mode": {**_project_targets(), "industrial": target},
        "result_project": {"python_environment": {"enabled": enabled}},
    }
    assert saving_prepares_environment(
        normalize_save_profile(payload), "industrial",
    ) is prepares

    shown = []
    handler = SimpleNamespace(
        get_save_profile=lambda: normalize_save_profile(payload),
        _current_program_mode=lambda: "industrial",
        main_window_ref=SimpleNamespace(
            canvas_controller=None,
            tools_panel=SimpleNamespace(
                set_save_profile_view=lambda **view: shown.append(view),
            ),
        ),
    )
    actions_module.MainWindowActionHandler.refresh_save_profile_ui(handler)

    assert [view["prepares_environment"] for view in shown] == [prepares]


def test_an_unavailable_mode_promises_no_python_environment():
    from screen_selector.selector import actions as actions_module

    def unavailable():
        raise RuntimeError("program_mode_consumer_context_unaligned")

    shown = []
    actions_module.MainWindowActionHandler.refresh_save_profile_ui(SimpleNamespace(
        get_save_profile=get_default_save_profile,
        _current_program_mode=unavailable,
        main_window_ref=SimpleNamespace(tools_panel=SimpleNamespace(
            set_save_profile_view=lambda **view: shown.append(view),
        )),
    ))

    assert [view["prepares_environment"] for view in shown] == [False]


def test_data_manager_persists_save_profile_top_level(workspace_tmp_path: Path):
    element = _build_element()
    controller = _DummyCanvasController({"1": element})
    manager = DataManager(controller)
    controller.data_manager = manager
    payload = {
        "project_target_by_mode": _project_targets(gui="pyautogui"),
        "code_tool_mode": "codex_vscode",
        "open_code_tool_after_save": False,
        "save_scope": "subproject",
        "feature_output_profile": {
            "mode": "automation",
            "include_assets": False,
        },
    }
    manager.set_current_save_profile_payload(payload)

    project_path = workspace_tmp_path / "save_profile_project.json"
    assert manager.save_annotations(str(project_path), project_name="Save Profile")

    data = json.loads(project_path.read_text(encoding="utf-8"))
    assert data["json_role"] == "canonical_project"
    assert data["schema_version"] == "0.3.0"
    saved_project_id = data["project_info"]["project_id"]
    assert data["coordinate_contract"]["space"] == "screenshot_raw_px"
    assert data["coordinate_contract"]["units"] == "px"
    assert data["coordinate_contract"]["origin"] == "top_left"
    assert data["save_profile"] == payload
    assert "feature_output_profile" not in data
    assert "save_profile" not in data["metadata"]
    assert "feature_output_profile" not in data["metadata"]

    read_result = ProjectPackageReader().read(str(project_path))
    assert read_result.ok is True
    assert read_result.save_profile == payload
    assert read_result.feature_output_profile == payload["feature_output_profile"]
    assert read_result.timeline_selection == {}

    load_controller = _DummyCanvasController()
    load_manager = DataManager(load_controller)
    load_controller.data_manager = load_manager
    load_result = load_manager.load_annotations(str(project_path))
    elements_loaded = load_result.elements_loaded
    _edges_loaded = load_result.edges_loaded
    assert elements_loaded
    assert load_manager.current_project_id == saved_project_id
    assert load_manager.get_current_save_profile_payload() == payload

    round_trip_path = workspace_tmp_path / "save_profile_project_round_trip.json"
    assert load_manager.save_annotations(
        str(round_trip_path),
        project_name="Save Profile",
    )
    round_trip_data = json.loads(round_trip_path.read_text(encoding="utf-8"))
    assert round_trip_data["project_info"]["project_id"] == saved_project_id


def test_data_manager_carries_temporal_markup_through_save_as_and_autosave(
    workspace_tmp_path: Path,
):
    element = _build_element()
    autosave_dir = workspace_tmp_path / "autosave"
    controller = _DummyCanvasController({element.id: element})
    manager = DataManager(controller, auto_save_base_dir=str(autosave_dir))
    controller.data_manager = manager

    source_path = workspace_tmp_path / "temporal_source.json"
    target_path = workspace_tmp_path / "temporal_target.json"
    assert manager.save_annotations(str(source_path), project_name="Source")
    controller.current_project_file_path = str(source_path)

    sidecar_payload = {
        "json_role": "selector_temporal_markup",
        "schema_version": 2,
        "revision": 4,
        "tracks": [],
    }
    temporal_markup_path(source_path).write_text(
        json.dumps(sidecar_payload),
        encoding="utf-8",
    )

    assert manager.save_annotations(str(target_path), project_name="Target")
    assert temporal_markup_path(target_path).read_text(encoding="utf-8") == (
        temporal_markup_path(source_path).read_text(encoding="utf-8")
    )
    target_project = json.loads(target_path.read_text(encoding="utf-8"))
    assert target_project["temporal_markup"]["state"] == "present"
    assert target_project["temporal_markup"]["revision"] == 4
    assert target_project["temporal_markup"]["artifact_ref"] == (
        temporal_markup_path(target_path).name
    )
    saved, autosave_path = manager.save_auto_save_now()
    assert saved is True
    assert temporal_markup_path(autosave_path).read_text(encoding="utf-8") == (
        temporal_markup_path(source_path).read_text(encoding="utf-8")
    )
    autosave_project = json.loads(Path(autosave_path).read_text(encoding="utf-8"))
    assert autosave_project["temporal_markup"]["state"] == "present"
    assert autosave_project["temporal_markup"]["revision"] == 4

    temporal_markup_path(source_path).unlink()
    assert manager.save_annotations(str(target_path), project_name="Target")
    assert not temporal_markup_path(target_path).exists()
    assert json.loads(target_path.read_text(encoding="utf-8"))[
        "temporal_markup"
    ]["state"] == "empty"
    assert manager.save_auto_save_now()[0] is True
    assert not temporal_markup_path(autosave_path).exists()
    assert json.loads(Path(autosave_path).read_text(encoding="utf-8"))[
        "temporal_markup"
    ]["state"] == "empty"


def test_project_load_reports_missing_declared_temporal_markup_sidecar(
    workspace_tmp_path: Path,
):
    element = _build_element()
    controller = _DummyCanvasController({element.id: element})
    manager = DataManager(controller)
    controller.data_manager = manager
    project_path = workspace_tmp_path / "temporal_bound_project.json"
    assert manager.save_annotations(str(project_path), project_name="Bound")
    controller.current_project_file_path = str(project_path)
    temporal_markup_path(project_path).write_text(
        json.dumps(
            {
                "json_role": "selector_temporal_markup",
                "schema_version": 2,
                "revision": 2,
                "tracks": [],
            }
        ),
        encoding="utf-8",
    )
    assert manager.save_annotations(str(project_path), project_name="Bound")
    assert json.loads(project_path.read_text(encoding="utf-8"))[
        "temporal_markup"
    ]["state"] == "present"

    temporal_markup_path(project_path).unlink()
    load_controller = _DummyCanvasController()
    load_manager = DataManager(load_controller)
    load_controller.data_manager = load_manager
    load_result = load_manager.load_annotations(str(project_path))
    elements_loaded = load_result.elements_loaded
    _edges_loaded = load_result.edges_loaded

    assert elements_loaded is False
    assert any(
        item["message"] == "project_load_materialization_failed"
        and "temporal markup sidecar" in str(item.get("error") or "").lower()
        and "missing" in str(item.get("error") or "").lower()
        for item in load_manager.current_load_report["errors"]
    )


def test_data_manager_round_trips_canonical_markup_groups(
    workspace_tmp_path: Path,
):
    element = _build_element()
    controller = _DummyCanvasController({element.id: element})
    controller.markup_groups_map["track_1"] = MarkupGroup(
        id="track_1",
        name="Tracked object",
        group_kind="track",
        members=(
            MarkupGroupMember(
                target_kind="element",
                target_ref=element.id,
                role="observation",
                sequence_index=0,
            ),
        ),
        type_namespace="screph.uav",
        type_catalog_id="uav",
        type_id="TRACK_GROUP",
        properties={"source": "round_trip_test"},
    )
    manager = DataManager(controller)
    controller.data_manager = manager
    project_path = workspace_tmp_path / "markup_groups_project.json"

    assert manager.save_annotations(
        str(project_path),
        project_name="Markup Groups Round Trip",
    )
    saved = json.loads(project_path.read_text(encoding="utf-8"))
    assert saved["markup_groups"][0]["id"] == "track_1"

    load_controller = _DummyCanvasController()
    load_manager = DataManager(load_controller)
    load_controller.data_manager = load_manager
    load_result = load_manager.load_annotations(
        str(project_path)
    )
    elements_loaded = load_result.elements_loaded
    _edges_loaded = load_result.edges_loaded

    assert elements_loaded is True
    restored = load_controller.markup_groups_map["track_1"]
    assert restored.type_id == "TRACK_GROUP"
    assert restored.members[0].ref == ("element", element.id)
    assert restored.properties == {"source": "round_trip_test"}


def test_data_manager_autosave_transaction_commits_or_discards_requests(
    workspace_tmp_path: Path,
):
    controller = _DummyCanvasController()
    manager = DataManager(
        controller,
        auto_save_base_dir=str(workspace_tmp_path / "autosave"),
    )
    controller.data_manager = manager
    manager._autosave_running = True

    with manager.auto_save_transaction():
        manager.trigger_auto_save()
        assert manager._autosave_transaction_pending is True
        assert manager._autosave_rerun_requested is False

    assert manager._autosave_transaction_pending is False
    assert manager._autosave_rerun_requested is True

    manager._autosave_rerun_requested = False
    with pytest.raises(RuntimeError, match="rollback"):
        with manager.auto_save_transaction():
            manager.trigger_auto_save()
            raise RuntimeError("rollback")

    assert manager._autosave_transaction_pending is False
    assert manager._autosave_rerun_requested is False


def test_synchronous_autosave_cancels_inflight_staging_before_waiting_for_lock(
    workspace_tmp_path, monkeypatch,
):
    from threading import Event, Thread, get_ident
    from screen_selector.selector.persistence.project_domain_payload_builder import (
        ProjectDomainPayloadBuilder,
    )

    controller = _DummyCanvasController({"1": _build_element()})
    manager = DataManager(controller, auto_save_base_dir=str(workspace_tmp_path / "autosave"))
    controller.data_manager = manager
    assert manager.save_auto_save_now()[0]
    snapshot = manager.capture_auto_save_snapshot()
    generation = manager._autosave_generation
    started, release = Event(), Event()
    gui_thread = get_ident()
    original_build = ProjectDomainPayloadBuilder.build
    original_lock = manager._save_lock
    results = []
    publications = []
    original_publish = ProjectArtifactStoragePreparer.publish_prepared_storage

    def build(builder):
        if get_ident() != gui_thread:
            started.set()
            assert release.wait(5)
        return original_build(builder)

    def publish(*args, **kwargs):
        publications.append(get_ident())
        return original_publish(*args, **kwargs)

    class ObservedLock:
        def __enter__(self):
            if get_ident() == gui_thread and started.is_set():
                release.set()
            return original_lock.__enter__()

        def __exit__(self, *args):
            return original_lock.__exit__(*args)

    manager._save_lock = ObservedLock()
    monkeypatch.setattr(ProjectDomainPayloadBuilder, "build", build)
    monkeypatch.setattr(ProjectArtifactStoragePreparer, "publish_prepared_storage", publish)
    worker = Thread(target=lambda: results.append(manager.save_annotations_from_snapshot(
        snapshot, manager.get_auto_save_filepath(), expected_autosave_generation=generation,
    )))
    worker.start()
    try:
        assert started.wait(5)
        controller.clear_all_data()
        manager._autosave_rerun_requested = True
        assert manager.save_auto_save_now()[0]
    finally:
        release.set()
        worker.join(timeout=5)
    assert not worker.is_alive()
    assert results == [True]
    assert publications == [gui_thread]  # The old snapshot never publishes.
    assert not manager._autosave_rerun_requested
    assert json.loads(Path(manager.get_auto_save_filepath()).read_text(encoding="utf-8"))["gui_elements"] == []
    assert not list(Path(manager.auto_save_base_dir).glob("*.__staging"))


@pytest.mark.parametrize("replaced", [True, False], ids=["superseded", "owner_retired"])
def test_autosave_cancels_only_for_replacement_before_publication(workspace_tmp_path, monkeypatch, replaced):
    from screen_selector.selector.persistence.project_package_writer import ProjectPackageWriter

    controller = _DummyCanvasController({"1": _build_element()})
    manager = DataManager(controller, auto_save_base_dir=str(workspace_tmp_path / "autosave"))
    controller.data_manager = manager
    assert manager.save_auto_save_now()[0]
    path = Path(manager.get_auto_save_filepath())
    previous = path.read_bytes()
    snapshot = manager.capture_auto_save_snapshot()
    generation = manager._autosave_generation
    original_write_tmp = ProjectPackageWriter._write_project_json_tmp

    def invalidate_after_validation(writer, payload):
        result = original_write_tmp(writer, payload)
        if replaced:
            manager._autosave_generation += 1
            manager._autosave_superseded_before = manager._autosave_generation
        else:
            manager.stop_auto_save()
        return result

    monkeypatch.setattr(ProjectPackageWriter, "_write_project_json_tmp", invalidate_after_validation)
    assert manager.save_annotations_from_snapshot(
        snapshot, str(path), project_name="Detached snapshot",
        expected_autosave_generation=generation,
    )
    if replaced:
        assert path.read_bytes() == previous
    else:
        assert json.loads(path.read_text(encoding="utf-8"))["project_info"]["name"] == "Detached snapshot"
    assert not list(path.parent.glob("*.__staging"))
    assert not list(path.parent.glob(".*.tmp"))
    assert ProjectPackageReader().read(str(path)).ok


def test_synchronous_autosave_supersedes_queued_snapshot(workspace_tmp_path):
    controller = _DummyCanvasController({"1": _build_element()})
    manager = DataManager(controller, auto_save_base_dir=str(workspace_tmp_path / "autosave"))
    controller.data_manager = manager
    old_generation = manager._autosave_generation
    ok, path = manager.save_auto_save_now()
    assert ok
    saved = Path(path).read_bytes()
    assert manager.save_annotations_from_snapshot(
        object(), path, expected_autosave_generation=old_generation,
    )
    assert Path(path).read_bytes() == saved


class _SourceCanvasController(_DummyCanvasController):
    def set_image_context_from_capture_context(self, payload) -> None:
        if self.image_source is not None:
            self.image_source = self.image_source.with_context(
                CanvasImageContext.from_capture_context(payload))


class _ClosingAutosave:
    """A Selector owner whose close may keep the stored autosave."""

    def __init__(self, directory: Path, elements=None):
        self.controller = _SourceCanvasController(elements)
        self.show("navy")
        self.manager = DataManager(self.controller, auto_save_base_dir=str(directory))
        self.controller.data_manager = self.manager
        self.path = Path(self.manager.get_auto_save_filepath())
        self.timeline = {"kind": "empty", "sources": [], "clips": [], "frame_count": 0,
                         "current_frame": 0, "timeline_id": "timeline-1", "timeline_revision": 1}
        self.manager._get_project_timeline_state = lambda: normalize_project_timeline_state(self.timeline)

    def show(self, color: str) -> None:
        image = QImage(120, 80, QImage.Format.Format_RGB32)
        image.fill(QColor(color))
        self.controller.canvas_view.base_pixmap = image

    def saved(self) -> dict:
        return json.loads(self.path.read_text(encoding="utf-8"))

    def save_in_background(self) -> None:
        assert self.manager.save_annotations_from_snapshot(
            self.manager.capture_auto_save_snapshot(), str(self.path),
            expected_autosave_generation=self.manager._autosave_generation,
        )

    def close_writes(self) -> bool:
        before = self.path.read_bytes() if self.path.exists() else b""
        ok, path = self.manager.save_auto_save_now(skip_unchanged=True)
        assert ok and Path(path) == self.path, self.manager.current_save_diagnostics
        return self.path.read_bytes() != before


def test_closing_keeps_the_autosave_only_while_it_holds_the_open_project(workspace_tmp_path):
    from camera_calibration.application.library import CalibrationLibrary

    element = _build_element()
    owner = _ClosingAutosave(workspace_tmp_path / "autosave", {"1": element})
    assert owner.close_writes()  # Nothing is stored yet.
    owner.save_in_background()
    assert not owner.close_writes()

    element.name = "Renamed"
    assert owner.close_writes()
    assert owner.saved()["gui_elements"][0]["name"] == "Renamed"

    owner.save_in_background()
    owner.timeline["timeline_revision"] = 2
    assert owner.close_writes()
    assert read_project_timeline_state(owner.path).timeline_revision == 2

    owner.save_in_background()
    owner.show("white")
    assert owner.close_writes()

    owner.save_in_background()
    library = CalibrationLibrary().to_dict()
    owner.controller.camera_calibration_project_service = SimpleNamespace(snapshot=lambda: library)
    assert owner.close_writes()
    owner.save_in_background()
    assert owner.saved()["camera_calibration_library"] == library
    assert not owner.close_writes()

    # A stored material changed behind the owner: only a full save restores it.
    material = next(owner.path.parent.glob("*_artifacts/**/*.png"))
    stored = material.read_bytes()
    material.write_bytes(stored + b" ")
    assert owner.close_writes()
    assert material.read_bytes() == stored


def test_closing_an_unchanged_restored_autosave_leaves_it_untouched(workspace_tmp_path):
    directory = workspace_tmp_path / "autosave"
    _ClosingAutosave(directory, {"1": _build_element()}).save_in_background()

    restored = _ClosingAutosave(directory)
    assert restored.manager.load_auto_save()[0]
    assert not restored.close_writes()
    restored.controller.elements_map["1"].x2 += 1
    assert restored.close_writes()

    reopened = _ClosingAutosave(directory)
    assert reopened.manager.load_auto_save()[0]
    assert reopened.controller.elements_map["1"].x2 == restored.controller.elements_map["1"].x2


@pytest.mark.parametrize("edited", [False, True], ids=["same_project", "edited_project"])
def test_closing_waits_for_a_running_autosave_of_the_same_project(workspace_tmp_path, monkeypatch, edited):
    from threading import Event, Thread, get_ident
    from screen_selector.selector.persistence.project_domain_payload_builder import (
        ProjectDomainPayloadBuilder,
    )

    element = _build_element()
    owner = _ClosingAutosave(workspace_tmp_path / "autosave", {"1": element})
    snapshot, generation = owner.manager.capture_auto_save_snapshot(), owner.manager._autosave_generation
    gui_thread, started, release, publications = get_ident(), Event(), Event(), []
    original_build = ProjectDomainPayloadBuilder.build
    original_publish = ProjectArtifactStoragePreparer.publish_prepared_storage
    original_lock = owner.manager._save_lock

    def build(builder):
        if get_ident() != gui_thread:
            started.set()
            assert release.wait(5)
        return original_build(builder)

    def publish(*args, **kwargs):
        publications.append("close" if get_ident() == gui_thread else "background")
        return original_publish(*args, **kwargs)

    class ReleasingLock:
        def __enter__(self):
            if get_ident() == gui_thread and started.is_set():
                release.set()
            return original_lock.__enter__()

        def __exit__(self, *args):
            return original_lock.__exit__(*args)

    owner.manager._save_lock = ReleasingLock()
    monkeypatch.setattr(ProjectDomainPayloadBuilder, "build", build)
    monkeypatch.setattr(ProjectArtifactStoragePreparer, "publish_prepared_storage", publish)
    worker = Thread(target=lambda: owner.manager.save_annotations_from_snapshot(
        snapshot, str(owner.path), expected_autosave_generation=generation,
    ))
    worker.start()
    try:
        assert started.wait(5)
        if edited:
            element.name = "Renamed"
        assert owner.manager.save_auto_save_now(skip_unchanged=True)[0]
    finally:
        release.set()
        worker.join(timeout=5)
    assert publications == (["close"] if edited else ["background"])
    assert owner.saved()["gui_elements"][0]["name"] == element.name


def test_closed_autosave_owner_ignores_queued_worker_and_late_requests(qtbot, monkeypatch, workspace_tmp_path):
    from screen_selector.selector.persistence import data_manager as module
    controller = _DummyCanvasController()
    manager = DataManager(controller, auto_save_base_dir=str(workspace_tmp_path / "autosave"))
    monkeypatch.setattr(manager, "capture_auto_save_snapshot", lambda: object())
    queued = []
    monkeypatch.setattr(module, "QThreadPool", SimpleNamespace(
        globalInstance=lambda: SimpleNamespace(start=queued.append),
    ))
    manager.trigger_auto_save()
    manager.trigger_auto_save()
    assert manager._autosave_rerun_requested
    manager.stop_auto_save()
    queued[0].run()
    manager.trigger_auto_save()
    assert len(queued) == 1
    assert not Path(manager.get_auto_save_filepath()).exists()
    qtbot.waitUntil(lambda: not manager._autosave_running)


def test_autosave_recovers_after_thread_pool_start_failure(qtbot, monkeypatch, workspace_tmp_path):
    from screen_selector.selector.persistence import data_manager as module
    controller = _DummyCanvasController()
    manager = DataManager(controller, auto_save_base_dir=str(workspace_tmp_path / "autosave"))
    monkeypatch.setattr(manager, "capture_auto_save_snapshot", lambda: object())
    def fail(_runnable):
        raise RuntimeError("pool unavailable")
    monkeypatch.setattr(module, "QThreadPool", SimpleNamespace(
        globalInstance=lambda: SimpleNamespace(start=fail),
    ))
    manager.trigger_auto_save()
    assert not manager._autosave_running
    queued = []
    monkeypatch.setattr(module, "QThreadPool", SimpleNamespace(
        globalInstance=lambda: SimpleNamespace(start=queued.append),
    ))
    manager.trigger_auto_save()
    assert len(queued) == 1
    manager.stop_auto_save()
    queued[0].run()
    qtbot.waitUntil(lambda: not manager._autosave_running)


@pytest.mark.parametrize("bad_value", [float("nan"), object()], ids=["nonfinite", "nonserializable"])
def test_failed_project_json_serialization_discards_partial_file(tmp_path, bad_value):
    from screen_selector.selector.persistence.project_package_writer import ProjectPackageWriter
    target = tmp_path / "project.json"
    target.write_text('{"old":true}', encoding="utf-8")
    writer = ProjectPackageWriter(
        filepath=str(target), project_dir=str(tmp_path),
        artifact_dir_name="artifacts", artifact_store=None,
    )
    with pytest.raises((TypeError, ValueError)):
        writer._write_project_json_tmp({"value": bad_value})
    assert target.read_text(encoding="utf-8") == '{"old":true}'
    assert list(tmp_path.iterdir()) == [target]


@pytest.mark.parametrize("content", [b"[]", b'{"value":NaN}', b'{"value":1e400}', b"\xff"])
def test_project_reader_reports_invalid_json_values_without_raising(tmp_path, content):
    path = tmp_path / "project.json"
    path.write_bytes(content)
    result = ProjectPackageReader().read(str(path))
    assert not result.ok
    assert result.error == "invalid_project_payload"


def test_source_marker_invalid_shape_is_a_read_failure(tmp_path):
    path = tmp_path / "project.json"
    path.write_text("{}", encoding="utf-8")
    (tmp_path / "SOURCE_PROJECT.json").write_text("[]", encoding="utf-8")
    result = ProjectPackageReader().read(str(path))
    assert not result.ok
    assert "must be an object" in result.error_detail


def test_data_manager_autosave_reruns_after_inflight_save_finishes(
    workspace_tmp_path: Path,
):
    controller = _DummyCanvasController()
    manager = DataManager(
        controller,
        auto_save_base_dir=str(workspace_tmp_path / "autosave"),
    )
    controller.data_manager = manager
    requested = []
    manager._autosave_running = True
    manager._autosave_rerun_requested = True
    manager.trigger_auto_save = lambda: requested.append("rerun")

    manager._on_autosave_finished(True, "autosave.json")

    assert manager._autosave_running is False
    assert manager._autosave_rerun_requested is False
    assert requested == ["rerun"]


def test_data_manager_load_fails_closed_when_canvas_checkpoint_fails(
    workspace_tmp_path: Path,
):
    element = _build_element()
    controller = _DummyCanvasController({"1": element})
    manager = DataManager(controller)
    controller.data_manager = manager
    controller.features_map["feat_existing"] = object()

    project_path = workspace_tmp_path / "project.json"
    writer = DataManager(_DummyCanvasController())
    assert writer.save_annotations(str(project_path))

    def _broken_checkpoint():
        raise RuntimeError("checkpoint failed")

    controller.capture_project_load_checkpoint = _broken_checkpoint

    assert not manager.load_annotations(str(project_path)).committed
    assert controller.elements_map == {"1": element}
    assert set(controller.features_map) == {"feat_existing"}
    assert manager.current_load_report["status"] == "failed"
    assert manager.current_load_report["errors"][0]["message"] == (
        "project_load_failed"
    )
    assert "checkpoint failed" in manager.current_load_report["errors"][0]["error"]


def test_data_manager_saves_and_removes_project_timeline_state(
    workspace_tmp_path: Path,
):
    source_path = workspace_tmp_path / "external.png"
    source_path.write_bytes(b"fake-png")
    source = MediaSourceSpec(
        kind=SOURCE_KIND_IMAGE_FILE,
        path=str(source_path),
        frame_count=1,
    )
    controller = _DummyCanvasController({"1": _build_element()})
    capture_widget = SimpleNamespace(
        get_project_timeline_state=lambda: {
            "kind": "media",
            "sources": [source],
            "clips": [
                {
                    "source_path": source.path,
                    "frame_count": 1,
                    "clip_id": source.clip_id,
                    "asset_id": source.asset_id,
                    "asset_revision_id": source.asset_revision_id,
                }
            ],
            "frame_count": 1,
            "current_frame": 0,
            "timeline_id": "timeline-test",
            "timeline_revision": 1,
        }
    )
    controller.main_window_logic.screen_capture_widget = capture_widget
    manager = DataManager(controller)
    controller.data_manager = manager
    project_path = workspace_tmp_path / "timeline_project.json"

    assert manager.save_annotations(str(project_path), project_name="Timeline")
    restored = read_project_timeline_state(project_path)
    assert restored is not None
    assert restored.sources[0].path == str(source_path.resolve())
    assert manager.get_current_save_diagnostics()["timeline_state"]["status"] == "saved"

    capture_widget.get_project_timeline_state = lambda: None
    assert manager.save_annotations(str(project_path), project_name="Timeline")
    assert not project_timeline_state_path(project_path).exists()
    assert manager.get_current_save_diagnostics()["timeline_state"]["status"] == "absent"


def test_data_manager_resave_keeps_bundled_timeline_portable_after_move(
    workspace_tmp_path: Path,
):
    descriptor, _ = copy_snapshot(BUNDLED, workspace_tmp_path / "copied")
    source_project = descriptor.parent / "SCREPH_SOURCE_PROJECT" / descriptor.name
    state = read_project_timeline_state(source_project)
    assert state is not None

    controller = _DummyCanvasController({"1": _build_element()})
    controller.main_window_logic.screen_capture_widget = SimpleNamespace(
        get_project_timeline_state=state.to_dict,
    )
    manager = DataManager(controller)
    controller.data_manager = manager
    assert manager.save_annotations(str(source_project), project_name="Timeline")

    sidecar = project_timeline_state_path(source_project)
    payload = json.loads(sidecar.read_text(encoding="utf-8"))
    expected = [f"../test-images/{name}.png" for name in ("original", "shifted", "absent")]
    assert [source["path"] for source in payload["sources"]] == expected
    assert [clip["source_path"] for clip in payload["clips"]] == expected

    moved = workspace_tmp_path / "moved"
    shutil.move(str(descriptor.parent), str(moved))
    moved_project = moved / "SCREPH_SOURCE_PROJECT" / descriptor.name
    restored = read_project_timeline_state(moved_project)
    assert restored is not None
    assert missing_project_timeline_source_paths(restored) == ()
    assert [source.path for source in restored.sources] == [
        str((moved / "test-images" / f"{name}.png").resolve())
        for name in ("original", "shifted", "absent")
    ]


def test_data_manager_rejects_invalid_timeline_state_before_project_write(
    workspace_tmp_path: Path,
):
    source_path = workspace_tmp_path / "source.png"
    source_path.write_bytes(b"fake-png")
    source = MediaSourceSpec(
        kind=SOURCE_KIND_IMAGE_FILE,
        path=str(source_path),
        frame_count=1,
    )
    controller = _DummyCanvasController({"1": _build_element()})
    controller.main_window_logic.screen_capture_widget = SimpleNamespace(
        get_project_timeline_state=lambda: {
            "kind": "media",
            "sources": [source],
            "clips": [],
            "frame_count": 1,
            "current_frame": 0,
            "timeline_id": "timeline-test",
            "timeline_revision": 1,
        }
    )
    manager = DataManager(controller)
    project_path = workspace_tmp_path / "invalid_timeline_project.json"

    assert manager.save_annotations(str(project_path), project_name="Invalid") is False
    assert not project_path.exists()
    assert "Количество клипов не совпадает" in (
        manager.get_current_save_diagnostics()["error"]
    )


@pytest.mark.parametrize("stage", ["preparation", "publication"])
def test_timeline_save_failure_reports_whether_canonical_project_was_written(
    workspace_tmp_path, monkeypatch, stage,
):
    from screen_selector.selector.persistence import data_manager as owner
    from screen_selector.capture.domain.project_timeline_state import ProjectTimelineStateError

    controller = _DummyCanvasController({"1": _build_element()})
    manager = DataManager(controller)
    controller.data_manager = manager
    target = workspace_tmp_path / "timeline_failure.json"

    def fail(*_args, **_kwargs):
        raise ProjectTimelineStateError("recorded frame could not be published")

    monkeypatch.setattr(owner, "prepare_project_timeline_state" if stage == "preparation"
                        else "write_project_timeline_state", fail)

    assert manager.save_annotations(str(target), project_name="Failure") is False
    diagnostics = manager.get_current_save_diagnostics()
    assert diagnostics["canonical_written"] is (stage == "publication")
    assert diagnostics["issue_code"] == f"project_timeline_{stage}_failed"
    assert target.exists() is (stage == "publication")


def test_canonical_save_receipt_keeps_published_bytes_after_late_failure(
    workspace_tmp_path, monkeypatch,
):
    from screen_selector.selector.persistence.project_package_writer import CanonicalSaveReceipt
    from screen_selector.selector.persistence.project_artifact_storage_preparer import (
        ProjectArtifactStoragePreparer,
    )

    controller = _DummyCanvasController({"1": _build_element()})
    manager = DataManager(controller)
    controller.data_manager = manager
    target = workspace_tmp_path / "receipt.json"
    first = CanonicalSaveReceipt()
    assert manager.save_annotations(str(target), "First", canonical_save=first)
    assert first.before is None
    assert first.published == target.read_bytes()
    with pytest.raises(RuntimeError, match="one save only"):
        manager.save_annotations(str(target), "Reuse", canonical_save=first)

    second = CanonicalSaveReceipt()
    commit = ProjectArtifactStoragePreparer.commit_published_storage

    def fail_after_commit(storage):
        commit(storage)
        assert second.published == target.read_bytes()
        target.write_bytes(b'{"external":true}')
        raise OSError("late commit failure")

    monkeypatch.setattr(ProjectArtifactStoragePreparer, "commit_published_storage", fail_after_commit)
    assert not manager.save_annotations(str(target), "Second", canonical_save=second)
    assert second.before == first.published
    assert json.loads(second.published)["project_info"]["name"] == "Second"
    assert target.read_bytes() == b'{"external":true}'
    assert manager.get_current_save_diagnostics()["canonical_written"] is True


@pytest.mark.parametrize("change", ["create", "edit", "remove"])
def test_canonical_save_receipt_rejects_changed_document_before_replace(
    workspace_tmp_path, monkeypatch, change,
):
    from screen_selector.selector.persistence.project_package_writer import CanonicalSaveReceipt
    from screen_selector.selector.persistence.project_artifact_storage_preparer import (
        ProjectArtifactStoragePreparer,
    )

    controller = _DummyCanvasController({"1": _build_element()})
    manager = DataManager(controller)
    controller.data_manager = manager
    target = workspace_tmp_path / "conflict.json"
    before = None
    if change != "create":
        assert manager.save_annotations(str(target), "First")
        before = target.read_bytes()
    update = ProjectArtifactStoragePreparer.update_publication_canonical_digest

    def edit_before_replace(storage, temporary):
        update(storage, temporary)
        if change == "remove":
            target.unlink()
        else:
            target.write_bytes(b'{"external":true}')

    monkeypatch.setattr(ProjectArtifactStoragePreparer, "update_publication_canonical_digest",
                        edit_before_replace)
    receipt = CanonicalSaveReceipt()
    assert not manager.save_annotations(str(target), "Second", canonical_save=receipt)
    assert receipt.before == before
    assert receipt.published is None
    assert receipt.conflict
    assert manager.get_current_save_diagnostics()["issue_code"] == "canonical_save_conflict"
    if change == "remove":
        assert not target.exists()
    else:
        assert target.read_bytes() == b'{"external":true}'
    assert not list(target.parent.glob(".*.tmp"))


def test_load_auto_save_restores_valid_empty_project(workspace_tmp_path: Path):
    autosave_dir = workspace_tmp_path / "autosave"
    controller = _DummyCanvasController()
    manager = DataManager(controller, auto_save_base_dir=str(autosave_dir))
    controller.data_manager = manager

    saved, autosave_path = manager.save_auto_save_now()
    assert saved is True
    assert Path(autosave_path).exists()

    loaded, loaded_path = manager.load_auto_save()

    assert loaded is True
    assert loaded_path == autosave_path
    assert manager.current_load_report["status"] == "ok"
    assert manager.current_load_report["items_loaded_count"] == 0


def test_load_auto_save_rejects_corrupt_project_instead_of_treating_it_as_absent(
    workspace_tmp_path: Path,
):
    autosave_dir = workspace_tmp_path / "autosave"
    autosave_dir.mkdir()
    controller = _DummyCanvasController()
    manager = DataManager(controller, auto_save_base_dir=str(autosave_dir))
    controller.data_manager = manager
    path = Path(manager.get_auto_save_filepath())
    original = b'{"broken":'
    path.write_bytes(original)

    with pytest.raises(RuntimeError, match="autosave could not be restored"):
        manager.load_auto_save()
    assert path.read_bytes() == original


def test_save_during_selector_startup_preserves_existing_project(workspace_tmp_path):
    from types import SimpleNamespace
    from unittest.mock import Mock

    controller = _DummyCanvasController()
    manager = DataManager(controller)
    controller.data_manager = manager
    path = workspace_tmp_path / "startup.json"
    assert manager.save_annotations(str(path), project_name="Original")
    original = path.read_bytes()
    getter = Mock()
    controller.main_window_logic = SimpleNamespace(
        frame_service=SimpleNamespace(startup_pending=True),
        screen_capture_widget=SimpleNamespace(get_project_timeline_state=getter),
    )

    assert not manager.save_annotations(str(path), project_name="Temporary empty")
    assert path.read_bytes() == original
    assert not manager.get_current_save_diagnostics()["canonical_written"]
    getter.assert_not_called()


def test_load_auto_save_restores_new_project_with_only_base_screenshot(
    workspace_tmp_path: Path,
):
    autosave_dir = workspace_tmp_path / "autosave"
    image = QImage(5, 3, QImage.Format.Format_RGB32)
    image.fill(QColor(20, 40, 60))
    controller = _DummyCanvasController()
    controller.canvas_view.base_pixmap = image
    manager = DataManager(controller, auto_save_base_dir=str(autosave_dir))
    controller.data_manager = manager

    saved, autosave_path = manager.save_auto_save_now()
    assert saved is True
    assert Path(autosave_path).exists()

    controller.canvas_view.base_pixmap = _DummyPixmap()
    loaded, loaded_path = manager.load_auto_save()

    assert loaded is True
    assert loaded_path == autosave_path
    assert controller.canvas_view.base_pixmap is not None
    assert not controller.canvas_view.base_pixmap.isNull()
    assert manager.current_load_report["status"] == "ok"
    assert manager.current_load_report["items_loaded_count"] == 0


def test_save_auto_save_overwrites_previous_project_with_fresh_empty_project(
    workspace_tmp_path: Path,
):
    autosave_dir = workspace_tmp_path / "autosave"
    old_image = QImage(4, 4, QImage.Format.Format_RGB32)
    old_image.fill(QColor(100, 20, 20))
    controller = _DummyCanvasController({"1": _build_element()})
    controller.canvas_view.base_pixmap = old_image
    manager = DataManager(controller, auto_save_base_dir=str(autosave_dir))
    controller.data_manager = manager

    saved, autosave_path = manager.save_auto_save_now()
    assert saved is True
    old_payload = json.loads(Path(autosave_path).read_text(encoding="utf-8"))
    assert len(old_payload["gui_elements"]) == 1
    _, artifact_dir_path = ProjectArtifactStoragePreparer.artifact_storage_for_project(
        autosave_path
    )
    artifact_dir = Path(artifact_dir_path)
    old_artifact_marker = artifact_dir / "old-project-only" / "marker.txt"
    old_artifact_marker.parent.mkdir()
    old_artifact_marker.write_text("old", encoding="utf-8")

    stale_staging = Path(
        ProjectArtifactStoragePreparer.staging_artifact_storage_path(
            artifact_dir_path
        )
    )
    stale_staging.mkdir()
    (stale_staging / "old-staging.txt").write_text("old", encoding="utf-8")

    new_image = QImage(5, 3, QImage.Format.Format_RGB32)
    new_image.fill(QColor(20, 40, 60))
    manager.reset_for_new_project()
    controller.clear_all_data()
    controller.canvas_view.base_pixmap = new_image

    saved, autosave_path = manager.save_auto_save_now()
    assert saved is True
    new_payload = json.loads(Path(autosave_path).read_text(encoding="utf-8"))

    assert new_payload["gui_elements"] == []
    assert new_payload["image_features"] == []
    assert new_payload["feature_matches"] == []
    assert new_payload["edges"] == []
    assert len(new_payload["source_images"]) == 1
    assert new_payload["source_images"][0]["size_px"] == {"w": 5, "h": 3}
    assert not old_artifact_marker.exists()
    assert not stale_staging.exists()


def test_new_project_reset_invalidates_queued_old_autosave_snapshot(
    workspace_tmp_path: Path,
):
    autosave_dir = workspace_tmp_path / "autosave"
    old_image = QImage(4, 4, QImage.Format.Format_RGB32)
    old_image.fill(QColor(100, 20, 20))
    controller = _DummyCanvasController({"1": _build_element()})
    controller.canvas_view.base_pixmap = old_image
    manager = DataManager(controller, auto_save_base_dir=str(autosave_dir))
    controller.data_manager = manager

    old_generation = manager._autosave_generation
    manager.reset_for_new_project()
    controller.clear_all_data()

    autosave_path = manager.get_auto_save_filepath()
    skipped = manager.save_annotations_from_snapshot(
        object(),
        autosave_path,
        project_name="Autosave Session",
        expected_autosave_generation=old_generation,
    )

    assert skipped is True
    assert manager._autosave_generation == old_generation + 1
    assert not Path(autosave_path).exists()


def test_autosave_snapshot_freezes_temporal_markup_sidecar(
    workspace_tmp_path: Path,
):
    controller = _DummyCanvasController({"1": _build_element()})
    controller.tree_modules_for_project = lambda: []
    controller.feature_operation_history_for_project = lambda: []
    controller.project_canvas_object_state = lambda: {}
    controller.project_canvas_layer_state = lambda: {}
    manager = DataManager(controller)
    controller.data_manager = manager
    source_path = workspace_tmp_path / "snapshot_source.json"
    target_path = workspace_tmp_path / "snapshot_target.json"
    assert manager.save_annotations(str(source_path), project_name="Source")
    controller.current_project_file_path = str(source_path)
    original = {
        "json_role": "selector_temporal_markup",
        "schema_version": 2,
        "revision": 7,
        "tracks": [],
    }
    replacement = {**original, "revision": 8}
    temporal_markup_path(source_path).write_text(
        json.dumps(original),
        encoding="utf-8",
    )
    snapshot = manager.capture_auto_save_snapshot()
    temporal_markup_path(source_path).write_text(
        json.dumps(replacement),
        encoding="utf-8",
    )

    assert manager.save_annotations_from_snapshot(
        snapshot,
        str(target_path),
        project_name="Target",
    )
    assert json.loads(
        temporal_markup_path(target_path).read_text(encoding="utf-8")
    )["revision"] == 7


def test_build_capture_context_uses_metadata_of_matching_selected_frame():
    image = QImage(8, 6, QImage.Format.Format_RGB32)
    image.fill(QColor(20, 40, 60))
    pixmap = QPixmap.fromImage(image)
    frame_metadata = {
        "capture_provenance": "native_capture_frame",
        "capture_scope_mode": "selected_monitor",
        "capture_origin": {"x": -1920, "y": 88},
        "capture_target": {
            "kind": "monitor",
            "coordinate_space": "screen_physical_px",
            "rect": {"x": -1920, "y": 88, "w": 1920, "h": 1080},
            "monitor_device_name": r"\\.\DISPLAY2",
        },
    }
    capture_widget = SimpleNamespace(
        get_current_frame=lambda: pixmap,
        get_current_frame_metadata=lambda: frame_metadata,
        controller=SimpleNamespace(
            recording_controller=SimpleNamespace(_capture_region=None),
            model=SimpleNamespace(
                capture_settings=SimpleNamespace(
                    source_settings=SimpleNamespace(source_type="screen")
                )
            ),
        ),
    )
    controller = _DummyCanvasController()
    controller.main_window_logic.screen_capture_widget = capture_widget
    manager = DataManager(controller)

    context = manager.build_capture_context(base_image=image)

    assert context["capture_origin"] == {"x": -1920, "y": 88}
    assert context["capture_provenance"] == "native_capture_frame"
    assert context["capture_target"] == frame_metadata["capture_target"]


def test_build_capture_context_preserves_existing_target_for_same_source_image():
    controller = _DummyCanvasController()
    manager = DataManager(controller)
    expected_context = _install_region_capture_context(manager, controller)

    context = manager.build_capture_context(
        base_image=controller.canvas_view.base_pixmap,
    )

    assert context["capture_origin"] == expected_context["capture_origin"]
    assert context["capture_provenance"] == "test_capture_context"
    assert context["capture_target"] == expected_context["capture_target"]


def test_build_capture_context_does_not_attach_unmatched_ambient_window_metadata():
    controller = _DummyCanvasController()
    image = QImage(8, 6, QImage.Format.Format_RGB32)
    image.fill(QColor("red"))
    other = QPixmap(8, 6)
    other.fill(QColor("blue"))
    controller.main_window_logic.screenshot_service = SimpleNamespace(
        get_last_capture_pixmap=lambda: other,
        get_last_capture_context_hint=lambda: {
            "active_window_handle": "12345", "active_window_title": "Unrelated",
            "capture_target": {"kind": "window", "source_id": "unrelated-pixels"},
        },
    )
    manager = DataManager(controller)
    manager.current_capture_context = {
        "source_image_hash": "unrelated", "logical_window_rect": {"x": 100, "y": 200, "w": 8, "h": 6},
    }
    context = manager.build_capture_context(base_image=image)
    assert "capture_target" not in context and "active_window_handle" not in context
    assert context["logical_window_rect"] is None


def test_build_capture_context_keeps_frame_physical_dpr_on_another_display():
    from PySide6.QtCore import QRect
    controller = _DummyCanvasController()
    controller.canvas_view.screen = lambda: SimpleNamespace(
        geometry=lambda: QRect(0, 0, 800, 600), devicePixelRatio=lambda: 2.0, name=lambda: "UI monitor")
    image = QImage(8, 6, QImage.Format.Format_RGB32)
    image.fill(QColor("red"))
    frame_context = {"device_pixel_ratio": 1.0, "capture_origin": {"x": -500, "y": 40}}
    controller.main_window_logic.screen_capture_widget = SimpleNamespace(
        get_current_frame=lambda: QPixmap.fromImage(image), get_current_frame_metadata=lambda: frame_context)
    manager = DataManager(controller)
    context = manager.build_capture_context(base_image=image)
    assert context["device_pixel_ratio"] == 1.0 and context["display_scale_factor"] == 1.0
    assert context["capture_origin"] == {"x": -500, "y": 40}


def test_data_manager_rejects_non_canonical_json_role(workspace_tmp_path: Path):
    load_controller = _DummyCanvasController()
    load_manager = DataManager(load_controller)

    for role in ("automation_export", "for_ai_agent", "feature_output_preview"):
        export_path = workspace_tmp_path / f"{role}.json"
        export_path.write_text(
            json.dumps(
                {
                    "json_role": role,
                    "schema_version": "0.1.0",
                    "targets": [],
                },
                ensure_ascii=False,
                indent=2,
            ),
            encoding="utf-8",
        )

        assert not load_manager.load_annotations(str(export_path)).committed


def test_export_schema_files_validate_declared_roles():
    samples = [
        (
            "schemas/screph-automation-export-0.1.0.schema.json",
            {
                "$schema": (
                    "https://screph.local/schemas/"
                    "screph-automation-export-0.1.0.schema.json"
                ),
                "json_role": "automation_export",
                "schema_version": "0.1.0",
                "targets": [],
                "actions": [],
            },
        ),
        (
            "schemas/screph-llm-export-0.1.0.schema.json",
            {
                "$schema": (
                    "https://screph.local/schemas/"
                    "screph-llm-export-0.1.0.schema.json"
                ),
                "json_role": "llm_export",
                "schema_version": "0.1.0",
                "image_features": [],
                "source_images": [],
            },
        ),
        (
            "schemas/screph-for-ai-agent-0.1.0.schema.json",
            {
                "$schema": (
                    "https://screph.local/schemas/"
                    "screph-for-ai-agent-0.1.0.schema.json"
                ),
                "json_role": "for_ai_agent",
                "schema_version": "0.1.0",
                "source_project": {
                    "ref": "project.json",
                    "sha256": "abc",
                    "json_role": "canonical_project",
                    "schema_version": "0.1.0",
                },
                "project_documents": {
                    "canonical_project_ref": "project.json",
                },
                "elements": [],
                "relations": [],
            },
        ),
    ]

    for schema_path, sample in samples:
        schema = json.loads(Path(schema_path).read_text(encoding="utf-8"))
        Draft202012Validator(schema).validate(sample)


def test_data_manager_does_not_implicitly_write_for_ai_agent_export(
    workspace_tmp_path: Path,
):
    element = _build_element()
    element.description_human = "Press the submit button"
    controller = _DummyCanvasController({"1": element})
    controller.graph_manager.edge_objects["edge_1"] = Edge(
        source=EdgeEndpoint.element("1"),
        target=EdgeEndpoint.feature("feat_1"),
        id="edge_1",
        edge_type=EdgeType.ASSOCIATION,
        description="self-check flow",
        properties={"order": 1},
    )
    controller.features_map["feat_1"] = ImagePrimitiveFeature(
        id="feat_1",
        kind=FeatureKind.REGION,
        name="Submit crop",
        description_human="Visual locator",
        geometry=FeatureGeometry(
            type="rect",
            bbox={"x": 10, "y": 20, "w": 100, "h": 40},
            source_revision="test-source@presentation:1",
        ),
        owner_element_id="1",
    )
    manager = DataManager(controller)
    controller.data_manager = manager

    project_path = workspace_tmp_path / "agent_project.json"
    assert manager.save_annotations(str(project_path), project_name="Agent Project")

    canonical = json.loads(project_path.read_text(encoding="utf-8"))
    assert "path_links" not in canonical["gui_elements"][0]

    export_path = workspace_tmp_path / "agent_project.for_ai_agent.json"
    assert not export_path.exists()

    # The old projection remains an explicit export service only; it is no
    # longer a second, automatically synchronized handoff source.
    result = ResultExportService().build_from_project_file(str(project_path))
    Draft202012Validator(
        json.loads(
            Path("schemas/screph-for-ai-agent-0.1.0.schema.json").read_text(
                encoding="utf-8"
            )
        )
    ).validate(result)
    assert result["json_role"] == "for_ai_agent"
    assert result["source_project"]["ref"] == "agent_project.json"
    assert result["source_project"]["sha256"] == hashlib.sha256(
        project_path.read_bytes()
    ).hexdigest()
    assert result["project_documents"] == {
        "canonical_project_ref": "agent_project.json",
        "artifact_root": "agent_project_artifacts",
    }
    assert "gui_elements" not in result
    assert result["elements"][0]["description_human"] == "Press the submit button"
    assert "description" not in result["elements"][0]
    assert result["elements"][0]["image_feature_ids"] == ["feat_1"]
    assert "path_links" not in result["elements"][0]
    assert result["relations"] == [
        {
            "id": "edge_1",
            "source": {"kind": "element", "id": "1"},
            "target": {"kind": "feature", "id": "feat_1"},
                "relation_type": "association",
            "description": "self-check flow",
            "properties": {"order": 1},
        }
    ]
    assert result["image_features"][0]["id"] == "feat_1"
    canonical["gui_elements"][0]["description_human"] = "Edited after save"
    project_path.write_text(
        json.dumps(canonical, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    rebuilt = ResultExportService().build_from_project_file(str(project_path))
    assert rebuilt["elements"][0]["description_human"] == "Edited after save"
    assert "description" not in rebuilt["elements"][0]
    assert rebuilt["source_project"]["sha256"] == hashlib.sha256(
        project_path.read_bytes()
    ).hexdigest()


def test_result_export_includes_feature_issue_report(
    workspace_tmp_path: Path,
):
    project_path = workspace_tmp_path / "issue_project.json"
    payload = {
        "json_role": "canonical_project",
        "schema_version": "0.1.0",
        "project_info": {
            "project_id": "00000000-0000-4000-8000-000000000107",
            "name": "Issue Project",
        },
        "gui_elements": [],
        "image_features": [
            {
                "id": "feat_broken",
                "kind": "pattern",
                "authoring_selector_mode": "gui_automation",
                "owner_element_id": "missing_owner",
                "source": {
                    "source_image_id": "shot_missing",
                    "source_image_ref": "context/source_images/shot_missing/full_image.png",
                    "source_image_sha256": "missing-source-hash",
                },
                "asset_meta": {
                    "crop": {
                        "stale": True,
                        "stale_reason": "geometry_moved",
                    }
                },
            }
        ],
        "edges": [
            {
                "id": "edge_dangling",
                "source": {"kind": "feature", "id": "feat_broken"},
                "target": {"kind": "element", "id": "missing_target"},
                "edge_type": "association",
            }
        ],
        "feature_operation_history": [
            {
                "operation": "delete_feature",
                "subject_kind": "feature",
                "subject_id": "feat_deleted",
                "ok": True,
                "status": "ok",
                "removed_relation_ids": ["edge_deleted"],
                "removed_match_ids": [],
                "error": "",
                "recorded_at": "2026-07-02T12:00:00+00:00",
                "internal_debug": "must_not_export",
            }
        ],
    }
    project_path.write_text(json.dumps(payload), encoding="utf-8")

    result = ResultExportService().build_from_read_result(
        ProjectPackageReadResult(
            ok=True,
            payload=payload,
            project_dir=str(workspace_tmp_path),
        ),
        project_json_path=str(project_path),
    )

    issue_codes = {item["code"] for item in result["feature_issues"]}
    assert "feature_owner_missing" in issue_codes
    assert "feature_pattern_geometry_missing" in issue_codes
    assert "feature_relation_endpoint_missing" in issue_codes
    assert "feature_source_snapshot_missing" in issue_codes
    assert result["feature_issue_summary"]["status"] == "error"
    assert result["feature_issue_summary"]["feature_count"] == 1
    assert "feature_mode_catalog_refs" not in result
    assert result["feature_operation_history"] == [
        {
            "operation": "delete_feature",
            "subject_kind": "feature",
            "subject_id": "feat_deleted",
            "ok": True,
            "status": "ok",
            "removed_relation_ids": ["edge_deleted"],
            "removed_match_ids": [],
            "error": "",
            "recorded_at": "2026-07-02T12:00:00+00:00",
        }
    ]

    Draft202012Validator(
        json.loads(
            Path("schemas/screph-for-ai-agent-0.1.0.schema.json").read_text(
                encoding="utf-8"
            )
        )
    ).validate(result)


def test_result_export_includes_cv_run_human_note_from_manifest(
    workspace_tmp_path: Path,
):
    artifact_root = workspace_tmp_path / "cv_project_artifacts"
    manifest_dir = artifact_root / "manifests"
    manifest_dir.mkdir(parents=True)
    manifest_path = manifest_dir / "result_manifest.json"
    manifest_path.write_text(
        json.dumps(
            {
                "json_role": "cv_result_manifest",
                "schema_version_semver": "0.1.0",
                "schema_version": 3,
                "selections": [],
                "cv_runs": [
                    {
                        "run_id": "run_1",
                        "selection_id": "selection_1",
                        "run_kind": "segmentation",
                        "method_key": "edges",
                        "human_note": "Use this CV run as the mask evidence.",
                    }
                ],
            },
            ensure_ascii=False,
            indent=2,
        ),
        encoding="utf-8",
    )
    project_path = workspace_tmp_path / "cv_project.json"
    project_path.write_text(
        json.dumps(
            {
                "$schema": "https://screph.local/schemas/screph-project-0.3.0.schema.json",
                "json_role": "canonical_project",
                "schema_version": "0.3.0",
                "project_info": {
                    "project_id": "00000000-0000-4000-8000-000000000101",
                    "name": "CV Project",
                    "version": "2.0.0",
                    "annotation_timestamp": "2026-05-01T00:00:00",
                },
                "artifact_root": "cv_project_artifacts",
                "coordinate_contract": {
                    "space": "screenshot_raw_px",
                    "units": "px",
                    "origin": "top_left",
                },
                "canvas_object_state": _empty_canvas_object_state(),
                "canvas_layer_state": _default_canvas_layer_state(),
                "cv_result_manifest_path": (
                    "cv_project_artifacts/manifests/result_manifest.json"
                ),
                "gui_elements": [],
                "edges": [],
            },
            ensure_ascii=False,
            indent=2,
        ),
        encoding="utf-8",
    )

    result = ResultExportService().build_from_project_file(str(project_path))

    assert result["cv"]["manifest_path"] == (
        "cv_project_artifacts/manifests/result_manifest.json"
    )
    assert result["cv"]["runs"][0]["human_note"] == (
        "Use this CV run as the mask evidence."
    )
    assert result["source_project"]["sha256"] == hashlib.sha256(
        project_path.read_bytes()
    ).hexdigest()


def test_result_export_derives_cv_image_series_output_assets_from_manifest(
    workspace_tmp_path: Path,
):
    artifact_root = workspace_tmp_path / "cv_assets_project_artifacts"
    manifest_dir = artifact_root / "manifests"
    manifest_dir.mkdir(parents=True)
    manifest_path = manifest_dir / "result_manifest.json"
    manifest_path.write_text(
        json.dumps(
            {
                "json_role": "cv_result_manifest",
                "schema_version_semver": "0.1.0",
                "schema_version": 3,
                "selections": [],
                "cv_runs": [
                    {
                        "run_id": "run_1",
                        "selection_id": "selection_1",
                        "run_kind": "segmentation",
                        "outputs": {
                            "assets": [
                                {
                                    "kind": "cutout",
                                    "role": "cutout",
                                    "ref": "cv/run_1/outputs/cutout.png",
                                    "artifact_ref": (
                                        "cv/run_1/outputs/cutout.png"
                                    ),
                                    "path": (
                                        "cv_assets_project_artifacts/"
                                        "cv/run_1/outputs/cutout.png"
                                    ),
                                    "mime": "image/png",
                                },
                                {
                                    "kind": "mask",
                                    "role": "standard_output",
                                    "ref": "cv/run_1/outputs/mask.png",
                                    "artifact_ref": "cv/run_1/outputs/mask.png",
                                },
                            ],
                            "primary_output_kind": "cutout",
                        },
                    }
                ],
            },
            ensure_ascii=False,
            indent=2,
        ),
        encoding="utf-8",
    )
    project_path = workspace_tmp_path / "cv_assets_project.json"
    project_path.write_text(
        json.dumps(
            {
                "$schema": "https://screph.local/schemas/screph-project-0.3.0.schema.json",
                "json_role": "canonical_project",
                "schema_version": "0.3.0",
                "project_info": {
                    "project_id": "00000000-0000-4000-8000-000000000102",
                    "name": "CV Assets Project",
                    "version": "0.1.0",
                    "annotation_timestamp": "2026-05-01T00:00:00",
                },
                "artifact_root": "cv_assets_project_artifacts",
                "coordinate_contract": {
                    "space": "screenshot_raw_px",
                    "units": "px",
                    "origin": "top_left",
                },
                "canvas_object_state": _empty_canvas_object_state(),
                "canvas_layer_state": _default_canvas_layer_state(),
                "cv_result_manifest_path": (
                    "cv_assets_project_artifacts/manifests/result_manifest.json"
                ),
                "gui_elements": [
                    {
                        "id": "1",
                        "name": "Element",
                        "bounding_box": {
                            "x1": 0,
                            "y1": 0,
                            "width": 10,
                            "height": 10,
                        },
                        "geometry": _rect_geometry_payload(0, 0, 10, 10),
                        "image_series": [
                            {
                                "annotation": "preferred cutout",
                                "cv_run_id": "run_1",
                                "output_kind": "cutout",
                            }
                        ],
                    }
                ],
                "regions": {
                    "region:cv": {
                        "kind": "cv_result",
                        "image_path": (
                            "cv_assets_project_artifacts/"
                            "cv/run_1/outputs/cutout.png"
                        ),
                        "cv_run_id": "run_1",
                        "output_kind": "cutout",
                    }
                },
                "edges": [],
            },
            ensure_ascii=False,
            indent=2,
        ),
        encoding="utf-8",
    )

    result = ResultExportService().build_from_project_file(str(project_path))

    series_entry = result["elements"][0]["image_series"][0]
    assert series_entry["cv_run_id"] == "run_1"
    assert series_entry["output_kind"] == "cutout"
    assert "assets" not in series_entry
    assert series_entry["output_asset_refs"] == ["cv/run_1/outputs/cutout.png"]
    assert len(series_entry["output_assets"]) == 1
    assert series_entry["output_assets"][0]["kind"] == "cutout"
    assert series_entry["output_assets"][0]["artifact_ref"] == (
        "cv/run_1/outputs/cutout.png"
    )
    assert result["assets"][0]["artifact_ref"] == "cv/run_1/outputs/cutout.png"
    assert "regions[region:cv]" not in {
        str(asset.get("owner") or "")
        for asset in result.get("assets", [])
    }


def test_data_manager_promotes_cv_metadata_human_note_to_manifest(
    workspace_tmp_path: Path,
):
    image = QImage(4, 4, QImage.Format.Format_RGB32)
    image.fill(QColor(30, 50, 70))
    output_path = workspace_tmp_path / "cv_output.png"
    assert image.save(str(output_path))

    element = _build_element()
    element.image_series.append(
        ImageAnnotationEntry(
            image_path=str(output_path),
            annotation="mask run",
            cv_run_id="run_1",
            output_kind="cutout",
            cv_metadata={
                "run_id": "run_1",
                "selection_id": "sel_1",
                "series_kind": "cv_mask",
                "mode": "TestCV",
                "method_key": "TestCV",
                "runtime": "test_runtime",
                "human_note": "Use this saved run as evidence.",
                "primary_output_kind": "cutout",
                "primary_output_path": str(output_path),
                "assets": [
                    {
                        "kind": "cutout",
                        "role": "standard_output",
                        "artifact_ref": "cv/run_1/outputs/cutout.png",
                        "path": str(output_path),
                    }
                ],
            },
        )
    )
    controller = _DummyCanvasController({"1": element})
    manager = DataManager(controller)
    controller.data_manager = manager

    project_path = workspace_tmp_path / "cv_note_project.json"
    assert manager.save_annotations(str(project_path), project_name="CV Note")

    data = json.loads(project_path.read_text(encoding="utf-8"))
    manifest_path = project_path.parent / data["cv_result_manifest_path"]
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))

    assert manifest["cv_runs"][0]["human_note"] == "Use this saved run as evidence."


def test_data_manager_persists_feature_matches_in_project_json(workspace_tmp_path: Path):
    controller = _DummyCanvasController()
    base_image = QImage(4, 4, QImage.Format.Format_RGB32)
    base_image.fill(QColor(10, 20, 30))
    controller.canvas_view.base_pixmap = base_image
    controller.feature_matches_map["match_1"] = FeatureMatch(
        id="match_1",
        feature_id="feat_1",
        kind="pattern_match",
        bbox={"x": 10, "y": 20, "w": 30, "h": 40},
        score=1.0,
        target_point=FeaturePoint(25, 40),
        source="manual_selection",
    )
    manager = DataManager(controller)
    controller.data_manager = manager

    project_path = workspace_tmp_path / "feature_match_project.json"
    assert manager.save_annotations(str(project_path), project_name="Feature Match")

    data = json.loads(project_path.read_text(encoding="utf-8"))
    assert data["feature_match_schema_version"] == 1
    assert len(data["feature_matches"]) == 1
    match_payload = data["feature_matches"][0]
    assert match_payload["id"] == "match_1"
    assert match_payload["feature_id"] == "feat_1"
    assert match_payload["kind"] == "pattern_match"
    assert match_payload["bbox"] == {"x": 10, "y": 20, "w": 30, "h": 40}
    assert match_payload["score"] == 1.0
    assert match_payload["source"] == "manual_selection"
    assert match_payload["created_at"] == controller.feature_matches_map[
        "match_1"
    ].created_at
    assert match_payload["updated_at"] == controller.feature_matches_map[
        "match_1"
    ].updated_at
    assert match_payload["target_point"] == {
        "x": 25,
        "y": 40,
        "space": "screenshot_raw_px",
        "units": "px",
        "origin": "top_left",
    }
    assert match_payload["coordinate_contract"]["space"] == "screenshot_raw_px"
    assert match_payload["coordinate_contract"]["units"] == "px"
    assert match_payload["coordinate_contract"]["origin"] == "top_left"
    assert match_payload["coordinate_contract"]["raw_size_px"] == {"w": 4, "h": 4}
    assert match_payload["coordinate_contract"]["source_image_sha256"] == data[
        "coordinate_contract"
    ]["source_image_sha256"]
    assert match_payload["source_image"]["source_image_id"] == data["source_images"][0][
        "id"
    ]
    assert match_payload["source_image"]["source_image_ref"] == data["source_images"][0][
        "path"
    ]
    assert match_payload["source_image"]["source_image_sha256"] == data[
        "source_images"
    ][0]["sha256"]

    load_controller = _DummyCanvasController()
    load_manager = DataManager(load_controller)
    load_controller.data_manager = load_manager
    load_result = load_manager.load_annotations(str(project_path))
    data_loaded = load_result.elements_loaded
    edges_loaded = load_result.edges_loaded

    assert data_loaded
    assert not edges_loaded
    restored = load_controller.feature_matches_map["match_1"]
    assert restored.feature_id == "feat_1"
    assert restored.coordinate_contract["raw_size_px"] == {"w": 4, "h": 4}
    assert restored.source_image["source_image_ref"] == data["source_images"][0]["path"]
    assert restored.target_point is not None
    assert restored.target_point.as_tuple() == (25, 40)


def test_data_manager_loads_explicit_and_hierarchy_edges(workspace_tmp_path: Path):
    project_path = workspace_tmp_path / "edges_project.json"
    project_path.write_text(
        json.dumps(
            {
                "$schema": "https://screph.local/schemas/screph-project-0.3.0.schema.json",
                "json_role": "canonical_project",
                "schema_version": "0.3.0",
                "project_info": {
                    "project_id": "00000000-0000-4000-8000-000000000103",
                    "name": "Edges",
                    "version": "2.0.0",
                    "annotation_timestamp": "2026-04-27T00:00:00",
                },
                "artifact_root": "edges_project_artifacts",
                "coordinate_contract": {
                    "space": "screenshot_raw_px",
                    "units": "px",
                    "origin": "top_left",
                },
                "canvas_object_state": _empty_canvas_object_state(),
                "canvas_layer_state": _default_canvas_layer_state(),
                "gui_elements": [
                    {
                        "id": "1",
                        "uuid_val": "uuid_parent",
                        "name": "Parent",
                        "bounding_box": {
                            "x1": 0,
                            "y1": 0,
                            "width": 10,
                            "height": 10,
                        },
                        "geometry": _rect_geometry_payload(0, 0, 10, 10),
                        "children_ids": ["2"],
                        "image_series": [],
                    },
                    {
                        "id": "2",
                        "uuid_val": "uuid_child",
                        "name": "Child",
                        "bounding_box": {
                            "x1": 20,
                            "y1": 0,
                            "width": 10,
                            "height": 10,
                        },
                        "geometry": _rect_geometry_payload(20, 0, 10, 10),
                        "image_series": [],
                    },
                ],
                "edges": [
                    {
                        "id": "edge_explicit",
                        "edge_type": "hierarchy",
                        "source": {"kind": "element", "id": "1"},
                        "target": {"kind": "element", "id": "2"},
                    }
                ],
                "metadata": {},
            },
            ensure_ascii=False,
            indent=2,
        ),
        encoding="utf-8",
    )

    controller = _DummyCanvasController()
    manager = DataManager(controller)
    controller.data_manager = manager

    load_result = manager.load_annotations(str(project_path))
    elements_loaded = load_result.elements_loaded
    edges_loaded = load_result.edges_loaded

    assert elements_loaded is True
    assert edges_loaded is True
    assert len(controller.graph_manager.elements) == 2
    assert len(controller.graph_manager.edge_objects) == 1
    explicit_edge = controller.graph_manager.edge_objects["edge_explicit"]
    assert explicit_edge.id == "edge_explicit"
    assert explicit_edge.source == EdgeEndpoint.element("1")
    assert explicit_edge.target == EdgeEndpoint.element("2")
    warning_messages = {
        warning["message"] for warning in manager.get_current_load_report()["warnings"]
    }
    assert "hierarchy_edge_duplicate_pair_skipped" not in warning_messages
    assert manager.get_current_load_report()["status"] == "ok"


def test_project_package_reader_rejects_schema_invalid_canonical_project(
    workspace_tmp_path: Path,
):
    project_path = workspace_tmp_path / "invalid_schema_project.json"
    project_path.write_text(
        json.dumps(
            {
                "$schema": "https://screph.local/schemas/screph-project-0.3.0.schema.json",
                "json_role": "canonical_project",
                "schema_version": "0.3.0",
                "canvas_object_state": _empty_canvas_object_state(),
                "metadata": {},
            },
            ensure_ascii=False,
            indent=2,
        ),
        encoding="utf-8",
    )

    read_result = ProjectPackageReader().read(str(project_path))

    assert read_result.ok is False
    assert read_result.error == "project_schema_validation_error"


def test_invalid_project_uuid_is_rejected_before_data_manager_mutation(
    workspace_tmp_path: Path,
):
    source_controller = _DummyCanvasController({"1": _build_element()})
    source_manager = DataManager(source_controller)
    source_controller.data_manager = source_manager
    project_path = workspace_tmp_path / "invalid_uuid_project.json"
    assert source_manager.save_annotations(
        str(project_path),
        project_name="Invalid UUID",
    )
    payload = json.loads(project_path.read_text(encoding="utf-8"))
    payload["project_info"]["project_id"] = "not-a-uuid"
    project_path.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )

    target_controller = _DummyCanvasController({"sentinel": _build_element()})
    target_manager = DataManager(target_controller)
    target_controller.data_manager = target_manager
    sentinel_project_id = "00000000-0000-4000-8000-000000000299"
    target_manager.current_project_id = sentinel_project_id
    clear_called = False
    original_clear = target_manager.clear_internal_data

    def tracked_clear():
        nonlocal clear_called
        clear_called = True
        return original_clear()

    target_manager.clear_internal_data = tracked_clear

    assert not target_manager.load_annotations(str(project_path)).committed
    assert clear_called is False
    assert target_manager.current_project_id == sentinel_project_id


def test_project_package_reader_rejects_feature_schema_invalid_project(
    workspace_tmp_path: Path,
):
    project_path = workspace_tmp_path / "invalid_feature_schema_project.json"
    project_path.write_text(
        json.dumps(
            {
                "$schema": "https://screph.local/schemas/screph-project-0.3.0.schema.json",
                "json_role": "canonical_project",
                "schema_version": "0.3.0",
                "project_info": {
                    "project_id": "00000000-0000-4000-8000-000000000104",
                    "name": "Invalid Feature Schema",
                    "version": "2.0.0",
                    "annotation_timestamp": "2026-04-27T00:00:00",
                },
                "artifact_root": "invalid_feature_schema_project_artifacts",
                "coordinate_contract": {
                    "space": "screenshot_raw_px",
                    "units": "px",
                    "origin": "top_left",
                },
                "canvas_object_state": _empty_canvas_object_state(),
                "canvas_layer_state": _default_canvas_layer_state(),
                "image_features": [
                    {
                        "id": "feat_broken_pixel",
                        "display_id": "1",
                        "kind": "pixel",
                    }
                ],
                "metadata": {},
            },
            ensure_ascii=False,
            indent=2,
        ),
        encoding="utf-8",
    )

    read_result = ProjectPackageReader().read(str(project_path))

    assert read_result.ok is False
    assert read_result.error == "feature_schema_validation_error"


def test_data_manager_rejects_invalid_current_project_before_partial_load(
    workspace_tmp_path: Path,
):
    project_path = workspace_tmp_path / "load_report_project.json"
    project_path.write_text(
        json.dumps(
            {
                "$schema": "https://screph.local/schemas/screph-project-0.3.0.schema.json",
                "json_role": "canonical_project",
                "schema_version": "0.3.0",
                "project_info": {
                    "project_id": "00000000-0000-4000-8000-000000000105",
                    "name": "Load Report",
                    "version": "2.0.0",
                    "annotation_timestamp": "2026-04-27T00:00:00",
                },
                "artifact_root": "load_report_project_artifacts",
                "coordinate_contract": {
                    "space": "screenshot_raw_px",
                    "units": "px",
                    "origin": "top_left",
                },
                "canvas_object_state": _empty_canvas_object_state(),
                "canvas_layer_state": _default_canvas_layer_state(),
                "gui_elements": [
                    {
                        "id": "bad_box",
                        "uuid_val": "uuid_bad_box",
                        "name": "Bad box",
                        "bounding_box": {"x": 0, "y": 0, "width": 10},
                    },
                    {
                        "id": "parent",
                        "uuid_val": "uuid_parent",
                        "name": "Parent",
                        "bounding_box": {
                            "x": 10,
                            "y": 20,
                            "width": 30,
                            "height": 40,
                        },
                        "children_ids": ["missing_child"],
                        "image_series": [
                            "not an object",
                            {
                                "image_path": "missing/image.png",
                                "annotation": "regular view",
                            },
                        ],
                    },
                ],
                "edges": [
                    {
                        "id": "edge_missing",
                        "edge_type": "generic_relationship",
                        "source": {"kind": "element", "id": "parent"},
                        "target": {"kind": "element", "id": "missing"},
                    }
                ],
                "metadata": {
                    "save_diagnostics_summary": {
                        "status": "partial",
                        "issue_count": 2,
                        "reports_count": 4,
                    }
                },
            },
            ensure_ascii=False,
            indent=2,
        ),
        encoding="utf-8",
    )

    controller = _DummyCanvasController()
    manager = DataManager(controller)
    controller.data_manager = manager

    load_result = manager.load_annotations(str(project_path))
    elements_loaded = load_result.elements_loaded
    edges_loaded = load_result.edges_loaded
    load_report = manager.get_current_load_report()
    warning_messages = {
        warning["message"] for warning in load_report["warnings"]
    }
    error_messages = {error["message"] for error in load_report["errors"]}

    assert elements_loaded is False
    assert edges_loaded is False
    assert load_report["status"] == "failed"
    assert warning_messages == set()
    assert error_messages == {"project_package_read_failed"}
    assert controller.graph_manager.elements == {}
    assert controller.graph_manager.edge_objects == {}


def test_data_manager_records_feature_validation_report_after_load(
    workspace_tmp_path: Path,
):
    project_path = workspace_tmp_path / "feature_load_report_project.json"
    project_path.write_text(
        json.dumps(
            {
                "$schema": "https://screph.local/schemas/screph-project-0.3.0.schema.json",
                "json_role": "canonical_project",
                "schema_version": "0.3.0",
                "project_info": {
                    "project_id": "00000000-0000-4000-8000-000000000106",
                    "name": "Feature Load Report",
                    "version": "2.0.0",
                    "annotation_timestamp": "2026-04-27T00:00:00",
                },
                "artifact_root": "feature_load_report_project_artifacts",
                "coordinate_contract": {
                    "space": "screenshot_raw_px",
                    "units": "px",
                    "origin": "top_left",
                },
                "canvas_object_state": _empty_canvas_object_state(),
                "canvas_layer_state": _default_canvas_layer_state(),
                "gui_elements": [],
                "image_features": [
                    {
                        "id": "feat_broken_region",
                        "display_id": "1",
                        "kind": "region",
                        "description_human": "Broken region feature",
                        "geometry": _rect_geometry_payload(0, 0, 0, 0),
                    }
                ],
                "edges": [],
                "metadata": {},
            },
            ensure_ascii=False,
            indent=2,
        ),
        encoding="utf-8",
    )

    controller = _DummyCanvasController()
    manager = DataManager(controller)
    controller.data_manager = manager

    load_result = manager.load_annotations(str(project_path))
    elements_loaded = load_result.elements_loaded
    edges_loaded = load_result.edges_loaded
    load_report = manager.get_current_load_report()

    assert not load_result.committed
    assert elements_loaded is False
    assert not controller.features_map
    assert edges_loaded is False
    assert load_report["status"] == "partial"
    assert load_report["reports"]["feature_validation_report"]["status"] == "error"
    assert load_report["reports"]["feature_validation_report"]["issue_count"] == 1
    assert {
        error["code"]
        for error in load_report["errors"]
        if error["message"] == "feature_validation_issue"
    } == {"feature_geometry_bbox_invalid"}


def test_data_manager_writes_feature_crop_mask_and_preview_assets(
    workspace_tmp_path: Path,
):
    from screen_selector.selector.domain.image_source import CanvasImageSource
    from screen_selector.selector.persistence.source_material_identity import image_identity

    image = QImage(4, 4, QImage.Format.Format_RGB32)
    image.fill(QColor(20, 40, 60))
    controller = _SourceCanvasController()
    controller.canvas_view.base_pixmap = image
    digest = image_identity(image)
    frame_context = {
        "source_image_hash": digest, "raw_size_px": {"w": 4, "h": 4},
        "capture_provenance": "selector_screenshot", "capture_scope_mode": "selected_window",
        "capture_origin": {"x": 10, "y": 20}, "device_pixel_ratio": 1.0,
        "capture_target": {
            "kind": "window", "coordinate_space": "screen_physical_px",
            "rect": {"x": 10, "y": 20, "w": 4, "h": 4},
            "window_hint": {"provider": "x11", "title": "Target App", "class_name": "Target"},
            "provider": "x11", "source_id": "window:x11:opaque-history-only",
            "geometry_revision": 1, "sequence": 1, "captured_at_ns": 123456,
        },
    }
    controller.image_source = CanvasImageSource.from_qimage(
        image, context=CanvasImageContext.from_capture_context(frame_context),
    )
    controller.features_map["feat_poly"] = ImagePrimitiveFeature(
        id="feat_poly",
        display_id="1",
        kind=FeatureKind.REGION,
        name="Polygon evidence",
        description_human="Polygon evidence feature",
        geometry=FeatureGeometry(
            type="polygon",
            bbox={"x": 0, "y": 0, "w": 4, "h": 4},
            points=[(0.0, 0.0), (3.0, 0.0), (3.0, 3.0), (0.0, 0.0)],
            source_revision=digest,
        ),
    )
    manager = DataManager(controller)
    controller.data_manager = manager

    project_path = workspace_tmp_path / "feature_assets_project.json"
    assert manager.save_annotations(str(project_path), project_name="Feature Assets")

    data = json.loads(project_path.read_text(encoding="utf-8"))
    feature_payload = data["image_features"][0]
    canonical_project_schema_validator("0.3.0").validate(data)
    feature_schema_validator("0.2.0").validate(feature_payload)
    capture_context = data["capture_context"]
    source_images = data["source_images"]
    assert len(source_images) == 1
    assert source_images[0]["is_primary"] is True
    assert source_images[0]["role"] == "base_screenshot"
    assert source_images[0]["size_px"] == {"w": 4, "h": 4}
    assert source_images[0]["used_by"]["image_feature_ids"] == ["feat_poly"]
    assert source_images[0]["path"] == data["context"]["base_screenshot_path"]
    assert "source_images" not in data["context"]
    assert "source_images" not in capture_context
    assert capture_context["primary_source_image_id"] == source_images[0]["id"]
    assert data["source_images"] == source_images
    assert "source_images" not in data["metadata"]
    assert "source_images_write_report" not in capture_context
    assert data["metadata"]["source_images_write_report"]["status"] == "ok"
    assert data["metadata"]["domain_write_report"]["status"] == "ok"
    assert data["metadata"]["feature_validation_report"]["status"] == "ok"
    assert data["metadata"]["feature_validation_report"]["issue_count"] == 0
    assert data["metadata"]["save_diagnostics_summary"]["status"] == "ok"
    assert data["metadata"]["save_diagnostics_summary"]["issue_count"] == 0
    assert {
        artifact["role"]
        for artifact in data["metadata"]["domain_write_report"]["artifacts_written"]
    } >= {"source_crop", "mask", "preview"}
    assert data["metadata"]["artifact_validation_report"]["status"] == "ok"
    assert data["metadata"]["artifact_validation_report"]["missing_artifacts_count"] == 0
    assert data["metadata"]["artifact_validation_report"]["hash_mismatches_count"] == 0
    assert "post_publish_artifact_validation_report" not in data["metadata"]
    assert data["coordinate_contract"]["source_image_sha256"] == capture_context[
        "source_image_hash"
    ]
    assert data["coordinate_contract"]["raw_size_px"] == {"w": 4, "h": 4}
    assert feature_payload["geometry"]["space"] == "screenshot_raw_px"
    assert feature_payload["geometry"]["units"] == "px"
    assert feature_payload["geometry"]["origin"] == "top_left"
    assert "asset_ref" not in feature_payload
    assert "mask_ref" not in feature_payload
    assert "preview_ref" not in feature_payload
    assert "asset_meta" not in feature_payload
    feature_assets = {asset["role"]: asset for asset in feature_payload["assets"]}
    assert feature_assets["source_crop"]["ref"].endswith("source_crop.png")
    assert feature_assets["mask"]["ref"].endswith("mask.png")
    assert feature_assets["preview"]["ref"].endswith("preview.png")
    assert feature_assets["source_crop"]["stale"] is False
    assert feature_assets["source_crop"]["size_px"] == {"w": 3, "h": 3}
    assert feature_assets["source_crop"]["source"]["bbox_at_capture"] == {
        "x": 0,
        "y": 0,
        "w": 3,
        "h": 3,
    }
    assert feature_assets["source_crop"]["source"][
        "created_from_screenshot_sha256"
    ] == capture_context["source_image_hash"]
    assert feature_assets["source_crop"]["created_from_screenshot_sha256"] == (
        capture_context["source_image_hash"]
    )
    assert feature_payload["source"]["source_image_sha256"] == capture_context[
        "source_image_hash"
    ]
    assert "summary_ref" not in feature_payload
    assert capture_context["raw_size_px"] == {"w": 4, "h": 4}
    assert capture_context["coordinate_origin"] == "top_left"
    assert capture_context["source_screenshot_id"].startswith("shot_")
    assert len(capture_context["source_image_hash"]) == 64
    assert capture_context["capture_target"] == frame_context["capture_target"]
    assert capture_context["capture_origin"] == frame_context["capture_origin"]
    assert capture_context["device_pixel_ratio"] == 1.0
    assert "active_window_handle" not in capture_context
    assert "active_window_title" not in capture_context

    for asset in list(feature_payload.get("assets") or []):
        assert (project_path.parent / asset["path"]).exists()
    assert (project_path.parent / source_images[0]["path"]).exists()
    assert not (project_path.parent / f"{data['artifact_root']}.__staging").exists()


def test_artifact_validation_reports_source_image_hash_mismatch(
    workspace_tmp_path: Path,
):
    image = QImage(4, 4, QImage.Format.Format_RGB32)
    image.fill(QColor(20, 40, 60))
    controller = _DummyCanvasController()
    controller.canvas_view.base_pixmap = image
    controller.features_map["feat_poly"] = ImagePrimitiveFeature(
        id="feat_poly",
        kind=FeatureKind.REGION,
        name="Polygon evidence",
        geometry=FeatureGeometry(
            type="rect",
            bbox={"x": 0, "y": 0, "w": 4, "h": 4},
            source_revision="test-source@presentation:1",
        ),
    )
    manager = DataManager(controller)
    controller.data_manager = manager

    project_path = workspace_tmp_path / "hash_mismatch_project.json"
    assert manager.save_annotations(str(project_path), project_name="Hash Mismatch")

    data = json.loads(project_path.read_text(encoding="utf-8"))
    source_image_path = project_path.parent / data["source_images"][0]["path"]
    source_image_path.write_bytes(b"not the saved screenshot")

    report = ArtifactIndexValidator(
        project_dir=str(project_path.parent),
        artifact_dir_name=data["artifact_root"],
        artifact_store=ArtifactStore(project_path.parent / data["artifact_root"]),
    ).validate_project_payload(data)

    assert report["status"] == "partial"
    assert report["missing_artifacts_count"] == 0
    assert report["hash_mismatches_count"] == 1
    assert report["hash_mismatches"][0]["owner"] == "source_images[0]"


def test_artifact_validation_reports_artifact_read_errors(
    workspace_tmp_path: Path,
):
    image = QImage(4, 4, QImage.Format.Format_RGB32)
    image.fill(QColor(20, 40, 60))
    controller = _DummyCanvasController()
    controller.canvas_view.base_pixmap = image
    manager = DataManager(controller)
    controller.data_manager = manager

    project_path = workspace_tmp_path / "read_error_project.json"
    assert manager.save_annotations(str(project_path), project_name="Read Error")

    data = json.loads(project_path.read_text(encoding="utf-8"))

    class _BrokenReadStore(ArtifactStore):
        def current_digest(self, artifact_ref: str) -> str | None:
            raise OSError(f"blocked: {artifact_ref}")

    report = ArtifactIndexValidator(
        project_dir=str(project_path.parent),
        artifact_dir_name=data["artifact_root"],
        artifact_store=_BrokenReadStore(project_path.parent / data["artifact_root"]),
    ).validate_project_payload(data)

    assert report["status"] == "partial"
    assert report["missing_artifacts_count"] == 0
    assert report["hash_mismatches_count"] == 0
    assert report["read_errors_count"] == 1
    assert report["read_errors"][0]["owner"] == "source_images[0]"


def test_artifact_validation_does_not_trust_cached_presence_after_deletion(workspace_tmp_path):
    image = QImage(4, 4, QImage.Format.Format_RGB32)
    image.fill(QColor(20, 40, 60))
    controller = _DummyCanvasController()
    controller.canvas_view.base_pixmap = image
    manager = DataManager(controller)
    controller.data_manager = manager
    project_path = workspace_tmp_path / "deleted_artifact.json"
    assert manager.save_annotations(str(project_path))
    data = json.loads(project_path.read_text(encoding="utf-8"))

    class DeletedAfterDigestStore(ArtifactStore):
        def current_digest(self, artifact_ref):
            digest = super().current_digest(artifact_ref)
            if digest is not None:
                self.resolve_ref(artifact_ref).unlink()
            return digest

    report = ArtifactIndexValidator(
        project_dir=str(project_path.parent), artifact_dir_name=data["artifact_root"],
        artifact_store=DeletedAfterDigestStore(project_path.parent / data["artifact_root"]),
    ).validate_project_payload(data)
    assert report["missing_artifacts_count"] > 0


def test_artifact_validation_reports_artifact_existence_read_errors(
    workspace_tmp_path: Path,
):
    image = QImage(4, 4, QImage.Format.Format_RGB32)
    image.fill(QColor(20, 40, 60))
    controller = _DummyCanvasController()
    controller.canvas_view.base_pixmap = image
    manager = DataManager(controller)
    controller.data_manager = manager

    project_path = workspace_tmp_path / "exists_error_project.json"
    assert manager.save_annotations(str(project_path), project_name="Exists Error")

    data = json.loads(project_path.read_text(encoding="utf-8"))
    # References without a digest still require a guarded existence check.
    # Digest-bearing references prove existence during the streaming read.
    data["source_images"][0].pop("sha256", None)
    data["source_images"][0].pop("content_hash", None)

    class _BrokenExistsStore(ArtifactStore):
        def has_artifact(self, artifact_ref: str) -> bool:
            raise OSError(f"cannot stat: {artifact_ref}")

    report = ArtifactIndexValidator(
        project_dir=str(project_path.parent),
        artifact_dir_name=data["artifact_root"],
        artifact_store=_BrokenExistsStore(project_path.parent / data["artifact_root"]),
    ).validate_project_payload(data)

    assert report["status"] == "partial"
    assert report["missing_artifacts_count"] == 0
    assert report["read_errors_count"] == 1
    assert report["read_errors"][0]["owner"] == "source_images[0]"


def test_artifact_validation_reports_missing_region_image_path(
    workspace_tmp_path: Path,
):
    report = ArtifactIndexValidator(
        project_dir=str(workspace_tmp_path),
        artifact_dir_name="region_project_artifacts",
        artifact_store=ArtifactStore(workspace_tmp_path / "region_project_artifacts"),
    ).validate_project_payload(
        {
            "regions": {
                "region:missing": {
                    "kind": "element_view",
                    "image_path": (
                        "region_project_artifacts/regions/missing/source.png"
                    ),
                }
            }
        }
    )

    assert report["status"] == "partial"
    assert report["missing_artifacts_count"] == 1
    assert report["missing_artifacts"][0]["owner"] == (
        "regions[region:missing].image_path"
    )


def test_artifact_validation_reports_image_series_manifest_link_mismatches(
    workspace_tmp_path: Path,
):
    artifact_root_name = "cv_link_project_artifacts"
    artifact_root = workspace_tmp_path / artifact_root_name
    (artifact_root / "manifests").mkdir(parents=True)
    (artifact_root / "cv" / "run_1").mkdir(parents=True)
    (artifact_root / "cv" / "run_1" / "cutout.png").write_bytes(b"cutout")
    (artifact_root / "cv" / "run_1" / "unexpected.png").write_bytes(b"unexpected")
    manifest_rel_path = f"{artifact_root_name}/manifests/result_manifest.json"
    (workspace_tmp_path / manifest_rel_path).write_text(
        json.dumps(
            {
                "json_role": "cv_result_manifest",
                "schema_version_semver": "0.1.0",
                "schema_version": 3,
                "selections": [
                    {
                        "selection_id": "sel_1",
                        "source_kind": "element_view",
                    }
                ],
                "cv_runs": [
                    {
                        "run_id": "run_1",
                        "selection_id": "sel_1",
                        "run_kind": "segmentation",
                        "outputs": {
                            "assets": [
                                {
                                    "kind": "cutout",
                                    "role": "standard_output",
                                    "ref": "cv/run_1/cutout.png",
                                    "artifact_ref": "cv/run_1/cutout.png",
                                }
                            ]
                        },
                    }
                ],
            },
            ensure_ascii=False,
            indent=2,
        ),
        encoding="utf-8",
    )

    report = ArtifactIndexValidator(
        project_dir=str(workspace_tmp_path),
        artifact_dir_name=artifact_root_name,
        artifact_store=ArtifactStore(artifact_root),
    ).validate_project_payload(
        {
            "artifact_root": artifact_root_name,
            "cv_result_manifest_path": manifest_rel_path,
            "gui_elements": [
                {
                    "id": "1",
                    "image_series": [
                        {
                            "cv_run_id": "missing_run",
                            "output_kind": "cutout",
                        },
                        {
                            "cv_run_id": "run_1",
                            "output_kind": "mask",
                        },
                        {
                            "cv_run_id": "run_1",
                            "output_kind": "cutout",
                            "artifact_ref": "cv/run_1/unexpected.png",
                        },
                    ],
                }
            ],
        }
    )

    error_kinds = {item["kind"] for item in report["consistency_errors"]}
    assert "dangling_image_series_cv_run_id" in error_kinds
    assert "dangling_image_series_output_kind" in error_kinds
    assert "dangling_image_series_artifact_ref" in error_kinds
    assert "legacy_image_series_artifact_ref" in error_kinds


def test_artifact_validation_rejects_legacy_cv_standard_output_fields(
    workspace_tmp_path: Path,
):
    artifact_root_name = "cv_legacy_project_artifacts"
    artifact_root = workspace_tmp_path / artifact_root_name
    (artifact_root / "manifests").mkdir(parents=True)
    manifest_rel_path = f"{artifact_root_name}/manifests/result_manifest.json"
    (workspace_tmp_path / manifest_rel_path).write_text(
        json.dumps(
            {
                "json_role": "cv_result_manifest",
                "schema_version_semver": "0.1.0",
                "schema_version": 3,
                "selections": [
                    {
                        "selection_id": "sel_1",
                        "source_kind": "element_view",
                    }
                ],
                "cv_runs": [
                    {
                        "run_id": "run_1",
                        "selection_id": "sel_1",
                        "run_kind": "segmentation",
                        "outputs": {
                            "standard": {
                                "cutout_ref": "cv/run_1/cutout.png",
                            },
                            "extra": [
                                {
                                    "kind": "debug_overlay",
                                    "artifact_ref": "cv/run_1/extra/debug.png",
                                }
                            ],
                        },
                    }
                ],
            },
            ensure_ascii=False,
            indent=2,
        ),
        encoding="utf-8",
    )

    report = ArtifactIndexValidator(
        project_dir=str(workspace_tmp_path),
        artifact_dir_name=artifact_root_name,
        artifact_store=ArtifactStore(artifact_root),
    ).validate_project_payload(
        {
            "artifact_root": artifact_root_name,
            "cv_result_manifest_path": manifest_rel_path,
        }
    )

    error_kinds = {item["kind"] for item in report["consistency_errors"]}
    assert "legacy_cv_standard_output_fields" in error_kinds
    assert "cv_standard_output_asset_missing" in error_kinds
    assert "legacy_cv_extra_output_aliases" in error_kinds
    assert "cv_extra_output_asset_missing" in error_kinds


def test_artifact_validation_reports_absolute_internal_paths(
    workspace_tmp_path: Path,
):
    absolute_image_path = workspace_tmp_path / "external_source.png"
    absolute_image_path.write_bytes(b"not part of artifact package")

    report = ArtifactIndexValidator(
        project_dir=str(workspace_tmp_path),
        artifact_dir_name="absolute_project_artifacts",
        artifact_store=ArtifactStore(workspace_tmp_path / "absolute_project_artifacts"),
    ).validate_project_payload(
        {
            "regions": {
                "region:absolute": {
                    "kind": "element_view",
                    "image_path": str(absolute_image_path),
                }
            }
        }
    )

    assert report["status"] == "partial"
    assert report["missing_artifacts_count"] == 0
    assert report["absolute_paths_count"] == 1
    assert report["absolute_paths"][0]["owner"] == (
        "regions[region:absolute].image_path"
    )


def test_artifact_validation_reports_incomplete_coordinate_contracts(
    workspace_tmp_path: Path,
):
    report = ArtifactIndexValidator(
        project_dir=str(workspace_tmp_path),
        artifact_dir_name="coordinate_project_artifacts",
        artifact_store=ArtifactStore(
            workspace_tmp_path / "coordinate_project_artifacts"
        ),
    ).validate_project_payload(
        {
            "source_images": [
                {
                    "id": "source-a",
                    "coordinate_contract": {
                        "space": "screenshot_raw_px",
                        "units": "px",
                    },
                }
            ],
            "feature_matches": [
                {
                    "id": "match-a",
                    "coordinate_contract": "screenshot_raw_px",
                }
            ],
            "image_features": [
                {
                    "id": "feature-a",
                    "assets": [
                        {
                            "kind": "source_crop",
                            "coordinate_contract": {},
                        }
                    ],
                }
            ],
        }
    )

    assert report["status"] == "partial"
    assert report["coordinate_errors_count"] == 3
    assert {
        entry["kind"] for entry in report["coordinate_errors"]
    } == {
        "missing_coordinate_contract_fields",
        "invalid_coordinate_contract",
    }


def test_artifact_validation_reports_stale_feature_asset_state(
    workspace_tmp_path: Path,
):
    report = ArtifactIndexValidator(
        project_dir=str(workspace_tmp_path),
        artifact_dir_name="asset_state_project_artifacts",
        artifact_store=ArtifactStore(
            workspace_tmp_path / "asset_state_project_artifacts"
        ),
    ).validate_project_payload(
        {
            "coordinate_contract": {
                "space": "screenshot_raw_px",
                "units": "px",
                "origin": "top_left",
                "source_image_sha256": "current-source",
            },
            "image_features": [
                {
                    "id": "feature-a",
                    "geometry": {
                        "bbox": {"x": 0, "y": 0, "w": 10, "h": 8},
                    },
                    "assets": [
                        {
                            "kind": "crop",
                            "lifecycle": {
                                "stale": True,
                                "stale_reason": "geometry_moved",
                            },
                            "source": {
                                "bbox_at_capture": {
                                    "x": 0,
                                    "y": 0,
                                    "w": 10,
                                    "h": 8,
                                },
                                "created_from_screenshot_sha256": "current-source",
                            },
                        },
                        {
                            "kind": "preview",
                            "source": {
                                "bbox_at_capture": {
                                    "x": 5,
                                    "y": 0,
                                    "w": 10,
                                    "h": 8,
                                },
                                "created_from_screenshot_sha256": "old-source",
                            },
                        },
                    ],
                }
            ],
        }
    )

    assert report["status"] == "partial"
    assert report["asset_state_errors_count"] == 3
    assert {
        entry["kind"] for entry in report["asset_state_errors"]
    } == {
        "stale_feature_asset",
        "feature_asset_geometry_mismatch",
        "feature_asset_source_hash_mismatch",
    }


def test_artifact_validation_reports_feature_schema_errors(
    workspace_tmp_path: Path,
):
    report = ArtifactIndexValidator(
        project_dir=str(workspace_tmp_path),
        artifact_dir_name="feature_schema_project_artifacts",
        artifact_store=ArtifactStore(
            workspace_tmp_path / "feature_schema_project_artifacts"
        ),
    ).validate_project_payload(
        {
            "image_features": [
                {
                    "id": "feature-a",
                    "display_id": "1",
                    "kind": "pixel",
                }
            ],
        }
    )

    assert report["status"] == "partial"
    assert report["schema_errors_count"] == 1
    assert report["schema_errors"][0]["kind"] == "feature_schema"
    assert report["schema_errors"][0]["feature_id"] == "feature-a"
    assert "'point' is a required property" in report["schema_errors"][0]["error"]


def test_artifact_validation_reports_pattern_crop_asset_missing(
    workspace_tmp_path: Path,
):
    report = ArtifactIndexValidator(
        project_dir=str(workspace_tmp_path),
        artifact_dir_name="feature_pattern_project_artifacts",
        artifact_store=ArtifactStore(
            workspace_tmp_path / "feature_pattern_project_artifacts"
        ),
    ).validate_project_payload(
        {
            "image_features": [
                {
                    "id": "feature-pattern",
                    "display_id": "1",
                    "kind": "pattern",
                    "geometry": {
                        "type": "rect",
                        "bbox": {"x": 0, "y": 0, "w": 10, "h": 8},
                    },
                    "assets": [],
                }
            ],
        }
    )

    assert report["status"] == "partial"
    assert {
        item["kind"] for item in report["consistency_errors"]
    } == {"feature_pattern_crop_asset_missing"}


def test_artifact_validation_reports_feature_visual_asset_missing_provenance(
    workspace_tmp_path: Path,
):
    artifact_root = workspace_tmp_path / "feature_asset_project_artifacts"
    store = ArtifactStore(artifact_root)
    store.write_bytes("features/feature-a/crop.png", b"crop")

    report = ArtifactIndexValidator(
        project_dir=str(workspace_tmp_path),
        artifact_dir_name="feature_asset_project_artifacts",
        artifact_store=store,
    ).validate_project_payload(
        {
            "coordinate_contract": {
                "space": "screenshot_raw_px",
                "units": "px",
                "origin": "top_left",
                "source_image_sha256": "current-source",
            },
            "image_features": [
                {
                    "id": "feature-a",
                    "display_id": "1",
                    "kind": "region",
                    "geometry": {
                        "type": "rect",
                        "bbox": {"x": 0, "y": 0, "w": 10, "h": 8},
                    },
                    "assets": [
                        {
                            "kind": "source_crop",
                            "ref": "features/feature-a/crop.png",
                        }
                    ],
                }
            ],
        }
    )

    assert report["status"] == "partial"
    assert report["missing_artifacts_count"] == 0
    assert {
        item["kind"] for item in report["asset_state_errors"]
    } == {
        "feature_asset_source_bbox_missing",
        "feature_asset_source_hash_missing",
    }


def test_domain_write_report_records_feature_asset_source_image_missing(
    workspace_tmp_path: Path,
):
    controller = _DummyCanvasController()
    controller.features_map["feat_region"] = ImagePrimitiveFeature(
        id="feat_region",
        kind=FeatureKind.REGION,
        name="Region without source image",
        geometry=FeatureGeometry(
            type="rect",
            bbox={"x": 0, "y": 0, "w": 4, "h": 4},
            source_revision="test-source@presentation:1",
        ),
    )
    manager = DataManager(controller)
    controller.data_manager = manager

    project_path = workspace_tmp_path / "missing_feature_source_project.json"
    assert manager.save_annotations(str(project_path), project_name="Missing Source")

    data = json.loads(project_path.read_text(encoding="utf-8"))
    domain_report = data["metadata"]["domain_write_report"]

    assert domain_report["status"] == "partial"
    warning = next(
        item
        for item in domain_report["warnings"]
        if item.get("message") == "feature_asset_source_image_missing"
    )
    assert warning["owner"] == "image_features[feat_region]"


def test_data_manager_writes_all_full_source_images_from_context(
    workspace_tmp_path: Path,
):
    base_image = QImage(4, 4, QImage.Format.Format_RGB32)
    base_image.fill(QColor(20, 40, 60))
    previous_full_image = QImage(3, 2, QImage.Format.Format_RGB32)
    previous_full_image.fill(QColor(120, 10, 30))
    previous_full_image_path = workspace_tmp_path / "previous_full.png"
    assert previous_full_image.save(str(previous_full_image_path), "PNG")

    controller = _DummyCanvasController()
    controller.canvas_view.base_pixmap = base_image
    controller.features_map["feat_current"] = ImagePrimitiveFeature(
        id="feat_current",
        kind=FeatureKind.REGION,
        name="Current source feature",
        geometry=FeatureGeometry(
            type="rect",
            bbox={"x": 0, "y": 0, "w": 2, "h": 2},
            source_revision="test-source@presentation:1",
        ),
    )
    controller.feature_matches_map["match_previous"] = FeatureMatch(
        id="match_previous",
        feature_id="feat_previous",
        kind="manual_match",
        bbox={"x": 1, "y": 0, "w": 2, "h": 2},
        target_point=FeaturePoint(2, 1),
        source="manual_selection",
    )
    manager = DataManager(controller)
    controller.data_manager = manager
    manager.set_current_capture_context(
        {
            "source_images": [
                {
                    "id": "shot_previous",
                    "role": "previous_full_screenshot",
                    "source_kind": "canvas",
                    "path": str(previous_full_image_path),
                    "used_by": {
                        "image_feature_ids": ["feat_previous"],
                        "feature_match_ids": ["match_previous"],
                    },
                }
            ]
        }
    )

    project_path = workspace_tmp_path / "multi_source_project.json"
    assert manager.save_annotations(str(project_path), project_name="Multi Source")

    data = json.loads(project_path.read_text(encoding="utf-8"))
    source_images = data["source_images"]

    assert len(source_images) == 2
    assert source_images[0]["role"] == "base_screenshot"
    assert source_images[0]["is_primary"] is True
    assert source_images[0]["size_px"] == {"w": 4, "h": 4}
    assert source_images[1]["id"] == "shot_previous"
    assert source_images[1]["role"] == "previous_full_screenshot"
    assert source_images[1]["size_px"] == {"w": 3, "h": 2}
    assert source_images[1]["used_by"] == {
        "image_feature_ids": ["feat_previous"],
        "feature_match_ids": ["match_previous"],
    }
    assert source_images[1]["artifact_ref"].startswith(
        "context/source_images/shot_previous/full_image"
    )
    assert "source_images" not in data["capture_context"]
    assert data["image_features"][0]["source"]["source_image_id"] == source_images[0]["id"]
    assert data["feature_matches"][0]["source_image"]["source_image_id"] == (
        source_images[1]["id"]
    )
    assert data["feature_matches"][0]["coordinate_contract"]["raw_size_px"] == {
        "w": 3,
        "h": 2,
    }

    for source in source_images:
        assert (project_path.parent / source["path"]).exists()


def test_source_image_context_snapshot_records_read_errors(
    monkeypatch,
    workspace_tmp_path: Path,
):
    source_path = workspace_tmp_path / "blocked_full.png"
    source_path.write_bytes(b"not a real png but enough for source lookup")
    original_open = Path.open

    def _open(path: Path, *args, **kwargs):
        if path == source_path:
            raise OSError("blocked source")
        return original_open(path, *args, **kwargs)

    monkeypatch.setattr(Path, "open", _open)

    snapshots = SourceImageContextWriter.snapshot_existing_source_images(
        {
            "source_images": [
                {
                    "id": "shot_blocked",
                    "path": str(source_path),
                }
            ]
        },
        source_project_dir=str(workspace_tmp_path),
        source_artifact_root_rel="",
    )

    assert len(snapshots) == 1
    assert snapshots[0]["sha256"] == ""
    assert snapshots[0]["source_path"] == str(source_path)
    assert snapshots[0]["read_error"] == "blocked source"


def test_project_package_reader_recovers_source_images_from_root(
    workspace_tmp_path: Path,
):
    image = QImage(4, 4, QImage.Format.Format_RGB32)
    image.fill(QColor(20, 40, 60))
    controller = _DummyCanvasController()
    controller.canvas_view.base_pixmap = image
    controller.features_map["feat_current"] = ImagePrimitiveFeature(
        id="feat_current",
        kind=FeatureKind.REGION,
        name="Current source feature",
        geometry=FeatureGeometry(
            type="rect",
            bbox={"x": 0, "y": 0, "w": 2, "h": 2},
            source_revision="test-source@presentation:1",
        ),
    )
    manager = DataManager(controller)
    controller.data_manager = manager

    project_path = workspace_tmp_path / "reader_source_fallback_project.json"
    assert manager.save_annotations(str(project_path), project_name="Reader Source")

    data = json.loads(project_path.read_text(encoding="utf-8"))
    source_images = list(data["source_images"])
    expected_base_path = source_images[0]["path"]
    data.pop("capture_context", None)
    data["context"].pop("base_screenshot_path", None)
    data["metadata"].pop("base_screenshot_path", None)
    data["metadata"].pop("capture_context", None)
    project_path.write_text(
        json.dumps(data, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )

    read_result = ProjectPackageReader().read(str(project_path))

    assert read_result.ok is True
    assert read_result.capture_context["source_images"] == source_images
    assert read_result.base_screenshot_rel_path == expected_base_path


def test_project_package_reader_rejects_redundant_project_sections(
    workspace_tmp_path: Path,
):
    image = QImage(4, 4, QImage.Format.Format_RGB32)
    image.fill(QColor(20, 40, 60))
    controller = _DummyCanvasController()
    controller.canvas_view.base_pixmap = image
    manager = DataManager(controller)
    controller.data_manager = manager
    manager.set_current_save_profile_payload(
        {"feature_output_profile": {"mode": "compact"}}
    )

    project_path = workspace_tmp_path / "redundant_sections_project.json"
    assert manager.save_annotations(str(project_path), project_name="Redundant")

    data = json.loads(project_path.read_text(encoding="utf-8"))
    data["feature_output_profile"] = dict(
        data["save_profile"]["feature_output_profile"]
    )
    data["context"]["source_images"] = list(data["source_images"])
    data["capture_context"]["source_images"] = list(data["source_images"])
    data["capture_context"]["source_images_write_report"] = dict(
        data["metadata"]["source_images_write_report"]
    )
    data["metadata"]["post_publish_artifact_validation_report"] = dict(
        data["metadata"]["artifact_validation_report"]
    )
    project_path.write_text(
        json.dumps(data, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )

    read_result = ProjectPackageReader().read(str(project_path))

    assert read_result.ok is False
    assert read_result.error == "project_schema_validation_error"
    assert read_result.payload == {}


def test_project_canvas_image_loader_resolves_series_paths(workspace_tmp_path: Path):
    existing = workspace_tmp_path / "artifacts" / "entry.png"
    existing.parent.mkdir()
    existing.write_bytes(b"image")

    assert ProjectCanvasImageLoader.resolve_series_image_path(
        str(workspace_tmp_path),
        "artifacts/entry.png",
    ) == str(existing)
    assert ProjectCanvasImageLoader.resolve_series_image_path(
        str(workspace_tmp_path),
        "missing/entry.png",
    ) == str(workspace_tmp_path / "missing" / "entry.png")


def test_project_artifact_storage_preparer_stages_publish_and_discard(
    workspace_tmp_path: Path,
):
    project_path = workspace_tmp_path / "staged_project.json"
    project_path.write_text('{"revision":"old"}', encoding="utf-8")
    unowned_legacy_named_dir = workspace_tmp_path / "staged_project_images"
    unowned_legacy_named_dir.mkdir()
    (unowned_legacy_named_dir / "user.txt").write_text("keep", encoding="utf-8")
    artifact_dir_name, artifact_dir_path = (
        ProjectArtifactStoragePreparer.artifact_storage_for_project(str(project_path))
    )
    active_dir = Path(artifact_dir_path)
    active_dir.mkdir()
    (active_dir / "old.txt").write_text("old", encoding="utf-8")
    stale_staging_dir = Path(
        ProjectArtifactStoragePreparer.staging_artifact_storage_path(
            artifact_dir_path,
        )
    )
    stale_staging_dir.mkdir()
    (stale_staging_dir / "stale.txt").write_text("stale", encoding="utf-8")
    stale_previous_dir = Path(
        ProjectArtifactStoragePreparer.previous_artifact_storage_path(
            artifact_dir_path,
        )
    )
    prepared = ProjectArtifactStoragePreparer.prepare_for_save(str(project_path))

    assert prepared.artifact_dir_name == artifact_dir_name
    assert (active_dir / "old.txt").exists()
    assert Path(prepared.staging_dir_path).exists()
    assert not (stale_staging_dir / "stale.txt").exists()
    assert not stale_previous_dir.exists()
    prepared.artifact_store.write_bytes("new.txt", b"new", media_type="text/plain")
    canonical_tmp = workspace_tmp_path / "staged_project.json.tmp-next"
    canonical_tmp.write_text('{"revision":"new"}', encoding="utf-8")

    ProjectArtifactStoragePreparer.publish_prepared_storage(
        prepared,
        canonical_tmp_path=canonical_tmp,
    )
    canonical_tmp.replace(project_path)
    ProjectArtifactStoragePreparer.commit_published_storage(prepared)

    assert not (active_dir / "old.txt").exists()
    assert (active_dir / "new.txt").read_bytes() == b"new"
    assert not Path(prepared.staging_dir_path).exists()
    assert not Path(
        ProjectArtifactStoragePreparer.previous_artifact_storage_path(
            artifact_dir_path,
        )
    ).exists()

    prepared_again = ProjectArtifactStoragePreparer.prepare_for_save(str(project_path))
    prepared_again.artifact_store.write_bytes(
        "discarded.txt",
        b"discarded",
        media_type="text/plain",
    )

    ProjectArtifactStoragePreparer.discard_prepared_storage(prepared_again)

    assert (active_dir / "new.txt").exists()
    assert not (active_dir / "discarded.txt").exists()
    assert not Path(prepared_again.staging_dir_path).exists()
    assert (unowned_legacy_named_dir / "user.txt").read_text(encoding="utf-8") == "keep"


def test_project_artifact_storage_preparer_rolls_back_active_on_publish_failure(
    workspace_tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
):
    project_path = workspace_tmp_path / "rollback_project.json"
    project_path.write_text('{"revision":"old"}', encoding="utf-8")
    _, artifact_dir_path = ProjectArtifactStoragePreparer.artifact_storage_for_project(
        str(project_path)
    )
    active_dir = Path(artifact_dir_path)
    active_dir.mkdir()
    (active_dir / "old.txt").write_text("old", encoding="utf-8")

    prepared = ProjectArtifactStoragePreparer.prepare_for_save(str(project_path))
    staging_dir = Path(prepared.staging_dir_path)
    prepared.artifact_store.write_bytes("new.txt", b"new", media_type="text/plain")
    canonical_tmp = workspace_tmp_path / "rollback_project.json.tmp-next"
    canonical_tmp.write_text('{"revision":"new"}', encoding="utf-8")

    original_rename = Path.rename

    def flaky_rename(self: Path, target: str | Path):
        if self.name.endswith(".__staging"):
            raise OSError("publish blocked")
        return original_rename(self, target)

    monkeypatch.setattr(Path, "rename", flaky_rename)

    with pytest.raises(OSError, match="publish blocked"):
        ProjectArtifactStoragePreparer.publish_prepared_storage(
            prepared,
            canonical_tmp_path=canonical_tmp,
        )

    assert (active_dir / "old.txt").read_text(encoding="utf-8") == "old"
    assert (staging_dir / "new.txt").read_bytes() == b"new"
    assert not Path(
        ProjectArtifactStoragePreparer.previous_artifact_storage_path(
            artifact_dir_path,
        )
    ).exists()


@pytest.mark.skipif(os.name != "nt", reason="Windows directory sharing contract")
def test_busy_artifact_reader_preserves_revision_and_allows_retry(
    workspace_tmp_path: Path, monkeypatch,
):
    from project_core.safe_fs import PinnedDirectory

    project = workspace_tmp_path / "busy.json"
    old_bytes = b'{"revision":"old"}'
    project.write_bytes(old_bytes)
    _, directory = ProjectArtifactStoragePreparer.artifact_storage_for_project(str(project))
    active = Path(directory)
    active.mkdir()
    (active / "old.txt").write_bytes(b"old artifact")
    prepared = ProjectArtifactStoragePreparer.prepare_for_save(str(project))
    prepared.artifact_store.write_bytes("new.txt", b"new artifact", media_type="text/plain")
    temporary = project.with_suffix(".next.json")
    temporary.write_bytes(b'{"revision":"new"}')
    # A real Windows reader remains pinned throughout the attempted publication;
    # omit only the futile retry sleeps, not the filesystem operation itself.
    monkeypatch.setattr(ProjectArtifactStoragePreparer, "_safe_rename", staticmethod(
        lambda source, destination: source.rename(destination)))
    with PinnedDirectory(active):
        with pytest.raises(PermissionError, match="previous saved revision is unchanged"):
            ProjectArtifactStoragePreparer.publish_prepared_storage(
                prepared, canonical_tmp_path=temporary)
        assert project.read_bytes() == old_bytes
        assert (active / "old.txt").read_bytes() == b"old artifact"
        assert not ProjectArtifactStoragePreparer.publication_marker_path(directory).exists()
        assert not Path(ProjectArtifactStoragePreparer.previous_artifact_storage_path(directory)).exists()

    ProjectArtifactStoragePreparer.publish_prepared_storage(prepared, canonical_tmp_path=temporary)
    temporary.replace(project)
    ProjectArtifactStoragePreparer.commit_published_storage(prepared)
    assert (active / "new.txt").read_bytes() == b"new artifact"
    assert not (active / "old.txt").exists()


def test_project_artifact_storage_recovers_interrupted_publication(
    workspace_tmp_path: Path,
):
    project_path = workspace_tmp_path / "recover_project.json"
    project_path.write_text('{"revision":"old"}', encoding="utf-8")
    _, artifact_dir_path = ProjectArtifactStoragePreparer.artifact_storage_for_project(
        str(project_path)
    )
    active = Path(artifact_dir_path)
    active.mkdir()
    (active / "old.txt").write_text("old", encoding="utf-8")
    prepared = ProjectArtifactStoragePreparer.prepare_for_save(str(project_path))
    prepared.artifact_store.write_bytes("new.txt", b"new", media_type="text/plain")
    canonical_tmp = workspace_tmp_path / "recover_project.json.tmp-next"
    canonical_tmp.write_text('{"revision":"new"}', encoding="utf-8")

    ProjectArtifactStoragePreparer.publish_prepared_storage(
        prepared,
        canonical_tmp_path=canonical_tmp,
    )
    recovered = ProjectArtifactStoragePreparer.prepare_for_save(str(project_path))

    assert (active / "old.txt").read_text(encoding="utf-8") == "old"
    assert not (active / "new.txt").exists()
    ProjectArtifactStoragePreparer.discard_prepared_storage(recovered)


def test_recovery_never_commits_a_canonical_whose_published_materials_were_not_verified(
    workspace_tmp_path: Path,
):
    """The journal written at publication names a pending canonical; only the verified one commits."""
    project_path = workspace_tmp_path / "unverified_project.json"
    project_path.write_text('{"revision":"old"}', encoding="utf-8")
    _, artifact_dir_path = ProjectArtifactStoragePreparer.artifact_storage_for_project(
        str(project_path)
    )
    active = Path(artifact_dir_path)
    active.mkdir()
    (active / "old.txt").write_text("old", encoding="utf-8")
    prepared = ProjectArtifactStoragePreparer.prepare_for_save(str(project_path))
    prepared.artifact_store.write_bytes("new.txt", b"new", media_type="text/plain")
    pending = workspace_tmp_path / "unverified_project.json.pending"
    pending.write_text('{"revision":"new","report":"pending"}', encoding="utf-8")
    marker = ProjectArtifactStoragePreparer.publication_marker_path(artifact_dir_path)
    previous = Path(ProjectArtifactStoragePreparer.previous_artifact_storage_path(artifact_dir_path))

    ProjectArtifactStoragePreparer.publish_prepared_storage(
        prepared, canonical_tmp_path=pending,
    )
    journal = json.loads(marker.read_text(encoding="utf-8"))
    assert journal["new_sha256"] == ""
    assert journal["unverified_sha256"]
    # Worst case: the pending canonical reached the project path before a crash.
    pending.replace(project_path)
    with pytest.raises(RuntimeError, match="never verified"):
        ProjectArtifactStoragePreparer.recover_interrupted_publication(
            canonical_path=str(project_path), artifact_dir_path=artifact_dir_path,
        )
    # Neither committed nor rolled back: both revisions of the materials remain.
    assert marker.exists()
    assert (active / "new.txt").read_bytes() == b"new"
    assert (previous / "old.txt").read_text(encoding="utf-8") == "old"

    verified = workspace_tmp_path / "unverified_project.json.verified"
    verified.write_text('{"revision":"new","report":"ok"}', encoding="utf-8")
    ProjectArtifactStoragePreparer.update_publication_canonical_digest(prepared, verified)
    verified.replace(project_path)
    ProjectArtifactStoragePreparer.recover_interrupted_publication(
        canonical_path=str(project_path), artifact_dir_path=artifact_dir_path,
    )
    assert not marker.exists()
    assert not previous.exists()
    assert (active / "new.txt").read_bytes() == b"new"
    assert not (active / "old.txt").exists()


def test_crash_after_material_publication_reopens_the_last_verified_revision(
    workspace_tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
):
    """A save that dies between publishing materials and the canonical commit is rolled back on open."""
    from screen_selector.selector.persistence.project_package_writer import ProjectPackageWriter

    image = QImage(6, 4, QImage.Format.Format_RGB32)
    image.fill(QColor(30, 60, 90))
    controller = _DummyCanvasController({"1": _build_element()})
    controller.canvas_view.base_pixmap = image
    manager = DataManager(controller)
    controller.data_manager = manager
    project_path = workspace_tmp_path / "crash_project.json"
    assert manager.save_annotations(str(project_path), project_name="Before crash")
    saved = project_path.read_bytes()
    _, artifact_dir_path = ProjectArtifactStoragePreparer.artifact_storage_for_project(
        str(project_path)
    )
    active = Path(artifact_dir_path)

    def materials():
        return {item.relative_to(active).as_posix(): item.read_bytes()
                for item in active.rglob("*") if item.is_file()}

    before = materials()
    assert before

    class ProcessDied(BaseException):
        """Stands for the process ending: no handler of the save runs."""

    def die_after_publication(_writer, _root_dict):
        raise ProcessDied()

    monkeypatch.setattr(ProjectPackageWriter, "_require_material_integrity", die_after_publication)
    controller.elements_map["2"] = _build_element()
    with pytest.raises(ProcessDied):
        manager.save_annotations(str(project_path), project_name="After crash")
    monkeypatch.undo()
    marker = ProjectArtifactStoragePreparer.publication_marker_path(artifact_dir_path)
    assert marker.exists()
    journal = json.loads(marker.read_text(encoding="utf-8"))
    assert journal["new_sha256"] == "" and journal["unverified_sha256"]
    assert project_path.read_bytes() == saved

    load_controller = _DummyCanvasController()
    load_manager = DataManager(load_controller)
    load_controller.data_manager = load_manager
    result = load_manager.load_annotations(str(project_path))
    assert result.elements_loaded
    assert not marker.exists()
    assert project_path.read_bytes() == saved
    assert materials() == before
    report = json.loads(saved)["metadata"]["artifact_validation_report"]
    assert report["status"] == "ok"


def test_canonical_project_keeps_full_feature_payload_despite_output_profile(
    workspace_tmp_path: Path,
):
    image = QImage(4, 4, QImage.Format.Format_RGB32)
    image.fill(QColor(20, 40, 60))
    controller = _DummyCanvasController()
    controller.canvas_view.base_pixmap = image
    controller.features_map["feat_full"] = ImagePrimitiveFeature(
        id="feat_full",
        kind=FeatureKind.REGION,
        name="Full feature",
        geometry=FeatureGeometry(
            type="rect",
            bbox={"x": 0, "y": 0, "w": 4, "h": 4},
            source_revision="test-source@presentation:1",
        ),
        summary={"area_px": 16, "mean_rgb": [20, 40, 60]},
    )
    manager = DataManager(controller)
    controller.data_manager = manager
    manager.set_current_save_profile_payload(
        {
            "feature_output_profile": {
                "mode": "compact",
                "include_assets": False,
                "include_summary": False,
                "coordinate_space": "screen_physical_px",
                "include_color_formats": ["hex"],
            }
        }
    )

    project_path = workspace_tmp_path / "canonical_feature_project.json"
    assert manager.save_annotations(str(project_path), project_name="Canonical Feature")

    data = json.loads(project_path.read_text(encoding="utf-8"))
    feature_payload = data["image_features"][0]

    assert feature_payload["summary"] == {"area_px": 16, "mean_rgb": [20, 40, 60]}
    assert feature_payload["geometry"]["space"] == "screenshot_raw_px"
    assert feature_payload["assets"]
    asset_refs = {
        asset["role"]: asset["ref"]
        for asset in feature_payload["assets"]
    }
    assert asset_refs["source_crop"].endswith("source_crop.png")
    assert asset_refs["mask"].endswith("mask.png")
    assert asset_refs["preview"].endswith("preview.png")
    assert "asset_ref" not in feature_payload
    assert "mask_ref" not in feature_payload
    assert "preview_ref" not in feature_payload
    assert "asset_meta" not in feature_payload
    assert "coordinate_space" not in feature_payload
    assert data["save_profile"]["feature_output_profile"][
        "include_assets"
    ] is False
    assert "feature_output_profile" not in data

    projection = manager.build_feature_output_projection(
        capture_context={
            "device_pixel_ratio": 1.0,
            "capture_origin": {"x": 5, "y": 7},
            "raw_size_px": {"w": 4, "h": 4},
            "source_image_hash": "source-hash",
            "source_image_ref": "screenshots/source.png",
        }
    )
    projected_feature = projection["image_features"][0]

    assert "json_role" not in projection
    assert projection["projection_kind"] == "feature_output"
    assert projection["feature_output_profile"]["mode"] == "compact"
    assert projection["coordinate_contract"]["space"] == "screenshot_raw_px"
    assert projected_feature["coordinate_space"] == "screen_physical_px"
    assert projected_feature["geometry"]["bbox"] == {"x": 5, "y": 7, "w": 4, "h": 4}
    assert "summary" not in projected_feature
    assert "asset_ref" not in projected_feature
    assert "assets" not in projected_feature
    assert manager.build_feature_output_projection_for_feature(
        controller.features_map["feat_full"],
        capture_context={
            "device_pixel_ratio": 1.0,
            "capture_origin": {"x": 5, "y": 7},
        },
    )["geometry"]["bbox"] == {"x": 5, "y": 7, "w": 4, "h": 4}


def test_data_manager_builds_live_feature_asset_preview_bundle():
    image = QImage(4, 4, QImage.Format.Format_RGB32)
    image.fill(QColor(20, 40, 60))
    controller = _DummyCanvasController()
    controller.canvas_view.base_pixmap = image
    feature = ImagePrimitiveFeature(
        id="feat_preview",
        kind=FeatureKind.PATTERN,
        geometry=FeatureGeometry(
            type="rect",
            bbox={"x": 0, "y": 0, "w": 4, "h": 4},
            source_revision="test-source@presentation:1",
        ),
        target_point=FeaturePoint(2, 2),
        pattern={"similarity": 0.8},
    )
    manager = DataManager(controller)

    bundle = manager.build_feature_asset_preview_bundle(feature)

    assert set(bundle.keys()) == {"crop", "mask", "preview"}
    assert all(not image.isNull() for image in bundle.values())


def test_recovered_autosave_is_not_reused_as_named_project_or_workspace(
    monkeypatch,
    workspace_tmp_path: Path,
):
    autosave_path = workspace_tmp_path / "autosave" / "autosave_session.json"
    autosave_path.parent.mkdir()
    autosave_path.write_text("{}", encoding="utf-8")
    (workspace_tmp_path / "project_1").mkdir()
    controller = SimpleNamespace(
        current_project_file_path=str(autosave_path),
        current_project_name="autosave_session",
        data_manager=SimpleNamespace(
            get_auto_save_filepath=lambda: str(autosave_path)
        ),
    )
    handler = SimpleNamespace(
        main_window_ref=SimpleNamespace(canvas_controller=controller)
    )
    prompted_defaults = []
    monkeypatch.setattr(
        project_save_flow_service,
        "get_project_name_from_user",
        lambda _handler, default_name, **_kwargs: (
            prompted_defaults.append(default_name) or "named_project"
        ),
    )

    target = project_save_flow_service._resolve_save_location_for_profile(
        handler,
        get_default_save_profile(),
        default_project_dir=str(workspace_tmp_path),
        default_project_name="my_project",
    )

    expected_dir = workspace_tmp_path / "named_project"
    assert target == (
        str(expected_dir),
        "named_project",
        str(expected_dir / "named_project.json"),
    )
    assert prompted_defaults == ["project_2"]
    assert project_save_flow_service.get_current_project_base_dir(handler) is None
    assert (
        project_save_flow_service.resolve_code_tool_workspace_dir(
            handler,
            str(expected_dir),
        )
        == str(expected_dir)
    )


@pytest.mark.parametrize("edit_during_post_save", [False, True])
@pytest.mark.parametrize("handoff", ["default", "save_only", "manual", "opt_in"])
def test_save_with_current_profile_uses_default_profile_without_settings_dialog(
    monkeypatch, workspace_tmp_path: Path, edit_during_post_save, handoff,
    prepared_python_environment,
):
    monkeypatch.setattr(
        project_save_flow_service,
        "_selected_ui_language",
        lambda _handler: "ru_RU",
    )
    element = _build_element()
    controller = _DummyCanvasController({"1": element})
    data_manager = DataManager(controller)
    controller.data_manager = data_manager
    _install_region_capture_context(
        data_manager, controller,
        source_image_path=workspace_tmp_path / "source-input.png",
    )

    class _FakeStrategy:
        def prepare_project(self, context, action_handler):
            if edit_during_post_save:
                action_handler.main_window_ref.cleaned = False
            return True

        def get_success_message(self, context):
            return f"saved: {context.project_dir}"

    monkeypatch.setattr(
        project_save_flow_service,
        "get_save_strategy_for_profile",
        lambda profile, **_kwargs: _FakeStrategy(),
    )
    monkeypatch.setattr(
        project_save_flow_service,
        "get_project_name_from_user",
        lambda _handler, _default_name, **_kwargs: "demo_project",
    )
    launch_calls = []
    monkeypatch.setattr(
        project_save_flow_service.code_tool_service,
        "launch_code_tool",
        lambda handler, project_dir, workspace_dir=None, **kwargs: launch_calls.append(project_dir),
    )
    context_calls = []
    monkeypatch.setattr(
        project_save_flow_service.code_tool_service,
        "send_code_context",
        lambda handler, project_dir, project_json_path, guide_path=None, workspace_dir=None,
               *, explicit_request=False, auto_generate=None, objective=None: (
            context_calls.append(
                (project_dir, project_json_path, guide_path, workspace_dir,
                 dict(explicit_request=explicit_request, auto_generate=auto_generate, objective=objective))
            )
        ),
    )

    class _DummyMainWindow:
        def __init__(self):
            self.canvas_controller = controller
            self.settings_manager = controller.main_window_logic.settings_manager
            self.selection_manager = SimpleNamespace(
                get_all_elements_flat=lambda: [element]
            )
            self.status_message = ""
            self.diagnostics_text = ""
            self.diagnostics_status = ""
            self.diagnostics_issue_count = None
            self.info_panel_controller = SimpleNamespace(
                update_project_diagnostics=self._update_project_diagnostics
            )
            self.cleaned = False
            self.project_name = None
            self.project_state = ProjectStateRecorder()

        def update_status_bar(self, message: str):
            self.status_message = message

        def _update_project_diagnostics(
            self,
            text: str,
            *,
            status: str = "empty",
            issue_count: int = 0,
            show: bool = False,
        ):
            self.diagnostics_text = text
            self.diagnostics_status = status
            self.diagnostics_issue_count = issue_count

        def mark_clean(self):
            self.cleaned = True

        def refresh_project_identity(self):
            self.project_name = self.canvas_controller.current_project_name

    class _DummyHandler:
        def __init__(self):
            self.main_window_ref = _DummyMainWindow()
            from dataclasses import replace
            self._save_profile = replace(get_default_save_profile(),
                open_code_tool_after_save=handoff in {"save_only", "opt_in"},
                auto_start_code_agent=False)
            self.last_exported_script_path = None

        def _validate_elements(self):
            return True

        def _current_program_mode(self):
            return "gui_automation"

        def get_save_profile(self):
            return self._save_profile

        def refresh_save_profile_ui(self):
            return None

    handler = _DummyHandler()
    handler.main_window_ref.project_saved = Mock()

    assert project_save_flow_service.save_with_current_profile(
        handler,
        default_project_dir=str(workspace_tmp_path),
        suppress_handoff=handoff == "save_only", explicit_handoff=handoff == "manual",
    )

    expected_json = workspace_tmp_path / "demo_project" / "demo_project.json"
    expected_agent_json = (
        workspace_tmp_path / "demo_project" / "demo_project.for_ai_agent.json"
    )
    assert expected_json.exists()
    assert not expected_agent_json.exists()
    descriptor = json.loads(expected_json.read_text(encoding="utf-8"))
    assert descriptor["json_role"] == "result_project"
    source_json = expected_json.parent / descriptor["source_project_ref"]
    handler.main_window_ref.project_saved.emit.assert_called_once_with(str(source_json))
    payload = json.loads(source_json.read_text(encoding="utf-8"))
    target = payload["platform_target"]
    expected_target = {
        "mode": "gui_automation", "context": "default",
        "platform_id": "screph_automate", "title": "Screph Automation",
        "project_consumer": "screph_automate", "artifact_kind": "automation_program",
    }
    assert target == data_manager.current_platform_target
    assert target["selections"] == {
        "gui_automation/default": {
            "platform_id": "screph_automate", "custom_name": "", "custom_instructions": "",
        },
    }
    assert {key: target["active"][key] for key in expected_target} == expected_target
    save_profile = payload["save_profile"]
    assert "feature_output_profile" in save_profile
    assert {key: save_profile[key] for key in (
        "project_target_by_mode",
        "code_tool_mode",
        "open_code_tool_after_save",
        "save_scope",
    )} == {
        "project_target_by_mode": _project_targets(),
        "code_tool_mode": "codegen",
        "open_code_tool_after_save": handoff in {"save_only", "opt_in"},
        "save_scope": "current_project",
    }
    assert save_profile["feature_output_profile"]["mode"] == "full"
    assert handler.main_window_ref.canvas_controller.current_project_file_path == str(
        expected_json
    )
    assert handler.main_window_ref.project_name == "demo_project"
    assert handler.main_window_ref.project_state.reports == ["started", "finished"]
    assert handler.main_window_ref.cleaned is (not edit_during_post_save)
    assert "Диагностика: ok" in handler.main_window_ref.status_message
    assert handler.main_window_ref.diagnostics_status == "ok"
    assert handler.main_window_ref.diagnostics_issue_count == 0
    assert "Диагностика сохранения" in handler.main_window_ref.diagnostics_text
    assert "Domain: ok" in handler.main_window_ref.diagnostics_text
    expected_handoff = handoff in {"manual", "opt_in"}
    assert launch_calls == []
    assert not list(workspace_tmp_path.rglob("agent_handoff_v2/generations"))
    assert not list(workspace_tmp_path.rglob("agent_handoff/v2/generations"))
    assert len(context_calls) == int(expected_handoff)
    assert handler.get_save_profile().open_code_tool_after_save == (handoff in {"save_only", "opt_in"})
    assert save_profile["auto_start_code_agent"] is False
    assert len(prepared_python_environment) == 1
    assert prepared_python_environment[0]["profile"] == handler.get_save_profile().result_project.python_environment
    if expected_handoff:
        assert context_calls[0][1] == str(source_json)
        assert context_calls[0][-1]["auto_generate"] is False
        assert context_calls[0][-1]["explicit_request"] == (handoff == "manual")
        objective = context_calls[0][-1]["objective"]
        assert "platform_target.active" in objective
        assert json.loads(objective.rsplit("\n", 1)[1]) == {
            key: expected_target[key] for key in ("mode", "context", "platform_id", "title")
        }


def test_save_with_current_profile_rejects_out_of_source_automation_bounds(
    monkeypatch,
    workspace_tmp_path: Path,
):
    monkeypatch.setattr(
        project_save_flow_service,
        "_selected_ui_language",
        lambda _handler: "ru_RU",
    )
    element = _build_element()
    # Bounds are checked against this element's own frame, which ends at x=100.
    element.properties["geometry_source_size_px"] = {"w": 100, "h": 80}
    controller = _DummyCanvasController({"1": element})
    image = QImage(100, 80, QImage.Format.Format_RGB32)
    image.fill(QColor(20, 40, 60))
    controller.canvas_view.base_pixmap = image
    data_manager = DataManager(controller)
    controller.data_manager = data_manager
    critical_messages = []

    monkeypatch.setattr(
        project_save_flow_service,
        "get_project_name_from_user",
        lambda _handler, _default_name, **_kwargs: "invalid_source_bounds",
    )
    monkeypatch.setattr(
        notifications,
        "critical",
        lambda parent, title, text: critical_messages.append((title, text)),
    )
    monkeypatch.setattr(
        project_save_flow_service,
        "get_save_strategy_for_profile",
        lambda profile, **_kwargs: pytest.fail(
            "strategy must not run for invalid coordinates"
        ),
    )

    class _DummyMainWindow:
        def __init__(self):
            self.canvas_controller = controller
            self.settings_manager = controller.main_window_logic.settings_manager
            self.selection_manager = SimpleNamespace(
                get_all_elements_flat=lambda: [element]
            )
            self.project_state = ProjectStateRecorder()

        def mark_clean(self):
            self.cleaned = True

        def refresh_project_identity(self):
            return None

    class _DummyHandler:
        def __init__(self):
            self.main_window_ref = _DummyMainWindow()

        def _validate_elements(self):
            return True

        def _current_program_mode(self):
            return "gui_automation"

        def get_save_profile(self):
            return get_default_save_profile()

    handler = _DummyHandler()
    assert not project_save_flow_service.save_with_current_profile(
        handler,
        default_project_dir=str(workspace_tmp_path),
    )
    assert critical_messages
    assert "bounding_box" in critical_messages[-1][1]
    assert "100x80" in critical_messages[-1][1]

    assert handler.main_window_ref.cleaned
    assert Path(controller.current_project_file_path).is_file()
    # The project is on disk; only the files made from it are not.
    assert handler.main_window_ref.project_state.reports == ["started", "finished"]


def test_save_subproject_opens_code_tool_at_parent_project_root(
    monkeypatch, workspace_tmp_path: Path, prepared_python_environment,
):
    monkeypatch.setattr(
        project_save_flow_service,
        "_selected_ui_language",
        lambda _handler: "ru_RU",
    )
    element = _build_element()
    controller = _DummyCanvasController({"1": element})
    root_project_dir = workspace_tmp_path / "root_project"
    root_project_dir.mkdir()
    root_project_json = root_project_dir / "root_project.json"
    root_project_json.write_text("{}", encoding="utf-8")
    controller.current_project_file_path = str(root_project_json)
    controller.current_project_name = "root_project"
    data_manager = DataManager(controller)
    controller.data_manager = data_manager
    _install_region_capture_context(
        data_manager, controller,
        source_image_path=workspace_tmp_path / "source-input.png",
    )

    class _FakeStrategy:
        def prepare_project(self, context, action_handler):
            return True

        def get_success_message(self, context):
            return f"saved: {context.project_dir}"

    monkeypatch.setattr(
        project_save_flow_service,
        "get_save_strategy_for_profile",
        lambda profile, **_kwargs: _FakeStrategy(),
    )
    monkeypatch.setattr(
        project_save_flow_service,
        "get_project_name_from_user",
        lambda _handler, _default_name, **_kwargs: "child_project",
    )
    launch_calls = []
    monkeypatch.setattr(
        project_save_flow_service.code_tool_service,
        "launch_code_tool",
        lambda handler, project_dir, workspace_dir=None, **kwargs: launch_calls.append(
            (project_dir, workspace_dir)
        ),
    )
    context_calls = []
    context_policy_calls = []

    def send_context(handler, project_dir, project_json_path, guide_path=None,
                     workspace_dir=None, *, explicit_request=False,
                     auto_generate=None, objective=None):
        context_calls.append((project_dir, project_json_path, guide_path, workspace_dir))
        context_policy_calls.append((explicit_request, auto_generate, objective))

    monkeypatch.setattr(
        project_save_flow_service.code_tool_service,
        "send_code_context",
        send_context,
    )

    class _DummyMainWindow:
        def __init__(self):
            self.canvas_controller = controller
            self.settings_manager = controller.main_window_logic.settings_manager
            self.selection_manager = SimpleNamespace(
                get_all_elements_flat=lambda: [element]
            )
            self.status_message = ""
            self.diagnostics_text = ""
            self.diagnostics_status = ""
            self.diagnostics_issue_count = None
            self.info_panel_controller = SimpleNamespace(
                update_project_diagnostics=self._update_project_diagnostics
            )
            self.cleaned = False
            self.project_state = ProjectStateRecorder()

        def update_status_bar(self, message: str):
            self.status_message = message

        def _update_project_diagnostics(
            self,
            text: str,
            *,
            status: str = "empty",
            issue_count: int = 0,
            show: bool = False,
        ):
            self.diagnostics_text = text
            self.diagnostics_status = status
            self.diagnostics_issue_count = issue_count

        def mark_clean(self):
            self.cleaned = True

        def refresh_project_identity(self):
            return None

    class _DummyHandler:
        def __init__(self):
            self.main_window_ref = _DummyMainWindow()
            self._save_profile = {
                "project_target_by_mode": _project_targets(),
                "code_tool_mode": "codex_vscode",
                "open_code_tool_after_save": True,
                "save_scope": SAVE_SCOPE_SUBPROJECT,
            }
            self.last_exported_script_path = None

        def _validate_elements(self):
            return True

        def _current_program_mode(self):
            return "gui_automation"

        def get_save_profile(self):
            return self._save_profile

        def refresh_save_profile_ui(self):
            return None

    handler = _DummyHandler()

    assert project_save_flow_service.save_with_current_profile(
        handler,
        default_project_dir=str(workspace_tmp_path),
    )

    subproject_dir = root_project_dir / "child_project"
    expected_json = subproject_dir / "child_project.json"
    expected_source_json = (
        subproject_dir / "SCREPH_SOURCE_PROJECT" / "child_project.json"
    )
    assert not (subproject_dir / "child_project.for_ai_agent.json").exists()
    assert launch_calls == []
    assert context_calls == [
        (
            str(subproject_dir),
                str(expected_source_json),
            str(subproject_dir / "AGENT_INSTRUCTIONS.md"),
            str(root_project_dir),
        )
    ]
    assert len(context_policy_calls) == 1
    explicit_request, auto_generate, objective = context_policy_calls[0]
    assert (explicit_request, auto_generate) == (False, True)
    assert "platform_target.active" in objective
    assert json.loads(objective.rsplit("\n", 1)[1]) == {
        "mode": "gui_automation", "context": "default",
        "platform_id": "screph_automate", "title": "Screph Automation",
    }
    assert len(prepared_python_environment) == 1
    assert prepared_python_environment[0]["profile"] == get_default_save_profile().result_project.python_environment
    assert (
        handler.main_window_ref.canvas_controller.current_project_file_path
        == str(subproject_dir / "child_project.json")
    )


def test_project_diagnostics_summary_aggregates_all_save_reports():
    summary = project_diagnostics_service.build_save_diagnostics_summary(
        {
            "source_images_write_report": {"status": "ok"},
            "domain_write_report": {"status": "ok"},
            "feature_validation_report": {
                "status": "warning",
                "issue_count": 1,
                "feature_issues": [
                    {
                        "severity": "warning",
                        "code": "feature_display_id_missing",
                        "feature_id": "feat",
                    }
                ],
            },
            "artifact_validation_report": {
                "status": "partial",
                "warnings": [{"message": "missing preview"}],
                "absolute_paths": [
                    {
                        "owner": "regions[region:absolute].image_path",
                        "path": "C:/tmp/source.png",
                    }
                ],
                "schema_errors": [
                    {"owner": "root.cv_result_manifest_path", "error": "bad"}
                ],
                "consistency_errors": [
                    {"owner": "result_manifest.cv_runs[run]", "error": "dangling"}
                ],
                "coordinate_errors": [
                    {
                        "owner": "source_images[0].coordinate_contract",
                        "error": "missing",
                    }
                ],
                "asset_state_errors": [
                    {"owner": "image_features[feat].assets[0]", "error": "stale"}
                ],
            },
        }
    )

    assert summary["status"] == "partial"
    assert summary["issue_count"] == 7
    assert (
        project_diagnostics_service.build_status_message("saved", summary)
        == "saved · Диагностика: partial, issues=7"
    )
    diagnostics_text = project_diagnostics_service.build_save_diagnostics_text(
        {
            "feature_validation_report": {
                "status": "warning",
                "issue_count": 1,
                "feature_issues": [
                    {
                        "severity": "warning",
                        "code": "feature_display_id_missing",
                        "feature_id": "feat",
                    }
                ],
            },
            "artifact_validation_report": {
                "status": "partial",
                "absolute_paths": [
                    {
                        "owner": "regions[region:absolute].image_path",
                        "path": "C:/tmp/source.png",
                    }
                ],
                "schema_errors": [
                    {"owner": "root.cv_result_manifest_path", "error": "bad"}
                ],
                "consistency_errors": [
                    {"owner": "result_manifest.cv_runs[run]", "error": "dangling"}
                ],
                "coordinate_errors": [
                    {
                        "owner": "source_images[0].coordinate_contract",
                        "error": "missing",
                    }
                ],
                "asset_state_errors": [
                    {"owner": "image_features[feat].assets[0]", "error": "stale"}
                ],
            }
        }
    )
    assert "absolute paths" in diagnostics_text
    assert "schema errors" in diagnostics_text
    assert "consistency errors" in diagnostics_text
    assert "coordinate errors" in diagnostics_text
    assert "asset state errors" in diagnostics_text
    assert "feature issues" in diagnostics_text
    assert "feature_display_id_missing" in diagnostics_text
    assert "regions[region:absolute].image_path" in diagnostics_text
    assert DiagnosticsSummary.from_reports(
        [
            {"status": "ok"},
            {"status": "partial", "warnings": [{"message": "missing preview"}]},
        ]
    ).to_dict() == {
        "status": "partial",
        "issue_count": 1,
        "reports_count": 2,
    }


def test_artifact_validation_report_model_keeps_json_contract():
    report = ArtifactValidationReport(
        artifacts_checked=3,
        hashes_checked=1,
        paths_checked=2,
        missing_artifacts=[{"owner": "image_features[feat].assets[0]"}],
        hash_mismatches=[{"owner": "source_images[0]"}],
        read_errors=[{"owner": "result_manifest", "error": "blocked"}],
        schema_errors=[{"owner": "root.cv_result_manifest_path", "error": "bad"}],
        consistency_errors=[
            {"owner": "result_manifest.cv_runs[run]", "error": "dangling"}
        ],
        coordinate_errors=[
            {"owner": "source_images[0].coordinate_contract", "error": "missing"}
        ],
        asset_state_errors=[
            {"owner": "image_features[feat].assets[0]", "error": "stale"}
        ],
    ).to_dict()

    assert report["status"] == "partial"
    assert report["missing_artifacts_count"] == 1
    assert report["hash_mismatches_count"] == 1
    assert report["read_errors_count"] == 1
    assert report["schema_errors_count"] == 1
    assert report["consistency_errors_count"] == 1
    assert report["coordinate_errors_count"] == 1
    assert report["asset_state_errors_count"] == 1
    assert report["artifacts_checked"] == 3


def test_artifact_validation_rejects_legacy_feature_asset_fields(
    workspace_tmp_path: Path,
):
    artifact_root = workspace_tmp_path / "project_artifacts"
    artifact_root.mkdir()
    validator = ArtifactIndexValidator(
        project_dir=str(workspace_tmp_path),
        artifact_dir_name="project_artifacts",
        artifact_store=ArtifactStore(artifact_root),
    )

    report = validator.validate_project_payload(
        {
            "image_features": [
                {
                    "id": "feat_legacy",
                    "kind": "pattern",
                    "asset_ref": "features/feat_legacy/source_crop.png",
                    "asset_meta": {
                        "crop": {
                            "ref": "features/feat_legacy/source_crop.png",
                        }
                    },
                }
            ]
        }
    )

    error_kinds = {
        error["kind"]
        for error in report["consistency_errors"]
    }
    assert report["status"] == "partial"
    assert "legacy_feature_asset_fields" in error_kinds
    assert "feature_assets_envelope_missing" in error_kinds


def test_artifact_validation_requires_image_series_asset_envelope(
    workspace_tmp_path: Path,
):
    artifact_root = workspace_tmp_path / "project_artifacts"
    artifact_root.mkdir()
    validator = ArtifactIndexValidator(
        project_dir=str(workspace_tmp_path),
        artifact_dir_name="project_artifacts",
        artifact_store=ArtifactStore(artifact_root),
    )

    report = validator.validate_project_payload(
        {
            "artifact_root": "project_artifacts",
            "gui_elements": [
                {
                    "id": "1",
                    "image_series": [
                        {
                            "image_path": (
                                "project_artifacts/elements/1/view.png"
                            ),
                            "artifact_ref": "elements/1/view.png",
                        },
                        {
                            "image_path": (
                                "project_artifacts/elements/1/other.png"
                            ),
                            "artifact_ref": "elements/1/other.png",
                            "assets": [
                                {
                                    "kind": "element_view",
                                    "ref": "elements/1/not-other.png",
                                }
                            ],
                        },
                    ],
                }
            ],
        }
    )

    error_kinds = {
        error["kind"]
        for error in report["consistency_errors"]
    }
    assert report["status"] == "partial"
    assert "legacy_image_series_artifact_ref" in error_kinds
    assert "image_series_assets_envelope_missing" in error_kinds
    assert "image_series_artifact_asset_missing" in error_kinds


def test_project_open_diagnostics_combines_load_and_saved_project_summary():
    summary = project_diagnostics_service.build_project_open_diagnostics_summary(
        {"status": "ok"},
        {
            "save_diagnostics_summary": {
                "status": "partial",
                "issue_count": 2,
                "reports_count": 4,
            },
        },
    )
    text = project_diagnostics_service.build_project_open_diagnostics_text(
        {"status": "ok"},
        {
            "save_diagnostics_summary": {
                "status": "partial",
                "issue_count": 2,
                "reports_count": 4,
            },
        },
    )

    assert summary["status"] == "partial"
    assert summary["issue_count"] == 2
    assert "Диагностика загрузки" in text
    assert "Диагностика сохранения проекта" in text
    assert "Saved summary: partial, issues=2" in text


def test_project_file_load_flow_shows_saved_project_diagnostics(monkeypatch, tmp_path):
    monkeypatch.setattr(
        "screen_selector.selector.project_io.history_store.default_project_history_path",
        lambda: tmp_path / "recent.json",
    )
    project_path = tmp_path / "loaded_project.json"
    project_path.write_text("{}", encoding="utf-8")

    class _DummyDataManager:
        def get_current_load_report(self):
            return {"status": "ok"}

        def get_auto_save_filepath(self):
            return str(tmp_path / "autosave" / "auto_save_project.json")

        def get_current_save_diagnostics(self):
            return {
                "save_diagnostics_summary": {
                    "status": "partial",
                    "issue_count": 3,
                    "reports_count": 4,
                }
            }

    class _DummyCanvasController:
        def __init__(self):
            self.current_project_name = "Loaded project"
            self.data_manager = _DummyDataManager()
            self.loaded_path = ""

        def load_project(self, path: str):
            self.loaded_path = path
            return True

    class _DummyMainWindow:
        def __init__(self):
            self.canvas_controller = _DummyCanvasController()
            self.status_message = ""
            self.diagnostics_text = ""
            self.diagnostics_status = ""
            self.diagnostics_issue_count = 0
            self.cleaned = False
            self.project_name = ""
            self.selection_manager = SimpleNamespace(get_all_elements_flat=lambda: [])
            self.info_panel_controller = SimpleNamespace(
                update_project_diagnostics=self._update_project_diagnostics
            )

        def _update_project_diagnostics(
            self,
            text: str,
            *,
            status: str = "empty",
            issue_count: int = 0,
            show: bool = False,
        ):
            self.diagnostics_text = text
            self.diagnostics_status = status
            self.diagnostics_issue_count = issue_count

        def update_status_bar(self, message: str):
            self.status_message = message

        def mark_clean(self):
            self.cleaned = True

        def has_unsaved_project_changes(self):
            return False

        def recording_state(self):
            return SimpleNamespace(value="idle")

        def refresh_project_identity(self):
            self.project_name = self.canvas_controller.current_project_name

    handler = SimpleNamespace(main_window_ref=_DummyMainWindow())
    monkeypatch.setattr(
        project_file_service.QFileDialog,
        "getOpenFileName",
        lambda *_args, **_kwargs: (str(project_path), ""),
    )

    project_file_service.load_elements(handler, str(tmp_path))

    assert handler.main_window_ref.canvas_controller.loaded_path == str(project_path)
    assert handler.main_window_ref.cleaned is True
    assert handler.main_window_ref.project_name == "Loaded project"
    assert "Диагностика: partial, issues=3" in handler.main_window_ref.status_message
    assert handler.main_window_ref.diagnostics_status == "partial"
    assert handler.main_window_ref.diagnostics_issue_count == 3
    assert "Диагностика загрузки" in handler.main_window_ref.diagnostics_text
    assert "Saved summary: partial, issues=3" in handler.main_window_ref.diagnostics_text


def test_code_tool_service_reuses_same_profile_backend_during_save(monkeypatch, tmp_path):
    created_backends = []
    open_calls = []
    generation_calls = []

    class _DummyBackend:
        mode = "codegen"
        display_name = "Screph Code"

        def open(self, workspace):
            open_calls.append(str(workspace))
            return True

        def is_enabled(self):
            return True

        def send_generation_request(self, workspace, project_json_path, guide_path,
                                    *, delivery_resources=(), objective=None, auto_generate=None, project_file_policy=None):
            assert delivery_resources == ()
            assert objective is None
            assert auto_generate is True
            assert project_file_policy == {"copy_categories": []}
            generation_calls.append(
                (
                    str(workspace),
                    str(project_json_path) if project_json_path else "",
                    str(guide_path) if guide_path else "",
                )
            )
            return Path(workspace) / ".request.json"

    def _create_backend(mode, settings_manager=None):
        backend = _DummyBackend()
        created_backends.append((mode, settings_manager, backend))
        return backend

    monkeypatch.setattr(code_tool_service, "create_backend", _create_backend)
    monkeypatch.setattr(
        code_tool_service,
        "resolve_project_guide_path",
        lambda project_dir, preferred_path=None: None,
    )

    class _DummyHandler:
        def __init__(self):
            self.main_window_ref = SimpleNamespace(settings_manager=None)

        def get_save_profile(self):
            return {
                "project_target_by_mode": _project_targets(),
                "code_tool_mode": "codegen",
                "open_code_tool_after_save": True,
                "save_scope": "current_project",
            }

        def _show_detailed_dialog(self, *args, **kwargs):
            raise AssertionError("dialog must not be shown")

    handler = _DummyHandler()
    project_dir = tmp_path / "code_tool_reuse_project"
    project_json_path = project_dir / "project.json"

    code_tool_service.launch_code_tool(handler, str(project_dir))
    code_tool_service.send_code_context(
        handler,
        str(project_dir),
        str(project_json_path),
        project_file_policy={"copy_categories": []},
    )

    assert len(created_backends) == 1
    assert open_calls == [str(project_dir)]
    assert generation_calls == [(str(project_dir), str(project_json_path), "")]


def test_code_tool_service_does_not_fallback_to_context_only_backend(
    monkeypatch,
    tmp_path,
):
    context_calls = []

    class _ContextOnlyBackend:
        mode = "codegen"
        display_name = "Context-only backend"

        def is_enabled(self):
            return True

        def send_context(self, workspace, project_json_path, guide_path):
            context_calls.append((workspace, project_json_path, guide_path))
            return Path(workspace) / "context.json"

    monkeypatch.setattr(
        code_tool_service,
        "_resolve_backend",
        lambda handler, *, selection: _ContextOnlyBackend(),
    )
    monkeypatch.setattr(
        code_tool_service,
        "resolve_project_guide_path",
        lambda project_dir, preferred_path=None: None,
    )

    class _Handler:
        def get_save_profile(self):
            return {
                "open_code_tool_after_save": True,
                "code_tool_mode": "codegen",
                "project_target_by_mode": _project_targets(),
                "save_scope": "current_project",
            }

    workspace = tmp_path / "workspace"
    result = code_tool_service.send_code_context(
        _Handler(),
        str(workspace),
        str(workspace / "project.json"),
        project_file_policy={"copy_categories": []},
    )

    assert result.status == "failed"
    assert result.code == "unsupported_target"
    assert context_calls == []


def test_code_tool_service_submits_one_codex_generation_task(monkeypatch, tmp_path):
    generation_calls = []

    class _PairedBackend:
        mode = "codex_vscode"
        display_name = "Codex VS Code"

        def is_enabled(self):
            return True

        def send_generation_request(
            self,
            workspace,
            project_json_path,
            guide_path,
            *, delivery_resources=(), objective=None, auto_generate=None, project_file_policy=None,
        ):
            assert delivery_resources == ()
            assert objective is None
            assert auto_generate is True
            assert project_file_policy == {"copy_categories": []}
            generation_calls.append((workspace, project_json_path, guide_path))
            return Path(workspace) / "generation.json"

        def send_context(self, *args, **kwargs):
            raise AssertionError("generation backend must not use context intent")

    backend = _PairedBackend()
    monkeypatch.setattr(
        code_tool_service,
        "_resolve_backend",
        lambda handler, *, selection: backend,
    )
    monkeypatch.setattr(
        code_tool_service,
        "resolve_project_guide_path",
        lambda project_dir, preferred_path=None: None,
    )

    class _Handler:
        def get_save_profile(self):
            return {
                "open_code_tool_after_save": True,
                "code_tool_mode": "codex_vscode",
                "project_target_by_mode": _project_targets(),
                "save_scope": "current_project",
            }

    workspace = tmp_path / "workspace"
    project = workspace / "project.json"
    code_tool_service.send_code_context(
        _Handler(),
        str(workspace),
        str(project),
        project_file_policy={"copy_categories": []},
    )

    assert generation_calls == [(workspace, project, None)]


def test_code_tool_service_retries_codex_startup_without_duplicate_request(
    monkeypatch,
    tmp_path,
):
    workspace = tmp_path / "workspace"
    project = workspace / "project.json"
    calls = []

    class _AsyncBackend:
        mode = "codex_vscode"
        display_name = "Codex VS Code"

        def is_enabled(self):
            return True

        def send_generation_request(self, workspace, project_json_path, guide_path,
                                    *, delivery_resources=(), objective=None, auto_generate=None, project_file_policy=None):
            assert delivery_resources == ()
            assert objective is None
            assert auto_generate is True
            assert project_file_policy == {"copy_categories": []}
            calls.append((workspace, project_json_path, guide_path))
            if len(calls) == 1:
                error = RuntimeError("bridge is still activating")
                error.code = "adapter_starting"
                raise error
            request_dir = Path(workspace) / "codex_artifacts" / "requests"
            request_dir.mkdir(parents=True, exist_ok=True)
            request_path = request_dir / "generation.json"
            request_path.write_text(
                json.dumps({"kind": "generate_code"}),
                encoding="utf-8",
            )
            return request_path

    backend = _AsyncBackend()
    monkeypatch.setattr(code_tool_service, "_resolve_backend", lambda handler, *, selection: backend)
    monkeypatch.setattr(
        code_tool_service,
        "resolve_project_guide_path",
        lambda project_dir, preferred_path=None: None,
    )

    parent = QWidget()

    class _Handler:
        main_window_ref = parent

        def get_save_profile(self):
            return {
                "open_code_tool_after_save": True,
                "code_tool_mode": "codex_vscode",
                "project_target_by_mode": _project_targets(),
                "save_scope": "current_project",
            }

    handler = _Handler()
    result = code_tool_service.send_code_context(
        handler,
        str(workspace),
        str(project),
        project_file_policy={"copy_categories": []},
    )
    assert result.status == "starting"

    deadline = time.monotonic() + 2.0
    while time.monotonic() < deadline and len(calls) < 2:
        QApplication.processEvents()
        time.sleep(0.03)

    assert len(calls) == 2
    request_files = list((workspace / "codex_artifacts" / "requests").glob("*.json"))
    assert [path.name for path in request_files] == ["generation.json"]


def test_code_tool_service_rejects_input_revision_changed_during_codex_startup(
    monkeypatch,
    tmp_path,
):
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    project = workspace / "project.json"
    project.write_text("revision-1", encoding="utf-8")
    calls = []

    class _AsyncBackend:
        mode = "codex_vscode"
        display_name = "Codex VS Code"

        def is_enabled(self):
            return True

        def send_generation_request(self, workspace, project_json_path, guide_path,
                                    *, delivery_resources=(), objective=None, auto_generate=None, project_file_policy=None):
            assert delivery_resources == ()
            assert objective is None
            assert auto_generate is True
            assert project_file_policy == {"copy_categories": []}
            calls.append(1)
            error = RuntimeError("bridge is still activating")
            error.code = "adapter_starting"
            raise error

    backend = _AsyncBackend()
    monkeypatch.setattr(code_tool_service, "_resolve_backend", lambda handler, *, selection: backend)
    monkeypatch.setattr(
        code_tool_service,
        "resolve_project_guide_path",
        lambda project_dir, preferred_path=None: None,
    )

    parent = QWidget()

    class _Handler:
        main_window_ref = parent

        def get_save_profile(self):
            return {
                "open_code_tool_after_save": True,
                "code_tool_mode": "codex_vscode",
                "project_target_by_mode": _project_targets(),
                "save_scope": "current_project",
            }

    handler = _Handler()
    result = code_tool_service.send_code_context(
        handler,
        str(workspace),
        str(project),
        project_file_policy={"copy_categories": []},
    )
    project.write_text("revision-2", encoding="utf-8")

    deadline = time.monotonic() + 2.0
    while time.monotonic() < deadline and (
        getattr(handler, "_last_code_tool_dispatch_result", None) is None
        or getattr(
            handler._last_code_tool_dispatch_result,
            "code",
            "",
        )
        == "adapter_starting"
    ):
        QApplication.processEvents()
        time.sleep(0.03)

    final = getattr(handler, "_last_code_tool_dispatch_result", None)
    assert result.status == "starting"
    assert calls == [1]
    assert final is not None
    assert final.code == "input_changed"


def test_code_tool_service_uses_host_settings_without_profile():
    class _Settings:
        def __init__(self):
            self.calls = []

        def get_setting(self, key, default=None, expected_type=None):
            self.calls.append((key, default, expected_type))
            return "codegen"

    settings = _Settings()
    handler = SimpleNamespace(main_window_ref=SimpleNamespace(settings_manager=settings))

    assert code_tool_service._get_configured_code_tool_mode(handler) == "codegen"
    assert settings.calls == [("code.mode", "pearai", str)]


@pytest.mark.parametrize("explicit", [True, False])
def test_code_tool_service_stops_on_unreadable_mode_without_profile(monkeypatch, tmp_path, explicit):
    calls = []

    def read(key, default=None, expected_type=None):
        calls.append((key, expected_type))
        if expected_type is not None:
            raise TypeError("setting conversion failed")
        return "pearai"

    handler = SimpleNamespace(
        main_window_ref=SimpleNamespace(settings_manager=SimpleNamespace(get_setting=read))
    )
    monkeypatch.setattr(
        code_tool_service, "create_backend", lambda *a, **kw: pytest.fail("unexpected backend")
    )
    result = code_tool_service.send_code_context(
        handler, str(tmp_path), "", explicit_request=explicit
    )
    assert (result.status, result.code) == ("failed", "backend_unavailable")
    assert calls == [("code.mode", str)]
    calls.clear()
    code_tool_service.launch_code_tool(handler, str(tmp_path))
    assert calls == [("code.mode", str)]


@pytest.mark.parametrize("source", ["profile", "host", "broken_profile", "invalid_profile"])
def test_code_tool_service_resolves_one_target_and_never_switches_after_failure(
    source, monkeypatch, tmp_path,
):
    reads = []
    attempted = []

    def profile():
        reads.append("profile")
        if source == "broken_profile":
            raise RuntimeError("unavailable profile")
        if source == "invalid_profile":
            return {"code_tool_mode": "codex_vscode"}
        return SaveProfile(code_tool_mode="codex_vscode" if len(reads) == 1 else "pearai")

    def setting(key, default, expected_type):
        reads.append(key)
        assert expected_type is str
        return "codex_vscode" if len(reads) == 1 else "pearai"

    handler = SimpleNamespace(
        main_window_ref=SimpleNamespace(settings_manager=SimpleNamespace(get_setting=setting)),
        _code_interaction_manager=SimpleNamespace(
            get_backend=lambda: pytest.fail("unexpected manager fallback")
        ),
    )
    if source != "host":
        handler.get_save_profile = profile

    def unavailable(mode, *, settings_manager):
        attempted.append(mode)
        return None

    monkeypatch.setattr(code_tool_service, "create_backend", unavailable)
    result = code_tool_service.send_code_context(handler, str(tmp_path), "", explicit_request=True)
    assert (result.status, result.code) == ("failed", "backend_unavailable")
    assert reads == ["code.mode" if source == "host" else "profile"]
    assert attempted == (["codex_vscode"] if source in {"profile", "host"} else [])


def test_code_tool_service_defaults_without_host_settings_or_profile():
    handler = SimpleNamespace(main_window_ref=SimpleNamespace(settings_manager=None))

    assert code_tool_service._get_configured_code_tool_mode(handler) == "pearai"


def test_code_agent_autostart_is_independent_strict_persisted_flag():
    from screen_selector.selector.application.save_profile_service import normalize_save_profile
    profile = get_default_save_profile()
    assert profile.open_code_tool_after_save is False
    assert profile.auto_start_code_agent is True
    saved = save_profile_to_settings_dict(profile)
    saved.update(open_code_tool_after_save=True, auto_start_code_agent=False)
    restored = normalize_save_profile(saved)
    assert restored.open_code_tool_after_save is True
    assert restored.auto_start_code_agent is False
    assert save_profile_to_settings_dict(restored)["auto_start_code_agent"] is False
    with pytest.raises(ValueError, match="boolean"):
        normalize_save_profile({**saved, "auto_start_code_agent": "false"})
