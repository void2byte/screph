"""The demo observer records the current managed Qt window after actions."""

from __future__ import annotations

import json
from contextlib import nullcontext
from datetime import datetime, timezone
from types import SimpleNamespace

import pytest
from PySide6.QtCore import QObject
from PySide6.QtGui import QColor, QImage, QPalette
from PySide6.QtWidgets import QApplication, QDialog, QPushButton, QWidget

from application_test_lab.guided_tour.recording import rgba_bytes
from application_test_lab.guided_tour import window_observation
from application_test_lab.guided_tour.window_observation import WindowObservation


class FirstWindow(QWidget):
    pass


class SecondWindow(QWidget):
    pass


class AuxiliaryWindow(QWidget):
    pass


def _show_window(qtbot, window_type, color):
    window = window_type()
    window.resize(160, 100)
    palette = window.palette()
    palette.setColor(QPalette.ColorRole.Window, QColor(*color))
    window.setPalette(palette)
    window.setAutoFillBackground(True)
    qtbot.addWidget(window)
    window.show()
    window.raise_()
    window.activateWindow()
    qtbot.waitUntil(lambda: QApplication.activeWindow() is window)
    return window


def _execution(tmp_path, host):
    execution = QObject()
    execution.output = tmp_path
    execution.host = host
    execution.scenario_id = "demo.window-observation"
    execution.clock = SimpleNamespace(elapsed=lambda: 2.5, paused=False)
    execution.recording = SimpleNamespace(
        _trace_step="choose-model", _trace_narration="Choose the model"
    )
    execution.demo_narration = SimpleNamespace(busy=True, text="The model chooser is open")
    return execution


def _records(root):
    return [json.loads(line) for line in (root / "observations.jsonl").read_text("utf-8").splitlines()]


def _color(root, record):
    image = QImage(str(root / record["file"]))
    assert not image.isNull()
    center = image.pixelColor(image.width() // 2, image.height() // 2)
    return center.red(), center.green(), center.blue()


def test_switching_demo_host_records_fresh_window_frames(qtbot, tmp_path):
    first = _show_window(qtbot, FirstWindow, (220, 40, 40))
    execution = _execution(tmp_path, first)
    observer = WindowObservation(execution, pixels=rgba_bytes)
    root = tmp_path / "window-observations"
    try:
        first_record = observer.sample("scene-ready")
        second = _show_window(qtbot, SecondWindow, (40, 60, 220))
        execution.host = second
        execution.recording._trace_step = "confirm-model"
        second_record = observer.sample("model-selected")
    finally:
        observer.close()

    assert [record["state"] for record in (first_record, second_record)] == ["captured"] * 2
    assert [record["host"] for record in (first_record, second_record)] == [
        "FirstWindow", "SecondWindow"
    ]
    assert all(record["host_matches_expected"] for record in (first_record, second_record))
    assert [record["step"] for record in (first_record, second_record)] == [
        "choose-model", "confirm-model"
    ]
    assert first_record["scenario_id"] == second_record["scenario_id"] == execution.scenario_id
    assert first_record["audio_busy"] and first_record["speech_text"] == "The model chooser is open"
    assert first_record["file"] != second_record["file"]
    assert _color(root, first_record) == (220, 40, 40)
    assert _color(root, second_record) == (40, 60, 220)
    assert _records(root) == [first_record, second_record]
    assert json.loads((root / "latest.json").read_text("utf-8")) == second_record


def test_hidden_expected_host_invalidates_latest_frame(qtbot, tmp_path):
    host = _show_window(qtbot, FirstWindow, (200, 30, 30))
    execution = _execution(tmp_path, host)
    observer = WindowObservation(execution, pixels=rgba_bytes)
    root = tmp_path / "window-observations"
    try:
        captured = observer.sample("visible")
        host.hide()
        unavailable = observer.sample("hidden")
    finally:
        observer.close()

    assert captured["state"] == "captured"
    assert (root / captured["file"]).is_file()
    assert unavailable["state"] == "unavailable"
    assert "file" not in unavailable and "popup_file" not in unavailable
    assert json.loads((root / "latest.json").read_text("utf-8")) == unavailable
    assert _records(root) == [captured, unavailable]
    assert len(list((root / "frames").glob("*.png"))) == 1


def test_active_auxiliary_window_is_recorded_as_mismatch(qtbot, tmp_path):
    expected = _show_window(qtbot, FirstWindow, (210, 30, 30))
    execution = _execution(tmp_path, expected)
    observer = WindowObservation(execution, pixels=rgba_bytes)
    root = tmp_path / "window-observations"
    try:
        auxiliary = _show_window(qtbot, AuxiliaryWindow, (30, 210, 80))
        record = observer.sample("auxiliary-open")
    finally:
        observer.close()

    assert record["state"] == "captured"
    assert record["expected_host"] == "FirstWindow"
    assert record["host"] == "AuxiliaryWindow"
    assert record["host_matches_expected"] is False
    assert record["app_active"] is True
    assert _color(root, record) == (30, 210, 80)


def test_modeless_editor_above_modal_is_captured_and_new_modal_stays_visible(qtbot, tmp_path):
    parent = _show_window(qtbot, FirstWindow, (210, 30, 30))
    settings = QDialog(parent)
    settings.setModal(True)
    settings.show()
    owner = QWidget(settings)
    editor = QDialog(owner)
    editor.setStyleSheet("background: #1ed250;")
    editor.resize(200, 150)
    editor.show()
    editor.activateWindow()
    qtbot.waitUntil(lambda: QApplication.activeWindow() is editor)
    assert QApplication.activeModalWidget() is settings
    execution = _execution(tmp_path, editor)
    observer = WindowObservation(execution, pixels=rgba_bytes)
    try:
        editor_record = observer.sample("editor-ready")
        warning = QDialog(editor)
        warning.setModal(True)
        warning.setStyleSheet("background: #283cdc;")
        warning.show()
        qtbot.waitUntil(lambda: QApplication.activeModalWidget() is warning)
        warning_record = observer.sample("unexpected-modal")
    finally:
        observer.close()
        settings.close()
    assert editor_record["host_matches_expected"] is True
    assert _color(observer.root, editor_record) == (30, 210, 80)
    assert warning_record["host_matches_expected"] is False
    assert warning_record["window_id"] == int(warning.winId())
    assert _color(observer.root, warning_record) == (40, 60, 220)


def test_action_events_capture_every_action_without_spontaneous_frames(qtbot, tmp_path):
    host = _show_window(qtbot, FirstWindow, (50, 140, 200))
    execution = _execution(tmp_path, host)
    observer = WindowObservation(execution, pixels=rgba_bytes)
    root = tmp_path / "window-observations"
    try:
        qtbot.wait(1100)
        assert not (root / "observations.jsonl").exists()
        actions = ("pointer_end", "click_end", "key_end", "drag_end", "action_complete")
        for action in actions:
            observer.on_event(action)
    finally:
        observer.close()

    records = _records(root)
    assert len(records) == len(actions)
    assert all(record["state"] == "captured" for record in records)
    assert [record["action_id"] for record in records] == list(range(1, len(actions) + 1))
    assert len({record["file"] for record in records}) == len(actions)
    assert all((root / record["file"]).is_file() for record in records)
    assert [record["action"] for record in records] == list(actions)


def test_real_click_capture_contains_released_button_result(qtbot, tmp_path):
    from application_test_lab.demo_gestures import click_widget
    from ui_common.demo_timing import DemoTiming

    host = _show_window(qtbot, FirstWindow, (220, 40, 40))
    button = QPushButton("Change", host)
    button.setGeometry(5, 5, 65, 25)
    button.show()
    execution = _execution(tmp_path, host)
    observer = WindowObservation(execution, pixels=rgba_bytes)
    execution.recording.observation = observer

    def change_color():
        palette = host.palette()
        palette.setColor(QPalette.ColorRole.Window, QColor(30, 210, 80))
        host.setPalette(palette)

    button.clicked.connect(change_color)
    presenter = SimpleNamespace(
        ex=execution, host=host, timing=DemoTiming(), _settle=lambda seconds: seconds,
        cursor=SimpleNamespace(click_pulse=lambda: None, key_pulse=lambda _key: None,
                               intent=lambda *_args, **_kwargs: nullcontext()),
    )
    try:
        list(click_widget(presenter, button, move=lambda _widget: iter((0,))))
    finally:
        observer.close()
    records = _records(observer.root)
    assert len(records) == 1
    assert records[0]["action"] == "click_end"
    assert not button.isDown()
    assert _color(observer.root, records[0]) == (30, 210, 80)


def test_capture_failure_keeps_action_context_without_stale_frame(qtbot, tmp_path, monkeypatch):
    host = _show_window(qtbot, FirstWindow, (50, 140, 200))
    execution = _execution(tmp_path, host)
    observer = WindowObservation(execution, pixels=rgba_bytes)
    root = observer.root

    class ActionClock:
        calls = 0

        @classmethod
        def now(cls, _zone):
            cls.calls += 1
            return datetime(2026, 9, 28, 0, 0, cls.calls, tzinfo=timezone.utc)

    monkeypatch.setattr(window_observation, "datetime", ActionClock)
    first = observer.sample("scene_ready")

    def fail_capture(_window):
        raise RuntimeError("capture failed")

    monkeypatch.setattr(observer, "_image", fail_capture)
    observer.on_event("click_end", {"target": "modelCombo", "step": "confirm-model"})
    with pytest.raises(RuntimeError, match="capture failed"):
        observer.close()

    records = _records(root)
    failed = records[-1]
    assert [record["action_id"] for record in records] == [1, 2]
    assert ActionClock.calls == 2
    assert failed["captured_at"] == "2026-09-28T00:00:02+00:00"
    assert failed["state"] == "unavailable"
    assert failed["error"] == "RuntimeError: capture failed"
    assert failed["action"] == "click_end"
    assert failed["action_details"] == {"target": "modelCombo", "step": "confirm-model"}
    assert failed["scenario_id"] == execution.scenario_id
    assert failed["step"] == "confirm-model"
    assert failed["speech_text"] == "The model chooser is open" and failed["audio_busy"]
    assert failed["expected_host"] == "FirstWindow"
    assert "file" not in failed and "popup_file" not in failed
    assert (root / first["file"]).is_file()
    assert json.loads((root / "latest.json").read_text("utf-8")) == failed


def test_between_scene_action_does_not_inherit_previous_narration(qtbot, tmp_path):
    host = _show_window(qtbot, FirstWindow, (50, 140, 200))
    execution = _execution(tmp_path, host)
    execution.recording._trace_step = None
    execution.demo_narration.busy = False
    observer = WindowObservation(execution, pixels=rgba_bytes)
    try:
        observer.on_event("select", {"target": "interactionProfile"})
    finally:
        observer.close()
    record, = _records(observer.root)
    assert record["state"] == "captured"
    assert record["phase"] == "between_scenes" and record["step"] is None
    assert record["speech_text"] == "" and not record["audio_busy"]
    assert (observer.root / record["file"]).is_file()


def test_menu_as_demo_host_captures_popup_instead_of_parent(qtbot, tmp_path):
    from PySide6.QtCore import QPoint
    from PySide6.QtWidgets import QMenu

    parent = _show_window(qtbot, FirstWindow, (50, 140, 200))
    menu = QMenu(parent)
    menu.addAction("История изменений")
    menu.popup(parent.mapToGlobal(QPoint(5, 5)))
    qtbot.waitUntil(menu.isVisible)
    execution = _execution(tmp_path, menu)
    observer = WindowObservation(execution, pixels=rgba_bytes)
    try:
        record = observer.sample("step_end")
    finally:
        observer.close()
        menu.close()
    assert record["host"] == "QMenu" and record["host_matches_expected"]
    assert record["state"] == "captured" and "popup_file" not in record
    image = QImage(str(observer.root / record["file"]))
    assert image.width() == round(menu.width() * menu.devicePixelRatioF())
    assert image.height() == round(menu.height() * menu.devicePixelRatioF())
