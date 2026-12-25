"""Local Test Lab theme, including native-control palette inheritance."""

from PySide6.QtGui import QColor, QPalette


PALETTE_COLORS = {
    QPalette.ColorRole.Window: "#141514",
    QPalette.ColorRole.WindowText: "#e8e9e7",
    QPalette.ColorRole.Base: "#101310",
    QPalette.ColorRole.AlternateBase: "#191c19",
    QPalette.ColorRole.Text: "#e7e9e5",
    QPalette.ColorRole.PlaceholderText: "#9fa59d",
    QPalette.ColorRole.Button: "#2b302b",
    QPalette.ColorRole.ButtonText: "#edf0eb",
    QPalette.ColorRole.ToolTipBase: "#242824",
    QPalette.ColorRole.ToolTipText: "#edf0eb",
    QPalette.ColorRole.Highlight: "#4a554b",
    QPalette.ColorRole.HighlightedText: "#ffffff",
}


def apply_palette(widget):
    palette = widget.palette()
    for role, color in PALETTE_COLORS.items():
        palette.setColor(role, QColor(color))
    for role in (QPalette.ColorRole.WindowText, QPalette.ColorRole.Text, QPalette.ColorRole.ButtonText):
        palette.setColor(QPalette.ColorGroup.Disabled, role, QColor("#737872"))
    widget.setPalette(palette)


STYLE = """
    #applicationTestLabRoot { background: #141514; color: #e8e9e7; }
    #applicationTestLabRoot QLabel, #applicationTestLabRoot QCheckBox { color: #e8e9e7; }
    #applicationTestLabTitle { color: #f7f7f5; }
    #applicationTestLabState { border-radius: 13px; padding: 6px 12px; background: #30332f; color: #e1e3de; }
    #applicationTestLabScenarioPanel { background: #191c19; border: 1px solid #343934; border-radius: 8px; }
    #applicationTestLabSectionTitle { color: #f4f4f1; font-size: 15px; font-weight: 600; }
    QGroupBox { background: #141514; border: 1px solid #343934; border-radius: 7px; margin-top: 9px; padding-top: 9px; color: #e8e9e7; font-weight: 600; }
    QGroupBox::title { subcontrol-origin: margin; left: 10px; padding: 0 4px; color: #c2c5bf; }
    #applicationTestLabDemonstrationsScroll,
    #applicationTestLabDemonstrationsScroll > QWidget,
    #applicationTestLabDemonstrationsContent {
        background: #141514;
    }
    QListWidget, QTreeWidget, QPlainTextEdit, QLineEdit, QComboBox, QSpinBox {
        background: #101310; border: 1px solid #383d38; border-radius: 5px;
        color: #e7e9e5; selection-background-color: #4a554b; selection-color: #ffffff;
    }
    QListWidget::viewport, QTreeWidget::viewport { background: #101310; }
    QListWidget::item { color: #e7e9e5; }
    QListWidget::item:selected { background: #4a554b; color: #ffffff; }
    QScrollBar:vertical { background: #141514; width: 12px; margin: 0; }
    QScrollBar::handle:vertical { background: #465248; border-radius: 5px; min-height: 24px; margin: 2px; }
    QScrollBar:horizontal { background: #141514; height: 12px; margin: 0; }
    QScrollBar::handle:horizontal { background: #465248; border-radius: 5px; min-width: 24px; margin: 2px; }
    QScrollBar::add-page, QScrollBar::sub-page { background: #141514; }
    QScrollBar::add-line, QScrollBar::sub-line { width: 0; height: 0; }
    QComboBox, QSpinBox { padding: 3px; }
    QHeaderView::section { background: #242824; color: #c2c5bf; border: 0; padding: 6px; }
    QTabWidget::pane { border: 1px solid #383d38; background: #101310; }
    QTabBar::tab { background: #292d29; color: #c6c9c3; border: 1px solid #3b403b; padding: 7px 12px; }
    QTabBar::tab:selected { background: #465248; color: #ffffff; border-color: #5f6c61; }
    QTabBar::tab:hover:!selected { background: #353a35; }
    QPushButton { background: #2b302b; color: #edf0eb; border: 1px solid #414841; border-radius: 5px; padding: 7px 11px; }
    QPushButton:hover { background: #383f38; border-color: #596159; }
    QPushButton:disabled { color: #737872; background: #1d211d; }
    #applicationTestLabLaunchButton, #applicationTestLabRunButton { background: #3c6549; border-color: #568264; }
    #applicationTestLabLaunchButton:hover, #applicationTestLabRunButton:hover { background: #477655; border-color: #669674; }
    QProgressBar { color: #ffffff; border: 1px solid #3c423c; border-radius: 5px; background: #101310; text-align: center; min-height: 21px; }
    QProgressBar::chunk { background: #588064; border-radius: 4px; }
"""
