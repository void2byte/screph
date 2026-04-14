"""
Конфигурация промптов CV — сохранение/загрузка пользовательских промптов.

Позволяет:
- Редактировать системные промпты
- Сохранять изменения в настройках
- Сбрасывать к дефолтным значениям
"""

import logging
from typing import Dict, Optional

logger = logging.getLogger(__name__)

# Ключи промптов
PROMPT_KEYS = {
    "system": "cv_system_prompt",
    "algorithm_selector": "cv_algorithm_selector_prompt",
    "combined": "cv_combined_prompt",
    "algorithm_contexts": "cv_algorithm_contexts",
}

# Дефолтные промпты (импортируются из соответствующих модулей)
_default_prompts_cache: Dict[str, str] = {}


def _get_settings_manager():
    """Получить SettingsManager (lazy import)."""
    try:
        from settings_modules.settings_manager import SettingsManager

        return SettingsManager()
    except ImportError:
        logger.warning("SettingsManager not available")
        return None


def get_default_prompt(key: str) -> str:
    """
    Получить дефолтный (встроенный) промпт.

    Args:
        key: Ключ промпта (system, algorithm_selector, combined, algorithm_contexts)

    Returns:
        Текст дефолтного промпта
    """
    global _default_prompts_cache

    if key in _default_prompts_cache:
        return _default_prompts_cache[key]

    try:
        if key == "system":
            from .cv_expert import SYSTEM_PROMPT

            _default_prompts_cache[key] = SYSTEM_PROMPT

        elif key == "algorithm_selector":
            from .algorithm_selector import (
                ALGORITHM_SELECTOR_SYSTEM_PROMPT,
            )

            _default_prompts_cache[key] = ALGORITHM_SELECTOR_SYSTEM_PROMPT

        elif key == "combined":
            from .combined_selector import (
                COMBINED_SYSTEM_PROMPT,
            )

            _default_prompts_cache[key] = COMBINED_SYSTEM_PROMPT

        elif key == "algorithm_contexts":
            import json
            from .cv_expert import ALGORITHM_CONTEXTS

            _default_prompts_cache[key] = json.dumps(
                ALGORITHM_CONTEXTS, indent=2, ensure_ascii=False
            )

        else:
            logger.warning(f"Unknown prompt key: {key}")
            return ""

    except ImportError as e:
        logger.error(f"Failed to import default prompt for {key}: {e}")
        return ""

    return _default_prompts_cache.get(key, "")


def load_custom_prompt(key: str) -> str:
    """
    Загрузить пользовательский промпт из настроек.

    Если пользователь не редактировал промпт, возвращает дефолтный.

    Args:
        key: Ключ промпта

    Returns:
        Текст промпта (пользовательский или дефолтный)
    """
    settings = _get_settings_manager()
    if settings is None:
        return get_default_prompt(key)

    settings_key = PROMPT_KEYS.get(key, f"cv_prompt_{key}")
    custom = settings.get_setting(settings_key)

    if custom:
        return custom

    return get_default_prompt(key)


def save_custom_prompt(key: str, text: str) -> bool:
    """
    Сохранить пользовательский промпт.

    Args:
        key: Ключ промпта
        text: Новый текст промпта

    Returns:
        True если успешно сохранено
    """
    settings = _get_settings_manager()
    if settings is None:
        logger.error("Cannot save prompt: SettingsManager not available")
        return False

    settings_key = PROMPT_KEYS.get(key, f"cv_prompt_{key}")

    # Если текст совпадает с дефолтным, удаляем кастомный
    default = get_default_prompt(key)
    if text.strip() == default.strip():
        settings.set_setting(settings_key, None)
        logger.info(f"Prompt '{key}' reset to default (removed custom)")
    else:
        settings.set_setting(settings_key, text)
        logger.info(f"Saved custom prompt '{key}'")

    return True


def reset_prompt(key: str) -> str:
    """
    Сбросить промпт к дефолтному значению.

    Args:
        key: Ключ промпта

    Returns:
        Текст дефолтного промпта
    """
    settings = _get_settings_manager()
    if settings:
        settings_key = PROMPT_KEYS.get(key, f"cv_prompt_{key}")
        settings.set_setting(settings_key, None)
        logger.info(f"Reset prompt '{key}' to default")

    return get_default_prompt(key)


def reset_all_prompts() -> Dict[str, str]:
    """
    Сбросить все промпты к дефолтным значениям.

    Returns:
        Словарь с дефолтными промптами
    """
    result = {}
    for key in PROMPT_KEYS:
        result[key] = reset_prompt(key)
    return result


def is_prompt_modified(key: str) -> bool:
    """
    Проверить, был ли промпт изменён пользователем.

    Args:
        key: Ключ промпта

    Returns:
        True если промпт отличается от дефолтного
    """
    settings = _get_settings_manager()
    if settings is None:
        return False

    settings_key = PROMPT_KEYS.get(key, f"cv_prompt_{key}")
    custom = settings.get_setting(settings_key)

    return custom is not None and custom.strip() != ""
