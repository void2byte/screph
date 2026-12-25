from PySide6.QtWidgets import QWidget, QVBoxLayout, QHBoxLayout, QToolButton, QSizePolicy
from PySide6.QtCore import Qt


class CollapsibleGroup(QWidget):
    def __init__(self, title: str, help_button: QWidget | None = None, parent=None):
        super().__init__(parent)
        self._toggle = QToolButton(self)
        self._toggle.setCheckable(True)
        self._toggle.setChecked(False)
        self._toggle.setArrowType(Qt.ArrowType.RightArrow)
        self._toggle.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
        self._toggle.setText(title)
        self._toggle.setAccessibleName(title)
        self._toggle.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        header = QHBoxLayout()
        header.setContentsMargins(0, 0, 0, 0)
        header.setSpacing(6)
        header.addWidget(self._toggle)
        if help_button is not None:
            header.addWidget(help_button)
        self._content = QWidget(self)
        self._content.setVisible(False)
        self._main = QVBoxLayout(self)
        self._main.setContentsMargins(0, 0, 0, 0)
        self._main.setSpacing(4)
        self._main.addLayout(header)
        self._main.addWidget(self._content)
        self._toggle.toggled.connect(self._on_toggled)

    def _on_toggled(self, checked: bool):
        self._content.setVisible(checked)
        self._toggle.setArrowType(
            Qt.ArrowType.DownArrow if checked else Qt.ArrowType.RightArrow
        )

    def setContentLayout(self, layout):
        self._content.setLayout(layout)

    def setContent(self, widget: QWidget) -> None:
        layout = QVBoxLayout()
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)
        layout.addWidget(widget)
        self.setContentLayout(layout)

    def setExpanded(self, expanded: bool) -> None:
        self._toggle.setChecked(bool(expanded))

    def isExpanded(self) -> bool:
        return bool(self._toggle.isChecked())

    def setTitle(self, title: str):
        self._toggle.setText(title)
        self._toggle.setAccessibleName(title)
