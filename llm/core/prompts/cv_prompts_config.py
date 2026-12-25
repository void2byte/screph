"""
CV prompt configuration — saving/loading user prompts.

Allows you to:
- Edit system prompts
- Save changes in the settings
- Reset to default values
"""

import logging
from typing import Any, Dict, Optional

from settings_core.issues import (
    SettingsIssue,
    SettingsIssueSeverity,
    report_settings_issue,
)

logger = logging.getLogger(__name__)

# Prompt keys
PROMPT_KEYS = {
    "system": "cv.prompts.system",
    "algorithm_selector": "cv.prompts.algorithm_selector",
    "combined": "cv.prompts.combined",
    "algorithm_contexts": "cv.prompts.algorithm_contexts",
}

# Default prompts (imported from the corresponding modules)
_default_prompts_cache: Dict[str, str] = {}
_reported_backend_issue_contexts: set[str] = set()


def _settings_key_for(key: str) -> str:
    try:
        return PROMPT_KEYS[key]
    except KeyError as exc:
        raise ValueError(f"Unknown CV prompt key: {key!r}") from exc


def _report_missing_settings_backend_once(
    *,
    operation: str,
    key: str,
    fallback_value: Any,
) -> None:
    context = f"{operation}:{key}"
    if context in _reported_backend_issue_contexts:
        return
    _reported_backend_issue_contexts.add(context)
    report_settings_issue(
        SettingsIssue(
            key="cv.prompts.settings_backend_missing",
            owner="llm.cv_prompts",
            store="SettingsManager",
            path="<cv-prompts:settings_manager>",
            reason="settings_backend_missing",
            message=(
                "CV prompt settings запрошены без injected settings backend. "
                "Используется встроенный prompt/default result."
            ),
            details=f"Operation: {operation}; prompt key: {key}",
            fallback_value=fallback_value,
            severity=SettingsIssueSeverity.WARNING,
            user_action=(
                "Передайте settings_manager в CVPromptSettingsService или "
                "в runtime-клиент CV LLM."
            ),
        )
    )


def get_default_prompt(key: str) -> str:
    """
    Get the default (built-in) prompt.

    Args:
        key: Prompt key (system, algorithm_selector, combined, algorithm_contexts)

    Returns:
        Text of the default prompt
    """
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


def load_custom_prompt(key: str, settings_manager=None) -> str:
    """
    Load the user prompt from the settings.

    If the user has not edited the prompt, returns the default one.

    Args:
        key: Prompt key

    Returns:
        Prompt text (user or default)
    """
    settings_key = _settings_key_for(key)
    settings = settings_manager
    if settings is None:
        _report_missing_settings_backend_once(
            operation="load",
            key=key,
            fallback_value="built_in_prompt",
        )
        return get_default_prompt(key)

    custom = settings.get_setting(settings_key)

    if custom:
        return custom

    return get_default_prompt(key)


def save_custom_prompt(key: str, text: str, settings_manager=None) -> bool:
    """
    Save a user prompt.

    Args:
        key: Prompt key
        text: New prompt text

    Returns:
        True if saved successfully
    """
    settings_key = _settings_key_for(key)
    settings = settings_manager
    if settings is None:
        _report_missing_settings_backend_once(
            operation="save",
            key=key,
            fallback_value="not_saved",
        )
        logger.error("Cannot save prompt: settings backend not available")
        return False

    # If the text matches the default, remove the custom one
    default = get_default_prompt(key)
    if text.strip() == default.strip():
        settings.set_setting(settings_key, None)
        logger.info(f"Prompt '{key}' reset to default (removed custom)")
    else:
        settings.set_setting(settings_key, text)
        logger.info(f"Saved custom prompt '{key}'")

    return True


def reset_prompt(key: str, settings_manager=None) -> str:
    """
    Reset a prompt to its default value.

    Args:
        key: Prompt key

    Returns:
        Text of the default prompt
    """
    settings_key = _settings_key_for(key)
    settings = settings_manager
    if settings:
        settings.set_setting(settings_key, None)
        logger.info(f"Reset prompt '{key}' to default")
    else:
        _report_missing_settings_backend_once(
            operation="reset",
            key=key,
            fallback_value="built_in_prompt",
        )

    return get_default_prompt(key)


def reset_all_prompts(settings_manager=None) -> Dict[str, str]:
    """
    Reset all prompts to their default values.

    Returns:
        Dictionary with the default prompts
    """
    result = {}
    for key in PROMPT_KEYS:
        result[key] = reset_prompt(key, settings_manager=settings_manager)
    return result


def is_prompt_modified(key: str, settings_manager=None) -> bool:
    """
    Check whether the prompt has been modified by the user.

    Args:
        key: Prompt key

    Returns:
        True if the prompt differs from the default
    """
    settings_key = _settings_key_for(key)
    settings = settings_manager
    if settings is None:
        _report_missing_settings_backend_once(
            operation="is_modified",
            key=key,
            fallback_value=False,
        )
        return False

    custom = settings.get_setting(settings_key)

    return custom is not None and custom.strip() != ""
