"""
Модуль для управления горячими клавишами с использованием библиотеки keyboard.
"""

import logging
import keyboard
from PySide6.QtCore import QObject, Signal, QMetaObject, Qt, Q_ARG, Slot

# Настройка логгера
logger = logging.getLogger(__name__)

# Словарь с сочетаниями клавиш для keyboard библиотеки
HOTKEY_MAPPING = {
    "Alt+Shift+E": "alt+shift+e",
    "Ctrl+Alt+S": "ctrl+alt+s",
    "Ctrl+Shift+E": "ctrl+shift+e",
    "Alt+F10": "alt+f10",
    "F11": "f11",
    "F2": "f2",  # Добавляем F2 для вызова настроек
    "Ctrl+Alt+R": "ctrl+alt+r",  # Горячая клавиша для записи/паузы
    "Ctrl+Alt+P": "ctrl+alt+p",  # Горячая клавиша для паузы
}


class KeyboardHotkeyManager(QObject):
    """Менеджер горячих клавиш с использованием библиотеки keyboard"""

    # Сигнал, который будет эмитироваться при срабатывании горячей клавиши
    # Передает имя горячей клавиши в качестве аргумента
    hotkey_triggered = Signal(str)

    def __init__(self, parent=None):
        super().__init__(parent)
        """
        Инициализирует менеджер горячих клавиш
        
        :param parent: Родительский QObject.
        """
        self.callbacks = {}  # Инициализация self.callbacks
        self.registered_hotkeys = {}
        self.is_suppressed = True  # Подавлять ли стандартное поведение клавиш
        logger.info(
            "Инициализирован менеджер горячих клавиш с использованием библиотеки keyboard"
        )

    @Slot(str)
    def _emit_hotkey_triggered(self, hotkey_name: str) -> None:
        self.hotkey_triggered.emit(hotkey_name)

    def register_all_hotkeys(self, hotkey_dict):
        """
        Регистрирует все горячие клавиши из словаря

        Args:
            hotkey_dict: Словарь, где ключ - название горячей клавиши, значение - функция обратного вызова

        Returns:
            Список успешно зарегистрированных горячих клавиш
        """
        self.unregister_all_hotkeys()  # Сначала отменяем регистрацию всех существующих горячих клавиш

        registered_hotkeys = []
        for hotkey_name, callback_func in hotkey_dict.items():
            try:
                if self.register_hotkey(hotkey_name, callback_func):
                    registered_hotkeys.append(hotkey_name)
            except Exception as e:
                logger.error(
                    f"Ошибка при регистрации горячей клавиши {hotkey_name}: {e}"
                )

        return registered_hotkeys

    def register_hotkey(self, hotkey_name, callback_func=None):
        """
        Регистрирует горячую клавишу

        Args:
            hotkey_name: Название горячей клавиши
            callback_func: Функция обратного вызова. Если None, будет использоваться функция из self.callback_dict

        Returns:
            True, если регистрация успешна, иначе False
        """
        if hotkey_name not in HOTKEY_MAPPING:
            logger.error(f"Неизвестная горячая клавиша: {hotkey_name}")
            return False

        # Определяем, какую функцию использовать
        actual_callback = callback_func
        if actual_callback is None:
            # Если не передана функция, ищем в словаре
            if hotkey_name in self.callbacks:
                actual_callback = self.callbacks[hotkey_name]
            else:
                logger.error(
                    f"Не найдена функция обратного вызова для горячей клавиши {hotkey_name}"
                )
                return False

        if not actual_callback:
            logger.error(f"Не предоставлена функция обратного вызова для {hotkey_name}")
            return False

        # Сохраняем callback для последующего вызова через сигнал
        self.callbacks[hotkey_name] = actual_callback

        keyboard_hotkey = HOTKEY_MAPPING[hotkey_name]

        # Отменяем регистрацию этой горячей клавиши, если она уже зарегистрирована
        if hotkey_name in self.registered_hotkeys:
            try:
                keyboard.remove_hotkey(self.registered_hotkeys[hotkey_name])
                logger.debug(f"Отменена регистрация горячей клавиши {hotkey_name}")
            except Exception as e:
                logger.warning(
                    f"Ошибка при отмене регистрации горячей клавиши {hotkey_name}: {e}"
                )

        try:
            # Проверяем, не занята ли уже эта комбинация клавиш
            if self.is_hotkey_registered_elsewhere(keyboard_hotkey):
                logger.warning(
                    f"Горячая клавиша {hotkey_name} ({keyboard_hotkey}) может быть уже зарегистрирована другим приложением"
                )
                # Продолжаем регистрацию, но предупреждаем пользователя

            # Создаем функцию-обертку для callback, чтобы гарантировать выполнение в основном потоке Qt
            def callback_wrapper():
                logger.debug(
                    f"[KeyboardHotkeyManager] callback_wrapper ДЛЯ {hotkey_name} ВЫЗВАНА библиотекой keyboard"
                )
                try:
                    QMetaObject.invokeMethod(
                        self,
                        "_emit_hotkey_triggered",
                        Qt.ConnectionType.QueuedConnection,
                        Q_ARG(str, hotkey_name),
                    )
                except Exception as invoke_error:
                    logger.error(
                        "Не удалось запланировать hotkey callback через Qt queue: %s",
                        invoke_error,
                    )
                return False  # Возвращаем False, чтобы keyboard не блокировал дальнейшую обработку

            logger.debug(
                f"[KeyboardHotkeyManager] РЕГИСТРИРУЕМ {hotkey_name} ({keyboard_hotkey}) с callback_wrapper"
            )
            # Регистрируем новую горячую клавишу
            keyboard.add_hotkey(keyboard_hotkey, callback_wrapper, suppress=False)

            logger.info(
                f"Горячая клавиша {hotkey_name} ({keyboard_hotkey}) зарегистрирована"
            )
            self.registered_hotkeys[hotkey_name] = keyboard_hotkey
            return True
        except Exception as e:
            logger.error(f"Ошибка при регистрации горячей клавиши {hotkey_name}: {e}")
            # Пробуем альтернативный способ регистрации
            try:
                logger.info(
                    f"Пробуем альтернативный способ регистрации для {hotkey_name}"
                )
                keyboard.remove_all_hotkeys()  # Очищаем все хоткеи
                keyboard.add_hotkey(
                    keyboard_hotkey,
                    self.callbacks[hotkey_name],
                    suppress=False,  # Без подавления стандартного поведения
                )
                logger.info(
                    f"Горячая клавиша {hotkey_name} ({keyboard_hotkey}) зарегистрирована альтернативным способом"
                )
                self.registered_hotkeys[hotkey_name] = keyboard_hotkey
                self.is_suppressed = False
                return True
            except Exception as e2:
                logger.error(
                    f"Альтернативный способ регистрации для {hotkey_name} также не удался: {e2}"
                )
                return False

    def is_hotkey_registered_elsewhere(self, hotkey):
        """Проверяет, не зарегистрирована ли уже эта комбинация клавиш другим приложением"""
        try:
            # Это приблизительная проверка, так как библиотека keyboard не предоставляет
            # прямого способа проверить, зарегистрирована ли комбинация другими приложениями
            # Мы можем только проверить, есть ли эта комбинация в нашем списке
            for registered_hotkey in keyboard._hotkeys:
                if registered_hotkey == keyboard.parse_hotkey(hotkey):
                    # Если комбинация уже есть в keyboard._hotkeys, но не в нашем списке,
                    # значит, она может быть зарегистрирована другим приложением
                    if hotkey not in self.registered_hotkeys.values():
                        return True
            return False
        except Exception as e:
            logger.error(f"Ошибка при проверке регистрации горячей клавиши: {e}")
            return False

    def unregister_all_hotkeys(self):
        """Отменяет регистрацию всех горячих клавиш"""
        try:
            for hotkey_name, keyboard_hotkey in self.registered_hotkeys.items():
                try:
                    keyboard.remove_hotkey(keyboard_hotkey)
                    logger.info(
                        f"Отменена регистрация горячей клавиши {hotkey_name} ({keyboard_hotkey})"
                    )
                except Exception as e:
                    logger.error(
                        f"Ошибка при отмене регистрации горячей клавиши {hotkey_name}: {e}"
                    )

            # Очищаем список зарегистрированных горячих клавиш
            self.registered_hotkeys = {}
        except Exception as e:
            logger.error(f"Ошибка при отмене регистрации всех горячих клавиш: {e}")

    def stop(self):
        """Останавливает менеджер горячих клавиш"""
        self.unregister_all_hotkeys()
        logger.info("Менеджер горячих клавиш остановлен")
