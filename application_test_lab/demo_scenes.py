"""Authored visual and spoken text shared by composable demonstration scenes."""
from dataclasses import dataclass


@dataclass(frozen=True)
class DemoScene:
    surface: str
    title: str
    narration: str
    speech_text: str
    focus: tuple[str, ...] = ()


def scene(surface, title, narration, *, focus=(), speech_text=None):
    return DemoScene(surface, title, narration,
                     narration if speech_text is None else speech_text, tuple(focus))
