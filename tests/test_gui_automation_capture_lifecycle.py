from __future__ import annotations

from tests.input_safety_test_support import isolated_input_safety

import json
import threading

import numpy as np
import pytest
from PIL import Image

from automation_runtime.manager_gui.gui_automation import core, projects
from screph_input.actuation import (
    ActuationMode,
    GuiActuationDisabled,
    GuiActuationError,
    RecordingGuiActuator,
    create_gui_actuator,
)
from automation_runtime.manager_gui.gui_automation.recorded_capture import (
    RecordedScreenCapture,
)
from screph_input.preflight import (
    preflight_gui_actuation,
)
from screph_input.session import (
    GuiAutomationCancelled,
    GuiAutomationSession,
)


class _TextRecognizerStub:
    def __init__(self, _tesseract_cmd=None):
        pass


def test_recorded_controller_template_recognition_uses_the_composed_source(
    tmp_path,
    monkeypatch,
):
    frames_dir = tmp_path / "frames"
    templates_dir = tmp_path / "templates"
    frames_dir.mkdir()
    templates_dir.mkdir()

    rng = np.random.default_rng(42)
    frame = rng.integers(0, 256, size=(64, 96, 3), dtype=np.uint8)
    expected_bbox = (31, 19, 48, 32)
    left, top, right, bottom = expected_bbox
    template = frame[top:bottom, left:right]
    Image.fromarray(frame, mode="RGB").save(frames_dir / "frame_0001.png")
    Image.fromarray(template, mode="RGB").save(templates_dir / "marker.png")

    monkeypatch.setattr(core, "TextRecognizer", _TextRecognizerStub)
    controller = core.GuiBotController(
        {
            "templates_dir": str(templates_dir),
            "threshold": 0.99,
            "recorded_capture_path": str(frames_dir),
            "recorded_capture_loop": False,
        }
    )
    capture = controller._screen_capture
    try:
        assert isinstance(capture, RecordedScreenCapture)
        assert controller._template_recognizer.screen_capture is capture
        packet = controller.capture_frame()
        assert packet is not None
        assert packet.sequence == 1
        assert packet.image.flags.writeable is False
        assert controller.find_image("marker", frame=packet) == expected_bbox
        assert controller.find_image("marker", frame=packet) == expected_bbox
        assert capture.current_frame_index == 1
        assert controller.actuation_mode is ActuationMode.DISABLED
        with pytest.raises(GuiActuationDisabled):
            controller.click_bbox(expected_bbox)
    finally:
        controller.close()

    controller.close()
    assert capture.capture_screen_numpy() is None
    with pytest.raises(RuntimeError, match="already closed"):
        controller.find_image("marker")


def test_recorded_eof_emits_one_typed_source_status(
    tmp_path,
    monkeypatch,
    capsys,
):
    frames_dir = tmp_path / "frames"
    frames_dir.mkdir()
    Image.new("RGB", (16, 12), "black").save(frames_dir / "frame.png")
    monkeypatch.setattr(core, "TextRecognizer", _TextRecognizerStub)
    monkeypatch.setenv("AM_GUI_SESSION_ID", "gui-session-eof")
    monkeypatch.setenv("AM_GUI_RUN_ID", "gui-run-eof")
    controller = core.GuiBotController(
        {
            "autoload_templates": False,
            "recorded_capture_path": str(frames_dir),
            "recorded_capture_loop": False,
        }
    )
    try:
        assert controller.capture_frame() is not None
        assert controller.capture_frame() is None
        assert controller.capture_frame() is None
    finally:
        controller.close()

    events = [
        json.loads(line.removeprefix("EVT "))
        for line in capsys.readouterr().out.splitlines()
        if line.startswith("EVT ")
    ]
    source_events = [event for event in events if event["type"] == "gui.source_status"]
    assert len(source_events) == 1
    assert source_events[0]["payload"] == {
        "state": "eof",
        "source_kind": "folder",
        "current_frame_index": 1,
        "total_frames": 1,
        "loop_count": 0,
        "error_code": "",
        "detail": "image sequence reached EOF",
    }


def test_controller_closes_injected_source_when_initialization_fails(monkeypatch):
    class _Capture:
        def __init__(self):
            self.close_calls = 0

        def close(self):
            self.close_calls += 1

    class _BrokenRecognizer:
        def __init__(self, *_args, **_kwargs):
            raise RuntimeError("template initialization failed")

    capture = _Capture()
    monkeypatch.setattr(core, "TemplateRecognizer", _BrokenRecognizer)

    try:
        core.GuiBotController(screen_capture=capture)
    except RuntimeError as exc:
        assert str(exc) == "template initialization failed"
    else:
        raise AssertionError("controller initialization must fail")

    assert capture.close_calls == 1


def test_recorded_actuation_requires_explicit_safe_mode_or_live_approval(
    monkeypatch,
):
    monkeypatch.delenv("AM_ACTUATION_MODE", raising=False)
    monkeypatch.delenv("AM_ALLOW_LIVE_ACTUATION", raising=False)
    assert create_gui_actuator().mode is ActuationMode.DISABLED
    recording = RecordingGuiActuator()
    point = recording.click_area(
        (10, 20, 30, 40),
        button="left",
        clicks=1,
        interval=0,
        pause_before=0,
        pause_after=0,
    )
    assert point == (25, 40)
    assert [record.action for record in recording.records] == ["click"]

    with pytest.raises(GuiActuationError, match="requires"):
        create_gui_actuator(
            {
                "actuation_mode": "live",
            }
        )
    preflight = preflight_gui_actuation({"actuation_mode": "live"})
    assert not preflight.ready
    assert "not approved" in preflight.detail
    inspected = preflight_gui_actuation(
        {"actuation_mode": "live"},
        require_live_approval=False,
    )
    assert "not approved" not in inspected.detail

    approved_live = create_gui_actuator(
        {
            "actuation_mode": "live",
            "allow_live_actuation": True,
            "actuation_preflight_passed": True,
        }
    )
    assert approved_live.mode is ActuationMode.LIVE
    approved_live.close()


def test_session_cancel_interrupts_a_long_poll_wait():
    class _Capture:
        def capture_screen_numpy(self, _region=None):
            return None

        def close(self):
            pass

    session = GuiAutomationSession(_Capture(), session_id="cancel-test")
    started = threading.Event()
    cancelled = threading.Event()

    def wait_for_cancel():
        started.set()
        try:
            session.wait(30)
        except GuiAutomationCancelled:
            cancelled.set()

    worker = threading.Thread(target=wait_for_cancel)
    worker.start()
    assert started.wait(1)
    session.cancel()
    worker.join(1)

    assert not worker.is_alive()
    assert cancelled.is_set()


def test_default_controller_replacement_closes_previous_resources():
    class _Controller:
        def __init__(self):
            self.close_calls = 0

        def close(self):
            self.close_calls += 1

    first = _Controller()
    second = _Controller()
    core.close_default_controller()
    try:
        core.set_default_controller(first)
        core.set_default_controller(second)
        assert first.close_calls == 1
        assert second.close_calls == 0

        core.close_default_controller()
        assert second.close_calls == 1
    finally:
        core.close_default_controller()


def test_legacy_project_facade_tracks_default_project_identity(monkeypatch, tmp_path):
    class _Controller:
        def __init__(self, project_path):
            self.project_path = str(project_path)
            self.close_calls = 0

        def close(self):
            self.close_calls += 1

    load_calls = []

    def materialize(project_path, threshold=None, *, window_binding=None, project_files=None):
        assert window_binding is None and project_files is None
        load_calls.append((str(project_path), threshold))
        return _Controller(project_path), []

    monkeypatch.setattr(projects, "load_project", materialize)
    first_path = tmp_path / "first.json"
    second_path = tmp_path / "second.json"
    core.close_default_controller()
    try:
        first, _elements = core.load_project(first_path, threshold=0.9)
        assert core.get_default_controller(str(first_path.resolve())) is first
        assert load_calls == [(str(first_path), 0.9)]

        second = core.get_default_controller(str(second_path))
        assert second is not first
        assert first.close_calls == 1
        assert load_calls[-1] == (str(second_path), None)
    finally:
        core.close_default_controller()


@pytest.mark.parametrize("environment,argument,expected", [
    (None, None, "eng"),
    ("", None, "eng"),
    ("rus+eng", None, "rus+eng"),
    ("rus", "deu", "deu"),
])
def test_ocr_language_follows_the_manager_unless_the_program_names_one(
    monkeypatch, environment, argument, expected,
):
    languages = []

    class _Recognizer(_TextRecognizerStub):
        def recognize_text(self, _image, *, lang):
            languages.append(lang)
            return "text", {}

    monkeypatch.setattr(core, "TextRecognizer", _Recognizer)
    if environment is None:
        monkeypatch.delenv("AM_OCR_LANG", raising=False)
    else:
        monkeypatch.setenv("AM_OCR_LANG", environment)
    frame = np.zeros((4, 5, 3), dtype=np.uint8)
    source = type("Source", (), {
        "capture_screen_numpy": lambda self, region=None: frame, "close": lambda self: None})()
    options = {} if argument is None else {"ocr_lang": argument}
    with core.GuiBotController(
        {"autoload_templates": False}, screen_capture=source, actuator=RecordingGuiActuator(), **options,
    ) as controller:
        assert controller.read_text_region() == "text"
        assert controller.read_text_region(lang="fra") == "text"
    assert languages == [expected, "fra"]
