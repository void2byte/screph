from ui_common.combobox import combo_item_enabled
from pathlib import Path

import pytest
from PySide6.QtCore import QPoint, QRect, Qt, QTranslator
from PySide6.QtGui import QFont, QFontDatabase
from PySide6.QtWidgets import QVBoxLayout, QWidget

from screen_selector.capture.domain.capture_settings import CaptureScopeSettings
from screen_selector.capture.domain.media_source_history import MediaSourceHistoryStore
from screen_selector.capture.ui import capture_source_panel, scope_picker
from screen_selector.capture.ui import mode_catalog
from screen_selector.capture.ui.media_source_picker import _MediaSourcePickerDialog


def test_source_demonstrations_follow_source_without_extra_row(source_panel):
    host, panel = source_panel
    button = panel.demonstration_help_button
    assert panel.row_layout.indexOf(button) >= 0
    panel.set_source_type("screen")
    assert button.topic_key == "recording" and not button.isHidden()
    panel.set_source_type("media_files")
    assert button.topic_key == "video" and not button.isHidden()
    for source in ("camera", "stream"):
        panel.set_source_type(source)
        assert button.isHidden()


def test_the_recording_into_a_folder_stays_at_hand_after_one_became_a_clip(source_panel):
    host, panel = source_panel
    for available in (True, False):
        panel.set_action_recording_available(available)
        for source, offered in (("screen", True), ("media_files", True), ("camera", False), ("stream", False)):
            panel.set_source_type(source)
            # Its row counts too: a visible button in a hidden row is not on the screen.
            assert panel.action_recording_btn.isVisibleTo(host) is (offered and available), (source, available)
            assert host.minimumSizeHint().width() <= 680


def test_portable_source_panel_hides_desktop_and_action_recording(
    source_panel, monkeypatch
):
    from screph_process import platform_support
    monkeypatch.setattr(platform_support, "current_platform", lambda: "darwin")
    _host, panel = source_panel
    monkeypatch.setattr(capture_source_panel, "supports_screen_capture", lambda: False)
    monkeypatch.setattr(scope_picker, "supports_screen_capture", lambda: False)
    monkeypatch.setattr(mode_catalog, "supports_action_recording", lambda: False)

    panel.retranslate_ui()
    panel.set_source_type("screen")

    source_ids = [
        panel.source_type_combo.itemData(index)
        for index in range(panel.source_type_combo.count())
    ]
    assert set(source_ids) == {"camera", "media_files", "stream", "screen"}
    screen_index = panel.source_type_combo.findData("screen")
    assert not combo_item_enabled(panel.source_type_combo, screen_index)
    assert panel.current_source_type() == "screen"
    panel.set_recording_strategy("action_sequence")
    action_index = panel.recording_strategy_combo.findData("action_sequence")
    assert action_index >= 0
    assert not combo_item_enabled(panel.recording_strategy_combo, action_index)
    assert panel.current_recording_strategy() == "action_sequence"
    assert panel.scope_picker.isHidden()
    assert "не поддерживается" in panel.source_status_label.text().lower()


@pytest.fixture
def source_panel(qtbot, monkeypatch, tmp_path):
    from screph_capture import win32_targets
    monkeypatch.setattr(
        capture_source_panel, "MediaSourceHistoryStore",
        lambda: MediaSourceHistoryStore(tmp_path / "history.json"),
    )
    monkeypatch.setattr(win32_targets, "enumerate_top_level_windows", lambda **kwargs: [])
    monkeypatch.setattr(scope_picker, "enumerate_monitors", lambda: [])
    host = QWidget()
    qtbot.addWidget(host)
    font_path = Path("C:/Windows/Fonts/segoeui.ttf")
    if font_path.exists():
        QFontDatabase.addApplicationFont(str(font_path))
        host.setFont(QFont("Segoe UI", 10))
    layout = QVBoxLayout(host)
    panel = capture_source_panel.CaptureSourcePanel(parent=host)
    layout.addWidget(panel)
    layout.addStretch()
    host.resize(680, 400)
    return host, panel


@pytest.mark.parametrize("mode", ["screen", "camera", "media_files", "stream"])
@pytest.mark.parametrize("compact", [False, True])
def test_source_controls_fit_a_narrow_panel_without_height_clipping(source_panel, qtbot, mode, compact):
    host, panel = source_panel
    panel.set_compact_mode(compact)
    panel.set_source_type(mode)
    panel.set_source_path("C:/frames/" + "long_session_" * 12 + ".png")
    panel.set_capture_scope_settings(CaptureScopeSettings(mode="selected_window"))
    panel.set_source_status("Источник готов")
    host.show()
    qtbot.waitUntil(lambda: panel.width() > 0)
    assert host.width() == 680
    assert host.minimumSizeHint().width() <= 680
    controls = [
        panel.source_type_combo, panel.preview_btn, panel.browse_btn,
        panel.recording_strategy_combo, panel.action_cv_delegate_chk, panel.action_cv_run_btn,
        panel.camera_index_spin, panel.backend_combo, panel.auto_start_stream_chk,
        panel.start_stream_btn, panel.stop_stream_btn, panel.stream_url_edit,
        panel.source_selection_label, panel.source_status_label,
        panel.scope_picker.scope_combo, panel.scope_picker.target_combo,
        panel.scope_picker.refresh_button, panel.scope_picker.cursor_checkbox,
    ]
    for control in controls:
        if control.isVisibleTo(panel):
            geometry = QRect(control.mapTo(panel, QPoint()), control.size())
            assert panel.rect().contains(geometry), control
            assert control.height() >= control.minimumSizeHint().height(), control
    if mode == "media_files":
        panel.source_selection_label.selectAll()
        assert panel.source_selection_label.selectedText() == "long_session_" * 12 + ".png"


def test_busy_feedback_is_visible_cancellable_and_clears_stale_progress(source_panel, qtbot):
    host, panel = source_panel
    panel.set_source_type("media_files")
    panel.set_source_status("Источник готов")
    message = "Проверка каталога: <" + "long_session_" * 12 + ">"
    panel.set_source_busy(True, message)
    host.show()
    assert host.width() == 680
    assert panel.source_status_label.text() == message
    assert panel.source_status_label.isReadOnly()
    assert "&lt;" in panel.source_status_label.toolTip()
    assert panel.cancel_import_btn.isVisible()
    assert not panel.browse_btn.isEnabled()
    with qtbot.waitSignal(panel.cancel_import_requested):
        qtbot.mouseClick(panel.cancel_import_btn, Qt.MouseButton.LeftButton)
    panel.set_source_busy(False, "Импорт источников отменён")
    panel.set_source_status("Импорт источников отменён")
    assert not panel.cancel_import_btn.isVisible()
    assert not panel.source_busy_spinner.is_running()
    assert panel.browse_btn.isEnabled()
    assert panel.source_status_label.text() == "Импорт источников отменён"
    assert "Проверка каталога" not in panel.group.toolTip()


@pytest.mark.parametrize("locale", ["ru_RU", "en_US", "zh_CN"])
def test_language_switch_preserves_busy_source_and_updates_picker_tooltip(source_panel, qapp, tmp_path, locale):
    host, panel = source_panel
    panel.set_source_type("media_files")
    panel.set_source_path(["C:/frames/one.png"])
    panel.set_source_busy(True, "Reading frames")
    before = panel.current_source_path()
    changes = []
    panel.source_type_changed.connect(changes.append)
    dialog = _MediaSourcePickerDialog("", history_store=MediaSourceHistoryStore(tmp_path / "picker.json"), parent=host)
    translator = QTranslator()
    assert translator.load(str(Path(__file__).resolve().parents[1] / "i18n" / f"{locale}_auto.qm"))
    assert qapp.installTranslator(translator)
    try:
        panel.retranslate_ui()
        qapp.processEvents()
        cancel_tooltip = translator.translate("CaptureSourcePanel", "Отменить загрузку источников кадров.")
        assert cancel_tooltip
        assert panel.cancel_import_btn.toolTip() == cancel_tooltip
        recursive_tooltip = translator.translate(
            "_MediaSourcePickerDialog",
            "Искать изображения в подпапках новых и выбранных папок. Для уже загруженных кадров добавьте папку как новый источник.",
        )
        assert recursive_tooltip
        assert dialog.recursive_chk.toolTip() == recursive_tooltip
        assert panel.current_source_path() == before
        assert panel.recording_strategy_combo.itemText(0) == translator.translate(
            "UIComponentsManager", "По таймеру"
        )
        assert panel.source_busy_spinner.is_running()
        assert not changes
    finally:
        qapp.removeTranslator(translator)
        dialog.close()


def test_compact_source_actions_keep_state_and_help_after_refresh(source_panel):
    _host, panel = source_panel
    panel.set_source_type("stream")
    panel.set_stream_state("playing")
    panel.retranslate_ui()
    assert not panel.start_stream_btn.isEnabled()
    assert panel.stop_stream_btn.isEnabled()
    for button in (panel.preview_btn, panel.browse_btn, panel.start_stream_btn, panel.stop_stream_btn):
        assert button.text() == ""
        assert button.accessibleName()
        assert button.accessibleDescription() == button.toolTip()
        assert not button.icon().isNull()
