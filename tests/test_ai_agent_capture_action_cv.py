from __future__ import annotations

from tests.capture_action_helpers import apply_previewed_capture

import json
from pathlib import Path
from types import SimpleNamespace

from PySide6.QtGui import QImage, QPixmap

from ai_agent import AIAgentRuntime, ActionRequest, AgentContextSnapshot
from ai_agent.contracts import ActionStatus
from ai_agent.adapters import capture as capture_adapter_module
from ai_agent.adapters import capture_artifacts as capture_artifacts_module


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
        recording_output_dir="",
        frame_count=12,
        source_type="media_files",
        recording_strategy="timed",
        action_cv_dir="C:/tmp/action_cv",
        frame_state=None,
        frame_error="",
        retry_result=True,
        open_source_manager_result=True,
    ):
        self.export_calls = []
        self.settings_pages = []
        self.preview_open_calls = 0
        self.retry_calls = []
        self.open_source_manager_calls = 0
        self.frame_requests = []
        self.start_live_calls = 0
        self.stop_live_calls = 0
        self.import_media_calls = []
        self.clear_frames_calls = 0
        self.set_fps_calls = []
        self._frame_count = frame_count
        self.temporal_source_service = SimpleNamespace(revision_snapshot=lambda: {
            "timeline_id": "fake-capture", "timeline_revision": 0, "source_generation": 0})
        self._fps = 8
        self._recording_output_dir = recording_output_dir
        self._pending_import = False
        self._pending_import_summary = ""
        self._action_cv_dir = action_cv_dir
        self._frame_state = dict(
            frame_state or {"frame_index": 4, "state": "ready", "error": ""}
        )
        self._frame_error = frame_error
        self._retry_result = retry_result
        self._open_source_manager_result = open_source_manager_result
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
                    action_cv_consumer_settings=SimpleNamespace(
                        delegate_labeling_llm=True,
                        auto_run_on_recording_stop=True,
                        cache_llm_responses_on_disk=True,
                        method_catalog_profile="safe_local",
                        image_privacy_mode="roi_only",
                        llm_response_contract="object_descriptor",
                        execute_llm_plans=False,
                        require_review_default=True,
                    ),
                ),
                get_statistics=lambda: {
                    "memory_mb": 32,
                    "captured_frames": frame_count,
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
            view=SimpleNamespace(
                ui_manager=SimpleNamespace(show_preview_window=self._show_preview_window)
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
        self.controller.start_action_cv_consumer_operation = self._start_action_cv_consumer_operation
        self.controller.action_cv_consumer_controller = SimpleNamespace()

    def _show_preview_window(self):
        self.preview_open_calls += 1

    def get_frame_count(self):
        return self._frame_count

    def get_fps(self):
        return self._fps

    def get_frame(self, frame_index):
        self.frame_requests.append(int(frame_index))
        image = QImage(8, 8, QImage.Format.Format_ARGB32)
        image.fill(0xFF336699)
        return QPixmap.fromImage(image)

    def has_pending_media_import(self):
        return self._pending_import

    def pending_media_import_summary(self):
        return self._pending_import_summary

    def get_timeline_selection_snapshot(self):
        return self._selection_snapshot

    def get_project_timeline_state(self):
        return {
            "sources": [{"path": "frames"}],
            "clips": [{"clip_id": "clip_1"}],
            "frame_count": self._frame_count,
            "current_frame": 4,
        }

    def get_action_cv_recording_dir(self):
        return self._action_cv_dir

    def show_advanced_settings(self, *, initial_page=""):
        self.settings_pages.append(initial_page)

    def open_source_manager(self):
        self.open_source_manager_calls += 1
        return self._open_source_manager_result

    def export_frames_png(self, directory):
        self.export_calls.append(directory)
        return True

    def clear_frames(self):
        self.clear_frames_calls += 1
        self._frame_count = 0
        self._frame_state = {"frame_index": 0, "state": "empty", "error": ""}

    def start_live_source(self):
        self.start_live_calls += 1
        return True

    def stop_live_source(self):
        self.stop_live_calls += 1
        return True

    def import_media_sources(self, source_paths, *, append=False, focus_frame_index=None):
        self.import_media_calls.append(
            {
                "source_paths": source_paths,
                "append": bool(append),
                "focus_frame_index": focus_frame_index,
            }
        )
        return True

    def retry_action_cv_consumer(self, recording_dir=None, *, action_id="", action_ids=()):
        self.retry_calls.append(
            {
                "recording_dir": recording_dir,
                "action_id": action_id,
                "action_ids": tuple(action_ids),
            }
        )
        return self._retry_result

    def _start_action_cv_consumer_operation(self, recording_dir):
        if not self.retry_action_cv_consumer(recording_dir):
            raise RuntimeError("fixture start rejected")
        return {"job_id": "aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa", "state": "pending",
                "request_accepted": True, "execution_verified": False, "terminal": False}


class _FakeActionCvReviewDock:
    def __init__(self):
        self.visible_calls = []
        self.raise_calls = 0
        self.activate_calls = 0

    def setVisible(self, visible):
        self.visible_calls.append(bool(visible))

    def raise_(self):
        self.raise_calls += 1

    def activateWindow(self):
        self.activate_calls += 1


class _FakeCaptureTabs:
    def __init__(self):
        self.indices = []

    def setCurrentIndex(self, index):
        self.indices.append(int(index))


class _FakeCaptureCvBridge:
    def __init__(self):
        self.open_frame_calls = []

    def open_frame_in_cv(self, frame_number):
        self.open_frame_calls.append(int(frame_number))
        return True


class _FakeActionCvReviewWidget:
    def __init__(self):
        self.recording_dirs = []
        self.action_payloads = []
        self.import_results = []

    def set_recording_dir(self, recording_dir):
        self.recording_dirs.append(recording_dir)

    def set_action_payload(self, payload):
        self.action_payloads.append(dict(payload or {}))
        return True

    def set_project_import_result(self, payload):
        self.import_results.append(dict(payload or {}))


def _capture_context() -> AgentContextSnapshot:
    return AgentContextSnapshot(source="capture", competence="capture")


def test_capture_send_frames_to_cv_preview_and_apply():
    runtime = AIAgentRuntime(settings_manager=_FakeSettingsManager())
    capture_widget = _FakeCaptureWidget(frame_count=12, source_type="media_files")
    capture_bridge = _FakeCaptureCvBridge()
    capture_tabs = _FakeCaptureTabs()
    main_window = SimpleNamespace(
        screen_capture_widget=capture_widget,
        capture_bridge=capture_bridge,
        capture_tabs=capture_tabs,
        cv_panel_widget=SimpleNamespace(),
    )
    runtime.attach("selector_main_window", main_window)
    runtime.attach("screen_capture_widget", capture_widget)

    preview = runtime.preview_action(ActionRequest(kind="capture.send_frames_to_cv"))
    applied = apply_previewed_capture(runtime,
        ActionRequest(kind="capture.send_frames_to_cv", confirmed=True)
    )

    assert preview.status is ActionStatus.PREVIEW
    assert preview.requires_confirmation is True
    assert preview.preview_payload["context_summary"]["focus_frame"] == 4
    assert preview.preview_payload["context_summary"]["selection_frame_count"] == 4
    assert applied.status is ActionStatus.APPLIED
    assert capture_bridge.open_frame_calls == [4]


def test_capture_send_frames_to_cv_blocks_without_frames():
    runtime = AIAgentRuntime(settings_manager=_FakeSettingsManager())
    capture_widget = _FakeCaptureWidget(frame_count=0, source_type="media_files")
    runtime.attach("capture", capture_widget)

    result = runtime.preview_action(ActionRequest(kind="capture.send_frames_to_cv"))

    assert result.status is ActionStatus.BLOCKED
    assert result.error_code == "agent.capture.no_frames"


def test_capture_explain_action_cv_artifacts_and_open_folder(monkeypatch, tmp_path):
    runtime = AIAgentRuntime(settings_manager=_FakeSettingsManager())
    recording_dir = tmp_path / "capture_session"
    action_cv_dir = recording_dir / "action_cv"
    (action_cv_dir / "review").mkdir(parents=True)
    (action_cv_dir / "exports").mkdir()
    (action_cv_dir / "diagnostics").mkdir()
    (action_cv_dir / "manifest.json").write_text(
        json.dumps(
            {
                "session_id": "session_001",
                "artifacts": {"review": "review", "exports": "exports"},
                "stats": {"accepted": 1},
                "diagnostics": [{"code": "warn_1"}],
            }
        ),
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

    explain = runtime.preview_action(ActionRequest(kind="capture.explain_action_cv_artifacts"))
    opened = apply_previewed_capture(runtime, ActionRequest(kind="capture.open_action_cv_artifacts_folder"))

    assert explain.status is ActionStatus.PREVIEW
    assert explain.preview_payload["action_cv_artifacts"]["session_id"] == "session_001"
    assert explain.preview_payload["action_cv_artifacts"]["review_dir_present"] is True
    assert opened.status is ActionStatus.APPLIED
    assert [Path(path) for path in opened_urls] == [action_cv_dir]


def test_capture_explain_action_cv_review_state_and_open_exports_folder(monkeypatch, tmp_path):
    from screen_selector.cv.action_consumer.ui.status_model import ActionCvActionUiStatus, ActionCvSessionUiStatus

    runtime = AIAgentRuntime(settings_manager=_FakeSettingsManager())
    recording_dir = tmp_path / "capture_session"
    action_cv_dir = recording_dir / "action_cv"
    (action_cv_dir / "review").mkdir(parents=True)
    exports_dir = action_cv_dir / "exports"
    exports_dir.mkdir()
    (action_cv_dir / "diagnostics").mkdir()
    (action_cv_dir / "manifest.json").write_text(
        json.dumps(
            {
                "session_id": "session_001",
                "artifacts": {"review": "review", "exports": "exports"},
                "stats": {"accepted": 1},
                "diagnostics": [{"code": "warn_1"}],
            }
        ),
        encoding="utf-8",
    )
    capture_widget = _FakeCaptureWidget(recording_output_dir=str(recording_dir))
    runtime.attach("capture", capture_widget)
    status = ActionCvSessionUiStatus(
        status="needs_review",
        label="Нужен review",
        tooltip="Есть кандидаты объектов, которые нужно подтвердить или исправить.",
        color_token="accent",
        icon_name="badge-check",
        actions_total=2,
        actions_done=1,
        review_total=1,
        accepted_total=0,
        failed_total=0,
        candidate_total=3,
        items=(
            ActionCvActionUiStatus(
                action_id="act_1",
                status="needs_review",
                label="Нужен review",
                tooltip="Action act_1: Нужен review.",
                color_token="accent",
                icon_name="badge-check",
                candidates_total=2,
                accepted_total=0,
                exported_total=0,
                rejected_total=0,
                diagnostics_errors=0,
                diagnostics_warnings=1,
                latest_run_id="run_1",
                latest_plan_id="plan_1",
                primary_candidate_id="cand_1",
                metadata={"llm_status": "parsed"},
            ),
        ),
    )
    monkeypatch.setattr(capture_artifacts_module, "build_action_cv_status", lambda *args, **kwargs: status)
    opened_urls = []
    monkeypatch.setattr(
        capture_adapter_module.QDesktopServices,
        "openUrl",
        lambda url: opened_urls.append(url.toLocalFile()) or True,
    )

    explain = runtime.preview_action(ActionRequest(kind="capture.explain_action_cv_review_state"))
    opened = apply_previewed_capture(runtime, ActionRequest(kind="capture.open_action_cv_exports_folder"))

    assert explain.status is ActionStatus.PREVIEW
    review_state = explain.preview_payload["action_cv_review_state"]
    assert review_state["session"]["status"] == "needs_review"
    assert review_state["selected_action"]["action_id"] == "act_1"
    assert explain.preview_payload["context_summary"]["selected_action_status"] == "needs_review"
    assert opened.status is ActionStatus.APPLIED
    assert [Path(path) for path in opened_urls] == [exports_dir]


def test_capture_open_action_cv_exports_folder_blocks_without_exports_dir(monkeypatch, tmp_path):
    from screen_selector.cv.action_consumer.ui.status_model import ActionCvSessionUiStatus

    runtime = AIAgentRuntime(settings_manager=_FakeSettingsManager())
    recording_dir = tmp_path / "capture_session"
    action_cv_dir = recording_dir / "action_cv"
    (action_cv_dir / "review").mkdir(parents=True)
    (action_cv_dir / "diagnostics").mkdir()
    (action_cv_dir / "manifest.json").write_text(
        json.dumps(
            {
                "session_id": "session_001",
                "artifacts": {"review": "review"},
                "stats": {},
                "diagnostics": [],
            }
        ),
        encoding="utf-8",
    )
    capture_widget = _FakeCaptureWidget(recording_output_dir=str(recording_dir))
    runtime.attach("capture", capture_widget)
    monkeypatch.setattr(
        capture_artifacts_module,
        "build_action_cv_status",
        lambda *args, **kwargs: ActionCvSessionUiStatus(
            status="ready",
            label="Готово",
            tooltip="",
            color_token="neutral",
            icon_name="circle",
        ),
    )

    result = apply_previewed_capture(runtime, ActionRequest(kind="capture.open_action_cv_exports_folder"))

    assert result.status is ActionStatus.BLOCKED
    assert result.error_code == "agent.capture.action_cv_exports_folder_missing"


def test_capture_explain_action_cv_llm_artifacts_and_open_folders(monkeypatch, tmp_path):
    runtime = AIAgentRuntime(settings_manager=_FakeSettingsManager())
    recording_dir = tmp_path / "capture_session"
    action_cv_dir = recording_dir / "action_cv"
    diagnostics_dir = action_cv_dir / "diagnostics"
    requests_dir = action_cv_dir / "llm" / "requests"
    responses_dir = action_cv_dir / "llm" / "responses"
    images_dir = action_cv_dir / "llm" / "images"
    diagnostics_dir.mkdir(parents=True)
    requests_dir.mkdir(parents=True)
    responses_dir.mkdir(parents=True)
    images_dir.mkdir(parents=True)
    (action_cv_dir / "manifest.json").write_text(
        json.dumps(
            {
                "session_id": "session_001",
                "artifacts": {"llm": "llm", "diagnostics": "diagnostics"},
                "stats": {"llm_requests_total": 1},
                "diagnostics": [],
            }
        ),
        encoding="utf-8",
    )
    (requests_dir / "llm_req_act_1.json").write_text(
        json.dumps({"request_id": "llm_req_act_1", "action_id": "act_1"}),
        encoding="utf-8",
    )
    (responses_dir / "llm_req_act_1.response.json").write_text(
        json.dumps(
            {
                "request_id": "llm_req_act_1",
                "action_id": "act_1",
                "status": "parsed",
                "model": "fake-model",
            }
        ),
        encoding="utf-8",
    )
    (diagnostics_dir / "llm_planning_queue.json").write_text(
        json.dumps(
            {
                "cancelled": False,
                "items": [
                    {
                        "action_id": "act_1",
                        "request": "llm/requests/llm_req_act_1.json",
                        "response": "llm/responses/llm_req_act_1.response.json",
                        "status": "parsed",
                    },
                    {"action_id": "act_2", "status": "blocked_privacy"},
                ],
            }
        ),
        encoding="utf-8",
    )
    (images_dir / "llm_req_act_1.png").write_bytes(b"not-a-real-image")
    capture_widget = _FakeCaptureWidget(recording_output_dir=str(recording_dir))
    runtime.attach("capture", capture_widget)
    opened_urls = []
    monkeypatch.setattr(
        capture_adapter_module.QDesktopServices,
        "openUrl",
        lambda url: opened_urls.append(url.toLocalFile()) or True,
    )

    explain = runtime.preview_action(ActionRequest(kind="capture.explain_action_cv_llm_artifacts"))
    diagnostics_opened = apply_previewed_capture(runtime, ActionRequest(kind="capture.open_action_cv_diagnostics_folder"))
    requests_opened = apply_previewed_capture(runtime, ActionRequest(kind="capture.open_action_cv_llm_requests_folder"))
    responses_opened = apply_previewed_capture(runtime, ActionRequest(kind="capture.open_action_cv_llm_responses_folder"))

    llm_artifacts = explain.preview_payload["action_cv_llm_artifacts"]
    assert explain.status is ActionStatus.PREVIEW
    assert llm_artifacts["request_count"] == 1
    assert llm_artifacts["response_count"] == 1
    assert llm_artifacts["queue_status_counts"] == {"blocked_privacy": 1, "parsed": 1}
    assert llm_artifacts["selected_action_id"] == "act_1"
    assert llm_artifacts["selected_action_queue_status"] == "parsed"
    assert llm_artifacts["llm_image_count"] == 1
    assert diagnostics_opened.status is ActionStatus.APPLIED
    assert requests_opened.status is ActionStatus.APPLIED
    assert responses_opened.status is ActionStatus.APPLIED
    assert [Path(path) for path in opened_urls] == [diagnostics_dir, requests_dir, responses_dir]


def test_capture_open_action_cv_llm_requests_folder_blocks_when_missing(tmp_path):
    runtime = AIAgentRuntime(settings_manager=_FakeSettingsManager())
    recording_dir = tmp_path / "capture_session"
    action_cv_dir = recording_dir / "action_cv"
    diagnostics_dir = action_cv_dir / "diagnostics"
    diagnostics_dir.mkdir(parents=True)
    (action_cv_dir / "manifest.json").write_text(
        json.dumps(
            {
                "session_id": "session_001",
                "artifacts": {"diagnostics": "diagnostics"},
                "stats": {},
                "diagnostics": [],
            }
        ),
        encoding="utf-8",
    )
    capture_widget = _FakeCaptureWidget(recording_output_dir=str(recording_dir))
    runtime.attach("capture", capture_widget)

    result = apply_previewed_capture(runtime, ActionRequest(kind="capture.open_action_cv_llm_requests_folder"))

    assert result.status is ActionStatus.BLOCKED
    assert result.error_code == "agent.capture.action_cv_llm_requests_folder_missing"


def test_capture_action_cv_request_preview_and_apply():
    runtime = AIAgentRuntime(settings_manager=_FakeSettingsManager())
    capture_widget = _FakeCaptureWidget(
        source_type="screen",
        recording_strategy="action_sequence",
        action_cv_dir="C:/tmp/action_cv_session",
        retry_result=True,
    )
    runtime.attach("capture", capture_widget)

    preview = runtime.preview_action(ActionRequest(kind="capture.create_action_cv_consumer_request"))
    applied = apply_previewed_capture(runtime,
        ActionRequest(kind="capture.create_action_cv_consumer_request", confirmed=True)
    )

    assert preview.status is ActionStatus.PREVIEW
    assert preview.requires_confirmation is True
    assert preview.preview_payload["context_summary"]["recording_strategy"] == "action_sequence"
    assert applied.status is ActionStatus.APPLIED
    assert applied.output_payload["request_accepted"] is True
    assert applied.output_payload["execution_verified"] is False
    assert applied.output_payload["terminal"] is False
    assert capture_widget.retry_calls == [
        {"recording_dir": "C:/tmp/action_cv_session", "action_id": "", "action_ids": ()}
    ]


def test_capture_action_cv_request_blocks_on_source_strategy_mismatch():
    runtime = AIAgentRuntime(settings_manager=_FakeSettingsManager())
    capture_widget = _FakeCaptureWidget(
        source_type="media_files",
        recording_strategy="timed",
        action_cv_dir="",
    )
    runtime.attach("capture", capture_widget)

    result = runtime.preview_action(ActionRequest(kind="capture.create_action_cv_consumer_request"))

    assert result.status is ActionStatus.BLOCKED
    assert result.error_code == "agent.capture.action_cv_source_strategy_mismatch"


def test_capture_action_cv_review_open_and_settings_use_main_window_binding():
    runtime = AIAgentRuntime(settings_manager=_FakeSettingsManager())
    capture_widget = _FakeCaptureWidget(
        source_type="screen",
        recording_strategy="action_sequence",
        action_cv_dir="C:/tmp/action_cv_session",
    )
    review_dock = _FakeActionCvReviewDock()
    review_widget = _FakeActionCvReviewWidget()
    main_window = SimpleNamespace(
        screen_capture_widget=capture_widget,
        action_cv_review_dock=review_dock,
        action_cv_review_widget=review_widget,
        canvas_controller=SimpleNamespace(),
    )
    runtime.attach("selector_main_window", main_window)
    runtime.attach("screen_capture_widget", capture_widget)

    review_preview = runtime.preview_action(ActionRequest(kind="capture.open_action_cv_review"))
    review_result = apply_previewed_capture(runtime, ActionRequest(kind="capture.open_action_cv_review"))
    settings_result = apply_previewed_capture(runtime, ActionRequest(kind="capture.open_action_cv_llm_settings"))

    assert review_preview.status is ActionStatus.PREVIEW
    assert review_result.status is ActionStatus.APPLIED
    assert review_widget.recording_dirs == ["C:/tmp/action_cv_session"]
    assert review_widget.action_payloads[0]["action_id"] == "act_1"
    assert review_dock.visible_calls == [True]
    assert review_dock.raise_calls == 1
    assert review_dock.activate_calls == 1
    assert settings_result.status is ActionStatus.APPLIED
    assert capture_widget.settings_pages[-1] == "action_cv_llm"


def test_capture_import_action_cv_project_graph_uses_importer(monkeypatch):
    from screen_selector.selector.application.element_commands import ElementCommandService
    monkeypatch.setattr(ElementCommandService, "capture_turn_revision", lambda self: SimpleNamespace(digest="canvas-1"))
    runtime = AIAgentRuntime(settings_manager=_FakeSettingsManager())
    capture_widget = _FakeCaptureWidget(
        source_type="screen",
        recording_strategy="action_sequence",
        action_cv_dir="C:/tmp/action_cv_session",
    )
    review_widget = _FakeActionCvReviewWidget()
    canvas_controller = SimpleNamespace()
    main_window = SimpleNamespace(
        screen_capture_widget=capture_widget,
        action_cv_review_dock=_FakeActionCvReviewDock(),
        action_cv_review_widget=review_widget,
        canvas_controller=canvas_controller,
    )
    captured = {}

    class _FakeImporter:
        @classmethod
        def for_recording(cls, recording_dir):
            captured["recording_dir"] = recording_dir
            return cls()

        def import_into_canvas_controller(self, controller):
            captured["controller"] = controller
            return SimpleNamespace(
                to_dict=lambda: {
                    "imported_total": 2,
                    "added_total": 1,
                    "updated_total": 1,
                    "skipped_total": 0,
                }
            )

    monkeypatch.setattr(capture_adapter_module, "ActionCvProjectGraphImporter", _FakeImporter)
    runtime.attach("selector_main_window", main_window)
    runtime.attach("screen_capture_widget", capture_widget)

    preview = runtime.preview_action(ActionRequest(kind="capture.import_action_cv_project_graph"))
    applied = apply_previewed_capture(runtime,
        ActionRequest(kind="capture.import_action_cv_project_graph", confirmed=True)
    )

    assert preview.status is ActionStatus.PREVIEW
    assert preview.requires_confirmation is True
    assert applied.status is ActionStatus.APPLIED
    assert captured["recording_dir"] == "C:/tmp/action_cv_session"
    assert captured["controller"] is canvas_controller
    assert applied.output_payload["import_result"]["imported_total"] == 2
    assert review_widget.import_results[0]["updated_total"] == 1


def test_runtime_routes_capture_explain_action_cv_artifacts_without_llm(tmp_path):
    runtime = AIAgentRuntime(settings_manager=_FakeSettingsManager())
    recording_dir = tmp_path / "capture_session"
    action_cv_dir = recording_dir / "action_cv"
    (action_cv_dir / "review").mkdir(parents=True)
    (action_cv_dir / "exports").mkdir()
    (action_cv_dir / "diagnostics").mkdir()
    (action_cv_dir / "manifest.json").write_text(
        json.dumps(
            {
                "session_id": "session_001",
                "artifacts": {"review": "review", "exports": "exports"},
                "stats": {"accepted": 1},
                "diagnostics": [{"code": "warn_1"}],
            }
        ),
        encoding="utf-8",
    )
    runtime.attach("capture", _FakeCaptureWidget(recording_output_dir=str(recording_dir)))

    response = runtime.accept_user_task("объясни action cv artifacts", source="capture", context=_capture_context())

    assert response.diagnostics["code"] == "agent.capture.explain_action_cv_artifacts"
    assert response.diagnostics["status"] == "preview"
    assert "action cv" in response.answer.lower()


def test_runtime_routes_capture_open_action_cv_artifacts_folder_to_proposed_action():
    runtime = AIAgentRuntime(settings_manager=_FakeSettingsManager())
    runtime.attach("capture", _FakeCaptureWidget(recording_output_dir="C:/tmp/capture_session"))

    response = runtime.accept_user_task(
        "открой папку action cv artifacts",
        source="capture",
        context=_capture_context(),
    )

    assert response.diagnostics["code"] == "agent.capture.open_action_cv_artifacts_folder_suggested"
    assert response.diagnostics["status"] == "blocked"
    assert response.diagnostics["error_code"] == "agent.capture.action_cv_artifacts_missing"


def test_runtime_routes_capture_explain_action_cv_review_state_without_llm(monkeypatch, tmp_path):
    from screen_selector.cv.action_consumer.ui.status_model import ActionCvActionUiStatus, ActionCvSessionUiStatus

    runtime = AIAgentRuntime(settings_manager=_FakeSettingsManager())
    recording_dir = tmp_path / "capture_session"
    action_cv_dir = recording_dir / "action_cv"
    (action_cv_dir / "review").mkdir(parents=True)
    (action_cv_dir / "exports").mkdir()
    (action_cv_dir / "diagnostics").mkdir()
    (action_cv_dir / "manifest.json").write_text(
        json.dumps(
            {
                "session_id": "session_001",
                "artifacts": {"review": "review", "exports": "exports"},
                "stats": {"accepted": 1},
                "diagnostics": [{"code": "warn_1"}],
            }
        ),
        encoding="utf-8",
    )
    runtime.attach("capture", _FakeCaptureWidget(recording_output_dir=str(recording_dir)))
    status = ActionCvSessionUiStatus(
        status="needs_review",
        label="Нужен review",
        tooltip="Есть кандидаты объектов, которые нужно подтвердить или исправить.",
        color_token="accent",
        icon_name="badge-check",
        actions_total=2,
        actions_done=1,
        review_total=1,
        accepted_total=0,
        failed_total=0,
        candidate_total=3,
        items=(
            ActionCvActionUiStatus(
                action_id="act_1",
                status="needs_review",
                label="Нужен review",
                tooltip="Action act_1: Нужен review.",
                color_token="accent",
                icon_name="badge-check",
                candidates_total=2,
                accepted_total=0,
                exported_total=0,
                rejected_total=0,
                diagnostics_errors=0,
                diagnostics_warnings=1,
                latest_run_id="run_1",
                latest_plan_id="plan_1",
                primary_candidate_id="cand_1",
                metadata={"llm_status": "parsed"},
            ),
        ),
    )
    monkeypatch.setattr(capture_artifacts_module, "build_action_cv_status", lambda *args, **kwargs: status)

    response = runtime.accept_user_task(
        "объясни action cv review state",
        source="capture",
        context=_capture_context(),
    )

    assert response.diagnostics["code"] == "agent.capture.explain_action_cv_review_state"
    assert response.diagnostics["status"] == "preview"
    assert "review" in response.answer.lower()


def test_runtime_routes_capture_open_action_cv_exports_folder_to_proposed_action():
    runtime = AIAgentRuntime(settings_manager=_FakeSettingsManager())
    runtime.attach("capture", _FakeCaptureWidget(recording_output_dir="C:/tmp/capture_session"))

    response = runtime.accept_user_task(
        "открой папку action cv exports",
        source="capture",
        context=_capture_context(),
    )

    assert response.diagnostics["code"] == "agent.capture.open_action_cv_exports_folder_suggested"
    assert response.diagnostics["status"] == "blocked"
    assert response.diagnostics["error_code"] == "agent.capture.action_cv_artifacts_missing"


def test_runtime_routes_capture_explain_action_cv_llm_artifacts_without_llm(tmp_path):
    runtime = AIAgentRuntime(settings_manager=_FakeSettingsManager())
    recording_dir = tmp_path / "capture_session"
    action_cv_dir = recording_dir / "action_cv"
    diagnostics_dir = action_cv_dir / "diagnostics"
    requests_dir = action_cv_dir / "llm" / "requests"
    responses_dir = action_cv_dir / "llm" / "responses"
    images_dir = action_cv_dir / "llm" / "images"
    diagnostics_dir.mkdir(parents=True)
    requests_dir.mkdir(parents=True)
    responses_dir.mkdir(parents=True)
    images_dir.mkdir(parents=True)
    (action_cv_dir / "manifest.json").write_text(
        json.dumps(
            {
                "session_id": "session_001",
                "artifacts": {"llm": "llm", "diagnostics": "diagnostics"},
                "stats": {"llm_requests_total": 1},
                "diagnostics": [],
            }
        ),
        encoding="utf-8",
    )
    (requests_dir / "llm_req_act_1.json").write_text(
        json.dumps({"request_id": "llm_req_act_1", "action_id": "act_1"}),
        encoding="utf-8",
    )
    (responses_dir / "llm_req_act_1.response.json").write_text(
        json.dumps({"request_id": "llm_req_act_1", "action_id": "act_1", "status": "parsed"}),
        encoding="utf-8",
    )
    (diagnostics_dir / "llm_planning_queue.json").write_text(
        json.dumps({"cancelled": False, "items": [{"action_id": "act_1", "status": "parsed"}]}),
        encoding="utf-8",
    )
    runtime.attach("capture", _FakeCaptureWidget(recording_output_dir=str(recording_dir)))

    response = runtime.accept_user_task(
        "объясни action cv llm artifacts",
        source="capture",
        context=_capture_context(),
    )

    assert response.diagnostics["code"] == "agent.capture.explain_action_cv_llm_artifacts"
    assert response.diagnostics["status"] == "preview"
    assert "llm" in response.answer.lower()


def test_runtime_routes_capture_open_action_cv_llm_folders_to_proposed_actions():
    runtime = AIAgentRuntime(settings_manager=_FakeSettingsManager())
    runtime.attach("capture", _FakeCaptureWidget(recording_output_dir="C:/tmp/capture_session"))

    diagnostics_response = runtime.accept_user_task(
        "open action cv llm diagnostics folder",
        source="capture",
        context=_capture_context(),
    )
    requests_response = runtime.accept_user_task(
        "open action cv llm requests folder",
        source="capture",
        context=_capture_context(),
    )
    responses_response = runtime.accept_user_task(
        "open action cv llm responses folder",
        source="capture",
        context=_capture_context(),
    )

    assert diagnostics_response.diagnostics["code"] == "agent.capture.open_action_cv_diagnostics_folder_suggested"
    assert diagnostics_response.diagnostics["status"] == "blocked"
    assert requests_response.diagnostics["code"] == "agent.capture.open_action_cv_llm_requests_folder_suggested"
    assert requests_response.diagnostics["status"] == "blocked"
    assert responses_response.diagnostics["code"] == "agent.capture.open_action_cv_llm_responses_folder_suggested"
    assert responses_response.diagnostics["status"] == "blocked"


def test_runtime_routes_capture_send_frames_to_cv_to_proposed_action():
    runtime = AIAgentRuntime(settings_manager=_FakeSettingsManager())
    runtime.attach("capture", _FakeCaptureWidget(frame_count=12, source_type="media_files"))

    response = runtime.accept_user_task(
        "передай capture frames в cv",
        source="capture",
        context=_capture_context(),
    )

    assert response.diagnostics["code"] == "agent.capture.send_frames_to_cv_suggested"
    assert response.diagnostics["status"] == "preview"
    assert response.proposed_actions[0].kind == "capture.send_frames_to_cv"


def test_runtime_routes_capture_open_action_cv_review_to_proposed_action():
    runtime = AIAgentRuntime(settings_manager=_FakeSettingsManager())
    capture_widget = _FakeCaptureWidget(
        source_type="screen",
        recording_strategy="action_sequence",
        action_cv_dir="C:/tmp/action_cv_session",
    )
    review_dock = _FakeActionCvReviewDock()
    review_widget = _FakeActionCvReviewWidget()
    main_window = SimpleNamespace(
        screen_capture_widget=capture_widget,
        action_cv_review_dock=review_dock,
        action_cv_review_widget=review_widget,
    )
    runtime.attach("selector_main_window", main_window)
    runtime.attach("screen_capture_widget", capture_widget)

    response = runtime.accept_user_task(
        "open action cv review",
        source="capture",
        context=_capture_context(),
    )

    assert response.diagnostics["code"] == "agent.capture.open_action_cv_review_suggested"
    assert response.proposed_actions[0].kind == "capture.open_action_cv_review"


def test_runtime_routes_capture_open_action_cv_llm_settings_to_proposed_action():
    runtime = AIAgentRuntime(settings_manager=_FakeSettingsManager())
    capture_widget = _FakeCaptureWidget(
        source_type="screen",
        recording_strategy="action_sequence",
        action_cv_dir="C:/tmp/action_cv_session",
    )
    review_dock = _FakeActionCvReviewDock()
    review_widget = _FakeActionCvReviewWidget()
    main_window = SimpleNamespace(
        screen_capture_widget=capture_widget,
        action_cv_review_dock=review_dock,
        action_cv_review_widget=review_widget,
    )
    runtime.attach("selector_main_window", main_window)
    runtime.attach("screen_capture_widget", capture_widget)

    response = runtime.accept_user_task(
        "open action cv llm settings",
        source="capture",
        context=_capture_context(),
    )

    assert response.diagnostics["code"] == "agent.capture.open_action_cv_llm_settings_suggested"
    assert response.proposed_actions[0].kind == "capture.open_action_cv_llm_settings"


def test_runtime_routes_capture_create_action_cv_request_to_proposed_action():
    runtime = AIAgentRuntime(settings_manager=_FakeSettingsManager())
    capture_widget = _FakeCaptureWidget(
        source_type="screen",
        recording_strategy="action_sequence",
        action_cv_dir="C:/tmp/action_cv_session",
    )
    runtime.attach("capture", capture_widget)

    response = runtime.accept_user_task(
        "create action cv consumer request",
        source="capture",
        context=_capture_context(),
    )

    assert response.diagnostics["code"] == "agent.capture.create_action_cv_consumer_request_suggested"
    assert response.proposed_actions[0].kind == "capture.create_action_cv_consumer_request"


def test_runtime_routes_capture_import_action_cv_graph_to_proposed_action(monkeypatch):
    from screen_selector.selector.application.element_commands import ElementCommandService
    monkeypatch.setattr(ElementCommandService, "capture_turn_revision", lambda self: SimpleNamespace(digest="canvas-1"))
    runtime = AIAgentRuntime(settings_manager=_FakeSettingsManager())
    capture_widget = _FakeCaptureWidget(
        source_type="screen",
        recording_strategy="action_sequence",
        action_cv_dir="C:/tmp/action_cv_session",
    )
    review_widget = _FakeActionCvReviewWidget()
    main_window = SimpleNamespace(
        screen_capture_widget=capture_widget,
        action_cv_review_dock=_FakeActionCvReviewDock(),
        action_cv_review_widget=review_widget,
        canvas_controller=SimpleNamespace(),
    )
    runtime.attach("selector_main_window", main_window)
    runtime.attach("screen_capture_widget", capture_widget)

    response = runtime.accept_user_task(
        "import action cv project graph",
        source="capture",
        context=_capture_context(),
    )

    assert response.diagnostics["code"] == "agent.capture.import_action_cv_project_graph_suggested"
    assert response.proposed_actions[0].kind == "capture.import_action_cv_project_graph"
