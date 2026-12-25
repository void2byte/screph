from __future__ import annotations

import json
import threading
import time
from pathlib import Path
from types import SimpleNamespace

import pytest
from PySide6.QtCore import QEventLoop, QRect, QTimer
from PySide6.QtGui import QColor, QPixmap
from PySide6.QtWidgets import QApplication, QWidget
from shiboken6 import isValid

from screen_selector.capture.application.action_event_stream import (
    PollingUserActionEventStream,
    UserActionEvent,
    Win32LowLevelHookUserActionEventStream,
    Win32RawInputUserActionEventStream,
)
from screen_selector.capture.application.action_sequence_capture_controller import (
    ActionSequenceCaptureController,
)
from screen_selector.capture.application.recording_controller import RecordingController
from screen_selector.capture.application.automation_context_exporter import (
    AutomationContextExporter,
)
from automation_runtime.windows_ui.qt_observer import WindowsUiObserver
from screen_selector.capture.application.user_action_recorder import UserInputSnapshot
from screen_selector.capture.domain import capture_settings as capture_settings_module
from screen_selector.capture.domain.capture_settings import CaptureSettings
from screen_selector.capture.domain.action_frame_index import ActionFrameIndex
from screen_selector.capture.domain.frame_manager import FrameManager
from screen_selector.capture.domain.statistics_manager import StatisticsManager
from screen_selector.capture.model import ScreenCaptureModel
from screen_selector.capture.controller import ScreenCaptureController
from screen_selector.capture.domain.image_series import create_image_series_directory
from screen_selector.capture.modes.simple.simple_capture_processor import (
    CaptureSettings as ImageCaptureSettings,
)


_APP = QApplication.instance() or QApplication([])


def _stop_and_wait(controller: ActionSequenceCaptureController) -> None:
    loop = QEventLoop()
    controller.recording_stopped.connect(loop.quit)
    controller.stop_recording()
    if controller.recording_state == "stopping":
        QTimer.singleShot(5000, loop.quit)
        loop.exec()
    assert controller.recording_state == "stopped"


def _capture_cleanup_shell(
    owner: QWidget, model: ScreenCaptureModel, action, *, recording=None, source=None,
):
    idle = SimpleNamespace(
        is_recording=False, is_stream_active=False, is_playing=False,
        recording_state="stopped", cleanup=lambda: None,
    )
    return SimpleNamespace(
        _cleanup_started=False,
        desktop_capture_usage=SimpleNamespace(request_close=lambda: None),
        _window_registry=SimpleNamespace(release=lambda _session: None),
        window_capture_session=object(),
        _capture_recovery=SimpleNamespace(close=lambda: None),
        _preview_sync_timer=QTimer(owner),
        _pending_preview_frame_index=None,
        _pending_preview_scheduled_at=None,
        recording_controller=recording or idle,
        action_sequence_controller=action,
        source_controller=source or idle,
        playback_controller=idle,
        export_controller=idle,
        capture_mode_controller=idle,
        action_cv_consumer_controller=idle,
        user_action_recorder=idle,
        view=idle,
        model=model,
        _cancel_video_cut_worker=lambda: None,
    )


class _FakeWindowsUiObserver(WindowsUiObserver):
    def __init__(self):
        super().__init__()
        self.observations = {}
        self.starts = 0

    def start(self):
        self.starts += 1

    def observe(self, event, region, *, expected_window=None):
        self.last_region = region
        evidence = {"schema": "screph.windows-ui-observation.v1", "status": "pending",
                    "source_event_id": event["event_id"], "event_time_ms": event["time_ms"]}
        self.observations[event["event_id"]] = evidence
        return evidence

    def complete(self, event_id, **result):
        evidence = self.observations[event_id]
        evidence.update(result)
        self.observation_ready.emit(event_id, evidence)

    def close(self):
        for event_id, evidence in self.observations.items():
            if evidence["status"] == "pending":
                self.complete(event_id, status="unavailable", reason="cancelled")


@pytest.mark.parametrize("grouped_text", [False, True])
def test_windows_ui_preserves_press_identity_through_grouping_and_export(tmp_path, grouped_text):
    settings = CaptureSettings(settings_manager=_FakeSettingsManager())
    settings.set_recording_strategy("action_sequence")
    settings.update_action_sequence_settings(
        capture_after_delay_ms=0, min_ms_between_action_frames=0,
        classify_mouse_clicks=True, group_text_input=grouped_text,
    )
    settings.update_automation_context_settings(capture_windows_ui=True, agent_export_mode="redacted")
    observer = _FakeWindowsUiObserver()
    index = ActionFrameIndex()
    stream = PollingUserActionEventStream(input_provider=_FakeInputProvider([_snapshot(10, 20)]))
    controller = ActionSequenceCaptureController(
        FrameManager(), StatisticsManager(), settings, event_stream=stream,
        action_frame_index=index, windows_ui_observer=observer,
    )
    controller._image_sequence_processor = _FakeProcessor(tmp_path)
    controller.set_capture_region(QRect(0, 0, 100, 80))
    try:
        controller.start_recording()
        assert observer.starts == 1
        # Settings apply on the next session, not halfway through this recording.
        settings.update_automation_context_settings(capture_windows_ui=False)
        for n, event_type in enumerate(
            ("key_down", "key_up") if grouped_text else ("mouse_button_down", "mouse_button_up"), 1
        ):
            controller._on_action_event(UserActionEvent(
                event_id=f"evt_{n}", action_id=f"act_{n}", type=event_type,
                time_ms=n * 10, time_seconds=n / 100, source="test",
                x=10, y=20, key="A" if grouped_text else None,
                button=None if grouped_text else "left",
            ))
        observer.complete(
            "evt_1", status="ok", target={"name": "Private window label", "control_type": "ControlType.Edit"},
            ancestors=[{"name": "Private ancestor", "automation_id": "editor"}],
        )
        _stop_and_wait(controller)
        folder = Path(controller.get_recording_output_dir()) / "automation_context"
        trace = json.loads((folder / "derived/task_trace.json").read_text(encoding="utf-8"))
        step = next(s for s in trace["steps"] if s["event"].get("uia"))
        assert step["event"]["type"] == ("text_input" if grouped_text else "mouse_click")
        assert step["event"]["uia"]["source_event_id"] == "evt_1"
        assert step["event"]["uia"]["event_time_ms"] == 10
        frames = [r for r in index.records() if r.event_id == "evt_1"]
        assert frames and all(r.uia["status"] == "ok" for r in frames)
        exported = (folder / "agent/context.json").read_text(encoding="utf-8")
        assert "Private window label" not in exported and "Private ancestor" not in exported
        agent_context = json.loads(exported)
        assert "windows_ui_guidance" in agent_context
        agent_uia = next(s["event"]["uia"] for s in agent_context["steps"] if "uia" in s["event"])
        assert agent_uia["ancestors"][0]["automation_id"] == "[text_redacted]"
        assert "Windows UI: ok" in (folder / "agent/context_summary.md").read_text(encoding="utf-8")
    finally:
        controller.cleanup()
        observer.deleteLater()


def test_windows_ui_pending_observation_is_cancelled_before_capture_export(tmp_path):
    settings = CaptureSettings(settings_manager=_FakeSettingsManager())
    settings.set_recording_strategy("action_sequence")
    settings.update_action_sequence_settings(group_text_input=False, classify_key_clicks=False)
    settings.update_automation_context_settings(capture_windows_ui=True)
    observer = _FakeWindowsUiObserver()
    controller = ActionSequenceCaptureController(
        FrameManager(), StatisticsManager(), settings,
        event_stream=PollingUserActionEventStream(input_provider=_FakeInputProvider([_snapshot(0, 0)])),
        windows_ui_observer=observer,
    )
    controller._image_sequence_processor = _FakeProcessor(tmp_path)
    controller.set_capture_region(QRect(0, 0, 100, 80))
    try:
        controller.start_recording()
        controller._on_action_event(UserActionEvent(
            event_id="first", action_id="first", type="key_down", key="F1",
            time_ms=10, time_seconds=.01, source="test",
        ))
        _stop_and_wait(controller)
        folder = Path(controller.get_recording_output_dir()) / "automation_context"
        trace = json.loads((folder / "derived/task_trace.json").read_text(encoding="utf-8"))
        assert trace["steps"][0]["event"]["uia"]["reason"] == "cancelled"
        assert not (folder / "agent/context.json").exists()
    finally:
        controller.cleanup()
        observer.deleteLater()


def test_windows_ui_uses_physical_capture_scope_and_pins_window_identity(monkeypatch):
    from types import SimpleNamespace
    from screph_capture.contracts import PhysicalRect
    import screen_selector.capture.application.action_sequence_capture_controller as module

    settings = CaptureSettings(settings_manager=_FakeSettingsManager())
    controller = ActionSequenceCaptureController(
        FrameManager(), StatisticsManager(), settings,
        event_stream=PollingUserActionEventStream(input_provider=_FakeInputProvider([_snapshot(0, 0)])),
    )
    controller._capture_region = QRect(-200, 10, 100, 80)
    monkeypatch.setattr(module, "qt_logical_rect_to_physical", lambda rect: PhysicalRect(-400, 20, 200, 160))
    assert controller._windows_ui_capture_scope() == ((-400, 20, 200, 160), None)
    settings.update_capture_scope_settings(mode="selected_window")
    from screph_capture.window_target import WindowReference
    reference = WindowReference("win32", "a" * 32, "b" * 32, 12)
    controller._current_processor = SimpleNamespace(get_last_window_info=lambda: SimpleNamespace(reference=reference, process_id=34), get_last_frame_context=lambda: {
        "capture_scope_mode": "selected_window",
        "capture_target": {"coordinate_space": "screen_physical_px", "kind": "window",
                           "rect": {"x": -300, "y": 0, "w": 200, "h": 180},
                           "source_id": reference.source_id},
    })
    assert controller._windows_ui_capture_scope() == ((-300, 0, 200, 180), {"hwnd": 12, "process_id": 34})
    controller._current_processor.get_last_frame_context = lambda: {"capture_target_error": {"kind": "window_rect_mismatch"}}
    assert controller._windows_ui_capture_scope() == (None, None)
    controller.cleanup()


class _FakeSettingsManager:
    def __init__(self):
        self.values = {}

    def get_setting(self, key, default=None, expected_type=None):
        value = self.values.get(key, default)
        if expected_type is not None and value is not None:
            return expected_type(value)
        return value

    def set_setting(self, key, value):
        self.values[key] = value
        return True


class _FakeInputProvider:
    def __init__(self, snapshots: list[UserInputSnapshot]):
        self.snapshots = snapshots
        self.index = 0

    def snapshot(self) -> UserInputSnapshot:
        snapshot = self.snapshots[min(self.index, len(self.snapshots) - 1)]
        self.index += 1
        return snapshot


class _FakeProcessor:
    def __init__(self, output_dir: Path):
        self.settings = ImageCaptureSettings()
        self.settings.output_dir = str(output_dir)
        self.current_series_dir = None
        self.frame_index = 0
        self.capture_region = None

    def set_capture_region(self, region):
        self.capture_region = region

    def prepare_capture(self, region):
        self.set_capture_region(region)
        return True

    def stop_capture(self):
        pass

    def cleanup(self):
        pass

    def capture_frame(self, region):
        pixmap = QPixmap(16, 12)
        pixmap.fill(QColor(20, 40, 60))
        return pixmap

    def get_last_frame_context(self):
        return {}

    def begin_output_series(self):
        self.current_series_dir = create_image_series_directory(self.settings.output_dir)
        self.frame_index = 0
        return self.current_series_dir


def _snapshot(
    x: int,
    y: int,
    *,
    mouse_buttons: set[str] | None = None,
    keys: set[str] | None = None,
) -> UserInputSnapshot:
    return UserInputSnapshot(
        x=x,
        y=y,
        mouse_buttons=frozenset(mouse_buttons or set()),
        keys=frozenset(keys or set()),
    )


@pytest.mark.parametrize("phase", ["press", "text", "ring"])
def test_deferred_action_frame_keeps_capture_time_metadata_and_physical_region(tmp_path, phase):
    from copy import deepcopy
    settings = CaptureSettings(settings_manager=_FakeSettingsManager())
    settings.update_action_sequence_settings(capture_session_start_frame=False, capture_session_stop_frame=False,
        capture_before_strategy="ring_buffer" if phase == "ring" else "none", capture_after_delay_ms=0)
    manager = FrameManager()
    controller = ActionSequenceCaptureController(manager, StatisticsManager(), settings,
        event_stream=PollingUserActionEventStream(input_provider=_FakeInputProvider([_snapshot(10, 20)])))
    processor = _FakeProcessor(tmp_path)
    original = {
        "capture_scope_mode": "selected_window", "capture_origin": {"x": -500, "y": 40},
        "capture_target": {
            "kind": "window", "coordinate_space": "screen_physical_px",
            "rect": {"x": -500, "y": 40, "w": 16, "h": 12},
            "window_hint": {"provider": "x11", "title": "At capture", "class_name": "Target"},
            "provider": "x11", "source_id": "captured-claim", "geometry_revision": 7,
            "sequence": 4, "captured_at_ns": 123456,
        },
    }
    current = deepcopy(original)
    processor.get_last_frame_context = lambda: current
    controller._image_sequence_processor = processor
    controller.set_capture_region(QRect(10, 20, 100, 80))
    controller.start_recording()

    def send(kind, **fields):
        moment = controller._elapsed_ms() + 50
        controller._on_action_event(UserActionEvent(event_id="event", action_id="action", type=kind,
            time_ms=moment, time_seconds=moment / 1000, source="test", **fields))

    # The frame is held in memory while its event waits for the release or for the end of the text.
    if phase == "text":
        send("key_down", key="A")
    else:
        send("mouse_button_down", button="left", x=-490, y=45)
    current["capture_target"]["rect"]["x"] = 900
    current["capture_target"]["sequence"] = 99
    current["capture_target"]["window_hint"]["title"] = "Later title"
    controller._sequence.flush("test")
    record = controller._frame_records[0]
    assert record["phase"] == {"press": "action", "text": "before", "ring": "before"}[phase]
    assert manager.get_frame_metadata(record["frame_index"]) == original
    assert record["region"] == {"x": -500, "y": 40, "width": 16, "height": 12}
    _stop_and_wait(controller)
    controller.cleanup()


def test_action_sequence_controller_captures_event_frames_without_fps_timer(
    monkeypatch,
    tmp_path,
):
    monkeypatch.setenv("QT_QPA_PLATFORM", "offscreen")
    monkeypatch.setattr(
        capture_settings_module,
        "get_runtime_file",
        lambda *parts: tmp_path.joinpath(*parts),
    )
    import screen_selector.capture.application.action_sequence_capture_controller as module

    monkeypatch.setattr(
        module,
        "get_runtime_file",
        lambda *parts: tmp_path.joinpath(*parts),
    )

    settings = CaptureSettings(settings_manager=_FakeSettingsManager())
    settings.set_recording_strategy("action_sequence")
    settings.update_action_sequence_settings(
        capture_after_delay_ms=0,
        min_ms_between_action_frames=0,
        group_text_input=False,
        classify_key_clicks=False,
    )
    settings.update_automation_context_settings(agent_export_mode="unfiltered")

    provider = _FakeInputProvider(
        [
            _snapshot(10, 20),
            _snapshot(10, 20, keys={"A"}),
        ]
    )
    event_stream = PollingUserActionEventStream(input_provider=provider)
    frame_manager = FrameManager()
    action_frame_index = ActionFrameIndex()
    statistics = StatisticsManager()
    controller = ActionSequenceCaptureController(
        frame_manager,
        statistics,
        settings,
        event_stream=event_stream,
        action_frame_index=action_frame_index,
    )
    controller._image_sequence_processor = _FakeProcessor(tmp_path)
    controller.set_capture_region(QRect(0, 0, 100, 80))

    controller.start_recording()
    assert controller.is_recording is True
    assert frame_manager.get_frame_count() == 1

    event_stream._poll()
    assert frame_manager.get_frame_count() == 3
    assert len(action_frame_index.records()) == 3
    assert action_frame_index.first_for_frame(1).phase == "action"
    stats = controller.get_action_sequence_stats()
    assert stats["action_count"] == 1
    assert stats["action_frame_count"] == 2
    assert stats["event_stream"]["provider"] == "polling"
    assert stats["event_stream"]["events_emitted"] == 1

    _stop_and_wait(controller)
    assert controller.is_recording is False
    assert frame_manager.get_frame_count() == 4

    output_dir = Path(controller.get_recording_output_dir())
    manifest = json.loads((output_dir / "manifest.json").read_text(encoding="utf-8"))
    assert manifest["recording_strategy"] == "action_sequence"
    assert manifest["timed_frame_capture"] is False
    assert manifest["frame_count"] == 4
    assert manifest["capture_scope"]["mode"] == "selected_region"
    assert manifest["capture_backend"] == {}
    assert manifest["event_stream"]["provider"] == "polling"
    assert manifest["event_stream"]["events_emitted"] == 1
    assert (
        manifest["artifacts"]["automation_context"]["manifest"]
        == "automation_context/manifest.json"
    )

    events = (output_dir / "action_events.jsonl").read_text(encoding="utf-8")
    assert '"type": "key_down"' in events
    frame_index = (output_dir / "action_frame_index.jsonl").read_text(
        encoding="utf-8"
    )
    assert '"phase": "session_start"' in frame_index
    assert '"phase": "action"' in frame_index
    assert '"phase": "after"' in frame_index
    assert '"phase": "session_stop"' in frame_index

    automation_dir = output_dir / "automation_context"
    automation_manifest = json.loads(
        (automation_dir / "manifest.json").read_text(encoding="utf-8")
    )
    assert automation_manifest["profile"] == "event_frames"
    assert automation_manifest["event_stream"]["resolved_provider"] == "polling"
    assert automation_manifest["redaction"]["enabled"] is False
    assert automation_manifest["redaction"]["raw_text_exported"] is True
    raw_events = (automation_dir / "raw" / "events_000001.jsonl").read_text(
        encoding="utf-8"
    )
    assert '"key": "A"' in raw_events
    agent_context = (automation_dir / "agent" / "context.json").read_text(
        encoding="utf-8"
    )
    assert '"key": "A"' in agent_context
    assert "[key_redacted]" not in agent_context
    redaction_report = json.loads(
        (automation_dir / "redaction" / "redaction_report.json").read_text(
            encoding="utf-8"
        )
    )
    assert redaction_report["enabled"] is False
    assert redaction_report["state"] == "disabled"
    assert redaction_report["masked_item_count"] == 0
    assert redaction_report["agent_export_allowed"] is True
    automation_diagnostics = json.loads(
        (automation_dir / "diagnostics.json").read_text(encoding="utf-8")
    )
    assert automation_diagnostics["event_stream"]["provider"] == "polling"

    previous_manifest = (output_dir / "manifest.json").read_bytes()
    controller.start_recording()
    second_dir = Path(controller.get_recording_output_dir())
    _stop_and_wait(controller)
    assert second_dir != output_dir
    assert (second_dir / "manifest.json").is_file()
    assert (output_dir / "manifest.json").read_bytes() == previous_manifest


def test_action_sequence_groups_text_input_until_enter_by_default(
    monkeypatch,
    tmp_path,
):
    monkeypatch.setenv("QT_QPA_PLATFORM", "offscreen")
    monkeypatch.setattr(
        capture_settings_module,
        "get_runtime_file",
        lambda *parts: tmp_path.joinpath(*parts),
    )
    import screen_selector.capture.application.action_sequence_capture_controller as module

    monkeypatch.setattr(
        module,
        "get_runtime_file",
        lambda *parts: tmp_path.joinpath(*parts),
    )

    settings = CaptureSettings(settings_manager=_FakeSettingsManager())
    settings.set_recording_strategy("action_sequence")
    settings.update_action_sequence_settings(
        capture_after_delay_ms=0,
        min_ms_between_action_frames=0,
    )
    assert settings.action_sequence_settings.group_text_input is True

    provider = _FakeInputProvider(
        [
            _snapshot(10, 20),
            _snapshot(10, 20, keys={"A"}),
            _snapshot(10, 20),
            _snapshot(10, 20, keys={"B"}),
            _snapshot(10, 20),
            _snapshot(10, 20, keys={"C"}),
            _snapshot(10, 20),
            _snapshot(10, 20, keys={"Enter"}),
        ]
    )
    event_stream = PollingUserActionEventStream(input_provider=provider)
    frame_manager = FrameManager()
    action_frame_index = ActionFrameIndex()
    statistics = StatisticsManager()
    controller = ActionSequenceCaptureController(
        frame_manager,
        statistics,
        settings,
        event_stream=event_stream,
        action_frame_index=action_frame_index,
    )
    controller._image_sequence_processor = _FakeProcessor(tmp_path)
    controller.set_capture_region(QRect(0, 0, 100, 80))

    controller.start_recording()
    assert frame_manager.get_frame_count() == 1
    for _index in range(6):
        event_stream._poll()
        assert frame_manager.get_frame_count() == 1

    event_stream._poll()
    assert frame_manager.get_frame_count() == 4
    assert controller.get_action_sequence_stats()["action_count"] == 1
    assert controller.get_action_sequence_stats()["action_frame_count"] == 3

    text_records = [
        record
        for record in action_frame_index.records()
        if record.event_type == "text_input"
    ]
    assert [record.phase for record in text_records] == ["before", "action", "after"]
    assert [record.text_input_phase for record in text_records] == [
        "start",
        "middle",
        "end",
    ]
    assert {record.action_id for record in text_records} == {"act_000001"}
    assert {record.text_input_event_count for record in text_records} == {3}
    assert {record.text_input_commit_reason for record in text_records} == {"enter"}

    _stop_and_wait(controller)
    output_dir = Path(controller.get_recording_output_dir())
    event_rows = [
        json.loads(line)
        for line in (output_dir / "action_events.jsonl")
        .read_text(encoding="utf-8")
        .splitlines()
    ]
    assert [row["type"] for row in event_rows] == ["text_input"]
    assert event_rows[0]["text_input_event_count"] == 3
    assert event_rows[0]["text_input_commit_reason"] == "enter"
    frame_rows = [
        json.loads(line)
        for line in (output_dir / "action_frame_index.jsonl")
        .read_text(encoding="utf-8")
        .splitlines()
    ]
    text_rows = [row for row in frame_rows if row["event_type"] == "text_input"]
    assert [row["text_input_phase"] for row in text_rows] == [
        "start",
        "middle",
        "end",
    ]


def test_action_sequence_flushes_text_input_before_click_and_records_click(
    monkeypatch,
    tmp_path,
):
    monkeypatch.setenv("QT_QPA_PLATFORM", "offscreen")
    monkeypatch.setattr(
        capture_settings_module,
        "get_runtime_file",
        lambda *parts: tmp_path.joinpath(*parts),
    )
    import screen_selector.capture.application.action_sequence_capture_controller as module

    monkeypatch.setattr(module, "get_runtime_file", lambda *parts: tmp_path.joinpath(*parts))

    settings = CaptureSettings(settings_manager=_FakeSettingsManager())
    settings.set_recording_strategy("action_sequence")
    settings.update_action_sequence_settings(
        capture_after_delay_ms=0,
        min_ms_between_action_frames=0,
    )

    event_stream = PollingUserActionEventStream(
        input_provider=_FakeInputProvider([_snapshot(10, 20)])
    )
    frame_manager = FrameManager()
    action_frame_index = ActionFrameIndex()
    statistics = StatisticsManager()
    controller = ActionSequenceCaptureController(
        frame_manager,
        statistics,
        settings,
        event_stream=event_stream,
        action_frame_index=action_frame_index,
    )
    controller._image_sequence_processor = _FakeProcessor(tmp_path)
    controller.set_capture_region(QRect(0, 0, 100, 80))

    controller.start_recording()
    controller._on_action_event(
        UserActionEvent(
            event_id="evt_000001",
            action_id="act_000001",
            type="key_down",
            key="A",
            time_ms=10,
            time_seconds=0.01,
            source="test",
        )
    )
    controller._on_action_event(
        UserActionEvent(
            event_id="evt_000002",
            action_id="act_000002",
            type="key_down",
            key="B",
            time_ms=20,
            time_seconds=0.02,
            source="test",
        )
    )
    assert frame_manager.get_frame_count() == 1

    controller._on_action_event(
        UserActionEvent(
            event_id="evt_000003",
            action_id="act_000003",
            type="mouse_button_down",
            button="left",
            x=30,
            y=40,
            time_ms=30,
            time_seconds=0.03,
            source="test",
        )
    )
    assert frame_manager.get_frame_count() == 4

    controller._on_action_event(
        UserActionEvent(
            event_id="evt_000004",
            action_id="act_000004",
            type="mouse_button_up",
            button="left",
            x=30,
            y=40,
            time_ms=90,
            time_seconds=0.09,
            source="test",
        )
    )

    assert frame_manager.get_frame_count() == 6
    assert [event["type"] for event in controller._events] == [
        "text_input",
        "mouse_click",
    ]
    text_records = [
        record
        for record in action_frame_index.records()
        if record.event_type == "text_input"
    ]
    click_records = [
        record
        for record in action_frame_index.records()
        if record.action_id == "act_000003"
    ]
    assert [record.phase for record in text_records] == ["before", "action", "after"]
    assert [record.phase for record in click_records] == [
        "before",
        "action",
        "after",
    ]
    assert click_records[0].physical_capture is False
    assert click_records[0].derived_from_action_id == "act_000001"
    assert controller._events[1]["duration_ms"] == 60
    assert controller._events[1]["source_event_ids"] == ["evt_000003", "evt_000004"]

    _stop_and_wait(controller)


def test_action_sequence_classifies_short_mouse_press_as_click(
    monkeypatch,
    tmp_path,
):
    monkeypatch.setenv("QT_QPA_PLATFORM", "offscreen")
    monkeypatch.setattr(
        capture_settings_module,
        "get_runtime_file",
        lambda *parts: tmp_path.joinpath(*parts),
    )
    import screen_selector.capture.application.action_sequence_capture_controller as module

    monkeypatch.setattr(module, "get_runtime_file", lambda *parts: tmp_path.joinpath(*parts))

    settings = CaptureSettings(settings_manager=_FakeSettingsManager())
    settings.set_recording_strategy("action_sequence")
    settings.update_action_sequence_settings(
        capture_after_delay_ms=0,
        min_ms_between_action_frames=0,
        capture_session_start_frame=False,
        capture_session_stop_frame=False,
        mouse_click_max_duration_ms=75,
    )

    event_stream = PollingUserActionEventStream(
        input_provider=_FakeInputProvider([_snapshot(10, 20)])
    )
    frame_manager = FrameManager()
    action_frame_index = ActionFrameIndex()
    statistics = StatisticsManager()
    controller = ActionSequenceCaptureController(
        frame_manager,
        statistics,
        settings,
        event_stream=event_stream,
        action_frame_index=action_frame_index,
    )
    controller._image_sequence_processor = _FakeProcessor(tmp_path)
    controller.set_capture_region(QRect(0, 0, 100, 80))

    controller.start_recording()
    controller._on_action_event(
        UserActionEvent(
            event_id="evt_000001",
            action_id="act_000001",
            type="mouse_button_down",
            button="left",
            x=10,
            y=20,
            time_ms=10,
            time_seconds=0.01,
            source="test",
        )
    )
    assert frame_manager.get_frame_count() == 0
    assert controller._events == []

    controller._on_action_event(
        UserActionEvent(
            event_id="evt_000002",
            action_id="act_000002",
            type="mouse_button_up",
            button="left",
            x=10,
            y=20,
            time_ms=70,
            time_seconds=0.07,
            source="test",
        )
    )
    assert [event["type"] for event in controller._events] == ["mouse_click"]
    assert controller._events[0]["duration_ms"] == 60
    assert controller._events[0]["source_event_ids"] == ["evt_000001", "evt_000002"]
    assert frame_manager.get_frame_count() == 2
    click_records = [
        record
        for record in action_frame_index.records()
        if record.event_type == "mouse_click"
    ]
    assert [record.phase for record in click_records] == ["action", "after"]

    controller._on_action_event(
        UserActionEvent(
            event_id="evt_000003",
            action_id="act_000003",
            type="mouse_button_down",
            button="left",
            x=20,
            y=30,
            time_ms=200,
            time_seconds=0.2,
            source="test",
        )
    )
    controller._on_action_event(
        UserActionEvent(
            event_id="evt_000004",
            action_id="act_000004",
            type="mouse_button_up",
            button="left",
            x=20,
            y=30,
            time_ms=400,
            time_seconds=0.4,
            source="test",
        )
    )
    assert [event["type"] for event in controller._events] == [
        "mouse_click",
        "mouse_button_down",
        "mouse_button_up",
    ]
    long_down_records = [
        record
        for record in action_frame_index.records()
        if record.action_id == "act_000003"
    ]
    assert [record.phase for record in long_down_records] == ["before", "action"]
    long_up_records = [
        record
        for record in action_frame_index.records()
        if record.action_id == "act_000004"
    ]
    assert [record.phase for record in long_up_records] == [
        "before",
        "action",
        "after",
    ]

    _stop_and_wait(controller)


def test_action_sequence_classifies_short_key_press_as_key_click(
    monkeypatch,
    tmp_path,
):
    monkeypatch.setenv("QT_QPA_PLATFORM", "offscreen")
    monkeypatch.setattr(
        capture_settings_module,
        "get_runtime_file",
        lambda *parts: tmp_path.joinpath(*parts),
    )
    import screen_selector.capture.application.action_sequence_capture_controller as module

    monkeypatch.setattr(module, "get_runtime_file", lambda *parts: tmp_path.joinpath(*parts))

    settings = CaptureSettings(settings_manager=_FakeSettingsManager())
    settings.set_recording_strategy("action_sequence")
    settings.update_action_sequence_settings(
        capture_after_delay_ms=0,
        min_ms_between_action_frames=0,
        capture_on_key_up=True,
        capture_session_start_frame=False,
        capture_session_stop_frame=False,
        group_text_input=False,
        key_click_max_duration_ms=75,
    )

    event_stream = PollingUserActionEventStream(
        input_provider=_FakeInputProvider([_snapshot(10, 20)])
    )
    frame_manager = FrameManager()
    action_frame_index = ActionFrameIndex()
    statistics = StatisticsManager()
    controller = ActionSequenceCaptureController(
        frame_manager,
        statistics,
        settings,
        event_stream=event_stream,
        action_frame_index=action_frame_index,
    )
    controller._image_sequence_processor = _FakeProcessor(tmp_path)
    controller.set_capture_region(QRect(0, 0, 100, 80))

    controller.start_recording()
    controller._on_action_event(
        UserActionEvent(
            event_id="evt_000001",
            action_id="act_000001",
            type="key_down",
            key="F1",
            time_ms=10,
            time_seconds=0.01,
            source="test",
        )
    )
    controller._on_action_event(
        UserActionEvent(
            event_id="evt_000002",
            action_id="act_000002",
            type="key_up",
            key="F1",
            time_ms=70,
            time_seconds=0.07,
            source="test",
        )
    )
    assert [event["type"] for event in controller._events] == ["key_click"]
    assert controller._events[0]["duration_ms"] == 60
    assert frame_manager.get_frame_count() == 2
    click_records = [
        record
        for record in action_frame_index.records()
        if record.event_type == "key_click"
    ]
    assert [record.phase for record in click_records] == ["action", "after"]

    controller._on_action_event(
        UserActionEvent(
            event_id="evt_000003",
            action_id="act_000003",
            type="key_down",
            key="F2",
            time_ms=200,
            time_seconds=0.2,
            source="test",
        )
    )
    controller._on_action_event(
        UserActionEvent(
            event_id="evt_000004",
            action_id="act_000004",
            type="key_up",
            key="F2",
            time_ms=400,
            time_seconds=0.4,
            source="test",
        )
    )
    assert [event["type"] for event in controller._events] == [
        "key_click",
        "key_down",
        "key_up",
    ]
    long_down_records = [
        record
        for record in action_frame_index.records()
        if record.action_id == "act_000003"
    ]
    assert [record.phase for record in long_down_records] == ["before", "action"]
    long_up_records = [
        record
        for record in action_frame_index.records()
        if record.action_id == "act_000004"
    ]
    assert [record.phase for record in long_up_records] == [
        "before",
        "action",
        "after",
    ]

    _stop_and_wait(controller)


def test_action_sequence_uses_shared_background_storage(
    monkeypatch,
    tmp_path,
):
    monkeypatch.setenv("QT_QPA_PLATFORM", "offscreen")
    monkeypatch.setattr(
        capture_settings_module,
        "get_runtime_file",
        lambda *parts: tmp_path.joinpath(*parts),
    )
    import screen_selector.capture.application.action_sequence_capture_controller as module

    monkeypatch.setattr(
        module,
        "get_runtime_file",
        lambda *parts: tmp_path.joinpath(*parts),
    )

    settings = CaptureSettings(settings_manager=_FakeSettingsManager())
    settings.set_recording_strategy("action_sequence")
    settings.update_action_sequence_settings(
        capture_after_delay_ms=0,
        min_ms_between_action_frames=0,
        group_text_input=False,
        classify_key_clicks=False,
    )

    provider = _FakeInputProvider(
        [
            _snapshot(10, 20),
            _snapshot(10, 20, keys={"A"}),
        ]
    )
    event_stream = PollingUserActionEventStream(input_provider=provider)
    frame_manager = FrameManager()
    action_frame_index = ActionFrameIndex()
    statistics = StatisticsManager()
    controller = ActionSequenceCaptureController(
        frame_manager,
        statistics,
        settings,
        event_stream=event_stream,
        action_frame_index=action_frame_index,
    )
    controller._image_sequence_processor = _FakeProcessor(tmp_path)
    controller.set_capture_region(QRect(0, 0, 100, 80))

    controller.start_recording()
    event_stream._poll()
    assert controller.get_action_sequence_stats()["storage"]["pending_frames"] <= 3

    _stop_and_wait(controller)

    output_dir = Path(controller.get_recording_output_dir())
    assert output_dir.is_dir()
    saved_frames = sorted(output_dir.glob("*.png"))
    assert len(saved_frames) == 4
    manifest = json.loads((output_dir / "manifest.json").read_text(encoding="utf-8"))
    assert manifest["storage_mode"] == "automatic"
    assert manifest["storage"]["written_frames"] == 4
    frame_rows = [
        json.loads(line)
        for line in (output_dir / "action_frame_index.jsonl")
        .read_text(encoding="utf-8")
        .splitlines()
    ]
    assert {row["disk_save_status"] for row in frame_rows} == {"written"}
    assert all(Path(row["path"]).exists() for row in frame_rows)

    first_manifest = (output_dir / "manifest.json").read_bytes()
    controller.start_recording()
    second_dir = Path(controller.get_recording_output_dir())
    controller.pause_recording()
    controller.start_recording()  # Starting while paused resumes the same session.
    assert Path(controller.get_recording_output_dir()) == second_dir
    _stop_and_wait(controller)
    assert second_dir != output_dir
    assert len(list(output_dir.parent.glob("series_*"))) == 2
    assert (second_dir / "manifest.json").is_file()
    assert (output_dir / "manifest.json").read_bytes() == first_manifest
    assert len(list(output_dir.glob("*.png"))) == 4


@pytest.mark.parametrize("abort_start", [False, True])
def test_capture_ui_close_drains_action_frame_before_releasing_model(
    monkeypatch, qtbot, tmp_path, abort_start,
):
    import screen_selector.capture.application.action_sequence_capture_controller as action_module
    import screen_selector.capture.domain.frame_store as frame_store_module

    monkeypatch.setattr(action_module, "get_runtime_file", lambda *_parts: tmp_path)
    entered, release = threading.Event(), threading.Event()
    write_image = frame_store_module.save_new_capture_image

    def delayed_write(*args, **kwargs):
        entered.set()
        if not release.wait(5):
            raise TimeoutError("capture test writer gate timed out")
        return write_image(*args, **kwargs)

    monkeypatch.setattr(frame_store_module, "save_new_capture_image", delayed_write)
    owner = QWidget()
    model = ScreenCaptureModel(owner, settings_manager=_FakeSettingsManager())
    model.capture_settings.set_recording_strategy("action_sequence")
    model.capture_settings.update_action_sequence_settings(capture_session_stop_frame=False)
    action = ActionSequenceCaptureController(
        model.frame_manager, model.statistics_manager, model.capture_settings,
        owner,
        event_stream=PollingUserActionEventStream(
            input_provider=_FakeInputProvider([_snapshot(0, 0)]),
        ),
        action_frame_index=model.action_frame_index,
    )
    action._image_sequence_processor = _FakeProcessor(tmp_path)
    action.set_capture_region(QRect(0, 0, 16, 12))
    if abort_start:
        monkeypatch.setattr(action, "_start_event_stream_with_fallback", lambda: False)
    cleanup_calls = []
    original_cleanup = model.frame_manager.cleanup_storage

    def cleanup_storage_once():
        cleanup_calls.append(True)
        original_cleanup()

    monkeypatch.setattr(model.frame_manager, "cleanup_storage", cleanup_storage_once)
    stopped = []
    action.recording_stopped.connect(lambda: stopped.append(True))
    shell = _capture_cleanup_shell(owner, model, action)
    try:
        action.start_recording()
        assert entered.wait(2)
        output_dir = Path(action.get_recording_output_dir())
        frame_path = Path(model.frame_manager.get_frame_path(0))
        started = time.perf_counter()
        ScreenCaptureController.cleanup(shell)
        ScreenCaptureController.cleanup(shell)
        assert time.perf_counter() - started < 0.2
        assert action.recording_state == "stopping"
        assert isValid(model) and isValid(action)
        owner.deleteLater()
        qtbot.waitUntil(lambda: not isValid(owner), timeout=2000)
        release.set()
        qtbot.waitUntil(lambda: not isValid(model), timeout=5000)
        assert cleanup_calls == [True]
        assert frame_path.is_file()
        if abort_start:
            assert not (output_dir / "manifest.json").exists()
            assert not stopped
        else:
            manifest = json.loads((output_dir / "manifest.json").read_text(encoding="utf-8"))
            assert manifest["storage"]["written_frames"] == 1
            assert stopped == [True]
    finally:
        release.set()
        if isValid(owner):
            owner.deleteLater()


def test_capture_ui_close_retains_timed_frame_until_background_save(
    monkeypatch, qtbot, tmp_path,
):
    import screen_selector.capture.domain.frame_manager as frame_manager_module
    import screen_selector.capture.domain.frame_store as frame_store_module

    monkeypatch.setattr(frame_manager_module, "get_runtime_file", lambda *_parts: tmp_path)
    entered, release = threading.Event(), threading.Event()
    write_image = frame_store_module.save_new_capture_image

    def delayed_write(*args, **kwargs):
        entered.set()
        if not release.wait(5):
            raise TimeoutError("capture test writer gate timed out")
        return write_image(*args, **kwargs)

    monkeypatch.setattr(frame_store_module, "save_new_capture_image", delayed_write)
    owner = QWidget()
    model = ScreenCaptureModel(owner, settings_manager=_FakeSettingsManager())
    recording = RecordingController(
        model.frame_manager, model.statistics_manager, model.capture_settings, owner,
    )
    recording._image_sequence_processor = _FakeProcessor(tmp_path)
    recording.set_capture_region(QRect(0, 0, 16, 12))
    shell = _capture_cleanup_shell(
        owner, model,
        SimpleNamespace(is_recording=False, recording_state="stopped", cleanup=lambda: None),
        recording=recording,
    )
    try:
        recording.start_recording()
        recording._process_captured_frame(recording._current_processor.capture_frame(None))
        assert entered.wait(2)
        frame_path = Path(model.frame_manager.get_frame_path(0))
        started = time.perf_counter()
        ScreenCaptureController.cleanup(shell)
        assert time.perf_counter() - started < 0.2
        assert recording.recording_state == "stopping"
        owner.deleteLater()
        qtbot.waitUntil(lambda: not isValid(owner), timeout=2000)
        release.set()
        qtbot.waitUntil(lambda: not isValid(model), timeout=5000)
        assert frame_path.is_file()
    finally:
        release.set()
        if isValid(owner):
            owner.deleteLater()


def test_automation_context_redacts_sensitive_agent_fields(tmp_path):
    exporter = AutomationContextExporter()
    result = exporter.export(
        tmp_path,
        events=[
            {
                "event_id": "evt_000001",
                "action_id": "act_000001",
                "type": "key_down",
                "key": "P",
                "time_ms": 10,
                "source": "test",
                "typed_text": "hunter2",
                "clipboard_text": "token=abc123",
                "window": {
                    "hwnd": 1001,
                    "pid": 42,
                    "title": "Payroll Q2.xlsx",
                    "process_path": "C:/Users/Alice/AppData/Local/App/app.exe",
                    "url": "https://secret.example/account?token=abc123",
                },
                "uia": {
                    "is_password": True,
                    "name": "Password",
                    "value": "hunter2",
                },
            }
        ],
        frame_records=[],
        session_manifest={
            "recording_strategy": "action_sequence",
            "storage_mode": "ram_images",
        },
        event_stream_diagnostics={"provider": "test"},
        redaction_enabled=True,
        agent_export_mode="redacted",
    )

    raw_events = result.raw_events_path.read_text(encoding="utf-8")
    assert "hunter2" in raw_events
    assert "Payroll Q2.xlsx" in raw_events

    agent_context = result.agent_context_path.read_text(encoding="utf-8")
    assert "hunter2" not in agent_context
    assert "token=abc123" not in agent_context
    assert "Payroll Q2.xlsx" not in agent_context
    assert "C:/Users/Alice" not in agent_context
    assert "https://secret.example" not in agent_context
    assert "[key_redacted]" in agent_context
    assert "[text_redacted]" in agent_context
    assert "[clipboard_redacted]" in agent_context
    assert "[window_title_redacted]" in agent_context
    assert "[path_redacted]" in agent_context
    assert "[url_redacted]" in agent_context
    assert "[password_field_redacted]" in agent_context
    assert "app.exe" in agent_context
    assert "title_hash" in agent_context

    report = json.loads(result.redaction_report_path.read_text(encoding="utf-8"))
    reasons = {item["reason"] for item in report["masked_items"]}
    assert report["profile"] == "strict"
    assert report["state"] == "masked"
    assert report["raw_text_exported"] is False
    assert report["raw_clipboard_exported"] is False
    assert "typed_key_default_strict" in reasons
    assert "clipboard_default_strict" in reasons
    assert "window_title_default_strict" in reasons
    assert "path_default_strict" in reasons
    assert "url_default_strict" in reasons
    assert "password_field_default_strict" in reasons

    diagnostics = json.loads(result.diagnostics_path.read_text(encoding="utf-8"))
    assert diagnostics["redaction"]["state"] == "masked"
    assert diagnostics["redaction"]["masked_item_count"] == report["masked_item_count"]


def test_automation_context_can_export_unfiltered_only_when_explicit(tmp_path):
    result = AutomationContextExporter().export(
        tmp_path,
        events=[
            {
                "event_id": "evt_000001",
                "action_id": "act_000001",
                "type": "key_down",
                "key": "P",
                "time_ms": 10,
                "typed_text": "hunter2",
                "clipboard_text": "token=abc123",
                "window_title": "Payroll Q2.xlsx",
            }
        ],
        frame_records=[],
        session_manifest={
            "recording_strategy": "action_sequence",
            "storage_mode": "ram_images",
        },
        agent_export_mode="unfiltered",
    )

    agent_context = result.agent_context_path.read_text(encoding="utf-8")
    assert '"key": "P"' in agent_context
    assert "hunter2" in agent_context
    assert "token=abc123" in agent_context
    assert "Payroll Q2.xlsx" in agent_context
    report = json.loads(result.redaction_report_path.read_text(encoding="utf-8"))
    assert report["enabled"] is False
    assert report["state"] == "disabled"
    assert report["masked_item_count"] == 0


def test_automation_context_disables_agent_export_by_default(tmp_path):
    result = AutomationContextExporter().export(
        tmp_path,
        events=[],
        frame_records=[],
        session_manifest={"recording_strategy": "action_sequence"},
    )

    assert result.agent_context_path is None
    assert result.agent_summary_path is None


def test_automation_context_can_disable_raw_and_agent_exports(tmp_path):
    result = AutomationContextExporter().export(
        tmp_path,
        events=[
            {
                "event_id": "evt_000001",
                "action_id": "act_000001",
                "type": "key_down",
                "key": "P",
                "time_ms": 10,
                "typed_text": "hunter2",
            }
        ],
        frame_records=[],
        session_manifest={
            "recording_strategy": "action_sequence",
            "storage_mode": "ram_images",
        },
        write_raw_events=False,
        write_agent_context=False,
        agent_export_mode="disabled",
    )

    assert result.raw_events_path is None
    assert result.agent_context_path is None
    assert result.agent_summary_path is None
    manifest = json.loads(result.manifest_path.read_text(encoding="utf-8"))
    assert manifest["raw_events_exported"] is False
    assert manifest["agent_context_exported"] is False
    assert "raw_events" not in manifest["artifacts"]
    assert "agent_context" not in manifest["artifacts"]
    diagnostics = json.loads(result.diagnostics_path.read_text(encoding="utf-8"))
    assert diagnostics["raw_events_exported"] is False
    assert diagnostics["agent_context_exported"] is False


def test_action_sequence_reuses_previous_after_as_before_metadata(
    monkeypatch,
    tmp_path,
):
    monkeypatch.setenv("QT_QPA_PLATFORM", "offscreen")
    monkeypatch.setattr(
        capture_settings_module,
        "get_runtime_file",
        lambda *parts: tmp_path.joinpath(*parts),
    )
    import screen_selector.capture.application.action_sequence_capture_controller as module

    monkeypatch.setattr(module, "get_runtime_file", lambda *parts: tmp_path.joinpath(*parts))

    settings = CaptureSettings(settings_manager=_FakeSettingsManager())
    settings.set_recording_strategy("action_sequence")
    settings.update_action_sequence_settings(
        capture_after_delay_ms=0,
        min_ms_between_action_frames=0,
        group_text_input=False,
        classify_key_clicks=False,
    )

    provider = _FakeInputProvider(
        [
            _snapshot(10, 20),
            _snapshot(10, 20, keys={"A"}),
            _snapshot(10, 20),
            _snapshot(10, 20, keys={"B"}),
        ]
    )
    event_stream = PollingUserActionEventStream(input_provider=provider)
    frame_manager = FrameManager()
    action_frame_index = ActionFrameIndex()
    statistics = StatisticsManager()
    controller = ActionSequenceCaptureController(
        frame_manager,
        statistics,
        settings,
        event_stream=event_stream,
        action_frame_index=action_frame_index,
    )
    controller._image_sequence_processor = _FakeProcessor(tmp_path)
    controller.set_capture_region(QRect(0, 0, 100, 80))

    controller.start_recording()
    event_stream._poll()
    event_stream._poll()
    event_stream._poll()

    assert frame_manager.get_frame_count() == 5
    stats = controller.get_action_sequence_stats()
    assert stats["action_count"] == 3
    assert stats["action_frame_count"] == 4
    assert stats["event_stream"]["provider"] == "polling"
    assert stats["event_stream"]["events_emitted"] == 3
    records = action_frame_index.records()
    before_records = [record for record in records if record.phase == "before"]
    assert len(before_records) == 1
    before_record = before_records[0]
    assert before_record.physical_capture is False
    assert before_record.derived_from_phase == "after"
    assert before_record.derived_from_action_id == "act_000001"
    assert before_record.action_id == "act_000003"

    reused_frame_records = action_frame_index.records_for_frame(
        before_record.frame_index
    )
    assert [record.phase for record in reused_frame_records] == ["after", "before"]

    _stop_and_wait(controller)
    output_dir = Path(controller.get_recording_output_dir())
    frame_index_rows = [
        json.loads(line)
        for line in (output_dir / "action_frame_index.jsonl")
        .read_text(encoding="utf-8")
        .splitlines()
    ]
    before_rows = [row for row in frame_index_rows if row["phase"] == "before"]
    assert before_rows[0]["physical_capture"] is False
    assert before_rows[0]["derived_from_phase"] == "after"
    assert before_rows[0]["derived_from_action_id"] == "act_000001"


def test_action_sequence_ring_buffer_creates_physical_before_frame(
    monkeypatch,
    tmp_path,
):
    monkeypatch.setenv("QT_QPA_PLATFORM", "offscreen")
    monkeypatch.setattr(
        capture_settings_module,
        "get_runtime_file",
        lambda *parts: tmp_path.joinpath(*parts),
    )
    import screen_selector.capture.application.action_sequence_capture_controller as module

    monkeypatch.setattr(module, "get_runtime_file", lambda *parts: tmp_path.joinpath(*parts))

    settings = CaptureSettings(settings_manager=_FakeSettingsManager())
    settings.set_recording_strategy("action_sequence")
    settings.update_action_sequence_settings(
        capture_before_strategy="ring_buffer",
        capture_after_delay_ms=0,
        min_ms_between_action_frames=0,
        group_text_input=False,
        classify_key_clicks=False,
    )

    event_stream = PollingUserActionEventStream(
        input_provider=_FakeInputProvider([_snapshot(10, 20)])
    )
    frame_manager = FrameManager()
    action_frame_index = ActionFrameIndex()
    statistics = StatisticsManager()
    controller = ActionSequenceCaptureController(
        frame_manager,
        statistics,
        settings,
        event_stream=event_stream,
        action_frame_index=action_frame_index,
    )
    controller._image_sequence_processor = _FakeProcessor(tmp_path)
    controller.set_capture_region(QRect(0, 0, 100, 80))

    monkeypatch.setattr(controller, "_elapsed_ms", lambda: 0)
    controller.start_recording()
    assert frame_manager.get_frame_count() == 1
    ring_stats = controller.get_action_sequence_stats()["before_ring_buffer"]
    assert ring_stats["enabled"] is True
    assert ring_stats["frame_count"] == 1

    event = UserActionEvent(
        event_id="evt_000001",
        action_id="act_000001",
        type="key_down",
        key="A",
        time_ms=controller._elapsed_ms() + 100,
        time_seconds=0.1,
        source="test",
    )
    controller._on_action_event(event)

    assert frame_manager.get_frame_count() == 4
    records = action_frame_index.records()
    before_records = [record for record in records if record.phase == "before"]
    assert len(before_records) == 1
    before_record = before_records[0]
    assert before_record.physical_capture is True
    assert before_record.source == "screen_ring_buffer"
    assert before_record.ring_buffer_age_ms == 100
    assert before_record.derived_from_phase == ""
    assert [record.phase for record in action_frame_index.records_for_frame(before_record.frame_index)] == [
        "before"
    ]

    _stop_and_wait(controller)
    output_dir = Path(controller.get_recording_output_dir())
    manifest = json.loads((output_dir / "manifest.json").read_text(encoding="utf-8"))
    assert manifest["before_ring_buffer"]["capacity"] == 3
    frame_rows = [
        json.loads(line)
        for line in (output_dir / "action_frame_index.jsonl")
        .read_text(encoding="utf-8")
        .splitlines()
    ]
    before_rows = [row for row in frame_rows if row["phase"] == "before"]
    assert before_rows[0]["source"] == "screen_ring_buffer"
    assert before_rows[0].get("physical_capture", True) is True
    assert before_rows[0]["ring_buffer_age_ms"] == 100


def test_action_sequence_ring_buffer_respects_max_before_age(
    monkeypatch,
    tmp_path,
):
    monkeypatch.setenv("QT_QPA_PLATFORM", "offscreen")
    monkeypatch.setattr(
        capture_settings_module,
        "get_runtime_file",
        lambda *parts: tmp_path.joinpath(*parts),
    )
    import screen_selector.capture.application.action_sequence_capture_controller as module

    monkeypatch.setattr(module, "get_runtime_file", lambda *parts: tmp_path.joinpath(*parts))

    settings = CaptureSettings(settings_manager=_FakeSettingsManager())
    settings.set_recording_strategy("action_sequence")
    settings.update_action_sequence_settings(
        capture_before_strategy="ring_buffer",
        capture_after_delay_ms=0,
        min_ms_between_action_frames=0,
        ring_buffer_max_age_ms=50,
        group_text_input=False,
        classify_key_clicks=False,
    )

    event_stream = PollingUserActionEventStream(
        input_provider=_FakeInputProvider([_snapshot(10, 20)])
    )
    frame_manager = FrameManager()
    action_frame_index = ActionFrameIndex()
    statistics = StatisticsManager()
    controller = ActionSequenceCaptureController(
        frame_manager,
        statistics,
        settings,
        event_stream=event_stream,
        action_frame_index=action_frame_index,
    )
    controller._image_sequence_processor = _FakeProcessor(tmp_path)
    controller.set_capture_region(QRect(0, 0, 100, 80))

    controller.start_recording()
    first_event = UserActionEvent(
        event_id="evt_000001",
        action_id="act_000001",
        type="key_down",
        key="A",
        time_ms=controller._elapsed_ms() + 10,
        time_seconds=0.01,
        source="test",
    )
    controller._on_action_event(first_event)

    stale_event = UserActionEvent(
        event_id="evt_000002",
        action_id="act_000002",
        type="key_down",
        key="B",
        time_ms=first_event.time_ms + 1000,
        time_seconds=1.01,
        source="test",
    )
    controller._on_action_event(stale_event)

    before_records = [
        record for record in action_frame_index.records() if record.phase == "before"
    ]
    assert len(before_records) == 2
    assert before_records[0].physical_capture is True
    assert before_records[1].physical_capture is False
    assert before_records[1].before_fallback_reason == "ring_buffer_stale"

    _stop_and_wait(controller)
    manifest = json.loads(
        (
            Path(controller.get_recording_output_dir())
            / "manifest.json"
        ).read_text(encoding="utf-8")
    )
    assert manifest["before_ring_buffer"]["max_age_ms"] == 50


def test_action_sequence_event_stream_factory_uses_low_level_hooks_when_supported(
    monkeypatch,
):
    monkeypatch.setattr(
        Win32LowLevelHookUserActionEventStream,
        "is_supported",
        staticmethod(lambda: True),
    )
    settings = CaptureSettings(settings_manager=_FakeSettingsManager())
    settings.update_user_action_logging_settings(provider="ll_hooks")
    frame_manager = FrameManager()
    statistics = StatisticsManager()

    controller = ActionSequenceCaptureController(
        frame_manager,
        statistics,
        settings,
    )

    assert isinstance(
        controller._event_stream,
        Win32LowLevelHookUserActionEventStream,
    )

    controller.cleanup()


def test_action_sequence_event_stream_factory_uses_raw_input_when_supported(
    monkeypatch,
):
    monkeypatch.setattr(
        Win32RawInputUserActionEventStream,
        "is_supported",
        staticmethod(lambda: True),
    )
    settings = CaptureSettings(settings_manager=_FakeSettingsManager())
    settings.update_user_action_logging_settings(provider="raw_input")
    frame_manager = FrameManager()
    statistics = StatisticsManager()

    controller = ActionSequenceCaptureController(
        frame_manager,
        statistics,
        settings,
    )

    assert isinstance(controller._event_stream, Win32RawInputUserActionEventStream)

    controller.cleanup()


def test_action_sequence_event_stream_factory_falls_back_to_polling(monkeypatch):
    monkeypatch.setattr(
        Win32LowLevelHookUserActionEventStream,
        "is_supported",
        staticmethod(lambda: False),
    )
    settings = CaptureSettings(settings_manager=_FakeSettingsManager())
    settings.update_user_action_logging_settings(provider="ll_hooks")
    settings.update_input_diagnostics_settings(provider_fallback="auto")
    frame_manager = FrameManager()
    statistics = StatisticsManager()

    controller = ActionSequenceCaptureController(
        frame_manager,
        statistics,
        settings,
    )

    assert isinstance(controller._event_stream, PollingUserActionEventStream)

    controller.cleanup()


def test_action_sequence_raw_input_factory_falls_back_to_polling(monkeypatch):
    monkeypatch.setattr(
        Win32RawInputUserActionEventStream,
        "is_supported",
        staticmethod(lambda: False),
    )
    monkeypatch.setattr(
        Win32LowLevelHookUserActionEventStream,
        "is_supported",
        staticmethod(lambda: False),
    )
    settings = CaptureSettings(settings_manager=_FakeSettingsManager())
    settings.update_user_action_logging_settings(provider="raw_input")
    settings.update_input_diagnostics_settings(provider_fallback="auto")
    frame_manager = FrameManager()
    statistics = StatisticsManager()

    controller = ActionSequenceCaptureController(
        frame_manager,
        statistics,
        settings,
    )

    assert isinstance(controller._event_stream, PollingUserActionEventStream)

    controller.cleanup()


def test_action_sequence_raw_input_factory_falls_back_to_hooks(monkeypatch):
    monkeypatch.setattr(
        Win32RawInputUserActionEventStream,
        "is_supported",
        staticmethod(lambda: False),
    )
    monkeypatch.setattr(
        Win32LowLevelHookUserActionEventStream,
        "is_supported",
        staticmethod(lambda: True),
    )
    settings = CaptureSettings(settings_manager=_FakeSettingsManager())
    settings.update_user_action_logging_settings(provider="raw_input")
    settings.update_input_diagnostics_settings(provider_fallback="auto")
    frame_manager = FrameManager()
    statistics = StatisticsManager()

    controller = ActionSequenceCaptureController(
        frame_manager,
        statistics,
        settings,
    )

    assert isinstance(
        controller._event_stream,
        Win32LowLevelHookUserActionEventStream,
    )

    controller.cleanup()


def test_action_sequence_controller_rebuilds_owned_stream_when_provider_changes(
    monkeypatch,
):
    monkeypatch.setattr(
        Win32LowLevelHookUserActionEventStream,
        "is_supported",
        staticmethod(lambda: True),
    )
    settings = CaptureSettings(settings_manager=_FakeSettingsManager())
    frame_manager = FrameManager()
    statistics = StatisticsManager()
    controller = ActionSequenceCaptureController(
        frame_manager,
        statistics,
        settings,
    )

    assert isinstance(controller._event_stream, PollingUserActionEventStream)

    settings.update_user_action_logging_settings(provider="ll_hooks")
    controller._ensure_event_stream_provider()

    assert isinstance(
        controller._event_stream,
        Win32LowLevelHookUserActionEventStream,
    )

    controller.cleanup()


def test_action_sequence_start_uses_provider_selected_after_construction(
    monkeypatch,
    tmp_path,
):
    """The start gate passes "starting"; the selected provider must still apply."""
    import screen_selector.capture.application.action_sequence_capture_controller as module

    monkeypatch.setattr(module, "get_runtime_file", lambda *parts: tmp_path.joinpath(*parts))
    monkeypatch.setattr(
        Win32LowLevelHookUserActionEventStream, "is_supported", staticmethod(lambda: True),
    )

    def _activate_hooks(self):
        self.input._active = True

    monkeypatch.setattr(Win32LowLevelHookUserActionEventStream, "start", _activate_hooks)
    settings = CaptureSettings(settings_manager=_FakeSettingsManager())
    settings.set_recording_strategy("action_sequence")
    # Default "disabled" provider: the controller is built with a polling object.
    controller = ActionSequenceCaptureController(FrameManager(), StatisticsManager(), settings)
    controller._image_sequence_processor = _FakeProcessor(tmp_path)
    controller.set_capture_region(QRect(0, 0, 100, 80))
    assert isinstance(controller._event_stream, PollingUserActionEventStream)

    settings.update_user_action_logging_settings(provider="ll_hooks")
    controller.start_recording()

    assert controller.is_recording is True
    assert isinstance(controller._event_stream, Win32LowLevelHookUserActionEventStream)
    stats = controller.get_action_sequence_stats()
    assert stats["event_stream"]["resolved_provider"] == "ll_hooks"

    _stop_and_wait(controller)
    controller.cleanup()


def test_action_sequence_controller_falls_back_from_raw_input_to_hooks(
    monkeypatch,
    tmp_path,
):
    monkeypatch.setenv("QT_QPA_PLATFORM", "offscreen")
    monkeypatch.setattr(
        capture_settings_module,
        "get_runtime_file",
        lambda *parts: tmp_path.joinpath(*parts),
    )
    import screen_selector.capture.application.action_sequence_capture_controller as module

    monkeypatch.setattr(
        module,
        "get_runtime_file",
        lambda *parts: tmp_path.joinpath(*parts),
    )
    monkeypatch.setattr(
        Win32RawInputUserActionEventStream,
        "is_supported",
        staticmethod(lambda: True),
    )
    monkeypatch.setattr(
        Win32LowLevelHookUserActionEventStream,
        "is_supported",
        staticmethod(lambda: True),
    )
    monkeypatch.setattr(
        Win32RawInputUserActionEventStream,
        "start",
        lambda self: None,
    )

    def _activate_hooks(self):
        self.input._active = True

    monkeypatch.setattr(
        Win32LowLevelHookUserActionEventStream,
        "start",
        _activate_hooks,
    )
    settings = CaptureSettings(settings_manager=_FakeSettingsManager())
    settings.set_recording_strategy("action_sequence")
    settings.update_user_action_logging_settings(provider="raw_input")
    settings.update_input_diagnostics_settings(provider_fallback="auto")
    frame_manager = FrameManager()
    statistics = StatisticsManager()
    controller = ActionSequenceCaptureController(
        frame_manager,
        statistics,
        settings,
    )
    controller._image_sequence_processor = _FakeProcessor(tmp_path)
    controller.set_capture_region(QRect(0, 0, 100, 80))

    controller.start_recording()

    assert controller.is_recording is True
    assert isinstance(
        controller._event_stream,
        Win32LowLevelHookUserActionEventStream,
    )
    assert controller._event_stream_provider == "ll_hooks"

    _stop_and_wait(controller)
    controller.cleanup()


def test_action_sequence_controller_uses_polling_when_hook_start_fails(
    monkeypatch,
    tmp_path,
):
    monkeypatch.setenv("QT_QPA_PLATFORM", "offscreen")
    monkeypatch.setattr(
        capture_settings_module,
        "get_runtime_file",
        lambda *parts: tmp_path.joinpath(*parts),
    )
    import screen_selector.capture.application.action_sequence_capture_controller as module

    monkeypatch.setattr(module, "get_runtime_file", lambda *parts: tmp_path.joinpath(*parts))
    monkeypatch.setattr(
        Win32LowLevelHookUserActionEventStream,
        "is_supported",
        staticmethod(lambda: True),
    )
    monkeypatch.setattr(
        Win32LowLevelHookUserActionEventStream,
        "start",
        lambda self: None,
    )

    def _activate_polling(self):
        self._active = True
        self._paused = False

    monkeypatch.setattr(PollingUserActionEventStream, "start", _activate_polling)
    settings = CaptureSettings(settings_manager=_FakeSettingsManager())
    settings.set_recording_strategy("action_sequence")
    settings.update_user_action_logging_settings(provider="ll_hooks")
    settings.update_input_diagnostics_settings(provider_fallback="auto")
    frame_manager = FrameManager()
    statistics = StatisticsManager()
    controller = ActionSequenceCaptureController(
        frame_manager,
        statistics,
        settings,
    )
    controller._image_sequence_processor = _FakeProcessor(tmp_path)
    controller.set_capture_region(QRect(0, 0, 100, 80))

    controller.start_recording()

    assert controller.is_recording is True
    assert isinstance(controller._event_stream, PollingUserActionEventStream)
    assert controller._event_stream_provider == "polling"

    _stop_and_wait(controller)
    controller.cleanup()


def test_action_sequence_controller_can_disable_provider_fallback(
    monkeypatch,
    tmp_path,
):
    monkeypatch.setenv("QT_QPA_PLATFORM", "offscreen")
    monkeypatch.setattr(
        capture_settings_module,
        "get_runtime_file",
        lambda *parts: tmp_path.joinpath(*parts),
    )
    import screen_selector.capture.application.action_sequence_capture_controller as module

    monkeypatch.setattr(module, "get_runtime_file", lambda *parts: tmp_path.joinpath(*parts))
    monkeypatch.setattr(
        Win32LowLevelHookUserActionEventStream,
        "is_supported",
        staticmethod(lambda: True),
    )
    monkeypatch.setattr(
        Win32LowLevelHookUserActionEventStream,
        "start",
        lambda self: None,
    )
    monkeypatch.setattr(
        PollingUserActionEventStream,
        "start",
        lambda self: setattr(self, "_active", True),
    )
    settings = CaptureSettings(settings_manager=_FakeSettingsManager())
    settings.set_recording_strategy("action_sequence")
    settings.update_user_action_logging_settings(provider="ll_hooks")
    settings.update_input_diagnostics_settings(provider_fallback="disabled")
    frame_manager = FrameManager()
    statistics = StatisticsManager()
    controller = ActionSequenceCaptureController(
        frame_manager,
        statistics,
        settings,
    )
    controller._image_sequence_processor = _FakeProcessor(tmp_path)
    controller.set_capture_region(QRect(0, 0, 100, 80))

    controller.start_recording()

    assert controller.is_recording is False
    assert isinstance(controller._event_stream, Win32LowLevelHookUserActionEventStream)
    assert controller._event_stream_provider == "ll_hooks"

    controller.cleanup()


def test_action_sequence_controller_requires_explicit_input_provider(tmp_path):
    settings = CaptureSettings(settings_manager=_FakeSettingsManager())
    settings.set_recording_strategy("action_sequence")
    frame_manager = FrameManager()
    statistics = StatisticsManager()
    controller = ActionSequenceCaptureController(
        frame_manager,
        statistics,
        settings,
    )
    controller._image_sequence_processor = _FakeProcessor(tmp_path)
    controller.set_capture_region(QRect(0, 0, 100, 80))
    errors = []
    controller.error_occurred.connect(errors.append)

    controller.start_recording()

    assert controller.is_recording is False
    assert errors and "provider" in errors[-1]
    controller.cleanup()


def test_action_sequence_is_rejected_without_desktop_platform_support(
    monkeypatch, tmp_path
):
    import screen_selector.capture.application.action_sequence_capture_controller as module

    monkeypatch.setattr(module, "supports_action_recording", lambda: False)
    monkeypatch.setattr(
        Win32LowLevelHookUserActionEventStream,
        "is_supported",
        staticmethod(lambda: pytest.fail("Win32 hook support must not be probed")),
    )
    monkeypatch.setattr(
        Win32RawInputUserActionEventStream,
        "is_supported",
        staticmethod(lambda: pytest.fail("Win32 Raw Input must not be probed")),
    )
    settings = CaptureSettings(settings_manager=_FakeSettingsManager())
    settings.set_recording_strategy("action_sequence")
    controller = ActionSequenceCaptureController(
        FrameManager(), StatisticsManager(), settings
    )
    controller._image_sequence_processor = _FakeProcessor(tmp_path)
    controller.set_capture_region(QRect(0, 0, 100, 80))
    errors = []
    controller.error_occurred.connect(errors.append)

    controller.start_recording()

    assert controller.recording_state == "stopped"
    assert errors and "не поддерживается" in errors[-1]
    assert controller._event_stream_provider == "polling"
    controller.cleanup()


@pytest.mark.parametrize("outcome", ["ready", "cancel", "failure"])
def test_action_capture_waits_for_source_before_clearing_frames(monkeypatch, qtbot, tmp_path, outcome):
    settings = CaptureSettings(settings_manager=_FakeSettingsManager())
    settings.set_recording_strategy("action_sequence")
    provider = _FakeInputProvider([_snapshot(0, 0)])
    stream = PollingUserActionEventStream(input_provider=provider)
    frames = FrameManager()
    previous = QPixmap(2, 2)
    previous.fill(QColor("red"))
    frames.add_frame(previous)
    controller = ActionSequenceCaptureController(frames, StatisticsManager(), settings, event_stream=stream)
    processor = _FakeProcessor(tmp_path)
    controller._image_sequence_processor = processor
    controller.set_capture_region(QRect(0, 0, 16, 12))
    monkeypatch.setattr(controller, "_get_project_base_dir", lambda: str(tmp_path))
    state, errors, stopped, aborted = [False], [], [], []
    controller.recording_stopped.connect(lambda: stopped.append(True))
    controller.recording_start_aborted.connect(lambda: aborted.append(True))
    def prepare(_region):
        if isinstance(state[0], Exception):
            raise state[0]
        return state[0]
    monkeypatch.setattr(processor, "prepare_capture", prepare)
    controller.error_occurred.connect(errors.append)
    try:
        controller.start_recording()
        assert controller.recording_state == "starting"
        assert not stream.is_active
        assert frames.get_frame_count() == 1
        assert not list(tmp_path.glob("series_*"))
        if outcome == "cancel":
            _stop_and_wait(controller)
            state[0] = True
            controller._start_gate._poll()
            assert controller.recording_state == "stopped"
        else:
            state[0] = True if outcome == "ready" else RuntimeError("source lost")
            qtbot.waitUntil(lambda: controller.recording_state != "starting")
        assert controller.is_recording == (outcome == "ready")
        assert bool(errors) == (outcome == "failure")
        assert not stopped
        assert bool(aborted) == (outcome != "ready")
        if outcome != "ready":
            assert frames.get_frame(0).size() == previous.size()
            assert not list(tmp_path.glob("series_*"))
    finally:
        controller.cleanup()


def test_action_capture_native_failure_stops_once_without_recursive_stop_frame(monkeypatch, qtbot, tmp_path):
    from screph_capture.contracts import CaptureBackendError

    settings = CaptureSettings(settings_manager=_FakeSettingsManager())
    settings.set_recording_strategy("action_sequence")
    stream = PollingUserActionEventStream(input_provider=_FakeInputProvider([_snapshot(0, 0)]))
    controller = ActionSequenceCaptureController(FrameManager(), StatisticsManager(), settings, event_stream=stream)
    processor = _FakeProcessor(tmp_path)
    controller._image_sequence_processor = processor
    controller.set_capture_region(QRect(0, 0, 16, 12))
    monkeypatch.setattr(controller, "_get_project_base_dir", lambda: str(tmp_path))
    errors, calls = [], []
    controller.capture_failed.connect(errors.append)
    def fail(_region):
        calls.append(True)
        raise CaptureBackendError("display unavailable")
    try:
        controller.start_recording()
        monkeypatch.setattr(processor, "capture_frame", fail)
        controller._capture_ring_buffer_frame()
        qtbot.waitUntil(lambda: controller.recording_state == "stopped")
        assert not stream.is_active
        assert errors == ["display unavailable"]
        assert len(calls) == 1
    finally:
        controller.cleanup()


@pytest.mark.parametrize("code, text", [
    ("unsupported", "доступны только на Windows"), ("timeout", "timeout"), ("failed", "access denied")])
def test_win32_stream_words_the_failure_of_its_input_thread(monkeypatch, code, text):
    from screph_action_recording.win32_input import InputSourceError

    stream, errors = Win32LowLevelHookUserActionEventStream(), []
    stream.error_occurred.connect(errors.append)

    def refuse():
        raise InputSourceError(code, "access denied" if code == "failed" else "")

    monkeypatch.setattr(stream.input.source, "start", refuse)
    stream.start()
    assert not stream.is_active and len(errors) == 1 and text in errors[0]


@pytest.mark.parametrize("stream_class, provider", [
    (Win32LowLevelHookUserActionEventStream, "win32_ll_hooks"),
    (Win32RawInputUserActionEventStream, "win32_raw_input"),
])
def test_win32_stream_delivers_native_events_on_the_clock_of_the_recording(monkeypatch, stream_class, provider):
    from screph_action_recording.clock import RecordingClock

    clock = RecordingClock()
    stream, emitted = stream_class(clock=clock), []
    stream.action_event.connect(emitted.append)
    monkeypatch.setattr(stream.input.source, "start", lambda: None)
    clock.start()
    stream.start()
    stream.input.push({"type": "mouse_button_down", "button": "left", "x": 10, "y": 20,
                       "event_ns": clock.now_ns() + 50_000_000})
    stream.pause()
    stream.input.push({"type": "key_down", "key": "A"})
    stream.resume()
    stream.stop()

    assert [(event.type, event.button, event.x, event.y, event.source) for event in emitted] == [
        ("mouse_button_down", "left", 10, 20, provider)]
    assert emitted[0].event_id == "evt_000001" and emitted[0].action_id == "act_000001"
    assert 50 <= emitted[0].time_ms < 5000
    diagnostics = stream.diagnostics()
    assert diagnostics["provider"] == provider
    assert (diagnostics["events_seen"], diagnostics["events_emitted"]) == (1, 1)


def test_snips_join_the_recording_and_screph_commands_stay_out_of_it(tmp_path):
    settings = CaptureSettings(settings_manager=_FakeSettingsManager())
    settings.update_action_sequence_settings(
        capture_session_start_frame=False, capture_session_stop_frame=False, capture_after_delay_ms=0,
        min_ms_between_action_frames=0)
    index = ActionFrameIndex()
    controller = ActionSequenceCaptureController(
        FrameManager(), StatisticsManager(), settings, action_frame_index=index,
        event_stream=PollingUserActionEventStream(input_provider=_FakeInputProvider([_snapshot(0, 0)])))
    controller._image_sequence_processor = _FakeProcessor(tmp_path)
    controller.set_capture_region(QRect(0, 0, 100, 80))
    calls = []
    overlay = SimpleNamespace(
        start=lambda: True, set_state=lambda state: calls.append(state), surround=lambda rect: calls.append(rect),
        blink=lambda: calls.append("blink"), saved=lambda: calls.append("saved"),
        close=lambda: calls.append("close"), takes_click=lambda x, y: (x, y) == (5, 5))
    controller._create_overlay = lambda: overlay
    assert controller.add_snapshot() is None  # Nothing is recorded yet.
    controller.start_recording()

    def send(*events):
        for number, (kind, fields) in enumerate(events):
            moment = controller._elapsed_ms()
            controller._on_action_event(UserActionEvent(
                event_id=f"{kind}{number}", action_id=f"{kind}{number}", type=kind, time_ms=moment,
                time_seconds=moment / 1000, source="test", **fields))

    keys = [(kind, {"key": key}) for kind, names in (
        ("key_down", ("LeftCtrl", "LeftAlt", "S")), ("key_up", ("S", "LeftAlt", "LeftCtrl"))) for key in names]
    send(*keys)
    send(("mouse_button_down", {"button": "left", "x": 5, "y": 5}),
         ("mouse_button_up", {"button": "left", "x": 5, "y": 5}))  # the cross of the notice
    controller.hold_input(True)  # The user picks an area on the frozen screen.
    send(("mouse_button_down", {"button": "left", "x": 50, "y": 50}),
         ("mouse_button_up", {"button": "left", "x": 60, "y": 60}))
    controller.hold_input(False)
    assert controller._events == [] and not index.records()

    snip = QPixmap(30, 20)
    snip.fill(QColor("red"))
    record = controller.add_snapshot(snip, metadata={"capture_scope_mode": "snip_region"}, requested_by="screen_snip")
    send(("key_down", {"key": "F1"}), ("key_up", {"key": "F1"}))
    assert record["phase"] == "snapshot" and controller.frame_manager.get_frame(record["frame_index"]).width() == 30
    assert [(row["type"], row.get("requested_by")) for row in controller._events] == [
        ("snapshot", "screen_snip"), ("key_click", None)]
    assert [item.phase for item in index.records()] == ["snapshot", "action", "after"]
    controller.pause_recording()
    _stop_and_wait(controller)
    controller.cleanup()
    assert calls[:2] == ["recording", (0, 0, 100, 80)] or calls[0] == "recording"
    assert calls.count("saved") == 1 and calls.count("blink") == 3 and calls[-2:] == ["paused", "close"]


def test_delayed_after_frame_is_scoped_to_its_capture_generation(monkeypatch, qtbot, tmp_path):
    monkeypatch.setattr(
        capture_settings_module,
        "get_runtime_file",
        lambda *parts: tmp_path.joinpath(*parts),
    )
    import screen_selector.capture.application.action_sequence_capture_controller as module

    monkeypatch.setattr(module, "get_runtime_file", lambda *parts: tmp_path.joinpath(*parts))
    settings = CaptureSettings(settings_manager=_FakeSettingsManager())
    settings.set_recording_strategy("action_sequence")
    settings.update_action_sequence_settings(
        capture_after_delay_ms=40,
        min_ms_between_action_frames=0,
        capture_session_start_frame=False,
        capture_session_stop_frame=False,
        group_text_input=False,
        classify_key_clicks=False,
    )
    index = ActionFrameIndex()
    controller = ActionSequenceCaptureController(
        FrameManager(),
        StatisticsManager(),
        settings,
        event_stream=PollingUserActionEventStream(
            input_provider=_FakeInputProvider([_snapshot(0, 0)])
        ),
        action_frame_index=index,
    )
    controller._image_sequence_processor = _FakeProcessor(tmp_path)
    controller.set_capture_region(QRect(0, 0, 100, 80))

    def emit(event_id, action_id):
        controller._on_action_event(
            UserActionEvent(
                event_id=event_id,
                action_id=action_id,
                type="key_down",
                key="F1",
                time_ms=10,
                time_seconds=0.01,
                source="test",
            )
        )

    try:
        controller.start_recording()
        emit("paused-event", "paused-action")
        controller.pause_recording()
        controller.resume_recording()
        qtbot.wait(80)
        assert not [
            record
            for record in index.records()
            if record.event_id == "paused-event" and record.phase == "after"
        ]

        emit("stopped-event", "stopped-action")
        _stop_and_wait(controller)
        controller.start_recording()
        qtbot.wait(80)
        assert not index.records()

        emit("current-event", "current-action")
        qtbot.waitUntil(
            lambda: any(
                record.event_id == "current-event" and record.phase == "after"
                for record in index.records()
            ),
            timeout=500,
        )
    finally:
        controller.cleanup()


def test_action_sequence_sidecars_report_failed_background_write(
    monkeypatch,
    tmp_path,
):
    monkeypatch.setattr(
        capture_settings_module,
        "get_runtime_file",
        lambda *parts: tmp_path.joinpath(*parts),
    )
    import screen_selector.capture.application.action_sequence_capture_controller as controller_module
    import screen_selector.capture.domain.frame_store as writer_module

    monkeypatch.setattr(
        controller_module,
        "get_runtime_file",
        lambda *parts: tmp_path.joinpath(*parts),
    )
    monkeypatch.setattr(
        writer_module,
        "save_new_capture_image",
        lambda *_args, **_kwargs: (_ for _ in ()).throw(OSError("disk full")),
    )
    settings = CaptureSettings(settings_manager=_FakeSettingsManager())
    settings.set_recording_strategy("action_sequence")
    settings.update_action_sequence_settings(
        capture_after_delay_ms=0,
        min_ms_between_action_frames=0,
        capture_session_start_frame=False,
        capture_session_stop_frame=False,
        group_text_input=False,
        classify_key_clicks=False,
    )
    index = ActionFrameIndex()
    controller = ActionSequenceCaptureController(
        FrameManager(),
        StatisticsManager(),
        settings,
        event_stream=PollingUserActionEventStream(
            input_provider=_FakeInputProvider([_snapshot(0, 0)])
        ),
        action_frame_index=index,
    )
    controller._image_sequence_processor = _FakeProcessor(tmp_path)
    controller.set_capture_region(QRect(0, 0, 100, 80))
    try:
        controller.start_recording()
        controller._on_action_event(
            UserActionEvent(
                event_id="write-fail",
                action_id="write-fail",
                type="key_down",
                key="F1",
                time_ms=10,
                time_seconds=0.01,
                source="test",
            )
        )
        _stop_and_wait(controller)
        output_dir = Path(controller.get_recording_output_dir())
        records = [
            json.loads(line)
            for line in (output_dir / "action_frame_index.jsonl").read_text(
                encoding="utf-8"
            ).splitlines()
        ]
        assert records
        assert {record["disk_save_status"] for record in records} == {"failed"}
        assert all("disk full" in record["disk_save_error"] for record in records)
        assert all(not Path(record["path"]).exists() for record in records)
        assert {record.disk_save_status for record in index.records()} == {"failed"}
    finally:
        controller.cleanup()
