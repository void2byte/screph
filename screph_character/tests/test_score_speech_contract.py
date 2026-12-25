"""Raw authored cues stay durable while speech consumers receive only words."""
import json
from types import SimpleNamespace

import pytest

from application_test_lab import narration
from application_test_lab.demo_authoring import (
    ScriptStore, builtin_script, default_scene, empty_script, presentation_allowance,
    scene_edit, validate_script, validated_parameter,
)
from application_test_lab.demo_script_catalog import scene_cards
from application_test_lab.demonstrations import DEMONSTRATIONS
from application_test_lab.narration_catalog import source_texts
from screph_character.speech_score import ScoreSyntaxError, combine_scores, format_cue


def authored_scene():
    identity = next(definition.scenario_id for definition in DEMONSTRATIONS if definition.chapter)
    card = next(card for card in scene_cards(identity) if card.result_text and card.commands_supported)
    document = empty_script(identity)
    edit = default_scene(card)
    document["scenes"][card.key] = edit
    return document, edit, card


def caption(speech):
    return {"kind": "caption", "text": "Пояснение", "speech_text": speech, "seconds": 0}


def test_validation_keeps_raw_cues_in_all_three_sources():
    document, edit, _card = authored_scene()
    edit["speech_text"] = "Начало " + format_cue(0, "nod", 1)
    edit["result_speech"] = "Результат " + format_cue(1, "wave", 1)
    edit["commands"].append(caption("Пояснение " + format_cue(2, "bow", 1)))
    assert validate_script(document) == document
    assert "speech_markup" not in json.dumps(document)


@pytest.mark.parametrize("source", ["speech_text", "result_speech", "caption"])
def test_validation_rejects_malformed_cue_in_each_source(source):
    document, edit, _card = authored_scene()
    if source == "caption":
        edit["commands"].append(caption("Текст [[skrep broken]]"))
    else:
        edit[source] = "Текст [[skrep broken]]"
    with pytest.raises(ScoreSyntaxError):
        validate_script(document)


def test_all_scene_sources_share_limit_and_step_origin():
    document, edit, _card = authored_scene()
    edit["speech_text"] = "Начало " + " ".join(format_cue(i, "nod", 1) for i in range(4))
    edit["result_speech"] = "Результат " + " ".join(format_cue(i, "nod", 1) for i in range(4, 8))
    assert validate_script(document) == document
    edit["commands"].append(caption("Ещё " + format_cue(8, "nod", 1)))
    with pytest.raises(ScoreSyntaxError, match="at most 8") as caught:
        validate_script(document)
    assert caught.value.text_index == 2
    edit["commands"][-1] = caption("Ещё " + format_cue(0.5, "nod", 1))
    edit["result_speech"] = "Результат"
    with pytest.raises(ScoreSyntaxError, match="overlap") as caught:
        validate_script(document)
    assert caught.value.text_index == 2


def test_combiner_sorts_all_sources_and_reports_local_spans():
    first = "🙂 " + format_cue(0.2, "nod", 0.4)
    second = "Результат " + format_cue(0.6, "wave", 1)
    cues = combine_scores(second, first)
    assert [cue.at_seconds for cue in cues] == [0.2, 0.6]
    assert first[cues[0].start:cues[0].end] == format_cue(0.2, "nod", 0.4)
    with pytest.raises(ScoreSyntaxError) as caught:
        combine_scores("Обычный текст", "🙂 [[skrep broken]]")
    assert caught.value.text_index == 1
    assert caught.value.start == 2


def test_motion_only_edits_keep_audio_keys_and_budget():
    document, edit, card = authored_scene()
    edit["speech_text"] = card.speech_text + " " + format_cue(0, "nod", 1)
    edit["result_speech"] = card.result_speech + " " + format_cue(1, "wave", 1)
    assert narration.text_key(edit["speech_text"]) == narration.text_key(card.speech_text)
    parameters = {"demo_script": json.dumps(document), "narration_enabled": True}
    assert presentation_allowance(document["scenario_id"], parameters, 100) == 0
    edit["speech_text"] = "Изменённая речь " + format_cue(0, "nod", 1)
    parameters["demo_script"] = json.dumps(document)
    assert presentation_allowance(document["scenario_id"], parameters, 100) == 240


def test_tts_inventory_contains_only_clean_authored_words():
    document, edit, _card = authored_scene()
    edit["speech_text"] = "Авторское начало " + format_cue(0, "nod", 1)
    edit["result_speech"] = "Авторский результат " + format_cue(1, "wave", 1)
    edit["commands"].append(caption("Авторское пояснение " + format_cue(2, "bow", 1)))
    texts = source_texts((document["scenario_id"],), include_launch_notice=False,
                         script_documents={document["scenario_id"]: document}, jokes_enabled=False)
    for text in ("Авторское начало", "Авторский результат", "Авторское пояснение"):
        assert texts[narration.text_key(text)] == text
    assert all("[[skrep" not in text for text in texts.values())


def test_normalization_removes_cues_before_hashing_and_word_spacing():
    raw = "Привет" + format_cue(0, "nod", 1) + "мир!"
    assert narration.normalized_text(raw, "", " Далее\nтекст.") == "Привет мир! Далее текст."
    assert narration.text_key(raw) == narration.text_key("Привет мир!")
    with pytest.raises(ScoreSyntaxError):
        narration.text_key("[[skrep broken]]")


def test_play_cleans_before_humor_localization_and_audio_lookup(monkeypatch, tmp_path):
    from application_test_lab import demo_humor, demo_timing, narration_checks
    seen = []
    monkeypatch.setattr(demo_humor, "alternative_speech",
                        lambda execution, text, **kwargs: seen.append(("humor", text)) or text)
    monkeypatch.setattr(demo_timing, "emit_timing", lambda *args, **kwargs: None)
    monkeypatch.setattr(narration_checks, "duration_expectation", lambda path: {"duration_s": 1})
    monkeypatch.setattr(narration, "narration_asset",
                        lambda text, **kwargs: seen.append(("asset", text)) or tmp_path / "clip.wav")
    fake = SimpleNamespace(
        busy=False, execution=SimpleNamespace(parameters={}), locale="ru-RU", asset_directory=None,
        text_resolver=lambda text, locale: seen.append(("locale", text)) or text,
        audio=SimpleNamespace(play=lambda path: seen.append(("play", path))),
        _pause_reasons=set(),
    )
    narration.DemoNarration.play(fake, "Привет " + format_cue(0, "nod", 1))
    assert seen[:3] == [("humor", "Привет"), ("locale", "Привет"), ("asset", "Привет")]
    assert fake.text == "Привет"


def test_busy_queue_also_receives_clean_speech():
    fake = SimpleNamespace(busy=True, _humor_filler=True, _pending_speech=None,
                           execution=SimpleNamespace(parameters={}))
    narration.DemoNarration.play(fake, "Привет " + format_cue(0, "nod", 1))
    assert fake._pending_speech == "Привет"


def test_builtin_script_is_current_and_cleans_to_existing_speech():
    identity = "demo.program-overview"
    document = builtin_script(identity)
    assert document["scenes"]
    assert validated_parameter("", identity) == validate_script(document)
    cards = {card.key: card for card in scene_cards(identity)}
    for key, edit in document["scenes"].items():
        assert narration.normalized_text(edit["speech_text"]) == narration.normalized_text(cards[key].speech_text)


def test_builtin_fallback_respects_explicit_root_and_saved_user_document(tmp_path):
    identity = "demo.program-overview"
    store = ScriptStore(tmp_path)
    assert store.load(identity) == empty_script(identity)
    store = ScriptStore(tmp_path, use_builtin=True)
    assert store.load(identity) == builtin_script(identity)
    saved = empty_script(identity)
    store.save(saved)
    assert store.load(identity) == saved


def test_builtin_scene_is_cached_for_the_execution(monkeypatch):
    from application_test_lab import demo_authoring
    identity = "demo.program-overview"
    document = builtin_script(identity)
    calls = []
    monkeypatch.setattr(demo_authoring, "builtin_script",
                        lambda scenario: calls.append(scenario) or document)
    execution = SimpleNamespace(parameters={}, scenario_id=identity)
    key = next(iter(document["scenes"]))
    assert scene_edit(execution, key) == document["scenes"][key]
    assert scene_edit(execution, key) == document["scenes"][key]
    assert calls == [identity]
    execution.parameters["demo_script"] = json.dumps(empty_script(identity))
    assert scene_edit(execution, key) is None
    assert calls == [identity]
    execution.parameters["demo_script"] = ""
    assert scene_edit(execution, key) == document["scenes"][key]
    assert calls == [identity, identity]


def test_missing_required_builtin_is_an_explicit_error(monkeypatch, tmp_path):
    from utils import app_paths
    monkeypatch.setattr(app_paths, "get_resource_file", lambda *parts: tmp_path / "missing.json")
    with pytest.raises(ValueError, match="отсутствует"):
        builtin_script("demo.program-overview")
    assert builtin_script("demo.applied-capture") is None
