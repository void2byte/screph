"""Finite optional narration variants; independent of the character and its clock."""
from functools import lru_cache

from .demonstration_speech import russian_speech_text
from .narration import normalized_text, text_key


@lru_cache(maxsize=64)
def _lines(scenario_id):
    from .demo_humor_content import HUMOR_LINES
    from .demo_script_catalog import scene_cards
    cards = {card.key: card for card in scene_cards(scenario_id)}
    return tuple((cards[line.scene], line) for line in HUMOR_LINES.get(scenario_id, ()))


def with_humor(sources, scenario_ids, *, enabled, documents=None):
    """None inventories both versions; True inventories exact optional playback."""
    from .demonstrations import DEMONSTRATIONS
    result = dict(sources)
    ids = tuple(scenario_ids) if scenario_ids is not None else tuple(d.scenario_id for d in DEMONSTRATIONS)
    for identity in ids:
        edited = (documents or {}).get(identity, {}).get("scenes", {})
        for card, line in _lines(identity):
            if card.key in edited:
                continue
            if enabled is True:
                result.pop(text_key(card.speech_text), None)
            for text in (line.speech_text, line.wait_speech):
                text = russian_speech_text(text)
                if text:
                    result[text_key(text)] = text
    return result


def alternative_speech(execution, text, *, locale="ru-RU"):
    """Only replace the exact authored default, never a developer's scene edit."""
    if not execution.parameters.get("jokes_enabled", False) or locale != "ru-RU":
        return text
    execution._demo_humor_context = None
    from .demo_authoring import scene_edit
    spoken = russian_speech_text(normalized_text(text))
    for card, line in _lines(execution.scenario_id):
        if spoken == card.speech_text and scene_edit(execution, card.key) is None:
            chosen = russian_speech_text(line.speech_text)
            execution._demo_humor_context = card.key
            _record(execution, "replacement", card.key, chosen, source_clip=text_key(spoken))
            return chosen
    return text


def speech_gesture_cue(execution, text, duration_s, *, wait_filler=False):
    """Describe an exact authored joke; the character owns gesture execution.

    The prefix word fraction estimates the joke onset in the prepared clip;
    it is explicitly distinguished from word-level audio alignment.
    """
    if not execution.parameters.get("jokes_enabled", False):
        return None
    from .demo_authoring import scene_edit
    spoken = russian_speech_text(normalized_text(text))
    for card, line in _lines(execution.scenario_id):
        if scene_edit(execution, card.key) is not None:
            continue
        expected = line.wait_speech if wait_filler else line.speech_text
        if spoken != russian_speech_text(normalized_text(expected)):
            continue
        if wait_filler:
            onset = 0.
        else:
            joke = russian_speech_text(normalized_text(line.joke_text))
            split = spoken.find(joke) if joke else -1
            if split < 0:
                raise ValueError("The authored joke must occur in its narration")
            onset = duration_s*len(spoken[:split].split())/max(1, len(spoken.split()))
        return dict(scene=card.key, action=line.wait_gesture if wait_filler else line.speech_gesture,
                    onset_s=onset, kind="humor_wait" if wait_filler else "humor_speech",
                    onset_source="clip_start" if wait_filler else "instruction_word_fraction")
    return None


def _record(execution, kind, scene, text, **details):
    from .demo_timing import emit_timing
    row = dict(kind=kind, scene=scene, clip=text_key(text), speech_text=text, **details)
    if getattr(execution, "final_evidence", None) is None:
        execution.final_evidence = {}
    rows = execution.final_evidence.setdefault("demo_humor", [])
    rows.append(row)
    del rows[:-128]
    emit_timing(execution, "demo_humor", **row)


def fill_silent_wait(execution, wait_id):
    """At most one clip after a contextual instruction during a real silent wait.

    The source predicate, operation deadline and original continuation stay in
    charge. DemoNarration queues the next instruction behind this finite clip.
    A long wait never repeats the joke or adds a presentation hold.
    """
    if not execution.parameters.get("jokes_enabled", False) or not execution.parameters.get("narration_enabled", False):
        return False
    from .narration import narrator
    voice = narrator(execution)
    if voice is None or voice.locale != "ru-RU" or voice.busy or voice.error:
        return False
    used = getattr(execution, "_demo_humor_wait_scenes", None)
    if used is None:
        used = execution._demo_humor_wait_scenes = set()
    scene = getattr(execution, "_demo_humor_context", None)
    if scene is None or scene in used:
        return False
    from .demo_authoring import scene_edit
    for card, line in _lines(execution.scenario_id):
        if card.key == scene and line.wait_speech and scene_edit(execution, scene) is None:
            used.add(scene)
            spoken = russian_speech_text(line.wait_speech)
            _record(execution, "wait", scene, spoken, wait_id=wait_id)
            voice.play(spoken, wait_filler=True)
            return True
    return False
