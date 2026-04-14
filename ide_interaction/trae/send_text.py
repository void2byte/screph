#!/usr/bin/env python
# -*- coding: utf-8 -*-

"""
Тестирование разных методов отправки текста в окно без активации.
Различные подходы с использованием WinAPI.
"""

import os
import sys
import json
import time
import ctypes
import pyperclip
from ide_interaction.runtime_paths import get_trae_config_file

# Константы Windows для сообщений
WM_LBUTTONDOWN = 0x0201
WM_LBUTTONUP = 0x0202
WM_MOUSEMOVE = 0x0200
WM_CHAR = 0x0102
WM_SETTEXT = 0x000C

# Флаги для кнопок мыши
MK_LBUTTON = 0x0001

# Загружаем Windows API функции
user32 = ctypes.WinDLL("user32")

# Путь к файлу конфигурации
CONFIG_FILE = str(get_trae_config_file())


def _load_window_info():
    """Загружает информацию о выбранном окне из файла конфигурации"""
    try:
        if not os.path.exists(CONFIG_FILE):
            print(f"Файл конфигурации не найден: {CONFIG_FILE}")
            return None

        with open(CONFIG_FILE, "r") as f:
            config = json.load(f)

        print(
            f"Загружена информация о окне: {config.get('title', 'Неизвестное окно')} (HWND: {config.get('hwnd', 'Неизвестно')})"
        )
        return config

    except Exception as e:
        print(f"Ошибка при загрузке конфигурации: {str(e)}")
        return None


def check_window_exists(hwnd):
    """Проверяет существование окна по hwnd"""
    try:
        user32 = ctypes.WinDLL("user32")
        if user32.IsWindow(hwnd):
            print(f"Окно с HWND {hwnd} существует")
            return True
        else:
            print(f"Окно с HWND {hwnd} не существует")
            return False
    except Exception as e:
        print(f"Ошибка при проверке существования окна: {str(e)}")
        return False


def _send_text(hwnd, text):
    """Отправляет текст посимвольно через WM_CHAR"""
    WM_CHAR = 0x0102
    success = True

    for char in text:
        char_code = ord(char)
        result = user32.SendMessageW(hwnd, WM_CHAR, char_code, 0)
        if result == 0:
            success = False
            print(f"Ошибка при отправке символа '{char}'")
        time.sleep(0.01)

    print(
        f"Метод WM_CHAR: текст {'успешно отправлен' if success else 'отправлен с ошибками'}"
    )
    return success


def _click_at_position(hwnd, x, y):
    """Отправляет клик в указанную позицию окна"""
    try:
        user32 = ctypes.WinDLL("user32")

        # Преобразуем координаты в lParam формат (младшие 16 бит - x, старшие - y)
        lParam = (y << 16) | (x & 0xFFFF)

        print(f"Отправка клика в координаты ({x}, {y}) окна с HWND {hwnd}")

        # Отправляем сообщение о перемещении мыши
        user32.PostMessageW(hwnd, WM_MOUSEMOVE, 0, lParam)
        time.sleep(0.05)

        # Отправляем сообщение о нажатии кнопки мыши
        result_down = user32.PostMessageW(hwnd, WM_LBUTTONDOWN, MK_LBUTTON, lParam)
        time.sleep(0.1)

        # Отправляем сообщение об отпускании кнопки мыши
        result_up = user32.PostMessageW(hwnd, WM_LBUTTONUP, 0, lParam)

        if result_down and result_up:
            print("Событие клика успешно отправлено")
            return True
        else:
            print(f"Ошибка отправки события: down={result_down}, up={result_up}")
            return False

    except Exception as e:
        print(f"Ошибка при отправке клика: {str(e)}")
        return False


def send_text_LLM(hwnd, text):
    # проверяем, что окно существует
    if not check_window_exists(hwnd):
        print(f"Окно с HWND {hwnd} не существует")
        return False

    try:

        _click_at_position(hwnd, 1600, 950)

        print("\n2. Метод WM_CHAR")
        _send_text(hwnd, text)
        time.sleep(1)
    except Exception as e:
        print(f"Ошибка при отправке текста: {str(e)}")
