"""Single assembly of spoken lines: interface labels are not repeated aloud."""
import re


def russian_speech_text(text: str) -> str:
    """Canonical Russian pronunciation; do not apply to on-screen translations."""
    return re.sub(r"\bScreph\b", "Скреп", " ".join(text.split()), flags=re.IGNORECASE)


def description_speech(description: str) -> str:
    """The heading stays on screen; speech explains the action and its meaning."""
    return " ".join(description.split())


def step_speech(step: dict, *, website: bool = False) -> str:
    key = "website_narration" if website else "narration"
    return description_speech(step[key])


def result_speech(step: dict) -> str:
    """A separate observed fact is voiced after the action has completed."""
    return description_speech(step.get("result_narration", step["success_on_screen"]))
