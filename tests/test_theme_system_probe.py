import sys
from pathlib import Path
from types import SimpleNamespace

import gui.theme as theme


class _FakeRegistryKey:
    def __enter__(self):
        return self

    def __exit__(self, *_args):
        return False


class _FakeThemeSettings:
    def __init__(self, value):
        self.value = value
        self.calls = []

    def get_setting(self, key, default=None):
        self.calls.append((key, default))
        return self.value


class _FakeThemeApp:
    pass


def test_theme_mode_uses_attached_settings_manager_without_global_singleton():
    app = _FakeThemeApp()
    settings = _FakeThemeSettings("Темная")

    theme.attach_theme_settings_manager(app, settings)

    assert theme._resolve_theme_mode(app=app) == "dark"
    assert settings.calls == [("ui.theme", "system")]


def test_theme_module_does_not_import_settings_manager_directly():
    source = Path("gui/theme.py").read_text(encoding="utf-8")

    assert "settings_modules.settings_manager" not in source
    assert "SettingsManager.instance" not in source


def test_theme_uses_readable_disabled_text_and_compact_combo_controls():
    source = Path("gui/theme.py").read_text(encoding="utf-8")

    assert "QColor(127, 127, 127)" not in source
    assert "QColor(190, 190, 190)" in source
    assert "QComboBox { max-width: 300px; }" in theme.GLOBAL_THEME_RULES
    assert "QAbstractItemView" not in theme.GLOBAL_THEME_RULES
    assert "qproperty-sizeAdjustPolicy" not in theme.GLOBAL_THEME_RULES
    assert "qproperty-minimumContentsLength" not in theme.GLOBAL_THEME_RULES


def test_windows_apps_dark_probe_uses_winreg(monkeypatch):
    fake_winreg = SimpleNamespace(
        HKEY_CURRENT_USER=object(),
        OpenKey=lambda *_args: _FakeRegistryKey(),
        QueryValueEx=lambda *_args: (0, None),
    )
    monkeypatch.setattr(theme.os, "name", "nt", raising=False)
    monkeypatch.setitem(sys.modules, "winreg", fake_winreg)

    assert theme._detect_windows_apps_dark() is True


def test_windows_apps_dark_probe_is_false_off_windows(monkeypatch):
    monkeypatch.setattr(theme.os, "name", "posix", raising=False)

    assert theme._detect_windows_apps_dark() is False
