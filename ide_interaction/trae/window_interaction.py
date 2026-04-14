"""
Простой модуль для отправки текста в выбранное приложение с использованием PyAutoIt.
"""

import os
import json
import time
import autoit
from typing import Dict, Any, Optional
from ide_interaction.runtime_paths import get_trae_config_file

# Путь к файлу конфигурации
CONFIG_FILE = str(get_trae_config_file())


def load_window_info() -> Optional[Dict[str, Any]]:
    """
    Загружает информацию о выбранном окне из файла конфигурации

    Returns:
        dict: Информация об окне или None, если файл не найден
    """
    try:
        if not os.path.exists(CONFIG_FILE):
            print(f"Файл конфигурации не найден: {CONFIG_FILE}")
            return None

        with open(CONFIG_FILE, "r") as f:
            config = json.load(f)

        print(
            f"Загружена информация о окне: {config['title']} (HWND: {config['hwnd']})"
        )
        return config

    except Exception as e:
        print(f"Ошибка при загрузке конфигурации: {str(e)}")
        return None


def window_exists(title: str) -> bool:
    """
    Проверяет существование окна

    Args:
        title: Заголовок окна

    Returns:
        bool: True если окно существует, иначе False
    """
    try:
        return autoit.win_exists(title) > 0
    except Exception as e:
        print(f"Ошибка при проверке существования окна: {str(e)}")
        return False


def activate_window(title: str) -> bool:
    """
    Активирует окно и переносит на него фокус

    Args:
        title: Заголовок окна

    Returns:
        bool: True если успешно, иначе False
    """
    try:
        if not window_exists(title):
            print(f"Окно '{title}' не существует")
            return False

        # Активируем окно
        autoit.win_activate(title)

        # Ждем, пока окно станет активным
        # Даем небольшое время на активацию
        time.sleep(0.3)

        # Проверяем, что окно стало активным
        if not autoit.win_active(title):
            print(f"Не удалось активировать окно '{title}'")
            return False

        print(f"Окно '{title}' активировано")
        return True

    except Exception as e:
        print(f"Ошибка при активации окна: {str(e)}")
        return False


def send_text_to_window(title: str, text: str, with_focus: bool = False) -> bool:
    """
    Отправляет текст в указанное окно

    Args:
        title: Заголовок окна
        text: Текст для отправки
        with_focus: Если True, то перед отправкой активирует окно

    Returns:
        bool: True если успешно, иначе False
    """
    try:
        if not window_exists(title):
            print(f"Окно '{title}' не существует")
            return False

        # Если нужен перенос фокуса, активируем окно
        if with_focus:
            if not activate_window(title):
                return False

        # Отправляем текст в окно
        # Если окно не активно, AutoIt всё равно может отправить текст
        autoit.win_set_state(title, flag=0)  # Убеждаемся, что окно не свёрнуто

        # Получаем hwnd окна
        hwnd = autoit.win_get_handle(title)
        if not hwnd:
            print(f"Не удалось получить HWND окна '{title}'")
            return False

        # Отправляем текст в окно используя HWND
        print(f"Отправка текста в окно '{title}' (HWND: {hwnd}): '{text}'")
        result = autoit.control_send_by_handle(hwnd, 0, text)  # 0 вместо control ID
        print(f"Результат отправки текста: {result}")

        # Отправляем Enter
        autoit.control_send_by_handle(hwnd, 0, "{ENTER}")

        print(f"Текст '{text}' успешно отправлен в окно '{title}'")
        return True

    except Exception as e:
        print(f"Ошибка при отправке текста: {str(e)}")
        return False


def send_text_to_target_window(text: str, with_focus: bool = False) -> bool:
    """
    Отправляет текст в выбранное окно

    Args:
        text: Текст для отправки
        with_focus: Если True, то перед отправкой активирует окно

    Returns:
        bool: True если успешно, иначе False
    """
    # Загружаем информацию о выбранном окне
    window_info = load_window_info()
    if not window_info:
        print("Не удалось загрузить информацию о выбранном окне")
        return False

    # Получаем заголовок окна и отправляем текст
    title = window_info["title"]
    return send_text_to_window(title, text, with_focus)


def main():
    """Демонстрационная функция"""
    print(
        "Программа для отправки текста в выбранное приложение с использованием PyAutoIt"
    )

    # Проверяем, есть ли информация о выбранном окне
    window_info = load_window_info()
    if not window_info:
        print("Сначала выберите окно с помощью window_selector.py")
        return

    # Демонстрационный текст
    test_text = "Это тестовое сообщение отправлено через PyAutoIt"

    # Запустим оба режима поочередно
    modes = [
        {"name": "Без переноса фокуса", "focus": False},
        {"name": "С переносом фокуса", "focus": True},
    ]

    # Тестируем оба режима
    for mode in modes:
        print(f"\nТестируем режим: {mode['name']}")

        # Обратный отсчет
        print(f"Отправка текста через 3 секунды...")
        for i in range(3, 0, -1):
            print(f"{i}...")
            time.sleep(1)

        # Отправляем текст
        if send_text_to_target_window(test_text, mode["focus"]):
            print(f"Текст успешно отправлен в режиме {mode['name']}!")
        else:
            print(f"Не удалось отправить текст в режиме {mode['name']}")

        # Пауза между тестами
        time.sleep(2)


class WindowInteraction:
    """Класс для взаимодействия с окнами через AutoIt"""

    def __init__(self, hwnd=None):
        """Инициализация класса

        Args:
            hwnd: Идентификатор окна (HWND). Если None, то загружается из конфигурации.
        """
        # Загружаем информацию о окне из конфигурации
        self.window_info = load_window_info()

        # Если передан HWND, то используем его вместо загруженного из конфигурации
        if hwnd and self.window_info:
            self.window_info["hwnd"] = hwnd

    def load_config(self):
        """Загружает информацию о окне из конфигурационного файла"""
        self.window_info = load_window_info()
        return self.window_info is not None

    def send_text(self, text: str, with_focus: bool = False) -> bool:
        """Отправляет текст в выбранное окно

        Args:
            text: Текст для отправки
            with_focus: Если True, то перед отправкой активирует окно

        Returns:
            bool: True если успешно, иначе False
        """
        return send_text_to_target_window(text, with_focus)

    def window_exists(self, title: str = None) -> bool:
        """Проверяет существование окна

        Args:
            title: Заголовок окна, если None, то используется окно из конфигурации

        Returns:
            bool: True если окно существует, иначе False
        """
        if title is None and self.window_info:
            title = self.window_info.get("title")

        if title:
            return window_exists(title)
        return False

    def activate_window(self, title: str = None) -> bool:
        """Активирует окно и переносит на него фокус

        Args:
            title: Заголовок окна, если None, то используется окно из конфигурации

        Returns:
            bool: True если успешно, иначе False
        """
        if title is None and self.window_info:
            title = self.window_info.get("title")

        if title:
            return activate_window(title)
        return False

    def update_window_info(self) -> bool:
        """Обновляет информацию об окне (позиция, размер и т.д.)

        Returns:
            bool: True если успешно, иначе False
        """
        try:
            # Проверяем, что окно существует
            if not self.window_info or not self.window_exists():
                print(f"Окно не существует или не выбрано")
                return False

            # Получаем заголовок окна
            title = self.window_info.get("title")
            if not title:
                print("Не удалось получить заголовок окна")
                return False

            # Получаем позицию и размер окна
            position = get_window_pos(title)
            if not position:
                print(f"Не удалось получить позицию окна '{title}'")
                return False

            # Обновляем информацию в window_info
            self.window_info["rect"] = position
            print(f"Информация об окне '{title}' обновлена")
            return True

        except Exception as e:
            print(f"Ошибка при обновлении информации об окне: {str(e)}")
            return False

    def get_window_info(self) -> dict:
        """Возвращает информацию об окне

        Returns:
            dict: Информация об окне или пустой словарь, если информация недоступна
        """
        return self.window_info or {}

    def send_text_with_countdown(self, text: str, delay: int = 3) -> bool:
        """Отправляет текст в выбранное окно с обратным отсчётом

        Args:
            text: Текст для отправки
            delay: Задержка перед отправкой в секундах

        Returns:
            bool: True если успешно, иначе False
        """
        try:
            # Проверяем, что окно существует
            if not self.window_info or not self.window_exists():
                print(f"Окно не существует или не выбрано")
                return False

            # Ждем указанное время
            print(f"Отправка текста через {delay} секунд...")
            for i in range(delay, 0, -1):
                print(f"{i}...")
                time.sleep(1)

            # Отправляем текст
            return self.send_text(text, with_focus=True)

        except Exception as e:
            print(f"Ошибка при отправке текста с обратным отсчётом: {str(e)}")
            return False


if __name__ == "__main__":
    main()
