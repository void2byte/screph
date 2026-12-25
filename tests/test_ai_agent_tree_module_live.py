from __future__ import annotations

import os
from pathlib import Path
from types import SimpleNamespace

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtGui import QPixmap

from ai_agent import AIAgentRuntime, ActionRequest
from ai_agent.contracts import ActionStatus
from screen_selector.selector.application.undo.project_undo_service import ProjectUndoService


from tests.platform_action_helpers import apply_previewed
from tests.settings_test_double import MutableSettingsTestDouble
from tests.test_selector_canvas_selection_area_multi_selection import _make_controller

class _FakeSettingsManager(MutableSettingsTestDouble):
    def __init__(self, values=None):
        self.values = {"ai_agent.enabled": True, "ai_agent.workspace.enabled": True, **dict(values or {})}

    def get_setting(self, key, default=None, expected_type=None):
        value = self.values.get(key, default)
        if expected_type is not None and value is not None:
            return expected_type(value)
        return value


def _make_tree_module_canvas(tmp_path: Path):
    # The approval is bound to the Canvas revision, so its real owner is needed.
    canvas, view, root, _feature = _make_controller()
    canvas.main_window_logic.project_undo_service = ProjectUndoService(project_generation=0)
    canvas.image_source = QPixmap(100, 100)
    canvas.data_manager = SimpleNamespace(trigger_auto_save=lambda: None)

    project_json = tmp_path / "demo_project.json"
    project_json.write_text('{"json_role":"selector_project"}', encoding="utf-8")
    module_dir = tmp_path / "artifacts" / "modules" / "login_form"
    module_dir.mkdir(parents=True)
    module_json = module_dir / "module.json"
    module_json.write_text('{"json_role":"tree_module"}', encoding="utf-8")
    class_file = module_dir / "LoginForm.py"
    class_file.write_text("class LoginForm:\n    pass\n", encoding="utf-8")
    canvas.current_project_file_path = str(project_json)
    canvas.tree_modules_registry = [
        {
            "module_id": "module_login_form",
            "root_element_id": root.id,
            "module_slug": "login_form",
            "name": "Login Form",
            "class_name": "LoginForm",
            "freshness": "stale",
            "asset_mode": "refs_only",
            "module_json_ref": "artifacts/modules/login_form/module.json",
            "class_file_ref": "artifacts/modules/login_form/LoginForm.py",
            "module_dir": "artifacts/modules/login_form",
        }
    ]
    return canvas, view, root, project_json, module_json


def test_tree_module_refresh_apply_routes_through_service(monkeypatch, qtbot, tmp_path):
    runtime = AIAgentRuntime(settings_manager=_FakeSettingsManager())
    canvas, view, root, project_json, module_json = _make_tree_module_canvas(tmp_path)
    qtbot.addWidget(view)

    class _FakeTreeModuleService:
        def __init__(self, *, main_window, canvas_controller, data_manager):
            self.canvas_controller = canvas_controller

        def create_or_update_module(
            self,
            *,
            root_element_id,
            name,
            class_name,
            description="",
            asset_mode="refs_only",
        ):
            assert root_element_id == root.id
            assert name == "Login Form"
            assert class_name == "LoginForm"
            assert description == ""
            assert asset_mode == "refs_only"
            updated = dict(self.canvas_controller.tree_modules_registry[0])
            updated["freshness"] = "fresh"
            return SimpleNamespace(
                ok=True,
                module_id=updated["module_id"],
                module_slug=updated["module_slug"],
                module_json_path=str(module_json.resolve()),
                module_json_ref=updated["module_json_ref"],
                registry_entry=updated,
            )

    monkeypatch.setattr(
        "screen_selector.selector.application.tree_module_service.TreeModuleService",
        _FakeTreeModuleService,
    )
    runtime.attach("canvas", canvas)

    result = apply_previewed(runtime,
        ActionRequest(
            kind="tree_module.refresh",
            input_payload={"module_id": "module_login_form"},
            confirmed=True,
        )
    )

    assert result.status is ActionStatus.APPLIED
    assert result.output_payload["context_summary"]["project_json_path"] == str(
        project_json
    )
    assert result.output_payload["context_summary"]["freshness"] == "fresh"
    assert result.output_payload["write_result"]["module_json_path"] == str(
        module_json.resolve()
    )
