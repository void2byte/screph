"""
Модуль для выбора окна и получения его HWND.
Предоставляет графический интерфейс для выбора активных окон.
"""

import tkinter as tk
from tkinter import ttk
from tkinter import messagebox
import ctypes
from ctypes import wintypes
import win32gui
import win32con
import win32process
import json
import os
from ide_interaction.runtime_paths import get_trae_config_file

# Определение констант и структур для работы с Windows API
user32 = ctypes.WinDLL("user32", use_last_error=True)
WNDENUMPROC = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)

# Путь к файлу конфигурации
CONFIG_FILE = str(get_trae_config_file())


class WindowSelector:
    """
    Класс для выбора окна и получения его HWND
    """

    def __init__(self):
        """Инициализация интерфейса"""
        self.root = tk.Tk()
        self.root.title("Выбор окна")
        self.root.geometry("600x700")

        # Список окон и их HWND
        self.windows = []
        self.selected_hwnd = None
        self.selected_window_info = {}

        # Настройка интерфейса
        self.setup_ui()

        # Загрузка сохраненной конфигурации
        self.load_config()

    def setup_ui(self):
        """Настройка пользовательского интерфейса"""
        # Создаем основной фрейм
        main_frame = ttk.Frame(self.root, padding="10")
        main_frame.pack(fill=tk.BOTH, expand=True)

        # Заголовок
        ttk.Label(
            main_frame,
            text="Выбор окна для взаимодействия",
            font=("Helvetica", 14, "bold"),
        ).pack(pady=(0, 10))

        # Кнопка обновления списка окон
        ttk.Button(
            main_frame, text="Обновить список окон", command=self.refresh_window_list
        ).pack(pady=(0, 10))

        # Фрейм для списка окон
        list_frame = ttk.LabelFrame(main_frame, text="Доступные окна")
        list_frame.pack(fill=tk.BOTH, expand=True, pady=5)

        # Создаем список окон с прокруткой
        self.window_list_frame = ttk.Frame(list_frame)
        self.window_list_frame.pack(fill=tk.BOTH, expand=True, padx=5, pady=5)

        # Колонки для списка
        columns = ("hwnd", "title", "class_name")
        self.window_tree = ttk.Treeview(
            self.window_list_frame, columns=columns, show="headings"
        )

        # Настраиваем заголовки
        self.window_tree.heading("hwnd", text="HWND")
        self.window_tree.heading("title", text="Заголовок окна")
        self.window_tree.heading("class_name", text="Класс")

        # Настраиваем ширину колонок
        self.window_tree.column("hwnd", width=80, anchor=tk.W)
        self.window_tree.column("title", width=300, anchor=tk.W)
        self.window_tree.column("class_name", width=150, anchor=tk.W)

        # Добавляем прокрутку
        scrollbar = ttk.Scrollbar(
            self.window_list_frame, orient=tk.VERTICAL, command=self.window_tree.yview
        )
        self.window_tree.configure(yscroll=scrollbar.set)
        scrollbar.pack(side=tk.RIGHT, fill=tk.Y)
        self.window_tree.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)

        # Обработчик выбора окна
        self.window_tree.bind("<<TreeviewSelect>>", self.on_window_selected)

        # Фрейм для информации о выбранном окне
        info_frame = ttk.LabelFrame(main_frame, text="Информация о выбранном окне")
        info_frame.pack(fill=tk.X, pady=5)

        # Отображаем информацию о выбранном окне
        self.info_text = tk.Text(info_frame, height=4, wrap=tk.WORD)
        self.info_text.pack(fill=tk.BOTH, expand=True, padx=5, pady=5)
        self.info_text.config(state=tk.DISABLED)

        # Кнопки для сохранения выбора
        btn_frame = ttk.Frame(main_frame)
        btn_frame.pack(fill=tk.X, pady=10)

        ttk.Button(btn_frame, text="Сохранить выбор", command=self.save_selection).pack(
            side=tk.LEFT, padx=5
        )

        ttk.Button(btn_frame, text="Выход", command=self.root.quit).pack(
            side=tk.RIGHT, padx=5
        )

    def refresh_window_list(self):
        """Обновляет список доступных окон"""
        # Очищаем текущий список
        self.windows = []

        # Функция для перечисления окон
        def enum_windows_callback(hwnd, lParam):
            if win32gui.IsWindowVisible(hwnd) and win32gui.GetWindowText(hwnd):
                window_title = win32gui.GetWindowText(hwnd)
                window_class = win32gui.GetClassName(hwnd)

                # Получаем размеры и позицию окна
                rect = win32gui.GetWindowRect(hwnd)

                # Получаем pid процесса
                _, pid = win32process.GetWindowThreadProcessId(hwnd)

                self.windows.append(
                    {
                        "hwnd": hwnd,
                        "title": window_title,
                        "class_name": window_class,
                        "rect": rect,
                        "pid": pid,
                    }
                )
            return True

        # Перечисляем окна
        user32.EnumWindows(WNDENUMPROC(enum_windows_callback), 0)

        # Очищаем и заполняем список
        for item in self.window_tree.get_children():
            self.window_tree.delete(item)

        for window in self.windows:
            self.window_tree.insert(
                "",
                tk.END,
                values=(window["hwnd"], window["title"], window["class_name"]),
            )

    def on_window_selected(self, event):
        """Обработчик выбора окна из списка"""
        selected_items = self.window_tree.selection()
        if not selected_items:
            return

        item = selected_items[0]
        hwnd_str = self.window_tree.item(item, "values")[0]
        hwnd = int(hwnd_str)

        # Сохраняем выбранное окно
        self.selected_hwnd = hwnd

        # Находим информацию о выбранном окне
        for window in self.windows:
            if window["hwnd"] == hwnd:
                self.selected_window_info = window
                break

        # Обновляем информацию
        self.update_info_text()

    def update_info_text(self):
        """Обновляет текстовое поле с информацией о выбранном окне"""
        if not self.selected_window_info:
            return

        # Получаем информацию о позиции окна
        left, top, right, bottom = self.selected_window_info["rect"]
        width = right - left
        height = bottom - top

        # Рассчитываем позицию для поля ввода
        input_x = right - 100
        input_y = bottom - 100

        # Формируем текст
        info_text = f"HWND: {self.selected_hwnd}\n"
        info_text += f"Заголовок: {self.selected_window_info['title']}\n"
        info_text += f"Размер: {width}x{height}, Позиция: ({left}, {top})\n"
        info_text += f"Позиция для ввода: ({input_x}, {input_y})"

        # Обновляем текстовое поле
        self.info_text.config(state=tk.NORMAL)
        self.info_text.delete("1.0", tk.END)
        self.info_text.insert(tk.END, info_text)
        self.info_text.config(state=tk.DISABLED)

    def save_selection(self):
        """Сохраняет выбранное окно в конфигурацию"""
        if not self.selected_window_info:
            return

        # Создаем конфигурацию для сохранения
        config = {
            "hwnd": self.selected_hwnd,
            "title": self.selected_window_info["title"],
            "class_name": self.selected_window_info["class_name"],
            "rect": self.selected_window_info["rect"],
            "pid": self.selected_window_info["pid"],
        }

        # Сохраняем в файл
        try:
            with open(CONFIG_FILE, "w") as f:
                json.dump(config, f, indent=2)

            tk.messagebox.showinfo(
                "Успех", f"Информация о выбранном окне сохранена в {CONFIG_FILE}"
            )
        except Exception as e:
            tk.messagebox.showerror(
                "Ошибка", f"Не удалось сохранить конфигурацию: {str(e)}"
            )

    def load_config(self):
        """Загружает сохраненную конфигурацию"""
        if not os.path.exists(CONFIG_FILE):
            return

        try:
            with open(CONFIG_FILE, "r") as f:
                config = json.load(f)

            # Проверяем, существует ли окно с сохраненным HWND
            if win32gui.IsWindow(config["hwnd"]):
                self.selected_hwnd = config["hwnd"]
                self.selected_window_info = config
                self.update_info_text()

                # Обновляем список окон, чтобы выбрать сохраненное
                self.refresh_window_list()

                # Находим сохраненное окно в списке и выбираем его
                for item in self.window_tree.get_children():
                    hwnd_str = self.window_tree.item(item, "values")[0]
                    if int(hwnd_str) == self.selected_hwnd:
                        self.window_tree.selection_set(item)
                        self.window_tree.see(item)
                        break
        except Exception as e:
            print(f"Ошибка при загрузке конфигурации: {str(e)}")

    def get_selected_hwnd(self):
        """Возвращает HWND выбранного окна"""
        return self.selected_hwnd

    def get_selected_window_info(self):
        """Возвращает информацию о выбранном окне"""
        return self.selected_window_info


# Функция для запуска модуля как отдельного приложения
def main():
    app = WindowSelector()
    app.refresh_window_list()
    app.root.mainloop()


# Функция для запуска выбора окна из других модулей
def run_window_selector():
    """Запускает выбор окна для интеграции с IDE

    Returns:
        bool: True если окно успешно выбрано, иначе False
    """
    try:
        app = WindowSelector()
        app.refresh_window_list()
        app.root.mainloop()

        # Проверяем, было ли выбрано окно
        window_info = app.get_selected_window_info()
        if window_info and "hwnd" in window_info:
            return True
        return False
    except Exception as e:
        print(f"Ошибка при запуске выбора окна: {str(e)}")
        return False


if __name__ == "__main__":
    main()
