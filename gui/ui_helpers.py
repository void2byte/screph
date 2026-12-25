from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QApplication,
    QFrame,
    QLabel,
    QPushButton,
    QTabWidget,
    QVBoxLayout,
    QHBoxLayout,
    QWidget,
)


def ensure_app_theme() -> None:
    app = QApplication.instance()
    if not app:
        return
    try:
        from gui.theme import apply_global_theme

        apply_global_theme(app)
    except Exception:
        pass


def refresh_widget_style(widget: QWidget) -> None:
    if widget is None:
        return
    style = widget.style()
    if style is not None:
        style.unpolish(widget)
        style.polish(widget)
    widget.update()


def style_button(button: QPushButton, tone: str = "secondary") -> QPushButton:
    if tone == "primary":
        button.setObjectName("PrimaryActionButton")
        button.setProperty("tone", "")
    elif tone == "secondary":
        button.setObjectName("SecondaryActionButton")
        button.setProperty("tone", "")
    else:
        button.setObjectName("")
        button.setProperty("tone", tone)
    refresh_widget_style(button)
    return button


def set_surface_role(widget: QWidget, role: str) -> QWidget:
    widget.setProperty("surfaceRole", role)
    refresh_widget_style(widget)
    return widget


def set_tone(widget: QWidget, tone: str) -> QWidget:
    widget.setProperty("tone", tone)
    refresh_widget_style(widget)
    return widget


def set_compact(widget: QWidget) -> QWidget:
    widget.setProperty("compact", True)
    refresh_widget_style(widget)
    return widget


def set_icon_only(widget: QWidget) -> QWidget:
    widget.setProperty("iconOnly", True)
    refresh_widget_style(widget)
    return widget


def set_dense_group(widget: QWidget) -> QWidget:
    widget.setProperty("dense", True)
    refresh_widget_style(widget)
    return widget


def set_code_view(widget: QWidget, enabled: bool = True) -> QWidget:
    widget.setProperty("codeView", enabled)
    refresh_widget_style(widget)
    return widget


def decorate_tab_widget(tab_widget: QTabWidget) -> QTabWidget:
    tab_widget.setDocumentMode(True)
    tab_widget.setUsesScrollButtons(True)
    tab_widget.setElideMode(Qt.TextElideMode.ElideRight)
    return tab_widget


def create_header_card(
    parent: QWidget | None,
    title: str,
    description: str,
    *,
    badge_text: str | None = None,
) -> tuple[QFrame, QLabel, QLabel, QLabel | None]:
    frame = QFrame(parent)
    frame.setObjectName("SectionHeader")

    layout = QVBoxLayout(frame)
    layout.setContentsMargins(16, 14, 16, 14)
    layout.setSpacing(6)

    badge_label = None
    if badge_text:
        badge_label = QLabel(badge_text, frame)
        badge_label.setObjectName("SectionBadge")
        layout.addWidget(badge_label)

    title_label = QLabel(title, frame)
    title_label.setObjectName("SectionTitle")
    title_label.setWordWrap(True)

    description_label = QLabel(description, frame)
    description_label.setObjectName("SectionDescription")
    description_label.setWordWrap(True)

    layout.addWidget(title_label)
    layout.addWidget(description_label)
    return frame, title_label, description_label, badge_label


def create_action_bar(parent: QWidget | None) -> tuple[QFrame, QHBoxLayout]:
    frame = QFrame(parent)
    frame.setObjectName("ActionBar")
    layout = QHBoxLayout(frame)
    layout.setContentsMargins(16, 12, 16, 12)
    layout.setSpacing(10)
    return frame, layout


class CollapsibleSection(QWidget):
    """Collapsible section with an arrow header and a content container.

    Used for the accordion style in settings panels.
    """

    def __init__(
        self,
        title: str = "",
        *,
        expanded: bool = True,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)

        root_layout = QVBoxLayout(self)
        root_layout.setContentsMargins(0, 0, 0, 0)
        root_layout.setSpacing(0)

        self._toggle_btn = _CollapsibleToggleButton(title, expanded=expanded, parent=self)
        root_layout.addWidget(self._toggle_btn)

        self._container = QWidget(self)
        self._container_layout = QVBoxLayout(self._container)
        self._container_layout.setContentsMargins(0, 4, 0, 0)
        self._container_layout.setSpacing(8)
        self._container.setVisible(expanded)
        root_layout.addWidget(self._container)

        self._toggle_btn.toggled.connect(self._on_toggled)

    # -- public API --

    @property
    def container_layout(self) -> QVBoxLayout:
        """Layout into which the section content is added."""
        return self._container_layout

    def set_title(self, title: str) -> None:
        self._toggle_btn.setText(title)

    def is_expanded(self) -> bool:
        return self._toggle_btn.isChecked()

    def set_expanded(self, expanded: bool) -> None:
        self._toggle_btn.setChecked(expanded)

    # -- private --

    def _on_toggled(self, checked: bool) -> None:
        self._container.setVisible(checked)


class _CollapsibleToggleButton(QFrame):
    """Header button for CollapsibleSection with an arrow and text."""

    from PySide6.QtCore import Signal as _Signal

    toggled = _Signal(bool)

    def __init__(
        self,
        text: str = "",
        *,
        expanded: bool = True,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self._checked = expanded

        self.setFrameShape(QFrame.Shape.NoFrame)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setStyleSheet(
            "_CollapsibleToggleButton {"
            "  padding: 6px 4px;"
            "  border-radius: 4px;"
            "}"
            "_CollapsibleToggleButton:hover {"
            "  background-color: palette(midlight);"
            "}"
        )

        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(6)

        from PySide6.QtWidgets import QToolButton

        self._arrow = QToolButton(self)
        self._arrow.setArrowType(
            Qt.ArrowType.DownArrow if expanded else Qt.ArrowType.RightArrow
        )
        self._arrow.setFixedSize(20, 20)
        self._arrow.setStyleSheet("QToolButton { border: none; background: none; }")
        self._arrow.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        layout.addWidget(self._arrow)

        self._label = QLabel(text, self)
        self._label.setStyleSheet("font-weight: 600; font-size: 10pt;")
        layout.addWidget(self._label, 1)

    def isChecked(self) -> bool:
        return self._checked

    def setChecked(self, checked: bool) -> None:
        if self._checked == checked:
            return
        self._checked = checked
        self._arrow.setArrowType(
            Qt.ArrowType.DownArrow if checked else Qt.ArrowType.RightArrow
        )
        self.toggled.emit(checked)

    def setText(self, text: str) -> None:
        self._label.setText(text)

    def mousePressEvent(self, event) -> None:
        self.setChecked(not self._checked)
        event.accept()
