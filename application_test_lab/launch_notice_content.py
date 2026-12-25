"""Stable spoken descriptions of demonstration launch locations."""

CURRENT_SPEECH = (
    "Показ пройдёт в текущем окне Screph. Он откроет разделы настроек, "
    "не меняя ваш проект. После показа вы продолжите работу."
)
ISOLATED_SPEECH = (
    "Показ откроется в отдельном учебном окне Screph. "
    "Ваш рабочий проект останется в текущем приложении."
)
MIXED_SPEECH = (
    "Часть показа пройдёт в текущем окне Screph, а остальная — "
    "в отдельном учебном окне. Ваш рабочий проект останется в текущем приложении."
)

LAUNCH_NOTICE_SPEECH = (CURRENT_SPEECH, ISOLATED_SPEECH, MIXED_SPEECH)


def speech_for_modes(modes: set[str]) -> str:
    """Choose one prerecorded sentence for a nonempty batch."""
    if modes == {"current"}:
        return CURRENT_SPEECH
    if modes == {"isolated"}:
        return ISOLATED_SPEECH
    if modes == {"current", "isolated"}:
        return MIXED_SPEECH
    raise ValueError(f"Unsupported demonstration launch modes: {modes!r}")
