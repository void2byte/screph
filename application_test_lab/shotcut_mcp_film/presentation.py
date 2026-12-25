"""Finite film boundaries; no domain commands are accepted from phase files."""
import json
from pathlib import Path

from application_test_lab.guided_tour.io_utils import write_json


def prepare_narration(identity, values, *, cancelled):
    from . import SCENARIO_ID, story
    from application_test_lab.narration import narration_asset
    if identity != SCENARIO_ID or values.get("narration_locale") != "ru-RU":
        raise ValueError("Unexpected Shotcut narration request")
    root = Path(values["narration_asset_root"]).resolve(strict=True)
    for scene in story()[0]["scenes"]:
        if cancelled():
            return
        narration_asset(scene["speech"], root, locale="ru-RU")


def signal_received(path, expected):
    if not path.is_file():
        return False
    if path.is_symlink() or path.stat().st_size > 1024:
        raise ValueError("Invalid Shotcut MCP phase signal")
    if json.loads(path.read_text(encoding="utf-8")) != expected:
        raise ValueError("Unexpected Shotcut MCP phase payload: " + path.name)
    return True


def prepare(ex, document):
    from application_test_lab.guided_tour.clock import ActiveClock
    from application_test_lab.guided_tour.recording import TourRecording
    from application_test_lab.narration import DemoNarration, narration_asset, normalized_text

    ex.host, ex.clock = ex.selector, ActiveClock()
    ex.recording = None
    # A functional run never constructs audio, recording or a presentation cursor.
    if not ex.parameters["record_video"]:
        ex.parameters["narration_enabled"] = False
        return
    if ex.parameters["narration_locale"] != "ru-RU":
        raise ValueError("The Shotcut MCP film currently has Russian narration only")
    if ex.parameters["show_hints"]:
        raise ValueError("The Shotcut MCP film uses speech without text hints")
    from PySide6.QtCore import QObject
    from application_test_lab.intro_film.presentation_scope import FilmPresentationScope
    manager = ex.selector.ui_manager
    original_magnifier = manager.is_magnifier_visible()
    ex.audit.watch("film_magnifier", manager.is_magnifier_visible)
    ex.defer(manager.toggle_magnifier, original_magnifier, persist=False)

    def hide_magnifier(*_):
        manager.toggle_magnifier(False, persist=False)

    connection = ex.canvas.source_image_changed.connect(hide_magnifier)
    ex.defer(QObject.disconnect, connection)
    hide_magnifier()
    ex.film_presentation_scope = FilmPresentationScope(ex)
    if ex.parameters["narration_enabled"]:
        root = Path(ex.parameters["narration_asset_root"]).resolve(strict=True)
        if not ex.parameters["narration_asset_root"] or not root.is_dir():
            raise ValueError("Supply the prepared Shotcut MCP narration directory")
        texts = frozenset(normalized_text(scene["speech"]) for scene in document["scenes"])

        def resolve(text, locale):
            if locale != "ru-RU" or text not in texts:
                raise ValueError("Narration is outside the exact Shotcut MCP story")
            return text

        # Fail before recording, rather than halfway through the film.
        for text in texts:
            narration_asset(text, root, locale="ru-RU")
        ex.demo_narration = DemoNarration(ex, asset_directory=root, text_resolver=resolve)
        ex.defer(close_narration, ex.demo_narration)
    ex.recording = TourRecording(ex, video=True, viewport=(1920, 1080), fps=12)
    ex.defer(close_recording, ex.recording)


def close_narration(voice):
    from shiboken6 import isValid
    if isValid(voice) and isValid(voice.audio.player):
        voice.stop()


def close_recording(recording):
    from shiboken6 import isValid
    if recording.closed:
        return
    if isValid(recording) and isValid(recording.timer):
        recording.close()
    else:
        # Process shutdown may already have destroyed Qt children. Drain the
        # owned writer without invoking the deleted QTimer wrapper.
        recording.closed = True
        if recording.writer is not None:
            recording.writer.close()


def phases(ex, document):
    from application_test_lab.narration import finish_speaking, start_speaking
    directory = ex.output / "phase"
    directory.mkdir(exist_ok=True)
    evidence = ex.final_evidence.setdefault("phases", [])
    for scene in document["scenes"]:
        stage = scene["id"]
        expected = {"stage": stage}
        yield ex.wait(lambda: signal_received(directory / (stage + ".begin.json"), expected),
                      "Начало главы MCP: " + stage, 600)
        if ex.recording is not None:
            ex.recording.start_step(scene, scene["speech"], record=True)
            start_speaking(ex, scene["speech"])
        write_json(directory / (stage + ".ready.json"), expected)
        yield ex.wait(lambda: signal_received(directory / (stage + ".done.json"), expected),
                      "Внешние действия MCP завершены: " + stage, 600)
        if ex.recording is not None:
            yield from finish_speaking(ex)
        if stage in {"create_region", "save_project"}:
            ex.selector.fit_image_action.trigger()
            yield ex.settle()
        screenshot = ex.screenshot("phase-" + stage)
        if ex.recording is not None:
            ex.recording.check()
            ex.recording.end_step()
        evidence.append({"stage": stage, "screenshot": screenshot,
                         "narration": bool(ex.parameters["narration_enabled"])})
        write_json(directory / (stage + ".complete.json"), expected)
