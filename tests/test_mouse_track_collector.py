from __future__ import annotations

import random
import math

import pytest
from PySide6.QtCore import QEvent, QObject, QPoint, QPointF, QRect, Qt, Signal
from PySide6.QtGui import QMouseEvent, QPalette
from PySide6.QtWidgets import QApplication, QMessageBox

from mouse_track_collector.game import TargetGame
from mouse_track_collector.gui import MouseTrackCollectorDialog
from mouse_track_collector.quality import DefectCode, TrackQualityPolicy
from screph_input.mouse_tracks import (
    MouseTrack,
    MouseTrackError,
    TrackRecorder,
    load_mouse_tracks,
    save_mouse_tracks,
)


def _track(offset=0):
    return MouseTrack(
        ((10, 10), (40, 20 + offset), (120, 70)), (0, 80, 240), (100, 50, 40, 40)
    )


def test_track_xml_round_trip_and_failed_replace_preserves_original(
    tmp_path, monkeypatch
):
    path = tmp_path / "set.xml"
    tracks = [_track(), _track(10)]
    save_mouse_tracks(path, tracks)
    assert load_mouse_tracks(path) == tracks
    original = path.read_bytes()
    with pytest.raises(MouseTrackError):
        save_mouse_tracks(path, [MouseTrack(((0, 0), (0, 0)), (0, 100))])
    assert path.read_bytes() == original
    monkeypatch.setattr(
        "screph_input.mouse_tracks.os.replace",
        lambda *_: (_ for _ in ()).throw(OSError("locked")),
    )
    with pytest.raises(MouseTrackError, match="locked"):
        save_mouse_tracks(path, [_track(30)])
    assert path.read_bytes() == original
    assert list(tmp_path.glob("*.tmp")) == []


@pytest.mark.parametrize(
    "payload",
    [
        b"<Data><Clicks/></Data>",
        b"<Data><Clicks><Click><MouseMoves><MouseMove/></MouseMoves></Click></Clicks></Data>",
        b'<!DOCTYPE Data [<!ENTITY x "boom">]><Data><Clicks>&x;</Clicks></Data>',
    ],
)
def test_invalid_xml_is_rejected_as_a_whole(tmp_path, payload):
    path = tmp_path / "bad.xml"
    path.write_bytes(payload)
    with pytest.raises(MouseTrackError):
        load_mouse_tracks(path)


def test_recorder_cancel_bounds_and_monotonic_timing():
    clock = [1.0]
    recorder = TrackRecorder(lambda: clock[0])
    recorder.begin((5, 10))
    clock[0] += 0.1
    recorder.sample((30, 25))
    clock[0] += 0.2
    track = recorder.finish((110, 70), (100, 60, 40, 40))
    assert track.points == ((5, 10), (30, 25), (110, 70))
    assert track.times == (0, 100, 300)
    recorder.begin((1, 1))
    recorder.cancel()
    assert recorder.finish((50, 50), (30, 30, 40, 40)) is None
    recorder.begin((1, 1))
    clock[0] += 61
    with pytest.raises(MouseTrackError, match="limit"):
        recorder.sample((10, 10))
    assert not recorder.points


@pytest.mark.parametrize("mode", TargetGame.MODES)
def test_animation_never_moves_target_hit_rectangles(mode):
    game = TargetGame(random.Random(5))
    game.reset(640, 360, mode)
    assert len(game.targets) == 1
    rectangles = [target.rect() for target in game.targets]
    phases = [target.phase for target in game.targets]
    for _ in range(180):
        game.advance(1 / 30)
    assert [target.rect() for target in game.targets] == rectangles
    assert [target.phase for target in game.targets] != phases
    assert game.arrival is None
    target = game.targets[0]
    game.hit(target, (target.x, target.y))
    assert game.hits == 1 and game.particles
    assert target not in game.targets
    assert not game.targets[-1].contains(target.x, target.y)
    assert game.arrival.start == (target.x, target.y)
    assert game.arrival.end == (game.targets[0].x, game.targets[0].y)
    destination = game.targets[0].rect()
    for _ in range(10):
        game.advance(0.1)
        assert game.targets[0].rect() == destination
    assert game.arrival is None


@pytest.mark.parametrize("size", [(100, 100), (360, 220), (1200, 300), (300, 1200)])
def test_single_target_balances_reachable_distances_from_actual_click(size):
    game = TargetGame(random.Random(12))
    game.reset(*size, "cartoons")
    observed = []
    for _ in range(60):
        previous = game.targets[0]
        # Click near alternating corners, rather than always on the center.
        offset = previous.size * (0.45 if len(observed) % 2 else -0.45)
        origin = (previous.x + offset, previous.y + offset)
        game.hit(previous, origin)
        assert len(game.targets) == 1
        target = game.targets[0]
        assert not target.contains(*origin)
        pad = target.size / 2 + 2
        assert pad <= target.x <= game.width - pad
        assert pad <= target.y <= game.height - pad
        nearest = (
            min(max(origin[0], pad), game.width - pad),
            min(max(origin[1], pad), game.height - pad),
        )
        minimum = max(math.dist(origin, nearest), target.size / math.sqrt(2) + 4)
        maximum = max(
            math.dist(origin, p)
            for p in (
                (pad, pad),
                (pad, game.height - pad),
                (game.width - pad, pad),
                (game.width - pad, game.height - pad),
            )
        )
        ratio = (math.dist(origin, (target.x, target.y)) - minimum) / (
            maximum - minimum
        )
        bucket = next(
            i
            for i, (lo, hi) in enumerate(((0.15, 0.30), (0.40, 0.60), (0.97, 1.0)))
            if lo - 1e-9 <= ratio <= hi + 1e-9
        )
        observed.append(bucket)
    assert all(
        set(observed[start : start + 3]) == {0, 1, 2} for start in range(0, 60, 3)
    )


def _move(canvas, point):
    event = QMouseEvent(
        QEvent.Type.MouseMove,
        QPointF(point),
        QPointF(point),
        Qt.MouseButton.NoButton,
        Qt.MouseButton.NoButton,
        Qt.KeyboardModifier.NoModifier,
    )
    QApplication.sendEvent(canvas, event)


def test_recording_quality_rejects_defects_but_accepts_continuous_long_paths():
    policy = TrackQualityPolicy()
    points = [(i * 10, 0) for i in range(101)]
    times = [i * 50 for i in range(101)]
    assert policy.inspect(points, times, field_diagonal=1200, finished=True) is None
    assert (
        policy.inspect(points, times, field_diagonal=1200, elapsed_ms=8001).code
        == DefectCode.DURATION
    )
    assert (
        policy.inspect(points, times, field_diagonal=1200, elapsed_ms=6201).code
        == DefectCode.PAUSE
    )
    assert (
        policy.inspect([(0, 0), (300, 0)], [0, 100], field_diagonal=1200).code
        == DefectCode.JUMP
    )
    assert (
        policy.inspect(
            [(0, 0), (1, 0), (2, 0)],
            [0, 1201, 1300],
            field_diagonal=1200,
            finished=True,
        ).code
        == DefectCode.PAUSE
    )
    assert (
        policy.inspect(
            [(0, 0), (20, 0)], [0, 100], field_diagonal=1200, finished=True
        ).code
        == DefectCode.SPARSE
    )


def test_rejection_animates_without_saving_and_next_click_only_rearms(qtbot, tmp_path):
    dialog = MouseTrackCollectorDialog(initial_directory=tmp_path)
    qtbot.addWidget(dialog)
    dialog.show()
    qtbot.waitUntil(dialog.isActiveWindow)
    canvas = dialog.canvas
    clock = [1.0]
    canvas.recorder = TrackRecorder(lambda: clock[0])
    target = canvas.game.targets[0]
    start = QPoint(round(target.x), round(target.y))
    qtbot.mouseClick(canvas, Qt.MouseButton.LeftButton, pos=start)
    clock[0] += 0.1
    _move(canvas, start + QPoint(10, 10))
    clock[0] += 1.201
    canvas._tick()
    assert not dialog.model.tracks and not canvas.recorder.points
    assert canvas.rejected[-1].defect.code == DefectCode.PAUSE
    assert canvas.status_text == canvas._defect_text(canvas.rejected[-1].defect)
    assert not canvas.grab().isNull()
    canvas.rejected[-1].age = 1.81
    canvas.set_capture_enabled(False)
    canvas._tick()
    assert not canvas.rejected and not canvas.timer.isActive()
    canvas.set_capture_enabled(True)
    _collect(qtbot, dialog, clock)
    assert len(dialog.model.tracks) == 1
    if dialog.canvas.game.mode == "tanks":
        report = dialog.canvas.game.tank_report
        assert report.hits == 2 and len(report.stamps) == 2
        assert any(total.sign for total in report.totals.values())
    dialog.dirty = False
    dialog.close()


def _collect(qtbot, dialog, clock):
    canvas = dialog.canvas
    before = len(dialog.model.tracks)
    _move(canvas, QPoint(1, 1))
    target = canvas.game.targets[0]
    start = QPoint(round(target.x), round(target.y))
    if canvas.game.mode in ("cartoons", "hamster"):
        start = QPoint(
            round(target.x - target.size / 2 + 3), round(target.y - target.size / 2 + 3)
        )
        assert canvas.grab().toImage().pixelColor(start) != canvas.palette().color(
            QPalette.ColorRole.Base
        )
    qtbot.mouseClick(canvas, Qt.MouseButton.LeftButton, pos=start)
    assert len(dialog.model.tracks) == before
    assert canvas.recording
    target = canvas.game.targets[-1]
    end = QPoint(round(target.x), round(target.y))
    if canvas.game.mode in ("cartoons", "hamster"):
        end = QPoint(
            round(target.x + target.size / 2 - 3), round(target.y + target.size / 2 - 3)
        )
    for step in range(1, 11):
        clock[0] += 0.03
        _move(canvas, start + (end - start) * (step / 10))
    qtbot.mouseClick(canvas, Qt.MouseButton.LeftButton, pos=end)
    assert dialog.model.tracks[-1].points[0] == (start.x(), start.y())
    assert dialog.model.tracks[-1].points[-1] == (end.x(), end.y())
    assert dialog.model.tracks[-1].times[-1] == 300


def test_mouse_sampling_does_not_request_per_event_paints_and_backdrop_is_reused(
    qtbot, monkeypatch
):
    from mouse_track_collector.canvas import TrackCanvas

    canvas = TrackCanvas()
    qtbot.addWidget(canvas)
    canvas.show()
    qtbot.waitUntil(canvas.isActiveWindow)
    canvas.configure("hamster")
    clock = [1.0]
    canvas.recorder = TrackRecorder(lambda: clock[0])
    canvas.set_recording(True)
    canvas.recorder.begin((50, 50))
    requested = []
    with monkeypatch.context() as scoped:
        scoped.setattr(canvas, "update", lambda: requested.append(True))
        for index in range(1, 401):
            clock[0] += 0.001
            _move(canvas, QPoint(50 + index, 50))
    assert len(canvas.recorder.points) == 401 and not requested
    canvas.grab()
    cache = canvas._backdrop.cacheKey()
    canvas.grab()
    assert canvas._backdrop.cacheKey() == cache
    canvas.game.hamster.reward((100, 100))
    canvas.grab()
    assert canvas._backdrop.cacheKey() != cache
    cache = canvas._backdrop.cacheKey()
    canvas.retranslate_ui()
    canvas.grab()
    assert canvas._backdrop.cacheKey() != cache
    assert (
        canvas.arcade_painter.rasters.bytes <= canvas.arcade_painter.rasters.MAX_BYTES
    )
    canvas.close()
    assert canvas.arcade_painter.rasters.bytes == 0 and canvas._backdrop is None


@pytest.mark.parametrize("mode_index", [0, 1, 2, 3])
def test_collection_preview_save_and_teardown(qtbot, tmp_path, monkeypatch, mode_index):
    dialog = MouseTrackCollectorDialog(initial_directory=tmp_path)
    qtbot.addWidget(dialog)
    dialog.show()
    qtbot.waitUntil(dialog.isActiveWindow)
    assert dialog.isFullScreen()
    assert dialog.canvas.geometry() == dialog.rect()
    assert dialog.size() == dialog.screen().size()
    assert dialog.controls.isHidden()
    assert not hasattr(dialog, "start_button")
    qtbot.keyClick(dialog, Qt.Key.Key_Escape)
    assert dialog.controls.isVisible() and not dialog.canvas.capture_enabled
    qtbot.mouseClick(
        dialog.mode_buttons[dialog.canvas.game.MODES[mode_index]],
        Qt.MouseButton.LeftButton,
    )
    qtbot.mouseClick(dialog.field_button, Qt.MouseButton.LeftButton)
    assert dialog.controls.isHidden()
    clock = [1.0]
    dialog.canvas.recorder = TrackRecorder(lambda: clock[0])
    _collect(qtbot, dialog, clock)
    assert len(dialog.model.tracks) == 1
    qtbot.keyClick(dialog.canvas, Qt.Key.Key_Space)
    assert not dialog.canvas.recording and not dialog.canvas.recorder.points
    _collect(qtbot, dialog, clock)
    assert len(dialog.model.tracks) == 2
    # Leave/return cannot bridge a movement through another window.
    QApplication.sendEvent(dialog.canvas, QEvent(QEvent.Type.Leave))
    assert dialog.canvas.recorder.points == []
    qtbot.keyClick(dialog, Qt.Key.Key_Escape)
    qtbot.mouseClick(dialog.review_button, Qt.MouseButton.LeftButton)
    assert dialog.table.isVisible()
    dialog.table.selectRow(0)
    assert not dialog.canvas.recording
    assert dialog.canvas.preview_labels == [1]
    assert not dialog.canvas.grab().isNull()
    path = tmp_path / f"mode-{mode_index}.xml"
    monkeypatch.setattr(dialog, "_choose_save_path", lambda *_: path)
    with qtbot.waitSignal(dialog.set_selected) as result:
        qtbot.mouseClick(dialog.use_button, Qt.MouseButton.LeftButton)
    assert result.args == [str(path.resolve())]
    assert load_mouse_tracks(path) == dialog.model.tracks
    assert not dialog.canvas.timer.isActive()


def test_menu_enter_returns_to_field_without_accepting_or_losing_tracks(
    qtbot, tmp_path
):
    dialog = MouseTrackCollectorDialog(initial_directory=tmp_path)
    qtbot.addWidget(dialog)
    dialog.show()
    qtbot.waitUntil(dialog.isActiveWindow)
    saved = _track()
    dialog.model.replace([saved])
    dialog.canvas.recorder.begin((20, 20))
    for key, control in (
        (Qt.Key.Key_Return, dialog.new_button),
        (Qt.Key.Key_Enter, dialog.close_button),
    ):
        qtbot.mouseClick(dialog.menu_button, Qt.MouseButton.LeftButton)
        assert not dialog.canvas.recorder.points
        assert not dialog.canvas.capture_enabled and dialog.menu_button.isHidden()
        control.setFocus()
        qtbot.keyClick(control, key)
        assert dialog.isVisible() and dialog.controls.isHidden()
        assert dialog.menu_button.isVisible() and dialog.canvas.capture_enabled
        assert dialog.model.tracks == [saved]
    # The visible menu can move to the other corner, keeping the whole target clickable.
    target = dialog.canvas.game.targets[0]
    target.x = dialog.menu_button.geometry().center().x()
    target.y = dialog.menu_button.geometry().center().y()
    dialog._position_menu_button()
    assert not dialog.menu_button.geometry().intersects(QRect(*target.rect()))
    dialog.canvas._cursor = QPointF(target.x, target.y)
    target.x, target.y = dialog.width() / 2, dialog.height() / 2
    dialog._position_menu_button()
    assert not dialog.menu_button.geometry().contains(dialog.canvas._cursor.toPoint())
    qtbot.mouseClick(dialog.menu_button, Qt.MouseButton.LeftButton)
    qtbot.mouseClick(dialog.mode_buttons["hamster"], Qt.MouseButton.LeftButton)
    assert dialog.canvas.game.mode == "hamster"
    assert sum(button.isChecked() for button in dialog.mode_buttons.values()) == 1
    assert all(
        button.toolTip() and button.accessibleName()
        for button in dialog.mode_buttons.values()
    )
    assert dialog.rect().contains(dialog.controls.geometry())
    dialog.close()


def test_sorted_deletion_and_unsaved_close_cancel(qtbot, tmp_path, monkeypatch):
    dialog = MouseTrackCollectorDialog(initial_directory=tmp_path)
    qtbot.addWidget(dialog)
    dialog.show()
    qtbot.waitUntil(dialog.isActiveWindow)
    qtbot.keyClick(dialog, Qt.Key.Key_Escape)
    qtbot.mouseClick(dialog.review_button, Qt.MouseButton.LeftButton)
    small = _track()
    large = MouseTrack(((0, 0), (100, 80), (300, 60)), (0, 120, 800))
    dialog._append_track(small)
    dialog._append_track(large)
    dialog.table.sortByColumn(3, Qt.SortOrder.DescendingOrder)
    dialog.table.selectRow(0)
    assert dialog.canvas.preview_labels == [2]
    qtbot.mouseClick(dialog.delete_button, Qt.MouseButton.LeftButton)
    assert dialog.model.tracks == [small]
    monkeypatch.setattr(
        QMessageBox, "question", lambda *_: QMessageBox.StandardButton.Cancel
    )
    dialog.close()
    assert dialog.isVisible() and dialog.dirty
    assert not dialog.canvas.timer.isActive()
    monkeypatch.setattr(
        QMessageBox, "question", lambda *_: QMessageBox.StandardButton.Discard
    )
    dialog.close()
    assert not dialog.isVisible()


def test_hamster_penalty_preserves_tracks_and_new_set_resets_fortune(
    qtbot, tmp_path, monkeypatch
):
    dialog = MouseTrackCollectorDialog(initial_directory=tmp_path)
    qtbot.addWidget(dialog)
    dialog.show()
    qtbot.waitUntil(dialog.isActiveWindow)
    qtbot.keyClick(dialog, Qt.Key.Key_Escape)
    qtbot.mouseClick(dialog.mode_buttons["hamster"], Qt.MouseButton.LeftButton)
    qtbot.mouseClick(dialog.field_button, Qt.MouseButton.LeftButton)
    clock = [1.0]
    canvas = dialog.canvas
    canvas.recorder = TrackRecorder(lambda: clock[0])
    _collect(qtbot, dialog, clock)
    assert canvas.game.hamster.clicks == 2  # Start + one saved movement.
    target = canvas.game.targets[0]
    miss = QPoint(0, 0)
    assert not target.contains(miss.x(), miss.y())
    qtbot.mouseClick(canvas, Qt.MouseButton.LeftButton, pos=miss)
    assert canvas.game.hamster.payouts[-1].loss
    assert not canvas.recorder.points and len(dialog.model.tracks) == 1
    assert not canvas.grab().isNull()
    qtbot.keyClick(dialog, Qt.Key.Key_Escape)
    balance = canvas.game.hamster.balance.numeric_text()
    qtbot.mouseClick(dialog.mode_buttons["classic"], Qt.MouseButton.LeftButton)
    qtbot.mouseClick(dialog.mode_buttons["hamster"], Qt.MouseButton.LeftButton)
    assert canvas.game.hamster.balance.numeric_text() == balance
    monkeypatch.setattr(
        QMessageBox, "question", lambda *_: QMessageBox.StandardButton.Discard
    )
    qtbot.mouseClick(dialog.new_button, Qt.MouseButton.LeftButton)
    assert not canvas.game.hamster.stamps and canvas.game.hamster.balance.sign == 0
    assert not dialog.model.tracks
    dialog.close()


def test_settings_selected_set_reaches_all_backends_and_fails_closed(
    tmp_path, monkeypatch
):
    from screph_input import settings
    from screph_input.input_devices.arduino_protocol import (
        ArduinoInputEmulator,
        InputEmulationError,
    )
    from screph_input.input_devices.hid_protocol import (
        ArduinoHidInputEmulator,
    )
    from screph_input.input_devices.faker_input import (
        FakerInputInputEmulator,
    )
    from screph_input.track_paths import (
        bundled_tracks_path,
    )

    assert len(load_mouse_tracks(bundled_tracks_path())) > 0
    monkeypatch.setattr(
        settings, "settings_file_path", lambda: tmp_path / "settings.json"
    )
    path = save_mouse_tracks(tmp_path / "personal.xml", [_track()])
    settings.save_input_emulation_settings({"mouse_tracks_file": str(path)})
    config = settings.load_input_emulation_settings(allow_missing=False)
    playback = MouseTrack(((0, 0), (30, 10), (110, 60)), (0, 80, 240))
    changed = MouseTrack(((0, 0), (30, 25), (110, 60)), (0, 80, 240))
    for backend in (
        ArduinoInputEmulator,
        ArduinoHidInputEmulator,
        FakerInputInputEmulator,
    ):
        # Exercise their shared trajectory authority without opening devices.
        emulator = backend.__new__(backend)
        from screph_input.input_devices.relative_input import RelativeInputEmulator
        RelativeInputEmulator.__init__(emulator)
        monkeypatch.setattr(emulator, "set_active_monitor", lambda *_: None)
        emulator._apply_runtime_settings(config)
        assert emulator._select_prepared_track(50).source == playback
        assert load_mouse_tracks(path) == [_track()]
        path.unlink()
        with pytest.raises(InputEmulationError, match="unavailable"):
            emulator._apply_runtime_settings(config)
        assert emulator._tracks is None
        save_mouse_tracks(path, [_track(15)])
        emulator._apply_runtime_settings(config)
        assert emulator._select_prepared_track(50).source == changed
        path.write_text("broken", encoding="utf-8")
        with pytest.raises(InputEmulationError):
            emulator._apply_runtime_settings(config)
        assert emulator._tracks is None
        save_mouse_tracks(path, [_track()])
        emulator._apply_runtime_settings(config)
        assert emulator._select_prepared_track(50).source == playback
        emulator._apply_runtime_settings({**config, "mouse_tracks_file": ""})
        assert emulator._select_prepared_track(50).source.direct_distance > 0
    with pytest.raises(settings.InputEmulationSettingsError):
        settings.save_input_emulation_settings({"mouse_tracks_file": "relative.xml"})


def test_settings_tab_collector_selection_persists(qtbot, tmp_path, monkeypatch):
    from screph_input import settings
    from automation_runtime.manager_gui.gui_automation.InputEmulationLibrary.gui import (
        input_emulation_tab as tab_module,
    )

    class TranslationStub(QObject):
        language_changed = Signal()

    translation = TranslationStub()
    monkeypatch.setattr("gui.base_tab.get_translation_manager", lambda: translation)

    monkeypatch.setattr(
        settings, "settings_file_path", lambda: tmp_path / "settings.json"
    )
    monkeypatch.setattr(
        tab_module.InputEmulationSettingsTab,
        "_populate_monitors",
        lambda self: self.monitor_combo.addItem("All", "all"),
    )
    monkeypatch.setattr(
        tab_module.InputEmulationSettingsTab,
        "_populate_ports",
        lambda *_args, **_kwargs: None,
    )
    monkeypatch.setattr(
        tab_module.input_emulator, "set_active_monitor", lambda *_: None
    )
    tab = tab_module.InputEmulationSettingsTab()
    qtbot.addWidget(tab)
    tab.load_config({})
    path = save_mouse_tracks(tmp_path / "selected.xml", [_track()])

    def collect(dialog, *, owner):
        assert dialog.parent() is tab
        assert owner is tab
        dialog.set_selected.emit(str(path))
        return 1

    monkeypatch.setattr(tab_module, "show_non_blocking_dialog", collect)
    qtbot.mouseClick(tab.tracks_collect_button, Qt.MouseButton.LeftButton)
    assert tab.tracks_path.text() == str(path)
    tab.get_config()
    assert settings.load_input_emulation_settings(allow_missing=False)[
        "mouse_tracks_file"
    ] == str(path)


def test_open_reads_file_after_save_prompt_and_keeps_work_on_error(
    qtbot, tmp_path, monkeypatch
):
    path = save_mouse_tracks(tmp_path / "set.xml", [_track()])
    dialog = MouseTrackCollectorDialog(initial_directory=tmp_path)
    qtbot.addWidget(dialog)
    monkeypatch.setattr(
        "mouse_track_collector.gui.QFileDialog.getOpenFileName",
        lambda *_: (str(path), ""),
    )
    dialog.open_set()
    assert dialog.model.tracks == [_track()]
    # The prompt saves the edited set into the very file being opened.
    dialog._append_track(_track(20))
    monkeypatch.setattr(
        QMessageBox, "question", lambda *_: QMessageBox.StandardButton.Save
    )
    monkeypatch.setattr(dialog, "_choose_save_path", lambda *_: path)
    dialog.open_set()
    assert dialog.model.tracks == load_mouse_tracks(path) == [_track(), _track(20)]
    assert not dialog.dirty
    # A broken file does not replace unsaved tracks, even after Discard.
    dialog._append_track(_track(30))
    path.write_text("broken", encoding="utf-8")
    errors = []
    monkeypatch.setattr(dialog, "_file_error", errors.append)
    monkeypatch.setattr(
        QMessageBox, "question", lambda *_: QMessageBox.StandardButton.Discard
    )
    dialog.open_set()
    assert errors and dialog.dirty and len(dialog.model.tracks) == 3
    dialog.dirty = False


def test_cancel_save_and_read_only_set_preserve_work(qtbot, tmp_path, monkeypatch):
    path = save_mouse_tracks(tmp_path / "bundled.xml", [_track()])
    original = path.read_bytes()
    dialog = MouseTrackCollectorDialog(
        initial_directory=tmp_path, read_only_paths=(path,)
    )
    qtbot.addWidget(dialog)
    dialog._append_track(_track(20))
    monkeypatch.setattr(dialog, "_choose_save_path", lambda *_: None)
    assert not dialog.save_set()
    assert dialog.dirty and dialog.model.tracks == [_track(20)]
    errors = []
    monkeypatch.setattr(dialog, "_file_error", errors.append)
    monkeypatch.setattr(dialog, "_choose_save_path", lambda *_: path)
    assert not dialog.save_set()
    assert errors and path.read_bytes() == original and dialog.dirty
    dialog.dirty = False
