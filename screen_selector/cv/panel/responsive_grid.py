"""Content-sized configuration blocks in the original ROI working column."""
from PySide6.QtCore import QEvent, Qt, QTimer
from PySide6.QtWidgets import QGridLayout, QSizePolicy, QWidget
from shiboken6 import isValid


class ResponsiveWidgetGrid(QWidget):
    SPACING = 8

    def __init__(self, widgets, parent=None):
        super().__init__(parent)
        self._widgets = tuple(widgets)
        self._placed = None
        self.grid_layout = QGridLayout(self)
        self.grid_layout.setContentsMargins(0, 0, 0, 0)
        self.grid_layout.setSpacing(self.SPACING)
        self._reflow = QTimer(self)
        self._reflow.setSingleShot(True)
        self._reflow.timeout.connect(self._relayout)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred)
        for widget in self._widgets:
            self.grid_layout.addWidget(widget)
            widget.installEventFilter(self)
        self._relayout()

    def eventFilter(self, watched, event):
        # Child teardown can deliver borrowed wrappers after their native
        # lifetime ends. Do not call event.type(), start a timer or forward
        # through QObject until the wrappers and this observer are live.
        if not isinstance(watched, QWidget) or not isValid(watched):
            return False
        if not isinstance(event, QEvent) or not isValid(event):
            return False
        if not isValid(self) or not isValid(self._reflow):
            return False
        if not any(watched is widget for widget in self._widgets):
            return False
        if event.type() in (QEvent.Type.ShowToParent, QEvent.Type.HideToParent,
                            QEvent.Type.LayoutRequest, QEvent.Type.FontChange):
            self._reflow.start(0)
        return False

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._relayout()

    def _relayout(self):
        if not isValid(self) or not isValid(self.grid_layout):
            return
        # A queued reflow may outlive an individually removed child. QWidget
        # ownership removes it from Qt's layout, but not from our Python tuple.
        live_widgets = tuple(widget for widget in self._widgets if isValid(widget))
        if len(live_widgets) != len(self._widgets):
            self._widgets = live_widgets
            self._placed = None
        visible = tuple(widget for widget in self._widgets if not widget.isHidden())
        minimum = max((max(widget.minimumSizeHint().width(), widget.minimumWidth())
                       for widget in visible), default=1)
        columns = max(1, min(len(visible), (self.width() + self.SPACING) // (minimum + self.SPACING)))
        placement = (visible, columns)
        if placement == self._placed:
            return
        for widget in self._widgets:
            self.grid_layout.removeWidget(widget)
        for column in range(len(self._widgets)):
            self.grid_layout.setColumnStretch(column, 0)
        for index, widget in enumerate(visible):
            row, column = divmod(index, columns)
            self.grid_layout.addWidget(widget, row, column, Qt.AlignmentFlag.AlignTop)
        for column in range(columns):
            self.grid_layout.setColumnStretch(column, 1)
        self._placed = placement
        self.updateGeometry()
