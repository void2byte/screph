from __future__ import annotations

from tests.capture_action_helpers import apply_previewed_capture

from types import SimpleNamespace

from ai_agent import AIAgentRuntime, ActionRequest
from ai_agent.action_registry import build_default_action_registry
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
        frame_count=12,
        source_type="media_files",
        recording_strategy="timed",
    ):
        self.export_calls = []
        self.import_media_calls = []
        self.clear_frames_calls = 0
        self.set_fps_calls = []
        self.source_settings_calls = []
        self._frame_count = frame_count
        self._fps = 8
        self._capture_mode = "automatic"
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
        )
        self.controller.is_recording = lambda: False
        self.controller.is_paused = lambda: False
        self.controller.model.capture_settings.update_source_settings = (
            self._update_source_settings
        )
        self.temporal_source_service = SimpleNamespace(revision_snapshot=lambda: {
            "timeline_id": "fake-capture", "timeline_revision": 0, "source_generation": 0})
        self.controller.export_controller = SimpleNamespace(start_png_export=self._start_png_export)

    def get_frame_count(self):
        return self._frame_count

    def get_fps(self):
        return self._fps

    def set_fps(self, fps):
        self.set_fps_calls.append(int(fps))
        if 1 <= int(fps) <= 60:
            self._fps = int(fps)

    def get_capture_mode(self):
        return self._capture_mode

    def _update_source_settings(
        self,
        source_type=None,
        source_path=None,
        source_paths=None,
        source_last_directory=None,
        stream_url=None,
        camera_index=None,
        backend=None,
        auto_start_stream=None,
    ):
        del source_last_directory
        self.source_settings_calls.append(
            {
                "source_type": source_type,
                "source_path": source_path,
                "source_paths": source_paths,
                "stream_url": stream_url,
                "camera_index": camera_index,
                "backend": backend,
                "auto_start_stream": auto_start_stream,
            }
        )
        if source_type is not None:
            self._source_settings.source_type = str(source_type)
        if source_path is not None:
            self._source_settings.source_path = str(source_path)
        if source_paths is not None:
            self._source_settings.source_paths = list(source_paths)
        if stream_url is not None:
            self._source_settings.stream_url = str(stream_url)
        if camera_index is not None:
            self._source_settings.camera_index = int(camera_index)
        if backend is not None:
            self._source_settings.backend = str(backend)
        if auto_start_stream is not None:
            self._source_settings.auto_start_stream = bool(auto_start_stream)

    def has_pending_media_import(self):
        return False

    def pending_media_import_summary(self):
        return ""

    def get_timeline_selection_snapshot(self):
        return self._selection_snapshot

    def apply_timeline_selection_snapshot(self, snapshot):
        if snapshot is None:
            self._selection_snapshot = SimpleNamespace(selections=(), active=None)
            return
        selections = []
        active_selection_id = ""
        if isinstance(snapshot, dict):
            active_selection_id = str(snapshot.get("active_selection_id") or "")
            raw_selections = snapshot.get("selections") or []
            for item in raw_selections:
                if not isinstance(item, dict):
                    continue
                start_frame = int(item.get("start_frame") or 0)
                end_frame = int(item.get("end_frame") or start_frame)
                selections.append(
                    SimpleNamespace(
                        selection_id=str(item.get("selection_id") or ""),
                        label=str(item.get("label") or ""),
                        source=str(item.get("source") or "timeline"),
                        tags=tuple(item.get("tags") or ()),
                        note=str(item.get("note") or ""),
                        is_draft=False,
                        interval=SimpleNamespace(
                            normalized_start_frame=start_frame,
                            normalized_end_frame=end_frame,
                        ),
                    )
                )
        else:
            selections = list(getattr(snapshot, "selections", ()) or ())
            active = getattr(snapshot, "active", None)
            active_selection_id = str(getattr(active, "selection_id", "") or "")
        active = None
        for item in selections:
            if item.selection_id == active_selection_id:
                active = item
                break
        self._selection_snapshot = SimpleNamespace(selections=tuple(selections), active=active)

    def export_frames_png(self, directory):
        self.export_calls.append(directory)
        return True

    def _start_png_export(self, request):
        self.export_calls.append(request.export_dir)
        return {"job_id": "aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa", "state": "pending", "files": []}

    def clear_frames(self):
        self.clear_frames_calls += 1
        self._frame_count = 0

    def import_media_sources(self, source_paths, *, append=False, focus_frame_index=None):
        self.import_media_calls.append(
            {
                "source_paths": source_paths,
                "append": bool(append),
                "focus_frame_index": focus_frame_index,
            }
        )
        return True


def test_capture_export_frames_png_preview_and_apply(tmp_path):
    runtime = AIAgentRuntime(settings_manager=_FakeSettingsManager())
    capture_widget = _FakeCaptureWidget()
    runtime.attach("capture", capture_widget)
    export_dir = tmp_path / "capture_export"

    preview = runtime.preview_action(
        ActionRequest(
            kind="capture.export_frames_png",
            input_payload={"directory": str(export_dir)},
        )
    )
    applied = apply_previewed_capture(runtime,
        ActionRequest(
            kind="capture.export_frames_png",
            input_payload={"directory": str(export_dir)},
            confirmed=True,
        )
    )

    assert preview.status is ActionStatus.PREVIEW
    assert preview.requires_confirmation is True
    assert preview.preview_payload["context_summary"]["frame_count"] == 12
    assert preview.preview_payload["selection_summary"]["selection_count"] == 1
    assert applied.status is ActionStatus.APPLIED
    assert capture_widget.export_calls == [str(export_dir)]
    assert applied.output_payload["context_summary"]["path"] == str(export_dir)


def test_capture_clear_frames_preview_and_apply():
    runtime = AIAgentRuntime(settings_manager=_FakeSettingsManager())
    capture_widget = _FakeCaptureWidget(frame_count=12)
    runtime.attach("capture", capture_widget)

    preview = runtime.preview_action(ActionRequest(kind="capture.clear_frames"))
    applied = apply_previewed_capture(runtime,
        ActionRequest(kind="capture.clear_frames", confirmed=True)
    )

    assert preview.status is ActionStatus.PREVIEW
    assert preview.requires_confirmation is True
    assert preview.preview_payload["context_summary"]["frame_count_before"] == 12
    assert applied.status is ActionStatus.APPLIED
    assert capture_widget.clear_frames_calls == 1
    assert applied.output_payload["context_summary"]["frame_count_after"] == 0


def test_capture_clear_frames_blocks_for_empty_timeline():
    runtime = AIAgentRuntime(settings_manager=_FakeSettingsManager())
    capture_widget = _FakeCaptureWidget(frame_count=0)
    runtime.attach("capture", capture_widget)

    result = runtime.preview_action(ActionRequest(kind="capture.clear_frames"))

    assert result.status is ActionStatus.BLOCKED
    assert result.error_code == "agent.capture.clear_frames_empty"


def test_capture_set_fps_preview_apply_and_revert():
    runtime = AIAgentRuntime(settings_manager=_FakeSettingsManager())
    capture_widget = _FakeCaptureWidget(frame_count=12)
    runtime.attach("capture", capture_widget)

    preview = runtime.preview_action(
        ActionRequest(kind="capture.set_fps", input_payload={"fps": 12})
    )
    applied = apply_previewed_capture(runtime,
        ActionRequest(
            kind="capture.set_fps",
            input_payload={"fps": 12},
            confirmed=True,
        )
    )
    reverted = runtime.revert_action(applied.output_payload["revert_token"])

    assert preview.status is ActionStatus.PREVIEW
    assert preview.requires_confirmation is True
    assert preview.preview_payload["context_summary"]["fps_before"] == 8
    assert preview.preview_payload["context_summary"]["fps_after"] == 12
    assert applied.status is ActionStatus.APPLIED
    assert capture_widget.set_fps_calls[:1] == [12]
    assert applied.output_payload["context_summary"]["fps_applied"] == 12
    assert applied.output_payload["revert_token"]["fps"] == 8
    assert reverted.status is ActionStatus.APPLIED
    assert capture_widget.set_fps_calls == [12, 8]
    assert reverted.output_payload["context_summary"]["fps_applied"] == 8


def test_capture_set_fps_rejects_invalid_value():
    runtime = AIAgentRuntime(settings_manager=_FakeSettingsManager())
    capture_widget = _FakeCaptureWidget(frame_count=12)
    runtime.attach("capture", capture_widget)

    result = runtime.preview_action(
        ActionRequest(kind="capture.set_fps", input_payload={"fps": 0})
    )

    assert result.status is ActionStatus.FAILED
    assert result.error_code == "agent.invalid_tool_arguments"


def test_capture_storage_has_no_agent_mutation_action():
    assert build_default_action_registry().get("capture.switch_capture_mode") is None

    runtime = AIAgentRuntime(settings_manager=_FakeSettingsManager())
    capture_widget = _FakeCaptureWidget(frame_count=12)
    runtime.attach("capture", capture_widget)

    result = runtime.preview_action(
        ActionRequest(
            kind="capture.switch_capture_mode",
            input_payload={"mode": "disk_images"},
        )
    )

    assert result.status is ActionStatus.FAILED
    assert result.error_code == "agent.action_unknown"
    assert capture_widget.get_capture_mode() == "automatic"


def test_capture_select_source_draft_preview_apply_and_revert():
    runtime = AIAgentRuntime(settings_manager=_FakeSettingsManager())
    capture_widget = _FakeCaptureWidget(frame_count=12, source_type="screen")
    runtime.attach("capture", capture_widget)

    preview = runtime.preview_action(
        ActionRequest(
            kind="capture.select_source_draft",
            input_payload={
                "source_type": "stream",
                "stream_url": "rtsp://example.local/live",
                "backend": "ffmpeg",
                "auto_start_stream": True,
            },
        )
    )
    applied = apply_previewed_capture(runtime,
        ActionRequest(
            kind="capture.select_source_draft",
            input_payload={
                "source_type": "stream",
                "stream_url": "rtsp://example.local/live",
                "backend": "ffmpeg",
                "auto_start_stream": True,
            },
            confirmed=True,
        )
    )
    reverted = runtime.revert_action(applied.output_payload["revert_token"])

    assert preview.status is ActionStatus.PREVIEW
    assert preview.requires_confirmation is True
    assert preview.preview_payload["context_summary"]["source_type_before"] == "screen"
    assert preview.preview_payload["context_summary"]["source_type_after"] == "stream"
    assert applied.status is ActionStatus.APPLIED
    assert applied.output_payload["applied_source"]["source_type"] == "stream"
    assert applied.output_payload["applied_source"]["stream_url"] == "rtsp://example.local/live"
    assert applied.output_payload["applied_source"]["backend"] == "ffmpeg"
    assert reverted.status is ActionStatus.APPLIED
    assert reverted.output_payload["applied_source"]["source_type"] == "screen"


def test_capture_select_source_draft_blocks_while_live_active():
    runtime = AIAgentRuntime(settings_manager=_FakeSettingsManager())
    capture_widget = _FakeCaptureWidget(frame_count=12, source_type="stream")
    capture_widget.controller.source_controller.is_stream_active = True
    runtime.attach("capture", capture_widget)

    result = runtime.preview_action(
        ActionRequest(
            kind="capture.select_source_draft",
            input_payload={"source_type": "camera", "camera_index": 1},
        )
    )

    assert result.status is ActionStatus.BLOCKED
    assert result.error_code == "agent.capture.source_draft_while_active"


def test_capture_select_source_draft_rejects_missing_stream_url():
    runtime = AIAgentRuntime(settings_manager=_FakeSettingsManager())
    capture_widget = _FakeCaptureWidget(frame_count=12, source_type="screen")
    runtime.attach("capture", capture_widget)

    result = runtime.preview_action(
        ActionRequest(
            kind="capture.select_source_draft",
            input_payload={"source_type": "stream"},
        )
    )

    assert result.status is ActionStatus.FAILED
    assert result.error_code == "agent.capture.stream_url_missing"


def test_capture_create_timeline_selection_preview_apply_and_revert():
    runtime = AIAgentRuntime(settings_manager=_FakeSettingsManager())
    capture_widget = _FakeCaptureWidget(frame_count=12, source_type="screen")
    runtime.attach("capture", capture_widget)

    preview = runtime.preview_action(
        ActionRequest(
            kind="capture.create_timeline_selection",
            input_payload={
                "start_frame": 9,
                "end_frame": 10,
                "label": "Assistant range",
                "tags": ["agent"],
            },
        )
    )
    applied = apply_previewed_capture(runtime,
        ActionRequest(
            kind="capture.create_timeline_selection",
            input_payload={
                "start_frame": 9,
                "end_frame": 10,
                "label": "Assistant range",
                "tags": ["agent"],
            },
            confirmed=True,
        )
    )
    reverted = runtime.revert_action(applied.output_payload["revert_token"])

    assert preview.status is ActionStatus.PREVIEW
    assert preview.requires_confirmation is True
    assert preview.preview_payload["context_summary"]["selection_count_before"] == 1
    assert preview.preview_payload["context_summary"]["selection_count_after"] == 2
    assert applied.status is ActionStatus.APPLIED
    committed = applied.output_payload["applied_selection"]["committed_ranges"]
    assert committed[-1]["start_frame"] == 9
    assert committed[-1]["end_frame"] == 10
    assert committed[-1]["label"] == "Assistant range"
    assert reverted.status is ActionStatus.APPLIED
    assert reverted.output_payload["applied_snapshot"]["active_selection_id"] == "sel_1"


def test_capture_create_timeline_selection_blocks_overlap():
    runtime = AIAgentRuntime(settings_manager=_FakeSettingsManager())
    capture_widget = _FakeCaptureWidget(frame_count=12, source_type="screen")
    runtime.attach("capture", capture_widget)

    result = runtime.preview_action(
        ActionRequest(
            kind="capture.create_timeline_selection",
            input_payload={"start_frame": 4, "end_frame": 6},
        )
    )

    assert result.status is ActionStatus.BLOCKED
    assert result.error_code == "agent.capture.timeline_selection_overlaps"


def test_capture_create_timeline_selection_rejects_out_of_bounds():
    runtime = AIAgentRuntime(settings_manager=_FakeSettingsManager())
    capture_widget = _FakeCaptureWidget(frame_count=12, source_type="screen")
    runtime.attach("capture", capture_widget)

    result = runtime.preview_action(
        ActionRequest(
            kind="capture.create_timeline_selection",
            input_payload={"start_frame": 10, "end_frame": 12},
        )
    )

    assert result.status is ActionStatus.FAILED
    assert result.error_code == "agent.capture.timeline_selection_out_of_bounds"


def _apply_capture_action(runtime, kind, input_payload):
    result = apply_previewed_capture(runtime,
        ActionRequest(kind=kind, input_payload=input_payload, confirmed=True)
    )
    assert result.status is ActionStatus.APPLIED
    return result.output_payload["revert_token"]


def test_capture_revert_actions_reject_missing_expected_after_without_owner_calls():
    cases = (
        (
            "capture.set_fps",
            {"fps": 12},
            "agent.capture.invalid_revert_token_fps",
            lambda widget: len(widget.set_fps_calls),
        ),
        (
            "capture.select_source_draft",
            {"source_type": "camera", "camera_index": 1},
            "agent.capture.invalid_revert_token_source_settings",
            lambda widget: len(widget.source_settings_calls),
        ),
    )
    for kind, input_payload, error_code, call_count in cases:
        runtime = AIAgentRuntime(settings_manager=_FakeSettingsManager())
        capture_widget = _FakeCaptureWidget(frame_count=12, source_type="screen")
        runtime.attach("capture", capture_widget)
        token = _apply_capture_action(runtime, kind, input_payload)
        token.pop("expected_after")
        calls_before = call_count(capture_widget)

        result = runtime.revert_action(token)

        assert result.status is ActionStatus.FAILED
        assert result.error_code == error_code
        assert call_count(capture_widget) == calls_before


def test_capture_revert_actions_block_stale_owner_state_without_owner_calls():
    cases = (
        (
            "capture.set_fps",
            {"fps": 12},
            lambda widget: widget.set_fps(24),
            "agent.capture.revert_set_fps_stale",
            lambda widget: len(widget.set_fps_calls),
        ),
        (
            "capture.select_source_draft",
            {"source_type": "camera", "camera_index": 1},
            lambda widget: widget._update_source_settings(camera_index=2),
            "agent.capture.revert_source_draft_stale",
            lambda widget: len(widget.source_settings_calls),
        ),
    )
    for kind, input_payload, mutate_owner, error_code, call_count in cases:
        runtime = AIAgentRuntime(settings_manager=_FakeSettingsManager())
        capture_widget = _FakeCaptureWidget(frame_count=12, source_type="screen")
        runtime.attach("capture", capture_widget)
        token = _apply_capture_action(runtime, kind, input_payload)
        mutate_owner(capture_widget)
        calls_before = call_count(capture_widget)

        result = runtime.revert_action(token)

        assert result.status is ActionStatus.BLOCKED
        assert result.error_code == error_code
        assert call_count(capture_widget) == calls_before


def test_capture_revert_source_keeps_forward_lifecycle_blocks():
    runtime = AIAgentRuntime(settings_manager=_FakeSettingsManager())
    capture_widget = _FakeCaptureWidget(frame_count=12, source_type="screen")
    runtime.attach("capture", capture_widget)
    capture_widget.controller.is_recording = lambda: False
    source_token = _apply_capture_action(
        runtime,
        "capture.select_source_draft",
        {"source_type": "camera", "camera_index": 1},
    )
    capture_widget.controller.source_controller.is_stream_active = True
    source_calls_before = len(capture_widget.source_settings_calls)

    source_result = runtime.revert_action(source_token)

    assert source_result.status is ActionStatus.BLOCKED
    assert source_result.error_code == "agent.capture.source_draft_while_active"
    assert len(capture_widget.source_settings_calls) == source_calls_before


def test_capture_fps_and_source_inputs_require_exact_types():
    runtime = AIAgentRuntime(settings_manager=_FakeSettingsManager())
    capture_widget = _FakeCaptureWidget(frame_count=12, source_type="screen")
    runtime.attach("capture", capture_widget)

    for fps in (True, 12.5):
        result = runtime.preview_action(
            ActionRequest(kind="capture.set_fps", input_payload={"fps": fps})
        )
        assert result.status is ActionStatus.FAILED
        assert result.error_code == "agent.invalid_tool_arguments"

    numeric_fps = runtime.preview_action(
        ActionRequest(kind="capture.set_fps", input_payload={"fps": "12"})
    )
    assert numeric_fps.status is ActionStatus.FAILED
    assert numeric_fps.error_code == "agent.invalid_tool_arguments"

    for camera_index in (True, 1.5):
        result = runtime.preview_action(
            ActionRequest(
                kind="capture.select_source_draft",
                input_payload={"source_type": "camera", "camera_index": camera_index},
            )
        )
        assert result.status is ActionStatus.FAILED
        assert result.error_code == "agent.invalid_tool_arguments"

    numeric_camera = runtime.preview_action(
        ActionRequest(
            kind="capture.select_source_draft",
            input_payload={"source_type": "camera", "camera_index": "1"},
        )
    )
    assert numeric_camera.status is ActionStatus.FAILED
    assert numeric_camera.error_code == "agent.invalid_tool_arguments"

    result = runtime.preview_action(
        ActionRequest(
            kind="capture.select_source_draft",
            input_payload={
                "source_type": "stream",
                "stream_url": "rtsp://example.local/live",
                "auto_start_stream": "false",
            },
        )
    )

    assert result.status is ActionStatus.FAILED
    assert result.error_code == "agent.invalid_tool_arguments"
