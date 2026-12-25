"""A bounded recipe reaches either engine without changing a cached reader."""
from types import SimpleNamespace

import numpy as np
import pytest

from screen_selector.cv.methods.text_ocr import runner, neural_runner
from screen_selector.cv.methods.text_ocr.gui import TextOCRParams


def test_recipe_deadline_reaches_cached_tesseract(monkeypatch):
    calls = []
    class Reader:
        engine_version = "fixture"
        def is_available(self):
            return True
        def get_data(self, image, **kwargs):
            calls.append(kwargs)
            return {}
    panel = SimpleNamespace(_ocr_recognizer=Reader(), _ocr_last_path="selected.exe")
    monkeypatch.setattr(runner, "text_ocr_settings_for_panel", lambda _: SimpleNamespace(
        tesseract_path="selected.exe", language="eng"))
    monkeypatch.setattr(runner, "ocr_records", lambda *a, **k: ([], [], []))
    monkeypatch.setattr(runner, "render_ocr_words", lambda image, words: (image, [], None))
    image = np.zeros((20, 30, 3), dtype=np.uint8)
    params = TextOCRParams(backend="tesseract", language="eng")
    runner.run_text_ocr(image, params, panel, timeout_sec=.125)
    runner.run_text_ocr(image, params, panel, timeout_sec=.375)
    assert [row["timeout_sec"] for row in calls] == [.125, .375]


def test_recipe_deadline_reaches_neural_and_failure_stays_explicit(monkeypatch):
    calls = []
    monkeypatch.setattr(neural_runner, "neural_ocr_command_for_panel", lambda _: ["selected.exe"])
    def timed_out(image, **kwargs):
        calls.append(kwargs)
        raise TimeoutError("bounded OCR deadline")
    monkeypatch.setattr(neural_runner, "recognize_neural", timed_out)
    _, _, metrics, _ = runner.run_text_ocr(np.zeros((20, 30, 3), dtype=np.uint8),
        TextOCRParams(backend="rapidocr_ppocrv6_small"), timeout_sec=.25)
    assert calls[0]["timeout_sec"] == .25
    assert metrics["error_code"] == "ocr_runtime_error"


@pytest.mark.parametrize("timeout", [0, -1, float("inf"), float("nan")])
def test_unbounded_recipe_rejected_before_runtime(monkeypatch, timeout):
    monkeypatch.setattr(runner, "text_ocr_settings_for_panel",
        lambda _: pytest.fail("invalid deadline must not acquire a runtime"))
    with pytest.raises(ValueError, match="positive finite"):
        runner.run_text_ocr(np.zeros((20, 30, 3), dtype=np.uint8),
            TextOCRParams(backend="tesseract"), timeout_sec=timeout)
