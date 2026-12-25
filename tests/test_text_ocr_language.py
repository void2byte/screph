from types import SimpleNamespace
from pathlib import Path

import numpy as np
import pytest

from screen_selector.cv.methods.text_ocr.gui import TextOCRParams
from screen_selector.cv.methods.text_ocr.runner import (
    _resolve_tesseract_languages,
    run_text_ocr,
)
from screen_selector.cv.methods.text_ocr.settings_access import (
    OCR_LANGUAGE_KEY,
    TextOCRSettings,
)
from settings_core.issues import get_settings_issue_reporter
from vision.text_recognition import (
    TextRecognizer,
    _map_osd_script_to_language,
    _parse_osd_output,
)


def _native_ocr_data(rows):
    native = [{"text": text, "conf": 90, "left": 5 + index * 25, "top": 10,
               "width": 20, "height": 10, "page_num": 1, "block_num": 1,
               "par_num": 1, "line_num": 1, "word_num": index + 1, **changes}
              for index, (text, changes) in enumerate(rows)]
    return {key: [row[key] for row in native] for key in native[0]}


def test_native_ocr_line_records_preserve_groups_order_scaled_boxes_and_confidence():
    from screen_selector.cv.methods.text_ocr.records import ocr_records
    data = _native_ocr_data([("Gate", {"left": 60, "conf": 80}),
                             ("Itamo", {"left": 10, "conf": 100}),
                             ("Other", {"page_num": 2})])
    words, lines, text_lines = ocr_records(data, width=100, height=40, scale=2, conf_min=40)
    assert words[0]["word_num"] == 1 and words[1]["word_num"] == 2
    assert lines == [
        {"text": "Itamo Gate", "box": [5, 5, 35, 5], "conf": 90.0,
         "page_num": 1, "block_num": 1, "par_num": 1, "line_num": 1},
        {"text": "Other", "box": [27, 5, 10, 5], "conf": 90.0,
         "page_num": 2, "block_num": 1, "par_num": 1, "line_num": 1}]
    assert text_lines == ["Itamo Gate", "", "Other"]


@pytest.mark.parametrize("fault", ["missing_ids", "zero_ids", "nonfinite", "out_of_bounds",
                                  "low_confidence", "overlong_word", "overlong_line", "non_string_text"])
def test_native_ocr_rejects_incomplete_line_instead_of_inventing_exact_target(fault):
    from screen_selector.cv.methods.text_ocr.records import ocr_records
    data = _native_ocr_data([("Itamo", {}), ("Gate", {})])
    if fault == "missing_ids": data.pop("page_num")
    elif fault == "zero_ids": data["line_num"] = [0, 0]
    elif fault == "nonfinite": data["conf"][1] = float("nan")
    elif fault == "out_of_bounds": data["width"][1] = 200
    elif fault == "low_confidence": data["conf"][1] = 10
    elif fault == "overlong_word": data["text"][1] = "x" * 4097
    elif fault == "overlong_line": data["text"] = ["x" * 3000, "y" * 3000]
    else: data["text"][1] = 17
    words, lines, _ = ocr_records(data, width=100, height=40, scale=1, conf_min=40)
    assert words and lines == []


def test_native_ocr_bounds_omit_unread_line_members_instead_of_returning_partial_target():
    from screen_selector.cv.methods.text_ocr.records import MAX_OCR_WORDS, ocr_records
    data = _native_ocr_data([("Itamo", {"left": 5})] * (MAX_OCR_WORDS + 1))
    words, lines, _ = ocr_records(data, width=100, height=40, scale=1, conf_min=40)
    assert len(words) == MAX_OCR_WORDS and lines == []


def test_native_ocr_does_not_invent_missing_ids_but_retains_valid_word_identity():
    from screen_selector.cv.methods.text_ocr.records import ocr_records
    data = _native_ocr_data([("Itamo", {})])
    data.pop("line_num")
    words, lines, _ = ocr_records(data, width=100, height=40, scale=1, conf_min=40)
    assert lines == [] and "line_num" not in words[0]
    assert words[0]["page_num"] == 1 and words[0]["word_num"] == 1


class _DummySettings:
    def __init__(self, value):
        self._value = value

    def get_setting(self, key, default=None, expected_type=None):
        if key == OCR_LANGUAGE_KEY:
            value = self._value if self._value is not None else default
        else:
            value = default
        if expected_type is not None and value is not None:
            return expected_type(value)
        return value


class _BrokenSettings:
    def get_setting(self, *_args, **_kwargs):
        raise RuntimeError("settings read failed")


def test_text_ocr_runner_prefers_method_language_over_global_setting():
    params = TextOCRParams(backend="tesseract", language="deu,eng")
    settings = _DummySettings("eng")

    assert _resolve_tesseract_languages(params, settings) == "deu+eng"


def test_text_ocr_runner_uses_global_language_and_defaults_to_eng_when_blank():
    params = TextOCRParams(backend="tesseract")

    assert _resolve_tesseract_languages(params, _DummySettings("rus,eng")) == "rus+eng"
    assert _resolve_tesseract_languages(params, _DummySettings("")) == "eng"


def test_text_ocr_runner_allows_auto_language_setting():
    params = TextOCRParams(backend="tesseract")

    assert _resolve_tesseract_languages(params, _DummySettings("auto")) == "auto"


def test_text_ocr_runner_reports_settings_fallback_before_default():
    reporter = get_settings_issue_reporter()
    reporter.clear()
    params = TextOCRParams(backend="tesseract")

    assert _resolve_tesseract_languages(params, _BrokenSettings()) == "eng"
    issues = [
        issue for issue in reporter.issues() if issue.key == OCR_LANGUAGE_KEY
    ]
    assert issues
    assert issues[0].reason == "default_fallback"


def test_text_ocr_settings_reports_missing_runtime_dependency(monkeypatch, tmp_path):
    monkeypatch.setenv("SCREPH_CONFIG_DIR", str(tmp_path))

    settings = TextOCRSettings.load(_DummySettings("eng"))

    assert settings.tesseract_path == ""
    assert settings.tesseract_source == "runtime_dependencies.components.ocr.runtime"
    assert "Tesseract OCR runtime" in settings.tesseract_dependency_error


def test_text_ocr_runner_uses_settings_access_boundary():
    source = Path("screen_selector/cv/methods/text_ocr/runner.py").read_text(
        encoding="utf-8"
    )

    assert "get_setting(" not in source
    assert "set_setting(" not in source


def test_text_ocr_runner_refuses_hidden_tesseract_fallback(monkeypatch, tmp_path):
    monkeypatch.setenv("SCREPH_CONFIG_DIR", str(tmp_path))

    _mask, contours, metrics, _preview = run_text_ocr(
        np.zeros((24, 48, 3), dtype=np.uint8),
        TextOCRParams(backend="tesseract"),
        panel=None,
    )

    assert contours == []
    assert metrics["error"] == "Tesseract not found"
    assert "Tesseract OCR runtime" in metrics["tesseract_dependency_error"]


def test_text_recognizer_requires_explicit_tesseract_path(monkeypatch):
    import vision.text_recognition as text_recognition_module

    dummy_pytesseract = SimpleNamespace(
        pytesseract=SimpleNamespace(tesseract_cmd=""),
        get_tesseract_version=lambda: (_ for _ in ()).throw(
            AssertionError("TextRecognizer must not auto-probe pytesseract")
        ),
    )

    monkeypatch.setattr(text_recognition_module, "pytesseract", dummy_pytesseract)

    recognizer = TextRecognizer()

    assert recognizer.is_available() is False


def test_text_recognizer_source_has_no_path_or_env_fallbacks():
    source = Path("vision/text_recognition.py").read_text(encoding="utf-8")

    assert "shutil.which" not in source
    assert "TESSERACT_CMD" not in source
    assert "Program Files\\Tesseract-OCR" not in source


def test_parse_osd_output_and_map_script_to_language():
    parsed = _parse_osd_output(
        "Orientation in degrees: 0\nRotate: 0\nScript: Cyrillic\nScript confidence: 9.7\n"
    )

    assert parsed["script"] == "Cyrillic"
    assert parsed["rotate"] == 0
    assert parsed["script_confidence"] == 9.7
    assert _map_osd_script_to_language("Cyrillic", ["eng", "rus", "osd"]) == "rus"
    assert _map_osd_script_to_language("Unknown", ["eng", "osd"]) == "eng"


def test_text_recognizer_detect_language_hint_uses_osd_script(monkeypatch):
    import vision.text_recognition as text_recognition_module

    dummy_pytesseract = SimpleNamespace(
        pytesseract=SimpleNamespace(tesseract_cmd=""),
        get_tesseract_version=lambda: SimpleNamespace(public="5.0.0"),
        image_to_osd=lambda image, config="", timeout=0: (
            "Orientation in degrees: 0\nRotate: 0\nScript: Cyrillic\nScript confidence: 9.7\n"
        ),
    )

    monkeypatch.setattr(text_recognition_module, "pytesseract", dummy_pytesseract)
    monkeypatch.setattr(
        text_recognition_module.TextRecognizer,
        "_check_tesseract_availability",
        lambda self: True,
    )
    monkeypatch.setattr(
        text_recognition_module,
        "get_tesseract_languages",
        lambda tesseract_cmd=None: ["eng", "rus", "osd"],
    )

    recognizer = TextRecognizer(tesseract_cmd="tesseract")
    language, payload = recognizer.detect_language_hint(
        np.zeros((24, 48, 3), dtype=np.uint8),
    )

    assert language == "rus"
    assert payload["script"] == "Cyrillic"
    assert payload["language"] == "rus"


def test_text_recognizers_bind_their_executable_and_bound_all_process_calls(monkeypatch):
    import vision.text_recognition as module

    probes = []
    operations = []
    sdk_state = SimpleNamespace(tesseract_cmd="original")
    fail_operation = []

    def probe(command, **kwargs):
        probes.append((command, kwargs))
        output = "tesseract 5.5.0\n" if command[1] == "--version" else (
            "List of available languages (2):\neng\nrus\n"
        )
        return SimpleNamespace(stdout=output)

    def record(image, **kwargs):
        operations.append((sdk_state.tesseract_cmd, kwargs["timeout"]))
        if fail_operation:
            raise RuntimeError("Tesseract process timeout")

    def text(image, **kwargs):
        record(image, **kwargs)
        return "hello"

    def tsv(image, **kwargs):
        record(image, **kwargs)
        assert kwargs["extension"] == "tsv"
        return (
            "level\tpage_num\tblock_num\tpar_num\tline_num\tword_num\tleft\ttop\twidth\theight\tconf\ttext\n"
            "5\t1\t1\t1\t1\t1\t2\t3\t10\t11\t96.5\t\"пример\"\n"
        )

    def osd(image, **kwargs):
        record(image, **kwargs)
        return "Script: Cyrillic\n"

    monkeypatch.setattr(module.subprocess, "run", probe)
    monkeypatch.setattr(module, "pytesseract", SimpleNamespace(
        pytesseract=sdk_state, image_to_string=text, image_to_osd=osd,
        run_and_get_output=tsv,
    ))
    first = TextRecognizer("first.exe", timeout_sec=0.25)
    second = TextRecognizer("second.exe", timeout_sec=0.5)
    image = np.zeros((24, 48, 3), dtype=np.uint8)
    assert first.recognize_text(image)[0] == "hello"
    data = second.get_data(image)
    assert data["text"] == ['"пример"']
    assert data["conf"] == [96.5]
    assert data["left"] == [2]
    assert first.detect_script(image)["script"] == "Cyrillic"
    assert module.get_tesseract_languages("first.exe") == ["eng", "rus"]
    assert operations == [("first.exe", 0.25), ("second.exe", 0.5), ("first.exe", 0.25)]
    second.get_data(image, timeout_sec=0.125)
    second.get_data(image)
    assert operations[-2:] == [("second.exe", 0.125), ("second.exe", 0.5)]
    assert second.timeout_sec == 0.5
    for timeout in (0, -1, float("inf"), float("nan")):
        with pytest.raises(ValueError, match="positive finite"):
            second.get_data(image, timeout_sec=timeout)
    assert [args for args, _ in probes] == [
        ["first.exe", "--version"], ["second.exe", "--version"], ["first.exe", "--list-langs"],
    ]
    assert all(kwargs["timeout"] == module.TESSERACT_PROBE_TIMEOUT_SEC for _, kwargs in probes)

    fail_operation.append(True)
    text, metrics = first.recognize_text(image)
    assert text == ""
    assert "timeout" in metrics["error"]
    assert sdk_state.tesseract_cmd == "original"


def test_text_recognizer_probe_timeout_does_not_report_availability(monkeypatch):
    import vision.text_recognition as module

    def timed_out(command, **kwargs):
        raise module.subprocess.TimeoutExpired(command, kwargs["timeout"])

    monkeypatch.setattr(module.subprocess, "run", timed_out)
    recognizer = TextRecognizer("stalled.exe")
    assert recognizer.is_available() is False
    assert module.get_tesseract_languages("stalled.exe") == []


def test_text_recognizer_rejects_unbounded_timeout():
    for timeout in (0, -1, float("inf"), float("nan")):
        with pytest.raises(ValueError, match="positive finite"):
            TextRecognizer("unused.exe", timeout_sec=timeout)
