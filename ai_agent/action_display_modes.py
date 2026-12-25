"""User-facing names of the Agent action display modes (one translation context)."""

from __future__ import annotations

from PySide6.QtCore import QCoreApplication

from .settings_schema import ACTION_DISPLAY_MODES


def action_display_mode_label(mode: str) -> str:
    if mode == "full":
        return QCoreApplication.translate("AgentActionDisplayMode", "Полная визуализация")
    if mode == "quiet":
        return QCoreApplication.translate("AgentActionDisplayMode", "Без визуализации")
    return QCoreApplication.translate("AgentActionDisplayMode", "Оптимизированная визуализация")


def action_display_mode_description(mode: str) -> str:
    if mode == "full":
        return QCoreApplication.translate(
            "AgentActionDisplayMode",
            "Каждое действие агента показывается курсором и подписью до конца; "
            "следующий шаг агента ждёт окончания показа.")
    if mode == "quiet":
        return QCoreApplication.translate(
            "AgentActionDisplayMode",
            "Действия применяются без анимации курсора и подсветки; на экране "
            "видно только их результат. Подтверждения и уведомления сохраняются.")
    return QCoreApplication.translate(
        "AgentActionDisplayMode",
        "Действия показываются, но не задерживают агента: незавершённый показ "
        "прерывается следующим действием.")


def action_display_modes_tooltip() -> str:
    return "\n".join(f"{action_display_mode_label(mode)}: {action_display_mode_description(mode)}"
                     for mode in ACTION_DISPLAY_MODES)
