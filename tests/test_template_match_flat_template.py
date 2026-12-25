"""A template without contrast holds no evidence for normalized correlation."""

from __future__ import annotations

import numpy as np
import pytest

from vision import recognition
from vision.cv_algorithms.gui_features import template_match


def _frame():
    return np.random.default_rng(20261222).integers(0, 256, (80, 120, 3), dtype=np.uint8)


@pytest.mark.parametrize("colour", [(0, 0, 0), (128, 128, 128), (10, 40, 90)])
def test_a_flat_template_matches_nothing(colour):
    # OpenCV answers 1.0 at every position here, which used to pass every threshold.
    template = np.full((12, 16, 3), colour, dtype=np.uint8)
    detections, mask, metrics = template_match(_frame(), template, threshold=0.85)
    assert detections == [] and not mask.any()
    assert metrics["best_score"] == 0.0


def test_a_template_without_edges_matches_nothing_in_edge_mode():
    template = np.full((12, 16, 3), 128, dtype=np.uint8)
    detections, _mask, metrics = template_match(_frame(), template, threshold=0.85, use_edges=True)
    assert detections == [] and metrics["best_score"] == 0.0


def test_a_flat_colour_is_still_found_by_squared_difference():
    frame = _frame()
    frame[30:42, 50:66] = (10, 40, 90)
    template = np.full((12, 16, 3), (10, 40, 90), dtype=np.uint8)
    detections, _mask, _metrics = template_match(frame, template, method="sqdiff_normed", threshold=0.99)
    assert [item["bbox"] for item in detections] == [[50, 30, 66, 42]]


@pytest.fixture
def recognizer(tmp_path):
    source = type("Source", (), {"close": lambda self: None})()
    with recognition.TemplateRecognizer(
            {"autoload_templates": False, "templates_dir": str(tmp_path)}, screen_capture=source) as value:
        yield value


def _flat(kind):
    if kind == "gray":
        return np.full((12, 16), 128, dtype=np.uint8)
    template = np.full((12, 16, 3), (10, 40, 90), dtype=np.uint8)
    if kind == "colour":
        return template
    # One colour under a partly transparent mask; the hidden pixels differ.
    alpha = np.full((12, 16, 1), 255, dtype=np.uint8)
    alpha[:, :6] = 0
    template[:, :6] = _frame()[:12, :6]
    return np.concatenate([template, alpha], axis=2)


@pytest.mark.parametrize("kind", ["gray", "colour", "masked"])
def test_the_automation_recognizer_does_not_find_a_flat_template(recognizer, kind, monkeypatch, capsys):
    # A generated program clicked the first point of the screen here.
    monkeypatch.setenv("AM_THRESHOLD", "0.8")
    assert recognizer.add_template("blank", _flat(kind))
    for _attempt in range(2):
        assert recognizer.find_template_match_in_image("blank", _frame(), threshold=0.0) is None
        assert recognizer.find_all_templates_in_image("blank", _frame(), threshold=0.0) == []
    messages = [line for line in capsys.readouterr().out.splitlines() if "blank" in line]
    assert len(messages) == 1 and messages[0].startswith("ERROR: ") and "одноцветн" in messages[0]


def test_a_replaced_flat_template_is_searched_again(recognizer):
    assert recognizer.add_template("button", _flat("colour"))
    assert recognizer.find_template_match_in_image("button", _frame()) is None
    frame = _frame()
    assert recognizer.add_template("button", frame[30:42, 50:66, ::-1].copy())
    assert recognizer.find_template_match_in_image("button", frame).bbox == (50, 30, 66, 42)
