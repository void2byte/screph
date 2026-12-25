"""Journal tests use owned fake transports only; no live input or capture."""

import json
import re
import sys
import threading

import pytest

from screph_input import observation_events as events
from screph_input import actuation
from screph_input.input_devices import actions
from screph_input.input_devices.errors import InputCancelled, InputEmulationError
from tests.input_safety_test_support import isolated_input_safety
from tests.test_automation_input_actions import input_owner, fast_typing


@pytest.fixture
def journal(monkeypatch, tmp_path):
    monkeypatch.setattr(events, "_journal", None)
    monkeypatch.setattr(events, "_configuration_error", None)
    monkeypatch.setenv(events.ENVIRONMENT_VARIABLE, str(tmp_path))
    yield tmp_path
    events._close_journal()


def read_events():
    events._close_journal()
    status = events.journal_status()
    assert status["pending"] == 0 and not status["writer_alive"]
    with open(status["path"], encoding="utf-8") as stream:
        return [json.loads(line) for line in stream]


def test_foreground_is_stamped_after_admission_and_guard_and_before_send(input_owner, monkeypatch, journal):
    owner, device, _ = input_owner
    fast_typing(monkeypatch, owner, device)
    foreground = [1, 2, 3]
    monkeypatch.setattr(actions.desktop, "foreground_identity", lambda: tuple(foreground))

    def guard():
        assert device.opened
        foreground[:] = [100, 200, 300]

    original = device.key_press_with_delay

    def send(key, delay):
        assert owner._observation.first_dispatch["window"] == {"hwnd": 100, "pid": 200}
        original(key, delay)
        foreground[:] = [400, 500, 600]

    monkeypatch.setattr(device, "key_press_with_delay", send)
    owner.press_key("A", before_dispatch=guard)
    row, = read_events()
    assert row["action"] == "key" and row["status"] == "returned"
    assert row["window"] == {"hwnd": 100, "pid": 200}
    assert row["after_window"] == {"hwnd": 400, "pid": 500}
    assert row["completed_monotonic_ns"] >= row["monotonic_ns"]
    assert row["dispatch_count"] == 1
    assert row["window_scope_changed"] is False
    assert row["schema_version"] == 1
    assert len(row["event_id"]) == 32
    assert row["producer_created_at"] == events._producer_created_at()
    if sys.platform == "win32":
        assert isinstance(row["producer_created_at"], int) and row["producer_created_at"] > 0
    assert re.fullmatch(r"input-[0-9]+-[0-9a-f]{32}\.jsonl", events._journal.path.name)


@pytest.mark.parametrize("name,invoke", [
    ("click", lambda owner: owner.click_in_area((0, 0, 1, 1), move=False, clicks=2)),
    ("move", lambda owner: owner.move_to_area((10, 20, 1, 1))),
    ("move", lambda owner: owner.move_relative(10, 20)),
    ("key", lambda owner: owner.press_key("A")),
    ("hotkey", lambda owner: owner.press_hotkey("CTRL", "A")),
    ("text", lambda owner: owner.type_text("private-42")),
    ("drag", lambda owner: owner.drag_from_to((0, 0, 1, 1), (10, 20, 1, 1))),
    ("scroll", lambda owner: owner.scroll(2)),
])
def test_one_event_per_public_action_without_arguments(input_owner, monkeypatch, journal, name, invoke):
    owner, device, _ = input_owner
    fast_typing(monkeypatch, owner, device)
    result = invoke(owner)
    row, = read_events()
    assert row["action"] == name and row["status"] == "returned"
    assert row["dispatch_count"] >= 1
    assert row["last_dispatch"]["monotonic_ns"] >= row["monotonic_ns"]
    serialized = json.dumps(row)
    assert "private-42" not in serialized and '"key":' not in serialized
    assert "arguments" not in row and "error" not in row
    if name == "click":
        assert result == (0, 0) and row["dispatch_count"] == 2
    if name == "text":
        assert row["dispatch_count"] == len("private-42")


@pytest.mark.parametrize("error_type", [InputEmulationError, InputCancelled, KeyboardInterrupt])
def test_dispatch_failure_preserves_original_error_and_closes_owner(input_owner, monkeypatch, journal, error_type):
    owner, device, _ = input_owner
    fast_typing(monkeypatch, owner, device)
    error = error_type("private device error")

    def fail(*_args):
        raise error

    monkeypatch.setattr(device, "key_press_with_delay", fail)
    with pytest.raises(error_type) as caught:
        owner.press_key("A")
    assert caught.value is error and owner._cancel.is_set()
    row, = read_events()
    assert row["status"] == "failed"
    assert "private device error" not in json.dumps(row)


def test_grouped_text_retains_first_and_last_dispatch_windows(input_owner, monkeypatch, journal):
    owner, device, _ = input_owner
    fast_typing(monkeypatch, owner, device)
    foreground = [1, 2, 3]
    monkeypatch.setattr(actions.desktop, "foreground_identity", lambda: tuple(foreground))

    def guard():
        foreground[0] += 10
        foreground[1] += 10

    owner.type_text("abc", before_dispatch=guard)
    row, = read_events()
    assert row["dispatch_count"] == 3
    assert row["window"] == {"hwnd": 11, "pid": 12}
    assert row["last_dispatch"]["window"] == {"hwnd": 31, "pid": 32}
    assert row["after_window"] == row["last_dispatch"]["window"]


@pytest.mark.parametrize("middle", [{"hwnd": 300, "pid": 400}, None])
def test_grouped_text_tracks_transient_window_change_even_after_return(input_owner, monkeypatch, journal, middle):
    owner, device, _ = input_owner
    fast_typing(monkeypatch, owner, device)
    game = {"hwnd": 100, "pid": 200}
    windows = iter((game, middle, game))
    foreground = [game]
    monkeypatch.setattr(events, "_window", lambda: foreground[0])

    def guard():
        foreground[0] = next(windows)

    owner.type_text("abc", before_dispatch=guard)
    row, = read_events()
    assert row["dispatch_count"] == 3
    assert row["window"] == row["last_dispatch"]["window"] == game
    assert row["window_scope_changed"] is True


def test_guard_veto_and_noop_do_not_emit_dispatch(input_owner, monkeypatch, journal):
    owner, device, _ = input_owner
    fast_typing(monkeypatch, owner, device)
    owner.type_text("")
    owner.scroll(0)
    owner.get_cursor_position()
    owner.set_global_typing_speed_factor(1)
    recorder = actuation.RecordingGuiActuator()
    recorder.press_key("A", 0)

    def veto():
        raise RuntimeError("stale target")

    with pytest.raises(RuntimeError, match="stale target"):
        owner.press_key("A", before_dispatch=veto)
    events._close_journal()
    assert not list(journal.glob("input-*.jsonl"))


def test_disabled_journal_never_reads_foreground_for_telemetry(input_owner, monkeypatch, journal):
    owner, device, _ = input_owner
    fast_typing(monkeypatch, owner, device)
    monkeypatch.delenv(events.ENVIRONMENT_VARIABLE)
    monkeypatch.setattr(events, "_window", lambda: pytest.fail("disabled telemetry read foreground"))
    owner.move_to(10, 20)
    assert not events.journal_status()["enabled"]
    assert not list(journal.iterdir())


def test_observer_failure_cannot_turn_sent_input_into_failure(input_owner, monkeypatch, journal):
    owner, device, _ = input_owner
    fast_typing(monkeypatch, owner, device)

    def fail_window():
        raise OSError("foreground unavailable")

    monkeypatch.setattr(events, "_window", fail_window)
    assert owner.move_to_area((10, 20, 1, 1)) == (10, 20)
    row, = read_events()
    assert row["window"] is None and row["after_window"] is None
    assert row["window_read_errors"] == 2 and not owner._cancel.is_set()


def test_writer_failure_is_visible_and_cannot_turn_sent_input_into_failure(input_owner, monkeypatch, journal, caplog):
    owner, device, _ = input_owner
    fast_typing(monkeypatch, owner, device)

    def fail_write(self, event):
        raise OSError("disk unavailable")

    monkeypatch.setattr(events._Journal, "_write", fail_write)
    assert owner.move_to_area((10, 20, 1, 1)) == (10, 20)
    events._close_journal()
    assert events.journal_status()["write_errors"] == 1
    assert "observation is incomplete" in caplog.text
    assert not owner._cancel.is_set()


def test_saturated_queue_drops_telemetry_without_blocking_input(input_owner, monkeypatch, journal, caplog):
    owner, device, _ = input_owner
    fast_typing(monkeypatch, owner, device)
    entered, release = threading.Event(), threading.Event()
    original = events._Journal._write

    def blocked_write(self, event):
        entered.set()
        assert release.wait(5)
        original(self, event)

    monkeypatch.setattr(events, "_QUEUE_LIMIT", 1)
    monkeypatch.setattr(events._Journal, "_write", blocked_write)
    try:
        owner.move_to(10, 20)
        assert entered.wait(1)
        owner.move_to(20, 30)
        owner.move_to(30, 40)
        assert device.cursor == (30, 40)
        assert events.journal_status()["dropped"] == 1
    finally:
        release.set()
    assert len(read_events()) == 2
    assert "observation is incomplete" in caplog.text
    assert not owner._cancel.is_set()


def test_disk_budget_disables_journal_without_deleting_log_or_affecting_input(input_owner, monkeypatch, journal, caplog):
    owner, device, _ = input_owner
    fast_typing(monkeypatch, owner, device)
    monkeypatch.setattr(events, "MAX_JOURNAL_BYTES", 1)
    owner.move_to(10, 20)
    assert read_events() == []
    owner.move_to(20, 30)
    status = events.journal_status()
    assert status["budget_exhausted"] and status["dropped"] == 2
    assert status["write_errors"] == 0 and status["bytes_written"] <= status["max_bytes"] == 1
    assert events._journal.path.exists() and events._journal.path.stat().st_size <= 1
    assert device.cursor == (20, 30) and not owner._cancel.is_set()
    assert "disk budget exhausted" in caplog.text


@pytest.mark.parametrize("directory", ["relative-folder", "missing"])
def test_invalid_opt_in_does_not_create_directories(input_owner, monkeypatch, journal, directory):
    owner, device, _ = input_owner
    fast_typing(monkeypatch, owner, device)
    value = str(journal / directory) if directory == "missing" else directory
    monkeypatch.setenv(events.ENVIRONMENT_VARIABLE, value)
    owner.move_to(10, 20)
    assert events.journal_status() == {"enabled": False,
                                     "configuration_error": "directory_must_exist_and_be_absolute"}
    assert not list(journal.iterdir())
