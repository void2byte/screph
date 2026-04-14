import logging
from typing import Callable

from PySide6.QtWidgets import QMessageBox, QWidget
from PySide6.QtCore import Qt

logger = logging.getLogger(__name__)


def _focus_settings(window: QWidget, recognizer_type: str) -> None:
    """Переключает окно настроек на вкладку "Настройки" и выбирает нужный тип распознавателя."""
    try:
        if hasattr(window, "recognition_widget"):
            # Индекс 1 соответствует вкладке "Настройки"
            window.recognition_widget.tab_widget.setCurrentIndex(1)
            st = getattr(window.recognition_widget, "settings_tab", None)
            if st and hasattr(st, "recognizer_type_combo"):
                idx = st.recognizer_type_combo.findData(recognizer_type)
                if idx != -1:
                    st.recognizer_type_combo.setCurrentIndex(idx)
    except Exception as focus_err:
        logger.warning(
            f"Не удалось сфокусировать вкладку настроек ({recognizer_type}): {focus_err}"
        )


def prompt_yandex_requirements(
    parent: QWidget, settings_manager, open_settings_cb: Callable[[], QWidget]
) -> None:
    """Показывает диалог для настройки Yandex, различая локальный режим и бэкенд."""
    yandex_settings = settings_manager.get_setting("voice_recognition.yandex", {}) or {}
    use_backend = bool(yandex_settings.get("use_backend", False))
    title = parent.tr("Настройка Yandex SpeechKit")
    if use_backend:
        msg = parent.tr(
            "Распознаватель не загружен. Проверьте токен пользователя и URL бэкенда в настройках."
        )
    else:
        msg = parent.tr(
            "Распознаватель не загружен. Установите API‑ключ Yandex SpeechKit в настройках."
        )

    box = QMessageBox(parent)
    box.setIcon(QMessageBox.Warning)
    box.setWindowTitle(title)
    box.setText(msg)
    box.setInformativeText(
        parent.tr("Вы также можете использовать офлайн‑распознавание Vosk.")
    )
    box.setWindowModality(Qt.ApplicationModal)
    open_btn = box.addButton(
        parent.tr("Открыть настройки Yandex"), QMessageBox.AcceptRole
    )
    vosk_btn = box.addButton(parent.tr("Перейти к Vosk"), QMessageBox.ActionRole)
    cancel_btn = box.addButton(parent.tr("Отмена"), QMessageBox.RejectRole)
    box.exec()
    clicked = box.clickedButton()
    if clicked == open_btn:
        w = open_settings_cb()
        _focus_settings(w, "yandex")
    elif clicked == vosk_btn:
        w = open_settings_cb()
        _focus_settings(w, "vosk")


def prompt_vosk_requirements(
    parent: QWidget, settings_manager, open_settings_cb: Callable[[], QWidget]
) -> None:
    """Показывает диалог для настройки/загрузки модели Vosk."""
    title = parent.tr("Настройка Vosk")
    msg = parent.tr(
        "Модель Vosk не найдена или не указана. Укажите путь к модели или скачайте подходящую."
    )

    box = QMessageBox(parent)
    box.setIcon(QMessageBox.Warning)
    box.setWindowTitle(title)
    box.setText(msg)
    box.setInformativeText(
        parent.tr("Либо выберите облачный распознаватель Yandex с API‑ключом.")
    )
    box.setWindowModality(Qt.ApplicationModal)
    open_btn = box.addButton(
        parent.tr("Открыть настройки Vosk"), QMessageBox.AcceptRole
    )
    yandex_btn = box.addButton(parent.tr("Перейти к Yandex"), QMessageBox.ActionRole)
    cancel_btn = box.addButton(parent.tr("Отмена"), QMessageBox.RejectRole)
    box.exec()
    clicked = box.clickedButton()
    if clicked == open_btn:
        w = open_settings_cb()
        _focus_settings(w, "vosk")
    elif clicked == yandex_btn:
        w = open_settings_cb()
        _focus_settings(w, "yandex")


def prompt_generic_requirements(
    parent: QWidget, open_settings_cb: Callable[[], QWidget]
) -> None:
    """Показывает общий диалог для неизвестного типа распознавателя."""
    box = QMessageBox(parent)
    box.setIcon(QMessageBox.Warning)
    box.setWindowTitle(parent.tr("Настройка распознавания речи"))
    box.setText(
        parent.tr(
            "Не удалось загрузить распознаватель. Откройте настройки для проверки конфигурации."
        )
    )
    box.setWindowModality(Qt.ApplicationModal)
    open_btn = box.addButton(parent.tr("Открыть настройки"), QMessageBox.AcceptRole)
    cancel_btn = box.addButton(parent.tr("Отмена"), QMessageBox.RejectRole)
    box.exec()
    if box.clickedButton() == open_btn:
        open_settings_cb()


def prompt_recognizer_setup(
    parent: QWidget, settings_manager, open_settings_cb: Callable[[], QWidget]
) -> None:
    """Вызывает соответствующий диалог настроек в зависимости от типа распознавателя."""
    try:
        recognizer_type = settings_manager.get_setting(
            "voice_recognition.recognizer_type", "vosk"
        )
        if recognizer_type == "yandex":
            prompt_yandex_requirements(parent, settings_manager, open_settings_cb)
        elif recognizer_type == "vosk":
            prompt_vosk_requirements(parent, settings_manager, open_settings_cb)
        else:
            prompt_generic_requirements(parent, open_settings_cb)
    except Exception as e:
        logger.warning(f"Ошибка при показе диалога настройки распознавателя: {e}")


def prompt_microphone_not_found(parent: QWidget) -> None:
    """Показывает диалог, если микрофоны не найдены."""
    try:
        box = QMessageBox(parent)
        box.setIcon(QMessageBox.Warning)
        box.setWindowTitle(parent.tr("Микрофон не найден"))
        box.setText(
            parent.tr(
                "Не найдены устройства ввода. Проверьте подключение и настройки звука."
            )
        )
        box.setWindowModality(Qt.ApplicationModal)
        help_btn = box.addButton(
            parent.tr("Открыть настройки звука"), QMessageBox.ActionRole
        )
        close_btn = box.addButton(parent.tr("Закрыть"), QMessageBox.RejectRole)
        box.exec()
        if box.clickedButton() == help_btn:
            try:
                # Открытие системных настроек звука (Windows)
                QDesktopServices.openUrl(QUrl("ms-settings:sound"))
            except Exception as url_err:
                logger.warning(
                    f"Не удалось открыть системные настройки звука: {url_err}"
                )
    except Exception as e:
        logger.warning(f"Ошибка при показе диалога отсутствия микрофона: {e}")
