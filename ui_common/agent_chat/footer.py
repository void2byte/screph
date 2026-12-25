"""Two groups that share a footer row or wrap at their useful content width."""
from PySide6.QtCore import QRect, QSize, Qt
from PySide6.QtWidgets import QHBoxLayout, QLayout


class ChatFooterLayout(QLayout):
    def __init__(self):
        super().__init__()
        self.setContentsMargins(0, 0, 0, 0)
        self.setSpacing(6)
        self._items = []
        self.leading = QHBoxLayout()
        self.trailing = QHBoxLayout()
        for group in (self.leading, self.trailing):
            group.setContentsMargins(0, 0, 0, 0)
            group.setSpacing(4)
            group.setProperty("screph_keep_spread_row", True)
            self.addChildLayout(group)
            self.addItem(group)

    def addItem(self, item):
        self._items.append(item)
        self.invalidate()

    def count(self):
        return len(self._items)

    def itemAt(self, index):
        return self._items[index] if 0 <= index < len(self._items) else None

    def takeAt(self, index):
        return self._items.pop(index) if 0 <= index < len(self._items) else None

    def expandingDirections(self):
        return Qt.Orientation.Horizontal

    def hasHeightForWidth(self):
        return True

    def sizeHint(self):
        left, right = self.leading.sizeHint(), self.trailing.sizeHint()
        return QSize(left.width() + self.spacing() + right.width(), max(left.height(), right.height()))

    def minimumSize(self):
        left, right = self.leading.minimumSize(), self.trailing.minimumSize()
        return QSize(max(left.width(), right.width()), max(left.height(), right.height()))

    def heightForWidth(self, width):
        left, right = self.leading.sizeHint(), self.trailing.sizeHint()
        if width < left.width() + self.spacing() + right.width():
            return left.height() + self.spacing() + right.height()
        return max(left.height(), right.height())

    def setGeometry(self, rect):
        super().setGeometry(rect)
        left, right = self.leading.sizeHint(), self.trailing.sizeHint()
        wrapped = rect.width() < left.width() + self.spacing() + right.width()
        left_width = min(left.width(), rect.width())
        right_width = min(right.width(), rect.width())
        row_height = max(left.height(), right.height())
        self.leading.setGeometry(QRect(rect.x(), rect.y(), left_width,
                                       left.height() if wrapped else row_height))
        right_y = rect.y() + left.height() + self.spacing() if wrapped else rect.y()
        self.trailing.setGeometry(QRect(rect.right() - right_width + 1, right_y, right_width,
                                        right.height() if wrapped else row_height))
