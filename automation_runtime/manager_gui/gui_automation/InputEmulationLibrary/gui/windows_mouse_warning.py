"""Qt warning when Windows mouse settings would distort Arduino movement."""

from __future__ import annotations

from screph_input.input_devices.windows_mouse_settings import (
    build_trajectory_tuning_data,
    format_user_report,
    read_current_settings,
)


def show_warning_dialog_if_needed(parent: object | None = None) -> bool:
    """Show a Qt warning dialog if current settings can distort Arduino movement."""

    snapshot = read_current_settings()
    tuning = build_trajectory_tuning_data(snapshot)
    if tuning.safe_for_direct_relative_arduino:
        return False

    from ui_common import notifications
    from PySide6.QtCore import QCoreApplication

    notifications.warning(
        parent,
        QCoreApplication.translate(
            "WindowsMouseSettings", "Настройки мыши Windows"
        ),
        format_user_report(snapshot, tuning),
    )
    return True
