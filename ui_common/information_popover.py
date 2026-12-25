"""Keyboard-accessible, screen-bounded plain-text help owned by its info button."""

from __future__ import annotations

from math import ceil

from PySide6.QtCore import QEvent, QPoint, QSignalBlocker, Qt, QTimer, Signal
from PySide6.QtGui import QTextOption
from PySide6.QtWidgets import QFrame, QStyle, QTextBrowser, QToolButton, QVBoxLayout
from shiboken6 import isValid

from .compact_icons import set_compact_icon


class _InformationPopup(QFrame):
    closed = Signal()

    def __init__(self, button):
        super().__init__(button, Qt.WindowType.Popup | Qt.WindowType.FramelessWindowHint)
        self.setObjectName("informationPopup")
        self.setFrameShape(QFrame.Shape.StyledPanel)
        layout = QVBoxLayout(self)
        self.browser = QTextBrowser(self)
        self.browser.setObjectName("informationText")
        self.browser.setReadOnly(True)
        self.browser.setOpenLinks(False)
        self.browser.setOpenExternalLinks(False)
        self.browser.setWordWrapMode(QTextOption.WrapMode.WrapAtWordBoundaryOrAnywhere)
        self.browser.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.browser.installEventFilter(self)
        layout.addWidget(self.browser, 1)

    def eventFilter(self, watched, event):
        if event.type() == QEvent.Type.KeyPress and event.key() == Qt.Key.Key_Escape:
            self._close_with_focus()
            return True
        return super().eventFilter(watched, event)

    def keyPressEvent(self, event):
        if event.key() == Qt.Key.Key_Escape:
            self._close_with_focus()
            event.accept()
        else:
            super().keyPressEvent(event)

    def _close_with_focus(self):
        self.hide()
        button = self.parentWidget()
        if button is not None and isValid(button) and button.isVisible() and button.isEnabled():
            # Native popup deactivation can restore focus after this key event.
            # Request it after that restoration, with the button as Qt context.
            QTimer.singleShot(0, button, button._restore_focus)

    def mousePressEvent(self, event):
        button = self.parentWidget()
        if (event.button() == Qt.MouseButton.LeftButton
                and not self.rect().contains(event.position().toPoint())
                and button.rect().contains(button.mapFromGlobal(event.globalPosition().toPoint()))):
            self.setAttribute(Qt.WidgetAttribute.WA_NoMouseReplay)
        super().mousePressEvent(event)

    def hideEvent(self, event):
        super().hideEvent(event)
        self.closed.emit()


class InformationButton(QToolButton):
    """Show explanatory text without hiding the owner's controls or status.

    Consumers translate their title and body, then call set_content on their
    existing retranslation path. That operation preserves disclosure state.
    """

    def __init__(self, parent=None, *, title: str = "", text: str = ""):
        super().__init__(parent)
        self.setCheckable(True)
        self.setAutoRaise(True)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.popup = _InformationPopup(self)
        self.popup.closed.connect(self._popup_closed)
        self.clicked.connect(self._toggle_popup)
        self.set_content(title, text)

    def set_content(self, title: str, text: str) -> None:
        set_compact_icon(self, title, glyph="info")
        # One wrapped document keeps even an unbroken heading/path readable
        # within the same bounded viewport and scrollbar as its explanation.
        content = f"{title}\n\n{text}" if title else text
        changed = self.popup.browser.toPlainText() != content
        if changed:
            self.popup.browser.setPlainText(content)
        self.popup.setAccessibleName(title)
        if changed and self.popup.isVisible():
            self._position_popup()

    def _toggle_popup(self, checked: bool) -> None:
        if not checked:
            self.popup.hide()
            return
        self._position_popup()
        self.popup.show()
        self.popup.browser.setFocus(Qt.FocusReason.PopupFocusReason)

    def _position_popup(self) -> None:
        available = self.screen().availableGeometry()
        self.popup.ensurePolished()
        layout = self.popup.layout()
        margins = layout.contentsMargins()
        frame = self.popup.frameWidth() * 2
        horizontal_chrome = margins.left() + margins.right() + frame
        # A reading line is a preferred size, never a minimum or text limit.
        reading_width = self.fontMetrics().averageCharWidth() * 60
        width = min(max(self.popup.minimumSizeHint().width(), reading_width + horizontal_chrome), available.width())
        content_width = width - horizontal_chrome
        browser = self.popup.browser
        browser_margins = browser.contentsMargins()
        browser_frame = browser.frameWidth() * 2
        scrollbar_width = browser.style().pixelMetric(QStyle.PixelMetric.PM_ScrollBarExtent, None, browser)
        # Reserve the vertical scrollbar before measuring so its appearance
        # cannot introduce extra wrapping beyond the requested popup height.
        document_width = content_width - browser_margins.left() - browser_margins.right() - browser_frame - scrollbar_width
        # QTextEdit controls its live document's width from the viewport. In a
        # hidden popup that viewport can still be narrow, so measuring the live
        # document can unexpectedly reflow it and request a screen-high popup.
        # A detached clone retains the document's font, margins and wrap mode,
        # without the browser changing its width during layout measurement.
        measurement = browser.document().clone()
        measurement.setTextWidth(max(1, document_width))
        text_height = ceil(measurement.size().height())
        browser_height = max(text_height + browser_frame + browser_margins.top() + browser_margins.bottom(),
                             browser.minimumSizeHint().height())
        height = browser_height + margins.top() + margins.bottom() + frame
        self.popup.resize(width, min(height, available.height()))
        anchor = self.mapToGlobal(QPoint(0, self.height()))
        top = anchor.y()
        if top + self.popup.height() > available.bottom() + 1:
            top = self.mapToGlobal(QPoint(0, 0)).y() - self.popup.height()
        left = max(available.left(), min(anchor.x(), available.right() - self.popup.width() + 1))
        top = max(available.top(), min(top, available.bottom() - self.popup.height() + 1))
        self.popup.move(left, top)

    def _popup_closed(self) -> None:
        if not isValid(self):
            return
        with QSignalBlocker(self):
            self.setChecked(False)

    def _restore_focus(self) -> None:
        if self.isVisible() and self.isEnabled():
            self.window().activateWindow()
            self.setFocus(Qt.FocusReason.PopupFocusReason)

    def keyPressEvent(self, event):
        if event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
            self.click()
            event.accept()
        else:
            super().keyPressEvent(event)

    def hideEvent(self, event):
        popup = getattr(self, "popup", None)
        if popup is not None and isValid(popup):
            popup.hide()
        super().hideEvent(event)
