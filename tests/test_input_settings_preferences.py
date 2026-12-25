from pathlib import Path
from types import SimpleNamespace

import pytest

from screph_input import settings
from automation_runtime.manager_gui.gui_automation.InputEmulationLibrary.gui import input_emulation_tab
from automation_runtime.manager_gui.gui_automation.InputEmulationLibrary.gui.typing_settings import TypingSettingsWidget


@pytest.mark.parametrize("locale, label", [("ru_RU", "Точный"), ("en_US", "Exact"), ("zh_CN", "精确")])
def test_typing_preferences_retranslate_without_changing_values(qapp, locale, label):
    from PySide6.QtCore import QTranslator

    widget = TypingSettingsWidget()
    values = settings.default_input_emulation_settings()
    values.update(typing_profile="humanlike", keyboard_layout="ru_RU", typing_errors=True)
    widget.set_values(values)
    translator = QTranslator()
    assert translator.load(str(Path(__file__).resolve().parents[1] / "i18n" / f"{locale}_auto.qm"))
    before = widget.values()
    qapp.installTranslator(translator)
    try:
        widget.retranslate_ui()
        assert widget.profile.itemText(0) == label
        assert widget.values() == before
        assert widget.errors.isEnabled()
        widget.profile.setCurrentIndex(widget.profile.findData("exact"))
        assert not widget.errors.isEnabled()
        assert not widget.pauses.isEnabled()
    finally:
        qapp.removeTranslator(translator)
        widget.close()


def test_invalid_saved_configuration_is_preserved_and_draft_requires_selection(monkeypatch, tmp_path):
    path = tmp_path / "input.json"
    original = b'{"INPUT_EMULATION":{"connection_mode":"unknown","active_monitor":"lost"}}'
    path.write_bytes(original)
    monkeypatch.setattr(settings, "settings_file_path", lambda: path)
    notices = []
    monkeypatch.setattr(input_emulation_tab.notifications, "critical", lambda *_a, **_k: notices.append(1))
    draft = input_emulation_tab.InputEmulationSettingsTab._load_local_settings(SimpleNamespace(tr=lambda value: value))
    assert notices
    assert path.read_bytes() == original
    assert draft["connection_mode"] == ""
    assert draft["active_monitor"] == ""
    with pytest.raises(settings.InputEmulationSettingsError):
        settings.save_input_emulation_settings(draft)
    assert path.read_bytes() == original


def test_monitor_refresh_retains_selection_or_leaves_it_unselected(qapp, monkeypatch):
    from PySide6.QtWidgets import QComboBox

    combo = QComboBox()
    combo.addItem("all", "all")
    combo.addItem("first", "DISPLAY1")
    combo.addItem("second", "DISPLAY2")
    combo.setCurrentIndex(2)
    tab = SimpleNamespace(monitor_combo=combo, _last_valid_monitor_id="DISPLAY1", tr=lambda text: text)
    displays = [dict(id=f"DISPLAY{i}", rect=(0, 0, 200, 200), width=200, height=200, is_primary=i == 1)
                for i in (1, 2)]
    monkeypatch.setattr(input_emulation_tab.input_emulator, "list_monitors", lambda: list(displays))
    input_emulation_tab.InputEmulationSettingsTab._populate_monitors(tab)
    assert combo.currentData() == "DISPLAY2"
    displays.pop()
    input_emulation_tab.InputEmulationSettingsTab._populate_monitors(tab)
    assert combo.currentIndex() == -1
    assert combo.currentData() is None
    combo.close()


@pytest.mark.parametrize("key, value", [("typing_profile", "other"), ("keyboard_layout", "xx"),
                                       ("typing_errors", "invalid-boolean"), ("typing_speed", float("nan"))])
def test_invalid_preferences_do_not_replace_persisted_settings(monkeypatch, tmp_path, key, value):
    path = tmp_path / "input.json"
    monkeypatch.setattr(settings, "settings_file_path", lambda: path)
    valid = settings.default_input_emulation_settings()
    settings.save_input_emulation_settings(valid)
    original = path.read_bytes()
    with pytest.raises(settings.InputEmulationSettingsError):
        settings.save_input_emulation_settings({**valid, key: value})
    assert path.read_bytes() == original
