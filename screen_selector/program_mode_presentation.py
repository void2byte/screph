"""Presentation of installed contexts; labels belong to plugin descriptors."""
from PySide6.QtCore import QCoreApplication
from mode_plugins.catalog import get_registry, PluginUnavailable


def plugin_display_name(spec) -> str:
    name = QCoreApplication.translate(spec.translation_context, spec.title)
    if spec.experimental:
        return QCoreApplication.translate("ProgramModePresentation", "Эксперимент: {mode}").format(mode=name)
    return name


def program_context_display_name(mode: object, submode: object = "default") -> str:
    try:
        return plugin_display_name(get_registry().resolve(mode, submode))
    except PluginUnavailable:
        return QCoreApplication.translate("ProgramModePresentation", "Режим недоступен")


def program_mode_display_name(value: object) -> str:
    return program_context_display_name(value)
