"""Magnifier.

The panel argument owns state, widgets and QObject lifetime.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from PySide6.QtCore import QCoreApplication, QSignalBlocker, Qt

if TYPE_CHECKING:
    from ..panel import ToolsPanel


def on_magnifier_toggled(panel: ToolsPanel, checked: bool) -> None:
    panel.magnifier_toggle_requested.emit(bool(checked))


def toggle_mag_spoiler(panel: ToolsPanel) -> None:
    panel._mag_spoiler_open = not panel._mag_spoiler_open
    panel._mag_spoiler_body.setVisible(panel._mag_spoiler_open)
    panel._refresh_mag_spoiler_label()
    panel.refresh_scroll_content_size()


def refresh_mag_spoiler_label(panel: ToolsPanel) -> None:
    arrow = "▾" if panel._mag_spoiler_open else "▸"
    if hasattr(panel, "_mag_spoiler_toggle"):
        label = QCoreApplication.translate("ToolsPanel", "Настройки лупы")
        panel._mag_spoiler_toggle.setText(f"{arrow} {label}")
    panel._refresh_mag_summary()


def refresh_mag_summary(panel: ToolsPanel) -> None:
    if not hasattr(panel, "_mag_summary_btn"):
        return
    mode_labels = {
        "context": QCoreApplication.translate("ToolsPanel", "Контекст 31×31"),
        "detail": QCoreApplication.translate("ToolsPanel", "Детали 15×15"),
        "values": QCoreApplication.translate("ToolsPanel", "Значения 9×9"),
    }
    mode, grid, cross, frames = panel.magnifier_settings()
    enabled = []
    if grid:
        enabled.append(QCoreApplication.translate("ToolsPanel", "сетка"))
    if cross:
        enabled.append(QCoreApplication.translate("ToolsPanel", "перекрестие"))
    if frames:
        enabled.append(QCoreApplication.translate("ToolsPanel", "рамки"))
    options = (
        " · ".join(enabled)
        if enabled
        else QCoreApplication.translate("ToolsPanel", "без наложений")
    )
    summary = QCoreApplication.translate("ToolsPanel", "{mode}\n{options}")
    # The column is narrow: three overlays joined in one line were cut in
    # the middle of a word. The line ends with an ellipsis instead and the
    # whole summary is in the tooltip.
    button = panel._mag_summary_btn
    shown_options = button.fontMetrics().elidedText(
        options, Qt.TextElideMode.ElideRight, max(40, panel.BTN_WIDTH_L - 8)
    )
    button.setText(summary.format(mode=mode_labels[mode], options=shown_options))
    button.setToolTip(summary.format(mode=mode_labels[mode], options=options))


def emit_mag_settings(panel: ToolsPanel) -> None:
    if not hasattr(panel, "_mag_mode_combo"):
        return
    mode = panel._mag_mode_combo.currentData() or "detail"
    grid = panel._mag_grid_check.isChecked()
    cross = panel._mag_cross_check.isChecked()
    frames = panel._mag_frames_check.isChecked()
    panel._refresh_mag_summary()
    panel.magnifier_settings_changed.emit(
        str(mode), bool(grid), bool(cross), bool(frames)
    )


def magnifier_settings(panel: ToolsPanel) -> tuple[str, bool, bool, bool]:
    if not hasattr(panel, "_mag_mode_combo"):
        raise RuntimeError("Magnifier controls are not initialized.")
    return (
        str(panel._mag_mode_combo.currentData() or "detail"),
        bool(panel._mag_grid_check.isChecked()),
        bool(panel._mag_cross_check.isChecked()),
        bool(panel._mag_frames_check.isChecked()),
    )


def apply_magnifier_settings(
    panel: ToolsPanel,
    mode: str,
    grid: bool,
    crosshair: bool,
    frames: bool,
) -> None:
    """Sync spoiler controls from external state without re-emitting the signal."""
    if not hasattr(panel, "_mag_mode_combo"):
        return
    idx = panel._mag_mode_combo.findData(mode)
    if idx >= 0 and panel._mag_mode_combo.currentIndex() != idx:
        panel._mag_mode_combo.blockSignals(True)
        panel._mag_mode_combo.setCurrentIndex(idx)
        panel._mag_mode_combo.blockSignals(False)
    if panel._mag_grid_check.isChecked() != grid:
        panel._mag_grid_check.blockSignals(True)
        panel._mag_grid_check.setChecked(grid)
        panel._mag_grid_check.blockSignals(False)
    if panel._mag_cross_check.isChecked() != crosshair:
        panel._mag_cross_check.blockSignals(True)
        panel._mag_cross_check.setChecked(crosshair)
        panel._mag_cross_check.blockSignals(False)
    if panel._mag_frames_check.isChecked() != frames:
        panel._mag_frames_check.blockSignals(True)
        panel._mag_frames_check.setChecked(frames)
        panel._mag_frames_check.blockSignals(False)
    panel._refresh_mag_summary()


def set_magnifier_button_checked(panel: ToolsPanel, checked: bool) -> None:
    blocker = QSignalBlocker(panel.magnifier_btn)
    panel.magnifier_btn.setChecked(bool(checked))
    del blocker
