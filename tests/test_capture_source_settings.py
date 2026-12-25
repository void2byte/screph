from __future__ import annotations

import time
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest
from PySide6.QtTest import QTest
from PySide6.QtGui import QColor, QImage, QPixmap
from PySide6.QtWidgets import QApplication, QListWidget

from settings_core.issues import get_settings_issue_reporter
from screen_selector.capture.application import media_import
from screen_selector.capture.application import video_frame_scheduler as video_scheduler_module
from screen_selector.capture.ui import source_presentation as source_presentation_module
from screen_selector.capture.application.timeline_edit_planner import (
    build_timeline_delete_plan,
)
from screen_selector.capture.application.video_cut_editor import (
    VideoCutBatchItemResult,
    VideoCutBatchResult,
    VideoCutRange,
)
from screen_selector.capture.application.export_controller import ExportController
from screen_selector.capture.application.playback_controller import PlaybackController
from screen_selector.capture.application.source_controller import SourceController
from screen_selector.capture.controller import ScreenCaptureController
from screen_selector.capture.model import ScreenCaptureModel
from screen_selector.capture.domain import capture_settings as capture_settings_module
from screph_capture.window_target import WindowHint
from screen_selector.capture.domain.capture_settings import CaptureSettings
from screen_selector.capture.domain.action_frame_index import (
    ActionFrameIndex,
    ActionFrameRecord,
)
from screen_selector.shared.frame_bound_delete_policy import (
    FRAME_BOUND_DELETE_POLICY_ASK,
    FRAME_BOUND_DELETE_POLICY_DELETE,
    FRAME_BOUND_DELETE_POLICY_DETACH,
    FRAME_BOUND_DELETE_POLICY_KEEP_INVALID,
)
from screen_selector.capture.domain.external_sources import (
    SOURCE_KIND_IMAGE_FILE,
    SOURCE_KIND_IMAGE_FOLDER,
    SOURCE_KIND_VIDEO_FILE,
    MediaSourceSpec,
    media_source_paths,
    media_source_spec_from_path,
    normalize_media_source_specs,
    serialize_media_source_specs,
)
from screen_selector.capture.domain.frame_manager import FrameManager
from screen_selector.capture.domain.media_source_history import (
    MediaSourceHistoryStore,
    media_source_project_key,
)
from screen_selector.capture.domain.project_timeline_state import (
    build_project_timeline_state,
    read_project_timeline_state,
    write_project_timeline_state,
)
from screen_selector.capture.ui.capture_source_panel import (
    CaptureSourcePanel,
)
from screen_selector.capture.ui.media_source_picker import (
    MEDIA_PICKER_GRID_SIZE,
    _MediaSourcePickerDialog,
)
from screen_selector.capture.ui.source_thumbnails import (
    MEDIA_PICKER_ICON_SIZE,
    MediaSourceIconProvider,
)
from screen_selector.capture.ui.source_presentation import format_source_selection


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


@pytest.fixture(scope="module")
def qapp():
    app = QApplication.instance() or QApplication([])
    return app


@pytest.fixture(autouse=True)
def isolated_capture_settings_runtime(monkeypatch, tmp_path):
    monkeypatch.setenv("QT_QPA_PLATFORM", "offscreen")
    fake_manager = _FakeSettingsManager()
    monkeypatch.setattr(
        capture_settings_module,
        "get_runtime_file",
        lambda *parts: tmp_path.joinpath(*parts),
    )
    _clear_settings_issue_state()
    yield fake_manager
    _clear_settings_issue_state()


def _clear_settings_issue_state():
    get_settings_issue_reporter().clear()
    try:
        from settings_modules.settings_fallback_notifier import (
            clear_settings_fallback_notices_for_tests,
        )

        clear_settings_fallback_notices_for_tests()
    except Exception:
        pass


def test_capture_setting_change_writes_only_changed_keys_and_retries_unsaved_value(qapp, isolated_capture_settings_runtime):
    manager = isolated_capture_settings_runtime
    settings = CaptureSettings(settings_manager=manager)
    manager.values.update(dict(capture_settings_module._provider_values(settings.get_settings_dict())))
    writes = []
    fail = [False]
    def save(key, value):
        writes.append((key, value))
        manager.values[key] = value  # The real manager also applies failed writes in memory.
        return not fail[0]
    manager.set_setting = save
    settings.set_fps(12)
    assert writes == [("capture.fps", 12)]
    fail[0] = True
    settings.set_fps(8)
    assert writes == [("capture.fps", 12), ("capture.fps", 8)]
    fail[0] = False
    settings._save_to_file()
    assert writes[-1] == ("capture.fps", 8) and len(writes) == 3
    settings._save_to_file()
    assert len(writes) == 3


def _wait_until(qapp, predicate, *, timeout_ms: int = 5000) -> bool:
    deadline = time.monotonic() + timeout_ms / 1000.0
    while time.monotonic() < deadline:
        qapp.processEvents()
        if predicate():
            return True
        QTest.qWait(10)
    qapp.processEvents()
    return bool(predicate())


def _create_test_video(path: Path, *, count: int = 4) -> Path:
    cv2 = pytest.importorskip("cv2")
    writer = cv2.VideoWriter(
        str(path),
        cv2.VideoWriter_fourcc(*"MJPG"),
        10.0,
        (32, 32),
    )
    if not writer.isOpened():
        pytest.skip("OpenCV VideoWriter не смог создать тестовое видео")
    for index in range(count):
        frame = np.full((32, 32, 3), 20 + index * 30, dtype=np.uint8)
        writer.write(frame)
    writer.release()
    assert path.exists()
    return path


def _video_source_spec(path: Path, *, count: int = 4) -> MediaSourceSpec:
    return MediaSourceSpec(
        kind=SOURCE_KIND_VIDEO_FILE,
        path=str(path),
        frame_count=count,
        fps=10.0,
        width=32,
        height=32,
    )


def _create_test_frames(folder: Path, count: int = 3) -> None:
    folder.mkdir(parents=True, exist_ok=True)
    for index in range(count):
        image = QImage(96, 64, QImage.Format.Format_RGB32)
        image.fill(QColor((index * 40) % 255, (index * 70) % 255, (index * 20) % 255))
        assert image.save(str(folder / f"frame_{index:03d}.png"))


def test_media_source_picker_dialog_uses_large_icon_source_list(qapp):
    dialog = _MediaSourcePickerDialog("")
    try:
        assert dialog.source_list.viewMode() == QListWidget.ViewMode.IconMode
        assert dialog.source_list.iconSize() == MEDIA_PICKER_ICON_SIZE
        assert dialog.source_list.gridSize() == MEDIA_PICKER_GRID_SIZE
        assert dialog.source_list.wordWrap() is True
    finally:
        dialog.close()
        dialog.deleteLater()


def test_media_source_selection_summary_uses_capture_panel_translation_context(
    monkeypatch,
):
    translations = {
        "Источник не выбран": "No source selected",
        "видео: {count}": "videos: {count}",
        "изображений: {count}": "images: {count}",
        "Изображений: {count}": "Images: {count}",
        "Источников: {count} ({details})": "Sources: {count} ({details})",
    }
    monkeypatch.setattr(
        source_presentation_module,
        "QCoreApplication",
        SimpleNamespace(
            translate=lambda context, source: (
                translations.get(source, source)
                if context == "CaptureSourcePanel"
                else source
            )
        ),
    )

    assert format_source_selection([]) == ("No source selected", "")
    text, _tooltip = format_source_selection(["clip.mp4", "frame.png"])
    assert text == "Sources: 2 (videos: 1, images: 1)"
    text, _tooltip = format_source_selection(["first.png", "second.png", "third.png"])
    assert text == "Images: 3"


def test_media_source_history_store_keeps_current_selection_per_project(tmp_path):
    first_project = media_source_project_key(tmp_path / "first.screph", "First")
    second_project = media_source_project_key(tmp_path / "second.screph", "Second")
    first_image = tmp_path / "first.png"
    second_image = tmp_path / "second.png"
    first_image.write_bytes(b"first")
    second_image.write_bytes(b"second")
    store = MediaSourceHistoryStore(tmp_path / "history.json", max_entries=3)

    store.record_selection(first_project, "First", [str(first_image)])
    store.record_selection(second_project, "Second", [str(second_image)])
    store.record_selection(first_project, "First", [str(first_image)])

    assert [spec.path for spec in store.current_sources(first_project)] == [
        str(first_image)
    ]
    assert [spec.path for spec in store.current_sources(second_project)] == [
        str(second_image)
    ]
    assert len(store.history(first_project)) == 1


def test_media_source_history_store_deduplicates_different_frame_count(tmp_path):
    project_key = media_source_project_key(tmp_path / "project.screph", "Project")
    folder_path = tmp_path / "folder"
    folder_path.mkdir()

    store = MediaSourceHistoryStore(tmp_path / "history.json")

    spec1 = MediaSourceSpec(kind="image_folder", path=str(folder_path), frame_count=5)
    store.record_selection(project_key, "Project", [spec1])

    spec2 = MediaSourceSpec(kind="image_folder", path=str(folder_path), frame_count=10)
    store.record_selection(project_key, "Project", [spec2])

    history_entries = store.history(project_key)
    assert len(history_entries) == 1

    current = store.current_sources(project_key)
    assert len(current) == 1
    assert current[0].frame_count == 10

    assert len(history_entries[0]["sources"]) == 1
    assert history_entries[0]["sources"][0]["frame_count"] == 10


def test_media_source_history_refuses_to_overwrite_invalid_store(tmp_path):
    for raw in [b"{broken", b"[]", b'{"schema_version":2,"projects":{}}']:
        path = tmp_path / "history.json"
        path.write_bytes(raw)
        store = MediaSourceHistoryStore(path)
        assert store.history("project") == []
        with pytest.raises(ValueError):
            store.record_selection("project", "Project", [str(tmp_path / "a.png")])
        assert path.read_bytes() == raw


def test_media_source_history_removal_uses_selection_after_reordering(tmp_path):
    import json

    path = tmp_path / "history.json"
    store = MediaSourceHistoryStore(path)
    store.record_selection("", "Global", [str(tmp_path / "a.png")])
    selected = store.history("")[0]["sources"]
    assert store.current_sources("")[0].path == str(tmp_path / "a.png")
    data = json.loads(path.read_text(encoding="utf-8"))
    data["projects"]["__global__"]["history"].insert(0, {"sources": []})
    path.write_text(json.dumps(data), encoding="utf-8")
    store.record_selection("", "Global", [str(tmp_path / "b.png")])
    store.remove_history_entry("", selected)
    assert [entry["sources"][0]["path"] for entry in store.history("")] == [
        str(tmp_path / "b.png")
    ]


def test_media_source_history_concurrent_stores_keep_all_projects(tmp_path):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Barrier

    path = tmp_path / "history.json"
    ready = Barrier(4)

    def record(index):
        store = MediaSourceHistoryStore(path)
        ready.wait(timeout=2)
        store.record_selection(str(index), str(index), [str(tmp_path / f"{index}.png")])

    with ThreadPoolExecutor(max_workers=4) as pool:
        list(pool.map(record, range(4)))
    store = MediaSourceHistoryStore(path)
    for index in range(4):
        assert store.current_sources(str(index))[0].path == str(tmp_path / f"{index}.png")
    assert not list(tmp_path.glob("*.tmp"))


def test_media_source_history_failed_replace_keeps_previous_file(monkeypatch, tmp_path):
    import screen_selector.capture.domain.media_source_history as module

    path = tmp_path / "history.json"
    store = MediaSourceHistoryStore(path)
    store.record_selection("p", "P", [str(tmp_path / "a.png")])
    before = path.read_bytes()

    def fail_replace(*args):
        raise OSError("simulated replace failure")

    monkeypatch.setattr(module.os, "replace", fail_replace)
    with pytest.raises(OSError, match="simulated"):
        store.clear_current_sources("p")
    assert path.read_bytes() == before
    assert not list(tmp_path.glob("*.tmp"))


def test_media_source_spec_serializes_resolved_frame_paths(tmp_path):
    folder_path = tmp_path / "frames"
    folder_path.mkdir()
    frame_paths = [folder_path / f"frame_{index:03d}.png" for index in range(2)]
    spec = MediaSourceSpec(
        kind=SOURCE_KIND_IMAGE_FOLDER,
        path=str(folder_path),
        frame_count=2,
        resolved_frame_paths=tuple(str(path) for path in frame_paths),
    )

    payload = serialize_media_source_specs([spec])
    restored = normalize_media_source_specs(payload)

    assert payload[0]["resolved_frame_paths"] == [str(path) for path in frame_paths]
    assert restored[0].resolved_frame_paths == tuple(str(path) for path in frame_paths)


@pytest.mark.parametrize("field,value", [
    ("fps", float("nan")), ("duration_seconds", float("inf")),
    ("frame_count", 1.5), ("source_start_frame", -1),
    ("recursive", "false"), ("enabled", "false"),
    ("resolved_frame_paths", "frame.png"),
])
def test_media_source_rejects_metadata_that_changes_meaning(field, value):
    with pytest.raises(ValueError):
        MediaSourceSpec(kind=SOURCE_KIND_VIDEO_FILE, path="clip.mp4", **{field: value})
    with pytest.raises(ValueError):
        normalize_media_source_specs([{"path": "clip.mp4", field: value}])


def test_media_source_rejects_broken_collection_and_explicit_backend():
    from screen_selector.capture.domain.external_sources import _resolve_cv2_backend

    with pytest.raises(ValueError, match="list"):
        normalize_media_source_specs({"sources": "clip.mp4"})
    cv = SimpleNamespace(CAP_ANY=0, CAP_FFMPEG=1900)
    assert _resolve_cv2_backend(cv, "ffmpeg") == 1900
    for backend in ("ffmepg", "gstreamer"):
        with pytest.raises(ValueError, match="backend"):
            _resolve_cv2_backend(cv, backend)


def test_media_source_specs_preserve_multiple_virtual_segments_of_same_video(
    tmp_path,
):
    video_path = tmp_path / "source.mp4"
    video_path.write_bytes(b"placeholder")
    specs = [
        MediaSourceSpec(
            kind=SOURCE_KIND_VIDEO_FILE,
            path=str(video_path),
            frame_count=20,
            fps=10.0,
            width=32,
            height=32,
            source_start_frame=0,
            segment_frame_count=3,
        ),
        MediaSourceSpec(
            kind=SOURCE_KIND_VIDEO_FILE,
            path=str(video_path),
            frame_count=20,
            fps=10.0,
            width=32,
            height=32,
            source_start_frame=8,
            segment_frame_count=5,
        ),
    ]

    payload = serialize_media_source_specs(specs)
    restored = normalize_media_source_specs(payload)

    assert len(restored) == 2
    assert [
        (spec.source_start_frame, spec.segment_frame_count)
        for spec in restored
    ] == [(0, 3), (8, 5)]


def test_media_source_picker_dialog_loads_project_history_entry(tmp_path, qapp):
    image_path = tmp_path / "frame.png"
    image = QImage(48, 36, QImage.Format.Format_RGB32)
    image.fill(QColor(20, 120, 220))
    assert image.save(str(image_path))
    project_key = media_source_project_key(tmp_path / "project.screph", "Project")
    store = MediaSourceHistoryStore(tmp_path / "history.json")
    store.record_selection(project_key, "Project", [str(image_path)])

    dialog = _MediaSourcePickerDialog(
        "",
        history_store=store,
        project_key=project_key,
        project_label="Project",
    )
    try:
        assert dialog.history_group is not None
        assert dialog.history_list.count() == 1
        assert dialog.history_load_btn.isEnabled() is True

        dialog.history_list.setCurrentRow(0)
        dialog._load_selected_history_entry()

        assert [spec.path for spec in dialog._sources.values()] == [str(image_path)]
        dialog._remove_selected_history_entry()
        assert dialog.history_list.count() == 0
        assert store.history(project_key) == []
    finally:
        dialog.close()
        dialog.deleteLater()


def test_capture_source_panel_binds_selected_files_to_active_project(tmp_path, qapp):
    del qapp
    first_image = tmp_path / "first.png"
    second_image = tmp_path / "second.png"
    for index, image_path in enumerate((first_image, second_image)):
        image = QImage(32, 32, QImage.Format.Format_RGB32)
        image.fill(QColor(20 + index * 80, 40, 80))
        assert image.save(str(image_path))

    first_project = tmp_path / "first.screph"
    second_project = tmp_path / "second.screph"
    store = MediaSourceHistoryStore(tmp_path / "history.json")
    store.record_selection(
        media_source_project_key(first_project, "First"),
        "First",
        [str(first_image)],
    )
    store.record_selection(
        media_source_project_key(second_project, "Second"),
        "Second",
        [str(second_image)],
    )

    panel = CaptureSourcePanel()
    panel._media_history_store = store
    try:
        panel.set_active_project_context(first_project, "First")
        assert [spec.path for spec in panel._selected_source_specs] == [
            str(first_image)
        ]
        assert panel.source_selection_label.text() == first_image.name

        panel.set_active_project_context(second_project, "Second")
        assert [spec.path for spec in panel._selected_source_specs] == [
            str(second_image)
        ]
        assert panel.source_selection_label.text() == second_image.name

        panel.set_active_project_context(tmp_path / "empty.screph", "Empty")
        assert panel._selected_source_specs == []
        assert panel.source_selection_label.text() == "Источник не выбран"
    finally:
        panel.close()
        panel.deleteLater()


def test_media_source_picker_icon_provider_uses_image_content(
    tmp_path,
    qapp,
):
    image_path = tmp_path / "red.png"
    image = QImage(48, 36, QImage.Format.Format_RGB32)
    image.fill(QColor(220, 30, 20))
    assert image.save(str(image_path))

    provider = MediaSourceIconProvider(MEDIA_PICKER_ICON_SIZE)
    icon = provider.icon_for_spec(
        media_source_spec_from_path(str(image_path))
    )
    pixmap = icon.pixmap(MEDIA_PICKER_ICON_SIZE)
    center_color = pixmap.toImage().pixelColor(
        MEDIA_PICKER_ICON_SIZE.width() // 2,
        MEDIA_PICKER_ICON_SIZE.height() // 2,
    )

    assert not icon.isNull()
    assert not pixmap.isNull()
    assert center_color.red() > 180
    assert center_color.green() < 80


def test_capture_settings_store_source_and_playback_settings(
    tmp_path,
    isolated_capture_settings_runtime,
):
    fake_manager = isolated_capture_settings_runtime
    settings = CaptureSettings(settings_manager=fake_manager)

    settings.update_source_settings(
        source_type="camera",
        source_path=str(tmp_path / "frames"),
        source_paths=[{"kind": "image_folder", "path": str(tmp_path / "frames")}],
        source_last_directory=str(tmp_path),
        stream_url="rtsp://example.local/stream",
        camera_index=2,
        backend="dshow",
        auto_start_stream=True,
    )
    settings.update_playback_settings(speed=1.5, loop=True)
    settings.update_capture_scope_settings(
        mode="selected_window",
        window_hint=WindowHint("win32", "Target", "TargetClass"),
        monitor_device_name=r"\\.\DISPLAY2",
        window_capture_cursor=False,
    )

    data = settings.get_settings_dict()
    assert data["source_settings"]["source_type"] == "camera"
    assert data["source_settings"]["source_paths"][0]["kind"] == "image_folder"
    assert data["source_settings"]["source_last_directory"] == str(tmp_path)
    assert data["source_settings"]["camera_index"] == 2
    assert data["source_settings"]["backend"] == "dshow"
    assert data["source_settings"]["auto_start_stream"] is True
    assert data["playback_settings"]["speed"] == pytest.approx(1.5)
    assert data["playback_settings"]["loop"] is True
    assert fake_manager.values["capture.source.source_type"] == "camera"
    assert fake_manager.values["capture.source.source_paths"][0]["path"] == str(
        tmp_path / "frames"
    )
    assert fake_manager.values["capture.source.source_last_directory"] == str(tmp_path)
    assert fake_manager.values["capture.source.camera_index"] == 2
    assert fake_manager.values["capture.source.backend"] == "dshow"
    assert fake_manager.values["capture.source.auto_start_stream"] is True
    assert fake_manager.values["capture.playback.speed"] == pytest.approx(1.5)
    assert fake_manager.values["capture.playback.loop"] is True
    assert data["capture_scope_settings"]["mode"] == "selected_window"
    assert data["capture_scope_settings"]["window_hint"] == WindowHint("win32", "Target", "TargetClass").to_dict()
    assert not {"window_hwnd", "window_process_id", "window_class_name", "window_title", "window_draw_border"}.intersection(data["capture_scope_settings"])
    assert data["capture_scope_settings"]["monitor_device_name"] == r"\\.\DISPLAY2"
    assert data["capture_scope_settings"]["window_capture_cursor"] is False
    assert fake_manager.values["capture.scope.mode"] == "selected_window"
    assert fake_manager.values["capture.scope.window_hint"] == WindowHint("win32", "Target", "TargetClass").to_dict()
    assert (
        fake_manager.values["capture.scope.monitor_device_name"]
        == r"\\.\DISPLAY2"
    )
    assert fake_manager.values["capture.scope.window_capture_cursor"] is False


def test_capture_settings_store_user_action_logging_settings(
    isolated_capture_settings_runtime,
):
    fake_manager = isolated_capture_settings_runtime
    settings = CaptureSettings(settings_manager=fake_manager)

    settings.update_user_action_logging_settings(
        enabled=False,
        summary_document=False,
        full_document=True,
    )

    data = settings.get_settings_dict()
    assert data["user_action_logging_settings"]["enabled"] is False
    assert data["user_action_logging_settings"]["summary_document"] is False
    assert data["user_action_logging_settings"]["full_document"] is True
    assert fake_manager.values["capture.user_actions.enabled"] is False
    assert fake_manager.values["capture.user_actions.summary_document"] is False
    assert fake_manager.values["capture.user_actions.full_document"] is True


def test_capture_settings_store_recording_strategy_and_action_sequence_settings(
    isolated_capture_settings_runtime,
):
    fake_manager = isolated_capture_settings_runtime
    settings = CaptureSettings(settings_manager=fake_manager)

    assert settings.set_recording_strategy("action_sequence") is True
    settings.update_action_sequence_settings(
        capture_on_key_up=True,
        capture_on_mouse_click=False,
        capture_on_key_click=False,
        capture_after_delay_ms=0,
        min_ms_between_action_frames=0,
        ring_buffer_interval_ms=75,
        ring_buffer_max_age_ms=250,
        classify_mouse_clicks=False,
        mouse_click_max_duration_ms=175,
        classify_key_clicks=False,
        key_click_max_duration_ms=225,
        include_mouse_move_frames=True,
    )
    settings.update_automation_context_settings(
        write_raw_events=False,
        agent_export_mode="disabled",
    )
    assert settings.action_timeline_settings.reorder_on_grouping is True
    settings.update_action_timeline_settings(
        show_derived_before=False,
        bound_data_delete_policy=FRAME_BOUND_DELETE_POLICY_DETACH,
        reorder_on_grouping=False,
    )
    settings.update_input_diagnostics_settings(
        show_stream_warnings=False,
        provider_fallback="disabled",
    )

    data = settings.get_settings_dict()
    assert data["action_timeline_settings"]["reorder_on_grouping"] is False
    assert fake_manager.values["capture.timeline.reorder_on_grouping"] is False
    assert data["recording_strategy"] == "action_sequence"
    assert data["action_sequence_settings"]["capture_on_key_up"] is True
    assert data["action_sequence_settings"]["capture_on_mouse_click"] is False
    assert data["action_sequence_settings"]["capture_on_key_click"] is False
    assert data["action_sequence_settings"]["capture_after_delay_ms"] == 0
    assert data["action_sequence_settings"]["min_ms_between_action_frames"] == 0
    assert data["action_sequence_settings"]["ring_buffer_interval_ms"] == 75
    assert data["action_sequence_settings"]["ring_buffer_max_age_ms"] == 250
    assert data["action_sequence_settings"]["classify_mouse_clicks"] is False
    assert data["action_sequence_settings"]["mouse_click_max_duration_ms"] == 175
    assert data["action_sequence_settings"]["classify_key_clicks"] is False
    assert data["action_sequence_settings"]["key_click_max_duration_ms"] == 225
    assert data["action_sequence_settings"]["include_mouse_move_frames"] is True
    assert data["automation_context_settings"]["write_raw_events"] is False
    assert data["automation_context_settings"]["agent_export_mode"] == "disabled"
    assert data["action_timeline_settings"]["show_derived_before"] is False
    assert (
        data["action_timeline_settings"]["bound_data_delete_policy"]
        == FRAME_BOUND_DELETE_POLICY_DETACH
    )
    assert data["input_diagnostics_settings"]["show_stream_warnings"] is False
    assert data["input_diagnostics_settings"]["provider_fallback"] == "disabled"
    assert fake_manager.values["capture.recording_strategy"] == "action_sequence"
    assert fake_manager.values["capture.action_sequence.capture_on_key_up"] is True
    assert (
        fake_manager.values["capture.action_sequence.capture_on_mouse_click"]
        is False
    )
    assert fake_manager.values["capture.action_sequence.capture_on_key_click"] is False
    assert fake_manager.values["capture.action_sequence.capture_after_delay_ms"] == 0
    assert (
        fake_manager.values["capture.action_sequence.min_ms_between_action_frames"]
        == 0
    )
    assert fake_manager.values["capture.action_sequence.ring_buffer_interval_ms"] == 75
    assert fake_manager.values["capture.action_sequence.ring_buffer_max_age_ms"] == 250
    assert fake_manager.values["capture.action_sequence.classify_mouse_clicks"] is False
    assert (
        fake_manager.values["capture.action_sequence.mouse_click_max_duration_ms"]
        == 175
    )
    assert fake_manager.values["capture.action_sequence.classify_key_clicks"] is False
    assert (
        fake_manager.values["capture.action_sequence.key_click_max_duration_ms"]
        == 225
    )
    assert fake_manager.values["capture.automation_context.write_raw_events"] is False
    assert fake_manager.values["capture.automation_context.agent_export_mode"] == "disabled"
    assert fake_manager.values["capture.timeline.show_derived_before"] is False
    assert (
        fake_manager.values["capture.timeline.bound_data_delete_policy"]
        == FRAME_BOUND_DELETE_POLICY_DETACH
    )
    assert (
        fake_manager.values["capture.input_diagnostics.show_stream_warnings"] is False
    )
    assert (
        fake_manager.values["capture.input_diagnostics.provider_fallback"]
        == "disabled"
    )


def test_capture_settings_store_privacy_redaction_setting(
    isolated_capture_settings_runtime,
):
    fake_manager = isolated_capture_settings_runtime
    settings = CaptureSettings(settings_manager=fake_manager)

    assert settings.privacy_settings.redaction_enabled is False
    settings.update_privacy_settings(redaction_enabled=True)

    data = settings.get_settings_dict()
    assert data["privacy_settings"]["redaction_enabled"] is True
    assert fake_manager.values["capture.privacy.redaction_enabled"] is True


def test_capture_legacy_settings_file_reports_issue_and_resets(
    tmp_path,
    isolated_capture_settings_runtime,
):
    settings_path = (
        tmp_path
        / "screen_selector"
        / "capture"
        / "recording_tab_settings.json"
    )
    settings_path.parent.mkdir(parents=True)
    settings_path.write_text("{not valid json", encoding="utf-8")

    reporter = get_settings_issue_reporter()

    try:
        settings = CaptureSettings(
            settings_manager=isolated_capture_settings_runtime
        )

        issues = [
            issue
            for issue in reporter.issues()
            if issue.key == "capture.settings.legacy_file"
        ]
        assert issues
        assert issues[0].owner == "screen_selector.capture"
        assert issues[0].reason == "legacy_reset"
        assert str(settings_path) in issues[0].details
        assert not settings_path.exists()
        assert settings.fps == 4
        assert settings.current_mode == "automatic"
    finally:
        _clear_settings_issue_state()


def test_capture_advanced_settings_file_reports_issue_and_resets(
    tmp_path,
    isolated_capture_settings_runtime,
):
    settings_path = (
        tmp_path
        / "screen_selector"
        / "capture"
        / "advanced_settings.json"
    )
    settings_path.parent.mkdir(parents=True)
    settings_path.write_text('{"image_series": {"format": "jpg"}}', encoding="utf-8")

    reporter = get_settings_issue_reporter()

    try:
        settings = CaptureSettings(
            settings_manager=isolated_capture_settings_runtime
        )

        issues = [
            issue
            for issue in reporter.issues()
            if issue.key == "capture.settings.legacy_advanced_file"
        ]
        assert issues
        assert issues[0].owner == "screen_selector.capture"
        assert issues[0].reason == "legacy_reset"
        assert str(settings_path) in issues[0].details
        assert not settings_path.exists()
        assert settings.image_series_settings.format == "png"
    finally:
        _clear_settings_issue_state()


def test_source_controller_loads_image_sequence(
    tmp_path,
    qapp,
    isolated_capture_settings_runtime,
):
    frames_dir = tmp_path / "frames"
    _create_test_frames(frames_dir, count=4)

    frame_manager = FrameManager()
    settings = CaptureSettings(settings_manager=isolated_capture_settings_runtime)
    controller = SourceController(frame_manager, settings)

    assert controller.open_image_sequence(str(frames_dir)) is True
    assert _wait_until(qapp, lambda: not controller.is_media_update_pending)
    assert frame_manager.has_external_source() is True
    assert frame_manager.get_frame_count() == 4

    first_frame = frame_manager.get_frame(0)
    assert first_frame is not None
    assert not first_frame.isNull()

    controller.cleanup()


def test_source_controller_media_import_close_api_is_idle_safe(
    qapp,
    isolated_capture_settings_runtime,
):
    del qapp
    frame_manager = FrameManager()
    settings = CaptureSettings(settings_manager=isolated_capture_settings_runtime)
    controller = SourceController(frame_manager, settings)

    assert controller.has_active_media_import() is False
    assert controller.active_media_import_summary() == ""
    assert controller.wait_for_active_media_import(timeout_ms=1) is True
    assert controller.cancel_active_media_import(timeout_ms=1) is True

    controller.cleanup()


def test_source_controller_loads_mixed_media_sources(
    tmp_path,
    qapp,
    isolated_capture_settings_runtime,
):
    frames_dir = tmp_path / "frames"
    _create_test_frames(frames_dir, count=2)
    single_image = tmp_path / "single.png"
    image = QImage(32, 32, QImage.Format.Format_RGB32)
    image.fill(QColor(10, 20, 30))
    assert image.save(str(single_image))

    frame_manager = FrameManager()
    settings = CaptureSettings(settings_manager=isolated_capture_settings_runtime)
    controller = SourceController(frame_manager, settings)

    assert controller.open_media_sources([str(single_image), str(frames_dir)]) is True
    assert _wait_until(qapp, lambda: not controller.is_media_update_pending)
    assert settings.source_settings.source_type == "media_files"
    assert media_source_paths(settings.source_settings.source_paths) == [
        str(single_image),
        str(frames_dir),
    ]
    assert frame_manager.has_external_source() is True
    assert frame_manager.get_frame_count() == 3

    assert frame_manager.get_frame(0) is not None
    assert frame_manager.get_frame(2) is not None

    controller.cleanup()


def test_source_controller_appends_new_media_sources_to_existing_timeline(
    tmp_path,
    qapp,
    isolated_capture_settings_runtime,
):
    del qapp
    first_image = tmp_path / "first.png"
    second_image = tmp_path / "second.png"
    for index, image_path in enumerate((first_image, second_image)):
        image = QImage(32, 32, QImage.Format.Format_RGB32)
        image.fill(QColor(20 + index * 80, 40, 80))
        assert image.save(str(image_path))

    frame_manager = FrameManager()
    settings = CaptureSettings(settings_manager=isolated_capture_settings_runtime)
    controller = SourceController(frame_manager, settings)

    assert controller.open_media_sources([str(first_image)]) is True
    assert frame_manager.get_frame_count() == 1
    assert frame_manager.current_frame == 0

    assert controller.open_media_sources([str(second_image)]) is True

    assert media_source_paths(settings.source_settings.source_paths) == [
        str(first_image),
        str(second_image),
    ]
    assert [
        (clip["source_path"], clip["start_frame"], clip["end_frame"])
        for clip in frame_manager.get_timeline_media_clips()
    ] == [
        (str(first_image), 0, 0),
        (str(second_image), 1, 1),
    ]
    assert frame_manager.get_frame_count() == 2
    assert frame_manager.current_frame == 1

    controller.cleanup()


def test_source_controller_can_replace_existing_media_timeline(
    tmp_path,
    qapp,
    isolated_capture_settings_runtime,
):
    del qapp
    first_image = tmp_path / "first.png"
    second_image = tmp_path / "second.png"
    for index, image_path in enumerate((first_image, second_image)):
        image = QImage(32, 32, QImage.Format.Format_RGB32)
        image.fill(QColor(20 + index * 80, 40, 80))
        assert image.save(str(image_path))

    frame_manager = FrameManager()
    settings = CaptureSettings(settings_manager=isolated_capture_settings_runtime)
    controller = SourceController(frame_manager, settings)

    assert controller.open_media_sources([str(first_image)]) is True
    assert frame_manager.get_frame_count() == 1

    assert controller.replace_media_sources([str(second_image)]) is True

    assert media_source_paths(settings.source_settings.source_paths) == [
        str(second_image),
    ]
    assert [
        (clip["source_path"], clip["start_frame"], clip["end_frame"])
        for clip in frame_manager.get_timeline_media_clips()
    ] == [(str(second_image), 0, 0)]
    assert frame_manager.get_frame_count() == 1
    assert frame_manager.current_frame == 0

    controller.cleanup()


def test_source_controller_restores_saved_playhead_for_replace_and_append(
    tmp_path,
    qapp,
    isolated_capture_settings_runtime,
):
    del qapp
    image_paths = []
    for index in range(4):
        image_path = tmp_path / f"frame_{index}.png"
        image = QImage(32, 32, QImage.Format.Format_RGB32)
        image.fill(QColor(20 + index * 20, 40, 80))
        assert image.save(str(image_path))
        image_paths.append(image_path)

    frame_manager = FrameManager()
    settings = CaptureSettings(settings_manager=isolated_capture_settings_runtime)
    controller = SourceController(frame_manager, settings)

    assert controller.replace_media_sources(
        [str(image_paths[0]), str(image_paths[1])],
        focus_frame_index=1,
    )
    assert frame_manager.current_frame == 1

    assert controller.open_media_sources(
        [str(image_paths[2]), str(image_paths[3])],
        focus_frame_index=1,
    )
    assert frame_manager.current_frame == 3

    controller.cleanup()


def test_source_controller_appends_video_after_existing_media_and_focuses_new_clip(
    tmp_path,
    qapp,
    isolated_capture_settings_runtime,
):
    first_image = tmp_path / "first.png"
    image = QImage(32, 32, QImage.Format.Format_RGB32)
    image.fill(QColor(20, 40, 80))
    assert image.save(str(first_image))
    video_path = _create_test_video(tmp_path / "clip.avi", count=3)

    frame_manager = FrameManager()
    settings = CaptureSettings(settings_manager=isolated_capture_settings_runtime)
    controller = SourceController(frame_manager, settings)
    ready_frames: list[int] = []
    controller.external_frame_ready.connect(ready_frames.append)

    assert controller.open_media_sources([str(first_image)]) is True
    assert frame_manager.get_frame_count() == 1
    assert frame_manager.current_frame == 0

    assert controller.open_media_sources([str(video_path)]) is True
    assert _wait_until(
        qapp,
        lambda: frame_manager.has_external_source()
        and frame_manager.get_frame_count() == 4
        and frame_manager.current_frame == 1,
    )

    assert media_source_paths(settings.source_settings.source_paths) == [
        str(first_image),
        str(video_path),
    ]
    clips = frame_manager.get_timeline_media_clips()
    assert [(clip["source_path"], clip["start_frame"], clip["end_frame"]) for clip in clips] == [
        (str(first_image), 0, 0),
        (str(video_path), 1, 3),
    ]
    assert _wait_until(
        qapp,
        lambda: frame_manager.get_cached_external_frame(1) is not None
        and ready_frames
        and ready_frames[-1] == 1,
    )

    controller.cleanup()


def test_model_emits_current_frame_changed_when_frame_manager_changes_directly(
    tmp_path,
    qapp,
    isolated_capture_settings_runtime,
):
    del qapp
    first_image = tmp_path / "first.png"
    second_image = tmp_path / "second.png"
    for index, image_path in enumerate((first_image, second_image)):
        image = QImage(32, 32, QImage.Format.Format_RGB32)
        image.fill(QColor(20 + index * 70, 40, 80))
        assert image.save(str(image_path))

    model = ScreenCaptureModel(settings_manager=isolated_capture_settings_runtime)
    emitted: list[int] = []
    model.current_frame_changed.connect(emitted.append)

    assert model.frame_manager.set_external_media_sources(
        [str(first_image), str(second_image)],
        size_mb=1,
        auto_flush=True,
        flush_threshold=0.8,
    )

    assert model.frame_manager.set_current_frame(1) is True

    assert emitted[-1] == 1
    assert model.get_current_frame_number() == 1


def test_model_clears_external_frame_states_when_frame_manager_resets_source(
    tmp_path,
    qapp,
    isolated_capture_settings_runtime,
):
    del qapp
    image_path = tmp_path / "frame.png"
    image = QImage(32, 32, QImage.Format.Format_RGB32)
    image.fill(QColor(20, 40, 80))
    assert image.save(str(image_path))
    model = ScreenCaptureModel(settings_manager=isolated_capture_settings_runtime)
    model.set_external_frame_state(
        {
            "frame_index": 0,
            "state": "queued",
            "source_generation": 1,
            "request_id": 7,
        }
    )

    assert model.get_external_frame_state(0)["state"] == "queued"

    assert model.frame_manager.set_external_media_sources(
        [str(image_path)],
        size_mb=1,
        auto_flush=True,
        flush_threshold=0.8,
    )

    assert model.get_external_frame_state(0)["state"] == "unknown"


def test_model_timeline_thumbnail_request_returns_real_requester_result(
    qapp,
    isolated_capture_settings_runtime,
):
    del qapp
    model = ScreenCaptureModel(settings_manager=isolated_capture_settings_runtime)
    requests = []

    model.set_timeline_thumbnail_frame_requester(
        lambda frame_index: requests.append(frame_index) or False
    )

    assert model.request_timeline_thumbnail_frame(7) is False
    assert requests == [7]


def test_model_delete_frame_ranges_remaps_frame_bound_metadata(
    qapp,
    isolated_capture_settings_runtime,
):
    del qapp
    model = ScreenCaptureModel(settings_manager=isolated_capture_settings_runtime)
    for index in range(6):
        image = QImage(16, 16, QImage.Format.Format_RGB32)
        image.fill(QColor(20 + index, 40, 80))
        model.add_frame(QPixmap.fromImage(image))
    model.action_frame_index.append(
        ActionFrameRecord(
            frame_index=1,
            frame_id="frame-1",
            action_id="act-before",
            event_id="evt-before",
            phase="action",
            event_type="key_down",
            time_ms=0,
            capture_elapsed_ms=0,
            capture_latency_ms=0,
        )
    )
    model.action_frame_index.append(
        ActionFrameRecord(
            frame_index=3,
            frame_id="frame-3",
            action_id="act-deleted",
            event_id="evt-deleted",
            phase="action",
            event_type="key_down",
            time_ms=0,
            capture_elapsed_ms=0,
            capture_latency_ms=0,
        )
    )
    model.action_frame_index.append(
        ActionFrameRecord(
            frame_index=5,
            frame_id="frame-5",
            action_id="act-after",
            event_id="evt-after",
            phase="after",
            event_type="key_down",
            time_ms=0,
            capture_elapsed_ms=0,
            capture_latency_ms=0,
            derived_from_frame_index=4,
        )
    )
    model.action_frame_index.append(
        ActionFrameRecord(
            frame_index=4,
            frame_id="frame-4",
            action_id="act-derived-deleted",
            event_id="evt-derived-deleted",
            phase="before",
            event_type="key_down",
            time_ms=0,
            capture_elapsed_ms=0,
            capture_latency_ms=0,
            physical_capture=False,
            derived_from_frame_index=3,
            derived_from_frame_id="frame-3",
            derived_from_action_id="act-deleted",
            derived_from_event_id="evt-deleted",
            derived_from_phase="action",
        )
    )
    model.set_external_frame_state({"frame_index": 1, "state": "ready"})
    model.set_external_frame_state({"frame_index": 3, "state": "decoding"})
    model.set_external_frame_state({"frame_index": 5, "state": "failed"})

    deleted = model.delete_frame_ranges([(2, 3)])

    assert deleted == 2
    assert [
        (
            record.action_id,
            record.frame_index,
            record.derived_from_frame_index,
            record.derived_from_action_id,
            record.derived_from_binding_status,
            record.derived_from_former_frame_index,
        )
        for record in model.action_frame_index.records()
    ] == [
        ("act-before", 1, None, "", "bound", None),
        ("act-after", 3, 2, "", "bound", None),
        ("act-derived-deleted", 2, None, "act-deleted", "invalid", 3),
    ]
    assert model.get_external_frame_state(1)["state"] == "ready"
    assert model.get_external_frame_state(3)["state"] == "failed"
    assert model.get_external_frame_state(5)["state"] == "unknown"


def test_model_delete_frame_ranges_can_detach_bound_action_records(
    qapp,
    isolated_capture_settings_runtime,
):
    del qapp
    model = ScreenCaptureModel(settings_manager=isolated_capture_settings_runtime)
    for index in range(5):
        image = QImage(16, 16, QImage.Format.Format_RGB32)
        image.fill(QColor(20 + index, 40, 80))
        model.add_frame(QPixmap.fromImage(image))
    model.action_frame_index.append(
        ActionFrameRecord(
            frame_index=2,
            frame_id="frame-2",
            action_id="act-deleted",
            event_id="evt-deleted",
            phase="action",
            event_type="key_down",
            time_ms=0,
            capture_elapsed_ms=0,
            capture_latency_ms=0,
        )
    )
    model.action_frame_index.append(
        ActionFrameRecord(
            frame_index=4,
            frame_id="frame-4",
            action_id="act-after",
            event_id="evt-after",
            phase="after",
            event_type="key_down",
            time_ms=0,
            capture_elapsed_ms=0,
            capture_latency_ms=0,
        )
    )

    assert model.count_frame_bound_data_in_ranges([(2, 2)])["action_records"] == 1
    deleted = model.delete_frame_ranges(
        [(2, 2)],
        bound_data_policy=FRAME_BOUND_DELETE_POLICY_DETACH,
    )

    assert deleted == 1
    assert [
        (record.action_id, record.frame_index, record.frame_binding_status, record.former_frame_index)
        for record in model.action_frame_index.records()
    ] == [
        ("act-deleted", -1, "detached", 2),
        ("act-after", 3, "bound", None),
    ]
    assert model.action_frame_index.records_for_frame(2) == ()


def test_model_delete_frame_ranges_can_keep_invalid_bound_action_records(
    qapp,
    isolated_capture_settings_runtime,
):
    del qapp
    model = ScreenCaptureModel(settings_manager=isolated_capture_settings_runtime)
    for index in range(5):
        image = QImage(16, 16, QImage.Format.Format_RGB32)
        image.fill(QColor(20 + index, 40, 80))
        model.add_frame(QPixmap.fromImage(image))
    model.action_frame_index.append(
        ActionFrameRecord(
            frame_index=2,
            frame_id="frame-2",
            action_id="act-invalid",
            event_id="evt-invalid",
            phase="action",
            event_type="key_down",
            time_ms=0,
            capture_elapsed_ms=0,
            capture_latency_ms=0,
        )
    )
    model.action_frame_index.append(
        ActionFrameRecord(
            frame_index=4,
            frame_id="frame-4",
            action_id="act-after",
            event_id="evt-after",
            phase="after",
            event_type="key_down",
            time_ms=0,
            capture_elapsed_ms=0,
            capture_latency_ms=0,
        )
    )

    deleted = model.delete_frame_ranges(
        [(2, 2)],
        bound_data_policy=FRAME_BOUND_DELETE_POLICY_KEEP_INVALID,
    )

    assert deleted == 1
    assert [
        (record.action_id, record.frame_index, record.frame_binding_status, record.former_frame_index)
        for record in model.action_frame_index.records()
    ] == [
        ("act-invalid", -1, "invalid", 2),
        ("act-after", 3, "bound", None),
    ]
    assert model.action_frame_index.records_for_frame(2) == ()


def test_action_frame_index_batches_disk_write_outcomes_into_one_change_signal(qapp):
    del qapp
    index = ActionFrameIndex()
    for ordinal, path in enumerate(("first.png", "second.png")):
        index.append(
            ActionFrameRecord(
                frame_index=ordinal,
                frame_id=f"frame-{ordinal}",
                action_id=f"act-{ordinal}",
                event_id=f"evt-{ordinal}",
                phase="action",
                event_type="key_down",
                time_ms=0,
                capture_elapsed_ms=0,
                capture_latency_ms=0,
                path=path,
                disk_save_status="queued",
            )
        )
    notifications = []
    index.records_changed.connect(lambda: notifications.append(None))

    assert index.reconcile_disk_save_outcomes(
        {
            "first.png": ("written", ""),
            "second.png": ("failed", "disk full"),
        }
    ) == 2
    assert len(notifications) == 1
    assert [
        (record.disk_save_status, record.disk_save_error)
        for record in index.records()
    ] == [("written", ""), ("failed", "disk full")]


def test_capture_controller_resolves_bound_data_policy_from_dialog_when_needed():
    class _ControllerHarness(ScreenCaptureController):
        def __init__(self):
            pass

    controller = _ControllerHarness()
    controller.model = SimpleNamespace(
        capture_settings=SimpleNamespace(
            action_timeline_settings=SimpleNamespace(
                bound_data_delete_policy=FRAME_BOUND_DELETE_POLICY_ASK,
            )
        ),
        count_frame_bound_data_in_ranges=lambda ranges: {"action_records": 1},
    )
    controller.view = SimpleNamespace(
        count_timeline_frame_bound_data_in_ranges=lambda ranges: {
            "cv_metrics_records": 0
        }
    )
    asked = []

    def _ask(summary):
        asked.append(dict(summary))
        return FRAME_BOUND_DELETE_POLICY_DELETE

    controller._ask_frame_bound_delete_policy = _ask

    policy = ScreenCaptureController._resolve_frame_bound_delete_policy(
        controller,
        [(2, 2)],
    )

    assert policy == FRAME_BOUND_DELETE_POLICY_DELETE
    assert asked == [{"action_records": 1}]


def test_playback_controller_tracks_direct_frame_manager_current_frame_changes(
    tmp_path,
    qapp,
    isolated_capture_settings_runtime,
):
    del qapp
    first_image = tmp_path / "first.png"
    second_image = tmp_path / "second.png"
    for index, image_path in enumerate((first_image, second_image)):
        image = QImage(32, 32, QImage.Format.Format_RGB32)
        image.fill(QColor(20 + index * 70, 40, 80))
        assert image.save(str(image_path))

    frame_manager = FrameManager()
    settings = CaptureSettings(settings_manager=isolated_capture_settings_runtime)
    playback = PlaybackController(frame_manager, settings)

    assert frame_manager.set_external_media_sources(
        [str(first_image), str(second_image)],
        size_mb=1,
        auto_flush=True,
        flush_threshold=0.8,
    )
    assert frame_manager.set_current_frame(1) is True

    assert playback.current_frame_index == 1


def test_frame_manager_deletes_captured_frame_ranges(qapp):
    del qapp
    frame_manager = FrameManager()
    colors = [QColor(20 + index * 30, 40, 80) for index in range(5)]
    for color in colors:
        image = QImage(16, 16, QImage.Format.Format_RGB32)
        image.fill(color)
        frame_manager.add_frame(QPixmap.fromImage(image))
    assert frame_manager.set_current_frame(3) is True

    deleted = frame_manager.delete_frame_ranges([(1, 2), (4, 4)])

    assert deleted == 3
    assert frame_manager.get_frame_count() == 2
    assert frame_manager.current_frame == 1


def test_frame_manager_deletes_external_timeline_ranges_virtually(
    tmp_path,
    qapp,
):
    del qapp
    first_image = tmp_path / "first.png"
    second_image = tmp_path / "second.png"
    for index, image_path in enumerate((first_image, second_image)):
        image = QImage(32, 32, QImage.Format.Format_RGB32)
        image.fill(QColor(20 + index * 80, 40, 80))
        assert image.save(str(image_path))
    video_path = _create_test_video(tmp_path / "clip.avi", count=5)

    frame_manager = FrameManager()
    assert frame_manager.set_external_media_sources(
        [
            str(first_image),
            MediaSourceSpec(
                kind=SOURCE_KIND_VIDEO_FILE,
                path=str(video_path),
                frame_count=5,
            ),
            str(second_image),
        ],
        size_mb=1,
        auto_flush=True,
        flush_threshold=0.8,
    )

    deleted = frame_manager.delete_frame_ranges([(0, 1), (3, 4)])

    assert deleted == 4
    assert frame_manager.get_frame_count() == 3
    assert frame_manager.video_frame_request_for_index(0)["local_frame_index"] == 1
    assert frame_manager.video_frame_request_for_index(1)["local_frame_index"] == 4
    assert frame_manager.video_frame_request_for_index(2) is None
    clips = frame_manager.get_timeline_media_clips()
    assert [
        (
            clip["source_path"],
            clip["start_frame"],
            clip["end_frame"],
            clip["source_start_frame"],
            clip["source_end_frame"],
        )
        for clip in clips
    ] == [
        (str(video_path), 0, 0, 1, 1),
        (str(video_path), 1, 1, 4, 4),
        (str(second_image), 2, 2, 0, 0),
    ]
    assert frame_manager.get_frame(2) is not None


def test_frame_manager_reloads_persisted_virtual_video_segments(
    tmp_path,
    qapp,
):
    del qapp
    video_path = _create_test_video(tmp_path / "source.avi", count=10)
    source_spec = _video_source_spec(video_path, count=10)
    frame_manager = FrameManager()
    assert frame_manager.set_external_media_sources(
        [source_spec],
        size_mb=1,
        auto_flush=True,
        flush_threshold=0.8,
    )

    assert frame_manager.delete_frame_ranges([(3, 5)]) == 3
    persisted_specs = frame_manager.get_timeline_media_source_specs()

    assert [
        (spec.source_start_frame, spec.segment_frame_count)
        for spec in persisted_specs
    ] == [(0, 3), (6, 4)]

    reloaded = FrameManager()
    assert reloaded.set_external_media_sources(
        persisted_specs,
        size_mb=1,
        auto_flush=True,
        flush_threshold=0.8,
    )
    assert reloaded.get_frame_count() == 7
    assert reloaded.video_frame_request_for_index(0)["local_frame_index"] == 0
    assert reloaded.video_frame_request_for_index(2)["local_frame_index"] == 2
    assert reloaded.video_frame_request_for_index(3)["local_frame_index"] == 6
    assert reloaded.video_frame_request_for_index(6)["local_frame_index"] == 9
    assert [
        (clip["fps"], clip["width"], clip["height"])
        for clip in reloaded.get_timeline_media_clips()
    ] == [(10.0, 32, 32), (10.0, 32, 32)]


def test_project_timeline_sidecar_reloads_real_video_cut_segments(
    tmp_path,
    qapp,
):
    del qapp
    project_path = tmp_path / "project.json"
    project_path.write_text("{}", encoding="utf-8")
    video_path = _create_test_video(tmp_path / "source.avi", count=10)
    frame_manager = FrameManager()
    assert frame_manager.set_external_media_sources(
        [_video_source_spec(video_path, count=10)],
        size_mb=1,
        auto_flush=True,
        flush_threshold=0.8,
    )

    assert frame_manager.delete_frame_ranges([(3, 5)]) == 3
    assert frame_manager.set_current_frame(4)
    state = build_project_timeline_state(
        sources=frame_manager.get_timeline_media_source_specs(),
        clips=frame_manager.get_timeline_media_clips(),
        frame_count=frame_manager.get_frame_count(),
        current_frame=frame_manager.get_current_frame_number(),
    )
    write_project_timeline_state(project_path, state)
    restored = read_project_timeline_state(project_path)

    assert restored is not None
    assert restored.current_frame == 4
    assert [
        (spec.source_start_frame, spec.segment_frame_count)
        for spec in restored.sources
    ] == [(0, 3), (6, 4)]

    reloaded = FrameManager()
    assert reloaded.set_external_media_sources(
        restored.sources,
        size_mb=1,
        auto_flush=True,
        flush_threshold=0.8,
    )
    assert reloaded.get_frame_count() == 7
    assert reloaded.video_frame_request_for_index(2)["local_frame_index"] == 2
    assert reloaded.video_frame_request_for_index(3)["local_frame_index"] == 6
    assert reloaded.video_frame_request_for_index(6)["local_frame_index"] == 9


def test_source_controller_persists_empty_virtual_timeline_after_full_delete(
    tmp_path,
    qapp,
    isolated_capture_settings_runtime,
):
    del qapp
    video_path = _create_test_video(tmp_path / "source.avi", count=4)
    frame_manager = FrameManager()
    settings = CaptureSettings(settings_manager=isolated_capture_settings_runtime)
    controller = SourceController(frame_manager, settings)
    assert frame_manager.set_external_media_sources(
        [_video_source_spec(video_path, count=4)],
        size_mb=1,
        auto_flush=True,
        flush_threshold=0.8,
    )

    assert frame_manager.delete_frame_ranges([(0, 3)]) == 4
    assert frame_manager.has_external_source() is False
    assert controller.commit_virtual_timeline_edit() is True

    assert settings.source_settings.source_type == "media_files"
    assert settings.source_settings.source_paths == []
    controller.cleanup()


def test_frame_manager_keeps_last_cached_frame_when_frame_exceeds_cache_limit(
    tmp_path,
    qapp,
):
    del qapp
    image_path = tmp_path / "frame.png"
    image = QImage(16, 16, QImage.Format.Format_RGB32)
    image.fill(QColor(10, 20, 30))
    assert image.save(str(image_path))

    frame_manager = FrameManager()
    assert frame_manager.set_external_media_sources(
        [str(image_path)],
        size_mb=1,
        auto_flush=True,
        flush_threshold=0.5,
    )

    oversized = QPixmap(900, 900)
    oversized.fill(QColor(120, 40, 20))
    smaller = QImage(16, 16, QImage.Format.Format_RGB32)
    smaller.fill(QColor(10, 20, 30))
    assert frame_manager.cache_external_frame_image(0, smaller) is True

    assert frame_manager.cache_external_frame(0, oversized) is True

    cached = frame_manager.get_cached_external_frame(0)
    assert cached is not None
    assert not cached.isNull()
    assert frame_manager.get_cached_external_frame_image(0) is None
    assert frame_manager._cache_bytes + frame_manager._image_cache_bytes == (
        frame_manager._estimate_pixmap_bytes(oversized)
    )


def test_frame_manager_external_image_and_pixmap_share_lru_budget(tmp_path, qapp):
    del qapp
    paths = []
    for index in range(3):
        path = tmp_path / f"frame_{index}.png"
        source = QImage(16, 16, QImage.Format.Format_RGB32)
        source.fill(QColor(index * 30, 20, 30))
        assert source.save(str(path))
        paths.append(str(path))

    frame_manager = FrameManager()
    assert frame_manager.set_external_media_sources(
        paths, size_mb=1, auto_flush=False, flush_threshold=0.8,
    )
    image = QImage(300, 300, QImage.Format.Format_RGB32)
    image.fill(QColor(10, 20, 30))
    pixmap = QPixmap.fromImage(image)

    assert frame_manager.cache_external_frame(0, pixmap)
    assert frame_manager.cache_external_frame_image(1, image)
    assert frame_manager.get_cached_external_frame(0) is not None
    assert frame_manager.cache_external_frame(2, pixmap)

    assert frame_manager.get_cached_external_frame_image(1) is None
    assert frame_manager.get_cached_external_frame(0) is not None
    assert frame_manager.get_cached_external_frame(2) is not None
    assert frame_manager._cache_bytes + frame_manager._image_cache_bytes <= 1024 * 1024


def test_frame_manager_promotion_evicts_image_under_shared_budget(tmp_path, qapp):
    del qapp
    path = tmp_path / "frame.png"
    source = QImage(16, 16, QImage.Format.Format_RGB32)
    source.fill(QColor(10, 20, 30))
    assert source.save(str(path))

    frame_manager = FrameManager()
    assert frame_manager.set_external_media_sources(
        [str(path)], size_mb=1, auto_flush=True, flush_threshold=0.8,
    )
    image = QImage(400, 400, QImage.Format.Format_RGB32)
    image.fill(QColor(50, 60, 70))
    generation = frame_manager.external_source_generation
    assert frame_manager.cache_external_frame_image(0, image, source_generation=generation)

    pixmap = frame_manager.promote_cached_external_frame_image(
        0, source_generation=generation,
    )

    assert pixmap is not None
    assert frame_manager.get_cached_external_frame_image(0) is None
    assert frame_manager.get_cached_external_frame(0) is not None
    assert frame_manager._cache_bytes + frame_manager._image_cache_bytes <= 1024 * 1024


def test_frame_manager_clears_external_frame_image_cache_with_source(
    tmp_path,
    qapp,
):
    del qapp
    image_path = tmp_path / "frame.png"
    image = QImage(16, 16, QImage.Format.Format_RGB32)
    image.fill(QColor(10, 20, 30))
    assert image.save(str(image_path))

    frame_manager = FrameManager()
    assert frame_manager.set_external_media_sources(
        [str(image_path)],
        size_mb=1,
        auto_flush=True,
        flush_threshold=0.5,
    )
    generation = frame_manager.external_source_generation

    cached_image = QImage(16, 16, QImage.Format.Format_RGB32)
    cached_image.fill(QColor(100, 120, 140))
    assert frame_manager.cache_external_frame_image(
        0,
        cached_image,
        source_generation=generation,
    )
    assert frame_manager.get_cached_external_frame_image(0) is not None

    replacement = QPixmap(16, 16)
    replacement.fill(QColor(20, 50, 70))
    assert frame_manager.cache_external_frame(
        0,
        replacement,
        source_generation=generation,
    )
    assert frame_manager.get_cached_external_frame_image(0) is None

    assert frame_manager.cache_external_frame_image(
        0,
        cached_image,
        source_generation=generation,
    )
    frame_manager.clear_external_source()

    assert frame_manager.get_cached_external_frame_image(0) is None
    assert frame_manager.get_cached_external_frame(0) is None
    assert frame_manager._cache_bytes == 0
    assert frame_manager._image_cache_bytes == 0
    assert not frame_manager._external_cache_lru
    assert frame_manager.set_external_media_sources(
        [str(image_path)], size_mb=1, auto_flush=True, flush_threshold=0.5,
    )
    assert not frame_manager.cache_external_frame_image(
        0, cached_image, source_generation=generation,
    )
    assert not frame_manager.cache_external_frame(
        0, replacement, source_generation=generation,
    )


def test_source_controller_loads_video_without_blocking_frame_manager(
    tmp_path,
    qapp,
    isolated_capture_settings_runtime,
):
    video_path = _create_test_video(tmp_path / "clip.avi", count=3)
    frame_manager = FrameManager()
    settings = CaptureSettings(settings_manager=isolated_capture_settings_runtime)
    controller = SourceController(frame_manager, settings)
    import_states: list[dict[str, object]] = []
    preview_loading: list[str] = []
    controller.media_import_state_changed.connect(
        lambda payload: import_states.append(dict(payload))
    )
    controller.preview_loading.connect(preview_loading.append)

    assert controller.open_media_sources([str(video_path)]) is True
    assert _wait_until(
        qapp,
        lambda: frame_manager.has_external_source()
        and frame_manager.get_frame_count() == 3,
    )
    assert frame_manager.has_video_external_source() is True
    first_frame = frame_manager.get_frame(0)
    assert first_frame is not None
    assert not first_frame.isNull()
    assert preview_loading
    assert [state["state"] for state in import_states][-1] == "ready"
    assert {"checking", "preparing_first_frame", "committing"} & {
        str(state["state"]) for state in import_states
    }

    controller.cleanup()


def test_video_decode_worker_emits_finished_when_interrupted(monkeypatch):
    monkeypatch.setattr(media_import, "_current_thread_interrupted", lambda: True)
    worker = media_import.VideoFrameDecodeWorker(
        job_id=7,
        source_path="missing.avi",
        global_frame_index=3,
        local_frame_index=3,
        backend="auto",
    )
    results = []
    worker.finished.connect(results.append)

    worker.run()

    assert len(results) == 1
    result = results[0]
    assert result.job_id == 7
    assert result.success is False
    assert "отменено" in result.error_message


def test_video_decode_worker_reuses_open_capture_session(tmp_path):
    video_path = _create_test_video(tmp_path / "clip.avi", count=3)
    worker = media_import.VideoFrameDecodeWorker()
    results = []
    worker.finished.connect(results.append)

    worker.decode(
        {
            "job_id": 1,
            "request_id": 101,
            "source_generation": 1,
            "purpose": "thumbnail",
            "source_path": str(video_path),
            "global_frame_index": 1,
            "local_frame_index": 1,
            "backend": "auto",
        }
    )
    worker.decode(
        {
            "job_id": 2,
            "request_id": 102,
            "source_generation": 1,
            "purpose": "thumbnail",
            "source_path": str(video_path),
            "global_frame_index": 2,
            "local_frame_index": 2,
            "backend": "auto",
        }
    )
    worker.close_session()

    assert len(results) == 2
    assert results[0].success is True
    assert results[0].session_reused is False
    assert results[0].open_ms >= 0.0
    assert results[1].success is True
    assert results[1].session_reused is True
    assert results[1].open_ms == 0.0


def test_video_decode_worker_uses_forward_grab_for_nearby_frame(tmp_path):
    video_path = _create_test_video(tmp_path / "clip.avi", count=4)
    worker = media_import.VideoFrameDecodeWorker()
    results = []
    worker.finished.connect(results.append)

    worker.decode(
        {
            "job_id": 1,
            "request_id": 201,
            "source_generation": 1,
            "purpose": "preview",
            "source_path": str(video_path),
            "global_frame_index": 0,
            "local_frame_index": 0,
            "backend": "auto",
        }
    )
    worker.decode(
        {
            "job_id": 2,
            "request_id": 202,
            "source_generation": 1,
            "purpose": "preview",
            "source_path": str(video_path),
            "global_frame_index": 2,
            "local_frame_index": 2,
            "backend": "auto",
        }
    )
    worker.close_session()

    assert len(results) == 2
    assert results[0].success is True
    assert results[1].success is True
    assert results[1].session_reused is True
    assert results[1].forward_grab_count == 1
    assert results[1].seek_ms == 0.0


def test_video_uncached_frames_fail_export_explicitly(
    tmp_path,
    qapp,
    isolated_capture_settings_runtime,
):
    video_path = _create_test_video(tmp_path / "clip.avi", count=3)
    frame_manager = FrameManager()
    settings = CaptureSettings(settings_manager=isolated_capture_settings_runtime)
    controller = SourceController(frame_manager, settings)
    export_controller = ExportController(frame_manager, settings)
    errors: list[str] = []
    export_controller.error_occurred.connect(errors.append)

    assert controller.open_media_sources([str(video_path)]) is True
    assert _wait_until(
        qapp,
        lambda: frame_manager.has_external_source()
        and frame_manager.get_frame_count() == 3,
    )
    assert frame_manager.get_frame_array(1) is None
    assert "Видео-кадр ещё не декодирован" in frame_manager.last_external_source_error

    assert export_controller.export_png(str(tmp_path / "export")) is False
    assert errors
    assert "Экспорт видео недоступен" in errors[-1]

    export_controller.cleanup()
    controller.cleanup()


def test_source_controller_updates_preview_after_timeline_video_seek(
    tmp_path,
    qapp,
    isolated_capture_settings_runtime,
):
    video_path = _create_test_video(tmp_path / "clip.avi", count=4)
    frame_manager = FrameManager()
    settings = CaptureSettings(settings_manager=isolated_capture_settings_runtime)
    controller = SourceController(frame_manager, settings)
    previews = []
    ready_frames: list[int] = []
    frame_states: list[dict[str, object]] = []
    controller.preview_updated.connect(previews.append)
    controller.external_frame_ready.connect(ready_frames.append)
    controller.external_frame_state_changed.connect(
        lambda payload: frame_states.append(dict(payload))
    )

    assert controller.open_media_sources([str(video_path)]) is True
    assert _wait_until(
        qapp,
        lambda: frame_manager.has_external_source()
        and frame_manager.get_frame_count() == 4,
    )

    assert frame_manager.set_current_frame(2) is True
    assert controller.request_external_frame(2) is True

    assert _wait_until(
        qapp,
        lambda: frame_manager.get_cached_external_frame(2) is not None
        and ready_frames
        and ready_frames[-1] == 2,
    )
    assert frame_manager.get_cached_external_frame_image(2) is not None
    assert previews
    assert previews[-1] is frame_manager.get_cached_external_frame(2)
    frame_two_states = [
        str(state["state"])
        for state in frame_states
        if int(state.get("frame_index", -1)) == 2
    ]
    assert "queued" in frame_two_states or "decoding" in frame_two_states
    assert frame_two_states[-1] == "ready"

    controller.cleanup()


def test_source_controller_thumbnail_request_does_not_replace_preview_from_cache(
    tmp_path,
    qapp,
    isolated_capture_settings_runtime,
):
    video_path = _create_test_video(tmp_path / "clip.avi", count=4)
    frame_manager = FrameManager()
    settings = CaptureSettings(settings_manager=isolated_capture_settings_runtime)
    controller = SourceController(frame_manager, settings)
    previews = []
    controller.preview_updated.connect(previews.append)

    assert controller.open_media_sources([str(video_path)]) is True
    assert _wait_until(
        qapp,
        lambda: frame_manager.has_external_source()
        and frame_manager.get_frame_count() == 4,
    )
    previews.clear()

    assert controller.request_external_thumbnail_frame(2) is True
    assert _wait_until(
        qapp,
        lambda: frame_manager.get_cached_external_frame_image(2) is not None,
    )
    assert frame_manager.get_cached_external_frame(2) is None
    assert previews == []

    assert controller.request_external_thumbnail_frame(2) is True
    assert previews == []

    assert controller.request_external_frame(2) is True
    assert previews
    assert previews[-1] is frame_manager.get_cached_external_frame(2)
    assert frame_manager.get_cached_external_frame_image(2) is not None

    controller.cleanup()


def test_source_controller_reuses_persistent_video_decode_worker(
    tmp_path,
    qapp,
    isolated_capture_settings_runtime,
):
    video_path = _create_test_video(tmp_path / "clip.avi", count=4)
    frame_manager = FrameManager()
    settings = CaptureSettings(settings_manager=isolated_capture_settings_runtime)
    controller = SourceController(frame_manager, settings)

    assert controller.open_media_sources([str(video_path)]) is True
    assert _wait_until(
        qapp,
        lambda: frame_manager.has_external_source()
        and frame_manager.get_frame_count() == 4,
    )

    assert controller.request_external_thumbnail_frame(1) is True
    assert _wait_until(
        qapp,
        lambda: frame_manager.get_cached_external_frame_image(1) is not None
        and controller.video_scheduler._video_prefetch_decode_active_job_id is None,
    )
    first_thread = controller.video_scheduler._video_prefetch_decode_thread
    assert first_thread is not None
    assert first_thread.isRunning()

    # A slow decode legitimately starts the prefetch cooldown. Thread reuse
    # must not depend on how quickly the generated AVI decoded on this host.
    assert _wait_until(
        qapp,
        lambda: not controller.video_scheduler._has_video_prefetch_backpressure(),
    )
    assert controller.request_external_thumbnail_frame(2) is True
    assert _wait_until(
        qapp,
        lambda: frame_manager.get_cached_external_frame_image(2) is not None
        and controller.video_scheduler._video_prefetch_decode_active_job_id is None,
    )

    assert controller.video_scheduler._video_prefetch_decode_thread is first_thread
    assert controller.video_scheduler._video_prefetch_decode_thread is not None
    assert controller.video_scheduler._video_prefetch_decode_thread.isRunning()

    controller.cleanup()


def test_source_controller_ignores_stale_preview_decode_result(
    tmp_path,
    isolated_capture_settings_runtime,
):
    video_path = _create_test_video(tmp_path / "clip.avi", count=4)
    frame_manager = FrameManager()
    settings = CaptureSettings(settings_manager=isolated_capture_settings_runtime)
    controller = SourceController(frame_manager, settings)
    previews = []
    controller.preview_updated.connect(previews.append)

    assert frame_manager.set_external_media_sources(
        [_video_source_spec(video_path, count=4)],
        settings.buffer_settings.size_mb,
        settings.buffer_settings.auto_flush,
        settings.buffer_settings.flush_threshold,
    )
    assert frame_manager.set_current_frame(1) is True
    generation = frame_manager.external_source_generation
    controller.video_scheduler._video_decode_active_job_id = 21
    controller.video_scheduler._video_decode_active_request = {
        "request_id": 10,
        "source_generation": generation,
        "purpose": "preview",
        "update_preview": True,
        "source_path": str(video_path),
        "global_frame_index": 1,
        "local_frame_index": 1,
    }
    controller.video_scheduler._video_decode_active_frame_index = 1
    controller.video_scheduler._video_decode_active_update_preview = True
    controller.video_scheduler._latest_preview_request_id = 11
    image = QImage(32, 32, QImage.Format.Format_RGB32)
    image.fill(QColor(120, 40, 30))

    controller.video_scheduler._on_video_frame_decode_finished(
        media_import.VideoFrameDecodeResult(
            job_id=21,
            request_id=10,
            source_generation=generation,
            purpose="preview",
            success=True,
            source_path=str(video_path),
            global_frame_index=1,
            local_frame_index=1,
            image=image,
        )
    )

    assert previews == []
    assert frame_manager.get_cached_external_frame(1) is None
    state = controller.get_external_frame_state(1)
    assert state["state"] == "stale"
    assert state["request_id"] == 10
    assert state["source_generation"] == generation

    controller.cleanup()


def test_source_controller_rejects_decode_result_from_old_source_generation(
    tmp_path,
    isolated_capture_settings_runtime,
):
    first_video = _create_test_video(tmp_path / "first.avi", count=3)
    second_video = _create_test_video(tmp_path / "second.avi", count=3)
    frame_manager = FrameManager()
    settings = CaptureSettings(settings_manager=isolated_capture_settings_runtime)
    controller = SourceController(frame_manager, settings)
    previews = []
    controller.preview_updated.connect(previews.append)

    assert frame_manager.set_external_media_sources(
        [_video_source_spec(first_video, count=3)],
        settings.buffer_settings.size_mb,
        settings.buffer_settings.auto_flush,
        settings.buffer_settings.flush_threshold,
    )
    old_generation = frame_manager.external_source_generation
    controller.video_scheduler._video_decode_active_job_id = 31
    controller.video_scheduler._video_decode_active_request = {
        "request_id": 20,
        "source_generation": old_generation,
        "purpose": "preview",
        "update_preview": True,
        "source_path": str(first_video),
        "global_frame_index": 1,
        "local_frame_index": 1,
    }
    controller.video_scheduler._video_decode_active_frame_index = 1
    controller.video_scheduler._video_decode_active_update_preview = True
    controller.video_scheduler._latest_preview_request_id = 20

    assert frame_manager.set_external_media_sources(
        [_video_source_spec(second_video, count=3)],
        settings.buffer_settings.size_mb,
        settings.buffer_settings.auto_flush,
        settings.buffer_settings.flush_threshold,
    )
    assert frame_manager.external_source_generation != old_generation
    image = QImage(32, 32, QImage.Format.Format_RGB32)
    image.fill(QColor(10, 140, 60))

    controller.video_scheduler._on_video_frame_decode_finished(
        media_import.VideoFrameDecodeResult(
            job_id=31,
            request_id=20,
            source_generation=old_generation,
            purpose="preview",
            success=True,
            source_path=str(first_video),
            global_frame_index=1,
            local_frame_index=1,
            image=image,
        )
    )

    assert previews == []
    assert frame_manager.get_cached_external_frame(1) is None
    assert controller.get_external_frame_state(1)["state"] == "unknown"

    controller.cleanup()


def test_source_controller_suppresses_thumbnail_requests_while_preview_pending(
    tmp_path,
    isolated_capture_settings_runtime,
):
    video_path = _create_test_video(tmp_path / "clip.avi", count=4)
    frame_manager = FrameManager()
    settings = CaptureSettings(settings_manager=isolated_capture_settings_runtime)
    controller = SourceController(frame_manager, settings)

    assert frame_manager.set_external_media_sources(
        [_video_source_spec(video_path, count=4)],
        settings.buffer_settings.size_mb,
        settings.buffer_settings.auto_flush,
        settings.buffer_settings.flush_threshold,
    )
    preview_request = frame_manager.video_frame_request_for_index(1)
    assert preview_request is not None
    controller.video_scheduler._queue_preview_request(
        controller.video_scheduler._prepare_video_request(
            dict(preview_request),
            update_preview=True,
            force_new_request_id=True,
        )
    )

    assert controller.request_external_thumbnail_frame(2) is False
    assert controller.get_external_frame_state(2)["state"] == "unknown"

    controller.cleanup()


def test_source_controller_suppresses_thumbnail_requests_during_prefetch_backpressure(
    tmp_path,
    isolated_capture_settings_runtime,
):
    video_path = _create_test_video(tmp_path / "clip.avi", count=4)
    frame_manager = FrameManager()
    settings = CaptureSettings(settings_manager=isolated_capture_settings_runtime)
    controller = SourceController(frame_manager, settings)

    assert frame_manager.set_external_media_sources(
        [_video_source_spec(video_path, count=4)],
        settings.buffer_settings.size_mb,
        settings.buffer_settings.auto_flush,
        settings.buffer_settings.flush_threshold,
    )
    controller.video_scheduler._set_video_prefetch_backpressure(
        "test_backpressure",
        decode_work_ms=video_scheduler_module._VIDEO_PREFETCH_SLOW_DECODE_MS + 5.0,
        total_ms=video_scheduler_module._VIDEO_PREFETCH_SLOW_DECODE_MS + 5.0,
        lane="prefetch",
        frame_index=1,
        job_id=77,
        request_id=88,
    )

    assert controller.video_scheduler._has_video_prefetch_backpressure() is True
    assert controller.request_external_thumbnail_frame(2) is False
    assert controller.get_external_frame_state(2)["state"] == "unknown"

    controller.cleanup()


def test_source_controller_preview_request_marks_active_thumbnail_decode_stale(
    isolated_capture_settings_runtime,
):
    frame_manager = FrameManager()
    settings = CaptureSettings(settings_manager=isolated_capture_settings_runtime)
    controller = SourceController(frame_manager, settings)

    controller.video_scheduler._video_prefetch_decode_active_job_id = 12
    controller.video_scheduler._video_prefetch_decode_active_frame_index = 2
    controller.video_scheduler._video_prefetch_decode_active_request = {
        "request_id": 5,
        "source_generation": 0,
        "purpose": "thumbnail",
        "global_frame_index": 2,
        "local_frame_index": 2,
    }

    controller.video_scheduler._interrupt_active_prefetch_for_preview(3)

    assert controller.video_scheduler._video_decode_interrupted_job_ids == {12}
    state = controller.get_external_frame_state(2)
    assert state["state"] == "stale"
    assert state["request_id"] == 5


def test_source_controller_preview_decode_starts_while_thumbnail_lane_is_active(
    tmp_path,
    qapp,
    isolated_capture_settings_runtime,
):
    video_path = _create_test_video(tmp_path / "clip.avi", count=4)
    frame_manager = FrameManager()
    settings = CaptureSettings(settings_manager=isolated_capture_settings_runtime)
    controller = SourceController(frame_manager, settings)

    assert controller.open_media_sources([str(video_path)]) is True
    assert _wait_until(
        qapp,
        lambda: frame_manager.has_external_source()
        and frame_manager.get_frame_count() == 4,
    )
    generation = frame_manager.external_source_generation
    controller.video_scheduler._video_prefetch_decode_active_job_id = 44
    controller.video_scheduler._video_prefetch_decode_active_frame_index = 1
    controller.video_scheduler._video_prefetch_decode_active_request = {
        "request_id": 8,
        "source_generation": generation,
        "purpose": "thumbnail",
        "update_preview": False,
        "source_path": str(video_path),
        "global_frame_index": 1,
        "local_frame_index": 1,
    }

    assert frame_manager.set_current_frame(3) is True
    assert controller.request_external_frame(3) is True

    assert controller.video_scheduler._video_decode_thread is not None
    assert _wait_until(
        qapp,
        lambda: frame_manager.get_cached_external_frame(3) is not None
        and controller.video_scheduler._video_decode_active_job_id is None,
    )
    assert 44 in controller.video_scheduler._video_decode_interrupted_job_ids
    state = controller.get_external_frame_state(1)
    assert state["state"] == "stale"
    assert state["request_id"] == 8

    controller.cleanup()


def test_source_controller_slow_prefetch_decode_enables_backpressure(
    tmp_path,
    isolated_capture_settings_runtime,
):
    video_path = _create_test_video(tmp_path / "clip.avi", count=4)
    frame_manager = FrameManager()
    settings = CaptureSettings(settings_manager=isolated_capture_settings_runtime)
    controller = SourceController(frame_manager, settings)

    assert frame_manager.set_external_media_sources(
        [_video_source_spec(video_path, count=4)],
        settings.buffer_settings.size_mb,
        settings.buffer_settings.auto_flush,
        settings.buffer_settings.flush_threshold,
    )
    generation = frame_manager.external_source_generation
    controller.video_scheduler._video_prefetch_decode_active_job_id = 45
    controller.video_scheduler._video_prefetch_decode_active_frame_index = 1
    controller.video_scheduler._video_prefetch_decode_active_request = {
        "request_id": 9,
        "source_generation": generation,
        "purpose": "thumbnail",
        "update_preview": False,
        "source_path": str(video_path),
        "global_frame_index": 1,
        "local_frame_index": 1,
    }
    image = QImage(32, 32, QImage.Format.Format_RGB32)
    image.fill(QColor(40, 120, 180))

    controller.video_scheduler._on_video_frame_decode_finished(
        media_import.VideoFrameDecodeResult(
            job_id=45,
            request_id=9,
            source_generation=generation,
            purpose="thumbnail",
            success=True,
            source_path=str(video_path),
            global_frame_index=1,
            local_frame_index=1,
            image=image,
            seek_ms=video_scheduler_module._VIDEO_PREFETCH_SLOW_DECODE_MS + 5.0,
            total_ms=video_scheduler_module._VIDEO_PREFETCH_SLOW_DECODE_MS + 5.0,
        )
    )

    assert controller.video_scheduler._has_video_prefetch_backpressure() is True
    assert controller.video_scheduler._video_prefetch_backpressure_reason == "slow_prefetch_decode"
    assert frame_manager.get_cached_external_frame_image(1) is not None
    assert frame_manager.get_cached_external_frame(1) is None
    assert controller.get_external_frame_state(1)["state"] == "ready"

    controller.cleanup()


def test_source_controller_promotes_interrupted_active_prefetch_to_preview(
    tmp_path,
    isolated_capture_settings_runtime,
):
    video_path = _create_test_video(tmp_path / "clip.avi", count=4)
    frame_manager = FrameManager()
    settings = CaptureSettings(settings_manager=isolated_capture_settings_runtime)
    controller = SourceController(frame_manager, settings)
    previews = []
    controller.preview_updated.connect(previews.append)

    assert frame_manager.set_external_media_sources(
        [_video_source_spec(video_path, count=4)],
        settings.buffer_settings.size_mb,
        settings.buffer_settings.auto_flush,
        settings.buffer_settings.flush_threshold,
    )
    generation = frame_manager.external_source_generation
    assert frame_manager.set_current_frame(1) is True
    controller.video_scheduler._video_prefetch_decode_active_job_id = 46
    controller.video_scheduler._video_prefetch_decode_active_frame_index = 1
    controller.video_scheduler._video_prefetch_decode_active_request = {
        "request_id": 10,
        "source_generation": generation,
        "purpose": "thumbnail",
        "update_preview": False,
        "source_path": str(video_path),
        "global_frame_index": 1,
        "local_frame_index": 1,
    }
    controller.video_scheduler._video_decode_interrupted_job_ids.add(46)

    assert controller.request_external_frame(1) is True
    assert 46 not in controller.video_scheduler._video_decode_interrupted_job_ids
    image = QImage(32, 32, QImage.Format.Format_RGB32)
    image.fill(QColor(160, 90, 40))

    controller.video_scheduler._on_video_frame_decode_finished(
        media_import.VideoFrameDecodeResult(
            job_id=46,
            request_id=10,
            source_generation=generation,
            purpose="thumbnail",
            success=True,
            source_path=str(video_path),
            global_frame_index=1,
            local_frame_index=1,
            image=image,
        )
    )

    assert previews
    assert frame_manager.get_cached_external_frame(1) is not None
    assert controller.get_external_frame_state(1)["state"] == "ready"

    controller.cleanup()


def test_capture_controller_reemits_frame_selected_when_current_external_frame_ready():
    emitted: list[int] = []

    class _SignalSpy:
        def emit(self, value):
            emitted.append(int(value))

    controller = SimpleNamespace(
        _cleanup_started=False,
        source_controller=SimpleNamespace(is_stream_active=False),
        model=SimpleNamespace(get_current_frame_number=lambda: 7),
        frame_selected=_SignalSpy(),
    )

    ScreenCaptureController._on_external_frame_ready(controller, 6)
    assert emitted == []

    ScreenCaptureController._on_external_frame_ready(controller, 7)
    assert emitted == [7]

    controller.source_controller.is_stream_active = True
    ScreenCaptureController._on_external_frame_ready(controller, 7)
    assert emitted == [7]


def test_capture_controller_video_selection_delete_replaces_source_after_cut(
    tmp_path,
    monkeypatch,
):
    source_path = tmp_path / "clip.mp4"
    source_path.write_bytes(b"fake video placeholder")
    output_path = tmp_path / "clip_cut.mp4"
    source_spec = _video_source_spec(source_path, count=5)
    clips = [
        {
            "clip_id": "media_clip_000000",
            "asset_id": "media_asset:video:clip",
            "source_kind": SOURCE_KIND_VIDEO_FILE,
            "source_path": str(source_path),
            "start_frame": 0,
            "end_frame": 4,
            "source_start_frame": 0,
        }
    ]
    delete_plan = build_timeline_delete_plan([(1, 2)], clips)

    class _ControllerHarness(ScreenCaptureController):
        def __init__(self):
            pass

        def tr(self, text):
            return text

        def _on_error(self, message):
            self.errors.append(message)

        def _start_video_cut_batch(self, context, items):
            self.scheduled_context = context
            self.scheduled_items = tuple(items)
            self._video_cut_context = context
            return True

    class _ViewSpy:
        def __init__(self):
            self.messages = []
            self.applied_snapshots = []

        def update_info_message(self, message):
            self.messages.append(message)

        def apply_timeline_selection_snapshot(self, snapshot):
            self.applied_snapshots.append(snapshot)

    class _SourceControllerSpy:
        def __init__(self):
            self.calls = []

        def replace_timeline_media_sources(self, specs, **kwargs):
            self.calls.append((list(specs), kwargs))
            return True

    monkeypatch.setattr(
        "screen_selector.capture.controller.get_runtime_file",
        lambda *parts: tmp_path.joinpath(*parts),
    )

    controller = _ControllerHarness()
    controller.model = SimpleNamespace(
        capture_settings=SimpleNamespace(
            source_settings=SimpleNamespace(
                source_paths=[source_spec],
                source_path="",
            )
        )
    )
    controller.playback_controller = SimpleNamespace(
        stop_playback=lambda: None,
    )
    controller.source_controller = _SourceControllerSpy()
    controller.view = _ViewSpy()
    controller.errors = []
    controller._video_cut_jobs = SimpleNamespace(is_running=False)
    controller._cleanup_started = False
    controller.model.frame_manager = SimpleNamespace(timeline_id="test", timeline_revision=1)
    controller.source_controller.is_media_update_pending = False
    controller._video_cut_context = None
    controller._video_cut_job_id = 0
    controller._selected_timeline_track_item = {"track_id": "x"}
    controller._update_action_cv_input_availability = lambda: None

    deleted = ScreenCaptureController._delete_selected_video_timeline_frames(
        controller,
        [(1, 2)],
        delete_plan=delete_plan,
        total_frames=2,
    )

    assert deleted == 2
    assert controller.errors == []
    assert len(controller.scheduled_items) == 1
    scheduled_item = controller.scheduled_items[0]
    assert scheduled_item.request.source_path == source_path
    assert scheduled_item.request.delete_ranges == (VideoCutRange(1, 2),)
    assert controller.source_controller.calls == []

    ScreenCaptureController._on_video_cut_finished(
        controller,
        controller.scheduled_context.job_id,
        VideoCutBatchResult(
            success=True,
            items=(
                VideoCutBatchItemResult(
                    source_key=scheduled_item.source_key,
                    source_label=scheduled_item.source_label,
                    result=SimpleNamespace(
                        output_path=output_path,
                        output_frame_count=3,
                        warnings=(),
                    ),
                ),
            ),
        ),
    )

    assert len(controller.source_controller.calls) == 1
    updated_specs, kwargs = controller.source_controller.calls[0]
    assert updated_specs[0].path == str(output_path)
    assert updated_specs[0].frame_count == 3
    assert kwargs["focus_frame_index"] == 1
    assert controller.view.applied_snapshots == []
    kwargs["on_committed"]()
    assert controller.view.applied_snapshots == [None]


def test_capture_controller_mixed_selection_delete_updates_video_and_images(
    tmp_path,
    monkeypatch,
):
    image_path = tmp_path / "cover.png"
    image_path.write_bytes(b"fake image placeholder")
    source_path = tmp_path / "clip.mp4"
    source_path.write_bytes(b"fake video placeholder")
    output_path = tmp_path / "clip_cut.mp4"
    folder_path = tmp_path / "frames"
    folder_path.mkdir()
    folder_frames = []
    for index in range(3):
        frame_path = folder_path / f"frame_{index:03d}.png"
        frame_path.write_bytes(b"fake frame placeholder")
        folder_frames.append(str(frame_path))

    image_spec = MediaSourceSpec(
        kind=SOURCE_KIND_IMAGE_FILE,
        path=str(image_path),
        frame_count=1,
        resolved_frame_paths=(str(image_path),),
    )
    source_spec = _video_source_spec(source_path, count=5)
    folder_spec = MediaSourceSpec(
        kind=SOURCE_KIND_IMAGE_FOLDER,
        path=str(folder_path),
        frame_count=3,
        resolved_frame_paths=tuple(folder_frames),
    )
    clips = [
        {
            "clip_id": "media_clip_000000",
            "asset_id": "media_asset:image:cover",
            "source_kind": SOURCE_KIND_IMAGE_FILE,
            "source_path": str(image_path),
            "start_frame": 0,
            "end_frame": 0,
            "source_start_frame": 0,
        },
        {
            "clip_id": "media_clip_000001",
            "asset_id": "media_asset:video:clip",
            "source_kind": SOURCE_KIND_VIDEO_FILE,
            "source_path": str(source_path),
            "start_frame": 1,
            "end_frame": 5,
            "source_start_frame": 0,
        },
        {
            "clip_id": "media_clip_000002",
            "asset_id": "media_asset:image_folder:frames",
            "source_kind": SOURCE_KIND_IMAGE_FOLDER,
            "source_path": str(folder_path),
            "start_frame": 6,
            "end_frame": 8,
            "source_start_frame": 0,
        },
    ]
    delete_plan = build_timeline_delete_plan([(0, 2), (7, 7)], clips)

    class _ControllerHarness(ScreenCaptureController):
        def __init__(self):
            pass

        def tr(self, text):
            return text

        def _on_error(self, message):
            self.errors.append(message)

        def _start_video_cut_batch(self, context, items):
            self.scheduled_context = context
            self.scheduled_items = tuple(items)
            self._video_cut_context = context
            return True

    class _ViewSpy:
        def __init__(self):
            self.messages = []
            self.applied_snapshots = []

        def update_info_message(self, message):
            self.messages.append(message)

        def apply_timeline_selection_snapshot(self, snapshot):
            self.applied_snapshots.append(snapshot)

    class _SourceControllerSpy:
        def __init__(self):
            self.calls = []

        def replace_timeline_media_sources(self, specs, **kwargs):
            self.calls.append((list(specs), kwargs))
            return True

    monkeypatch.setattr(
        "screen_selector.capture.controller.get_runtime_file",
        lambda *parts: tmp_path.joinpath(*parts),
    )

    controller = _ControllerHarness()
    controller.model = SimpleNamespace(
        capture_settings=SimpleNamespace(
            source_settings=SimpleNamespace(
                source_paths=[image_spec, source_spec, folder_spec],
                source_path="",
            )
        )
    )
    controller.playback_controller = SimpleNamespace(stop_playback=lambda: None)
    controller.source_controller = _SourceControllerSpy()
    controller.view = _ViewSpy()
    controller.errors = []
    controller._video_cut_jobs = SimpleNamespace(is_running=False)
    controller._cleanup_started = False
    controller.model.frame_manager = SimpleNamespace(timeline_id="test", timeline_revision=1)
    controller.source_controller.is_media_update_pending = False
    controller._video_cut_context = None
    controller._video_cut_job_id = 0
    controller._selected_timeline_track_item = {"track_id": "x"}
    controller._update_action_cv_input_availability = lambda: None

    deleted = ScreenCaptureController._delete_selected_video_timeline_frames(
        controller,
        [(0, 2), (7, 7)],
        delete_plan=delete_plan,
        total_frames=4,
    )

    assert deleted == 4
    assert controller.errors == []
    assert len(controller.scheduled_items) == 1
    scheduled_item = controller.scheduled_items[0]
    assert scheduled_item.request.delete_ranges == (VideoCutRange(0, 1),)

    ScreenCaptureController._on_video_cut_finished(
        controller,
        controller.scheduled_context.job_id,
        VideoCutBatchResult(
            success=True,
            items=(
                VideoCutBatchItemResult(
                    source_key=scheduled_item.source_key,
                    source_label=scheduled_item.source_label,
                    result=SimpleNamespace(
                        output_path=output_path,
                        output_frame_count=3,
                        warnings=(),
                    ),
                ),
            ),
        ),
    )

    assert len(controller.source_controller.calls) == 1
    updated_specs, kwargs = controller.source_controller.calls[0]
    assert [spec.kind for spec in updated_specs] == [
        SOURCE_KIND_VIDEO_FILE,
        SOURCE_KIND_IMAGE_FOLDER,
    ]
    assert updated_specs[0].path == str(output_path)
    assert updated_specs[0].frame_count == 3
    assert updated_specs[1].resolved_frame_paths == (
        folder_frames[0],
        folder_frames[2],
    )
    assert updated_specs[1].frame_count == 2
    assert kwargs["focus_frame_index"] == 0
    assert controller.view.applied_snapshots == []
    kwargs["on_committed"]()
    assert controller.view.applied_snapshots == [None]


def test_capture_controller_video_cut_progress_dialog_and_cancel(monkeypatch):
    class _ControllerHarness(ScreenCaptureController):
        def __init__(self):
            pass

        def tr(self, text):
            return text

    class _SignalSpy:
        def __init__(self):
            self.callback = None

        def connect(self, callback):
            self.callback = callback

        def disconnect(self):
            self.callback = None

    class _ProgressDialogSpy:
        def __init__(self, label, cancel_text, minimum, maximum, parent):
            self.label = label
            self.cancel_text = cancel_text
            self.minimum = minimum
            self._maximum = maximum
            self.parent = parent
            self.canceled = _SignalSpy()
            self.object_name = ""
            self.visible = False
            self.value = 0
            self.cancel_button = object()
            self.deleted = False

        def setWindowTitle(self, _title):
            pass

        def setObjectName(self, name):
            self.object_name = name

        def objectName(self):
            return self.object_name

        def setWindowModality(self, _modality):
            pass

        def setMinimumDuration(self, _duration):
            pass

        def setAutoClose(self, _enabled):
            pass

        def setAutoReset(self, _enabled):
            pass

        def setValue(self, value):
            self.value = value

        def maximum(self):
            return self._maximum

        def setMaximum(self, maximum):
            self._maximum = maximum

        def setLabelText(self, label):
            self.label = label

        def setCancelButton(self, button):
            self.cancel_button = button

        def show(self):
            self.visible = True

        def hide(self):
            self.visible = False

        def isVisible(self):
            return self.visible

        def raise_(self):
            pass

        def activateWindow(self):
            pass

        def deleteLater(self):
            self.deleted = True

    class _WorkerSpy:
        def __init__(self):
            self.cancelled = False

        def cancel(self):
            self.cancelled = True

    monkeypatch.setattr(
        "screen_selector.capture.controller.QProgressDialog",
        _ProgressDialogSpy,
    )

    messages = []
    controller = _ControllerHarness()
    controller.parent_widget = object()
    controller._video_cut_progress_dialog = None
    controller._video_cut_context = SimpleNamespace(
        job_id=3,
        total_output_frames=80,
        cancel_requested=False,
    )
    controller._video_cut_jobs = _WorkerSpy()
    controller.view = SimpleNamespace(update_info_message=messages.append)

    ScreenCaptureController._show_video_cut_progress_dialog(
        controller,
        controller._video_cut_context,
    )

    dialog = controller._video_cut_progress_dialog
    assert dialog is not None
    assert dialog.objectName() == "videoCutProgressDialog"
    assert dialog.isVisible() is True
    assert dialog.maximum() == 80

    assert ScreenCaptureController._request_video_cut_cancel(controller, 3) is True
    assert controller._video_cut_context.cancel_requested is True
    assert controller._video_cut_jobs.cancelled is True
    assert messages[-1] == "Отмена резки видео..."

    ScreenCaptureController._hide_video_cut_progress_dialog(controller)
    assert dialog.deleted is True


def test_source_controller_cleanup_stops_active_video_decode_thread(
    tmp_path,
    qapp,
    isolated_capture_settings_runtime,
):
    video_path = _create_test_video(tmp_path / "clip.avi", count=4)
    frame_manager = FrameManager()
    settings = CaptureSettings(settings_manager=isolated_capture_settings_runtime)
    controller = SourceController(frame_manager, settings)

    assert controller.open_media_sources([str(video_path)]) is True
    assert _wait_until(
        qapp,
        lambda: frame_manager.has_external_source()
        and frame_manager.get_frame_count() == 4,
    )

    assert frame_manager.set_current_frame(2) is True
    assert controller.request_external_frame(2) is True

    controller.cleanup()

    thread = controller.video_scheduler._video_decode_thread
    assert thread is None or not thread.isRunning()
    assert controller.request_external_frame(3) is False


def test_source_controller_removes_video_clip_without_reopening_deleted_video(
    tmp_path,
    qapp,
    isolated_capture_settings_runtime,
):
    video_path = _create_test_video(tmp_path / "clip.avi", count=2)
    frame_manager = FrameManager()
    settings = CaptureSettings(settings_manager=isolated_capture_settings_runtime)
    controller = SourceController(frame_manager, settings)

    assert controller.open_media_sources([str(video_path)]) is True
    assert _wait_until(
        qapp,
        lambda: frame_manager.has_external_source()
        and frame_manager.get_frame_count() == 2,
    )

    clip_id = frame_manager.get_timeline_media_clips()[0]["clip_id"]
    start = time.monotonic()
    assert controller.remove_media_clip_from_timeline(clip_id) is True
    elapsed = time.monotonic() - start

    assert elapsed < 0.5
    assert frame_manager.has_external_source() is False
    assert frame_manager.get_frame_count() == 0
    assert settings.source_settings.source_type == "screen"
    assert video_path.exists()

    controller.cleanup()


def test_source_controller_removes_video_clip_with_remaining_video_async(
    tmp_path,
    qapp,
    isolated_capture_settings_runtime,
):
    first_video = _create_test_video(tmp_path / "first.avi", count=2)
    second_video = _create_test_video(tmp_path / "second.avi", count=3)
    frame_manager = FrameManager()
    settings = CaptureSettings(settings_manager=isolated_capture_settings_runtime)
    controller = SourceController(frame_manager, settings)

    assert controller.open_media_sources([str(first_video), str(second_video)]) is True
    assert _wait_until(
        qapp,
        lambda: frame_manager.has_external_source()
        and frame_manager.get_frame_count() == 5,
    )

    first_clip_id = frame_manager.get_timeline_media_clips()[0]["clip_id"]
    start = time.monotonic()
    assert controller.remove_media_clip_from_timeline(first_clip_id) is True
    elapsed = time.monotonic() - start

    assert elapsed < 0.5
    assert _wait_until(
        qapp,
        lambda: frame_manager.has_external_source()
        and frame_manager.get_frame_count() == 3
        and media_source_paths(settings.source_settings.source_paths) == [str(second_video)],
    )
    assert first_video.exists()
    assert second_video.exists()

    controller.cleanup()


def test_source_controller_removes_timeline_clip_without_deleting_source_file(
    tmp_path,
    qapp,
    isolated_capture_settings_runtime,
):
    frames_dir = tmp_path / "frames"
    _create_test_frames(frames_dir, count=2)
    single_image = tmp_path / "single.png"
    image = QImage(32, 32, QImage.Format.Format_RGB32)
    image.fill(QColor(10, 20, 30))
    assert image.save(str(single_image))

    frame_manager = FrameManager()
    settings = CaptureSettings(settings_manager=isolated_capture_settings_runtime)
    controller = SourceController(frame_manager, settings)

    assert controller.open_media_sources([str(single_image), str(frames_dir)]) is True
    assert _wait_until(qapp, lambda: not controller.is_media_update_pending)
    assert frame_manager.get_frame_count() == 3
    clips = frame_manager.get_timeline_media_clips()
    original_clip_ids = [clip["clip_id"] for clip in clips]
    assert len(set(original_clip_ids)) == 2
    assert all(clip_id.startswith("clip_") for clip_id in original_clip_ids)
    assert [(clip["start_frame"], clip["end_frame"]) for clip in clips] == [
        (0, 0),
        (1, 2),
    ]

    assert controller.remove_media_clip_from_timeline(original_clip_ids[0]) is True
    assert _wait_until(qapp, lambda: not controller.is_media_update_pending)

    assert single_image.exists()
    assert frame_manager.has_external_source() is True
    assert frame_manager.get_frame_count() == 2
    assert media_source_paths(settings.source_settings.source_paths) == [
        str(frames_dir),
    ]
    remaining_clips = frame_manager.get_timeline_media_clips()
    assert len(remaining_clips) == 1
    assert remaining_clips[0]["clip_id"] == original_clip_ids[1]
    assert remaining_clips[0]["source_path"] == str(frames_dir)

    assert controller.remove_media_clip_from_timeline(original_clip_ids[1]) is True

    assert frame_manager.has_external_source() is False
    assert frame_manager.get_frame_count() == 0
    assert settings.source_settings.source_type == "screen"
    assert settings.source_settings.source_paths == []

    controller.cleanup()


def test_source_controller_reorders_timeline_clips_without_deleting_files(
    tmp_path,
    qapp,
    isolated_capture_settings_runtime,
):
    first_image = tmp_path / "first.png"
    second_image = tmp_path / "second.png"
    for index, image_path in enumerate((first_image, second_image)):
        image = QImage(32, 32, QImage.Format.Format_RGB32)
        image.fill(QColor(20 + index * 60, 40, 80))
        assert image.save(str(image_path))

    frame_manager = FrameManager()
    settings = CaptureSettings(settings_manager=isolated_capture_settings_runtime)
    controller = SourceController(frame_manager, settings)

    assert controller.open_media_sources([str(first_image), str(second_image)]) is True
    original_clips = frame_manager.get_timeline_media_clips()
    assert [clip["source_path"] for clip in original_clips] == [
        str(first_image),
        str(second_image),
    ]

    assert controller.move_media_clip_in_timeline(original_clips[0]["clip_id"], 2) is True

    assert first_image.exists()
    assert second_image.exists()
    assert media_source_paths(settings.source_settings.source_paths) == [
        str(second_image),
        str(first_image),
    ]
    reordered_clips = frame_manager.get_timeline_media_clips()
    assert [clip["source_path"] for clip in reordered_clips] == [
        str(second_image),
        str(first_image),
    ]
    assert [clip["clip_id"] for clip in reordered_clips] == [
        original_clips[1]["clip_id"],
        original_clips[0]["clip_id"],
    ]
    assert frame_manager.get_frame_count() == 2

    controller.cleanup()


def test_source_controller_reports_empty_media_folder(
    tmp_path,
    qapp,
    isolated_capture_settings_runtime,
):
    empty_dir = tmp_path / "empty"
    empty_dir.mkdir()

    frame_manager = FrameManager()
    settings = CaptureSettings(settings_manager=isolated_capture_settings_runtime)
    controller = SourceController(frame_manager, settings)
    errors: list[str] = []
    controller.error_occurred.connect(errors.append)

    assert controller.open_media_sources([str(empty_dir)]) is True
    assert _wait_until(qapp, lambda: not controller.is_media_update_pending)
    assert frame_manager.has_external_source() is False
    assert settings.source_settings.source_type == "screen"
    assert errors
    assert "Папка пуста" in errors[-1]

    controller.cleanup()


def test_capture_source_panel_scope_gui(qapp, monkeypatch):
    from screph_capture import win32_targets
    from screen_selector.capture.domain.capture_settings import CaptureScopeSettings
    from screen_selector.capture.ui import scope_picker as scope_module

    monkeypatch.setattr(win32_targets, "enumerate_top_level_windows", lambda **_kwargs: [])
    monkeypatch.setattr(scope_module, "enumerate_monitors", lambda: [])

    panel = CaptureSourcePanel()
    try:
        scope = panel.scope_picker
        panel.set_source_type("screen")
        assert not scope.isHidden()

        panel.set_source_type("camera")
        assert scope.isHidden()

        panel.set_source_type("screen")
        assert not scope.isHidden()

        modes = []
        panel.capture_scope_changed.connect(modes.append)

        index = -1
        for i in range(scope.scope_combo.count()):
            if scope.scope_combo.itemData(i) == "selected_window":
                index = i
                break
        assert index != -1
        scope.scope_combo.setCurrentIndex(index)
        assert "selected_window" in modes
        assert not scope.target_combo.isHidden()
        assert not scope.cursor_checkbox.isHidden()

        settings = CaptureScopeSettings(
            mode="selected_monitor",
            monitor_device_name="\\\\.\\DISPLAY1",
            window_capture_cursor=False,
        )
        panel.set_capture_scope_settings(settings)

        assert scope.current_mode() == "selected_monitor"
        assert not scope.target_combo.isHidden()
        assert scope.cursor_checkbox.isHidden()

        read_settings = panel.get_capture_scope_settings()
        assert read_settings.mode == "selected_monitor"
        assert read_settings.monitor_device_name == "\\\\.\\DISPLAY1"
        assert read_settings.window_capture_cursor is False

        panel.set_compact_mode(True)
        assert panel._compact_mode is True
        panel.set_compact_mode(False)
        assert panel._compact_mode is False
    finally:
        panel.close()
        panel.deleteLater()


@pytest.mark.parametrize("outcome", [
    "success", "worker_failure", "stale", "commit_failure", "commit_exception",
    "stale_during_commit",
])
def test_timeline_edit_bound_data_waits_for_successful_import(
    tmp_path, qapp, isolated_capture_settings_runtime, monkeypatch, outcome,
):
    from screen_selector.capture.application.media_import import MediaImportResult

    frames = FrameManager()
    settings = CaptureSettings(settings_manager=isolated_capture_settings_runtime)
    controller = SourceController(frames, settings)
    output = tmp_path / "edited.mp4"
    output.write_bytes(b"prepared by mocked video cutter")
    specs = [_video_source_spec(output, count=3)]
    events = []
    states = []
    controller.media_import_state_changed.connect(states.append)

    def edit_during_commit(payload):
        if outcome == "stale_during_commit" and payload["state"] == "committing":
            frames.restore_timeline_identity(frames.timeline_id, frames.timeline_revision + 1)

    controller.media_import_state_changed.connect(edit_during_commit)

    def load(*_args):
        events.append("load")
        if outcome == "commit_exception":
            raise OSError("fixture storage failure")
        return outcome != "commit_failure"

    monkeypatch.setattr(controller._media_import_jobs, "start", lambda *args, **kwargs: 42)
    monkeypatch.setattr(frames, "set_external_media_sources", load)
    try:
        assert controller.replace_timeline_media_sources(
            specs, success_message="ready",
            expected_timeline_id=frames.timeline_id,
            expected_timeline_revision=frames.timeline_revision,
            on_committed=lambda: events.append("bound_data"),
        )
        assert not events
        if outcome == "stale":
            frames.restore_timeline_identity(frames.timeline_id, frames.timeline_revision + 1)
        controller._on_media_import_finished(MediaImportResult(
            42, "replace", outcome != "worker_failure", specs, "ready",
            error_message="fixture import failure" if outcome == "worker_failure" else "",
        ))
        assert events == (
            ["load", "bound_data"] if outcome == "success" else
            ["load"] if outcome in {"commit_failure", "commit_exception"} else []
        )
        assert states[-1]["state"] == ("ready" if outcome == "success" else "failed")
        assert not controller.is_media_update_pending
        assert controller._media_import_lifecycle.pending is None
    finally:
        controller.cleanup()
