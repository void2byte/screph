#!/usr/bin/env python
# -*- coding: utf-8 -*-

"""
Модуль с фильтрами для системы логирования.
Позволяет отфильтровывать сообщения на основе режима работы приложения.
"""

import logging


class ReleaseLogFilter(logging.Filter):
    """
    Фильтр для исключения DEBUG-сообщений в режиме Release.

    В debug-режиме пропускает все сообщения, в release-режиме
    фильтрует сообщения с уровнем ниже INFO.
    """

    def __init__(self, debug_mode=False):
        """
        Инициализация фильтра.

        Args:
            debug_mode (bool): Флаг включения режима отладки.
                               Если True, все сообщения пропускаются.
                               Если False, DEBUG-сообщения фильтруются.
        """
        super().__init__()
        self.debug_mode = debug_mode

    def filter(self, record):
        """
        Метод фильтрации записей журнала.

        Args:
            record: Запись журнала для фильтрации.

        Returns:
            bool: True, если запись должна быть записана в журнал, иначе False.
        """
        # Если режим отладки, пропускаем все записи
        if self.debug_mode:
            return True

        # В release-режиме пропускаем только записи с уровнем INFO и выше
        return record.levelno >= logging.INFO


class FrequencyFilter(logging.Filter):
    """
    Фильтр для ограничения частоты сообщений от одного и того же источника.

    Полезен для предотвращения переполнения журнала сообщениями,
    которые генерируются слишком часто (напр., в цикле отрисовки).
    """

    def __init__(self, max_frequency=1.0):
        """
        Инициализация фильтра частоты.

        Args:
            max_frequency (float): Максимальная частота сообщений в секунду
                                  от одного источника с одним и тем же сообщением.
        """
        super().__init__()
        self.max_frequency = max_frequency
        self.last_logged = {}  # Словарь для хранения времени последнего сообщения
        self.min_interval = 1.0 / max_frequency if max_frequency > 0 else 0

    def filter(self, record):
        """
        Метод фильтрации записей журнала на основе частоты.

        Args:
            record: Запись журнала для фильтрации.

        Returns:
            bool: True, если запись должна быть записана в журнал, иначе False.
        """
        import time

        # Создаем ключ на основе имени логгера, функции и сообщения
        key = f"{record.name}:{record.funcName}:{record.getMessage()}"

        # Получаем текущее время
        now = time.time()

        # Если такого сообщения еще не было или прошло достаточно времени
        if (
            key not in self.last_logged
            or now - self.last_logged[key] >= self.min_interval
        ):
            self.last_logged[key] = now
            return True

        # Сообщение слишком частое, фильтруем
        return False
