from __future__ import annotations

from tests.capture_action_helpers import apply_previewed_capture

from pathlib import Path
from types import SimpleNamespace

from ai_agent import AIAgentRuntime, ActionRequest
from ai_agent.adapters import capture as capture_adapter_module
from ai_agent.contracts import ActionStatus


from tests.settings_test_double import MutableSettingsTestDouble

class _FakeSettingsManager(MutableSettingsTestDouble):
    def __init__(self, values=None):
        self.values = {"ai_agent.enabled": True, **dict(values or {})}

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
        frame_count=12,
        source_type="media_files",
        open_source_manager_result=True,
    ):
        self.preview_open_calls = 0
        self.open_source_manager_calls = 0
        self.stop_live_calls = 0
        self.start_live_calls = 0
        self.settings_pages = []
        self.import_media_calls = []
        self._frame_count = frame_count
        self.temporal_source_service = SimpleNamespace(revision_snapshot=lambda: {
            "timeline_id": "fake-capture", "timeline_revision": 0, "source_generation": 0})
        self._fps = 8
        self._capture_mode = "automatic"
        self._source_settings = SimpleNamespace(
            source_type=source_type,
            source_path="",
            source_paths=[{"path": "frames"}],
            stream_url="",
            camera_index=0,
            backend="auto",
            auto_start_stream=False,
        )
        self._open_source_manager_result = open_source_manager_result
        self.controller = SimpleNamespace(
            model=SimpleNamespace(
                capture_settings=SimpleNamespace(
                    source_settings=self._source_settings,
                    export_settings=SimpleNamespace(
                        auto_save=True,
                        auto_save_interval=50,
                        png_compression_level=9,
                        png_strip_alpha=True,
                        jpg_quality=90,
                    ),
                    playback_settings=SimpleNamespace(speed=1.0, loop=False),
                ),
                get_statistics=lambda: {"memory_mb": 32, "captured_frames": frame_count},
                get_recording_strategy=lambda: "timed",
                get_current_frame_number=lambda: 4,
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
            view=SimpleNamespace(
                ui_manager=SimpleNamespace(show_preview_window=self._show_preview_window)
            ),
            _last_output_path=output_path,
        )
        self.controller.is_recording = lambda: False
        self.controller.is_paused = lambda: False

    def _show_preview_window(self):
        self.preview_open_calls += 1

    def get_frame_count(self):
        return self._frame_count

    def get_fps(self):
        return self._fps

    def get_capture_mode(self):
        return self._capture_mode

    def has_pending_media_import(self):
        return False

    def pending_media_import_summary(self):
        return ""

    def open_source_manager(self):
        self.open_source_manager_calls += 1
        return self._open_source_manager_result

    def stop_live_source(self):
        self.stop_live_calls += 1
        return True

    def start_live_source(self):
        self.start_live_calls += 1
        return True

    def import_media_sources(self, source_paths, *, append=False, focus_frame_index=0):
        self.import_media_calls.append(
            {
                "source_paths": list(source_paths or []),
                "append": bool(append),
                "focus_frame_index": int(focus_frame_index),
            }
        )
        return True

    def show_advanced_settings(self, *, initial_page=""):
        self.settings_pages.append(initial_page)
        return True


def test_capture_open_actions_and_export_folder_flow(monkeypatch, tmp_path):
    runtime = AIAgentRuntime(settings_manager=_FakeSettingsManager())
    output_dir = tmp_path / "capture_output"
    capture_widget = _FakeCaptureWidget(output_path=str(output_dir))
    runtime.attach("capture", capture_widget)
    opened_urls = []

    monkeypatch.setattr(
        capture_adapter_module.QDesktopServices,
        "openUrl",
        lambda url: opened_urls.append(url.toLocalFile()) or True,
    )

    preview_result = apply_previewed_capture(runtime, ActionRequest(kind="capture.open_preview"))
    folder_preview = runtime.preview_action(ActionRequest(kind="capture.open_export_folder"))
    folder_result = apply_previewed_capture(runtime, ActionRequest(kind="capture.open_export_folder"))

    assert preview_result.status is ActionStatus.APPLIED
    assert capture_widget.preview_open_calls == 1
    assert folder_preview.status is ActionStatus.PREVIEW
    assert str(output_dir) in folder_preview.message
    assert folder_result.status is ActionStatus.APPLIED
    assert [Path(path) for path in opened_urls] == [output_dir]


def test_capture_open_settings_flow():
    runtime = AIAgentRuntime(settings_manager=_FakeSettingsManager())
    capture_widget = _FakeCaptureWidget()
    runtime.attach("capture", capture_widget)

    preview_result = runtime.preview_action(
        ActionRequest(
            kind="capture.open_capture_settings",
            input_payload={"page": "export"},
        )
    )
    applied_result = apply_previewed_capture(runtime,
        ActionRequest(
            kind="capture.open_capture_settings",
            input_payload={"page": "export"},
        )
    )

    assert preview_result.status is ActionStatus.PREVIEW
    assert preview_result.preview_payload["page"] == "export"
    assert applied_result.status is ActionStatus.APPLIED
    assert capture_widget.settings_pages == ["export"]


def test_capture_open_source_manager_flow():
    runtime = AIAgentRuntime(settings_manager=_FakeSettingsManager())
    capture_widget = _FakeCaptureWidget(
        source_type="media_files",
        open_source_manager_result=True,
    )
    runtime.attach("capture", capture_widget)

    preview_result = runtime.preview_action(ActionRequest(kind="capture.open_source_manager"))
    applied_result = apply_previewed_capture(runtime, ActionRequest(kind="capture.open_source_manager"))

    assert preview_result.status is ActionStatus.PREVIEW
    assert applied_result.status is ActionStatus.APPLIED
    assert applied_result.output_payload["selection_changed"] is True
    assert capture_widget.open_source_manager_calls == 1


def test_capture_open_source_manager_blocks_for_live_source():
    runtime = AIAgentRuntime(settings_manager=_FakeSettingsManager())
    capture_widget = _FakeCaptureWidget(source_type="screen")
    runtime.attach("capture", capture_widget)

    result = runtime.preview_action(ActionRequest(kind="capture.open_source_manager"))

    assert result.status is ActionStatus.BLOCKED
    assert result.error_code == "agent.capture.source_manager_unavailable_for_source_type"


def test_capture_repair_source_restarts_live_source():
    runtime = AIAgentRuntime(settings_manager=_FakeSettingsManager())
    capture_widget = _FakeCaptureWidget(source_type="stream")
    runtime.attach("capture", capture_widget)

    preview = runtime.preview_action(ActionRequest(kind="capture.repair_source"))
    applied = apply_previewed_capture(runtime, ActionRequest(kind="capture.repair_source", confirmed=True))

    assert preview.status is ActionStatus.PREVIEW
    assert preview.requires_confirmation is True
    assert preview.preview_payload["context_summary"]["strategy"] == "restart_live_source"
    assert applied.status is ActionStatus.APPLIED
    assert capture_widget.stop_live_calls == 1
    assert capture_widget.start_live_calls == 1
    assert applied.output_payload["request_accepted"] is True
    assert applied.output_payload["completion_qualified"] is False


def test_capture_repair_source_reopens_media_sources():
    runtime = AIAgentRuntime(settings_manager=_FakeSettingsManager())
    capture_widget = _FakeCaptureWidget(source_type="media_files")
    runtime.attach("capture", capture_widget)

    applied = apply_previewed_capture(runtime, ActionRequest(kind="capture.repair_source", confirmed=True))

    assert applied.status is ActionStatus.APPLIED
    assert capture_widget.import_media_calls == [
        {
            "source_paths": [{"path": "frames"}],
            "append": False,
            "focus_frame_index": 4,
        }
    ]


def test_capture_repair_source_blocks_for_screen_source():
    runtime = AIAgentRuntime(settings_manager=_FakeSettingsManager())
    capture_widget = _FakeCaptureWidget(source_type="screen")
    runtime.attach("capture", capture_widget)

    result = runtime.preview_action(ActionRequest(kind="capture.repair_source"))

    assert result.status is ActionStatus.BLOCKED
    assert result.error_code == "agent.capture.source_repair_not_needed"
