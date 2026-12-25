"""The performer's line and the audio catalog must describe the same action."""
import ast
from pathlib import Path

import numpy as np
import pytest

from application_test_lab.demonstration_speech import description_speech, russian_speech_text, step_speech, result_speech


def test_titles_and_captions_are_not_repeated_in_speech():
    step = {"title": "Название", "on_screen": "Команда", "narration": "Причина действия.",
            "website_narration": "Краткое действие.", "success_on_screen": "Наблюдаемый результат."}
    assert step_speech(step) == "Причина действия."
    assert step_speech(step, website=True) == "Краткое действие."
    assert result_speech(step) == "Наблюдаемый результат."
    step["result_narration"] = ""
    assert result_speech(step) == ""


def test_every_route_uses_catalogued_speech_including_short_and_unavailable_steps():
    from application_test_lab.demonstrations import DEMONSTRATIONS
    from application_test_lab.guided_tour.scenario import load, select
    from application_test_lab.narration_catalog import source_texts
    inventory = set(source_texts().values())
    assert len(DEMONSTRATIONS) == len({demo.scenario_id for demo in DEMONSTRATIONS})
    for demo in DEMONSTRATIONS:
        assert russian_speech_text(demo.speech_text or description_speech(demo.description)) in inventory
        if not demo.chapter:
            continue
        story = load(chapter=demo.chapter)
        for preset in ("full", "website"):
            steps, visible = select(story, preset, demo.chapter, "complete")
            for step in steps:
                if step["id"] not in visible:
                    continue
                assert russian_speech_text(step_speech(step, website=preset == "website")) in inventory
                if result_speech(step):
                    assert russian_speech_text(result_speech(step)) in inventory


def test_guided_speech_has_user_explanations_not_implementation_status():
    from application_test_lab.guided_tour.scenario import load
    for chapter in ("all", "canvas_project"):
        story = load(chapter=chapter)
        for step in story["steps"]:
            for text in (step_speech(step), result_speech(step), step["on_screen"], step["website_narration"]):
                assert not any(term in text.lower() for term in ("адаптер", "полная глава", "полной главе", "текущем пакете", "reader", "workspace"))
            if step["gate"]:
                assert story["gates"][step["gate"]]["user_reason"] == step["narration"]
                assert not result_speech(step)


@pytest.mark.parametrize("method", ["Edges", "Color", "AdaptiveThreshold"])
def test_first_calculation_and_comparison_have_different_replicas(method):
    from screen_selector.cv.practice.catalog import EXERCISES
    from screen_selector.cv.practice.demonstration import narration_texts
    texts = narration_texts(next(ex for ex in EXERCISES if ex.method_id == method))
    first = texts["step"](("calculate", "first"))
    repeat = texts["step"](("calculate", "repeat"))
    assert first != repeat
    assert "с первой маской" not in first
    assert "первую маску" in first
    assert "с первой маской" in repeat
    with pytest.raises(ValueError):
        texts["step"](("calculate", None))


def test_exact_demo_code_includes_white_but_not_blue_or_threshold_boundary():
    from application_test_lab.journeys.custom_code_demo import CODE_SOURCE
    namespace = {}
    exec(compile(CODE_SOURCE, "reviewed_demo_code", "exec"), namespace)
    image = np.array([[[0, 0, 255], [255, 255, 255], [255, 0, 0], [0, 0, 180]]], dtype=np.uint8)
    result = namespace["process"]({"image": image})
    assert result["mask"].dtype == np.uint8
    assert np.array_equal(result["mask"], np.array([[255, 255, 0, 0]], dtype=np.uint8))
    assert result["text"] == "2"


def test_agent_live_descriptions_and_inventory_share_one_source():
    from application_test_lab.journeys.agent_annotation_texts import DESCRIPTIONS
    from application_test_lab.narration_catalog import source_texts
    from application_test_lab.journeys import agent_annotation
    inventory = set(source_texts().values())
    assert all(description_speech(text) in inventory for _title, text in DESCRIPTIONS.values())
    tree = ast.parse(Path(agent_annotation.__file__).read_text(encoding="utf-8"))
    for node in ast.walk(tree):
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id == "present":
            key = node.args[1]
            values = [key.body, key.orelse] if isinstance(key, ast.IfExp) else [key]
            assert all(isinstance(value, ast.Constant) and value.value in DESCRIPTIONS for value in values)
