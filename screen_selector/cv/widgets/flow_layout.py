"""Content-sized action rows shared by CV authoring surfaces."""
from PySide6.QtCore import QEvent, QPoint, QRect, QSize, Qt, QTimer
from PySide6.QtWidgets import QLayout, QWidgetItem
from shiboken6 import delete, isValid


def _delete_items(items):
    while items:
        item = items.pop()
        if isValid(item):
            delete(item)


class FlowLayout(QLayout):
    def __init__(self, parent=None, *, spacing=6):
        super().__init__(parent)
        self._items = []
        self.destroyed.connect(lambda *_args, items=self._items: _delete_items(items))
        self._reflow = QTimer(self)
        self._reflow.setSingleShot(True)
        self._reflow.timeout.connect(self._refresh_after_style_change)
        self.setContentsMargins(0, 0, 0, 0)
        self.setSpacing(spacing)

    def addItem(self, item):
        self._items.append(item)
        self.invalidate()

    def addWidget(self, widget):
        # Python-created items have a native destructor hook. A borrowed item
        # made by QLayout.addWidget can survive in the binding registry after
        # Qt deletes it, then alias a new widget allocated at the same address.
        self.addChildWidget(widget)
        widget.installEventFilter(self)
        self.addItem(QWidgetItem(widget))

    def removeWidget(self, widget):
        for index, item in enumerate(self._items):
            if item.widget() is widget:
                # QLayout.removeWidget invalidates a Python item before it
                # calls our takeAt virtual. Transfer and destroy it explicitly.
                delete(self.takeAt(index))
                return

    def eventFilter(self, watched, event):
        if event.type() in (QEvent.Type.LanguageChange, QEvent.Type.FontChange, QEvent.Type.StyleChange):
            # The application's translation/theme pass changes many children.
            # Reflow once after that pass, even when the nested layout's outer
            # rectangle stayed unchanged and Qt omitted another setGeometry.
            self._reflow.start(0)
        return super().eventFilter(watched, event)

    def _refresh_after_style_change(self):
        self.invalidate()
        parent = self.parentWidget()
        root = parent.layout() if parent is not None else None
        if root is not None:
            root.invalidate()
            root.activate()
        rect = self.geometry()
        if rect.isValid():
            self._arrange(rect, apply=True)

    def count(self):
        return len(self._items)

    def itemAt(self, index):
        return self._items[index] if 0 <= index < len(self._items) else None

    def takeAt(self, index):
        item = self._items.pop(index) if 0 <= index < len(self._items) else None
        if item is not None and item.widget() is not None:
            item.widget().removeEventFilter(self)
        self.invalidate()
        return item

    def expandingDirections(self):
        return Qt.Orientation.Horizontal

    def hasHeightForWidth(self):
        return True

    def heightForWidth(self, width):
        return self._arrange(QRect(0, 0, width, 0), apply=False)

    def minimumSize(self):
        size = QSize()
        for item in self._items:
            if not item.isEmpty():
                size = size.expandedTo(item.minimumSize())
        margins = self.contentsMargins()
        return size + QSize(margins.left() + margins.right(), margins.top() + margins.bottom())

    def sizeHint(self):
        return self.minimumSize()

    def setGeometry(self, rect):
        super().setGeometry(rect)
        self._arrange(rect, apply=True)

    def _arrange(self, rect, *, apply):
        margins = self.contentsMargins()
        area = rect.marginsRemoved(margins)
        x, y, row_height = area.x(), area.y(), 0
        for item in self._items:
            if item.isEmpty():
                continue
            size = item.sizeHint().expandedTo(item.minimumSize())
            if row_height and x + size.width() > area.right() + 1:
                x, y, row_height = area.x(), y + row_height + self.spacing(), 0
            if apply:
                item.setGeometry(QRect(QPoint(x, y), size))
            x += size.width() + self.spacing()
            row_height = max(row_height, size.height())
        return y + row_height - rect.y() + margins.bottom()
