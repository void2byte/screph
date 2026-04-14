"""
Главный модуль для запуска приложения Trae.
Объединяет функциональность выбора окна и взаимодействия с ним.
"""

import os
import sys
from pathlib import Path
import tkinter as tk
from tkinter import ttk, messagebox

import subprocess
import json
import time
import logging
import datetime
from ide_interaction.runtime_paths import get_trae_config_file, get_trae_log_dir

try:
    import pyperclip
except Exception:
    pyperclip = None

_RUN_AS_SCRIPT = __package__ in (None, "")
if _RUN_AS_SCRIPT:
    project_root = Path(__file__).resolve().parents[2]
    sys.path.insert(0, str(project_root))
    from ide_interaction.code_interaction import CodeInteractionBase
    try:
        from ide_interaction.trae.window_selector import WindowSelector
    except Exception:
        WindowSelector = None
    try:
        from ide_interaction.trae.window_interaction_autoit import WindowInteraction
    except Exception:
        WindowInteraction = None
else:
    from ..code_interaction import CodeInteractionBase
    try:
        from .window_selector import WindowSelector
    except Exception:
        WindowSelector = None
    try:
        from .window_interaction_autoit import WindowInteraction
    except Exception:
        WindowInteraction = None

# Настройка логирования
# Создаем папку для логов, если её нет
logs_dir = get_trae_log_dir()
logs_dir.mkdir(parents=True, exist_ok=True)

# Формируем имя лог-файла с текущей датой
log_filename = os.path.join(
    str(logs_dir), f"trae_{datetime.datetime.now().strftime('%Y%m%d_%H%M%S')}.log"
)

# Настраиваем логгер
logging.basicConfig(
    level=logging.DEBUG,
    format="%(asctime)s - %(name)s - %(levelname)s - %(message)s",
    handlers=[
        logging.FileHandler(log_filename, encoding="utf-8"),
        logging.StreamHandler(),
    ],
)

# Создаем логгер для модуля
logger = logging.getLogger("trae")
logger.info(f"Запуск приложения Trae. Лог будет сохранен в {log_filename}")

# Путь к файлу конфигурации
CONFIG_FILE = str(get_trae_config_file())


class TraeApp:
    """
    Главное приложение Trae для выбора окна и взаимодействия с ним
    """

    def __init__(self):
        """Инициализация приложения"""
        logger.info("Инициализация класса TraeApp")

        try:
            self.root = tk.Tk()
            self.root.title("Взаимодействие с окнами")
            self.root.geometry("650x500")
            logger.debug("Создано главное окно Tkinter")

            # Создаем объекты для работы с окнами
            self.interaction = None
            self.selected_hwnd = None
            self.window_info = {}

            # Настраиваем интерфейс
            logger.info("Начало настройки интерфейса")
            self.setup_ui()
            logger.info("Интерфейс настроен успешно")

            # Загружаем сохраненную конфигурацию
            logger.info("Попытка загрузки конфигурации")
            self.load_config()
        except Exception as e:
            logger.error(f"Ошибка при инициализации приложения: {str(e)}")


class TraeInteraction(CodeInteractionBase):
    mode = "trae"
    display_name = "Trae"

    def open(self, workspace: Path | None = None) -> bool:
        try:
            subprocess.Popen([sys.executable, "-m", "ide_interaction.trae.trae_main"])
            return True
        except Exception:
            logger.exception("Не удалось открыть Trae")
            return False

    def setup_ui(self):
        """Настройка пользовательского интерфейса"""
        # Основной фрейм
        main_frame = ttk.Frame(self.root, padding="10")
        main_frame.pack(fill=tk.BOTH, expand=True)

        # Заголовок
        ttk.Label(
            main_frame, text="Взаимодействие с окнами", font=("Helvetica", 14, "bold")
        ).pack(pady=(0, 10))

        # Создаем вкладки
        notebook = ttk.Notebook(main_frame)
        notebook.pack(fill=tk.BOTH, expand=True)

        # Вкладка выбора окна
        window_frame = ttk.Frame(notebook, padding="10")
        notebook.add(window_frame, text="Выбор окна")
        self.setup_window_tab(window_frame)

        # Вкладка отправки текста
        interaction_frame = ttk.Frame(notebook, padding="10")
        notebook.add(interaction_frame, text="Отправка текста")
        self.setup_interaction_tab(interaction_frame)

        # Вкладка настроек
        settings_frame = ttk.Frame(notebook, padding="10")
        notebook.add(settings_frame, text="Настройки")
        self.setup_settings_tab(settings_frame)

        # Кнопки внизу
        btn_frame = ttk.Frame(main_frame)
        btn_frame.pack(fill=tk.X, pady=10)

        ttk.Button(btn_frame, text="Выход", command=self.root.quit).pack(
            side=tk.RIGHT, padx=5
        )

    def setup_window_tab(self, parent):
        """Настройка вкладки выбора окна"""
        # Кнопка для запуска выбора окна
        ttk.Button(
            parent, text="Открыть селектор окон", command=self.open_window_selector
        ).pack(pady=(0, 10))

        # Фрейм для отображения информации о выбранном окне
        info_frame = ttk.LabelFrame(parent, text="Информация о выбранном окне")
        info_frame.pack(fill=tk.BOTH, expand=True, pady=5)

        # Текстовое поле для информации
        self.window_info_text = tk.Text(info_frame, height=8, wrap=tk.WORD)
        self.window_info_text.pack(fill=tk.BOTH, expand=True, padx=5, pady=5)
        self.window_info_text.config(state=tk.DISABLED)

        # Кнопка для обновления информации
        ttk.Button(
            parent, text="Обновить информацию об окне", command=self.update_window_info
        ).pack(pady=5)

    def setup_interaction_tab(self, parent):
        """Настройка вкладки отправки текста"""
        # Фрейм для отправки текста
        send_frame = ttk.LabelFrame(parent, text="Отправка текста в выбранное окно")
        send_frame.pack(fill=tk.BOTH, expand=True, pady=5)

        # Текстовое поле для ввода текста
        text_frame = ttk.Frame(send_frame)
        text_frame.pack(fill=tk.BOTH, expand=True, padx=5, pady=5)

        ttk.Label(text_frame, text="Текст для отправки:").pack(
            anchor=tk.W, padx=5, pady=2
        )

        self.text_input = tk.Text(text_frame, height=8, wrap=tk.WORD)
        self.text_input.pack(fill=tk.BOTH, expand=True, padx=5, pady=5)

        # Фрейм для опций отправки
        options_frame = ttk.Frame(send_frame)
        options_frame.pack(fill=tk.X, padx=5, pady=5)

        ttk.Label(options_frame, text="Задержка перед отправкой (сек):").pack(
            side=tk.LEFT, padx=(0, 5)
        )
        self.delay_var = tk.StringVar(value="3")
        ttk.Spinbox(
            options_frame, from_=1, to=10, textvariable=self.delay_var, width=5
        ).pack(side=tk.LEFT)

        # Фрейм для кнопок
        btn_frame = ttk.Frame(send_frame)
        btn_frame.pack(fill=tk.X, padx=5, pady=5)

        ttk.Button(
            btn_frame,
            text="Отправить из буфера обмена",
            command=self.send_from_clipboard,
        ).pack(side=tk.LEFT, padx=5)

        ttk.Button(btn_frame, text="Отправить текст", command=self.send_text).pack(
            side=tk.RIGHT, padx=5
        )

        # Статус отправки
        self.status_var = tk.StringVar(value="Готов к отправке")
        ttk.Label(
            parent, textvariable=self.status_var, font=("Helvetica", 10, "italic")
        ).pack(pady=5)

    def setup_settings_tab(self, parent):
        """Настройка вкладки настроек"""
        # Фрейм для позиции курсора
        cursor_frame = ttk.LabelFrame(parent, text="Настройка позиции курсора")
        cursor_frame.pack(fill=tk.X, pady=5)

        ttk.Label(
            cursor_frame,
            text="По умолчанию курсор устанавливается на 100 пикселей левее и выше от правого нижнего угла окна.",
            wraplength=550,
        ).pack(padx=5, pady=5)

        offset_frame = ttk.Frame(cursor_frame)
        offset_frame.pack(fill=tk.X, padx=5, pady=5)

        ttk.Label(offset_frame, text="Смещение X:").pack(side=tk.LEFT, padx=(0, 5))
        self.offset_x_var = tk.StringVar(value="100")
        ttk.Entry(offset_frame, textvariable=self.offset_x_var, width=5).pack(
            side=tk.LEFT, padx=(0, 10)
        )

        ttk.Label(offset_frame, text="Смещение Y:").pack(side=tk.LEFT, padx=(0, 5))
        self.offset_y_var = tk.StringVar(value="100")
        ttk.Entry(offset_frame, textvariable=self.offset_y_var, width=5).pack(
            side=tk.LEFT
        )

        ttk.Button(
            cursor_frame,
            text="Проверить позицию курсора",
            command=self.test_cursor_position,
        ).pack(padx=5, pady=5)

        # Фрейм для дополнительных настроек
        extra_frame = ttk.LabelFrame(parent, text="Дополнительные настройки")
        extra_frame.pack(fill=tk.X, pady=5)

        # Автоматически очищать текстовое поле после отправки
        self.clear_after_send_var = tk.BooleanVar(value=True)
        ttk.Checkbutton(
            extra_frame,
            text="Очищать текстовое поле после отправки",
            variable=self.clear_after_send_var,
        ).pack(anchor=tk.W, padx=5, pady=5)

        # Использовать Enter для отправки
        self.use_enter_var = tk.BooleanVar(value=True)
        ttk.Checkbutton(
            extra_frame,
            text="Нажимать Enter после вставки текста",
            variable=self.use_enter_var,
        ).pack(anchor=tk.W, padx=5, pady=5)

        # Кнопки для сохранения настроек
        ttk.Button(parent, text="Сохранить настройки", command=self.save_settings).pack(
            pady=10
        )

    def open_window_selector(self):
        """Открывает селектор окон"""
        if WindowSelector is None:
            self.status_var.set(
                "Не удалось открыть селектор окон: отсутствуют зависимости (pywin32)."
            )
            messagebox.showerror(
                "Селектор окон недоступен",
                "Не удалось импортировать модуль выбора окна. Установите зависимости (pywin32).",
            )
            return

        # Создаем объект селектора
        selector = WindowSelector()
        selector.refresh_window_list()

        # Добавляем обработчик закрытия окна селектора
        def on_selector_close():
            # Уничтожаем окно селектора
            selector.root.destroy()

            # Обновляем информацию в главном окне после закрытия селектора с небольшой задержкой
            self.root.after(100, self.refresh_after_selection)

        # Переопределяем действие при закрытии окна
        selector.root.protocol("WM_DELETE_WINDOW", on_selector_close)

        # Переопределяем метод сохранения выбора
        original_save_selection = selector.save_selection

        def enhanced_save_selection():
            # Вызываем оригинальный метод
            original_save_selection()

            # Закрываем окно селектора
            on_selector_close()

        # Заменяем метод сохранения
        selector.save_selection = enhanced_save_selection

        # Запускаем главный цикл
        selector.root.mainloop()

    def refresh_after_selection(self):
        """Обновляет информацию после выбора окна в селекторе"""
        # Загружаем конфигурацию
        if self.load_config():
            # Выводим уведомление об успешном обновлении
            self.status_var.set("Выбрано новое окно! Информация обновлена.")

            # Показываем messagebox с информацией
            messagebox.showinfo(
                "Окно выбрано",
                f"Выбрано окно: {self.window_info['title']}\nHWND: {self.selected_hwnd}",
            )

    def load_config(self):
        """
        Загружает конфигурацию

        Returns:
            bool: True если загрузка успешна, иначе False
        """
        logger.info(f"Начало загрузки конфигурации из {CONFIG_FILE}")

        if not os.path.exists(CONFIG_FILE):
            logger.warning(f"Файл конфигурации не найден: {CONFIG_FILE}")
            self.status_var.set("Конфигурация не найдена. Выберите окно.")
            return False

        try:
            # Загружаем конфигурацию из файла
            logger.debug(f"Чтение файла конфигурации...")
            with open(CONFIG_FILE, "r") as f:
                config = json.load(f)

            logger.debug(f"Загруженная конфигурация: {config}")

            # Проверяем существует ли выбранное окно
            logger.debug(f"Проверка существования окна с HWND: {config['hwnd']}")
            try:
                import win32gui

                if not win32gui.IsWindow(config["hwnd"]):
                    logger.warning(f"Окно с HWND {config['hwnd']} больше не существует")
                    self.status_var.set(
                        f"Окно с HWND {config['hwnd']} больше не существует. Выберите новое окно."
                    )
                    return False
                logger.debug(f"Окно с HWND {config['hwnd']} существует")
            except ImportError as ie:
                logger.error(f"Ошибка при импорте win32gui: {str(ie)}")
                # Продолжаем без проверки окна
                logger.warning("Продолжаем без проверки окна")

            # Сохраняем информацию
            logger.debug("Сохранение информации об окне")
            self.selected_hwnd = config["hwnd"]
            self.window_info = config

            # Создаем объект для взаимодействия
            logger.debug("Создание объекта WindowInteraction")
            if WindowInteraction is None:
                self.interaction = None
                self.status_var.set(
                    "Взаимодействие с окном недоступно: отсутствуют зависимости (autoit)."
                )
            else:
                self.interaction = WindowInteraction(self.selected_hwnd)

            # Обновляем информацию в интерфейсе
            logger.debug("Вызов метода обновления информации в интерфейсе")
            self.update_window_info_text()

            logger.info("Конфигурация успешно загружена")
            self.status_var.set("Конфигурация загружена успешно")
            return True

        except Exception as e:
            logger.error(f"Ошибка при загрузке конфигурации: {str(e)}")
            self.status_var.set(f"Ошибка при загрузке конфигурации: {str(e)}")
            return False

    def update_window_info_text(self):
        """Обновляет текстовое поле с информацией о выбранном окне"""
        logger.info("Вызов метода update_window_info_text")

        if not self.window_info:
            logger.warning("Отсутствует информация об окне (self.window_info пуст)")
            return

        try:
            logger.debug(f"window_info: {self.window_info}")

            # Разблокируем текстовое поле для редактирования
            logger.debug("Разблокировка текстового поля")
            self.window_info_text.config(state=tk.NORMAL)

            # Очищаем содержимое
            logger.debug("Очистка текстового поля")
            self.window_info_text.delete(1.0, tk.END)

            # Получаем данные о позиции и размере
            logger.debug("Получение информации о позиции и размере")
            rect = self.window_info.get("rect", [-1, -1, -1, -1])
            logger.debug(f"rect = {rect}")

            x, y = rect[0], rect[1]
            width, height = rect[2] - rect[0], (
                rect[3] - rect[1] if len(rect) >= 4 else (0, 0)
            )
            logger.debug(f"position: x={x}, y={y}, width={width}, height={height}")

            # Формируем информацию об окне
            logger.debug("Формирование информации об окне")
            window_info_str = f"""Заголовок: {self.window_info.get('title', 'Не указан')}
Класс: {self.window_info.get('class_name', 'Не указан')}
HWND: {self.window_info.get('hwnd', 'Не указан')}
PID: {self.window_info.get('pid', 'Не указан')}
Позиция: x={x}, y={y}
Размер: ширина={width}, высота={height}
"""

            # Вставляем информацию
            logger.debug("Вставка информации в текстовое поле")
            self.window_info_text.insert(tk.END, window_info_str)

            # Блокируем текстовое поле
            logger.debug("Блокировка текстового поля")
            self.window_info_text.config(state=tk.DISABLED)

            logger.info("Успешное обновление информации об окне")
        except Exception as e:
            logger.error(f"Ошибка при обновлении информации об окне: {str(e)}")

    def update_window_info(self):
        """Обновляет информацию о выбранном окне"""
        if not self.interaction:
            self.status_var.set("Окно не выбрано. Используйте селектор окон.")
            return

        if self.interaction.update_window_info():
            self.window_info = self.interaction.get_window_info()
            self.update_window_info_text()
            self.status_var.set("Информация об окне обновлена")
        else:
            self.status_var.set("Не удалось обновить информацию об окне")

    def update_window_info_text(self):
        """Обновляет текстовое поле с информацией о выбранном окне"""
        if not self.window_info:
            return

        # Получаем информацию о позиции окна
        left, top, right, bottom = self.window_info["rect"]
        width = right - left
        height = bottom - top

        # Рассчитываем позицию для поля ввода
        try:
            offset_x = int(self.offset_x_var.get())
            offset_y = int(self.offset_y_var.get())
        except ValueError:
            offset_x = 100
            offset_y = 100

        input_x = right - offset_x
        input_y = bottom - offset_y

        # Формируем текст
        info_text = f"HWND: {self.selected_hwnd}\n"
        info_text += f"Заголовок: {self.window_info['title']}\n"
        info_text += f"Класс: {self.window_info['class_name']}\n"
        info_text += f"Размер: {width}x{height}, Позиция: ({left}, {top})\n"
        info_text += f"Позиция для ввода: ({input_x}, {input_y})"

        # Обновляем текстовое поле
        self.window_info_text.config(state=tk.NORMAL)
        self.window_info_text.delete("1.0", tk.END)
        self.window_info_text.insert(tk.END, info_text)
        self.window_info_text.config(state=tk.DISABLED)

    def send_text(self):
        """Отправляет текст из текстового поля"""
        if not self.interaction:
            self.status_var.set("Окно не выбрано. Используйте селектор окон.")
            return

        # Получаем текст из поля ввода
        text = self.text_input.get("1.0", tk.END).strip()
        if not text:
            self.status_var.set("Введите текст для отправки")
            return

        # Получаем задержку
        try:
            delay = int(self.delay_var.get())
        except ValueError:
            delay = 3

        # Устанавливаем статус
        self.status_var.set(f"Подготовка к отправке. Отправка через {delay} секунд...")
        self.root.update()

        # Отправляем текст
        if self.interaction.send_text_with_countdown(text, delay):
            self.status_var.set("Текст успешно отправлен")

            # Очищаем поле ввода, если нужно
            if self.clear_after_send_var.get():
                self.text_input.delete("1.0", tk.END)
        else:
            self.status_var.set("Не удалось отправить текст")

    def send_from_clipboard(self):
        """Отправляет текст из буфера обмена"""
        # Получаем текст из буфера обмена
        try:
            if pyperclip is not None:
                text = pyperclip.paste()
            else:
                text = self.root.clipboard_get()

            if not text:
                self.status_var.set("Буфер обмена пуст")
                return

            # Отображаем текст в поле ввода
            self.text_input.delete("1.0", tk.END)
            self.text_input.insert(tk.END, text)

            # Отправляем текст
            self.send_text()

        except Exception as e:
            self.status_var.set(f"Ошибка при работе с буфером обмена: {str(e)}")

    def test_cursor_position(self):
        """Тестирует позицию курсора"""
        if not self.interaction:
            self.status_var.set("Окно не выбрано. Используйте селектор окон.")
            return

        # Получаем информацию о позиции окна
        left, top, right, bottom = self.window_info["rect"]

        # Рассчитываем позицию для поля ввода
        try:
            offset_x = int(self.offset_x_var.get())
            offset_y = int(self.offset_y_var.get())
        except ValueError:
            offset_x = 100
            offset_y = 100

        input_x = right - offset_x
        input_y = bottom - offset_y

        # Активируем окно
        if not self.interaction.activate_window():
            self.status_var.set("Не удалось активировать окно")
            return

        # Устанавливаем статус
        self.status_var.set(
            f"Установка курсора в позицию ({input_x}, {input_y}) через 3 секунды..."
        )
        self.root.update()

        # Даем время на переключение
        time.sleep(3)

        # Устанавливаем курсор
        import pyautogui

        pyautogui.moveTo(input_x, input_y)

        self.status_var.set(f"Курсор установлен в позицию ({input_x}, {input_y})")

    def save_settings(self):
        """Сохраняет настройки"""
        # Сохраняем смещения курсора
        try:
            offset_x = int(self.offset_x_var.get())
            offset_y = int(self.offset_y_var.get())

            # Здесь можно добавить сохранение в файл конфигурации
            # В данной версии просто обновляем информацию в интерфейсе
            self.update_window_info_text()

            self.status_var.set("Настройки сохранены")

        except ValueError:
            self.status_var.set("Ошибка: смещения должны быть числами")


for _method_name in (
    "setup_ui",
    "setup_window_tab",
    "setup_interaction_tab",
    "setup_settings_tab",
    "open_window_selector",
    "refresh_after_selection",
    "load_config",
    "update_window_info_text",
    "update_window_info",
    "send_text",
    "send_from_clipboard",
    "test_cursor_position",
    "save_settings",
):
    if not hasattr(TraeApp, _method_name):
        setattr(TraeApp, _method_name, getattr(TraeInteraction, _method_name))


# Функция для запуска приложения
def main():
    app = TraeApp()
    app.root.mainloop()


if __name__ == "__main__":
    main()
