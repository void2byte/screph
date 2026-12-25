from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace

from ai_agent import AIAgentRuntime, ActionRequest, AgentContextSnapshot
from ai_agent.adapters import capture as capture_adapter_module
from ai_agent.contracts import ActionStatus
from ai_agent.history import AgentHistoryStore, load_recent_history


from tests.settings_test_double import MutableSettingsTestDouble

class _FakeSettingsManager(MutableSettingsTestDouble):
    def __init__(self, values=None):
        self.values = {
            "ai_agent.enabled": True,
            **dict(values or {}),
        }

    def get_setting(self, key, default=None, expected_type=None):
        value = self.values.get(key, default)
        if expected_type is not None and value is not None:
            return expected_type(value)
        return value


class _FakeCaptureWidget:
    def __init__(
        self,
        *,
        output_path="",
        recording_output_dir="",
        frame_count=12,
        source_type="media_files",
        recording_strategy="timed",
        frame_state=None,
        frame_error="",
    ):
        self.export_calls = []
        # Current mutation authority requires a controlled source identity.
        self.temporal_source_service = SimpleNamespace(revision_snapshot=lambda: {
            "timeline_id": "capture-adapter-fixture", "timeline_revision": 0,
            "source_generation": 0})
        self._frame_count = frame_count
        self._recording_output_dir = recording_output_dir
        self._selection_snapshot = SimpleNamespace(
            selections=(
                SimpleNamespace(
                    selection_id="sel_1",
                    label="A",
                    source="timeline",
                    tags=("manual",),
                    note="",
                    is_draft=False,
                    interval=SimpleNamespace(
                        normalized_start_frame=2,
                        normalized_end_frame=5,
                    ),
                ),
            ),
            active=SimpleNamespace(
                selection_id="sel_draft",
                label="Draft",
                source="timeline",
                tags=(),
                note="draft",
                is_draft=True,
                interval=SimpleNamespace(
                    normalized_start_frame=6,
                    normalized_end_frame=8,
                ),
            ),
        )
        self._source_settings = SimpleNamespace(
            source_type=source_type,
            source_path="",
            source_paths=[{"path": "frames"}],
            stream_url="",
            camera_index=0,
            backend="auto",
            auto_start_stream=False,
        )
        self._frame_state = dict(
            frame_state or {"frame_index": 4, "state": "ready", "error": ""}
        )
        self._frame_error = frame_error
        self.controller = SimpleNamespace(
            model=SimpleNamespace(
                capture_settings=SimpleNamespace(
                    source_settings=self._source_settings,
                    recording_strategy=recording_strategy,
                    export_settings=SimpleNamespace(
                        auto_save=True,
                        auto_save_interval=50,
                        png_compression_level=9,
                        png_strip_alpha=True,
                        jpg_quality=90,
                    ),
                    playback_settings=SimpleNamespace(speed=1.0, loop=False),
                ),
                get_statistics=lambda: {
                    "memory_mb": 32,
                    "captured_frames": self._frame_count,
                },
                get_recording_strategy=lambda: recording_strategy,
                get_current_frame_number=lambda: 4,
                get_external_frame_state=lambda index: dict(self._frame_state),
                get_timeline_frame_error=lambda index: self._frame_error,
            ),
            source_controller=SimpleNamespace(
                describe_source=lambda: "Источник: файлы/папки 1 источник",
                is_stream_active=False,
                is_paused=False,
            ),
            playback_controller=SimpleNamespace(
                playback_state=lambda: "stopped",
                is_playing=False,
            ),
            _last_output_path=output_path,
            action_sequence_controller=SimpleNamespace(
                get_recording_output_dir=lambda: self._recording_output_dir
            ),
            recording_controller=SimpleNamespace(
                get_recording_output_dir=lambda: self._recording_output_dir
            ),
        )
        self.controller.get_selected_timeline_track_item = lambda: {
            "track_id": "track_actions",
            "payload": {"kind": "action_cv", "action_id": "act_1"},
        }
        self.controller.is_recording = lambda: False
        self.controller.is_paused = lambda: False

    def get_frame_count(self):
        return self._frame_count

    def get_timeline_selection_snapshot(self):
        return self._selection_snapshot

    def get_capture_mode(self):
        return "automatic"


def test_runtime_attaches_capture_adapter_and_explains_state():
    runtime = AIAgentRuntime(settings_manager=_FakeSettingsManager())
    capture_widget = _FakeCaptureWidget()
    runtime.attach("capture", capture_widget)

    result = runtime.preview_action(ActionRequest(kind="capture.explain_state"))

    assert result.status is ActionStatus.PREVIEW
    payload = result.preview_payload
    state = payload["capture_state"]
    assert state["source_type"] == "media_files"
    assert state["frame_count"] == 12
    assert state["current_frame"] == 4
    assert state["storage_mode"] == "automatic"
    assert state["recording_state"] == "stopped"
    assert state["selected_track_item"]["kind"] == "action_cv"
    assert isinstance(state["project_timeline_state"], dict)
    assert {"label": "source", "value": "media_files"} in payload["context_chips"]
    assert result.message.startswith("Capture state:")


def test_capture_export_repro_bundle_previews_and_materializes(tmp_path):
    runtime = AIAgentRuntime(settings_manager=_FakeSettingsManager())
    recording_dir = tmp_path / "capture_session"
    recording_dir.mkdir()
    (recording_dir / "manifest.json").write_text(
        '{"json_role":"capture_manifest"}',
        encoding="utf-8",
    )
    (recording_dir / "action_events.jsonl").write_text(
        '{"event_id":"evt_1"}\n',
        encoding="utf-8",
    )
    automation_dir = recording_dir / "automation_context"
    automation_dir.mkdir()
    (automation_dir / "manifest.json").write_text(
        '{"json_role":"automation_context"}',
        encoding="utf-8",
    )
    action_cv_dir = recording_dir / "action_cv"
    action_cv_dir.mkdir()
    (action_cv_dir / "manifest.json").write_text(
        '{"json_role":"action_cv_session_manifest"}',
        encoding="utf-8",
    )
    capture_widget = _FakeCaptureWidget(
        source_type="screen",
        recording_output_dir=str(recording_dir),
    )
    runtime.attach("capture", capture_widget)

    preview = runtime.preview_action(ActionRequest(kind="capture.export_repro_bundle"))
    assert preview.status is ActionStatus.PREVIEW, preview
    applied = runtime.apply_action(
        ActionRequest(kind="capture.export_repro_bundle", confirmed=True,
            preview_token=preview.preview_token)
    )

    assert preview.status is ActionStatus.PREVIEW
    assert preview.requires_confirmation is True
    assert preview.preview_payload["context_summary"]["artifact_count"] == 4
    assert applied.status is ActionStatus.APPLIED
    bundle_dir = Path(applied.output_payload["bundle_dir"])
    assert bundle_dir.is_dir()
    assert (bundle_dir / "manifest.json").is_file()
    assert (bundle_dir / "action_events.jsonl").is_file()
    assert (bundle_dir / "automation_context").is_dir()
    assert (bundle_dir / "action_cv").is_dir()
    assert (bundle_dir / "agent_repro_bundle_manifest.json").is_file()
    assert (bundle_dir / "README.md").is_file()


def test_capture_export_repro_bundle_blocks_without_recording_dir():
    runtime = AIAgentRuntime(settings_manager=_FakeSettingsManager())
    capture_widget = _FakeCaptureWidget(recording_output_dir="")
    runtime.attach("capture", capture_widget)

    result = runtime.preview_action(ActionRequest(kind="capture.export_repro_bundle"))

    assert result.status is ActionStatus.BLOCKED
    assert result.error_code == "agent.capture.repro_bundle_recording_dir_missing"


def test_capture_explain_automation_context_and_open_folder(monkeypatch, tmp_path):
    runtime = AIAgentRuntime(settings_manager=_FakeSettingsManager())
    recording_dir = tmp_path / "capture_session"
    automation_dir = recording_dir / "automation_context"
    automation_dir.mkdir(parents=True)
    (automation_dir / "manifest.json").write_text(
        json.dumps(
            {
                "recording_strategy": "action_sequence",
                "storage_mode": "automatic",
                "raw_events_exported": True,
                "agent_context_exported": True,
                "event_stream": {"provider": "raw_input"},
                "redaction": {"state": "disabled", "enabled": False},
                "artifacts": {"agent_summary": "agent/context_summary.md"},
            }
        ),
        encoding="utf-8",
    )
    (automation_dir / "diagnostics.json").write_text(
        json.dumps({"event_count": 5, "step_count": 3}),
        encoding="utf-8",
    )
    capture_widget = _FakeCaptureWidget(recording_output_dir=str(recording_dir))
    runtime.attach("capture", capture_widget)
    opened_urls = []
    monkeypatch.setattr(
        capture_adapter_module.QDesktopServices,
        "openUrl",
        lambda url: opened_urls.append(url.toLocalFile()) or True,
    )

    explain = runtime.preview_action(
        ActionRequest(kind="capture.explain_automation_context")
    )
    folder_preview = runtime.preview_action(
        ActionRequest(kind="capture.open_automation_context_folder"))
    assert folder_preview.status is ActionStatus.PREVIEW, folder_preview
    assert not opened_urls
    opened = runtime.apply_action(
        ActionRequest(kind="capture.open_automation_context_folder",
            preview_token=folder_preview.preview_token)
    )

    assert explain.status is ActionStatus.PREVIEW
    assert explain.preview_payload["automation_context"]["step_count"] == 3
    assert (
        explain.preview_payload["automation_context"]["event_stream_provider"]
        == "raw_input"
    )
    assert opened.status is ActionStatus.APPLIED
    assert [Path(path) for path in opened_urls] == [automation_dir]


def test_capture_open_export_folder_blocks_without_output_path():
    runtime = AIAgentRuntime(settings_manager=_FakeSettingsManager())
    capture_widget = _FakeCaptureWidget(output_path="")
    runtime.attach("capture", capture_widget)

    result = runtime.preview_action(ActionRequest(kind="capture.open_export_folder"))

    assert result.status is ActionStatus.BLOCKED
    assert result.error_code == "agent.capture.output_path_missing"


def test_capture_explains_source_error_from_current_frame_state():
    runtime = AIAgentRuntime(settings_manager=_FakeSettingsManager())
    capture_widget = _FakeCaptureWidget(
        frame_state={
            "frame_index": 4,
            "state": "failed",
            "error": "Не удалось декодировать кадр",
        },
        frame_error="Не удалось декодировать кадр",
    )
    runtime.attach("capture", capture_widget)

    result = runtime.preview_action(ActionRequest(kind="capture.explain_source_error"))

    assert result.status is ActionStatus.PREVIEW
    source_error = result.preview_payload["source_error"]
    assert source_error["frame_error"] == "Не удалось декодировать кадр"
    assert "Ошибка источника на кадре 4" in result.message


def test_runtime_routes_capture_explain_task_without_llm(tmp_path):
    runtime = AIAgentRuntime(
        settings_manager=_FakeSettingsManager(),
        history_store=AgentHistoryStore(
            history_path=tmp_path / "history.jsonl",
            mirror_project_history=False,
        ),
    )
    capture_widget = _FakeCaptureWidget(frame_count=12, source_type="screen")
    runtime.attach("capture", capture_widget)
    context = AgentContextSnapshot(source="capture", competence="capture")

    response = runtime.accept_user_task(
        "объясни текущее состояние захвата",
        source="capture",
        context=context,
    )

    assert response.diagnostics["code"] == "agent.capture.explain_state"
    assert response.diagnostics["status"] == "preview"
    assert "Текущее состояние capture" in response.answer
    rows = load_recent_history(tmp_path / "history.jsonl")
    assert rows[0]["event"] == "action_preview"
    assert rows[0]["action_kind"] == "capture.explain_state"


def test_runtime_routes_capture_explain_source_error_without_llm():
    runtime = AIAgentRuntime(settings_manager=_FakeSettingsManager())
    capture_widget = _FakeCaptureWidget(frame_error="stream failed")
    runtime.attach("capture", capture_widget)
    context = AgentContextSnapshot(source="capture", competence="capture")

    response = runtime.accept_user_task(
        "объясни ошибку источника capture",
        source="capture",
        context=context,
    )

    assert response.diagnostics["code"] == "agent.capture.explain_source_error"
    assert response.diagnostics["status"] == "preview"
    assert "stream failed" in response.answer


def test_runtime_routes_capture_explain_export_options_without_llm():
    runtime = AIAgentRuntime(settings_manager=_FakeSettingsManager())
    capture_widget = _FakeCaptureWidget(frame_count=12)
    runtime.attach("capture", capture_widget)
    context = AgentContextSnapshot(source="capture", competence="capture")

    response = runtime.accept_user_task(
        "объясни export options capture",
        source="capture",
        context=context,
    )

    assert response.diagnostics["code"] == "agent.capture.explain_export_options"
    assert response.diagnostics["status"] == "preview"
    assert "Экспорт кадров" in response.answer


def test_runtime_routes_capture_explain_frame_statistics_without_llm():
    runtime = AIAgentRuntime(settings_manager=_FakeSettingsManager())
    capture_widget = _FakeCaptureWidget(frame_count=12)
    runtime.attach("capture", capture_widget)
    context = AgentContextSnapshot(source="capture", competence="capture")

    response = runtime.accept_user_task(
        "объясни statistics frame capture",
        source="capture",
        context=context,
    )

    assert response.diagnostics["code"] == "agent.capture.explain_frame_statistics"
    assert response.diagnostics["status"] == "preview"
    assert "Статистика capture" in response.answer


def test_runtime_routes_capture_explain_automation_context_without_llm(tmp_path):
    runtime = AIAgentRuntime(settings_manager=_FakeSettingsManager())
    recording_dir = tmp_path / "capture_session"
    automation_dir = recording_dir / "automation_context"
    automation_dir.mkdir(parents=True)
    (automation_dir / "manifest.json").write_text(
        json.dumps(
            {
                "event_stream_provider": "raw_input",
                "step_count": 3,
                "artifacts": {"agent_summary": "agent/context_summary.md"},
            }
        ),
        encoding="utf-8",
    )
    (automation_dir / "diagnostics.json").write_text(
        json.dumps({"event_count": 5, "step_count": 3}),
        encoding="utf-8",
    )
    runtime.attach(
        "capture",
        _FakeCaptureWidget(recording_output_dir=str(recording_dir)),
    )
    context = AgentContextSnapshot(source="capture", competence="capture")

    response = runtime.accept_user_task(
        "объясни automation context capture",
        source="capture",
        context=context,
    )

    assert response.diagnostics["code"] == "agent.capture.explain_automation_context"
    assert response.diagnostics["status"] == "preview"
    assert "automation context" in response.answer.lower()


def test_runtime_routes_capture_open_automation_context_folder_to_proposed_action():
    runtime = AIAgentRuntime(settings_manager=_FakeSettingsManager())
    runtime.attach(
        "capture",
        _FakeCaptureWidget(recording_output_dir="C:/tmp/capture_session"),
    )
    context = AgentContextSnapshot(source="capture", competence="capture")

    response = runtime.accept_user_task(
        "открой папку automation context capture",
        source="capture",
        context=context,
    )

    assert (
        response.diagnostics["code"]
        == "agent.capture.open_automation_context_folder_suggested"
    )
    assert response.diagnostics["status"] == "blocked"
    assert (
        response.diagnostics["error_code"]
        == "agent.capture.automation_context_missing"
    )


def test_runtime_routes_capture_export_repro_bundle_to_proposed_action(tmp_path):
    runtime = AIAgentRuntime(settings_manager=_FakeSettingsManager())
    recording_dir = tmp_path / "capture_session"
    recording_dir.mkdir()
    (recording_dir / "manifest.json").write_text(
        '{"json_role":"capture_manifest"}',
        encoding="utf-8",
    )
    runtime.attach(
        "capture",
        _FakeCaptureWidget(
            source_type="screen",
            recording_output_dir=str(recording_dir),
        ),
    )
    context = AgentContextSnapshot(source="capture", competence="capture")

    response = runtime.accept_user_task(
        "подготовь repro bundle capture",
        source="capture",
        context=context,
    )

    assert response.diagnostics["code"] == "agent.capture.export_repro_bundle_suggested"
    assert response.diagnostics["status"] == "preview"
    assert len(response.proposed_actions) == 1
    assert response.proposed_actions[0].kind == "capture.export_repro_bundle"
