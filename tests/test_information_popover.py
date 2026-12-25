"""Information disclosure is readable, keyboard accessible, and owner scoped."""

from math import ceil
from types import SimpleNamespace

import pytest

from PySide6.QtCore import Qt
from PySide6.QtGui import QPalette
from PySide6.QtWidgets import QVBoxLayout, QWidget
from shiboken6 import isValid

from ui_common.information_popover import InformationButton


@pytest.mark.parametrize("mode", ["light", "dark"])
@pytest.mark.parametrize("text", [
    "Changes apply when the setting is saved.",
    "Choose the default behavior for new projects.\n"
    "Existing projects retain their saved preferences.\n"
    "The selected language updates interface labels immediately.\n"
    "Runtime installation and account login remain separate actions.",
])
def test_themed_information_uses_compact_content_height(qapp, qtbot, mode, text):
    from gui.theme import apply_global_theme

    palette, sheet = QPalette(qapp.palette()), qapp.styleSheet()
    style_name = qapp.style().objectName()
    try:
        apply_global_theme(qapp, SimpleNamespace(get_setting=lambda key, default=None: mode))
        host = QWidget()
        qtbot.addWidget(host)
        host.resize(900, 680)
        button = InformationButton(host, title="General settings", text=text)
        QVBoxLayout(host).addWidget(button)
        # Before its first show, QTextEdit may have a narrow stale viewport.
        button.popup.browser.resize(80, 180)
        host.show()
        qtbot.waitExposed(host)
        button.click()
        qtbot.waitUntil(button.popup.isVisible)
        browser = button.popup.browser
        qtbot.waitUntil(lambda: browser.verticalScrollBar().maximum() == 0)
        assert browser.horizontalScrollBar().maximum() == 0
        assert button.popup.height() < host.screen().availableGeometry().height() / 2
        # Allow the editor's working minimum, but no large unused reading area.
        unused_height = browser.viewport().height() - ceil(browser.document().size().height())
        assert 0 <= unused_height <= browser.fontMetrics().lineSpacing() * 2
        assert host.screen().availableGeometry().contains(button.popup.frameGeometry())
        host.close()
    finally:
        qapp.setStyle(style_name)
        qapp.setPalette(palette)
        qapp.setStyleSheet(sheet)


def test_info_keyboard_toggle_plain_text_and_content_refresh(qtbot):
    host = QWidget()
    qtbot.addWidget(host)
    button = InformationButton(host, title="Connection information", text="<b>Literal text</b>")
    button.setObjectName("fixtureInformation")
    QVBoxLayout(host).addWidget(button)
    host.show()
    qtbot.waitExposed(host)
    assert button.text() == "" and not button.icon().isNull()
    assert button.toolTip() == "Connection information"
    assert button.accessibleName() == "Connection information"
    assert button.popup.isHidden() and not button.isChecked()
    assert button.popup.browser.toPlainText() == "Connection information\n\n<b>Literal text</b>"

    button.setFocus()
    qtbot.keyClick(button, Qt.Key.Key_Space)
    qtbot.waitUntil(button.popup.isVisible)
    assert button.isChecked()
    qtbot.waitUntil(button.popup.browser.hasFocus)
    button.set_content("Updated information", "Updated body")
    assert button.popup.isVisible() and button.isChecked()
    assert button.popup.browser.toPlainText() == "Updated information\n\nUpdated body"
    assert button.toolTip() == "Updated information"
    qtbot.keyClick(button.popup.browser, Qt.Key.Key_Escape)
    qtbot.waitUntil(lambda: button.popup.isHidden() and button.hasFocus())
    assert not button.isChecked()
    qtbot.keyClick(button, Qt.Key.Key_Return)
    qtbot.waitUntil(button.popup.isVisible)
    button.click()
    assert button.popup.isHidden() and not button.isChecked()


@pytest.mark.parametrize("title", ["Long information", "A very long heading " * 30, "C:/" + "unbroken" * 80])
def test_long_information_stays_on_screen_and_scrolls_without_resetting_on_same_content(qtbot, title):
    host = QWidget()
    qtbot.addWidget(host)
    text = "\n".join(f"Read-only explanation {number}: " + "abcdefgh" * 30 for number in range(300))
    button = InformationButton(host, title=title, text=text)
    QVBoxLayout(host).addWidget(button)
    available = host.screen().availableGeometry()
    host.resize(280, 80)
    host.move(available.right() - host.width(), available.bottom() - host.height())
    host.show()
    qtbot.waitExposed(host)
    button.click()
    qtbot.waitUntil(button.popup.isVisible)
    assert available.contains(button.popup.frameGeometry())
    scroll = button.popup.browser.verticalScrollBar()
    qtbot.waitUntil(lambda: scroll.maximum() > 0)
    assert button.popup.browser.horizontalScrollBar().maximum() == 0
    scroll.setValue(scroll.maximum() // 2)
    previous = scroll.value()
    button.set_content(title, text)
    assert scroll.value() == previous
    host.hide()
    assert button.popup.isHidden() and not button.isChecked()


def test_deleting_information_owner_destroys_popup(qtbot):
    host = QWidget()
    button = InformationButton(host, title="Information", text="Owned help")
    QVBoxLayout(host).addWidget(button)
    host.show()
    qtbot.waitExposed(host)
    button.click()
    popup = button.popup
    qtbot.waitUntil(popup.isVisible)
    host.deleteLater()
    qtbot.waitUntil(lambda: not isValid(popup))
