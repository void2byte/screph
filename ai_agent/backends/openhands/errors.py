"""Stable user-facing failures; provider exception bodies never enter chat audit."""

from PySide6.QtCore import QCoreApplication
from ...conversations.native_history import history_error_answer


class OpenHandsAgentError(RuntimeError):
    def __init__(self, code):
        super().__init__(code)
        self.code = code


def error_answer(code):
    if "skill" in code:
        return QCoreApplication.translate("OpenHandsAgent", "Не удалось подключить навык ({code}). Откройте «Навыки», проверьте выбранный файл и его включение, затем отправьте запрос снова.").format(code=code)
    history_message = history_error_answer(code)
    if history_message:
        return history_message
    messages = {
        "cancelled": QCoreApplication.translate("OpenHandsAgent", "Запрос OpenHands отменён."),
        "runtime_unavailable": QCoreApplication.translate("OpenHandsAgent", "OpenHands недоступен в среде приложения. Проверьте компоненты среды выполнения."),
        "model_required": QCoreApplication.translate("OpenHandsAgent", "Выберите профиль подключения и модель для этого диалога OpenHands в разделе «Подключения к моделям»."),
        "chatgpt_unsupported": QCoreApplication.translate("OpenHandsAgent", "Для входа через аккаунт ChatGPT выберите Codex в качестве исполнителя агента. OpenHands использует API-подключения и локальные модели."),
        "credentials_required": QCoreApplication.translate("OpenHandsAgent", "Для выбранного подключения OpenHands нужны API-ключ и корректный адрес сервера. Проверьте раздел «Подключения к моделям»."),
        "conversation_scope_changed": QCoreApplication.translate("OpenHandsAgent", "Подключение или проект этого диалога изменились. Создайте новый диалог OpenHands."),
        "native_history_missing": QCoreApplication.translate("OpenHandsAgent", "История OpenHands для этого диалога отсутствует. Создайте новый диалог; предыдущие сообщения доступны в журнале Screph."),
        "native_image_retention_required": QCoreApplication.translate("OpenHandsAgent", "OpenHands сохраняет изображения в истории диалога. Для их отправки выберите полное хранение артефактов."),
        "unsupported_modality": QCoreApplication.translate("OpenHandsAgent", "Выбранная модель OpenHands не поддерживает изображения. Выберите мультимодальную модель."),
    }
    return messages.get(code, QCoreApplication.translate("OpenHandsAgent", "Не удалось завершить запрос OpenHands. Проверьте подключение и доступность выбранной модели."))
