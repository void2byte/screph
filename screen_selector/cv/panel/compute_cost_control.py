"""UI for the automatic execution cost policy."""

from PySide6.QtCore import QCoreApplication
from PySide6.QtWidgets import QCheckBox

from screen_selector.cv.panel.settings_access import (
    cv_panel_settings_for_panel,
    save_cv_panel_auto_compute_cost_for_panel,
)


def retranslate_compute_cost_control(panel) -> None:
    checkbox = getattr(panel, "auto_compute_cost_chk", None)
    if checkbox is None:
        return
    checkbox.setText(
        QCoreApplication.translate("CVComputePolicy", "Учитывать сложность расчёта")
    )
    checkbox.setToolTip(
        QCoreApplication.translate(
            "CVComputePolicy",
            "Лёгкие операции и цепочки рассчитываются автоматически. "
            "Для затратных расчётов возле рамки на две минуты появляется кнопка "
            "«Рассчитать сейчас». Учитываются размер области, параметры, шаги "
            "цепочки и время предыдущих расчётов. Отключение снимает ограничение "
            "сложности для автопересчёта.",
        )
    )
    checkbox.setAccessibleName(checkbox.text())


def create_compute_cost_control(panel) -> QCheckBox:
    checkbox = QCheckBox(panel)
    checkbox.setObjectName("cvAutoComputeCost")
    panel.auto_compute_cost_chk = checkbox
    checkbox.setChecked(cv_panel_settings_for_panel(panel).auto_compute_cost)
    retranslate_compute_cost_control(panel)

    def changed(checked):
        save_cv_panel_auto_compute_cost_for_panel(panel, checked)
        panel.automatic_compute.invalidate()
        panel.request_auto_recalculate_result()

    checkbox.toggled.connect(changed)
    return checkbox
