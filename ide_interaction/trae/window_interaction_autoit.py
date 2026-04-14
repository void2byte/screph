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


def get_window_pos(title: str) -> Optional[tuple]:
    """
    Получает позицию и размеры окна

    Args:
        title: Заголовок окна

    Returns:
        tuple: (x1, y1, x2, y2) - координаты левого верхнего и правого нижнего угла, или None в случае ошибки
    """
    try:
        if not window_exists(title):
            print(f"Окно '{title}' не найдено")
            return None

        # Получаем позицию окна
        pos = autoit.win_get_pos(title)
        # Возвращаем (x1, y1, x2, y2)
        x1 = pos[0]
        y1 = pos[1]
        x2 = pos[0] + pos[2]  # x + width
        y2 = pos[1] + pos[3]  # y + height

        print(f"Позиция окна '{title}': x1={x1}, y1={y1}, x2={x2}, y2={y2}")
        return (x1, y1, x2, y2)
    except Exception as e:
        print(f"Ошибка при получении позиции окна: {str(e)}")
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
        result = autoit.win_exists(title)
        print(f"Проверка существования окна '{title}': {result}")
        return result != 0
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
        print(f"Активация окна '{title}'")
        autoit.win_activate(title)

        # Ждем, пока окно станет активным (без дополнительного аргумента)
        time.sleep(1)  # Даем время на активацию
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

        # Убеждаемся, что окно не свёрнуто (0 = SW_SHOW)
        print(f"Установка состояния окна '{title}'")
        # autoit.win_set_state(title, 1)  # 1 = показать окно

        # Получаем hwnd окна
        hwnd = autoit.win_get_handle(title)
        if not hwnd:
            print(f"Не удалось получить HWND окна '{title}'")
            return False

        # Отправляем текст в окно используя HWND
        print(f"Отправка текста в окно '{title}' (HWND: {hwnd}): '{text}'")
        from send_text import send_text_LLM

        send_text_LLM(hwnd, text)

        # result = autoit.control_send_by_handle(hwnd, 0, text)  # 0 вместо control ID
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


if __name__ == "__main__":
    main()


class WindowInteraction:
    """
    Класс для взаимодействия с окнами Windows.
    Предоставляет методы для отправки текста, кликов и другого взаимодействия
    с выбранным окном без его активации.
    """

    def __init__(self, window_info=None):
        """
        Инициализация объекта для взаимодействия с окном

        Args:
            window_info: Информация о окне (может быть словарь или просто HWND)
        """
        # Обрабатываем случай, когда передан только HWND
        if isinstance(window_info, int):
            # Преобразуем HWND в словарь информации об окне
            hwnd = window_info
            # Получаем заголовок окна, если возможно
            try:
                import win32gui

                window_title = win32gui.GetWindowText(hwnd)
                self.window_info = {"hwnd": hwnd, "title": window_title}
                print(f"Загружена информация о окне: {window_title} (HWND: {hwnd})")
            except ImportError:
                # Если win32gui недоступен, сохраняем только HWND
                self.window_info = {"hwnd": hwnd}
                print(f"Загружен HWND окна: {hwnd}")
        else:
            # Стандартный случай - передан словарь
            self.window_info = window_info or {}
            if window_info:
                print(
                    f"Загружена информация о окне: {window_info.get('title', 'Неизвестное окно')} (HWND: {window_info.get('hwnd', 'Неизвестно')})"
                )

    def set_window_info(self, window_info):
        """
        Устанавливает информацию о окне

        Args:
            window_info: Словарь с информацией о окне
        """
        self.window_info = window_info
        print(
            f"Установлена информация о окне: {window_info.get('title', 'Неизвестное окно')} (HWND: {window_info.get('hwnd', 'Неизвестно')})"
        )

    def send_text(self, text, with_focus=False):
        """
        Отправляет текст в окно

        Args:
            text: Текст для отправки
            with_focus: Если True, активирует окно перед отправкой

        Returns:
            bool: True если успешно, иначе False
        """
        if not self.window_info:
            print("Информация о окне не установлена. Используйте set_window_info()")
            return False

        title = self.window_info.get("title")
        if not title:
            print("В информации о окне отсутствует заголовок")
            return False

        return send_text_to_window(title, text, with_focus)

    def send_text_with_countdown(self, text, delay=3):
        """
        Отправляет текст в окно после обратного отсчета

        Args:
            text: Текст для отправки
            delay: Задержка перед отправкой в секундах

        Returns:
            bool: True если успешно, иначе False
        """
        if not self.window_info:
            print("Информация о окне не установлена. Используйте set_window_info()")
            return False

        title = self.window_info.get("title")
        if not title:
            print("В информации о окне отсутствует заголовок")
            return False

        try:
            # Выводим обратный отсчет
            print(f"Отправка текста через {delay} секунд...")
            for i in range(delay, 0, -1):
                print(f"{i}...")
                import time

                time.sleep(1)

            # Загружаем информацию о окне снова, чтобы убедиться, что оно еще существует
            # Это копия кода из load_window_info, но без чтения файла
            try:
                import win32gui

                if not win32gui.IsWindow(self.window_info.get("hwnd", 0)):
                    print(
                        f"Окно с HWND {self.window_info.get('hwnd', 0)} больше не существует"
                    )
                    return False
            except ImportError:
                # Продолжаем без проверки, если win32gui недоступен
                pass

            # Отправляем текст
            return self.send_text(text, False)  # Отправляем без активации окна
        except Exception as e:
            print(f"Ошибка при отправке текста с обратным отсчетом: {str(e)}")
            return False

    def click_at_position(self, x, y, with_focus=False):
        """
        Отправляет клик в указанную позицию окна

        Args:
            x: Координата X внутри окна
            y: Координата Y внутри окна
            with_focus: Если True, активирует окно перед кликом

        Returns:
            bool: True если успешно, иначе False
        """
        if not self.window_info:
            print("Информация о окне не установлена. Используйте set_window_info()")
            return False

        hwnd = self.window_info.get("hwnd")
        if not hwnd:
            print("В информации о окне отсутствует HWND")
            return False

        # Если нужно активировать окно перед кликом
        if with_focus:
            title = self.window_info.get("title")
            if title and not activate_window(title):
                return False

        return click_at_position(hwnd, x, y)
