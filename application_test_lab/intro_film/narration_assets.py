"""Explicit local speech for the opt-in film, outside the shipped catalogue."""
from pathlib import Path

from application_test_lab.narration import DemoNarration, narration_asset


def parameter():
    from PySide6.QtCore import QCoreApplication
    from application_test_lab.contracts import ScenarioParameter
    return ScenarioParameter("narration_asset_root", QCoreApplication.translate(
        "ApplicationTestLabCatalog", "Каталог подготовленной озвучки фильма"), "text", "", maximum=4096)


def speech_texts(identity, values):
    if values.get("story_mode"):
        from .story import beats
        return tuple(item.speech_text for item in beats(identity, values.get("narration_locale", "ru-RU")))
    if identity == "experimental.intro-film-parts":
        from .execution import selected_scenes
        scenes = selected_scenes(values)
    elif identity == "experimental.intro-film-agent-code":
        from .agent_code.execution import SCENES
        scenes = SCENES
    elif identity == "experimental.intro-film-agent-replay":
        from .content import REPLAY_SCENES, ANNOTATION_RESULT, LEARNING_SCENES
        scenes = (REPLAY_SCENES[values.get("scene_id", "13")],)
        if values.get("scene_id") == "16":
            scenes += (ANNOTATION_RESULT,)
            if values.get("include_learning_story"):
                scenes += LEARNING_SCENES
    else:
        raise ValueError("Unsupported local film narration route")
    return tuple(item.speech_text for item in scenes)


def prepare(identity, values, *, cancelled=lambda: False):
    locale = values.get("narration_locale", "ru-RU")
    if locale not in ("ru-RU", "en-US", "zh-CN") or (locale != "ru-RU" and not values.get("story_mode")):
        raise ValueError("Localized film narration requires the complete authorial screenplay")
    root = Path(values["narration_asset_root"]).resolve(strict=True)
    for text in speech_texts(identity, values):
        if cancelled():
            raise RuntimeError("Film narration preparation cancelled")
        narration_asset(text, root, locale=locale)
    return str(root / "manifest.json")


def attach(execution):
    values = execution.parameters
    if values.get("narration_enabled") and values.get("narration_asset_root"):
        resolver = None
        if values.get("story_mode"):
            from application_test_lab.narration import normalized_text
            locale = values.get("narration_locale", "ru-RU")
            expected = set(speech_texts(execution.scenario_id, values))
            def resolver(text, language):
                text = normalized_text(text)
                if language != locale or text not in expected:
                    raise ValueError("Speech does not belong to the selected film screenplay")
                return text
        execution.demo_narration = DemoNarration(execution,
            asset_directory=values["narration_asset_root"], text_resolver=resolver)
    return execution
