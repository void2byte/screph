"""
A single QSS style for the bottom dock panel (capture_dock) and the info panel (info_dock).

The style is applied to specific docks through setStyleSheet so as not to
clutter the application's global stylesheet.
"""

from __future__ import annotations

from ui_common.palette import SECONDARY_TEXT, set_secondary_style_sheet

# ---------------------------------------------------------------------------
# Token palette
# ---------------------------------------------------------------------------
_CLR_BG = "palette(window)"
_CLR_BG_LIGHT = "palette(alternate-base)"
_CLR_BG_HOVER = "palette(midlight)"
_CLR_BG_PRESSED = "palette(mid)"
_CLR_BORDER = "palette(mid)"
_CLR_BORDER_LIGHT = "palette(dark)"
_CLR_ACCENT = "palette(highlight)"
_CLR_ACCENT_DARK = "palette(dark)"
_CLR_ACCENT_HOVER = "palette(link)"
_CLR_TEXT = "palette(window-text)"
_CLR_TEXT_DIM = SECONDARY_TEXT
_CLR_TEXT_DISABLED = SECONDARY_TEXT
_CLR_ACCENT_TEXT = "palette(highlighted-text)"

# ---------------------------------------------------------------------------
# Helper function
# ---------------------------------------------------------------------------

def get_dock_panel_style() -> str:
    """Returns the QSS block that ``apply_dock_style`` sets on dock widgets."""
    return f"""
/* ─── QDockWidget ────────────────────────────────────────────── */
QDockWidget {{
    background: {_CLR_BG};
    border: none;
    titlebar-close-icon: none;
    titlebar-normal-icon: none;
}}
QDockWidget::title {{
    background: {_CLR_BG_LIGHT};
    border-bottom: 1px solid {_CLR_BORDER};
    padding: 4px 8px;
    text-align: left;
    color: {_CLR_TEXT};
    font-weight: 600;
    font-size: 11px;
    letter-spacing: 0.3px;
}}

/* ─── QTabWidget ─────────────────────────────────────────────── */
QTabWidget::pane {{
    border: 1px solid {_CLR_BORDER};
    border-top: none;
    background: {_CLR_BG};
    border-bottom-left-radius: 6px;
    border-bottom-right-radius: 6px;
}}
QTabBar {{
    background: transparent;
}}
QTabBar::tab {{
    background: {_CLR_BG_LIGHT};
    color: {_CLR_TEXT_DIM};
    border: 1px solid {_CLR_BORDER};
    border-bottom: none;
    border-top-left-radius: 6px;
    border-top-right-radius: 6px;
    padding: 5px 14px;
    margin-right: 2px;
    font-size: 11px;
    min-width: 60px;
}}
QTabBar::tab:selected {{
    background: {_CLR_BG};
    color: {_CLR_TEXT};
    border-bottom: 2px solid {_CLR_ACCENT};
    font-weight: 600;
}}
QTabBar::tab:hover:!selected {{
    background: {_CLR_BG_HOVER};
    color: {_CLR_TEXT};
}}

/* ─── QPushButton (внутри доков) ─────────────────────────────── */
QPushButton {{
    background: {_CLR_BG_LIGHT};
    color: {_CLR_TEXT};
    border: 1px solid {_CLR_BORDER};
    border-radius: 5px;
    padding: 3px 10px;
    font-size: 11px;
    min-height: 24px;
}}
QPushButton:hover {{
    background: {_CLR_BG_HOVER};
    border-color: {_CLR_BORDER_LIGHT};
}}
QPushButton:pressed {{
    background: {_CLR_BG_PRESSED};
    border-color: {_CLR_ACCENT_DARK};
}}
QPushButton:disabled {{
    background: {_CLR_BG};
    color: {_CLR_TEXT_DISABLED};
    border-color: {_CLR_BORDER};
}}
QPushButton[class="accent"] {{
    background: {_CLR_ACCENT};
    color: {_CLR_ACCENT_TEXT};
    border-color: {_CLR_ACCENT_DARK};
    font-weight: 600;
}}
QPushButton[class="accent"]:hover {{
    background: {_CLR_ACCENT_HOVER};
}}
QPushButton[class="accent"]:pressed {{
    background: {_CLR_ACCENT_DARK};
}}

/* ─── QGroupBox ──────────────────────────────────────────────── */
QGroupBox {{
    background: {_CLR_BG_LIGHT};
    border: 1px solid {_CLR_BORDER};
    border-radius: 6px;
    margin-top: 18px;
    font-size: 11px;
    font-weight: 600;
    color: {_CLR_TEXT_DIM};
}}
QGroupBox::title {{
    subcontrol-origin: margin;
    subcontrol-position: top left;
    padding: 0 6px;
    left: 10px;
    color: {_CLR_TEXT_DIM};
}}
QGroupBox[flat="true"] {{
    background: transparent;
    border: none;
    margin-top: 0;
}}

/* ─── QScrollArea ────────────────────────────────────────────── */
QScrollArea {{
    background: {_CLR_BG};
    border: none;
}}
QScrollArea > QWidget > QWidget {{
    background: {_CLR_BG};
}}

/* ─── QComboBox ──────────────────────────────────────────────── */
QComboBox {{
    background: {_CLR_BG_LIGHT};
    color: {_CLR_TEXT};
    border: 1px solid {_CLR_BORDER};
    border-radius: 4px;
    padding: 3px 8px;
    min-height: 22px;
    font-size: 11px;
}}
QComboBox:hover {{
    border-color: {_CLR_BORDER_LIGHT};
}}
QComboBox::drop-down {{
    border: none;
    width: 20px;
}}
QComboBox QAbstractItemView {{
    background: {_CLR_BG_LIGHT};
    color: {_CLR_TEXT};
    border: 1px solid {_CLR_BORDER_LIGHT};
    selection-background-color: {_CLR_ACCENT};
    selection-color: {_CLR_ACCENT_TEXT};
    outline: none;
}}

/* ─── QCheckBox ──────────────────────────────────────────────── */
QCheckBox {{
    color: {_CLR_TEXT};
    font-size: 11px;
    spacing: 5px;
}}
QCheckBox:disabled {{
    color: {_CLR_TEXT_DISABLED};
}}

/* ─── QLabel ─────────────────────────────────────────────────── */
QLabel {{
    color: {_CLR_TEXT};
    font-size: 11px;
}}

/* ─── QSlider ────────────────────────────────────────────────── */
QSlider::groove:horizontal {{
    height: 4px;
    background: {_CLR_BORDER_LIGHT};
    border-radius: 2px;
}}
QSlider::sub-page:horizontal {{
    background: {_CLR_ACCENT};
    border-radius: 2px;
}}
QSlider::handle:horizontal {{
    width: 14px;
    height: 14px;
    margin: -5px 0;
    background: {_CLR_ACCENT};
    border-radius: 7px;
}}
QSlider::handle:horizontal:hover {{
    background: {_CLR_ACCENT_HOVER};
}}

/* ─── QSpinBox ───────────────────────────────────────────────── */
QSpinBox {{
    background: {_CLR_BG_LIGHT};
    color: {_CLR_TEXT};
    border: 1px solid {_CLR_BORDER};
    border-radius: 4px;
    padding: 2px 4px;
    font-size: 11px;
    min-height: 22px;
}}
QSpinBox:hover {{
    border-color: {_CLR_BORDER_LIGHT};
}}

/* ─── QLineEdit ──────────────────────────────────────────────── */
QLineEdit {{
    background: {_CLR_BG_LIGHT};
    color: {_CLR_TEXT};
    border: 1px solid {_CLR_BORDER};
    border-radius: 4px;
    padding: 3px 6px;
    font-size: 11px;
    min-height: 22px;
}}
QLineEdit:hover {{
    border-color: {_CLR_BORDER_LIGHT};
}}
QLineEdit:focus {{
    border-color: {_CLR_ACCENT};
}}

/* ─── QTextEdit ──────────────────────────────────────────────── */
QTextEdit {{
    background: {_CLR_BG_LIGHT};
    color: {_CLR_TEXT};
    border: 1px solid {_CLR_BORDER};
    border-radius: 4px;
    font-size: 11px;
    selection-background-color: {_CLR_ACCENT};
}}
QTextEdit:focus {{
    border-color: {_CLR_ACCENT};
}}

/* ─── QSplitter ──────────────────────────────────────────────── */
QSplitter::handle {{
    background: {_CLR_BORDER};
}}
QSplitter::handle:horizontal {{
    width: 4px;
}}
QSplitter::handle:vertical {{
    height: 4px;
}}
QSplitter::handle:hover {{
    background: {_CLR_ACCENT};
}}

/* ─── QScrollBar ─────────────────────────────────────────────── */
QScrollBar:vertical {{
    background: {_CLR_BG};
    width: 8px;
    margin: 0;
    border-radius: 4px;
}}
QScrollBar::handle:vertical {{
    background: {_CLR_BORDER_LIGHT};
    min-height: 24px;
    border-radius: 4px;
}}
QScrollBar::handle:vertical:hover {{
    background: {_CLR_ACCENT};
}}
QScrollBar::add-line:vertical,
QScrollBar::sub-line:vertical {{
    height: 0;
    background: none;
}}
QScrollBar:horizontal {{
    background: {_CLR_BG};
    height: 8px;
    margin: 0;
    border-radius: 4px;
}}
QScrollBar::handle:horizontal {{
    background: {_CLR_BORDER_LIGHT};
    min-width: 24px;
    border-radius: 4px;
}}
QScrollBar::handle:horizontal:hover {{
    background: {_CLR_ACCENT};
}}
QScrollBar::add-line:horizontal,
QScrollBar::sub-line:horizontal {{
    width: 0;
    background: none;
}}

/* ─── QFrame (разделители) ───────────────────────────────────── */
QFrame#InfoPanelResizeHandle {{
    background: {_CLR_BORDER};
    border-top: 1px solid {_CLR_BORDER_LIGHT};
    border-bottom: 1px solid {_CLR_BORDER};
}}
QFrame#InfoPanelResizeHandle:hover {{
    background: {_CLR_ACCENT};
}}

/* ─── QTreeWidget / QListWidget ──────────────────────────────── */
QTreeWidget, QListWidget {{
    background: {_CLR_BG};
    color: {_CLR_TEXT};
    border: 1px solid {_CLR_BORDER};
    border-radius: 4px;
    font-size: 11px;
    alternate-background-color: {_CLR_BG_LIGHT};
    outline: none;
}}
QTreeWidget::item, QListWidget::item {{
    padding: 2px 4px;
    min-height: 20px;
}}
QTreeWidget::item:hover, QListWidget::item:hover {{
    background: {_CLR_BG_HOVER};
}}
QTreeWidget::item:selected, QListWidget::item:selected {{
    background: {_CLR_ACCENT};
    color: {_CLR_ACCENT_TEXT};
}}
QHeaderView::section {{
    background: {_CLR_BG_LIGHT};
    color: {_CLR_TEXT_DIM};
    border: none;
    border-bottom: 1px solid {_CLR_BORDER};
    padding: 3px 6px;
    font-size: 11px;
    font-weight: 600;
}}
"""


def apply_dock_style(widget) -> None:
    """Applies a single QSS style to the passed widget (usually a QDockWidget or its content)."""
    try:
        set_secondary_style_sheet(widget, get_dock_panel_style())
    except Exception:
        pass
