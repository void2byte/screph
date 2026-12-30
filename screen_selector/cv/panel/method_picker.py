"""Operation picker with a persistent, independently clickable add column."""

from PySide6.QtCore import QEvent, QObject, QRect, QSignalBlocker, QSize, Qt, QTimer, Signal
from PySide6.QtGui import QCursor, QKeyEvent
from PySide6.QtWidgets import (
    QApplication, QComboBox, QListView, QStyle, QStyledItemDelegate, QStyleOptionComboBox,
    QStyleOptionViewItem, QStylePainter, QToolTip, QWidget,
)
from shiboken6 import isValid

from ui_common.widget_events import watch_widget_events

from .constants import GROUP_LABEL_ROLE, GROUP_ROLE, HEADER_ROLE, MODE_KEY_ROLE, UI_MODE_NO_PROCESSING


ADD_DISABLED_REASON_ROLE = Qt.ItemDataRole.UserRole + 3


class _PopupKeys(QObject):
    """Consume picker commands before QComboBox's private popup key filter."""

    def eventFilter(self, watched, event):
        if not isinstance(watched, QWidget) or not isValid(watched):
            return False
        if not isinstance(event, QKeyEvent) or not isValid(event) or not isValid(self):
            return False
        if event.type() not in (QEvent.Type.ShortcutOverride, QEvent.Type.KeyPress, QEvent.Type.KeyRelease):
            return False
        picker = self.parent()
        if picker is None or not isValid(picker):
            return False
        view = picker.view()
        if not isValid(view):
            return False
        if watched not in (view, view.viewport(), view.window()):
            return False
        return picker.handle_popup_key(event)


class MethodPickerDelegate(QStyledItemDelegate):
    def add_rect(self, rect: QRect) -> QRect:
        width = max(28, self.parent().fontMetrics().height() + 12)
        return QRect(rect.right() - width + 1, rect.top(), width, rect.height())

    @staticmethod
    def has_add(index) -> bool:
        return bool(index.data(MODE_KEY_ROLE)) and not index.data(HEADER_ROLE) and (
            index.data(MODE_KEY_ROLE) != UI_MODE_NO_PROCESSING
        )

    def paint(self, painter, option, index):
        body = QStyleOptionViewItem(option)
        if self.has_add(index):
            button = self.add_rect(option.rect)
            body.rect.setRight(button.left() - 4)
        super().paint(painter, body, index)
        if self.has_add(index):
            painter.save()
            disabled = bool(index.data(ADD_DISABLED_REASON_ROLE)) or not (
                index.flags() & Qt.ItemFlag.ItemIsEnabled
            )
            palette = option.palette
            role = palette.ColorRole.PlaceholderText if disabled else palette.ColorRole.Text
            if not disabled and option.state & QStyle.StateFlag.State_Selected:
                painter.fillRect(button, palette.highlight())
                role = palette.ColorRole.HighlightedText
            painter.setPen(palette.color(role))
            painter.drawText(button, Qt.AlignmentFlag.AlignCenter, "+")
            painter.restore()

    def sizeHint(self, option, index):
        size = super().sizeHint(option, index)
        return QSize(size.width() + 36, max(size.height(), self.parent().fontMetrics().height() + 10))


class MethodPicker(QComboBox):
    addRequested = Signal(str)
    popupOpened = Signal()
    allows_no_processing = True

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("cvMethodPicker")
        self.setView(QListView(self))
        self.setItemDelegate(MethodPickerDelegate(self))
        self.setMaxVisibleItems(18)
        self.view().setMouseTracking(True)
        self.view().viewport().installEventFilter(self)
        self.view().installEventFilter(self)
        self._pressed_add = ""
        self._pressed_method = ""
        self._pointer_entered = False
        self._summary = ""
        self._expanded_groups: set[str] = set()
        self._leave_timer = QTimer(self)
        self._leave_timer.setSingleShot(True)
        self._leave_timer.timeout.connect(self._close_if_pointer_left)
        self._popup_keys = _PopupKeys(self)
        watch_widget_events(
            QApplication.instance(), self._popup_keys,
            QEvent.Type.ShortcutOverride, QEvent.Type.KeyPress, QEvent.Type.KeyRelease,
        )
        self.retranslate_ui()

    def retranslate_ui(self):
        self.setAccessibleName(self.tr("Выбрать операцию или добавить шаг"))
        self.setToolTip(self.tr(
            "Выберите операцию для одиночной обработки или замены выделенного блока. "
            "Нажимайте +, чтобы добавлять шаги. "
            "Список закроется, когда указатель выйдет за его границы. "
            "С клавиатуры: + добавляет шаг, Enter выбирает операцию, Escape закрывает список."
        ))

    def set_summary(self, text: str):
        self._summary = text
        self.update()

    def paintEvent(self, event):
        with QStylePainter(self) as painter:
            option = QStyleOptionComboBox()
            self.initStyleOption(option)
            if self._summary:
                option.currentText = self._summary
            painter.drawComplexControl(QStyle.ComplexControl.CC_ComboBox, option)
            painter.drawControl(QStyle.ControlElement.CE_ComboBoxLabel, option)

    def is_group_expanded(self, group: str) -> bool:
        return group in self._expanded_groups

    def set_group_expanded(self, group: str, expanded: bool) -> None:
        if expanded:
            self._expanded_groups.add(group)
        else:
            self._expanded_groups.discard(group)
        self.apply_group_visibility()
        if self.view().window().isVisible():
            # Re-run the popup geometry so the list height follows the group.
            super().showPopup()

    def toggle_group(self, group: str) -> None:
        self.set_group_expanded(group, not self.is_group_expanded(group))

    def apply_group_visibility(self) -> None:
        """Hide rows of collapsed groups; the current operation stays visible."""
        model, view, current = self.model(), self.view(), self.currentIndex()
        for row in range(model.rowCount()):
            index = model.index(row, 0)
            group = str(index.data(GROUP_ROLE) or "")
            if not group:
                view.setRowHidden(row, False)
                continue
            expanded = group in self._expanded_groups
            if index.data(HEADER_ROLE):
                marker = "▾" if expanded else "▸"
                model.setData(index, f"{marker} {index.data(GROUP_LABEL_ROLE)}", Qt.ItemDataRole.DisplayRole)
                model.setData(index, self.tr("Щёлкните, чтобы развернуть или свернуть группу"),
                              Qt.ItemDataRole.ToolTipRole)
                view.setRowHidden(row, False)
            else:
                view.setRowHidden(row, not expanded and row != current)

    def showPopup(self):
        self.apply_group_visibility()
        self.popupOpened.emit()
        self._pointer_entered = False
        self._pressed_add = ""
        self._pressed_method = ""
        super().showPopup()
        self.view().window().installEventFilter(self)
        self._pointer_entered = self.view().window().frameGeometry().contains(QCursor.pos())

    def hidePopup(self):
        self._leave_timer.stop()
        self._pressed_add = ""
        self._pressed_method = ""
        super().hidePopup()

    def _close_if_pointer_left(self):
        popup = self.view().window()
        if popup.isVisible() and self._pointer_entered and not popup.frameGeometry().contains(QCursor.pos()):
            self.hidePopup()

    def _request_add(self, index):
        reason = index.data(ADD_DISABLED_REASON_ROLE)
        if reason:
            QToolTip.showText(QCursor.pos(), str(reason), self.view())
        elif index.flags() & Qt.ItemFlag.ItemIsEnabled and self.itemDelegate().has_add(index):
            self.addRequested.emit(str(index.data(MODE_KEY_ROLE)))

    def _request_method(self, index):
        if (index.isValid() and index.data(MODE_KEY_ROLE)
                and index.flags() & Qt.ItemFlag.ItemIsEnabled):
            # The controller commits a single selection or confirms a block
            # replacement. Do not publish currentIndexChanged before that.
            self.hidePopup()
            self.activated.emit(index.row())
            self.textActivated.emit(self.itemText(index.row()))

    def _navigate_to_method(self, event, handler):
        previous = self.currentIndex()
        with QSignalBlocker(self):
            handler(event)
            requested = self.currentIndex()
            self.setCurrentIndex(previous)
        if requested != previous:
            self._request_method(self.model().index(requested, 0))

    def keyPressEvent(self, event):
        navigation = event.key() in (
            Qt.Key.Key_Up, Qt.Key.Key_Down, Qt.Key.Key_Home, Qt.Key.Key_End,
            Qt.Key.Key_PageUp, Qt.Key.Key_PageDown,
        ) or bool(event.text().strip())
        if navigation and not event.modifiers() & (Qt.KeyboardModifier.AltModifier | Qt.KeyboardModifier.ControlModifier):
            self._navigate_to_method(event, super().keyPressEvent)
        else:
            super().keyPressEvent(event)

    def wheelEvent(self, event):
        self._navigate_to_method(event, super().wheelEvent)

    def handle_popup_key(self, event):
        if event.type() == QEvent.Type.ShortcutOverride and event.key() in (
            Qt.Key.Key_Plus, Qt.Key.Key_Insert, Qt.Key.Key_Return, Qt.Key.Key_Enter,
        ):
            # Qt's private combo popup activates Enter during ShortcutOverride,
            # before the normal key press. Claim it without committing a row.
            event.accept()
            return True
        if event.key() in (Qt.Key.Key_Plus, Qt.Key.Key_Insert):
            if event.type() == QEvent.Type.KeyPress:
                self._request_add(self.view().currentIndex())
            return True
        if event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
            if event.type() == QEvent.Type.KeyPress:
                self._request_method(self.view().currentIndex())
            return True
        return False

    def eventFilter(self, watched, event):
        kind = event.type()
        if kind in (QEvent.Type.Enter, QEvent.Type.MouseMove):
            self._pointer_entered = True
        elif kind == QEvent.Type.Leave:
            self._leave_timer.start(0)
        if watched == self.view().viewport() and kind in (
            QEvent.Type.MouseButtonPress, QEvent.Type.MouseButtonRelease, QEvent.Type.ToolTip,
        ):
            position = event.pos() if kind == QEvent.Type.ToolTip else event.position().toPoint()
            index = self.view().indexAt(position)
            group = str(index.data(GROUP_ROLE) or "") if index.isValid() and index.data(HEADER_ROLE) else ""
            if group and kind != QEvent.Type.ToolTip:
                if (kind == QEvent.Type.MouseButtonRelease
                        and event.button() == Qt.MouseButton.LeftButton):
                    self.toggle_group(group)
                return True
            if index.isValid() and self.itemDelegate().has_add(index):
                rect = self.itemDelegate().add_rect(self.view().visualRect(index))
                if rect.contains(position):
                    if kind == QEvent.Type.ToolTip:
                        text = index.data(ADD_DISABLED_REASON_ROLE) or self.tr("Добавить шаг: {operation}").format(
                            operation=index.data(Qt.ItemDataRole.DisplayRole)
                        )
                        QToolTip.showText(event.globalPos(), text, self.view())
                        return True
                    if event.button() == Qt.MouseButton.LeftButton:
                        key = str(index.data(MODE_KEY_ROLE))
                        if kind == QEvent.Type.MouseButtonPress:
                            self._pressed_add = key
                        elif self._pressed_add == key:
                            self._pressed_add = ""
                            self._request_add(index)
                        return True
            if kind == QEvent.Type.MouseButtonRelease and self._pressed_add:
                self._pressed_add = ""
                return True
            if (kind != QEvent.Type.ToolTip and index.isValid()
                    and index.flags() & Qt.ItemFlag.ItemIsEnabled
                    and event.button() == Qt.MouseButton.LeftButton):
                key = str(index.data(MODE_KEY_ROLE) or "")
                if kind == QEvent.Type.MouseButtonPress:
                    self._pressed_method = key
                    self.view().setCurrentIndex(index)
                elif key and self._pressed_method == key:
                    self._pressed_method = ""
                    self._request_method(index)
                return True
        return super().eventFilter(watched, event)
