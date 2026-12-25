"""Feature-neutral helpers; data contracts can be imported without Qt."""

from importlib import import_module

_EXPORTS = {
    "show_non_blocking_dialog": ("ui_common.non_blocking_dialogs", "show_non_blocking_dialog"),
    "show_non_blocking_message_box": ("ui_common.non_blocking_dialogs", "show_non_blocking_message_box"),
    "show_non_blocking_action_message": ("ui_common.non_blocking_dialogs", "show_non_blocking_action_message"),
    "VoiceInputButton": ("ui_common.voice_input", "VoiceInputButton"),
    "VoiceInputRow": ("ui_common.voice_input", "VoiceInputRow"),
}
__all__ = list(_EXPORTS)


def __getattr__(name):
    if name not in _EXPORTS:
        raise AttributeError(name)
    module_name, attribute = _EXPORTS[name]
    value = getattr(import_module(module_name), attribute)
    globals()[name] = value
    return value
