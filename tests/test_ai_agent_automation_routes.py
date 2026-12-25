from __future__ import annotations
from tests.platform_action_helpers import apply_previewed

import json
from pathlib import Path
from types import SimpleNamespace

from ai_agent import AIAgentRuntime, ActionRequest, AgentContextSnapshot
from ai_agent.adapters import automation_runtime as automation_adapter_module
from ai_agent.adapters.automation_runtime import AutomationRuntimeAgentAdapter
from ai_agent.contracts import ActionStatus
from runtime.dependencies.state_store import (
    RuntimeDependencyComponentState,
    RuntimeDependencySnapshot,
)


from tests.settings_test_double import MutableSettingsTestDouble

class _FakeSettingsManager(MutableSettingsTestDouble):
    def __init__(self, values=None):
        self.values = {"ai_agent.enabled": True, **dict(values or {})}

    def get_setting(self, key, default=None, expected_type=None):
        value = self.values.get(key, default)
        if expected_type is not None and value is not None:
            return expected_type(value)
        return value


class _FakeAutomationManagerController:
    def __init__(self):
        self.open_calls = []
        self.start_calls = []
        self.prepare_calls = []

    def open_manager(self, *, host_main_window, script_path):
        window = SimpleNamespace(script_path=str(script_path))
        self.open_calls.append((host_main_window, Path(script_path), window))
        return window

    def start_replay(self, window, *, recording_path=""):
        self.start_calls.append(
            {"window": window, "recording_path": str(recording_path or "")}
        )

    def prepare_recorded_replay(self, window, *, recording_path, loop):
        self.prepare_calls.append(
            {
                "window": window,
                "recording_path": str(recording_path or ""),
                "loop": bool(loop),
            }
        )


def _write_automation_project(
    tmp_path,
    *,
    name="demo_project",
    with_script=True,
    valid=True,
):
    project_path = tmp_path / f"{name}.json"
    payload = {
        "coordinate_contract": {
            "space": "screen_physical_px",
            "units": "px",
            "origin": "top_left",
        },
        "gui_elements": [
            {
                "id": "button",
                "display_id": "1",
                "bounding_box": {"x1": 10, "y1": 20, "width": 30, "height": 40},
                "image_series": [],
            }
        ],
    }
    if not valid:
        payload.pop("gui_elements", None)
    project_path.write_text(json.dumps(payload), encoding="utf-8")
    script_path = project_path.with_name("main.py")
    if with_script:
        script_path.write_text("print('demo')\n", encoding="utf-8")
    return project_path, script_path


def test_runtime_routes_automation_read_only_diagnostics(tmp_path, monkeypatch):
    project_path, script_path = _write_automation_project(tmp_path)
    settings_path = tmp_path / "input_emulation_settings.json"
    avrdude_path = tmp_path / "avrdude.exe"
    hex_path = tmp_path / "firmware.hex"
    avrdude_path.write_text("exe", encoding="utf-8")
    hex_path.write_text("hex", encoding="utf-8")

    class _MouseSnapshot:
        pointer_speed = 10
        threshold1 = 0
        threshold2 = 0
        acceleration_level = 0
        snap_to_default_button = False
        mouse_trails = 1
        swapped_buttons = False

    class _TextWidget:
        def __init__(self, text):
            self._text = text

        def text(self):
            return self._text

    class _ProgressWidget:
        def value(self):
            return 65

    class _ListItem:
        def __init__(self, text):
            self._text = text

        def text(self):
            return self._text

    class _ListWidget:
        def __init__(self, items):
            self._items = [_ListItem(item) for item in items]

        def count(self):
            return len(self._items)

        def item(self, index):
            return self._items[index]

    class _LogPanel:
        def toPlainText(self):
            return "start\nstep 1\nstep 2\n"

    monkeypatch.setattr(
        automation_adapter_module,
        "load_input_emulation_settings",
        lambda allow_missing=False: {
            "port": "COM7",
            "active_monitor": "all",
            "baud_rate": 115200,
            "typing_speed": 1.0,
            "mouse_move_duration": 1.0,
            "avrdude_path": str(avrdude_path),
            "hex_file_path": str(hex_path),
        },
        raising=False,
    )
    monkeypatch.setattr(
        automation_adapter_module,
        "settings_file_path",
        lambda: settings_path,
        raising=False,
    )
    monkeypatch.setattr(
        automation_adapter_module,
        "read_current_settings",
        lambda: _MouseSnapshot(),
        raising=False,
    )
    manager_window = SimpleNamespace(
        script_path_edit=_TextWidget("C:/tmp/main.py"),
        status_label=_TextWidget("Работает"),
        progress_bar=_ProgressWidget(),
        actions_list=_ListWidget(["click button", "type text"]),
        log_panel=_LogPanel(),
    )
    host_main_window = SimpleNamespace(_automation_manager_window=manager_window)
    adapter = AutomationRuntimeAgentAdapter(
        settings_manager=_FakeSettingsManager(),
        host_main_window=host_main_window,
    )
    adapter._input_settings_loader = automation_adapter_module.load_input_emulation_settings
    adapter._input_settings_path = automation_adapter_module.settings_file_path
    adapter._mouse_settings_reader = automation_adapter_module.read_current_settings
    adapter._runtime_dependency_service = SimpleNamespace(
        load_snapshot=lambda: RuntimeDependencySnapshot(
            components=(
                RuntimeDependencyComponentState(
                    id="script.runtime",
                    title="Script runtime",
                    group="script",
                    feature_gate="automation_runtime",
                    selected_source="local",
                    effective_source="local",
                    status="valid",
                    local_status="valid",
                    global_status="unknown",
                    path=str(tmp_path / "python.exe"),
                ),
            )
        )
    )
    runtime = AIAgentRuntime(settings_manager=_FakeSettingsManager())
    runtime.action_router.adapters["automation_runtime"] = adapter
    context = AgentContextSnapshot(
        source="automation",
        competence="automation_runtime",
        project_path=str(project_path),
        metadata={"script_path": str(script_path)},
    )

    readiness = runtime.accept_user_task(
        "объясни readiness automation проекта",
        source="automation",
        context=context,
    )
    validate = runtime.accept_user_task(
        "проверь automation проект",
        source="automation",
        context=context,
    )
    contract = runtime.accept_user_task(
        "объясни coordinate contract automation",
        source="automation",
        context=context,
    )
    input_backend = runtime.accept_user_task(
        "объясни input backend automation",
        source="automation",
        context=context,
    )
    evt_trace = runtime.accept_user_task(
        "покажи evt trace automation",
        source="automation",
        context=context,
    )
    execution = runtime.accept_user_task(
        "объясни готовность запуска automation script",
        source="automation",
        context=context,
    )

    assert readiness.diagnostics["code"] == "agent.automation.explain_project_readiness"
    assert readiness.diagnostics["status"] == "preview"
    assert "Automation project readiness" in readiness.answer
    assert validate.diagnostics["code"] == "agent.automation.validate_project"
    assert validate.diagnostics["status"] == "preview"
    assert "validation" in validate.answer.lower()
    assert contract.diagnostics["code"] == "agent.automation.explain_coordinate_contract"
    assert contract.diagnostics["status"] == "preview"
    assert "coordinate contract" in contract.answer.lower()
    assert input_backend.diagnostics["code"] == "agent.automation.explain_input_backend"
    assert input_backend.diagnostics["status"] == "preview"
    assert "input backend" in input_backend.answer.lower()
    assert evt_trace.diagnostics["code"] == "agent.automation.summarize_evt_trace"
    assert evt_trace.diagnostics["status"] == "preview"
    assert "evt trace" in evt_trace.answer.lower()
    assert execution.diagnostics["code"] == "agent.automation.explain_execution_readiness"
    assert execution.diagnostics["status"] == "preview"
    assert "execution readiness" in execution.answer.lower()


def test_runtime_routes_automation_proposed_actions(tmp_path):
    project_path, _script_path = _write_automation_project(tmp_path)
    recording_dir = tmp_path / "recording"
    recording_dir.mkdir()
    (recording_dir / "frame_001.png").write_bytes(b"fake")
    runtime = AIAgentRuntime(
        settings_manager=_FakeSettingsManager(
            {"ai_agent.policy.automation_execution_enabled": True}
        )
    )
    adapter = AutomationRuntimeAgentAdapter(
        settings_manager=runtime.settings_manager,
        host_main_window=SimpleNamespace(),
        manager_controller=_FakeAutomationManagerController(),
    )
    adapter._input_settings_loader = lambda allow_missing=False: {
        "port": "COM7",
        "active_monitor": "all",
        "baud_rate": 115200,
        "typing_speed": 1.0,
        "mouse_move_duration": 1.0,
        "avrdude_path": "",
        "hex_file_path": "",
    }
    adapter._input_settings_path = lambda: tmp_path / "input_settings.json"
    adapter._available_ports = lambda: [
        {
            "port": "COM7",
            "description": "Arduino Leonardo",
            "manufacturer": "Arduino",
            "serial": "A1",
        }
    ]
    runtime.action_router.adapters["automation_runtime"] = adapter
    context = AgentContextSnapshot(
        source="automation",
        competence="automation_runtime",
        project_path=str(project_path),
        metadata={"recording_path": str(recording_dir)},
    )

    device = runtime.accept_user_task(
        "проверь input device automation",
        source="automation",
        context=context,
    )
    replay = runtime.accept_user_task(
        "подготовь recorded replay automation",
        source="automation",
        context=context,
    )
    draft = runtime.accept_user_task(
        "подготовь automation script draft",
        source="automation",
        context=context,
    )
    repro = runtime.accept_user_task(
        "подготовь repro context bundle automation",
        source="automation",
        context=context,
    )
    run = runtime.accept_user_task(
        "запусти automation replay",
        source="automation",
        context=context,
    )
    manager = runtime.accept_user_task(
        "открой automation manager",
        source="automation",
        context=context,
    )

    assert device.diagnostics["code"] == "agent.automation.test_input_device_suggested"
    assert device.proposed_actions[0].kind == "automation.test_input_device"
    assert replay.diagnostics["code"] == "agent.automation.prepare_recorded_replay_suggested"
    assert replay.proposed_actions[0].kind == "automation.prepare_recorded_replay"
    assert draft.diagnostics["code"] == "agent.automation.create_script_draft_suggested"
    assert draft.proposed_actions[0].kind == "automation.create_script_draft"
    assert repro.diagnostics["code"] == "agent.automation.export_repro_context_suggested"
    assert repro.proposed_actions[0].kind == "automation.export_repro_context"
    assert run.diagnostics["code"] == "agent.automation.run_replay_suggested"
    assert run.proposed_actions[0].kind == "automation.run_replay"
    assert manager.diagnostics["code"] == "agent.automation.open_manager_with_project_suggested"
    assert manager.proposed_actions[0].kind == "automation.open_manager_with_project"
    assert manager.proposed_actions[0].input_payload == {
        "project_path": str(project_path),
    }


def test_automation_open_manager_with_project_uses_controller(tmp_path):
    project_path, script_path = _write_automation_project(tmp_path)
    manager = _FakeAutomationManagerController()
    host_main_window = SimpleNamespace()
    runtime = AIAgentRuntime(settings_manager=_FakeSettingsManager())
    runtime.action_router.adapters["automation_runtime"] = AutomationRuntimeAgentAdapter(
        settings_manager=runtime.settings_manager,
        host_main_window=host_main_window,
        manager_controller=manager,
    )

    result = apply_previewed(runtime,
        ActionRequest(
            kind="automation.open_manager_with_project",
            input_payload={"project_path": str(project_path)},
        )
    )

    assert result.status is ActionStatus.APPLIED
    assert manager.open_calls[0][0] is host_main_window
    assert manager.open_calls[0][1] == script_path
    assert result.output_payload["manager_opened"] is True


def test_automation_export_repro_context_materializes_bundle(tmp_path):
    project_path, _script_path = _write_automation_project(tmp_path)
    recording_dir = tmp_path / "recording"
    recording_dir.mkdir()
    (recording_dir / "frame_001.png").write_bytes(b"fake")

    class _TextWidget:
        def __init__(self, text):
            self._text = text

        def text(self):
            return self._text

    class _ProgressWidget:
        def value(self):
            return 20

    class _ListItem:
        def __init__(self, text):
            self._text = text

        def text(self):
            return self._text

    class _ListWidget:
        def __init__(self, items):
            self._items = [_ListItem(item) for item in items]

        def count(self):
            return len(self._items)

        def item(self, index):
            return self._items[index]

    class _LogPanel:
        def toPlainText(self):
            return "line 1\nline 2\n"

    manager_window = SimpleNamespace(
        script_path_edit=_TextWidget(str(project_path.with_name("main.py"))),
        status_label=_TextWidget("Idle"),
        progress_bar=_ProgressWidget(),
        actions_list=_ListWidget(["prepare"]),
        log_panel=_LogPanel(),
        recording_path_edit=_TextWidget(str(recording_dir)),
    )
    adapter = AutomationRuntimeAgentAdapter(
        settings_manager=_FakeSettingsManager(),
        host_main_window=SimpleNamespace(_automation_manager_window=manager_window),
    )
    adapter._input_settings_loader = lambda allow_missing=False: {
        "port": "COM4",
        "active_monitor": "primary",
        "baud_rate": 115200,
        "avrdude_path": "",
        "hex_file_path": "",
    }
    adapter._input_settings_path = lambda: tmp_path / "input_settings.json"
    adapter._mouse_settings_reader = lambda: None
    runtime = AIAgentRuntime(settings_manager=_FakeSettingsManager())
    runtime.action_router.adapters["automation_runtime"] = adapter

    preview = runtime.preview_action(
        ActionRequest(
            kind="automation.export_repro_context",
            input_payload={"project_path": str(project_path)},
        )
    )
    applied = apply_previewed(runtime,
        ActionRequest(
            kind="automation.export_repro_context",
            input_payload={"project_path": str(project_path)},
            confirmed=True,
        )
    )

    assert preview.status is ActionStatus.PREVIEW
    assert preview.requires_confirmation is True
    assert preview.preview_payload["context_summary"]["has_recording_context"] is True
    assert preview.preview_payload["context_summary"]["has_evt_trace"] is True
    assert preview.preview_payload["context_summary"]["has_input_backend"] is True
    assert applied.status is ActionStatus.APPLIED
    bundle_dir = Path(applied.output_payload["bundle_dir"])
    assert bundle_dir.is_dir()
    assert (bundle_dir / "project.json").is_file()
    assert (bundle_dir / "main.py").is_file()
    assert (bundle_dir / "agent_automation_repro_manifest.json").is_file()
    assert (bundle_dir / "input_backend.json").is_file()
    assert (bundle_dir / "evt_trace.json").is_file()
    assert (bundle_dir / "recorded_replay.json").is_file()
    assert applied.output_payload["context_summary"]["created_file_count"] >= 6
