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
