"""Localized native-backend failures without provider payloads or credentials."""

from PySide6.QtCore import QCoreApplication
from ...conversations.native_history import history_error_answer


def error_answer(code):
    if code in {"contextWindowExceeded", "context_length_exceeded", "context_window_exceeded"}:
        return QCoreApplication.translate("CodexBackend", "Превышено контекстное окно модели Codex. Откройте новый чат, уменьшите вложения или выберите модель с большим контекстом. Текст запроса сохранён без усечения.")
    if "skill" in code:
        return QCoreApplication.translate("CodexBackend", "Не удалось подключить навык ({code}). Откройте «Навыки», проверьте выбранный файл и его включение, затем отправьте запрос снова.").format(code=code)
    history_message = history_error_answer(code)
    if history_message:
        return history_message
    if code.startswith("opencodex_"):
        return QCoreApplication.translate("CodexBackend", "Проверьте подключение в разделе OpenCodex блока Codex. Код: %1.").replace("%1", code)
    if code == "model_unavailable":
        return QCoreApplication.translate("CodexBackend", "Выберите доступную модель в подключении Codex.")
    if code == "runtime_unavailable":
        return QCoreApplication.translate("CodexBackend", "Codex внутри Screph не установлен или не запускается. Установите его в настройках, раздел «Подключения к моделям», или выберите другого исполнителя.")
    if code == "native_image_retention_required":
        return QCoreApplication.translate("CodexBackend", "Codex сохраняет изображения в своей истории. Для отправки включите хранение полных артефактов в настройках агента.")
    if code == "unsupported_modality":
        return QCoreApplication.translate("CodexBackend", "Выбранная модель Codex не принимает изображения.")
    if code == "conversation_scope_changed":
        return QCoreApplication.translate("CodexBackend", "Для другого проекта или аккаунта создайте новый диалог Codex.")
    if code == "stop_unconfirmed":
        return QCoreApplication.translate("CodexBackend", "Codex ещё не подтвердил остановку запроса. Его ресурсы остаются заняты до завершения очистки.")
    if code in {"runtime_disconnected", "subscriber_overflow"}:
        return QCoreApplication.translate("CodexBackend", "Связь с Codex прервалась. Откройте этот диалог снова, чтобы продолжить.")
    if code == "cancelled":
        return QCoreApplication.translate("CodexBackend", "Запрос Codex отменён.")
    if code == "timeout":
        return QCoreApplication.translate("CodexBackend", "Запрос Codex достиг ограничения по времени.")
    if code == "unsupported_permission":
        return QCoreApplication.translate("CodexBackend", "Codex запросил инструмент, недоступный в этом диалоге агента.")
    return QCoreApplication.translate("CodexBackend", "Не удалось выполнить запрос Codex ({code}). Проверьте подключение и выбранную модель.").format(code=code)
