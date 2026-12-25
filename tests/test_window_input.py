"""Test input that never takes the user's cursor: key mapping and platform choice."""

import os
from pathlib import Path
import subprocess
import sys

import pytest
from PySide6.QtCore import Qt
from PySide6.QtGui import QGuiApplication

from application_test_lab import window_input


def test_virtual_keys_cover_letters_digits_function_and_named_keys():
    assert window_input.virtual_key(Qt.Key.Key_S) == 0x53
    assert window_input.virtual_key(Qt.Key.Key_7) == 0x37
    assert window_input.virtual_key(Qt.Key.Key_F6) == 0x75
    assert window_input.virtual_key(Qt.Key.Key_Escape) == 0x1B
    assert window_input.virtual_key(Qt.Key.Key_Delete) == 0x2E


def test_input_kind_follows_the_qt_platform(qapp):
    window_input._input = None
    try:
        expected = "window-messages" if QGuiApplication.platformName() == "windows" else "qt-test-events"
        assert window_input.test_input().name == expected
        assert window_input.test_input().synthesizes_context_menu is (expected == "window-messages")
    finally:
        window_input._input = None


def test_offscreen_installs_no_window_policy(qapp):
    if QGuiApplication.platformName() == "windows":
        pytest.skip("the policy patches this process's Qt classes; it is exercised by live runs")
    assert window_input.install_quiet_windows(behind=True) is False
    assert window_input.keyboard_layout() == ""


def test_offscreen_lab_process_gets_a_full_size_screen():
    import json

    from application_test_lab.client import OFFSCREEN_SCREEN, _platform_with_screen

    root = Path(__file__).resolve().parents[1]
    assert _platform_with_screen("offscreen", root) == f"offscreen:configfile={OFFSCREEN_SCREEN}"
    assert ":" not in OFFSCREEN_SCREEN and not Path(OFFSCREEN_SCREEN).is_absolute()
    screen = json.loads((root / OFFSCREEN_SCREEN).read_text(encoding="utf-8"))["screens"][0]
    assert (screen["width"], screen["height"]) == (1920, 1200)
    assert _platform_with_screen("windows", root) == "windows"
    assert _platform_with_screen("offscreen", root / "missing") == "offscreen"


_NESTED_MENU = """
from PySide6.QtWidgets import QApplication, QMenu
app = QApplication([])
from application_test_lab.window_input import install_quiet_windows, test_input
install_quiet_windows(behind=True)
menu, fired = QMenu(), []
top = menu.addAction("top", lambda: fired.append("top"))
sub = menu.addMenu("nested")
item = sub.addAction("item", lambda: fired.append("item"))
click = lambda m, a: (test_input().click(m, m.actionGeometry(a).center()), app.processEvents())
menu.popup(menu.pos()); app.processEvents(); click(menu, top)
menu.popup(menu.pos()); app.processEvents(); click(menu, sub.menuAction())
assert sub.isVisible(); click(sub, item)
print("fired", *fired)
"""


@pytest.mark.skipif(sys.platform != "win32", reason="window messages exist on Windows only")
def test_window_messages_click_top_level_and_nested_menu_items():
    """In its own process: the policy patches Qt classes. The windows stay below the user's windows."""
    result = subprocess.run([sys.executable, "-c", _NESTED_MENU], cwd=Path(__file__).resolve().parents[1],
                            env={**os.environ, "QT_QPA_PLATFORM": "windows"}, capture_output=True, text=True,
                            timeout=60)
    assert "fired top item" in result.stdout, result.stdout + result.stderr
