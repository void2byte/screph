from __future__ import annotations

import json
import os
import time
from collections import Counter
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication

from screph_input.settings import (
    ARDUINO_CONNECTION_MODE_HID,
    ARDUINO_CONNECTION_MODE_SERIAL,
    default_input_emulation_settings,
)
from automation_runtime.manager_gui.gui_automation.InputEmulationLibrary.test_window.input_emulation_lab import (
    InputEmulationLabWindow,
    JsonlSessionLog,
    build_diagnostic_report,
)


class FakeEmulator:
    def __init__(self) -> None:
        self.mode = ARDUINO_CONNECTION_MODE_HID
        self.initialize_calls = 0
        self.cleanup_calls = 0
        self.stop_calls = 0
        self.typed: list[str] = []
        self.cursor = (0, 0)

    def set_connection_mode(self, mode: str) -> None:
        self.mode = mode

    def initialize(self) -> bool:
        self.initialize_calls += 1
        return True

    def cleanup(self) -> None:
        self.cleanup_calls += 1

    def stop_input(self) -> bool:
        self.stop_calls += 1
        return True

    def move_to(self, x: int, y: int) -> bool:
        self.cursor = (x, y)
        return True

    def get_cursor_position(self) -> tuple[int, int]:
        return self.cursor

    def mouse_press(self, _button: str) -> bool:
        return True

    def mouse_release(self, _button: str) -> bool:
        return True

    def scroll(self, _vertical: int, _horizontal: int) -> bool:
        return True

    def validate_text(self, text: str) -> None:
        text.encode("ascii")

    def key_press_with_delay(self, key: str, _delay_ms: int) -> bool:
        self.typed.append(key)
        return True


def _app() -> QApplication:
    return QApplication.instance() or QApplication([])


def _process_until(predicate, timeout: float = 2.0) -> None:
    deadline = time.monotonic() + timeout
    app = _app()
    while not predicate() and time.monotonic() < deadline:
        app.processEvents()
        time.sleep(0.01)
    app.processEvents()
    assert predicate()


def test_jsonl_session_log_flushes_structured_records(tmp_path: Path) -> None:
    path = tmp_path / "session.jsonl"
    session = JsonlSessionLog(path)
    record = session.write("info", "probe", value=3)
    session.close()

    persisted = json.loads(path.read_text(encoding="utf-8"))
    assert persisted["session_id"] == record["session_id"]
    assert persisted["level"] == "INFO"
    assert persisted["event"] == "probe"
    assert persisted["details"] == {"value": 3}


def test_diagnostic_report_is_bounded_and_contains_counts(tmp_path: Path) -> None:
    report = json.loads(
        build_diagnostic_report(
            session_id="session-1",
            log_path=tmp_path / "session.jsonl",
            mode="hid",
            device_summary="VID 2341",
            event_counts=Counter({"mouse_press": 2}),
            visible_log="\n".join(f"line-{index}" for index in range(130)),
        )
    )

    assert report["connection_mode"] == "hid"
    assert report["event_counts"] == {"mouse_press": 2}
    assert len(report["recent_log"]) == 100
    assert report["recent_log"][0] == "line-30"


def test_window_is_guarded_logs_events_and_switches_mode(tmp_path: Path) -> None:
    _app()
    settings = default_input_emulation_settings()
    settings.update({"connection_mode": ARDUINO_CONNECTION_MODE_SERIAL, "port": "COM7"})
    fake = FakeEmulator()
    log_path = tmp_path / "lab.jsonl"
    window = InputEmulationLabWindow(log_path, emulator=fake, settings=settings)

    assert window.current_mode() == ARDUINO_CONNECTION_MODE_SERIAL
    assert fake.mode == ARDUINO_CONNECTION_MODE_SERIAL
    assert "COM7" in window.device_label.text()
    assert not window.move_button.isEnabled()

    window.arm_checkbox.setChecked(True)
    assert window.move_button.isEnabled()
    window.target.event_captured.emit("mouse_press", {"target": "mousePad"})
    assert window.event_counts["mouse_press"] == 1

    window.close()
    _app().processEvents()
    records = [
        json.loads(line) for line in log_path.read_text(encoding="utf-8").splitlines()
    ]
    events = [record["event"] for record in records]
    assert "session_started" in events
    assert "mouse_press" in events
    assert "session_stopping" in events
    assert fake.stop_calls == 1
    assert fake.cleanup_calls == 1


def test_connect_and_keyboard_actions_run_without_blocking_gui(tmp_path: Path) -> None:
    _app()
    fake = FakeEmulator()
    window = InputEmulationLabWindow(
        tmp_path / "lab.jsonl",
        emulator=fake,
        settings=default_input_emulation_settings(),
    )
    window.show()

    window._connect_device()
    _process_until(lambda: not window._workers)
    assert fake.initialize_calls == 1
    assert window._connected

    window.arm_checkbox.setChecked(True)
    window.test_text.setText("abc 123")
    window._type_test()
    _process_until(lambda: fake.typed == list("abc 123") and not window._workers)
    assert window.status_label.text().endswith("HID")

    window.close()
    _app().processEvents()
