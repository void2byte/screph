"""A snip becomes a timeline frame, or widens the frame the user selected."""

import json
import os
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PySide6.QtCore import QTimer
from PySide6.QtGui import QColor, QGuiApplication, QImage, QPixmap

from screen_selector.capture.application.screen_snip import (
    SNIP_REGION, SnipWindow, bounding_rect, desktop_screens,
)
from screph_capture.contracts import PhysicalRect
from screen_selector.selector import app as selector_app
from screen_selector.selector.application import screen_snip_controller as controller_module
from screen_selector.selector.application.canvas.source_identity import source_properties
from screen_selector.selector.application.frame_layout import BACKGROUND, GAP
from screen_selector.selector.application.snip_placement import (
    BOTTOM, EXTEND_FRAME, NEW_FRAME, RIGHT, SNIP_FOLDER, SnipDestination, SnipPlacementError,
)
from screen_selector.selector.domain.models import ScreenElement
from tests.test_image_edit_agent import _window


def _snip(width, height, color):
    image = QImage(width, height, QImage.Format.Format_RGB32)
    image.fill(QColor(color))
    return image


@pytest.fixture
def window(qtbot, monkeypatch, tmp_path):
    item = _window(qtbot, monkeypatch, tmp_path)
    yield item
    item._closing_for_update = True
    item.close()


def _manager(window):
    return window.screen_capture_widget.controller.model.frame_manager


def _clips(window):
    return _manager(window).get_timeline_media_clips()


def _shown(window, qtbot, frame_ref):
    canvas = window.canvas_controller
    qtbot.waitUntil(lambda: canvas.image_source is not None
                    and str(canvas.image_source.frame_ref or "") == frame_ref
                    and bool(canvas.image_source.context.source_image_sha256), timeout=10000)
    return canvas.image_source


def test_snips_build_an_image_file_timeline_at_the_chosen_boundaries(window, qtbot, tmp_path):
    placement = window.screen_snip_controller.placement
    placed = []
    placement.placed.connect(placed.append)
    assert placement.describe() == "Снимок станет первым кадром таймлайна."
    context = {"capture_provenance": "selector_snip", "capture_scope_mode": "snip_region"}

    first = placement.place(_snip(120, 80, "#aa0000"), context)
    assert first["placement"] == NEW_FRAME and first["frame_index"] == 0 and first["timeline"] == "image_files"
    assert first["size"] == [120, 80] and first["markup"] == "none" and placed[-1]["frame_ref"] == first["frame_ref"]
    file = Path(first["file"])
    assert file.is_file() and file.parent == (tmp_path / "autosave" / SNIP_FOLDER).resolve()
    sidecar = json.loads(file.with_suffix(".json").read_text(encoding="utf-8"))
    assert sidecar == {"schema": "screph.screen-snip.v1", "capture_context": context}
    assert _manager(window).has_external_source() and _manager(window).get_frame_count() == 1
    source = _shown(window, qtbot, first["frame_ref"])
    assert (source.width, source.height) == (120, 80)  # native pixels, no rescale

    # Without an explicit destination the next snip follows the previous one.
    second = placement.place(_snip(100, 60, "#00aa00"))
    assert second["frame_index"] == 1 and second["destination"] == {"kind": NEW_FRAME, "frame_gap": 1}
    assert placement.describe(SnipDestination(NEW_FRAME, 1)) == "Снимок станет новым кадром между кадрами 1 и 2."
    between = placement.place(_snip(90, 50, "#0000aa"), destination=SnipDestination(NEW_FRAME, 1))
    assert between["frame_index"] == 1
    assert placement.describe(SnipDestination(NEW_FRAME, 0)) == "Снимок станет новым кадром перед кадром 1."
    before = placement.place(_snip(80, 40, "#aaaa00"), destination=SnipDestination(NEW_FRAME, 0))
    assert before["frame_index"] == 0
    assert placement.describe(SnipDestination(NEW_FRAME, -1)) == "Снимок станет новым кадром в конце таймлайна."
    last = placement.place(_snip(70, 30, "#00aaaa"), destination=SnipDestination(NEW_FRAME, -1))
    assert last["frame_index"] == 4 and last["destination"] == {"kind": NEW_FRAME, "frame_gap": 4}
    assert [clip["clip_id"] for clip in _clips(window)] == [
        before["clip_id"], first["clip_id"], between["clip_id"], second["clip_id"], last["clip_id"]]
    assert len({first["frame_ref"], second["frame_ref"], between["frame_ref"], before["frame_ref"],
                last["frame_ref"]}) == 5
    assert placement.present(last) == "Снимок 70×30 добавлен кадром 5."
    _shown(window, qtbot, last["frame_ref"])

    # One snip is one step of the project history.
    assert window.project_undo_service.undo().ok
    assert _manager(window).get_frame_count() == 4
    assert [clip["clip_id"] for clip in _clips(window)][-1] == second["clip_id"]

    with pytest.raises(SnipPlacementError) as empty:
        placement.place(QImage())
    assert empty.value.code == "snip.image_empty"


def _framed(window, qtbot):
    """One image-file frame with two elements drawn on it."""
    placement, canvas = window.screen_snip_controller.placement, window.canvas_controller
    base = placement.place(_snip(200, 100, "#aa0000"))
    _shown(window, qtbot, base["frame_ref"])
    ids = {}
    for name, bounds in {"left": (10, 10, 60, 40), "right": (150, 60, 200, 100)}.items():
        element = ScreenElement(*bounds, name=name, properties={
            **source_properties(canvas), "geometry_source_revision": canvas.geometry_source_revision_token()})
        canvas.create_element(element)
        ids[name] = element.id
    assert all(canvas.elements_cache[key].properties["geometry_source_frame_ref"] == base["frame_ref"]
               for key in ids.values())
    return placement, canvas, base, ids


def test_snip_widens_the_selected_frame_and_its_markup_follows(window, qtbot):
    placement, canvas, base, ids = _framed(window, qtbot)
    settled = []
    placement.placed.connect(settled.append)
    assert placement.describe(SnipDestination(EXTEND_FRAME, frame_index=0)) == (
        "Снимок будет добавлен к кадру 1 в свободное место.")
    destination = SnipDestination(EXTEND_FRAME, frame_index=0, side=RIGHT)
    assert placement.describe(destination) == "Снимок расширит кадр 1 справа."
    history = window.project_undo_service.stack.count()

    receipt = placement.place(_snip(60, 150, "#0000aa"), {"capture_scope_mode": "snip_window"}, destination)
    assert receipt["placement"] == EXTEND_FRAME and receipt["frame_index"] == 0
    assert receipt["previous_frame_ref"] == base["frame_ref"] != receipt["frame_ref"]
    assert receipt["clip_id"] == base["clip_id"]  # the frame keeps its place and its clip
    assert receipt["attached_at"] == {"x": 200 + GAP, "y": 0} and receipt["frame_size"] == [272, 150]
    assert receipt["piece"]["id"] == "p1" and receipt["piece"]["rect"] == {"x": 212, "y": 0, "w": 60, "h": 150}
    assert receipt["markup_objects"] == 2 and receipt["markup"] in {"pending", "transferred"}
    assert _manager(window).get_frame_count() == 1
    if placement._pending is not None:  # the wider image is not on Canvas yet
        with pytest.raises(SnipPlacementError) as busy:
            placement.place(_snip(5, 5, "#000000"))
        assert busy.value.code == "snip.busy"

    qtbot.waitUntil(lambda: bool(settled) and settled[-1]["markup"] != "pending", timeout=10000)
    final = settled[-1]
    assert final["markup"] == "transferred" and final["markup_moved"] == 2 and final["markup_left"] == 0
    assert placement.last_receipt["markup"] == "transferred"
    source = canvas.image_source
    assert (source.width, source.height) == (272, 150) and source.frame_ref == receipt["frame_ref"]
    wide = QImage(receipt["file"])
    assert wide.pixelColor(0, 0).name() == "#aa0000" and wide.pixelColor(212, 0).name() == "#0000aa"
    assert wide.pixelColor(100, 120) == BACKGROUND == wide.pixelColor(205, 0)  # around the pieces, opaque
    sidecar = json.loads(Path(receipt["file"]).with_suffix(".json").read_text(encoding="utf-8"))
    assert sidecar["capture_context"]["extends_frame_ref"] == base["frame_ref"]
    assert sidecar["capture_context"]["placed_at"] == {"x": 212, "y": 0}
    # The frame records what it is made of, and the attached image keeps a file of its own.
    recorded = sidecar["frame_layout"]
    assert recorded["size"] == [272, 150] and recorded["base"] == {"x": 0, "y": 0, "w": 200, "h": 100}
    assert recorded["base_source"] == base["file"] and len(recorded["pieces"]) == 1
    own = QImage(str(Path(receipt["file"]).parent / recorded["pieces"][0]["source"]))
    assert (own.width(), own.height()) == (60, 150) and own.pixelColor(0, 0).name() == "#0000aa"
    # The markup did not move: it is the same objects on the wider image.
    for name, bounds in {"left": (10, 10, 60, 40), "right": (150, 60, 200, 100)}.items():
        element = canvas.elements_cache[ids[name]]
        assert (element.x1, element.y1, element.x2, element.y2) == bounds
        assert element.properties["geometry_source_frame_ref"] == receipt["frame_ref"]
        assert element.properties["geometry_source_sha256"] == source.context.source_image_sha256
        assert element.properties["frame_markup_transfer"]["operation"] == "extend_frame"
    assert placement.present(final) == "Снимок 60×150 добавлен к кадру 1 справа."
    # The frame grew in one step and its markup followed in another.
    assert window.project_undo_service.stack.count() == history + 2

    assert window.project_undo_service.undo().ok
    assert canvas.elements_cache[ids["left"]].properties["geometry_source_frame_ref"] == base["frame_ref"]
    assert window.project_undo_service.undo().ok
    assert _clips(window)[0]["source_path"] == base["file"]
    _shown(window, qtbot, base["frame_ref"])
    assert (canvas.image_source.width, canvas.image_source.height) == (200, 100)


def test_frame_with_locked_markup_is_not_widened(window, qtbot, tmp_path):
    placement, canvas, base, ids = _framed(window, qtbot)
    canvas.set_objects_locked("element", [ids["right"]], True)
    with pytest.raises(SnipPlacementError) as locked:
        placement.place(_snip(60, 150, "#0000aa"), destination=SnipDestination(EXTEND_FRAME, frame_index=0))
    assert locked.value.code == "snip.frame_markup_locked" and "right" in str(locked.value)
    assert _clips(window)[0]["source_path"] == base["file"] and placement._pending is None
    assert not list((tmp_path / "autosave" / SNIP_FOLDER).glob("*-wide.*"))
    assert not list((tmp_path / "autosave" / SNIP_FOLDER).glob("piece-*"))
    # The snip can still become a frame of its own.
    canvas.set_objects_locked("element", [ids["right"]], False)
    assert placement.place(_snip(60, 150, "#0000aa"),
                           destination=SnipDestination(NEW_FRAME, 1))["frame_index"] == 1


def test_recorded_series_takes_a_snip_only_as_a_new_last_frame(window, qtbot):
    placement, capture = window.screen_snip_controller.placement, window.screen_capture_widget
    assert capture.add_captured_frame(QPixmap.fromImage(_snip(64, 48, "#808080")))
    assert not _manager(window).has_external_source()
    assert placement.describe(SnipDestination(EXTEND_FRAME, frame_index=0)) == (
        "Снимок станет новым кадром в конце таймлайна.")
    receipt = placement.place(_snip(40, 30, "#aa0000"), destination=SnipDestination(EXTEND_FRAME, frame_index=0))
    assert receipt["timeline"] == "recorded" and receipt["placement"] == NEW_FRAME and receipt["frame_index"] == 1
    assert receipt["requested"] == {"kind": EXTEND_FRAME, "frame_index": 0, "side": "pack"}
    assert "Записанная серия не поддерживает расширение кадра" in receipt["note"]
    assert receipt["file"] == "" and _manager(window).get_frame_count() == 2
    middle = placement.place(_snip(40, 30, "#00aa00"), destination=SnipDestination(NEW_FRAME, 1))
    assert middle["frame_index"] == 2 and "вставку в середину" in middle["note"]
    end = placement.place(_snip(40, 30, "#0000aa"), destination=SnipDestination(NEW_FRAME, -1))
    assert end["frame_index"] == 3 and end["note"] == ""


@pytest.fixture
def frozen_screen(window, monkeypatch):
    """The controller sees one screen and gets its still without a real capture."""
    screens = desktop_screens(qt_screens=[QGuiApplication.primaryScreen()], monitors=())
    rect = bounding_rect(screen.physical for screen in screens)
    game = SnipWindow(7, "Game", 99, PhysicalRect(rect.left + 100, rect.top + 80, 300, 200))
    monkeypatch.setattr(controller_module, "desktop_screens", lambda: screens)
    monkeypatch.setattr(controller_module, "desktop_windows", lambda: (game,))
    service = window.screenshot_service
    state = SimpleNamespace(requests=[], released=0, answer="still", rect=rect, window=game)

    def request(still_rect, on_finished):
        state.requests.append(still_rect)
        if state.answer == "busy":
            return False
        image = QImage(still_rect.width, still_rect.height, QImage.Format.Format_RGB32)
        image.fill(QColor("#336699"))
        if state.answer == "still":
            QTimer.singleShot(0, lambda: on_finished(QPixmap.fromImage(image), {"captured_at_ns": 77}))
        elif state.answer == "error":
            QTimer.singleShot(0, lambda: on_finished(None, "backend failed"))
        return True

    monkeypatch.setattr(service, "request_desktop_still", request)
    monkeypatch.setattr(service, "release_desktop_still", lambda: setattr(state, "released", state.released + 1))
    return state


def test_pick_on_the_frozen_desktop_becomes_a_frame(window, qtbot, frozen_screen):
    controller = window.screen_snip_controller
    finished, presented = [], []
    controller.finished.connect(finished.append)

    assert controller.start(present=presented.append)
    assert controller.active and not controller.start()  # one snip at a time
    assert controller.last_error == "Снимок экрана уже выполняется."
    controller.focus()  # nothing to bring forward before the still arrives
    qtbot.waitUntil(lambda: controller.overlay is not None)
    overlay = controller.overlay
    controller.focus()
    assert overlay.surfaces and overlay.bar is not None
    assert frozen_screen.requests == [frozen_screen.rect] and overlay.mode == SNIP_REGION
    assert overlay.bar.menu.destination_label.text() == "Снимок станет первым кадром таймлайна."
    overlay.cancel()
    assert finished == [None] and presented == [False] and frozen_screen.released == 1
    assert not controller.active and controller.overlay is None and _manager(window).get_frame_count() == 0

    assert controller.start(present=presented.append)
    qtbot.waitUntil(lambda: controller.overlay is not None)
    frozen = controller.overlay.frozen
    controller.overlay.set_mode("window")
    controller.overlay.finish(frozen.select_window(frozen_screen.window))
    qtbot.waitUntil(lambda: len(finished) == 2, timeout=10000)
    receipt = finished[-1]
    assert presented == [False, True] and frozen_screen.released == 2
    assert receipt["size"] == [300, 200] and receipt["frame_index"] == 0 and receipt["placement"] == NEW_FRAME
    assert controller.mode == "window"  # the next snip starts in the mode the user left
    sidecar = json.loads(Path(receipt["file"]).with_suffix(".json").read_text(encoding="utf-8"))
    context = sidecar["capture_context"]
    assert context["capture_scope_mode"] == "snip_window" and context["captured_at_ns"] == 77
    assert context["capture_target"]["window"]["title"] == "Game"
    assert window.statusBar().currentMessage().startswith("Снимок 300×200 добавлен кадром 1.")


def test_pick_goes_into_a_running_recording_and_leaves_the_project_alone(window, qtbot, frozen_screen, monkeypatch):
    from screen_selector.capture.application.recording_snip import RunningRecording

    controller = window.screen_snip_controller
    finished, presented, taken = [], [], []
    controller.finished.connect(finished.append)

    def snapshot(picture, **details):
        taken.append((picture, details))
        if len(taken) == 2:
            raise RuntimeError("the recording has ended")
        return {"folder": "C:/recordings/one"}

    monkeypatch.setattr(controller_module, "find_recording",
                        lambda _window: RunningRecording("Program", "HP", snapshot))

    def pick(change_place=False):
        count = len(finished)
        assert controller.start(present=presented.append)
        qtbot.waitUntil(lambda: controller.overlay is not None)
        assert controller.overlay.recording_text == "Program · HP"
        if change_place:
            controller.overlay.change_place()
        controller.overlay.finish(controller.overlay.frozen.select_window(frozen_screen.window))
        qtbot.waitUntil(lambda: len(finished) == count + 1, timeout=10000)
        return finished[-1]

    assert pick() == {"recording": "C:/recordings/one"} and not controller.active
    picture, details = taken[0]
    assert (picture.width, picture.height, picture.pixel_format) == (300, 200, "bgr8")
    assert picture.pixels[:3] == bytes((0x99, 0x66, 0x33)) and details["age_ms"] > 0
    assert details["requested_by"] == "screen_snip" and details["capture_target"]["window"]["title"] == "Game"
    assert presented == [False] and _manager(window).get_frame_count() == 0
    assert window.statusBar().currentMessage() == "Снимок добавлен в запись действий: Program · HP"

    assert pick() is None and "the recording has ended" in controller.last_error
    assert pick(change_place=True)["frame_index"] == 0 and len(taken) == 2
    assert presented == [False, False, True] and _manager(window).get_frame_count() == 1


def test_pick_joins_the_recording_into_this_timeline(window, qtbot, frozen_screen, monkeypatch):
    actions = window.screen_capture_widget.controller.action_sequence_controller
    held, added = [], []
    monkeypatch.setattr(actions, "hold_input", held.append)
    monkeypatch.setattr(actions, "add_snapshot", lambda pixmap, **details: added.append((pixmap, details))
                        or {"frame_index": 4})
    controller, finished = window.screen_snip_controller, []
    controller.finished.connect(finished.append)
    actions._recording_state = "recording"
    try:
        assert controller.start(present=lambda _placed: None)
        qtbot.waitUntil(lambda: controller.overlay is not None)
        assert held == [True] and not controller.overlay.place_can_change
        controller.overlay.finish(controller.overlay.frozen.select_window(frozen_screen.window))
        qtbot.waitUntil(lambda: bool(finished), timeout=10000)
    finally:
        actions._recording_state = "stopped"
    assert finished == [{"frame_index": 4}] and held == [True, False]
    pixmap, details = added[0]
    assert (pixmap.width(), pixmap.height()) == (300, 200) and details["requested_by"] == "screen_snip"
    assert details["metadata"]["capture_scope_mode"] == "snip_window"


def test_agent_target_is_taken_without_an_overlay_and_failures_end_the_snip(window, qtbot, frozen_screen):
    controller = window.screen_snip_controller
    finished = []
    controller.finished.connect(finished.append)
    rect = frozen_screen.rect
    target = PhysicalRect(rect.left + 10, rect.top + 20, 50, 40)

    assert controller.capture_target(lambda frozen: frozen.select_rect(target),
                                     destination=SnipDestination(NEW_FRAME, -1))
    qtbot.waitUntil(lambda: len(finished) == 1, timeout=10000)
    assert controller.overlay is None and finished[0]["size"] == [50, 40] and finished[0]["frame_index"] == 0
    assert frozen_screen.released == 1

    def refuse(_frozen):
        raise SnipPlacementError("snip.target_missing", "Окно не найдено.")

    assert controller.capture_target(refuse)
    qtbot.waitUntil(lambda: len(finished) == 2)
    assert finished[1] is None and controller.last_error == "Окно не найдено." and frozen_screen.released == 2

    frozen_screen.answer = "error"
    assert controller.capture_target(lambda frozen: frozen.select_rect(target))
    qtbot.waitUntil(lambda: len(finished) == 3)
    assert finished[2] is None and controller.last_error == "backend failed" and not controller.active

    frozen_screen.answer = "busy"
    assert not controller.capture_target(lambda frozen: frozen.select_rect(target))
    assert not controller.active and controller.last_error
    assert _manager(window).get_frame_count() == 1


def test_snip_waits_for_the_project_to_open(window, qtbot, frozen_screen):
    controller = window.screen_snip_controller
    finished = []
    controller.finished.connect(finished.append)
    rect = frozen_screen.rect
    window.frame_service._startup_pending = True
    assert controller.capture_target(lambda frozen: frozen.select_rect(PhysicalRect(rect.left, rect.top, 30, 20)))
    qtbot.wait(200)
    assert finished == [] and controller.active and _manager(window).get_frame_count() == 0
    window.frame_service._startup_pending = False
    qtbot.waitUntil(lambda: len(finished) == 1, timeout=10000)
    assert finished[0]["size"] == [30, 20] and not controller.active


def test_launcher_starts_the_snip_and_adds_it_at_the_end_for_a_new_window():
    controller = Mock()
    controller.start.return_value = True
    controller.active = False
    present = Mock()
    assert selector_app._start_screen_snip(SimpleNamespace(screen_snip_controller=controller), present)
    controller.start.assert_called_once_with(present=present)
    controller.start.reset_mock()
    assert selector_app._start_screen_snip(SimpleNamespace(screen_snip_controller=controller), present, at_end=True)
    controller.start.assert_called_once_with(present=present, destination=SnipDestination(NEW_FRAME, -1))
    assert not selector_app._start_screen_snip(SimpleNamespace(), present)
    # The hotkey pressed again during a pick returns to the pick; nothing else starts.
    controller.start.reset_mock()
    controller.active = True
    assert selector_app._start_screen_snip(SimpleNamespace(screen_snip_controller=controller), present)
    controller.start.assert_not_called()
    controller.focus.assert_called_once_with()
    present.assert_not_called()


def test_window_describes_itself_as_a_snip_destination(window, qtbot):
    from screen_selector.tray.snip_router import SelectorUseTracker, selector_window_state

    tracker = SelectorUseTracker()
    tracker.set_window(window)
    window.show()
    state = selector_window_state(window, tracker, pid=4242)
    assert (state.pid, state.selector_open, state.project, state.frame_count) == (4242, True, "", 0)
    assert not state.timeline_ready and not state.snip_active and state.current_frame is None

    placement = window.screen_snip_controller.placement
    placement.place(_snip(120, 80, "#aa0000"))
    placement.place(_snip(100, 60, "#00aa00"))
    canvas = window.canvas_controller
    canvas.current_project_file_path = str(Path(placement._snip_directory()).parents[1] / "hub" / "game" / "bot.json")
    canvas.current_project_name = "bot"
    state = selector_window_state(window, tracker, pid=4242)
    assert (state.project, state.project_location) == ("bot", str(Path("hub") / "game"))
    assert state.frame_count == 2 and state.current_frame == 1 and state.timeline_ready
    # A hidden window is not open, unless it is hidden by its own pick.
    window.hide()
    assert not selector_window_state(window, tracker, pid=4242).selector_open
    window.screen_snip_controller._awaiting_markup = True
    picking = selector_window_state(window, tracker, pid=4242)
    assert picking.selector_open and picking.snip_active
    window.screen_snip_controller._awaiting_markup = False


def test_attached_image_goes_below_a_frame_and_a_cut_of_another_frame_to_its_right(window, qtbot, tmp_path):
    """A ready image (a file, a cut of another frame) grows a frame without a new frame."""
    placement, canvas, base, ids = _framed(window, qtbot)
    other = placement.place(_snip(80, 50, "#00aa00"), destination=SnipDestination(NEW_FRAME, 1))
    settled = []
    placement.placed.connect(settled.append)
    file = tmp_path / "addition.png"
    assert _snip(50, 30, "#0000aa").save(str(file))
    image, context = placement.load_image_file(str(file))
    assert context == {"capture_provenance": "attached_image", "source_file": str(file.resolve())}
    below = SnipDestination(EXTEND_FRAME, frame_index=0, side=BOTTOM)
    assert placement.describe(below) == "Снимок расширит кадр 1 снизу."
    check = placement.check(below, (image.width(), image.height()), exact=True)
    assert check["attached_at"] == {"x": 0, "y": 112} and check["frame_size"] == [200, 142]
    assert check["piece_id"] == "p1" and check["frame_size_before"] == [200, 100]
    assert check["destination"] == {"kind": EXTEND_FRAME, "frame_index": 0, "side": BOTTOM}

    receipt = placement.place(image, context, below, exact=True)
    assert receipt["attached_at"] == {"x": 0, "y": 112} and receipt["frame_size"] == [200, 142]
    assert receipt["origin"] == "attached_image" and receipt["clip_id"] == base["clip_id"]
    qtbot.waitUntil(lambda: bool(settled) and settled[-1]["markup"] != "pending", timeout=10000)
    assert settled[-1]["markup"] == "transferred" and settled[-1]["markup_moved"] == 2
    assert placement.present(settled[-1]) == "Изображение 50×30 добавлено к кадру 1 снизу."
    assert _manager(window).get_frame_count() == 2  # the image took no frame of its own
    grown = QImage(receipt["file"])
    assert grown.pixelColor(0, 0).name() == "#aa0000" and grown.pixelColor(0, 112).name() == "#0000aa"
    assert grown.pixelColor(60, 120) == BACKGROUND == grown.pixelColor(0, 105)
    sidecar = json.loads(Path(receipt["file"]).with_suffix(".json").read_text(encoding="utf-8"))
    assert sidecar["capture_context"]["source_file"] == str(file.resolve())
    assert sidecar["capture_context"]["placed_at"] == {"x": 0, "y": 112}
    assert sidecar["frame_layout"]["pieces"][0]["origin"] == context
    left = canvas.elements_cache[ids["left"]]
    assert (left.x1, left.y1, left.x2, left.y2) == (10, 10, 60, 40)

    cut, cut_context = placement.frame_cut(1, (10, 5, 30, 20))
    assert (cut.width(), cut.height()) == (30, 20) and cut.pixelColor(0, 0).name() == "#00aa00"
    assert cut_context["source_frame_ref"] == other["frame_ref"]
    assert cut_context["source_rect"] == {"x": 10, "y": 5, "w": 30, "h": 20}
    for rect in ((70, 0, 20, 20), (0, 0, 0, 5)):
        with pytest.raises(SnipPlacementError) as refused:
            placement.frame_cut(1, rect)
        assert refused.value.code == "snip.cut_outside_frame"
    with pytest.raises(SnipPlacementError) as missing:
        placement.load_image_file(str(tmp_path / "none.png"))
    assert missing.value.code == "snip.image_unreadable"
    with pytest.raises(SnipPlacementError) as huge:
        placement.check(SnipDestination(EXTEND_FRAME, frame_index=0), (40000, 10), exact=True)
    assert huge.value.code == "snip.frame_too_large"

    shown = len(settled)
    right = placement.place(cut, cut_context, SnipDestination(EXTEND_FRAME, frame_index=0, side=RIGHT), exact=True)
    assert right["attached_at"] == {"x": 212, "y": 0} and right["frame_size"] == [242, 142]
    assert right["piece"]["origin"]["source_rect"] == {"x": 10, "y": 5, "w": 30, "h": 20}
    qtbot.waitUntil(lambda: len(settled) > shown and settled[-1]["markup"] != "pending", timeout=10000)
    assert settled[-1]["markup"] == "transferred"
    assert placement.present(settled[-1]) == "Изображение 30×20 добавлено к кадру 1 справа."


def _attach(placement, qtbot, image, context=None, destination=None):
    """Attach an image to frame 1 and wait until the frame's markup followed it."""
    settled = []

    def keep(receipt):
        settled.append(receipt)

    placement.placed.connect(keep)
    try:
        receipt = placement.place(image, context, destination or SnipDestination(EXTEND_FRAME, frame_index=0),
                                  exact=True)
        qtbot.waitUntil(lambda: bool(settled) and settled[-1]["markup"] != "pending", timeout=10000)
        return {**receipt, **settled[-1]}
    finally:
        placement.placed.disconnect(keep)


def _edit(placement, qtbot, edit):
    settled = []

    def keep(receipt):
        settled.append(receipt)

    placement.placed.connect(keep)
    try:
        receipt = placement.edit_layout(0, edit)
        qtbot.waitUntil(lambda: bool(settled) and settled[-1]["markup"] != "pending", timeout=10000)
        return {**receipt, **settled[-1]}
    finally:
        placement.placed.disconnect(keep)


def _box(element):
    return element.x1, element.y1, element.x2, element.y2


def test_attached_images_pack_under_the_frame_and_move_with_their_markup(window, qtbot, tmp_path):
    placement, canvas, base, ids = _framed(window, qtbot)
    cuts = [_snip(60, 40, "#0000aa"), _snip(50, 40, "#00aa00"), _snip(120, 30, "#aaaa00")]
    receipts = [_attach(placement, qtbot, cut, {"capture_provenance": "attached_frame_cut"}) for cut in cuts]
    assert [receipt["attached_at"] for receipt in receipts] == [
        {"x": 0, "y": 112}, {"x": 72, "y": 112}, {"x": 0, "y": 164}]  # a row, then the next one
    assert [receipt["frame_size"] for receipt in receipts] == [[200, 152], [200, 152], [200, 194]]
    assert all(receipt["markup"] == "transferred" and receipt["clip_id"] == base["clip_id"] for receipt in receipts)
    assert placement.present(receipts[1]) == "Изображение 50×40 добавлено к кадру 1 в (72, 112)."
    assert _manager(window).get_frame_count() == 1
    _shown(window, qtbot, receipts[-1]["frame_ref"])

    layout = placement.frame_layout(0)
    assert layout["size"] == [200, 194] and layout["recorded"] and layout["gap"] == GAP
    assert layout["frame_ref"] == receipts[-1]["frame_ref"] and layout["repacked_size"] == [200, 194]
    assert layout["base"] == {"x": 0, "y": 0, "w": 200, "h": 100, "markup": sorted(ids.values())}
    assert [(row["id"], row["rect"], row["markup"]) for row in layout["pieces"]] == [
        ("p1", {"x": 0, "y": 112, "w": 60, "h": 40}, []), ("p2", {"x": 72, "y": 112, "w": 50, "h": 40}, []),
        ("p3", {"x": 0, "y": 164, "w": 120, "h": 30}, [])]
    folder = (tmp_path / "autosave" / SNIP_FOLDER).resolve()
    assert all((folder / row["source"]).is_file() for row in layout["pieces"])
    assert layout["pieces"][0]["origin"] == {"capture_provenance": "attached_frame_cut"}
    panel = QImage(layout["file"])
    assert panel.pixelColor(0, 0).name() == "#aa0000" and panel.pixelColor(199, 99).name() == "#aa0000"
    assert panel.pixelColor(72, 112).name() == "#00aa00" and panel.pixelColor(65, 120) == BACKGROUND

    # Markup drawn inside an attached image belongs to that image.
    inside = ScreenElement(80, 120, 110, 140, name="in_cut", properties={
        **source_properties(canvas), "geometry_source_revision": canvas.geometry_source_revision_token()})
    canvas.create_element(inside)
    assert placement.frame_layout(0)["pieces"][1]["markup"] == [inside.id]
    history = window.project_undo_service.stack.count()

    for edit, code in (({"kind": "move", "piece_id": "p2", "x": 10, "y": 10}, "snip.layout_overlap"),
                       ({"kind": "move", "piece_id": "p2", "x": 30, "y": 112}, "snip.layout_overlap"),
                       ({"kind": "move", "piece_id": "p9", "x": 0, "y": 0}, "snip.layout_piece_missing"),
                       ({"kind": "remove", "piece_id": "p2"}, "snip.layout_piece_has_markup"),
                       ({"kind": "repack"}, "snip.layout_unchanged"), ({"kind": "trim"}, "snip.layout_unchanged"),
                       ({"kind": "flip"}, "snip.layout_edit_unknown")):
        with pytest.raises(SnipPlacementError) as refused:
            placement.check_layout_edit(0, edit)
        assert refused.value.code == code, edit
    move = {"kind": "move", "piece_id": "p2", "x": 140, "y": 112}
    check = placement.check_layout_edit(0, move)
    assert check["frame_size"] == [200, 194] == check["frame_size_before"] and check["markup_objects"] == 3
    assert check["moved_pieces"] == [{"id": "p2", "from": {"x": 72, "y": 112, "w": 50, "h": 40},
                                      "to": {"x": 140, "y": 112, "w": 50, "h": 40}, "markup": [inside.id]}]
    assert check["removed_pieces"] == [] and check["markup_outside_frame"] == []

    moved = _edit(placement, qtbot, move)
    assert moved["placement"] == "frame_layout" and moved["operation"] == "move" and moved["markup"] == "transferred"
    assert moved["markup_moved"] == 3 and moved["clip_id"] == base["clip_id"]
    assert moved["previous_frame_ref"] == receipts[-1]["frame_ref"] != moved["frame_ref"]
    assert placement.present(moved) == "Вырезка перемещена, кадр 1: 200×194."
    source = _shown(window, qtbot, moved["frame_ref"])
    assert _box(canvas.elements_cache[inside.id]) == (148, 120, 178, 140)  # moved with its piece
    assert _box(canvas.elements_cache[ids["left"]]) == (10, 10, 60, 40)  # the frame's own markup stayed
    assert _box(canvas.elements_cache[ids["right"]]) == (150, 60, 200, 100)
    for key in (inside.id, *ids.values()):
        properties = canvas.elements_cache[key].properties
        assert properties["geometry_source_frame_ref"] == moved["frame_ref"]
        assert properties["geometry_source_sha256"] == source.context.source_image_sha256
        assert properties["frame_markup_transfer"]["operation"] == "frame_layout"
    panel = QImage(moved["file"])
    assert panel.pixelColor(140, 112).name() == "#00aa00" and panel.pixelColor(72, 112) == BACKGROUND
    assert panel.pixelColor(0, 0).name() == "#aa0000" and panel.pixelColor(0, 112).name() == "#0000aa"
    assert placement.frame_layout(0)["pieces"][1] == {
        **layout["pieces"][1], "rect": {"x": 140, "y": 112, "w": 50, "h": 40}, "markup": [inside.id]}
    assert window.project_undo_service.stack.count() == history + 2  # the image, then the markup

    assert window.project_undo_service.undo().ok and window.project_undo_service.undo().ok
    _shown(window, qtbot, receipts[-1]["frame_ref"])
    assert _box(canvas.elements_cache[inside.id]) == (80, 120, 110, 140)
    assert placement.frame_layout(0)["pieces"][1]["rect"] == {"x": 72, "y": 112, "w": 50, "h": 40}

    # A piece put far away leaves a hole; repacking closes it, and the markup still follows.
    away = _edit(placement, qtbot, {"kind": "move", "piece_id": "p2", "x": 0, "y": 300})
    assert away["frame_size"] == [200, 340] and _box(canvas.elements_cache[inside.id]) == (8, 308, 38, 328)
    assert placement.frame_layout(0)["repacked_size"] == [200, 194]
    repacked = _edit(placement, qtbot, {"kind": "repack"})
    assert repacked["frame_size"] == [200, 194] and repacked["operation"] == "repack"
    assert [row["id"] for row in repacked["moved_pieces"]] == ["p2"]
    assert _box(canvas.elements_cache[inside.id]) == (80, 120, 110, 140)
    assert placement.present(repacked) == "Сборный кадр 1 переупакован: 200×194."
    removed = _edit(placement, qtbot, {"kind": "remove", "piece_id": "p3"})
    assert removed["frame_size"] == [200, 152] and removed["removed_pieces"] == ["p3"]
    assert [row["id"] for row in placement.frame_layout(0)["pieces"]] == ["p1", "p2"]
    assert (folder / layout["pieces"][2]["source"]).is_file()  # the image of a removed piece is kept


def test_frame_grown_before_layouts_were_recorded_is_repacked_from_its_pixels(window, qtbot, tmp_path):
    """The old way left transparent strips; the attached images are recovered and packed."""
    from PySide6.QtGui import QPainter

    placement, canvas = window.screen_snip_controller.placement, window.canvas_controller
    old = QImage(200, 190, QImage.Format.Format_RGBA8888)
    old.fill(QColor(0, 0, 0, 0))
    painter = QPainter(old)
    for rect, color in (((0, 0, 200, 100), "#aa0000"), ((0, 100, 60, 40), "#0000aa"), ((0, 140, 120, 50), "#00aa00")):
        painter.fillRect(*rect, QColor(color))
    painter.end()
    base = placement.place(old)
    _shown(window, qtbot, base["frame_ref"])
    element = ScreenElement(10, 150, 40, 180, name="in_old_cut", properties={
        **source_properties(canvas), "geometry_source_revision": canvas.geometry_source_revision_token()})
    canvas.create_element(element)

    layout = placement.frame_layout(0)
    assert not layout["recorded"] and layout["base"]["w"] == 200 and layout["base"]["h"] == 100
    assert sorted((row["rect"]["y"], row["rect"]["w"], row["rect"]["h"]) for row in layout["pieces"]) == [
        (100, 60, 40), (140, 120, 50)]
    assert layout["repacked_size"] == [200, 162]
    tall = next(row["id"] for row in layout["pieces"] if row["rect"]["h"] == 50)
    assert next(row for row in layout["pieces"] if row["id"] == tall)["markup"] == [element.id]

    repacked = _edit(placement, qtbot, {"kind": "repack"})
    assert repacked["frame_size"] == [200, 162] and repacked["layout_recorded"] is False
    panel = QImage(repacked["file"])
    assert panel.pixelColor(0, 112).name() == "#00aa00" and panel.pixelColor(132, 112).name() == "#0000aa"
    assert panel.pixelColor(199, 99).name() == "#aa0000" and panel.pixelColor(125, 120) == BACKGROUND
    assert _box(canvas.elements_cache[element.id]) == (10, 122, 40, 152)
    after = placement.frame_layout(0)
    assert after["recorded"] and all((Path(after["file"]).parent / row["source"]).is_file() for row in after["pieces"])


def test_canvas_highlights_an_attached_image_and_offers_its_commands(window, qtbot):
    from PySide6.QtCore import QEvent, QPointF, Qt
    from PySide6.QtGui import QAction, QMouseEvent
    from PySide6.QtWidgets import QApplication, QMenu

    placement, canvas, base, ids = _framed(window, qtbot)
    pieces, view = window.frame_pieces_controller, canvas.view
    assert pieces.layout is not None and pieces.layout.pieces == ()
    menu = QMenu()
    assert pieces.add_menu_actions(menu, QPointF(10, 10)) == []  # a plain frame has nothing to rearrange
    attached = _attach(placement, qtbot, _snip(60, 40, "#0000aa"))
    _shown(window, qtbot, attached["frame_ref"])
    qtbot.waitUntil(lambda: pieces.layout is not None and len(pieces.layout.pieces) == 1, timeout=10000)
    assert pieces.frame_index == 0 and view.view_aid_payload("frame_pieces").get("hover") is None

    def move_event(point):
        position = view.map_canvas_to_widget(point)
        return QMouseEvent(QEvent.Type.MouseMove, position, view.mapToGlobal(position.toPoint()),
                           Qt.MouseButton.NoButton, Qt.MouseButton.NoButton, Qt.KeyboardModifier.NoModifier)

    QApplication.sendEvent(view, move_event(QPointF(10, 120)))
    assert pieces.hovered == "p1" and list(view.view_aid_payload("frame_pieces")["hover"]) == [0, 112, 60, 40]
    assert view.view_aid_region_at("frame_pieces", QPointF(10, 120))["id"] == "p1"
    QApplication.sendEvent(view, move_event(QPointF(10, 10)))  # the frame's own image is not a piece
    assert pieces.hovered == "" and view.view_aid_payload("frame_pieces").get("hover") is None
    assert view.view_aid_region_at("frame_pieces", QPointF(10, 10)) is None

    def names(point):
        menu = QMenu()
        pieces.add_menu_actions(menu, point)
        return {action.objectName(): action for action in menu.findChildren(QAction) if action.objectName()}, menu

    over_piece, _menu = names(QPointF(10, 120))
    assert {"framePieceMove", "framePieceRemove", "frameLayoutRepack", "frameLayoutTrim"} <= set(over_piece)
    assert over_piece["framePieceMove"].isEnabled() and not over_piece["frameLayoutTrim"].isEnabled()
    over_frame, _menu2 = names(QPointF(10, 10))
    assert "framePieceMove" not in over_frame and "frameLayoutRepack" in over_frame

    finished = []
    window.screen_snip_controller.finished.connect(finished.append)
    over_piece["framePieceMove"].trigger()
    assert pieces.moving == "p1"
    pieces.move_to(QPointF(100, 50))  # over the frame's own image: refused, the piece stays
    assert view.view_aid_payload("frame_pieces")["ghost_allowed"] is False and not pieces.drop()
    assert pieces.moving == "p1" and finished == []
    QApplication.sendEvent(view, move_event(QPointF(170, 132)))
    payload = view.view_aid_payload("frame_pieces")
    assert list(payload["ghost"]) == [140, 112, 60, 40] and payload["ghost_allowed"] is True
    assert pieces.drop() and pieces.moving == ""
    qtbot.waitUntil(lambda: len(finished) == 1, timeout=10000)
    assert finished[0]["operation"] == "move" and finished[0]["markup"] == "transferred"
    qtbot.waitUntil(lambda: pieces.layout is not None and pieces.layout.pieces
                    and pieces.layout.pieces[0].rect.x == 140, timeout=10000)
    assert window.statusBar().currentMessage().startswith("Вырезка перемещена, кадр 1")
    # Esc leaves the piece where it was.
    assert pieces.start_move("p1")
    pieces.move_to(QPointF(30, 132))
    pieces.cancel_move()
    assert pieces.moving == "" and view.view_aid_payload("frame_pieces").get("ghost") is None
    after, _menu3 = names(QPointF(150, 120))
    after["framePieceRemove"].trigger()
    qtbot.waitUntil(lambda: len(finished) == 2, timeout=10000)
    assert finished[1]["operation"] == "remove" and finished[1]["frame_size"] == [200, 100]
