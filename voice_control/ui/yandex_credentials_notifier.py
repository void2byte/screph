import logging
from typing import Callable, Dict, Any
import os

from PySide6.QtWidgets import QWidget, QMessageBox
from PySide6.QtGui import QDesktopServices
from PySide6.QtCore import QUrl

logger = logging.getLogger(__name__)


def _collect_yandex_settings(settings_manager) -> Dict[str, Any]:
    """Собирает параметры Yandex из возможных путей настроек для большей устойчивости."""
    paths = [
        "voice_recognition.yandex",
        "voice_recognition",
        "yandex",
        "speech_recognition.yandex",
    ]
    merged: Dict[str, Any] = {}
    for p in paths:
        try:
            val = settings_manager.get_setting(p, {})
            if isinstance(val, dict):
                merged.update({k: v for k, v in val.items() if v is not None})
        except Exception:
            continue
    return merged


def check_and_notify(
    parent: QWidget, settings_manager, open_settings_cb: Callable[[], None]
) -> bool:
    """Проверяет наличие ключевых Yandex креденшелов и показывает уведомление.

    Возвращает True, если пользователю было показано уведомление (чтобы можно было
    не повторять его многократно), иначе False.
    """
    try:
        yandex_settings = _collect_yandex_settings(settings_manager)
        api_key = yandex_settings.get("api_key", "") or yandex_settings.get(
            "apiKey", ""
        )
        iam_token = yandex_settings.get("iam_token", "") or yandex_settings.get(
            "iamToken", ""
        )
        folder_id = yandex_settings.get("folder_id", "") or yandex_settings.get(
            "folderId", ""
        )

        # Учитываем переменные окружения, как это делает загрузчик распознавателя
        env_api_key = os.getenv("YANDEX_API_KEY", "")
        env_iam_token = os.getenv("YC_IAM_TOKEN", "")
        if not api_key and env_api_key:
            api_key = env_api_key
        if not iam_token and env_iam_token:
            iam_token = env_iam_token

        logger.debug(
            "Yandex credentials check: api_key=%s, iam_token=%s, folder_id=%s (env_api_key=%s, env_iam_token=%s)",
            bool(api_key),
            bool(iam_token),
            bool(folder_id),
            bool(env_api_key),
            bool(env_iam_token),
        )

        # Если одновременно отсутствуют и API-ключ, и IAM-токен — распознавание не будет работать
        if not api_key and not iam_token:
            logger.debug(
                "Notifier: both api_key and iam_token are empty — showing warning dialog"
            )
            msg = QMessageBox(parent)
            msg.setIcon(QMessageBox.Warning)
            msg.setWindowTitle(parent.tr("Yandex SpeechKit — требуются креденшелы"))
            msg.setText(
                parent.tr(
                    "Не указаны IAM‑токен и API‑ключ. Распознавание не будет работать.\n\n"
                    "Должен быть заполнен либо API‑ключ, либо IAM‑токен. Для IAM не забудьте Folder ID."
                )
            )
            help_btn = msg.addButton(parent.tr("Справка"), QMessageBox.ActionRole)
            settings_btn = msg.addButton(
                parent.tr("Открыть настройки"), QMessageBox.ActionRole
            )
            close_btn = msg.addButton(parent.tr("Закрыть"), QMessageBox.RejectRole)
            msg.exec()
            clicked = msg.clickedButton()
            if clicked == help_btn:
                QDesktopServices.openUrl(
                    QUrl(
                        "https://cloud.yandex.com/en/docs/iam/operations/iam-token/create-for-sa"
                    )
                )
            elif clicked == settings_btn:
                try:
                    open_settings_cb()
                except Exception:
                    logger.exception("Не удалось открыть окно настроек распознавания")
            return True

        # Если указан IAM‑токен, но пустой Folder ID — рекомендуем указать ID каталога
        if iam_token and not folder_id:
            logger.debug(
                "Notifier: iam_token present but folder_id empty — showing info dialog"
            )
            msg = QMessageBox(parent)
            msg.setIcon(QMessageBox.Information)
            msg.setWindowTitle(parent.tr("Yandex SpeechKit — Folder ID не указан"))
            msg.setText(
                parent.tr(
                    "Указан IAM‑токен, но Folder ID пуст. Рекомендуется указать Folder ID для корректного контекста.\n\n"
                    "Должен быть заполнен либо API‑ключ, либо IAM‑токен. Для IAM не забудьте Folder ID."
                )
            )
            help_btn = msg.addButton(
                parent.tr("Как получить Folder ID"), QMessageBox.ActionRole
            )
            settings_btn = msg.addButton(
                parent.tr("Открыть настройки"), QMessageBox.ActionRole
            )
            close_btn = msg.addButton(parent.tr("Закрыть"), QMessageBox.RejectRole)
            msg.exec()
            clicked = msg.clickedButton()
            if clicked == help_btn:
                QDesktopServices.openUrl(
                    QUrl(
                        "https://cloud.yandex.com/en/docs/resource-manager/operations/folder/get-id"
                    )
                )
            elif clicked == settings_btn:
                try:
                    open_settings_cb()
                except Exception:
                    logger.exception("Не удалось открыть окно настроек распознавания")
            return True

    except Exception as e:
        logger.debug("Проверка Yandex креденшелов не выполнена: %s", e)

    return False
