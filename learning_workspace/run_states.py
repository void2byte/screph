"""Words for the state of a training run: one source for the training panel and the project map."""

from __future__ import annotations

from PySide6.QtCore import QCoreApplication


def run_state_label(state: str) -> str:
    return {
        "created": QCoreApplication.translate("LearningMessages", "Создан"),
        "preflight": QCoreApplication.translate("LearningMessages", "Проверка"),
        "queued": QCoreApplication.translate("LearningMessages", "Запускается"),
        "submitting": QCoreApplication.translate("LearningMessages", "Отправляется"),
        "active": QCoreApplication.translate("LearningMessages", "Обучается"),
        "running": QCoreApplication.translate("LearningMessages", "Обучается"),
        "cancelling": QCoreApplication.translate("LearningMessages", "Останавливается"),
        "evaluating": QCoreApplication.translate("LearningMessages", "Оценивается"),
        "exporting": QCoreApplication.translate("LearningMessages", "Сохраняется"),
        "completed": QCoreApplication.translate("LearningMessages", "Завершён"),
        "failed": QCoreApplication.translate("LearningMessages", "Ошибка"),
        "cancelled": QCoreApplication.translate("LearningMessages", "Остановлен"),
        "interrupted": QCoreApplication.translate("LearningMessages", "Прерван"),
    }.get(state, state)
