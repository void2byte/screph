"""Explicit inspection of the current preview cannot retain obsolete pixels."""

import pytest
from PySide6.QtCore import QCoreApplication, QEvent, QPoint, Qt
from PySide6.QtGui import QColor, QImage, QPixmap
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QHBoxLayout, QVBoxLayout, QWidget
from shiboken6 import isValid

from screen_selector.cv.widgets.preview_popup import PreviewPopup, PreviewPopupButton
from screen_selector.cv.widgets.result_preview_label import ResultPreviewLabel


@pytest.fixture
def preview(qtbot):
    owner = QWidget()
    qtbot.addWidget(owner)
    layout = QVBoxLayout(owner)
    label = ResultPreviewLabel(owner)
    button = label.create_popup_button(owner)
    row = QHBoxLayout()
    row.addStretch(1)
    row.addWidget(button)
    layout.addLayout(row)
    layout.addWidget(label, 1)
    owner.resize(320, 180)
    owner.show()
    qtbot.waitExposed(owner)
    image = QImage(37, 21, QImage.Format.Format_RGBA8888)
    image.fill(QColor(17, 34, 51, 128))
    image.setPixelColor(2, 3, QColor(190, 90, 40, 77))
    label.setPixmap(QPixmap.fromImage(image))
    return owner, label, button


def test_expand_is_click_only_and_displays_exact_detached_preview(preview, qtbot):
    _owner, label, button = preview
    qtbot.mouseMove(button)
    assert label._preview_popup is None
    qtbot.mouseClick(button, Qt.MouseButton.LeftButton)
    popup = label._preview_popup
    assert popup.isVisible()
    assert popup.windowFlags() & Qt.WindowType.Popup
    assert popup.objectName() == "cvPreviewPopup"
    assert popup.viewer.objectName() == "cvPreviewPopupImage"
    snapshot = label.pixmap().toImage()
    assert popup.viewer.image == snapshot
    returned = popup.viewer.image
    returned.fill(QColor("red"))
    assert popup.viewer.image == snapshot
    assert popup.viewer.viewport().height() > label.height()
    qtbot.mouseClick(popup.close_button, Qt.MouseButton.LeftButton)
    qtbot.waitUntil(lambda: not isValid(popup) or not popup.isVisible())


@pytest.mark.parametrize("event", ("escape", "deactivate", "outside"))
def test_popup_closes_on_escape_or_window_focus_loss(preview, qtbot, event):
    owner, label, _button = preview
    popup = label.show_large_preview()
    if event == "escape":
        qtbot.keyClick(popup.viewer, Qt.Key.Key_Escape)
    elif event == "deactivate":
        QApplication.sendEvent(popup, QEvent(QEvent.Type.WindowDeactivate))
    else:
        QTest.mouseClick(owner.windowHandle(), Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, QPoint(1, 1))
    qtbot.waitUntil(lambda: not isValid(popup) or not popup.isVisible())


@pytest.mark.parametrize("replace", ("pixmap", "text", "clear"))
def test_replacing_preview_closes_snapshot_and_updates_button(preview, qtbot, replace):
    _owner, label, button = preview
    popup = label.show_large_preview()
    if replace == "pixmap":
        image = QImage(5, 7, QImage.Format.Format_RGB32)
        image.fill(QColor("blue"))
        label.setPixmap(QPixmap.fromImage(image))
    elif replace == "text":
        label.setText("No visual result")
    else:
        label.clear()
    assert label._preview_popup is None
    qtbot.waitUntil(lambda: not isValid(popup) or not popup.isVisible())
    assert button.isEnabled() is (replace == "pixmap")
    if replace != "pixmap":
        assert label.show_large_preview() is None


def test_popup_and_expand_button_retranslate_live(preview, monkeypatch):
    _owner, label, button = preview
    popup = label.show_large_preview()
    monkeypatch.setattr(PreviewPopup, "tr", lambda _self, text: "translated:" + text)
    monkeypatch.setattr(PreviewPopupButton, "tr", lambda _self, text: "translated:" + text)
    QApplication.sendEvent(popup, QEvent(QEvent.Type.LanguageChange))
    QApplication.sendEvent(button, QEvent(QEvent.Type.LanguageChange))
    assert popup.title_label.text().startswith("translated:")
    assert popup.close_button.accessibleName().startswith("translated:")
    assert button.accessibleName().startswith("translated:")
    assert button.toolTip() == button.accessibleName()


def test_deleted_expand_button_disconnects_from_live_preview(preview):
    _owner, label, button = preview
    button.deleteLater()
    QCoreApplication.sendPostedEvents(button, QEvent.Type.DeferredDelete)
    assert not isValid(button)
    label.setPixmap(QPixmap.fromImage(QImage(5, 7, QImage.Format.Format_RGB32)))
    label.clear()
