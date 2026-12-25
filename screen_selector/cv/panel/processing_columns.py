"""Keep processing and its result usable in docked and floating CV panels."""
from PySide6.QtCore import QEvent, Qt, Signal
from PySide6.QtWidgets import QSplitter


class ProcessingColumns(QSplitter):
    userLayoutChanged = Signal()

    def __init__(self, parent=None):
        super().__init__(Qt.Orientation.Horizontal, parent)
        self._viewport = None
        self._horizontal_sizes = [2, 1]
        self._arrangement = "auto"
        self._initial_sizes_pending = True
        self.splitterMoved.connect(self._remember_user_sizes)

    def arrangement(self):
        return self._arrangement

    def set_arrangement(self, arrangement):
        if arrangement not in {"auto", "columns", "stacked"}:
            raise ValueError(f"Unknown ROI arrangement: {arrangement}")
        self._arrangement = arrangement
        self._adapt(self._viewport.width() if self._viewport is not None else self.width())

    def column_sizes(self):
        return list(self._horizontal_sizes)

    def set_column_sizes(self, sizes):
        self._horizontal_sizes = list(sizes)
        if self.orientation() == Qt.Orientation.Horizontal:
            self._apply_column_sizes()

    def _remember_user_sizes(self, *_args):
        if self.orientation() == Qt.Orientation.Horizontal:
            sizes = self.sizes()
            if all(size > 0 for size in sizes):
                self._horizontal_sizes = sizes
                self.userLayoutChanged.emit()

    def _apply_column_sizes(self):
        available = max(1, self.width() - self.handleWidth())
        total = sum(self._horizontal_sizes)
        self.setSizes([max(1, round(available * size / total)) for size in self._horizontal_sizes])

    def showEvent(self, event):
        super().showEvent(event)
        if self._initial_sizes_pending:
            self._initial_sizes_pending = False
            if self.orientation() == Qt.Orientation.Horizontal:
                self._apply_column_sizes()

    def follow_viewport(self, viewport):
        if self._viewport is not None:
            self._viewport.removeEventFilter(self)
        self._viewport = viewport
        viewport.installEventFilter(self)
        self._adapt(viewport.width())

    def eventFilter(self, watched, event):
        if watched is self._viewport and event.type() in (QEvent.Type.Resize, QEvent.Type.Show):
            self._adapt(watched.width())
        return super().eventFilter(watched, event)

    def _adapt(self, width):
        if self.count() != 2:
            return
        # Decide from the viewport before a horizontal minimum can widen the
        # entire scroll page. Each column keeps its content-derived minimum.
        required = sum(max(self.widget(i).minimumWidth(), self.widget(i).minimumSizeHint().width())
                       for i in range(2)) + self.handleWidth()
        root = self.parentWidget().parentWidget().layout()
        margins = root.contentsMargins()
        required += margins.left() + margins.right()
        horizontal = self._arrangement == "columns" or (self._arrangement == "auto" and width >= required)
        orientation = Qt.Orientation.Horizontal if horizontal else Qt.Orientation.Vertical
        if self.orientation() == orientation:
            return
        self.setOrientation(orientation)
        if orientation == Qt.Orientation.Horizontal:
            self._apply_column_sizes()
        else:
            self.setSizes([self.widget(i).sizeHint().height() for i in range(2)])
        self.updateGeometry()
