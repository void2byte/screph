from PySide6.QtWidgets import QApplication, QHBoxLayout, QWidget

from screen_selector.capture.ui.capture_timeline_record_bar import (
    CaptureTimelineRecordBar,
)
from screen_selector.cv.timeline.adapters.legacy_timeline_adapter import (
    LegacyTimelineAdapter,
)
from screen_selector.cv.timeline.integration.host_context import TimelineHostContext
from screen_selector.cv.timeline.transport_bar import TransportBar


_APP = QApplication.instance() or QApplication([])


def test_capture_timeline_record_bar_inline_step_only_variant():
    widget = CaptureTimelineRecordBar(
        layout_mode="inline",
        controls_variant="step_only",
    )

    layout = widget.layout()

    assert isinstance(layout, QHBoxLayout)
    assert layout.itemAt(0).widget() is widget.controls_group
    assert layout.itemAt(1).widget() is widget.timeline_group
    assert widget.prev_frame_btn is not None and not widget.prev_frame_btn.isHidden()
    assert widget.next_frame_btn is not None and not widget.next_frame_btn.isHidden()
    assert widget.record_pause_btn is not None and widget.record_pause_btn.isHidden()
    assert widget.stop_btn is not None and widget.stop_btn.isHidden()
    assert widget.first_frame_btn is not None and widget.first_frame_btn.isHidden()
    assert widget.play_btn is not None and widget.play_btn.isHidden()
    assert widget.last_frame_btn is not None and widget.last_frame_btn.isHidden()
    assert widget.playback_speed_spin is not None and widget.playback_speed_spin.isHidden()
    assert widget.loop_checkbox is not None and widget.loop_checkbox.isHidden()


def test_timeline_controls_variant_can_switch_for_sequence_portal():
    transport = TransportBar(controls_variant="full")

    transport.set_controls_variant("step_only")

    assert not transport.previous_button.isHidden()
    assert not transport.next_button.isHidden()
    assert transport.play_button.isHidden()
    assert transport.stop_button.isHidden()

    transport.set_controls_variant("full")

    assert not transport.play_button.isHidden()
    assert not transport.stop_button.isHidden()


def test_legacy_timeline_adapter_uses_roi_variant_for_cv_panel():
    host = QWidget()
    context = TimelineHostContext(
        host_id="cv-panel-capture-bar",
        source_type="screen",
        parent_widget=host,
        playback_backend=None,
        frame_source=None,
        settings_provider=None,
    )

    adapter = LegacyTimelineAdapter(host, context)
    widget = adapter.widget()

    try:
        assert isinstance(widget, CaptureTimelineRecordBar)
        assert widget.layout_mode == "inline"
        assert widget.controls_variant == "step_only"
        assert widget.layout().itemAt(0).widget() is widget.controls_group
        assert widget.layout().itemAt(1).widget() is widget.timeline_group
    finally:
        adapter.cleanup()
