from PySide6.QtGui import QColor, QPalette
from PySide6.QtWidgets import (
    QComboBox, QGroupBox, QLabel, QMainWindow, QVBoxLayout, QWidget,
)

from gui.theme import apply_global_theme


class _Settings:
    def __init__(self, mode):
        self.mode = mode

    def get_setting(self, key, default=None):
        return self.mode


def test_existing_nested_controls_follow_theme(qapp, qtbot, caplog):
    previous_style = qapp.style().objectName()
    previous_palette = QPalette(qapp.palette())
    previous_style_sheet = qapp.styleSheet()
    window = QMainWindow()
    qtbot.addWidget(window)
    central = QWidget()
    window.setCentralWidget(central)
    layout = QVBoxLayout(central)
    # BaseTab and other real pages expose their layout as an instance attribute.
    # Theme refresh must not assume every child has a callable .layout().
    central.layout = layout
    group = QGroupBox("Controls")
    layout.addWidget(group)
    controls = QVBoxLayout(group)
    label = QLabel("Label")
    combo = QComboBox()
    combo.addItem("Choice")
    controls.addWidget(label)
    controls.addWidget(combo)
    semantic_label = QLabel("Explicit semantic color")
    semantic_palette = QPalette()
    semantic_palette.setColor(QPalette.WindowText, QColor("#de8721"))
    semantic_label.setPalette(semantic_palette)
    controls.addWidget(semantic_label)
    window.statusBar().showMessage("Ready")
    try:
        apply_global_theme(qapp, _Settings("light"))
        window.show()
        qtbot.waitExposed(window)
        for mode in ("dark", "light"):
            apply_global_theme(qapp, _Settings(mode))
            qapp.processEvents()
            assert not [record for record in caplog.records
                        if record.name == "gui.theme" and record.levelno >= 40]
            for widget in (central, group, label, combo, window.statusBar()):
                for role in (QPalette.Window, QPalette.WindowText, QPalette.Base, QPalette.Text, QPalette.ButtonText):
                    assert widget.palette().color(role) == qapp.palette().color(role), (mode, type(widget).__name__, role)
            assert semantic_label.palette().color(QPalette.WindowText).name() == "#de8721"
    finally:
        qapp.setStyle(previous_style)
        qapp.setPalette(previous_palette)
        qapp.setStyleSheet(previous_style_sheet)
