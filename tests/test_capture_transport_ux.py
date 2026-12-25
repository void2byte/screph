from PySide6.QtCore import QTranslator
import pytest

from screen_selector.capture.ui.capture_timeline_record_bar import CaptureTimelineRecordBar


class _TransportTranslator(QTranslator):
    def translate(self, context, source_text, disambiguation=None, n=-1):
        if context == "CaptureTimelineRecordBar":
            return "Translated " + source_text
        return ""


def test_transport_retranslation_preserves_frame_and_refreshes_accessibility(qtbot, qapp):
    bar = CaptureTimelineRecordBar()
    qtbot.addWidget(bar)
    bar.update_timeline(4, 12)
    bar.set_timeline_frame_context("camera sample")
    translator = _TransportTranslator()
    qapp.installTranslator(translator)
    try:
        bar.retranslate_ui()
        assert bar.current_frame_label.text() == "Translated Кадр: 5 · camera sample"
        assert bar.total_frames_label.text() == "Translated Всего: 12"
        assert bar.timeline_slider.value() == 4
        for control in (
            bar.record_pause_btn, bar.stop_btn, bar.first_frame_btn,
            bar.prev_frame_btn, bar.play_btn, bar.next_frame_btn,
            bar.last_frame_btn, bar.timeline_slider, bar.playback_speed_spin,
        ):
            assert control.objectName().startswith("capture")
            assert control.accessibleName().startswith("Translated ")
            assert control.accessibleName() == control.toolTip()
    finally:
        qapp.removeTranslator(translator)



def test_clear_frames_belongs_to_timeline_controls_and_tracks_state(qtbot, monkeypatch):
    from types import SimpleNamespace
    from PySide6.QtWidgets import QHBoxLayout, QVBoxLayout, QWidget
    from screen_selector.capture.ui.ui_components_manager import UIComponentsManager
    from screen_selector.cv.timeline.integration import TimelineImplementationFactory

    owner = QWidget()
    qtbot.addWidget(owner)
    bar = CaptureTimelineRecordBar(owner)
    adapter = SimpleNamespace(widget=lambda: bar, bind=lambda: None, unbind=lambda: None, cleanup=lambda: None)
    monkeypatch.setattr(TimelineImplementationFactory, "create_capture_timeline", lambda *args: adapter)
    translator = SimpleNamespace(register_widget=lambda _: None, translate=lambda text: text)
    manager = UIComponentsManager(owner, translator)
    manager.setup_ui(QHBoxLayout(owner))
    button = manager.clear_frames_btn
    assert button.objectName() == "captureClearFramesButton"
    assert button.accessibleName() == "Очистить кадры"
    assert not manager.export_panel.isAncestorOf(button)
    assert manager._controls_slot.isAncestorOf(button)
    assert not button.isEnabled()
    calls = []
    manager.clear_frames_clicked.connect(lambda: calls.append("clear"))
    try:
        manager.update_timeline(0, 3)
        assert button.isEnabled()
        button.click()
        assert calls == ["clear"]
        manager.set_recording_state("recording")
        assert not button.isEnabled()
        manager.set_recording_state("stopped")
        assert button.isEnabled()
        manager.update_timeline(0, 0)
        assert not button.isEnabled()

        # The same Capture-owned action follows either timeline implementation.
        manager.capture_bar = QWidget(owner)
        mount = QWidget(owner)
        QVBoxLayout(mount)
        manager._timeline_presentation_mount = mount
        manager._mount_capture_bar_widgets()
        assert mount.isAncestorOf(button)
        assert manager.frame_actions.parentWidget() is mount
        manager._timeline_presentation_mount = None
        manager._mount_capture_bar_widgets()
        assert manager._timeline_slot.isAncestorOf(button)
    finally:
        manager.cleanup()


@pytest.mark.parametrize("width", [800, 1280])
def test_clear_frames_shares_advanced_toolbar_and_survives_remount(qtbot, monkeypatch, tmp_path, width):
    from types import SimpleNamespace
    from PySide6.QtCore import QPoint
    from PySide6.QtWidgets import QHBoxLayout, QVBoxLayout, QSizePolicy, QWidget
    from application_test_lab.demo_choreography import widget_target
    from screen_selector.capture.ui.ui_components_manager import UIComponentsManager
    from screen_selector.cv.timeline.integration import TimelineImplementationFactory
    from screen_selector.cv.timeline.widget import CVAdvancedTimelineWidget

    monkeypatch.setattr("screen_selector.cv.timeline.selection.persistence.timeline_selection_state_path",
                        lambda: tmp_path / "selection.json")
    owner = QWidget()
    qtbot.addWidget(owner)
    bar = CVAdvancedTimelineWidget(parent=owner)
    qtbot.addWidget(bar)
    adapter = SimpleNamespace(widget=lambda: bar, bind=lambda: None, cleanup=bar.cleanup)
    monkeypatch.setattr(TimelineImplementationFactory, "create_capture_timeline", lambda *args: adapter)
    manager = UIComponentsManager(owner, SimpleNamespace(register_widget=lambda _: None, translate=lambda text: text))
    manager.setup_ui(QHBoxLayout(owner))
    window = QWidget()
    qtbot.addWidget(window)
    window_layout = QVBoxLayout(window)
    window_layout.setContentsMargins(0, 0, 0, 0)
    mount = QWidget(window)
    mount.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Maximum)
    QVBoxLayout(mount).setContentsMargins(0, 0, 0, 0)
    window_layout.addWidget(mount)
    window_layout.addStretch(1)
    mount.setProperty("capture_timeline_controls_variant", "full")
    button = manager.clear_frames_btn
    manager.update_timeline(3, 12)
    try:
        for _ in range(3):
            manager.mount_timeline_presentation(mount)
            window.resize(width, 400)
            window.show()
            qtbot.waitExposed(window)
            qtbot.waitUntil(lambda: mount.height() == bar.height())
            qtbot.waitUntil(lambda: bar.width() + button.width() <= mount.width())
            header_bottom = bar.header_bar.mapTo(mount, bar.header_bar.rect().bottomLeft()).y()
            assert button.mapTo(mount, button.rect().bottomLeft()).y() <= header_bottom
            assert button.mapTo(mount, QPoint()).x() > bar.geometry().right()
            assert mount.height() == bar.height()
            assert button.isEnabled() and not button.text() and not button.icon().isNull()
            assert widget_target(mount, button)["path"] == [
                {"class": "QWidget", "name": "captureFrameActions", "index": 0},
                {"class": "QToolButton", "name": "captureClearFramesButton", "index": 0},
            ]
            manager.release_timeline_presentation(mount)
            assert manager._timeline_slot.isAncestorOf(button)
            assert mount.layout().count() == 0
            assert bar._state.current_frame == 3
        manager.cleanup()
        assert manager._timeline_slot_layout.count() == 0
        assert manager._controls_slot_layout.count() == 0
        assert manager.frame_actions.parentWidget() is owner
    finally:
        manager.cleanup()
