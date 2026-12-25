"""Behavioral contract of inline character speech scores."""
import math

import pytest

from screph_character.action_catalog import ACTION_BY_NAME, TARGET_ACTIONS
from screph_character.speech_score import ScoreSyntaxError, format_cue, parse_score


@pytest.mark.parametrize("text", ["", "Привет, мир!\n\nСледующий абзац.", "  text  ", "[[other text]]"])
def test_plain_speech_is_unchanged(text):
    parsed = parse_score(text)
    assert parsed.speech_text == text
    assert parsed.cues == ()


@pytest.mark.parametrize(("text", "expected"), [
    ("Привет[[skrep 00:01.200 nod 1.5s]]мир", "Привет мир"),
    ("Привет [[skrep 00:01.200 nod 1.5s]], мир!", "Привет, мир!"),
    ("([[skrep 00:01.200 nod 1.5s]]слово)", "(слово)"),
    ("Первая.\n\n[[skrep 00:01.200 nod 1.5s]]Вторая.", "Первая.\n\nВторая."),
    ("[[skrep 00:01.200 nod 1.5s]]  Привет", "Привет"),
    ("Конец  [[skrep 00:01.200 nod 1.5s]]", "Конец"),
    ("a[[skrep 00:00.000 nod 1s]][[skrep 00:01.000 wave 1s]]b", "a b"),
])
def test_cue_removal_preserves_speech_boundaries(text, expected):
    assert parse_score(text).speech_text == expected


def test_time_order_keeps_original_source_offsets():
    late = "[[skrep 01:02.345 wave 2s]]"
    early = "[[skrep 00:00.000 nod 0.25s]]"
    text = f"Start {late} middle {early} end."
    parsed = parse_score(text)
    assert parsed.speech_text == "Start middle end."
    assert [cue.at_seconds for cue in parsed.cues] == [0, 62.345]
    assert [cue.action for cue in parsed.cues] == ["nod", "wave"]
    for cue in parsed.cues:
        assert text[cue.start:cue.end] == (early if cue.action == "nod" else late)


@pytest.mark.parametrize("marker", [
    "[[skrep 00:60.000 nod 1s]]", "[[skrep 05:00.001 nod 1s]]",
    "[[skrep 00:00.000 nod 0.249s]]", "[[skrep 00:00.000 nod 15.001s]]",
    "[[skrep 00:00.000 missing 1s]]", "[[skrep 00:00.000 nod nans]]",
    "[[skrep 00:00.000 nod infs]]", "[[skrep 00:00.000 nod -1s]]",
    "[[skrep 0:00.000 nod 1s]]", "[[skrep 00:00 nod 1s]]",
    "[[skrep 00:00.000 nod 1s]", "[[skrep", "[[skrep broken]]",
    "[[SKREP 00:00.000 nod 1s]]", "[[skrep 00:00.000 nod 1s extra]]",
    "[[skrep 00:00.000 __import__('os') 1s]]",
    "[[skrep 00:00.000 nod " + "9" * 400 + "s]]",
])
def test_invalid_cues_report_original_location(marker):
    with pytest.raises(ValueError, match=r"line 2, column 4"):
        parse_score("first\nabc" + marker)


@pytest.mark.parametrize("action", sorted(TARGET_ACTIONS))
def test_target_actions_are_rejected(action):
    with pytest.raises(ValueError, match="requires a widget target"):
        parse_score(f"[[skrep 00:00.000 {action} 1s]]")
    with pytest.raises(ValueError, match="requires a widget target"):
        format_cue(0, action, 1)


def test_all_non_target_catalog_actions_are_supported():
    for action in ACTION_BY_NAME.keys() - TARGET_ACTIONS:
        assert parse_score(format_cue(0, action, 1)).cues[0].action == action


def test_count_and_time_duration_boundaries():
    text = " ".join(format_cue(index * 2, "nod", 1) for index in range(8))
    assert len(parse_score(text).cues) == 8
    with pytest.raises(ValueError, match="at most 8"):
        parse_score(text + " " + format_cue(20, "nod", 1))
    assert parse_score(format_cue(300, "nod", 15)).cues[0].at_seconds == 300
    assert parse_score(format_cue(0, "nod", 0.25)).cues[0].seconds == 0.25


@pytest.mark.parametrize("offset", [0, 0.5, 0.999])
def test_overlap_rejected_even_with_unsorted_authoring(offset):
    with pytest.raises(ValueError, match="overlap"):
        parse_score(format_cue(offset, "wave", 1) + format_cue(0, "nod", 1))


def test_touching_intervals_are_allowed():
    assert len(parse_score(format_cue(1, "wave", 1) + format_cue(0, "nod", 1)).cues) == 2
    assert len(parse_score(format_cue(0.2, "wave", 0.4) + format_cue(0.6, "nod", 1)).cues) == 2


@pytest.mark.parametrize(("at", "seconds"), [
    (-0.001, 1), (300.001, 1), (math.nan, 1), (math.inf, 1),
    (0, math.nan), (0, math.inf), (0, 0.249), (0, 15.001),
])
def test_formatter_rejects_invalid_numbers(at, seconds):
    with pytest.raises(ValueError):
        format_cue(at, "nod", seconds)


def test_formatter_uses_canonical_timecode_and_decimal_duration():
    assert format_cue(59.9996, "nod", 1.5) == "[[skrep 01:00.000 nod 1.5s]]"
    assert format_cue(1.2, "nod", 1.5) == "[[skrep 00:01.200 nod 1.5s]]"
    with pytest.raises(ValueError, match="unknown action"):
        format_cue(0, "missing", 1)


@pytest.mark.parametrize("marker", ["[[skrep broken]]", "[[skrep unfinished"])
def test_error_span_uses_python_unicode_character_offsets(marker):
    text = "🙂 Ошибка: " + marker
    with pytest.raises(ScoreSyntaxError) as caught:
        parse_score(text)
    assert caught.value.start == len("🙂 Ошибка: ")
    assert text[caught.value.start:caught.value.end] == marker
