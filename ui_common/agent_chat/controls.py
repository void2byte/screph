"""Compact native controls for chat composers; selection stays with the owner."""
from __future__ import annotations

from PySide6.QtCore import QCoreApplication, QEvent, QPointF, QSize, Qt
from PySide6.QtGui import QPainter, QPen, QPolygonF
from PySide6.QtWidgets import (
    QComboBox, QMenu, QSizePolicy, QStyle, QStyleOptionComboBox,
    QStyledItemDelegate, QStylePainter, QToolButton, QToolTip, QVBoxLayout, QWidget, QWidgetAction,
)

from ui_common.icons import themed_icon


class ChatChoiceCombo(QComboBox):
    """An inline choice with the complete labels in its native popup."""

    def __init__(self, parent=None, *, compact_model=False):
        super().__init__(parent)
        self._compact_model = compact_model
        self.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self.setMinimumContentsLength(10)
        self.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Fixed)
        self.setStyleSheet(
            "QComboBox { border: 1px solid transparent; border-radius: 7px; "
            "padding: 4px 7px; background: transparent; }"
            "QComboBox:hover { background: palette(alternate-base); }"
            "QComboBox:focus { border-color: palette(highlight); }"
            "QComboBox::drop-down { border: none; width: 16px; }"
            "QComboBox::down-arrow { image: none; }"
        )
        # The native combo delegate can paint highlighted text over the normal
        # dark background. Use the item view's paired selection palette roles.
        self.setItemDelegate(QStyledItemDelegate(self))
        self.currentTextChanged.connect(self.updateGeometry)

    def display_text(self):
        text = self.currentText()
        return text.split(" · ", 1)[0] if self._compact_model else text

    def sizeHint(self):
        metrics = self.fontMetrics()
        width = min(metrics.horizontalAdvance(self.display_text()), metrics.horizontalAdvance("M" * 20))
        return self._size_for_text(width).expandedTo(self.minimumSizeHint())

    def minimumSizeHint(self):
        metrics = self.fontMetrics()
        width = min(metrics.horizontalAdvance(self.display_text()), metrics.horizontalAdvance("M" * 7))
        return self._size_for_text(width)

    def _size_for_text(self, width):
        option = QStyleOptionComboBox()
        self.initStyleOption(option)
        if not option.currentIcon.isNull():
            width += option.iconSize.width() + 4
        return self.style().sizeFromContents(QStyle.ContentsType.CT_ComboBox, option,
                                            QSize(width, self.fontMetrics().height()), self)

    def event(self, event):
        if event.type() == QEvent.Type.ToolTip:
            text = self.currentText()
            if self.toolTip() and self.toolTip() != text:
                text += "\n" + self.toolTip()
            QToolTip.showText(event.globalPos(), text, self)
            return True
        return super().event(event)

    def paintEvent(self, event):
        option = QStyleOptionComboBox()
        self.initStyleOption(option)
        rect = self.style().subControlRect(QStyle.ComplexControl.CC_ComboBox, option,
                                          QStyle.SubControl.SC_ComboBoxEditField, self)
        icon_width = option.iconSize.width() + 4 if not option.currentIcon.isNull() else 0
        option.currentText = self.fontMetrics().elidedText(
            self.display_text(), Qt.TextElideMode.ElideRight, max(0, rect.width() - icon_width))
        with QStylePainter(self) as painter:
            painter.drawComplexControl(QStyle.ComplexControl.CC_ComboBox, option)
            painter.drawControl(QStyle.ControlElement.CE_ComboBoxLabel, option)
            arrow = self.style().subControlRect(QStyle.ComplexControl.CC_ComboBox, option,
                                               QStyle.SubControl.SC_ComboBoxArrow, self).center()
            painter.setRenderHint(QPainter.RenderHint.Antialiasing)
            painter.setPen(QPen(option.palette.buttonText().color(), 1.2))
            half = self.fontMetrics().height() / 5
            painter.drawPolyline(QPolygonF([
                QPointF(arrow.x() - half, arrow.y() - half / 2),
                QPointF(arrow.x(), arrow.y() + half / 2),
                QPointF(arrow.x() + half, arrow.y() - half / 2),
            ]))


class ChatIconButton(QToolButton):
    """A quiet, keyboard-accessible action with a font-scaled vector glyph."""

    def __init__(self, glyph, parent=None):
        super().__init__(parent)
        self.setIcon(themed_icon(glyph))
        self.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonIconOnly)
        self.setAutoRaise(True)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)
        self.setStyleSheet(
            "QToolButton { border: 1px solid transparent; border-radius: 7px; "
            "padding: 4px; background: transparent; }"
            "QToolButton:hover, QToolButton:pressed, QToolButton:checked "
            "{ background: palette(alternate-base); }"
            "QToolButton:focus { border-color: palette(highlight); }"
            "QToolButton::menu-indicator { image: none; }"
        )
        self._sync_icon_size()

    def set_label(self, label, *, tooltip=None):
        self.setText(label)
        self.setAccessibleName(label)
        self.setToolTip(label if tooltip is None else tooltip)

    def _sync_icon_size(self):
        side = max(self.fontMetrics().height(), self.style().pixelMetric(QStyle.PixelMetric.PM_SmallIconSize))
        self.setIconSize(QSize(side, side))
        self.updateGeometry()

    def changeEvent(self, event):
        super().changeEvent(event)
        if event.type() in (QEvent.Type.FontChange, QEvent.Type.StyleChange):
            self._sync_icon_size()

    def sizeHint(self):
        side = max(self.fontMetrics().height(), self.iconSize().width()) + 14
        return QSize(side, side)

    def minimumSizeHint(self):
        return self.sizeHint()


class ChatSettingsButton(ChatIconButton):
    """The settings of the agents, in the row of a chat; in another colour when they need the person."""

    def __init__(self, parent=None):
        super().__init__("settings", parent)
        self.setObjectName("agentChatSettings")

    def set_problem(self, text):
        """``text``: why the agent cannot answer; "" when nothing is wrong."""
        self.setIcon(themed_icon("settings", "warning" if text else ""))
        label = QCoreApplication.translate("ChatSettingsButton", "Настройки агентов")
        self.set_label(label, tooltip="\n".join((label, text or QCoreApplication.translate(
            "ChatSettingsButton", "Агент Screph, подключение по MCP, модели и доступ"))))


class ChatMenuButton(ChatIconButton):
    def __init__(self, parent=None, *, glyph="plus"):
        super().__init__(glyph, parent)
        self.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        self.setMenu(QMenu(self))


class ChatOptionsMenu(QMenu):
    """Additional controls in a keyboard-accessible, dismissible popup."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.body = QWidget(self)
        self.content_layout = QVBoxLayout(self.body)
        self.content_layout.setContentsMargins(12, 10, 12, 10)
        self.content_layout.setSpacing(8)
        action = QWidgetAction(self)
        action.setDefaultWidget(self.body)
        self.addAction(action)
