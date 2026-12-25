import json
import os
import shutil
import sys
from pathlib import Path
from uuid import uuid4

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))

import pytest
from PySide6.QtCore import QCoreApplication, QObject, Signal
from PySide6.QtWidgets import QApplication, QHBoxLayout, QWidget

from settings_core.issues import get_settings_issue_reporter
from translation_manager import cleanup_translation_manager, get_translation_manager
from screen_selector.capture.domain import capture_settings as capture_settings_module
from screen_selector.capture.application.recording_controller import RecordingController
from screen_selector.capture.application.capture_mode_controller import CaptureModeController
from screen_selector.capture.domain.capture_settings import CaptureSettings
from screen_selector.capture.modes.simple.simple_capture_processor import (
    CaptureSettings as SimpleCaptureSettings,
)
from screen_selector.capture.settings.settings_window import AdvancedSettingsWindow
from screen_selector.capture.settings.capture_settings_editor import (
    CaptureSettingsEditorWidget,
)
from screen_selector.capture.ui.capture_statistics_panel import CaptureStatisticsPanel
from screen_selector.capture.ui.capture_source_panel import CaptureSourcePanel
from screen_selector.capture.ui.capture_timeline_record_bar import (
    CaptureTimelineRecordBar,
)
from screen_selector.capture.ui.mode_catalog import combo_current_recording_strategy
from screen_selector.capture.ui.ui_components_manager import UIComponentsManager
from gui.cv_settings_tab import _load_cv_subtab_class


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


@pytest.fixture
def isolated_runtime(monkeypatch):
    temp_root = (
        Path.cwd() / ".build" / f"pytest_capture_settings_{uuid4().hex}"
    ).resolve()
    temp_root.mkdir(parents=True, exist_ok=True)

    def fake_get_runtime_file(*parts):
        return temp_root / parts[-1]

    fake_manager = _FakeSettingsManager()
    monkeypatch.setattr(capture_settings_module, "get_runtime_file", fake_get_runtime_file)
    _clear_settings_issue_state()
    try:
        yield temp_root, fake_manager
    finally:
        _clear_settings_issue_state()
        shutil.rmtree(temp_root, ignore_errors=True)


@pytest.fixture
def qt_app():
    return QApplication.instance() or QApplication([])


class DummyFrameManager(QObject):
    storage_failed = Signal(str)
    storage_settled = Signal()

    def __init__(self):
        super().__init__()
        self.calls = []

    def configure_storage(self, *args, **kwargs):
        self.calls.append((args, kwargs))

    def clear_external_source(self):
        return None

    def clear_frames(self):
        return None


class DummyStatisticsManager:
    def set_target_fps(self, _fps):
        return None

    def start_recording_session(self):
        return None

    def pause_recording(self):
        return None

    def resume_recording(self):
        return None

    def stop_recording(self):
        return None

    def add_frame(self, _frame):
        return None


class _DummyTranslationManager:
    def translate(self, text: str) -> str:
        return text

    def register_widget(self, widget) -> None:
        del widget


def _clear_settings_issue_state():
    get_settings_issue_reporter().clear()
    try:
        from settings_modules.settings_fallback_notifier import (
            clear_settings_fallback_notices_for_tests,
        )

        clear_settings_fallback_notices_for_tests()
    except Exception:
        pass


def test_image_series_defaults_to_png_without_compression(isolated_runtime):
    _temp_root, fake_manager = isolated_runtime
    settings = CaptureSettings(settings_manager=fake_manager)

    assert settings.image_series_settings.format == "png"
    assert settings.image_series_settings.png_compression_level == 0
    assert settings.image_series_settings.jpg_quality == 95
    assert settings.image_series_settings.channel == "none"


def test_simple_capture_settings_use_compression_level_only():
    settings = SimpleCaptureSettings()

    assert settings.format == "PNG"
    assert settings.compression_level == 0
    assert not hasattr(settings, "compression_enabled")


def test_image_series_legacy_settings_are_reset_with_issue(isolated_runtime):
    temp_root, fake_manager = isolated_runtime
    legacy_file = temp_root / "advanced_settings.json"
    legacy_file.write_text(
        json.dumps(
            {
                "image_series": {
                    "format": "jpeg",
                    "quality": 73,
                    "compression_enabled": False,
                    "grayscale": False,
                    "channel": "Красный (R)",
                    "max_frames": 321,
                    "auto_cleanup": False,
                    "filename_template": "legacy_{timestamp}_{index:04d}",
                }
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )

    settings = CaptureSettings(settings_manager=fake_manager)
    issues = [
        issue
        for issue in get_settings_issue_reporter().issues()
        if issue.key == "capture.settings.legacy_advanced_file"
    ]

    assert issues
    assert issues[0].reason == "legacy_reset"
    assert str(legacy_file) in issues[0].details
    assert not legacy_file.exists()
    assert settings.image_series_settings.format == "png"
    assert settings.image_series_settings.jpg_quality == 95
    assert settings.image_series_settings.png_compression_level == 0
    assert settings.image_series_settings.channel == "none"
    assert settings.image_series_settings.max_frames == 1000
    assert settings.image_series_settings.auto_cleanup is True


def test_advanced_settings_window_updates_capture_settings(isolated_runtime, qt_app):
    _temp_root, fake_manager = isolated_runtime
    settings = CaptureSettings(settings_manager=fake_manager)
    window = AdvancedSettingsWindow(capture_settings=settings)

    jpeg_index = window.image_series_settings.format_combo.findData("jpeg")
    window.image_series_settings.format_combo.setCurrentIndex(jpeg_index)
    window.image_series_settings.jpeg_quality_slider.setValue(77)
    window.image_series_settings.max_frames_spin.setValue(4321)
    window.image_series_settings.auto_cleanup_checkbox.setChecked(False)
    window.image_series_settings.filename_template_edit.setText(
        "series_{timestamp}_{index:05d}"
    )

    window._apply_settings(notify=False)

    assert settings.image_series_settings.format == "jpeg"
    assert settings.image_series_settings.jpg_quality == 77
    assert settings.image_series_settings.max_frames == 4321
    assert settings.image_series_settings.auto_cleanup is False
    assert (
        settings.image_series_settings.filename_template
        == "series_{timestamp}_{index:05d}"
    )

    reopened = AdvancedSettingsWindow(capture_settings=settings)
    assert reopened.image_series_settings.format_combo.currentData() == "jpeg"
    assert reopened.image_series_settings.jpeg_quality_slider.value() == 77
    assert reopened.image_series_settings.max_frames_spin.value() == 4321


def test_advanced_settings_window_updates_action_sequence_settings(
    isolated_runtime, qt_app
):
    _temp_root, fake_manager = isolated_runtime
    settings = CaptureSettings(settings_manager=fake_manager)
    settings.update_action_sequence_settings(folder_path="D:/recordings", folder_machine="game-pc")
    window = AdvancedSettingsWindow(capture_settings=settings)

    window.strategy_settings.set_strategy("action_sequence")
    window.action_sequence_settings.key_up_checkbox.setChecked(True)
    window.action_sequence_settings.after_delay_spin.setValue(0)
    window.action_sequence_settings.min_gap_spin.setValue(0)
    window.action_sequence_settings.ring_buffer_interval_spin.setValue(75)
    window.action_sequence_settings.ring_buffer_max_age_spin.setValue(250)
    window.action_sequence_settings.mouse_move_frames_checkbox.setChecked(True)
    window.action_sequence_settings.overlay_checkbox.setChecked(False)
    window.action_sequence_settings.overlay_notice_spin.setValue(40)
    window.action_sequence_settings.filename_template_edit.setText(
        "action_{action_id}_{phase}_{frame_index:04d}"
    )
    provider_index = window.user_action_settings.provider_combo.findData("ll_hooks")
    window.user_action_settings.provider_combo.setCurrentIndex(provider_index)
    window.user_action_settings.poll_interval_spin.setValue(35)
    window.user_action_settings.mouse_moves_checkbox.setChecked(False)
    window.capture_scope_settings.scope_combo.setCurrentIndex(
        window.capture_scope_settings.scope_combo.findData("follow_active_window")
    )
    window.automation_context_settings.raw_events_checkbox.setChecked(False)
    window.automation_context_settings.agent_export_mode_combo.setCurrentIndex(
        window.automation_context_settings.agent_export_mode_combo.findData("disabled")
    )
    window.privacy_settings.redaction_checkbox.setChecked(True)
    window.action_timeline_settings.show_derived_before_checkbox.setChecked(False)
    window.input_diagnostics_settings.show_stream_warnings_checkbox.setChecked(False)
    window.input_diagnostics_settings.provider_fallback_combo.setCurrentIndex(
        window.input_diagnostics_settings.provider_fallback_combo.findData("disabled")
    )

    window._apply_settings(notify=False)

    assert settings.recording_strategy == "action_sequence"
    assert settings.action_sequence_settings.capture_on_key_up is True
    assert settings.action_sequence_settings.capture_after_delay_ms == 0
    assert settings.action_sequence_settings.min_ms_between_action_frames == 0
    assert settings.action_sequence_settings.ring_buffer_interval_ms == 75
    assert settings.action_sequence_settings.ring_buffer_max_age_ms == 250
    assert settings.action_sequence_settings.include_mouse_move_frames is True
    assert settings.action_sequence_settings.show_overlay is False
    assert settings.action_sequence_settings.overlay_notice_seconds == 40
    assert settings.action_sequence_settings.folder_path == "D:/recordings"
    assert settings.action_sequence_settings.folder_machine == "game-pc"
    assert (
        settings.action_sequence_settings.frame_filename_template
        == "action_{action_id}_{phase}_{frame_index:04d}"
    )
    assert settings.user_action_logging_settings.provider == "ll_hooks"
    assert settings.user_action_logging_settings.poll_interval_ms == 35
    assert (
        settings.user_action_logging_settings.mouse_moves_in_full_document is False
    )
    assert settings.capture_scope_settings.mode == "follow_active_window"
    assert settings.automation_context_settings.write_raw_events is False
    assert settings.automation_context_settings.agent_export_mode == "disabled"
    assert settings.privacy_settings.redaction_enabled is True
    assert settings.action_timeline_settings.show_derived_before is False
    assert settings.input_diagnostics_settings.show_stream_warnings is False
    assert settings.input_diagnostics_settings.provider_fallback == "disabled"

    reopened = AdvancedSettingsWindow(capture_settings=settings)
    tab_titles = [
        reopened.tab_widget.tabText(index)
        for index in range(reopened.tab_widget.count())
    ]
    assert "Захват" in tab_titles
    assert "Запись по действиям" not in tab_titles
    assert "Приватность" not in tab_titles
    assert reopened.strategy_settings.get_strategy() == "action_sequence"
    assert reopened.action_sequence_settings.key_up_checkbox.isChecked() is True
    assert reopened.action_sequence_settings.after_delay_spin.value() == 0
    assert reopened.action_sequence_settings.ring_buffer_interval_spin.value() == 75
    assert reopened.user_action_settings.provider_combo.currentData() == "ll_hooks"
    assert reopened.capture_scope_settings.scope_combo.currentData() == (
        "follow_active_window"
    )
    assert reopened.automation_context_settings.raw_events_checkbox.isChecked() is False
    assert reopened.privacy_settings.redaction_checkbox.isChecked() is True


def test_capture_settings_tab_strategy_visible_only_for_screen_source(
    isolated_runtime,
    qt_app,
):
    _temp_root, fake_manager = isolated_runtime
    capture_tab_class = _load_cv_subtab_class(
        "capture_settings_tab.py",
        "CaptureSettingsTab",
    )
    assert capture_tab_class is not None
    cleanup_translation_manager()
    get_translation_manager(fake_manager)
    settings = CaptureSettings(settings_manager=fake_manager)
    settings.set_recording_strategy("action_sequence")
    tab = capture_tab_class(settings_manager=fake_manager)
    tab.capture_settings = settings
    tab.load_settings()

    assert tab.recording_strategy_combo.isVisibleTo(tab) is True
    assert tab.recording_strategy_label is not None
    assert tab.recording_strategy_label.isVisibleTo(tab) is True
    assert tab.capture_scope_combo.isVisibleTo(tab) is True
    assert tab.capture_scope_label is not None
    assert tab.capture_scope_label.isVisibleTo(tab) is True
    scope_index = tab.capture_scope_combo.findData("active_monitor")
    tab.capture_scope_combo.setCurrentIndex(scope_index)
    assert settings.capture_scope_settings.mode == "active_monitor"

    camera_index = tab.source_type_combo.findData("camera")
    tab.source_type_combo.setCurrentIndex(camera_index)

    assert tab.recording_strategy_combo.isVisibleTo(tab) is False
    assert tab.recording_strategy_label.isVisibleTo(tab) is False
    assert tab.capture_scope_combo.isVisibleTo(tab) is False
    assert tab.capture_scope_label.isVisibleTo(tab) is False
    assert settings.source_settings.source_type == "camera"
    assert settings.recording_strategy == "timed"

    screen_index = tab.source_type_combo.findData("screen")
    tab.source_type_combo.setCurrentIndex(screen_index)

    assert tab.recording_strategy_combo.isVisibleTo(tab) is True
    assert tab.recording_strategy_label.isVisibleTo(tab) is True
    assert tab.capture_scope_combo.isVisibleTo(tab) is True
    assert tab.capture_scope_label.isVisibleTo(tab) is True
    assert settings.source_settings.source_type == "screen"


def test_capture_settings_entry_points_share_editor_and_runtime_settings(
    isolated_runtime,
    qt_app,
):
    _temp_root, fake_manager = isolated_runtime
    capture_tab_class = _load_cv_subtab_class(
        "capture_settings_tab.py",
        "CaptureSettingsTab",
    )
    assert capture_tab_class is not None
    cleanup_translation_manager()
    get_translation_manager(fake_manager)
    settings = CaptureSettings(settings_manager=fake_manager)

    advanced_window = AdvancedSettingsWindow(capture_settings=settings)
    tab = capture_tab_class(settings_manager=fake_manager)
    tab.capture_settings = settings
    tab.load_settings()

    assert isinstance(advanced_window.editor, CaptureSettingsEditorWidget)
    assert isinstance(tab.editor, CaptureSettingsEditorWidget)
    assert advanced_window.editor.capture_settings is settings
    assert tab.editor.capture_settings is settings
    assert advanced_window.image_series_settings is (
        advanced_window.editor.image_series_settings
    )
    assert tab.image_series_settings is tab.editor.image_series_settings

    tab.action_sequence_settings.ring_buffer_interval_spin.setValue(125)
    assert settings.action_sequence_settings.ring_buffer_interval_ms == 125


def test_capture_settings_editor_headers_and_tooltips_are_initialized(
    isolated_runtime,
    qt_app,
):
    _temp_root, fake_manager = isolated_runtime
    settings = CaptureSettings(settings_manager=fake_manager)
    window = AdvancedSettingsWindow(capture_settings=settings)
    editor = window.editor
    assert not hasattr(editor, "mode_combo")
    assert "все кадры сохраняются на диск" in editor.storage_info_label.text()

    first_heading, _title = editor._section_title_labels[0]
    assert first_heading.text() == "Источник"
    assert first_heading.minimumHeight() >= 22
    assert editor.settings_tabs.tabText(
        editor.settings_tabs.indexOf(editor.scroll_area)
    ) == "Захват"
    assert editor.settings_tabs.tabText(
        editor.settings_tabs.indexOf(editor.action_cv_llm_scroll_area)
    ) == "VLM-разметка"
    assert editor.select_action_cv_llm_settings_tab() is True
    assert editor.settings_tabs.currentWidget() is editor.action_cv_llm_scroll_area
    assert window.select_action_cv_llm_settings_tab() is True

    source_label = editor._form_labels_by_widget[editor.source_type_combo]
    assert source_label.text() == "Тип источника"
    assert source_label.toolTip() == editor.source_type_combo.toolTip()
    assert source_label.minimumHeight() >= 22

    controls_with_help = [
        editor.source_type_combo,
        editor.recording_strategy_combo,
        editor.capture_scope_combo,
        editor.camera_index_spin,
        editor.backend_combo,
        editor.source_path_edit,
        editor.stream_url_edit,
        editor.auto_start_stream_chk,
        editor.fps_spin,
        editor.auto_save_chk,
        editor.playback_speed_spin,
        editor.loop_playback_chk,
        editor.timeline_legacy_chk,
        editor.image_series_settings.format_combo,
        editor.image_series_settings.png_compression_spin,
        editor.image_series_settings.jpeg_quality_slider,
        editor.image_series_settings.strip_alpha_checkbox,
        editor.image_series_settings.grayscale_checkbox,
        editor.image_series_settings.channel_combo,
        editor.image_series_settings.max_frames_spin,
        editor.image_series_settings.auto_cleanup_checkbox,
        editor.image_series_settings.filename_template_edit,
        editor.action_sequence_settings.enabled_checkbox,
        editor.action_sequence_settings.before_strategy_combo,
        editor.action_sequence_settings.after_delay_spin,
        editor.action_sequence_settings.ring_buffer_interval_spin,
        editor.action_sequence_settings.filename_template_edit,
        editor.automation_context_settings.agent_export_mode_combo,
        editor.user_action_settings.provider_combo,
        editor.privacy_settings.redaction_checkbox,
        editor.action_timeline_settings.show_track_checkbox,
        editor.input_diagnostics_settings.provider_fallback_combo,
    ]

    assert all(control.toolTip().strip() for control in controls_with_help)
    assert "Фильтрация выключена по умолчанию" in (
        editor.privacy_settings.redaction_checkbox.toolTip()
    )


def test_capture_timeline_record_bar_shows_action_frame_context(qt_app):
    bar = CaptureTimelineRecordBar()

    bar.update_timeline(1, 3)
    bar.set_timeline_frame_context("act_000001 · action")

    assert "Кадр: 2" in bar.current_frame_label.text()
    assert "act_000001 · action" in bar.current_frame_label.text()

    bar.update_timeline_position(2)
    assert "Кадр: 3" in bar.current_frame_label.text()
    assert "act_000001 · action" in bar.current_frame_label.text()

    bar.set_timeline_frame_context("")
    assert bar.current_frame_label.text() == "Кадр: 3"
    bar.deleteLater()


def test_capture_source_panel_interactive_tooltips_are_initialized(qt_app):
    panel = CaptureSourcePanel()

    controls_with_help = [
        panel.auto_start_stream_chk,
        panel.action_cv_run_btn,
        panel.backend_combo,
        panel.browse_btn,
        panel.camera_index_spin,
        panel.recording_strategy_combo,
        panel.source_selection_label,
        panel.start_stream_btn,
        panel.stop_stream_btn,
        panel.stream_url_edit,
    ]

    assert all(control.toolTip().strip() for control in controls_with_help)
    assert "кнопкой «Старт»" in panel.auto_start_stream_chk.toolTip()
    assert "VLM" in panel.action_cv_run_btn.toolTip()
    panel.deleteLater()


def test_capture_source_panel_shows_screen_source_left_of_strategy(qt_app):
    panel = CaptureSourcePanel()

    group_layout = panel.group.layout()
    assert (
        group_layout.indexOf(panel.row_layout)
        < group_layout.indexOf(panel.source_options)
    )
    assert (
        panel.row_layout.indexOf(panel.source_type_label)
        < panel.row_layout.indexOf(panel.source_type_combo)
    )
    assert (
        panel.options_layout.indexOf(panel.recording_strategy_label)
        < panel.options_layout.indexOf(panel.recording_strategy_combo)
    )
    assert (
        panel.options_layout.indexOf(panel.action_cv_delegate_chk)
        < panel.options_layout.indexOf(panel.action_cv_run_btn)
        < panel.options_layout.indexOf(panel.action_cv_busy_spinner)
    )
    assert panel.recording_strategy_combo.isHidden() is False
    assert panel.recording_strategy_label.isHidden() is False
    assert panel.action_cv_run_btn.isHidden() is False
    assert panel.action_cv_busy_spinner.isHidden() is True

    camera_index = panel.source_type_combo.findData("camera")
    panel.source_type_combo.setCurrentIndex(camera_index)

    assert panel.recording_strategy_combo.isHidden() is True
    assert panel.recording_strategy_label.isHidden() is True
    assert panel.action_cv_run_btn.isHidden() is True
    assert panel.action_cv_busy_spinner.isHidden() is True

    screen_index = panel.source_type_combo.findData("screen")
    panel.source_type_combo.setCurrentIndex(screen_index)

    assert panel.recording_strategy_combo.isHidden() is False
    assert panel.recording_strategy_label.isHidden() is False
    assert panel.action_cv_run_btn.isHidden() is False
    assert panel.action_cv_busy_spinner.isHidden() is True
    panel.deleteLater()


def test_capture_ui_strategy_duplicate_syncs_and_hides_for_non_screen(qt_app):
    host = QWidget()
    layout = QHBoxLayout(host)
    manager = UIComponentsManager(host, _DummyTranslationManager())
    manager.setup_ui(layout)
    emitted: list[str] = []
    manager.recording_strategy_changed.connect(emitted.append)

    strategy_index = manager.source_panel.recording_strategy_combo.findData(
        "action_sequence"
    )
    manager.source_panel.recording_strategy_combo.setCurrentIndex(strategy_index)

    assert emitted[-1] == "action_sequence"
    assert manager._recording_strategy == "action_sequence"
    assert combo_current_recording_strategy(manager.recording_strategy_combo) == (
        "action_sequence"
    )

    manager.set_source_type("camera")

    assert emitted[-1] == "timed"
    assert manager._recording_strategy == "timed"
    assert manager.source_panel.recording_strategy_combo.isHidden() is True
    assert manager.recording_strategy_combo.isHidden() is True
    assert manager.recording_strategy_label_widget.isHidden() is True
    assert manager.fps_spinbox.isEnabled() is True
    manager.cleanup()
    host.deleteLater()


def test_capture_ui_manual_action_cv_run_button_relay_and_enablement(qt_app):
    host = QWidget()
    layout = QHBoxLayout(host)
    manager = UIComponentsManager(host, _DummyTranslationManager())
    manager.setup_ui(layout)
    emitted: list[bool] = []
    cancels: list[bool] = []
    manager.action_cv_manual_run_requested.connect(lambda: emitted.append(True))
    manager.action_cv_cancel_requested.connect(lambda: cancels.append(True))

    manager.set_recording_strategy("action_sequence")
    manager.update_timeline(0, 2)
    manager.set_action_cv_input_available(True)

    assert manager.source_panel.action_cv_run_btn.isEnabled() is True
    assert manager.source_panel.action_cv_run_btn.text() == "Разметить VLM"
    assert manager.source_panel.action_cv_busy_spinner.isHidden() is True

    manager.source_panel.action_cv_run_btn.click()

    assert emitted == [True]

    manager.set_action_cv_consumer_running(True)

    assert manager.source_panel.action_cv_run_btn.isEnabled() is True
    assert manager.source_panel.action_cv_run_btn.text() == "Отмена"
    assert manager.source_panel.action_cv_busy_spinner.isHidden() is False

    manager.source_panel.action_cv_run_btn.click()

    assert cancels == [True]

    manager.set_recording_state("recording")

    assert manager.source_panel.action_cv_run_btn.isEnabled() is True

    manager.set_action_cv_consumer_running(False)

    assert manager.source_panel.action_cv_run_btn.isEnabled() is False
    assert manager.source_panel.action_cv_busy_spinner.isHidden() is True
    manager.cleanup()
    host.deleteLater()


def test_capture_legacy_timeline_slider_tooltip_is_initialized(qt_app):
    bar = CaptureTimelineRecordBar()

    assert "кадру записи" in bar.timeline_slider.toolTip()
    bar.deleteLater()


def test_capture_statistics_panel_shows_action_sequence_counts(qt_app):
    panel = CaptureStatisticsPanel()

    panel.update_statistics({"action_count": 2, "action_frame_count": 3})

    assert panel.action_stats_label.text() == "Действий: 2 · action-кадров: 3"
    panel.deleteLater()


def test_capture_statistics_panel_shows_stream_diagnostics(qt_app):
    panel = CaptureStatisticsPanel()

    panel.update_statistics(
        {
            "event_stream": {
                "provider": "win32_raw_input",
                "requested_provider": "raw_input",
                "resolved_provider": "raw_input",
                "health": "warning",
                "events_emitted": 7,
                "events_dropped": 1,
                "queue_size": 2,
                "queue_peak_size": 5,
                "consumer_lag_ms": {"max": 12},
            }
        }
    )

    assert panel.stream_diagnostics_label.text() == (
        "Ввод: raw_input · предупреждение"
    )
    assert "Потеряно: 1" in panel.stream_diagnostics_label.toolTip()
    assert "#f59e0b" in panel.stream_diagnostics_label.styleSheet()
    panel.deleteLater()


def test_capture_statistics_panel_can_hide_stream_diagnostics(qt_app):
    panel = CaptureStatisticsPanel()

    panel.update_statistics({"event_stream_visible": False})

    assert panel.stream_diagnostics_label.isVisible() is False
    assert panel.stream_diagnostics_label.text() == ""
    panel.deleteLater()


def test_capture_storage_mode_is_automatic_only(isolated_runtime, qt_app):
    _temp_root, fake_manager = isolated_runtime
    settings = CaptureSettings(settings_manager=fake_manager)
    controller = CaptureModeController(settings)

    assert settings.current_mode == "automatic"
    assert list(controller.get_available_modes()) == ["automatic"]
    assert controller.switch_to_mode("ram_images") is False
    assert controller.switch_to_mode("disk_images") is False
    assert settings.current_mode == "automatic"
    assert "capture.mode" not in fake_manager.values


def test_recording_controller_applies_cache_limit_at_series_start(isolated_runtime):
    app = QCoreApplication.instance() or QCoreApplication([])
    assert app is not None

    _temp_root, fake_manager = isolated_runtime
    settings = CaptureSettings(settings_manager=fake_manager)
    frame_manager = DummyFrameManager()
    statistics_manager = DummyStatisticsManager()
    controller = RecordingController(frame_manager, statistics_manager, settings)
    assert controller.capture_settings is settings

    settings.update_buffer_settings(size_mb=128)
    settings.update_image_series_settings(
        format="png",
        png_compression_level=4,
        grayscale=True,
        channel="g",
        strip_alpha=False,
    )

    assert not frame_manager.calls
    controller._configure_storage()
    assert frame_manager.calls, "Expected cache settings to apply to a new series"
    args, kwargs = frame_manager.calls[-1]
    assert args == ()
    assert kwargs["memory_limit_mb"] == 128
    assert kwargs["fmt"] == "PNG"
    assert kwargs["compression_level"] == 4
    assert kwargs["quality"] == 95
    assert kwargs["grayscale"] is True
    assert kwargs["channel"] == "g"
    assert kwargs["strip_alpha"] is False


def test_recording_controller_creates_simple_settings_without_legacy_flag(
    isolated_runtime,
):
    app = QCoreApplication.instance() or QCoreApplication([])
    assert app is not None

    _temp_root, fake_manager = isolated_runtime
    settings = CaptureSettings(settings_manager=fake_manager)
    settings.update_image_series_settings(
        format="png",
        png_compression_level=6,
        grayscale=False,
        channel="b",
        strip_alpha=True,
    )

    controller = RecordingController(
        DummyFrameManager(),
        DummyStatisticsManager(),
        settings,
    )
    simple_settings = controller._create_image_sequence_capture_settings()

    assert simple_settings.format == "PNG"
    assert simple_settings.compression_level == 6
    assert simple_settings.channel == "b"
    assert simple_settings.strip_alpha is True
    assert not hasattr(simple_settings, "compression_enabled")
