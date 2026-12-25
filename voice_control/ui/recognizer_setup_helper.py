import logging
from typing import Callable

from PySide6.QtCore import QCoreApplication, QUrl
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import QMessageBox, QWidget
from ui_common.non_blocking_dialogs import show_non_blocking_action_message
from voice_control.runtime_settings import (
    VoiceRecognizerRuntimeState,
    YandexRecognizerRuntimeSettings,
)

logger = logging.getLogger(__name__)


def _focus_settings(window: QWidget, recognizer_type: str) -> None:
    """Switches the settings window to the "Settings" tab and selects the required recognizer type."""
    try:
        if hasattr(window, "recognition_widget"):
            # Index 1 corresponds to the "Settings" tab
            window.recognition_widget.tab_widget.setCurrentIndex(1)
            st = getattr(window.recognition_widget, "settings_tab", None)
            if st and hasattr(st, "recognizer_type_combo"):
                idx = st.recognizer_type_combo.findData(recognizer_type)
                if idx != -1:
                    st.recognizer_type_combo.setCurrentIndex(idx)
    except Exception as focus_err:
        logger.warning(
            f"Failed to focus the settings tab ({recognizer_type}): {focus_err}"
        )


def prompt_yandex_requirements(
    parent: QWidget, settings_manager, open_settings_cb: Callable[[], QWidget]
) -> None:
    """Shows the Yandex setup dialog, distinguishing local mode from backend mode."""
    yandex_settings = YandexRecognizerRuntimeSettings.load(settings_manager)
    use_backend = yandex_settings.use_backend
    title = QCoreApplication.translate("RecognizerSetupHelper", "Настройка Yandex SpeechKit")
    if use_backend:
        msg = QCoreApplication.translate("RecognizerSetupHelper", 
            "Распознаватель не загружен. Проверьте токен пользователя и URL бэкенда в настройках."
        )
    else:
        msg = QCoreApplication.translate("RecognizerSetupHelper", 
            "Распознаватель не загружен. Установите API‑ключ Yandex SpeechKit в настройках."
        )

    box = QMessageBox(parent)
    box.setIcon(QMessageBox.Warning)
    box.setWindowTitle(title)
    box.setText(msg)
    box.setInformativeText(
        QCoreApplication.translate("RecognizerSetupHelper", "Вы также можете использовать офлайн‑распознавание Vosk.")
    )
    open_btn = box.addButton(QCoreApplication.translate("RecognizerSetupHelper", "Открыть настройки Yandex"), QMessageBox.AcceptRole)
    vosk_btn = box.addButton(QCoreApplication.translate("RecognizerSetupHelper", "Перейти к Vosk"), QMessageBox.ActionRole)
    cancel_btn = box.addButton(QCoreApplication.translate("RecognizerSetupHelper", "Отмена"), QMessageBox.RejectRole)
    show_non_blocking_action_message(
        box,
        {
            open_btn: lambda: _focus_settings(open_settings_cb(), "yandex"),
            vosk_btn: lambda: _focus_settings(open_settings_cb(), "vosk"),
        },
    )


def prompt_vosk_requirements(
    parent: QWidget, settings_manager, open_settings_cb: Callable[[], QWidget]
) -> None:
    """Shows a dialog for setting up/loading the Vosk model."""
    title = QCoreApplication.translate("RecognizerSetupHelper", "Настройка Vosk")
    msg = QCoreApplication.translate("RecognizerSetupHelper", 
        "Модель Vosk не найдена или не указана. Укажите путь к модели или скачайте подходящую."
    )

    box = QMessageBox(parent)
    box.setIcon(QMessageBox.Warning)
    box.setWindowTitle(title)
    box.setText(msg)
    box.setInformativeText(
        QCoreApplication.translate("RecognizerSetupHelper", "Либо выберите облачный распознаватель Yandex с API‑ключом.")
    )
    open_btn = box.addButton(QCoreApplication.translate("RecognizerSetupHelper", "Открыть настройки Vosk"), QMessageBox.AcceptRole)
    yandex_btn = box.addButton(QCoreApplication.translate("RecognizerSetupHelper", "Перейти к Yandex"), QMessageBox.ActionRole)
    cancel_btn = box.addButton(QCoreApplication.translate("RecognizerSetupHelper", "Отмена"), QMessageBox.RejectRole)
    show_non_blocking_action_message(
        box,
        {
            open_btn: lambda: _focus_settings(open_settings_cb(), "vosk"),
            yandex_btn: lambda: _focus_settings(open_settings_cb(), "yandex"),
        },
    )


def prompt_generic_requirements(
    parent: QWidget, open_settings_cb: Callable[[], QWidget]
) -> None:
    """Shows a generic dialog for an unknown recognizer type."""
    box = QMessageBox(parent)
    box.setIcon(QMessageBox.Warning)
    box.setWindowTitle(QCoreApplication.translate("RecognizerSetupHelper", "Настройка распознавания речи"))
    box.setText(
        QCoreApplication.translate("RecognizerSetupHelper", 
            "Не удалось загрузить распознаватель. Откройте настройки для проверки конфигурации."
        )
    )
    open_btn = box.addButton(QCoreApplication.translate("RecognizerSetupHelper", "Открыть настройки"), QMessageBox.AcceptRole)
    cancel_btn = box.addButton(QCoreApplication.translate("RecognizerSetupHelper", "Отмена"), QMessageBox.RejectRole)
    show_non_blocking_action_message(box, {open_btn: open_settings_cb})


def prompt_recognizer_setup(
    parent: QWidget, settings_manager, open_settings_cb: Callable[[], QWidget]
) -> None:
    """Invokes the matching settings dialog depending on the recognizer type."""
    try:
        recognizer_type = VoiceRecognizerRuntimeState.load(
            settings_manager
        ).recognizer_type
        if recognizer_type == "yandex":
            prompt_yandex_requirements(parent, settings_manager, open_settings_cb)
        elif recognizer_type == "vosk":
            prompt_vosk_requirements(parent, settings_manager, open_settings_cb)
        else:
            prompt_generic_requirements(parent, open_settings_cb)
    except Exception as e:
        logger.warning(f"Error while showing the recognizer setup dialog: {e}")


def prompt_microphone_not_found(parent: QWidget) -> None:
    """Shows a dialog if no microphones are found."""
    try:
        box = QMessageBox(parent)
        box.setIcon(QMessageBox.Warning)
        box.setWindowTitle(QCoreApplication.translate("RecognizerSetupHelper", "Микрофон не найден"))
        box.setText(
            QCoreApplication.translate("RecognizerSetupHelper", 
                "Не найдены устройства ввода. Проверьте подключение и настройки звука."
            )
        )
        help_btn = box.addButton(QCoreApplication.translate("RecognizerSetupHelper", "Открыть настройки звука"), QMessageBox.ActionRole)
        close_btn = box.addButton(QCoreApplication.translate("RecognizerSetupHelper", "Закрыть"), QMessageBox.RejectRole)
        show_non_blocking_action_message(
            box, {help_btn: lambda: QDesktopServices.openUrl(QUrl("ms-settings:sound"))}
        )
    except Exception as e:
        logger.warning(f"Error while showing the no-microphone dialog: {e}")
