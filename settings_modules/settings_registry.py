"""Application-owned settings provider registry."""

from __future__ import annotations

from typing import Any

from settings_core import SettingsRegistry
from settings_core.stores import set_nested
from application_test_lab.demonstration_preferences import get_demonstration_preferences_provider

from ai_agent.settings_schema import get_ai_agent_provider
from application_plugins.settings_schema import (
    get_application_plugins_provider, get_personal_interface_provider,
)
from gui.settings_schema import get_gui_provider
from ide_interaction.settings_schema import get_ide_interaction_provider
from llm.settings_schema import get_llm_provider
from runtime.dependencies.settings_schema import get_runtime_dependencies_provider
from runtime.agent_hosts.codex.settings import get_codex_provider
from runtime.agent_skills.settings_schema import get_agent_skills_provider
from ros_integration.settings_schema import get_ros_provider
from screen_selector.capture.settings_schema import get_capture_provider
from screen_selector.cv.settings_schema import get_cv_provider
from screen_selector.settings_schema import get_screen_selector_provider
from selection_semantics.settings_schema import get_selection_semantics_provider
from voice_control.settings_schema import get_voice_provider
from settings_modules.training_execution_schema import get_training_execution_provider

from ui_common.shortcut_settings import get_shortcuts_provider
from .logging_schema import get_logging_provider
from .support_chat_schema import get_support_chat_provider


def build_settings_registry(*, default_log_to_file: bool = False) -> SettingsRegistry:
    registry = SettingsRegistry()
    registry.register_provider(get_shortcuts_provider())
    registry.register_provider(get_ai_agent_provider())
    registry.register_provider(get_application_plugins_provider())
    registry.register_provider(get_personal_interface_provider())
    registry.register_provider(get_support_chat_provider())
    registry.register_provider(get_gui_provider())
    registry.register_provider(get_demonstration_preferences_provider())
    registry.register_provider(get_runtime_dependencies_provider())
    registry.register_provider(get_codex_provider())
    registry.register_provider(get_agent_skills_provider())
    registry.register_provider(get_ros_provider())
    registry.register_provider(get_ide_interaction_provider())
    registry.register_provider(get_llm_provider())
    registry.register_provider(
        get_logging_provider(default_log_to_file=default_log_to_file)
    )
    registry.register_provider(get_screen_selector_provider())
    registry.register_provider(get_selection_semantics_provider())
    registry.register_provider(get_capture_provider())
    registry.register_provider(get_cv_provider())
    registry.register_provider(get_training_execution_provider())
    registry.register_provider(get_voice_provider())
    return registry


def provider_defaults(registry: SettingsRegistry) -> dict[str, Any]:
    defaults: dict[str, Any] = {}
    for spec in registry.specs():
        if spec.has_default:
            set_nested(defaults, spec.key, spec.default_value())
    return defaults
