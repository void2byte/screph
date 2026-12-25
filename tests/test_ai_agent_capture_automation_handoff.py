from __future__ import annotations

import json
from types import SimpleNamespace

from ai_agent import AIAgentRuntime, AgentContextSnapshot


from tests.settings_test_double import MutableSettingsTestDouble

class _Settings(MutableSettingsTestDouble):
    def __init__(self, *, execution_enabled):
        self.execution_enabled = execution_enabled

    def get_setting(self, key, default=None, **_kwargs):
        if key in {"ai_agent.enabled", "ai_agent.workspace.enabled"}:
            return True
        if key == "ai_agent.policy.automation_execution_enabled":
            return self.execution_enabled
        return default


def _capture(recording_dir):
    controller = SimpleNamespace(
        action_sequence_controller=SimpleNamespace(
            get_recording_output_dir=lambda: str(recording_dir)
        ),
        recording_controller=SimpleNamespace(
            get_recording_output_dir=lambda: str(recording_dir)
        ),
        model=SimpleNamespace(
            capture_settings=SimpleNamespace(
                source_settings=SimpleNamespace(),
                export_settings=SimpleNamespace(),
                playback_settings=SimpleNamespace(),
            )
        ),
    )
    return SimpleNamespace(controller=controller)


def _files(tmp_path):
    project_path = tmp_path / "automation.json"
    project_path.write_text(
        json.dumps(
            {
                "coordinate_contract": {
                    "space": "screen_physical_px",
                    "units": "px",
                    "origin": "top_left",
                },
                "gui_elements": [
                    {
                        "id": "button",
                        "display_id": "1",
                        "bounding_box": {"x1": 1, "y1": 2, "width": 3, "height": 4},
                        "image_series": [],
                    }
                ],
            }
        ),
        encoding="utf-8",
    )
    (tmp_path / "main.py").write_text("print('replay')\n", encoding="utf-8")
    recording_dir = tmp_path / "capture_session"
    automation_dir = recording_dir / "automation_context"
    automation_dir.mkdir(parents=True)
    (recording_dir / "frame_001.png").write_bytes(b"frame")
    (automation_dir / "manifest.json").write_text(
        json.dumps(
            {
                "recording_strategy": "action_sequence",
                "storage_mode": "automatic",
                "event_stream": {"provider": "raw_input"},
                "redaction": {"state": "enabled", "enabled": True},
            }
        ),
        encoding="utf-8",
    )
    return project_path, recording_dir


def _context(project_path, **metadata):
    return AgentContextSnapshot(
        source="capture",
        competence="capture",
        project_path=str(project_path),
        metadata=metadata,
    )


def test_capture_automation_handoff_is_blocked_by_the_execution_gate(tmp_path):
    project_path, recording_dir = _files(tmp_path)
    runtime = AIAgentRuntime(settings_manager=_Settings(execution_enabled=False))
    runtime.attach("capture", _capture(recording_dir))

    response = runtime.accept_user_task(
        "подготовь capture recording для automation replay",
        source="capture",
        context=_context(project_path),
    )

    assert response.proposed_actions == ()
    assert response.diagnostics["error_code"] == "agent.policy_disabled"


def test_capture_automation_handoff_proposes_prepare_without_running(tmp_path):
    project_path, recording_dir = _files(tmp_path)
    runtime = AIAgentRuntime(settings_manager=_Settings(execution_enabled=True))
    runtime.attach("capture", _capture(recording_dir))

    response = runtime.accept_user_task(
        "подготовь capture recording для automation replay",
        source="capture",
        context=_context(project_path, loop=True),
    )

    action = response.proposed_actions[0]
    assert action.kind == "automation.prepare_recorded_replay"
    assert action.input_payload["recording_path"] == str(recording_dir)
    assert action.input_payload["project_path"] == str(project_path)
    assert action.input_payload["recording_loop"] is True
    assert action.preview_payload["recorded_replay"]["loop"] is True
    assert response.diagnostics["code"] == (
        "agent.capture.automation_replay_handoff_suggested"
    )
