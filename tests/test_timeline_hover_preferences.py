from contextlib import nullcontext

import pytest
from PySide6.QtCore import QEvent
from PySide6.QtWidgets import QApplication, QToolButton

from screen_selector.cv.timeline import presentation_controller, settings
from screen_selector.cv.timeline.agent_settings import PREFIX, TimelineSettingsService
from screen_selector.cv.timeline.widget import CVAdvancedTimelineWidget


class _History:
    def __init__(self):
        self.writes = []

    def track_write(self, *args, **kwargs):
        self.writes.append((args, kwargs))
        return nullcontext()


@pytest.fixture
def preferences(qtbot, monkeypatch, tmp_path):
    path = tmp_path / "timeline.json"
    history = _History()
    monkeypatch.setattr(settings, "timeline_settings_path", lambda: path)
    monkeypatch.setattr("settings_modules.change_history.get_settings_history", lambda: history)
    monkeypatch.setattr(
        "screen_selector.cv.timeline.selection.persistence.timeline_selection_state_path",
        lambda: tmp_path / "selection.json",
    )
    widgets = []

    def create():
        widget = CVAdvancedTimelineWidget(settings=settings.load_timeline_settings_strict())
        qtbot.addWidget(widget)
        widgets.append(widget)
        return widget

    yield create, path, history
    for widget in widgets:
        widget.cleanup()


def test_hover_menu_preferences_round_trip_without_writes_on_restore(preferences):
    create, path, history = preferences
    widget = create()
    toolbar = widget.header_bar.presentation_toolbar
    assert toolbar.view_button.popupMode() == QToolButton.ToolButtonPopupMode.InstantPopup
    assert toolbar.view_button.menu() is toolbar.view_menu
    hover_actions = [toolbar.live_hover_preview_action, toolbar.hover_popup_preview_action,
                     toolbar.thumbnail_markup_action]
    menu_actions = toolbar.view_menu.actions()
    first = menu_actions.index(hover_actions[0])
    assert menu_actions[first:first + 3] == hover_actions
    assert menu_actions[first - 1] is toolbar.preview_section
    # No host gave the widget a markup snapshot: the markup item stays hidden.
    assert not toolbar.thumbnail_markup_action.isVisible()
    assert not toolbar.live_hover_preview_action.isChecked()
    assert toolbar.hover_popup_preview_action.isChecked()
    assert not path.exists() and history.writes == []

    toolbar.live_hover_preview_action.trigger()
    toolbar.hover_popup_preview_action.trigger()
    saved = settings.load_timeline_settings_strict()
    assert saved.live_hover_preview is True
    assert saved.hover_popup_preview is False
    assert len(history.writes) == 2
    store = path.read_bytes()

    restored = create()
    restored_toolbar = restored.header_bar.presentation_toolbar
    assert restored._live_hover_preview is True
    assert restored_toolbar.live_hover_preview_action.isChecked()
    assert not restored_toolbar.hover_popup_preview_action.isChecked()
    QApplication.sendEvent(restored_toolbar, QEvent(QEvent.Type.LanguageChange))
    restored.presentation_controller.refresh()
    assert path.read_bytes() == store
    assert len(history.writes) == 2


@pytest.mark.parametrize("key", ["live_hover_preview", "hover_popup_preview"])
@pytest.mark.parametrize("value", [0, 1, "false", None])
def test_hover_settings_require_booleans_in_all_owner_readers(key, value):
    for parse in (settings.validate_timeline_settings, settings.settings_from_mapping):
        with pytest.raises(settings.TimelineSettingsError, match="invalid_boolean"):
            parse({key: value})


@pytest.mark.parametrize("key", ["live_hover_preview", "hover_popup_preview"])
def test_failed_menu_write_restores_action_and_does_not_apply(preferences, monkeypatch, key):
    create, path, history = preferences
    widget = create()
    toolbar = widget.header_bar.presentation_toolbar
    action = getattr(toolbar, key + "_action")
    original = action.isChecked()
    warnings = []
    widget.warning_emitted.connect(warnings.append)

    def fail_write(_transform):
        raise settings.TimelineSettingsError("timeline.settings.write_failed")

    monkeypatch.setattr(presentation_controller, "update_timeline_settings", fail_write)
    action.trigger()
    assert action.isChecked() is original
    assert getattr(widget._settings, key) is original
    assert len(warnings) == 1
    assert not path.exists() and history.writes == []


def test_hover_preferences_belong_to_existing_agent_catalog(preferences):
    _create, _path, _history = preferences
    service = TimelineSettingsService()
    for name, default in (("live_hover_preview", False), ("hover_popup_preview", True)):
        entry = service.read(PREFIX + name)
        assert entry["value"] is default
        assert entry["choices"] == [False, True]
