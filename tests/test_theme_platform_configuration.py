"""Platform defaults must respect the caller's explicit Qt backend selection."""
from types import SimpleNamespace

import pytest

from gui import theme


@pytest.mark.parametrize("initial", [None, ""])
def test_windows_defaults_unselected_platform(monkeypatch, initial):
    environment = {} if initial is None else {"QT_QPA_PLATFORM": initial}
    monkeypatch.setattr(theme, "os", SimpleNamespace(name="nt", environ=environment))

    theme.configure_platform_darkmode()

    assert environment == {"QT_QPA_PLATFORM": "windows:darkmode=2"}


@pytest.mark.parametrize("platform", ["offscreen", "windows", "windows:darkmode=0:fontengine=freetype"])
def test_windows_preserves_explicit_platform_and_options(monkeypatch, platform):
    environment = {"QT_QPA_PLATFORM": platform}
    monkeypatch.setattr(theme, "os", SimpleNamespace(name="nt", environ=environment))

    theme.configure_platform_darkmode()

    assert environment == {"QT_QPA_PLATFORM": platform}


@pytest.mark.parametrize("initial", [None, "", "offscreen", "xcb"])
def test_non_windows_leaves_platform_untouched(monkeypatch, initial):
    environment = {} if initial is None else {"QT_QPA_PLATFORM": initial}
    original = environment.copy()
    monkeypatch.setattr(theme, "os", SimpleNamespace(name="posix", environ=environment))

    theme.configure_platform_darkmode()

    assert environment == original
