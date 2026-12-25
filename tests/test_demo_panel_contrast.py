from PySide6.QtCore import QPoint
from PySide6.QtGui import QColor, QPalette

from application_test_lab.ui.style import PALETTE_COLORS
from application_test_lab.window import ApplicationTestLabWindow


def _relative_luminance(color: QColor) -> float:
    def linear(component: int) -> float:
        value = component / 255
        return value / 12.92 if value <= 0.04045 else ((value + 0.055) / 1.055) ** 2.4

    return sum(weight * linear(component) for weight, component in zip(
        (0.2126, 0.7152, 0.0722), (color.red(), color.green(), color.blue())
    ))


def _contrast(first: QColor, second: QColor) -> float:
    light, dark = sorted((_relative_luminance(first), _relative_luminance(second)), reverse=True)
    return (light + 0.05) / (dark + 0.05)


def _background_at(widget, point: QPoint) -> QColor:
    return widget.grab().toImage().pixelColor(point)


def test_demonstrations_panel_keeps_dark_native_controls_in_a_light_host_palette(qtbot, tmp_path):
    """The Lab palette must win over a light ancestor for nested demo controls."""
    window = ApplicationTestLabWindow(session_root=tmp_path)
    qtbot.addWidget(window)
    window.show()
    qtbot.waitExposed(window)
    panel = window.demonstrations

    assert PALETTE_COLORS[QPalette.ColorRole.Window] == "#141514"
    assert PALETTE_COLORS[QPalette.ColorRole.Base] == "#101310"
    assert _contrast(
        panel.list.palette().color(QPalette.ColorRole.Text),
        panel.list.palette().color(QPalette.ColorRole.Base),
    ) >= 4.5
    assert _contrast(
        panel.runtime_path.palette().color(QPalette.ColorRole.Text),
        panel.runtime_path.palette().color(QPalette.ColorRole.Base),
    ) >= 4.5
    assert _background_at(panel.settings_group, QPoint(
        panel.settings_group.width() - 12, panel.settings_group.height() - 12,
    )) == QColor("#141514")
    assert _background_at(panel.runtime_path, QPoint(
        (panel.runtime_path.width() * 2) // 3, panel.runtime_path.height() // 2,
    )) == QColor("#101310")
    assert _background_at(panel.list, QPoint(
        panel.list.width() - 30, panel.list.height() - 12,
    )) == QColor("#101310")
    assert _contrast(
        panel.recordings.list.palette().color(QPalette.ColorRole.Text),
        panel.recordings.list.palette().color(QPalette.ColorRole.Base),
    ) >= 4.5
    assert "#applicationTestLabDemonstrationsScroll" in window.styleSheet()
    assert "QListWidget::item:selected" in window.styleSheet()
    assert "QScrollBar::handle:vertical" in window.styleSheet()
