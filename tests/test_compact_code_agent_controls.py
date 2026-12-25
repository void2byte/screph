"""Compact controls retain action meaning through state and language changes."""

from PySide6.QtCore import QEvent, QSize, Qt


def _assert_compact(button, glyph):
    assert button.text() == ""
    assert button.property("compactIconGlyph") == glyph
    assert button.iconSize() == QSize(16, 16)
    assert not button.icon().isNull()
    assert button.accessibleName()
    assert button.accessibleName() in button.toolTip()
    assert button.accessibleDescription() == button.toolTip()


def test_recorded_playback_pause_keeps_state_signal_and_translated_meaning(qtbot, monkeypatch):
    from automation_runtime.manager_gui.automation_manager.widgets.playback_controls import PlaybackControlsWidget

    widget = PlaybackControlsWidget()
    qtbot.addWidget(widget)
    assert widget.pause_btn.objectName() == ""
    widget.set_enabled_controls(True)
    widget.show()
    _assert_compact(widget.pause_btn, "pause")
    with qtbot.waitSignal(widget.pause_toggled) as emitted:
        qtbot.mouseClick(widget.pause_btn, Qt.MouseButton.LeftButton)
    assert emitted.args == [True]
    assert widget.is_paused() and widget.pause_btn.isChecked()
    _assert_compact(widget.pause_btn, "play")
    monkeypatch.setattr(widget, "tr", lambda text: "translated: " + text)
    widget.changeEvent(QEvent(QEvent.Type.LanguageChange))
    _assert_compact(widget.pause_btn, "play")
    assert widget.pause_btn.accessibleName().startswith("translated:")
    widget.reset()
    _assert_compact(widget.pause_btn, "pause")
    assert not widget.pause_btn.isEnabled() and not widget.pause_btn.isChecked()


def test_action_details_chevron_follows_expansion_and_retranslation(qtbot, monkeypatch):
    from ai_agent.ui.action_card import AgentActionRecordCard

    card = AgentActionRecordCard()
    qtbot.addWidget(card)
    assert card.details_toggle.objectName() == ""
    assert card.edit_btn.objectName() == ""
    card.details_toggle.show()
    card.show()
    _assert_compact(card.details_toggle, "chevron-down")
    _assert_compact(card.edit_btn, "edit")
    qtbot.mouseClick(card.details_toggle, Qt.MouseButton.LeftButton)
    assert card.details_toggle.isChecked() and card.command_details.isVisible()
    _assert_compact(card.details_toggle, "chevron-up")
    monkeypatch.setattr(card, "tr", lambda text: "translated: " + text)
    card.retranslate_ui()
    _assert_compact(card.details_toggle, "chevron-up")
    assert card.details_toggle.accessibleName().startswith("translated:")
    qtbot.mouseClick(card.details_toggle, Qt.MouseButton.LeftButton)
    assert not card.command_details.isVisible()
    _assert_compact(card.details_toggle, "chevron-down")


def test_code_objects_controls_keep_accessible_meaning_after_language_change(qtbot, monkeypatch):
    from ide_interaction.codegen.gui.navigation_widgets import ObjectsPanel

    panel = ObjectsPanel()
    qtbot.addWidget(panel)
    buttons = ((panel.refresh_button, "refresh"), (panel.reveal_button, "target"),
               (panel.link_selection_button, "link"))
    for button, glyph in buttons:
        _assert_compact(button, glyph)
    monkeypatch.setattr(panel, "tr", lambda text: "translated: " + text)
    panel.changeEvent(QEvent(QEvent.Type.LanguageChange))
    for button, glyph in buttons:
        _assert_compact(button, glyph)
        assert button.accessibleName().startswith("translated:")


def test_recorded_action_edit_target_keeps_original_unnamed_sibling_identity(qtbot, monkeypatch):
    from ai_agent.ui.action_card import AgentActionRecordCard
    from application_test_lab.demo_choreography import resolve_target
    from application_test_lab.guided_tour.visibility import input_point

    # Captured from the pre-icon card: details, apply, edit, reject, revert
    # share the unnamed QPushButton sibling group; inspect has its own name.
    recorded_target = {
        "host": {"class": "AgentActionRecordCard", "name": "agent_workspace_action_record_card"},
        "path": [{"class": "QPushButton", "name": "", "index": 2}],
    }
    card = AgentActionRecordCard()
    qtbot.addWidget(card)
    card.show()
    qtbot.waitExposed(card)
    assert resolve_target(card, recorded_target) is card.edit_btn
    _assert_compact(card.edit_btn, "edit")
    card.details_toggle.setChecked(True)
    monkeypatch.setattr(card, "tr", lambda text: "translated: " + text)
    card.retranslate_ui()
    assert resolve_target(card, recorded_target) is card.edit_btn
    assert card.edit_btn.rect().contains(input_point(card.edit_btn, card))
