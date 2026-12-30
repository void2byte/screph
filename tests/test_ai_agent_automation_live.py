from __future__ import annotations

from contextlib import contextmanager
from pathlib import Path
import runpy
import sys
from types import SimpleNamespace

import pytest

from ai_agent import AIAgentRuntime, ActionRequest
from ai_agent.adapters import automation_runtime as automation_adapter_module
from ai_agent.adapters.automation_runtime import AutomationRuntimeAgentAdapter
from ai_agent.contracts import ActionStatus
from runtime.dependencies.state_store import (
    RuntimeDependencyComponentState,
    RuntimeDependencySnapshot,
)
from tests.platform_action_helpers import apply_previewed
from tests.test_ai_agent_automation_routes import (
    _FakeAutomationManagerController,
    _FakeSettingsManager,
    _write_automation_project,
)


def test_automation_explain_project_readiness_summarizes_project(tmp_path):
    project_path, _script_path = _write_automation_project(tmp_path)
    runtime = AIAgentRuntime(settings_manager=_FakeSettingsManager())

    result = runtime.preview_action(
        ActionRequest(
            kind="automation.explain_project_readiness",
            input_payload={"project_path": str(project_path)},
        )
    )

    assert result.status is ActionStatus.PREVIEW
    assert result.preview_payload["is_valid"] is True
    assert result.preview_payload["context_summary"]["element_count"] == 1
    assert result.preview_payload["context_summary"]["coordinate_space"] == (
        "screen_physical_px"
    )


def test_automation_validate_project_reports_invalid_payload(tmp_path):
    project_path, _script_path = _write_automation_project(
        tmp_path,
        name="invalid_project",
        valid=False,
    )
    runtime = AIAgentRuntime(settings_manager=_FakeSettingsManager())

    result = runtime.preview_action(
        ActionRequest(
            kind="automation.validate_project",
            input_payload={"project_path": str(project_path)},
        )
    )

    assert result.status is ActionStatus.PREVIEW
    assert result.preview_payload["is_valid"] is False
    assert result.preview_payload["validation_summary"]["checked"] is True
    assert result.preview_payload["context_summary"]["validated"] is True
    assert result.preview_payload["context_summary"]["error_count"] > 0


def test_automation_explain_coordinate_contract_reports_target_summary(tmp_path):
    project_path, _script_path = _write_automation_project(tmp_path)
    runtime = AIAgentRuntime(settings_manager=_FakeSettingsManager())

    result = runtime.preview_action(
        ActionRequest(
            kind="automation.explain_coordinate_contract",
            input_payload={"project_path": str(project_path)},
        )
    )

    assert result.status is ActionStatus.PREVIEW
    assert result.preview_payload["context_summary"]["coordinate_space"] == (
        "screen_physical_px"
    )
    assert result.preview_payload["context_summary"]["coordinate_units"] == "px"
    assert result.preview_payload["context_summary"]["coordinate_origin"] == "top_left"


def test_automation_explain_input_backend_summarizes_settings(monkeypatch, tmp_path):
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
    runtime = AIAgentRuntime(settings_manager=_FakeSettingsManager())
    adapter = AutomationRuntimeAgentAdapter(settings_manager=runtime.settings_manager)
    adapter._input_settings_loader = automation_adapter_module.load_input_emulation_settings
    adapter._input_settings_path = automation_adapter_module.settings_file_path
    adapter._mouse_settings_reader = automation_adapter_module.read_current_settings
    runtime.action_router.adapters["automation_runtime"] = adapter

    result = runtime.preview_action(ActionRequest(kind="automation.explain_input_backend"))

    assert result.status is ActionStatus.PREVIEW
    assert result.preview_payload["context_summary"]["port"] == "COM7"
    assert result.preview_payload["context_summary"]["avrdude_exists"] is True
    assert result.preview_payload["context_summary"]["hex_exists"] is True
    assert result.preview_payload["context_summary"]["mouse_settings_available"] is True


def test_automation_summarize_evt_trace_reads_open_manager_state():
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

    manager_window = SimpleNamespace(
        script_path_edit=_TextWidget("C:/tmp/main.py"),
        status_label=_TextWidget("Работает"),
        progress_bar=_ProgressWidget(),
        actions_list=_ListWidget(["click button", "type text"]),
        log_panel=_LogPanel(),
    )
    host_main_window = SimpleNamespace(_automation_manager_window=manager_window)
    runtime = AIAgentRuntime(settings_manager=_FakeSettingsManager())
    runtime.action_router.adapters["automation_runtime"] = (
        AutomationRuntimeAgentAdapter(
            settings_manager=runtime.settings_manager,
            host_main_window=host_main_window,
        )
    )

    result = runtime.preview_action(ActionRequest(kind="automation.summarize_evt_trace"))

    assert result.status is ActionStatus.PREVIEW
    assert result.preview_payload["context_summary"]["status_text"] == "Работает"
    assert result.preview_payload["context_summary"]["action_count"] == 2
    assert result.preview_payload["context_summary"]["last_action"] == "type text"


def test_automation_create_script_draft_previews_and_writes_file(tmp_path):
    project_path, _script_path = _write_automation_project(tmp_path)
    recording_dir = tmp_path / "recording"
    recording_dir.mkdir()
    (recording_dir / "frame_001.png").write_bytes(b"fake")
    draft_path = tmp_path / ".screph_ai_assistant" / "automation_drafts" / "assistant_main.py"
    runtime = AIAgentRuntime(settings_manager=_FakeSettingsManager())

    preview = runtime.preview_action(
        ActionRequest(
            kind="automation.create_script_draft",
            input_payload={
                "project_path": str(project_path),
                "recording_path": str(recording_dir),
                "draft_path": str(draft_path),
            },
        )
    )
    blocked = apply_previewed(runtime,
        ActionRequest(
            kind="automation.create_script_draft",
            input_payload={
                "project_path": str(project_path),
                "recording_path": str(recording_dir),
                "draft_path": str(draft_path),
            },
        )
    )
    applied = apply_previewed(runtime,
        ActionRequest(
            kind="automation.create_script_draft",
            input_payload={
                "project_path": str(project_path),
                "recording_path": str(recording_dir),
                "draft_path": str(draft_path),
            },
            confirmed=True,
        )
    )

    assert preview.status is ActionStatus.PREVIEW
    assert "from automation_runtime import load_project" in preview.preview_payload[
        "draft_text"
    ]
    assert "RECORDED_REPLAY_PATH" in preview.preview_payload["draft_text"]
    assert preview.preview_payload["context_summary"]["has_recording_context"] is True
    assert blocked.status is ActionStatus.BLOCKED
    assert blocked.error_code == "agent.confirmation_required"
    assert applied.status is ActionStatus.APPLIED
    assert draft_path.is_file()
    draft_text = draft_path.read_text(encoding="utf-8")
    assert draft_text == preview.preview_payload["draft_text"]
    assert applied.output_payload["context_summary"]["draft_written"] is True


@pytest.mark.parametrize("scenario", ["desktop", "window", "load failed", "draft failed"])
def test_automation_script_draft_owns_controller_and_binding(tmp_path, monkeypatch, scenario):
    project_path, _ = _write_automation_project(tmp_path, name="user's project")
    payload = {"project_path": str(project_path)}
    if scenario == "desktop":
        recording = tmp_path / "recording.mkv"
        recording.touch()
        payload["recording_path"] = str(recording)
    runtime = AIAgentRuntime(settings_manager=_FakeSettingsManager())
    applied = apply_previewed(runtime, ActionRequest(
        kind="automation.create_script_draft", input_payload=payload, confirmed=True,
    ))
    assert applied.status is ActionStatus.APPLIED
    draft = applied.output_payload["draft_path"]
    events = []
    token = None if scenario == "desktop" else object()

    @contextmanager
    def open_project_window_binding(path):
        assert Path(path) == project_path
        events.append("binding entered")
        try:
            yield token
        finally:
            events.append("binding closed")

    @contextmanager
    def controller():
        events.append("bot entered")
        try:
            yield
        finally:
            events.append("bot closed")

    class Elements:
        def __len__(self):
            events.append("counted")
            if scenario == "draft failed":
                raise RuntimeError("draft failed")
            return 1

    def load_project(path, *, window_binding):
        assert Path(path) == project_path
        assert window_binding is token
        events.append("load")
        if scenario == "load failed":
            raise RuntimeError("load failed")
        return controller(), Elements()

    fake_runtime = SimpleNamespace(
        open_project_window_binding=open_project_window_binding,
        load_project=load_project,
    )
    monkeypatch.setitem(sys.modules, "automation_runtime", fake_runtime)
    if scenario in ("load failed", "draft failed"):
        with pytest.raises(RuntimeError, match=scenario):
            runpy.run_path(draft, run_name="__main__")
    else:
        namespace = runpy.run_path(draft, run_name="__main__")
        if scenario == "desktop":
            assert namespace["RECORDED_REPLAY_PATH"] == recording
    if scenario == "load failed":
        assert events == ["binding entered", "load", "binding closed"]
    else:
        assert events == [
            "binding entered", "load", "bot entered", "counted", "bot closed", "binding closed",
        ]


def test_automation_test_input_device_reports_readiness_after_confirmation(tmp_path):
    settings_path = tmp_path / "input_settings.json"
    avrdude_path = tmp_path / "avrdude.exe"
    hex_path = tmp_path / "firmware.hex"
    avrdude_path.write_text("exe", encoding="utf-8")
    hex_path.write_text("hex", encoding="utf-8")
    runtime = AIAgentRuntime(
        settings_manager=_FakeSettingsManager(
            {"ai_agent.policy.automation_execution_enabled": True}
        )
    )
    adapter = AutomationRuntimeAgentAdapter(
        settings_manager=runtime.settings_manager,
    )
    adapter._input_settings_loader = lambda allow_missing=False: {
        "port": "COM7",
        "active_monitor": "all",
        "baud_rate": 115200,
        "typing_speed": 1.0,
        "mouse_move_duration": 1.0,
        "avrdude_path": str(avrdude_path),
        "hex_file_path": str(hex_path),
    }
    adapter._input_settings_path = lambda: settings_path
    adapter._available_ports = lambda: [
        {
            "port": "COM7",
            "description": "Arduino Leonardo",
            "manufacturer": "Arduino",
            "serial": "A1",
        }
    ]
    runtime.action_router.adapters["automation_runtime"] = adapter

    preview = runtime.preview_action(ActionRequest(kind="automation.test_input_device"))
    blocked = AIAgentRuntime(
        settings_manager=_FakeSettingsManager(
            {"ai_agent.policy.automation_execution_enabled": False}
        )
    ).preview_action(ActionRequest(kind="automation.test_input_device"))
    applied = apply_previewed(runtime,
        ActionRequest(kind="automation.test_input_device", confirmed=True)
    )

    assert preview.status is ActionStatus.PREVIEW
    assert preview.preview_payload["context_summary"]["configured_port_available"] is True
    assert preview.preview_payload["context_summary"]["issue_count"] == 0
    assert blocked.status is ActionStatus.BLOCKED
    assert blocked.error_code == "agent.policy_disabled"
    assert applied.status is ActionStatus.APPLIED
    assert applied.output_payload["context_summary"]["serial_probe_ok"] is None


def test_automation_test_input_device_open_serial_uses_probe(tmp_path):
    settings_path = tmp_path / "input_settings.json"
    runtime = AIAgentRuntime(
        settings_manager=_FakeSettingsManager(
            {"ai_agent.policy.automation_execution_enabled": True}
        )
    )
    adapter = AutomationRuntimeAgentAdapter(
        settings_manager=runtime.settings_manager,
    )
    adapter._input_settings_loader = lambda allow_missing=False: {
        "port": "COM8",
        "active_monitor": "all",
        "baud_rate": 115200,
        "typing_speed": 1.0,
        "mouse_move_duration": 1.0,
        "avrdude_path": "",
        "hex_file_path": "",
    }
    adapter._input_settings_path = lambda: settings_path
    adapter._available_ports = lambda: [
        {
            "port": "COM8",
            "description": "Arduino Leonardo",
            "manufacturer": "Arduino",
            "serial": "A2",
        }
    ]
    serial_calls = []
    adapter._serial_probe = lambda **kwargs: serial_calls.append(dict(kwargs)) or {
        "ok": True,
        **kwargs,
    }
    runtime.action_router.adapters["automation_runtime"] = adapter

    result = apply_previewed(runtime,
        ActionRequest(
            kind="automation.test_input_device",
            input_payload={"probe_mode": "open_serial"},
            confirmed=True,
        )
    )

    assert result.status is ActionStatus.APPLIED
    assert serial_calls == [{"port": "COM8", "baud_rate": 115200}]
    assert result.output_payload["context_summary"]["serial_probe_ok"] is True
    assert result.output_payload["context_summary"]["issue_count"] == 2


def test_automation_explain_execution_readiness_reports_ready_project(tmp_path):
    project_path, script_path = _write_automation_project(tmp_path)
    runtime = AIAgentRuntime(settings_manager=_FakeSettingsManager())
    adapter = AutomationRuntimeAgentAdapter(
        settings_manager=runtime.settings_manager,
    )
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
    runtime.action_router.adapters["automation_runtime"] = adapter

    result = runtime.preview_action(
        ActionRequest(
            kind="automation.explain_execution_readiness",
            input_payload={"project_path": str(project_path)},
        )
    )

    assert result.status is ActionStatus.PREVIEW
    assert result.preview_payload["script_path"] == str(script_path.resolve())
    assert result.preview_payload["context_summary"]["script_exists"] is True
    assert result.preview_payload["context_summary"]["project_valid"] is True
    assert result.preview_payload["context_summary"]["script_runtime_ready"] is True
    assert result.preview_payload["context_summary"]["execution_started"] is False
    assert result.preview_payload["issue_codes"] == []


def test_automation_explain_execution_readiness_reports_script_runtime_issue(tmp_path):
    script_path = tmp_path / "custom_script.py"
    script_path.write_text("print('custom')\n", encoding="utf-8")
    runtime = AIAgentRuntime(settings_manager=_FakeSettingsManager())
    adapter = AutomationRuntimeAgentAdapter(
        settings_manager=runtime.settings_manager,
    )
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
                    status="missing",
                    local_status="missing",
                    global_status="unknown",
                    last_error="python is missing",
                ),
            )
        )
    )
    runtime.action_router.adapters["automation_runtime"] = adapter

    result = runtime.preview_action(
        ActionRequest(
            kind="automation.explain_execution_readiness",
            input_payload={"script_path": str(script_path)},
        )
    )

    assert result.status is ActionStatus.PREVIEW
    assert result.preview_payload["context_summary"]["script_only"] is True
    assert result.preview_payload["context_summary"]["script_runtime_ready"] is False
    assert result.preview_payload["context_summary"]["execution_started"] is False
    assert result.preview_payload["issue_codes"] == ["script_runtime_not_ready"]


def test_automation_open_manager_can_use_attached_current_project(tmp_path):
    project_path, script_path = _write_automation_project(tmp_path)
    manager = _FakeAutomationManagerController()
    host_main_window = SimpleNamespace(
        canvas_controller=SimpleNamespace(current_project_file_path=str(project_path))
    )
    runtime = AIAgentRuntime(settings_manager=_FakeSettingsManager())
    runtime.action_router.adapters["automation_runtime"] = (
        AutomationRuntimeAgentAdapter(
            settings_manager=runtime.settings_manager,
            host_main_window=host_main_window,
            manager_controller=manager,
        )
    )

    result = apply_previewed(runtime, ActionRequest(kind="automation.open_manager_with_project"))

    assert result.status is ActionStatus.APPLIED
    assert manager.open_calls[0][1] == script_path
    assert result.output_payload["context_summary"]["resolved_from_attached_project"] is True


def test_automation_prepare_recorded_replay_configures_manager(tmp_path):
    project_path, script_path = _write_automation_project(tmp_path)
    recording_dir = tmp_path / "recording"
    recording_dir.mkdir()
    (recording_dir / "frame_001.png").write_bytes(b"fake")
    manager = _FakeAutomationManagerController()
    host_main_window = SimpleNamespace()
    runtime = AIAgentRuntime(
        settings_manager=_FakeSettingsManager(
            {"ai_agent.policy.automation_execution_enabled": True}
        )
    )
    runtime.action_router.adapters["automation_runtime"] = (
        AutomationRuntimeAgentAdapter(
            settings_manager=runtime.settings_manager,
            host_main_window=host_main_window,
            manager_controller=manager,
        )
    )

    preview = runtime.preview_action(
        ActionRequest(
            kind="automation.prepare_recorded_replay",
            input_payload={
                "project_path": str(project_path),
                "recording_path": str(recording_dir),
                "recording_loop": True,
            },
            confirmed=True,
        )
    )
    applied = apply_previewed(runtime,
        ActionRequest(
            kind="automation.prepare_recorded_replay",
            input_payload={
                "project_path": str(project_path),
                "recording_path": str(recording_dir),
                "recording_loop": True,
            },
            confirmed=True,
        )
    )

    assert preview.status is ActionStatus.PREVIEW
    assert preview.preview_payload["recorded_replay"]["context_summary"][
        "recording_source_kind"
    ] == "directory"
    assert preview.preview_payload["recorded_replay"]["context_summary"][
        "recording_frame_count"
    ] == 1
    assert applied.status is ActionStatus.APPLIED
    assert manager.open_calls[0][1] == script_path
    assert manager.prepare_calls[0]["recording_path"] == str(recording_dir.resolve())
    assert manager.prepare_calls[0]["loop"] is True
    assert manager.start_calls == []


def test_automation_run_replay_starts_manager_after_confirmation(tmp_path):
    project_path, script_path = _write_automation_project(tmp_path)
    manager = _FakeAutomationManagerController()
    host_main_window = SimpleNamespace()
    runtime = AIAgentRuntime(
        settings_manager=_FakeSettingsManager(
            {"ai_agent.policy.automation_execution_enabled": True}
        )
    )
    runtime.action_router.adapters["automation_runtime"] = (
        AutomationRuntimeAgentAdapter(
            settings_manager=runtime.settings_manager,
            host_main_window=host_main_window,
            manager_controller=manager,
        )
    )

    result = apply_previewed(runtime,
        ActionRequest(
            kind="automation.run_replay",
            input_payload={
                "project_path": str(project_path),
                "recording_path": str(tmp_path / "recording"),
            },
            confirmed=True,
        )
    )

    assert result.status is ActionStatus.APPLIED
    assert manager.open_calls[0][1] == script_path
    assert manager.start_calls[0]["recording_path"] == str(tmp_path / "recording")
    assert result.output_payload["replay_started"] is True
