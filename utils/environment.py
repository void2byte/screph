#!/usr/bin/env python3
# -*- coding: utf-8 -*-

"""
Утилиты для работы с переменными окружения Screph.
"""

import os
from typing import Optional, Union


def get_screph_mode() -> str:
    """
    Получить текущий режим работы приложения.

    Returns:
        str: 'development' или 'production'
    """
    return os.environ.get("SCREPH_MODE", "development")


def is_production() -> bool:
    """
    Проверить, работает ли приложение в продакшене.

    Returns:
        bool: True если продакшен, False если разработка
    """
    return get_screph_mode() == "production"


def is_development() -> bool:
    """
    Проверить, работает ли приложение в режиме разработки.

    Returns:
        bool: True если разработка, False если продакшен
    """
    return get_screph_mode() == "development"


def get_api_base_url() -> str:
    """
    Получить базовый URL API.

    Returns:
        str: URL сервера (с https:// или http://)
    """
    default_url = "https://screph.com" if is_production() else "http://127.0.0.1:8000"
    return os.environ.get("SCREPH_API_BASE_URL", default_url)


def get_auth_callback_port() -> int:
    """
    Получить порт для callback сервера аутентификации.

    Returns:
        int: Номер порта
    """
    default_port = 443 if is_production() else 8765
    return int(os.environ.get("SCREPH_AUTH_CALLBACK_PORT", str(default_port)))


def use_https() -> bool:
    """
    Проверить, используется ли HTTPS.

    Returns:
        bool: True если HTTPS, False если HTTP
    """
    return os.environ.get("SCREPH_USE_HTTPS", "false").lower() == "true"


def is_debug_enabled() -> bool:
    """
    Проверить, включен ли режим отладки.

    Returns:
        bool: True если отладка включена
    """
    return os.environ.get("SCREPH_DEBUG", "false").lower() == "true"


def get_log_level() -> str:
    """
    Получить уровень логирования.

    Returns:
        str: Уровень логирования (DEBUG, INFO, WARNING, ERROR)
    """
    default_level = "DEBUG" if is_development() else "WARNING"
    return os.environ.get("SCREPH_LOG_LEVEL", default_level)


def is_auto_update_enabled() -> bool:
    """
    Проверить, включены ли автообновления.

    Returns:
        bool: True если автообновления включены
    """
    return os.environ.get("SCREPH_AUTO_UPDATE", "false").lower() == "true"


def is_telemetry_enabled() -> bool:
    """
    Проверить, включена ли телеметрия.

    Returns:
        bool: True если телеметрия включена
    """
    return os.environ.get("SCREPH_TELEMETRY", "false").lower() == "true"


def is_cache_enabled() -> bool:
    """
    Проверить, включено ли кэширование.

    Returns:
        bool: True если кэширование включено
    """
    return os.environ.get("SCREPH_CACHE_ENABLED", "false").lower() == "true"


def get_sentry_dsn() -> Optional[str]:
    """
    Получить DSN для Sentry (мониторинг ошибок).

    Returns:
        Optional[str]: DSN строка или None
    """
    dsn = os.environ.get("SCREPH_SENTRY_DSN", "").strip()
    return dsn if dsn else None


def get_config_dir() -> Optional[str]:
    """
    Получить директорию конфигурации.

    Returns:
        Optional[str]: Путь к директории или None
    """
    config_dir = os.environ.get("SCREPH_CONFIG_DIR", "").strip()
    return config_dir if config_dir else None


def get_environment_info() -> dict:
    """
    Получить полную информацию о переменных окружения.

    Returns:
        dict: Словарь с настройками окружения
    """
    return {
        "mode": get_screph_mode(),
        "is_production": is_production(),
        "api_base_url": get_api_base_url(),
        "auth_callback_port": get_auth_callback_port(),
        "use_https": use_https(),
        "debug_enabled": is_debug_enabled(),
        "log_level": get_log_level(),
        "auto_update_enabled": is_auto_update_enabled(),
        "telemetry_enabled": is_telemetry_enabled(),
        "cache_enabled": is_cache_enabled(),
        "sentry_dsn": get_sentry_dsn(),
        "config_dir": get_config_dir(),
    }


def print_environment_info():
    """
    Вывести информацию о текущих настройках окружения.
    """
    info = get_environment_info()

    print("🔧 Настройки окружения Screph:")
    print(f"   Режим: {info['mode'].upper()}")
    print(f"   API URL: {info['api_base_url']}")
    print(f"   Callback порт: {info['auth_callback_port']}")
    print(f"   HTTPS: {'✅' if info['use_https'] else '❌'}")
    print(f"   Отладка: {'✅' if info['debug_enabled'] else '❌'}")
    print(f"   Уровень логов: {info['log_level']}")
    print(f"   Автообновления: {'✅' if info['auto_update_enabled'] else '❌'}")
    print(f"   Телеметрия: {'✅' if info['telemetry_enabled'] else '❌'}")
    print(f"   Кэширование: {'✅' if info['cache_enabled'] else '❌'}")

    if info["sentry_dsn"]:
        print(f"   Sentry: ✅ Настроен")
    else:
        print(f"   Sentry: ❌ Не настроен")

    if info["config_dir"]:
        print(f"   Директория конфигурации: {info['config_dir']}")


if __name__ == "__main__":
    # Демонстрация использования
    print_environment_info()
