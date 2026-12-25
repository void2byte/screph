"""Map text to physical keys for the keyboard layout selected in settings.

This does not change the target's layout or inject Unicode through another API.
The target must be using the selected layout with Caps Lock off.
"""

from .errors import InputUnavailable

_RU_LOWER = "ёйцукенгшщзхъфывапролджэячсмитьбю."
_US_LOWER = "`qwertyuiop[]asdfghjkl;'zxcvbnm,./"
_RU_UPPER = "ЁЙЦУКЕНГШЩЗХЪФЫВАПРОЛДЖЭЯЧСМИТЬБЮ,"
_US_UPPER = '~QWERTYUIOP{}ASDFGHJKL:"ZXCVBNM<>?'
_RU_KEYS = dict(zip(_RU_LOWER + _RU_UPPER, _US_LOWER + _US_UPPER, strict=True))
_RU_KEYS.update(dict(zip('!"№;%:?*()_+', '!@#$%^&*()_+', strict=True)))
_RU_KEYS.update({char: char for char in "0123456789 -=\\\t\r\n\b"})
_RU_KEYS["/"] = "|"


def text_keys(text: str, layout: str) -> tuple[str, ...]:
    if not isinstance(text, str):
        raise TypeError("Text must be a string")
    if layout not in {"en_US", "ru_RU"}:
        raise InputUnavailable(f"Unsupported keyboard layout: {layout!r}")
    result = []
    for index, char in enumerate(text):
        if layout == "en_US":
            key = char if 32 <= ord(char) <= 126 or char in "\t\r\n\b" else None
        else:
            key = _RU_KEYS.get(char)
        if key is None:
            raise InputUnavailable(f"Character at index {index} cannot be typed with the selected {layout} keyboard layout")
        result.append(key)
    return tuple(result)
