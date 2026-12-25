"""Optional presentation of an ROI block, independent of its layout position."""
from PySide6.QtCore import QEvent, Qt, Signal
from PySide6.QtWidgets import QGroupBox, QHBoxLayout, QSizePolicy, QToolButton, QVBoxLayout, QWidget


class PanelBlock(QWidget):
    displayModeChanged = Signal(str)

    def __init__(self, title, help_button=None, parent=None, *, framed=True):
        super().__init__(parent)
        self._display_mode = "open"
        self._available = True
        self._extension_allowed = True
        self._plugin_allowed = True
        self._followed_content = None
        self._title = title
        self._header_actions = None
        self._header_widget = None
        self._toggle = QToolButton(self)
        self._toggle.setArrowType(Qt.ArrowType.RightArrow)
        self._toggle.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
        self._toggle.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self._toggle.clicked.connect(lambda: self.set_display_mode("open"))
        self._body = QGroupBox(self) if framed else QWidget(self)
        self._body_layout = QVBoxLayout(self._body)
        self._body_layout.setContentsMargins(*(6, 6, 6, 6) if framed else (0, 0, 0, 0))
        self._body_layout.setSpacing(4)
        self._content = QWidget(self._body)
        if help_button is not None:
            help_row = QHBoxLayout()
            help_row.addStretch(1)
            help_row.addWidget(help_button)
            self._body_layout.addLayout(help_row)
            self._header_actions = help_row
        self._body_layout.addWidget(self._content)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)
        layout.addWidget(self._toggle)
        layout.addWidget(self._body)
        self.setTitle(title)
        self._toggle.hide()

    def set_header_widget(self, widget):
        """Place an action beside the existing contextual help control."""
        if self._header_widget is not None:
            raise RuntimeError("Panel block header widget is already set")
        if self._header_actions is None:
            row = QHBoxLayout()
            row.addStretch(1)
            self._body_layout.insertLayout(0, row)
            self._header_actions = row
        self._header_actions.insertWidget(1, widget)
        self._header_widget = widget

    def setTitle(self, title):
        self._title = title
        self._toggle.setText(title)
        self._toggle.setAccessibleName(title)
        self.setAccessibleName(title)
        if isinstance(self._body, QGroupBox):
            self._body.setTitle(title)

    def title(self):
        return self._title

    def setContentLayout(self, layout):
        self._content.setLayout(layout)

    def setContent(self, widget, *, follow_visibility=False):
        layout = QVBoxLayout()
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)
        layout.addWidget(widget)
        self.setContentLayout(layout)
        if follow_visibility:
            self._followed_content = widget
            widget.installEventFilter(self)
            self.set_available(not widget.isHidden())

    def eventFilter(self, watched, event):
        if watched is self._followed_content and event.type() in (
            QEvent.Type.ShowToParent, QEvent.Type.HideToParent,
        ):
            self.set_available(not watched.isHidden())
        return super().eventFilter(watched, event)

    def set_available(self, available):
        self._available = bool(available)
        self._apply_display()

    def is_available(self):
        return self._available

    def set_extension_allowed(self, allowed):
        """Reversible plugin overlay, independent of eligibility and saved layout."""
        self._extension_allowed = bool(allowed)
        self._apply_display()

    def display_mode(self):
        return self._display_mode

    def set_plugin_allowed(self, allowed):
        """Workspace presentation gate, independently composed with mode policy."""
        self._plugin_allowed = bool(allowed)
        self._apply_display()

    def set_display_mode(self, mode):
        if mode not in {"open", "collapsed", "hidden"}:
            raise ValueError(f"Unknown ROI block display mode: {mode}")
        if mode == self._display_mode:
            return
        self._display_mode = mode
        self._apply_display()
        self.displayModeChanged.emit(mode)

    def _apply_display(self):
        self._toggle.setVisible(self._display_mode == "collapsed")
        self._body.setVisible(self._display_mode == "open")
        self.setVisible(self._available and self._extension_allowed and self._plugin_allowed and self._display_mode != "hidden")
        self.updateGeometry()

    def setExpanded(self, expanded):
        self.set_display_mode("open" if expanded else "collapsed")

    def isExpanded(self):
        return self._display_mode == "open"


def set_block_available(widget, available):
    """Keep mode eligibility separate from the user's display preference."""
    if isinstance(widget, PanelBlock):
        widget.set_available(available)
    else:
        widget.setVisible(available)
