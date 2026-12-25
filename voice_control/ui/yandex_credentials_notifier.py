import logging
from typing import Callable
from ui_common.non_blocking_dialogs import show_non_blocking_action_message

from PySide6.QtCore import QCoreApplication
from PySide6.QtWidgets import QWidget, QMessageBox
from PySide6.QtGui import QDesktopServices
from PySide6.QtCore import QUrl
from voice_control.runtime_settings import YandexRecognizerRuntimeSettings

logger = logging.getLogger(__name__)

def check_and_notify(
    parent: QWidget, settings_manager, open_settings_cb: Callable[[], None]
) -> bool:
    """Checks that the key Yandex credentials are present and shows a notification.

    Returns True if a notification was shown to the user (so that it can be
    not repeated many times), otherwise False.
    """
    try:
        yandex_settings = YandexRecognizerRuntimeSettings.load(settings_manager)
        if yandex_settings.use_backend:
            return False

        logger.debug(
            "Yandex credentials check: api_key=%s, iam_token=%s, folder_id=%s, auth_method=%s, use_backend=%s",
            bool(yandex_settings.api_key),
            bool(yandex_settings.iam_token),
            bool(yandex_settings.folder_id),
            yandex_settings.auth_method,
            yandex_settings.use_backend,
        )

        if not yandex_settings.has_required_local_credentials():
            logger.debug(
                "Notifier: required Yandex credentials are missing — showing warning dialog"
            )
            msg = QMessageBox(parent)
            msg.setIcon(QMessageBox.Warning)
            msg.setWindowTitle(QCoreApplication.translate("YandexCredentialsNotifier", "Yandex SpeechKit — требуются креденшелы"))
            if yandex_settings.auth_method == "iam":
                msg.setText(
                    QCoreApplication.translate("YandexCredentialsNotifier", 
                        "Не указан IAM‑токен. Распознавание не будет работать.\n\n"
                        "Для IAM‑аутентификации заполните IAM‑токен и Folder ID."
                    )
                )
            else:
                msg.setText(
                    QCoreApplication.translate("YandexCredentialsNotifier", 
                        "Не указан API‑ключ Yandex SpeechKit. Распознавание не будет работать."
                    )
                )
            help_btn = msg.addButton(QCoreApplication.translate("YandexCredentialsNotifier", "Справка"), QMessageBox.ActionRole)
            settings_btn = msg.addButton(QCoreApplication.translate("YandexCredentialsNotifier", "Открыть настройки"), QMessageBox.ActionRole)
            close_btn = msg.addButton(QCoreApplication.translate("YandexCredentialsNotifier", "Закрыть"), QMessageBox.RejectRole)
            show_non_blocking_action_message(
                msg,
                {
                    help_btn: lambda: QDesktopServices.openUrl(QUrl("https://cloud.yandex.com/en/docs/iam/operations/iam-token/create-for-sa")),
                    settings_btn: open_settings_cb,
                },
            )
            return True

        # If an IAM token is specified but Folder ID is empty, recommend specifying the folder ID
        if yandex_settings.requires_folder_id():
            logger.debug(
                "Notifier: iam_token present but folder_id empty — showing info dialog"
            )
            msg = QMessageBox(parent)
            msg.setIcon(QMessageBox.Information)
            msg.setWindowTitle(QCoreApplication.translate("YandexCredentialsNotifier", "Yandex SpeechKit — Folder ID не указан"))
            msg.setText(
                QCoreApplication.translate("YandexCredentialsNotifier", 
                    "Указан IAM‑токен, но Folder ID пуст. Рекомендуется указать Folder ID для корректного контекста.\n\n"
                    "Должен быть заполнен либо API‑ключ, либо IAM‑токен. Для IAM не забудьте Folder ID."
                )
            )
            help_btn = msg.addButton(QCoreApplication.translate("YandexCredentialsNotifier", "Как получить Folder ID"), QMessageBox.ActionRole)
            settings_btn = msg.addButton(QCoreApplication.translate("YandexCredentialsNotifier", "Открыть настройки"), QMessageBox.ActionRole)
            close_btn = msg.addButton(QCoreApplication.translate("YandexCredentialsNotifier", "Закрыть"), QMessageBox.RejectRole)
            show_non_blocking_action_message(
                msg,
                {
                    help_btn: lambda: QDesktopServices.openUrl(QUrl("https://cloud.yandex.com/en/docs/resource-manager/operations/folder/get-id")),
                    settings_btn: open_settings_cb,
                },
            )
            return True

    except Exception as e:
        logger.debug("Yandex credentials check failed: %s", e)

    return False
