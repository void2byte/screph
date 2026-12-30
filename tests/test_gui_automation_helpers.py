from __future__ import annotations

import json
from dataclasses import replace
from types import SimpleNamespace
from unittest.mock import Mock

import numpy as np
import pytest

import automation_runtime
from automation_runtime.manager_gui import gui_automation
from automation_runtime.manager_gui.gui_automation import core
from screph_input.session import (
    GuiAutomationCancelled,
    GuiFramePacket,
)
from vision.recognition import TemplateMatch

REGION = (10, 20, 110, 120)


@pytest.mark.parametrize("operation", ["find", "wait_for", "click", "move_to"])
@pytest.mark.parametrize("kind", ["image", "text"])
def test_screen_helpers_use_the_supplied_controller_and_emit_preview(
    monkeypatch, capsys, operation, kind,
):
    monkeypatch.setenv("AM_GUI_SESSION_ID", "preview")
    monkeypatch.setenv("AM_GUI_RUN_ID", "preview-run")
    bot = Mock(spec=core.GuiBotController)
    bot.get_template_metadata.return_value = {"path": "sample.png"}
    method = f"{operation}_{kind}"
    helper = getattr(automation_runtime, f"{method}_on_screen")
    assert helper is getattr(gui_automation, f"{method}_on_screen")
    with pytest.raises(TypeError):
        helper("sample")

    action = getattr(bot, method)
    assert helper(bot, "sample") is action.return_value
    action.assert_called_once()
    args, kwargs = action.call_args
    assert (args[0] if args else kwargs["template_name" if kind == "image" else "text"]) == "sample"
    event = json.loads(capsys.readouterr().out.removeprefix("EVT "))
    if kind == "image":
        bot.get_template_metadata.assert_called_once_with("sample")
        assert event["type"] == "gui.template"
        assert event["payload"]["path"] == "sample.png"
    else:
        bot.get_template_metadata.assert_not_called()
        assert event["type"] == "gui.text_search"
        assert event["payload"]["text"] == "sample"


class _FrameBot:
    def __init__(self, frames, matches):
        self._frames = iter(frames)
        self._matches = matches
        self.clock = 0.0
        self.capture_calls = []
        self.lookup_calls = []
        self.click_calls = []

    def get_template_metadata(self, _template_name):
        return None

    def capture_frame(self, region=None):
        self.capture_calls.append(region)
        return next(self._frames, None)

    def find_image_match(self, template_name, *, region, threshold, frame):
        self.lookup_calls.append((template_name, region, threshold, frame))
        confidence = self._matches.get((frame.sequence, template_name))
        if confidence is None:
            return None
        left = frame.sequence * 10
        return TemplateMatch(
            bbox=(left, 20, left + 8, 30),
            confidence=confidence,
            threshold=threshold if threshold is not None else 0.8,
        )

    def click_bbox(self, bbox, **kwargs):
        self.click_calls.append((bbox, kwargs))
        return (bbox[0], bbox[1])

    def wait(self, seconds):
        self.clock += max(float(seconds), 0.01)


def _packet(sequence: int) -> GuiFramePacket:
    return GuiFramePacket(
        frame_id=f"helper:{sequence}",
        session_id="helper",
        sequence=sequence,
        captured_at_ns=sequence,
        image=np.full((4, 4, 3), sequence, dtype=np.uint8),
        region=REGION,
        source_position=sequence - 1,
    )


def _preview_events(capsys):
    events = [json.loads(line[4:]) for line in capsys.readouterr().out.splitlines()
              if line.startswith("EVT ")]
    return [event for event in events if event["type"] in {"gui.screen", "gui.match"}]


@pytest.fixture
def manager_preview(monkeypatch, tmp_path):
    monkeypatch.setenv("AM_GUI_SESSION_ID", "preview-frames")
    monkeypatch.setenv("AM_GUI_RUN_ID", tmp_path.name)
    monkeypatch.setenv("AM_GUI_OUTPUT_DIR", str(tmp_path))
    return tmp_path


def test_preview_publishes_all_frame_matches_before_the_next_controller(
    manager_preview, monkeypatch, capsys,
):
    # Schedule the next controller at the first possible event lock release.
    class SwitchOnRelease:
        locked = False
        switched = False

        def __enter__(self):
            assert not self.locked
            self.locked = True

        def __exit__(self, *_):
            self.locked = False
            if not self.switched:
                self.switched = True
                core.emit_screen("other.png")

    lock = SwitchOnRelease()
    monkeypatch.setattr(core, "_GUI_EVENT_LOCK", lock)

    def save(*_):
        assert not lock.locked
        return "first.png"

    monkeypatch.setattr(core, "_save_debug_image", save)
    core._emit_screen_snapshot(
        _FrameBot([], {}), "first", frame=_packet(1),
        matches=(((10, 20, 18, 30), 0.9), ((30, 20, 38, 30), None)),
    )
    events = _preview_events(capsys)
    assert [event["type"] for event in events] == ["gui.screen", "gui.match", "gui.match", "gui.screen"]
    assert [event["seq"] for event in events] == [1, 2, 3, 4]
    assert events[0]["payload"]["path"] == "first.png"
    assert events[-1]["payload"]["path"] == "other.png"


@pytest.mark.parametrize("failure", ["directory", "envelope"])
def test_failed_frame_never_overlays_previous_preview(manager_preview, monkeypatch, capsys, failure):
    core.emit_screen("previous.png")
    if failure == "directory":
        occupied = manager_preview / "file"
        occupied.touch()
        monkeypatch.setenv("AM_GUI_OUTPUT_DIR", str(occupied))
    else:
        monkeypatch.setattr(core, "_save_debug_image", lambda *_: "a" * 32768)
    bot = _FrameBot([_packet(1)], {(1, "target"): 0.9})
    assert core.wait_for_any_image(bot, ["target"], region=REGION) == "target"
    events = _preview_events(capsys)
    assert [event["type"] for event in events] == ["gui.screen"]
    assert events[0]["payload"]["path"] == "previous.png"


def test_each_seen_groups_new_matches_on_their_original_frames(manager_preview, capsys):
    matches = {(1, "first"): 0.91, (1, "second"): 0.92, (2, "third"): 0.93}
    bot = _FrameBot([_packet(1), _packet(2)], matches)
    assert core.wait_until_each_seen(bot, ["first", "second", "third"], region=REGION)
    events = _preview_events(capsys)
    assert [event["type"] for event in events] == [
        "gui.screen", "gui.match", "gui.match", "gui.screen", "gui.match",
    ]
    assert [event["payload"]["frame_ref"]["sequence"] for event in events
            if event["type"] == "gui.screen"] == [1, 2]
    assert [event["payload"]["x"] for event in events if event["type"] == "gui.match"] == [10, 10, 20]
    assert bot.capture_calls == [REGION, REGION]


def test_each_seen_and_all_current_have_distinct_frame_semantics(monkeypatch):
    matches = {(1, "first"): 0.91, (2, "second"): 0.92}
    each_bot = _FrameBot([_packet(1), _packet(2)], matches)
    monkeypatch.setattr(core.time, "monotonic", lambda: each_bot.clock)

    assert core.wait_until_each_seen(
        each_bot,
        ["first", "second"],
        timeout=2,
        interval=1,
        region=REGION,
        threshold=0.87,
    )
    assert each_bot.capture_calls == [REGION, REGION]

    current_bot = _FrameBot([_packet(1), _packet(2)], matches)
    monkeypatch.setattr(core.time, "monotonic", lambda: current_bot.clock)
    assert not core.wait_for_all_current(
        current_bot,
        ["first", "second"],
        timeout=2,
        interval=1,
        region=REGION,
        threshold=0.87,
    )
    assert current_bot.capture_calls == [REGION, REGION]
    assert all(call[1:3] == (REGION, 0.87) for call in current_bot.lookup_calls)


@pytest.mark.parametrize(
    ("helper", "expected_button", "expected_clicks"),
    [
        (core.wait_and_click_image, "left", 1),
        (core.double_click_image, "left", 2),
        (core.right_click_image, "right", 1),
    ],
)
def test_image_click_helpers_use_one_measured_match(
    monkeypatch,
    manager_preview,
    capsys,
    helper,
    expected_button,
    expected_clicks,
):
    packet = _packet(1)
    bot = _FrameBot([packet], {(1, "target"): 0.934})
    monkeypatch.setattr(core.time, "monotonic", lambda: bot.clock)

    assert helper(
        bot,
        "target",
        timeout=1,
        interval=0.1,
        region=REGION,
        threshold=0.87,
    )

    assert bot.capture_calls == [REGION]
    assert bot.lookup_calls == [("target", REGION, 0.87, packet)]
    assert bot.click_calls == [
        (
            (10, 20, 18, 30),
            {
                "button": expected_button,
                "clicks": expected_clicks,
                "interval": (
                    core.DEFAULT_MULTI_CLICK_INTERVAL if expected_clicks > 1 else 0.0
                ),
            },
        )
    ]
    emitted_matches = [event["payload"] for event in _preview_events(capsys)
                       if event["type"] == "gui.match"]
    assert emitted_matches == [{"confidence": 0.934, "x": 10, "y": 20, "w": 8, "h": 10}]


class _SessionStub:
    session_id = "helper"

    def raise_if_cancelled(self):
        return None


class _TextRecognizer:
    def __init__(self, data):
        self.data = data

    def get_data(self, _image, *, lang):
        assert lang == "eng"
        self.image = _image
        return self.data

    def recognize_text(self, image, *, lang):
        self.get_data(image, lang=lang)
        return "", self.data


def _ocr_controller(data):
    controller = core.GuiBotController.__new__(core.GuiBotController)
    controller._closed = False
    controller._session = _SessionStub()
    controller._ocr_lang = "eng"
    controller._text_recognizer = _TextRecognizer(data)
    return controller


def _ocr_data(*, second_line: int):
    return {
        "text": ["Hello", "World"],
        "left": [1, 9],
        "top": [2, 2],
        "width": [7, 8],
        "height": [5, 5],
        "block_num": [1, 1],
        "par_num": [1, 1],
        "line_num": [1, second_line],
    }


def test_ocr_phrase_respects_line_case_and_exact_policy():
    packet = _packet(1)
    split_lines = _ocr_controller(_ocr_data(second_line=2))
    assert (
        split_lines.find_text(
            "hello world",
            region=REGION,
            case_sensitive=False,
            exact_match=True,
            frame=packet,
        )
        is None
    )

    same_line = _ocr_controller(_ocr_data(second_line=1))
    assert same_line.find_text(
        "hello world",
        region=REGION,
        case_sensitive=False,
        exact_match=True,
        frame=packet,
    ) == (11, 22, 27, 27)
    assert (
        same_line.find_text(
            "hello world",
            region=REGION,
            case_sensitive=True,
            exact_match=True,
            frame=packet,
        )
        is None
    )
    assert same_line.find_text(
        "ello",
        region=REGION,
        case_sensitive=False,
        exact_match=False,
        frame=packet,
    ) == (11, 22, 18, 27)
    assert (
        same_line.find_text(
            "ello",
            region=REGION,
            case_sensitive=False,
            exact_match=True,
            frame=packet,
        )
        is None
    )


class _CancellationBot:
    def __init__(self):
        self.packet = SimpleNamespace(sequence=1, region=REGION)
        self.image_present = False
        self.wait_calls = 0

    def _ensure_open(self):
        return None

    def get_template_metadata(self, _template_name):
        return None

    def is_ocr_available(self):
        return True

    def capture_frame(self, _region=None):
        return self.packet

    def find_image_match(self, *_args, **_kwargs):
        if self.image_present:
            return TemplateMatch(bbox=(1, 2, 3, 4), confidence=0.9, threshold=0.8)
        return None

    def find_image(self, *_args, **_kwargs):
        return (1, 2, 3, 4) if self.image_present else None

    def find_text(self, *_args, **_kwargs):
        return None

    def read_text_region(self, *_args, **_kwargs):
        return "unchanged"

    def wait(self, _seconds):
        self.wait_calls += 1
        raise GuiAutomationCancelled("cancelled by helper regression")


@pytest.mark.parametrize(
    "helper_name",
    [
        "controller_wait_for_image",
        "controller_wait_for_text",
        "wait_and_click_image",
        "wait_for_text_change",
        "wait_until_gone_image",
        "ensure_text_contains",
        "wait_and_click_text",
        "wait_for_any_image",
        "wait_until_each_seen",
        "wait_for_all_current",
    ],
)
def test_every_helper_polling_loop_propagates_cancellation(helper_name):
    bot = _CancellationBot()
    if helper_name == "wait_until_gone_image":
        bot.image_present = True

    calls = {
        "controller_wait_for_image": lambda: core.GuiBotController.wait_for_image(
            bot, "target", timeout=10, interval=1
        ),
        "controller_wait_for_text": lambda: core.GuiBotController.wait_for_text(
            bot, "target", timeout=10, interval=1
        ),
        "wait_and_click_image": lambda: core.wait_and_click_image(
            bot, "target", timeout=10, interval=1
        ),
        "wait_for_text_change": lambda: core.wait_for_text_change(
            bot, REGION, "unchanged", timeout=10, interval=1
        ),
        "wait_until_gone_image": lambda: core.wait_until_gone_image(
            bot, "target", timeout=10, interval=1
        ),
        "ensure_text_contains": lambda: core.ensure_text_contains(
            bot, REGION, "expected", timeout=10, interval=1
        ),
        "wait_and_click_text": lambda: core.wait_and_click_text(
            bot, "target", timeout=10, interval=1
        ),
        "wait_for_any_image": lambda: core.wait_for_any_image(
            bot, ["target"], timeout=10, interval=1
        ),
        "wait_until_each_seen": lambda: core.wait_until_each_seen(
            bot, ["target"], timeout=10, interval=1
        ),
        "wait_for_all_current": lambda: core.wait_for_all_current(
            bot, ["target"], timeout=10, interval=1
        ),
    }

    with pytest.raises(GuiAutomationCancelled):
        calls[helper_name]()
    assert bot.wait_calls == 1


@pytest.mark.parametrize("frames", [[], [None, None], [_packet(1), None]])
def test_wait_until_gone_does_not_treat_missing_frames_as_absence(monkeypatch, frames):
    bot = _FrameBot(frames, {(1, "target"): 0.9})
    monkeypatch.setattr(core.time, "monotonic", lambda: bot.clock)

    assert not core.wait_until_gone_image(bot, "target", timeout=2, interval=1)
    assert len(bot.capture_calls) == 2


def test_wait_until_gone_confirms_absence_in_a_captured_frame(monkeypatch):
    packet = _packet(2)
    bot = _FrameBot([None, _packet(1), packet], {(1, "target"): 0.9})
    monkeypatch.setattr(core.time, "monotonic", lambda: bot.clock)

    assert core.wait_until_gone_image(bot, "target", timeout=3, interval=1)
    assert bot.lookup_calls[-1] == ("target", None, None, packet)


@pytest.mark.parametrize("api", ["find_text", "read_text_region"])
@pytest.mark.parametrize("rgba", [False, True])
def test_ocr_converts_capture_colors_without_mutating_the_packet(api, rgba):
    rgb = [230, 80, 10] + ([128] if rgba else [])
    expected = [10, 80, 230] + ([128] if rgba else [])
    image = np.array([[rgb]], dtype=np.uint8)
    image.setflags(write=False)
    packet = replace(_packet(1), image=image)
    controller = _ocr_controller(_ocr_data(second_line=1))

    if api == "find_text":
        controller.find_text("Hello", frame=packet)
    else:
        controller.read_text_region(frame=packet)
    assert controller._text_recognizer.image.tolist() == [[expected]]
    assert image.tolist() == [[rgb]]


@pytest.mark.parametrize("api", ["find_text", "read_text_region"])
def test_ocr_errors_are_not_reported_as_absent_text(api):
    controller = _ocr_controller({"error": "Tesseract process timeout"})
    with pytest.raises(core.OCRError, match="Tesseract process timeout"):
        if api == "find_text":
            controller.find_text("Hello", frame=_packet(1))
        else:
            controller.read_text_region(frame=_packet(1))


def test_lookup_rejects_a_packet_from_another_session():
    controller = _ocr_controller(_ocr_data(second_line=1))
    packet = replace(_packet(1), session_id="old-session")

    with pytest.raises(ValueError, match="another session"):
        controller.find_text("Hello", frame=packet)


def test_action_log_replacement_closes_old_file_and_preserves_it_on_open_failure(tmp_path):
    from automation_runtime.manager_gui.gui_automation import utils

    utils.disable_action_logging()
    try:
        utils.enable_action_logging(tmp_path / "first.log")
        first = utils._action_logger.handlers[0]
        utils.enable_action_logging(tmp_path / "second.log")
        assert first.stream is None
        second = utils._action_logger.handlers[0]
        with pytest.raises(OSError):
            utils.enable_action_logging(tmp_path)
        assert utils._action_logger.handlers == [second]
        utils.log_action("still recording")
        second.flush()
        assert "still recording" in (tmp_path / "second.log").read_text(encoding="utf-8")
    finally:
        utils.disable_action_logging()
