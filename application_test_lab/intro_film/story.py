"""Finite native bindings of the authorial screenplay, with lossless speech beats."""
from dataclasses import dataclass
from hashlib import sha256
import json
from pathlib import Path

SCREENPLAY = Path(__file__).resolve().parents[2] / "experiments/intro_film/screenplay.json"
ROUTES = {
    "experimental.intro-film-parts": tuple(f"{i:02}" for i in range(4, 14)),
    "experimental.intro-film-agent-code": ("14", "15"),
    "experimental.intro-film-agent-replay": tuple(f"{i:02}" for i in range(16, 21)),
}
# Boundaries move no words and add no narration. They keep claims after results.
SPLITS = {
    "05": ("Запись по действиям", "Сведения Виндоус"),
    "06": ("Первый снимок", "Второй", "На третьем"),
    "09": ("Сравнение с исходником",),
    "10": ("Полученная маска",),
    "11": ("В результат попали",),
    "13": ("Пластины ушли",),
    "14": ("В Скреп Код",),
    "15": ("Рядом с таблицей",),
    "16": ("А сейчас",),
    "17": ("Проверенные рамки добавим",),
}


@dataclass(frozen=True)
class StoryBeat:
    source_id: str
    surface: str
    title: str
    narration: str
    speech_text: str
    minimum_seconds: float


def screenplay_path(locale="ru-RU"):
    if locale not in ("ru-RU", "en-US", "zh-CN"):
        raise ValueError(f"Unsupported film locale: {locale}")
    return SCREENPLAY if locale == "ru-RU" else SCREENPLAY.with_name(f"screenplay.{locale}.json")


def screenplay(locale="ru-RU"):
    raw = screenplay_path(locale).read_bytes()
    if len(raw) > 256_000:
        raise ValueError("Film screenplay exceeds its bounded document size")
    document = json.loads(raw)
    if document["version"] != "2.5-narrative-bridge" or [s["id"] for s in document["scenes"]] != [f"{i:02}" for i in range(1, 21)]:
        raise ValueError("Native film bindings require the complete screenplay 2.5")
    if locale != "ru-RU" and (document.get("language") != locale
            or document.get("source_sha256") != sha256(SCREENPLAY.read_bytes()).hexdigest()):
        raise ValueError("Translated film must match its current Russian source")
    return document, sha256(raw).hexdigest()


def beats(identity, locale="ru-RU"):
    document, _ = screenplay(locale)
    result = []
    for scene in document["scenes"]:
        if scene["id"] not in ROUTES[identity]:
            continue
        text = scene["speech"]
        if locale == "ru-RU":
            positions = [0] + [text.index(marker) for marker in SPLITS.get(scene["id"], ())] + [len(text)]
            pieces = [text[a:b].strip() for a, b in zip(positions, positions[1:])]
        else:
            pieces = scene["speechBeats"]
        if (len(pieces) != len(SPLITS.get(scene["id"], ())) + 1
                or " ".join(pieces) != text or any(not item for item in pieces)):
            raise ValueError("Story speech boundaries changed the authored text")
        for index, part in enumerate(pieces):
            suffix = chr(97 + index) if len(pieces) > 1 else ""
            result.append(StoryBeat(scene["id"], "film-story-" + scene["id"] + suffix,
                scene["title"], scene["screenText"], part,
                scene["durationSeconds"] * len(part) / sum(map(len, pieces))))
    return tuple(result)


def parameter():
    from PySide6.QtCore import QCoreApplication
    from application_test_lab.contracts import ScenarioParameter
    return ScenarioParameter("story_mode", QCoreApplication.translate("ApplicationTestLabCatalog",
        "Полный авторский сценарий фильма"), "bool", False)


def present_story(ex, handlers, *, recover=None, prerequisites=None, preparations=None):
    """Shared nonmodal scene failures; never narrate a known missing prerequisite."""
    from application_test_lab.demo_errors import SceneFailure, attempt_scene
    from application_test_lab.demo_script_runtime import run_scene
    from .presentation_scope import FilmPresentationScope
    ex.film_presentation_scope = FilmPresentationScope(ex)
    locale = ex.parameters.get("narration_locale", "ru-RU")
    document, digest = screenplay(locale)
    scenes = beats(ex.scenario_id, locale)
    if set(handlers) != {item.surface for item in scenes}:
        raise ValueError("The film has missing or extra native scene handlers")
    ex.final_evidence.update(story_version=document["version"], screenplay_sha256=digest, story_locale=locale,
                             overview_scenes=[], model_requests=0)
    source_started = {}
    for index, item in enumerate(scenes, 1):
        source_started.setdefault(item.source_id, ex.clock.elapsed())
        last_beat = index == len(scenes) or scenes[index].source_id != item.source_id
        scene_budget = sum(beat.minimum_seconds for beat in scenes if beat.source_id == item.source_id)
        remaining = max(0, scene_budget - (ex.clock.elapsed() - source_started[item.source_id])) if last_beat else 0
        values = dict(title=item.title, visual_text=item.narration, speech_text=item.speech_text,
                      minimum_seconds=remaining)
        ex.recording.start_step({"id": item.surface, "source_scene": item.source_id}, item.speech_text, record=True)
        def perform():
            if prerequisites and item.surface in prerequisites:
                prerequisites[item.surface]()
            if preparations and item.surface in preparations:
                yield from preparations[item.surface]()
            actions = yield from run_scene(ex, item.surface, handlers[item.surface], defaults=values,
                present=lambda current: ex.presentation.present(current["title"], current["visual_text"]))
            screenshot = ex.screenshot(f"{index:02}-{item.surface}") if ex.parameters.get("screenshots") else ""
            return dict(actions=actions, screenshot=screenshot)
        try:
            outcome = yield from attempt_scene(ex, item.surface, item.title, perform,
                recover=(lambda error: recover(item.surface, error)) if recover else None)
        finally:
            ex.recording.end_step()
        row = dict(status="failed", error=outcome.error) if isinstance(outcome, SceneFailure) else dict(status="passed", **outcome)
        ex.final_evidence["overview_scenes"].append(dict(surface=item.surface, source_scene=item.source_id,
                                                       title=item.title, **row))
        ex.progress.emit(round(index / len(scenes) * 95), item.title)
