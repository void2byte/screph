"""Icon actions retain state, translated meaning and the existing signal routes."""
from PySide6.QtCore import QEvent, QPointF, QSize, QTranslator
from PySide6.QtGui import QEnterEvent
from PySide6.QtWidgets import QToolButton

from ui_common.icon_sequence_motion import sequence_spec

from screen_selector.cv.timeline.selection.models import (
    TimelineInterval, TimelineIntervalSelection, TimelineSelectionSnapshot)
from screen_selector.cv.timeline.transport_bar import TransportBar
from screen_selector.cv.timeline.selection_toolbar import TimelineSelectionToolbar
from screen_selector.cv.timeline.presentation_toolbar import TimelinePresentationToolbar
from screen_selector.cv.timeline.zoom_controls import ZoomControls


def test_transport_icons_follow_recording_and_playback_state(qtbot):
    bar = TransportBar()
    qtbot.addWidget(bar)
    calls = []
    bar.record_clicked.connect(lambda: calls.append("record"))
    bar.pause_clicked.connect(lambda: calls.append("record-pause"))
    bar.play_requested.connect(lambda: calls.append("play"))
    bar.pause_requested.connect(lambda: calls.append("pause"))
    bar.set_controls_enabled(True)
    bar.set_frame_position(2, 10)
    for state, glyph, request in (
        ("stopped", "record", "record"),
        ("recording", "record-pause", "record-pause"),
        ("paused", "record-resume", "record"),
    ):
        bar.set_recording_state(state)
        bar.retranslate_ui()
        assert bar.record_button.text() == ""
        assert bar.record_button.property("compactIconGlyph") == glyph
        assert "запис" in bar.record_button.toolTip().lower()
        bar.record_button.click()
        assert calls[-1] == request
    bar.set_recording_state("starting")
    assert not bar.record_button.isEnabled()
    bar.set_recording_state("stopped")
    for state, glyph in (("playing", "pause"), ("stopped", "play")):
        bar.set_playback_state(state)
        assert bar.play_button.property("compactIconGlyph") == glyph
        assert "Пробел" in bar.play_button.toolTip()
        bar.play_button.click()
        assert calls[-1] == glyph
    assert bar.record_stop_button.icon().name() != bar.stop_button.icon().name()
    # One family, one meaning per glyph: an end of the timeline is not a frame step.
    glyphs = [button.property("compactIconGlyph") for button in (
        bar.first_button, bar.previous_button, bar.play_button,
        bar.next_button, bar.last_button, bar.stop_button)]
    assert glyphs == ["first-frame", "frame-prev", "play", "frame-next", "last-frame", "stop"]
    for button in (bar.record_button, bar.record_stop_button, bar.first_button, bar.previous_button,
                   bar.play_button, bar.next_button, bar.last_button, bar.stop_button):
        assert button.autoRaise() and button.iconSize().width() == 16
        assert button.toolTip() and button.accessibleName()


def test_playback_choices_share_one_button_that_shows_their_state(qtbot):
    bar = TransportBar()
    qtbot.addWidget(bar)
    speeds, loops = [], []
    bar.playback_speed_changed.connect(speeds.append)
    bar.loop_toggled.connect(loops.append)
    button = bar.playback_button
    assert button.menu() is bar.playback_menu and not button.isChecked()
    assert button.text().startswith("1") and button.property("compactIconGlyph") == "speed"
    # Restoring state from the owner is silent; only the user's choice is reported.
    bar.set_playback_speed(2.0)
    bar.set_loop_enabled(True)
    assert speeds == [] and loops == []
    assert bar.speed_actions[2.0].isChecked() and button.text().startswith("2")
    assert bar.loop_action.isChecked() and button.isChecked()
    assert button.property("compactIconGlyph") == "loop"
    bar.speed_actions[0.5].trigger()
    bar.loop_action.trigger()
    assert speeds == [0.5] and loops == [False]
    assert bar.playback_speed() == 0.5 and not button.isChecked()
    # A speed outside the offered steps stays visible and selected.
    bar.set_playback_speed(1.75)
    assert bar.custom_speed_action.isVisible() and bar.custom_speed_action.isChecked()
    assert bar.custom_speed_action.text() == button.text()
    bar.set_playback_speed(1.0)
    assert not bar.custom_speed_action.isVisible() and bar.speed_actions[1.0].isChecked()
    assert "1" in button.toolTip() and button.accessibleName()


class _TimelineTranslator(QTranslator):
    def translate(self, context, source_text, disambiguation=None, n=-1):
        if context in {"TimelineSelectionToolbar", "TimelinePresentationToolbar", "ZoomControls"}:
            return "Translated " + source_text
        return ""


def test_timeline_icons_keep_tool_modes_menu_and_localized_descriptions(qtbot, qapp):
    selection = TimelineSelectionToolbar()
    presentation = TimelinePresentationToolbar()
    zoom = ZoomControls()
    for panel in (selection, presentation, zoom):
        qtbot.addWidget(panel)
    calls = []
    presentation.interaction_tool_requested.connect(calls.append)
    presentation.navigation_tool.click()
    assert calls == ["navigation"]
    assert presentation.navigation_tool.isChecked()
    assert not presentation.selection_tool.isChecked()
    menu = selection.actions_button.menu()
    translator = _TimelineTranslator()
    qapp.installTranslator(translator)
    try:
        for panel in (selection, presentation, zoom):
            panel.retranslate_ui()
        for button in (selection.add_frame_button, selection.actions_button,
                       presentation.selection_tool, presentation.navigation_tool,
                       presentation.previous_marker, presentation.next_marker, presentation.view_button,
                       zoom.zoom_in_button, zoom.zoom_out_button, zoom.fit_content_button):
            assert not button.text()
            assert not button.icon().isNull()
            assert button.autoRaise()
            assert button.accessibleName().startswith("Translated ")
            assert button.toolTip().startswith("Translated ")
        # Commands used less often are named menu entries with their own glyphs.
        for action in (selection.focus_action, selection.details_action, selection.clear_action,
                       presentation.tracks_action, zoom.fit_content_action,
                       zoom.fit_current_action, zoom.reset_action,
                       *presentation.presentation_mode_actions.values()):
            assert action.text().startswith("Translated ")
        assert [action.icon().name() for action in zoom.zoom_menu.actions()] == [
            "compact-fit", "compact-target", "compact-reset"]
        assert presentation.tracks_action in presentation.view_menu.actions()
        assert presentation.previous_marker.icon().name() == "compact-marker-prev"
        assert presentation.next_marker.icon().name() == "compact-marker-next"
        toggles = []
        selection.details_toggled.connect(toggles.append)
        assert not selection.details_action.isEnabled() and not selection.actions_button.text()
        interval = TimelineIntervalSelection(TimelineInterval(4, 9), selection_id="one")
        selection.set_snapshot(TimelineSelectionSnapshot((interval,), interval))
        # The menu button carries the number of intervals; its tooltip names the active one.
        assert selection.actions_button.text() == "1"
        assert "5-10" in selection.actions_button.toolTip()
        assert selection.focus_action.isEnabled() and selection.details_action.isEnabled()
        selection.set_details_expanded(True)
        assert selection.details_action.isChecked() and toggles == []
        selection.details_action.trigger()
        assert toggles == [False]
        selection.set_snapshot(None)
        assert not selection.actions_button.text()
        assert selection.actions_button.menu() is menu
        assert selection.actions_button.accessibleDescription() == selection.actions_button.toolTip()
        assert presentation.navigation_tool.isChecked()
    finally:
        qapp.removeTranslator(translator)


def test_every_icon_of_the_strip_is_one_family_with_its_own_storyboard(qtbot):
    from screen_selector.cv.timeline.header import TimelineHeader

    header = TimelineHeader()
    qtbot.addWidget(header)
    header.presentation_toolbar.set_frame_scope(
        show_all=False, label="Вход", visible_count=3, total_count=9)
    header.presentation_toolbar.set_hidden_playhead(4, 2)
    header.presentation_toolbar.set_markup_crop(visible=True, checked=False)
    header.status_bar.set_status_message("Интервал сохранён")
    header.set_recording_state("recording")
    header.set_playback_state("playing")
    buttons = header.findChildren(QToolButton)
    assert len(buttons) >= 20
    for button in buttons:
        glyph = button.property("compactIconGlyph")
        # No standard-style or foreign artwork: every button draws a compact glyph.
        assert glyph and button.icon().name() == "compact-" + glyph, button.objectName()
        assert button.autoRaise() and button.iconSize() == QSize(16, 16), button.objectName()
        assert button.toolTip() and button.accessibleName(), button.objectName()
        if glyph != "info":  # a status mark, not a command
            assert sequence_spec("compact-" + glyph) is not None, glyph
    # Nothing on the strip is a drop-down list or a check box any more.
    from PySide6.QtWidgets import QCheckBox, QComboBox
    assert header.findChildren(QComboBox) == [] and header.findChildren(QCheckBox) == []


def test_hovering_a_strip_button_plays_its_storyboard_and_restores_the_icon(qapp, qtbot):
    bar = TransportBar()
    qtbot.addWidget(bar)
    bar.set_controls_enabled(True)
    bar.set_frame_position(2, 10)
    bar.show()
    qtbot.waitExposed(bar)
    for button in (bar.first_button, bar.next_button, bar.play_button):
        base = button.icon().cacheKey()
        point = QPointF(8, 8)
        qapp.sendEvent(button, QEnterEvent(point, point, point))
        qtbot.waitUntil(lambda: button.icon().cacheKey() != base, timeout=800)
        assert button.iconSize() == QSize(16, 16)
        qapp.sendEvent(button, QEvent(QEvent.Type.Leave))
        qtbot.waitUntil(lambda: button.icon().cacheKey() == base, timeout=1500)
    # A command that cannot run stays still: no motion invites a dead click.
    bar.set_frame_position(0, 10)
    still = bar.first_button
    assert not still.isEnabled()
    base = still.icon().cacheKey()
    point = QPointF(8, 8)
    qapp.sendEvent(still, QEnterEvent(point, point, point))
    qtbot.wait(120)
    assert still.icon().cacheKey() == base
