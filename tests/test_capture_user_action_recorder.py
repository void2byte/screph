from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from screen_selector.capture.application.user_action_recorder import (
    UserActionRecorder,
    UserInputSnapshot,
)


@pytest.fixture(autouse=True)
def _qt_application(qapp):
    return qapp


class _FakeInputProvider:
    def __init__(self, snapshots: list[UserInputSnapshot]):
        self.snapshots = snapshots
        self.index = 0

    def snapshot(self) -> UserInputSnapshot:
        snapshot = self.snapshots[min(self.index, len(self.snapshots) - 1)]
        self.index += 1
        return snapshot


def _settings(
    *,
    enabled: bool = True,
    summary_document: bool = True,
    full_document: bool = True,
):
    return SimpleNamespace(
        user_action_logging_settings=SimpleNamespace(
            enabled=enabled,
            summary_document=summary_document,
            full_document=full_document,
        )
    )


def _snapshot(
    x: int,
    y: int,
    *,
    mouse_buttons: set[str] | None = None,
    keys: set[str] | None = None,
) -> UserInputSnapshot:
    return UserInputSnapshot(
        x=x,
        y=y,
        mouse_buttons=frozenset(mouse_buttons or set()),
        keys=frozenset(keys or set()),
    )


def test_user_action_recorder_writes_summary_and_full_documents(tmp_path):
    provider = _FakeInputProvider(
        [
            _snapshot(10, 20),
            _snapshot(15, 25, mouse_buttons={"left"}, keys={"A"}),
            _snapshot(15, 25),
        ]
    )
    recorder = UserActionRecorder(_settings(), input_provider=provider)

    recorder.start(tmp_path)
    recorder._poll()
    recorder._poll()
    paths = recorder.stop(tmp_path)

    assert len(paths) == 2
    summary_path = next(path for path in paths if path.endswith("_summary.json"))
    full_path = next(path for path in paths if path.endswith("_full.json"))

    summary = json.loads(Path(summary_path).read_text(encoding="utf-8"))
    full = json.loads(Path(full_path).read_text(encoding="utf-8"))

    assert summary["json_role"] == "capture_user_actions_summary"
    assert full["json_role"] == "capture_user_actions_full"
    assert summary["includes_mouse_moves"] is False
    assert full["includes_mouse_moves"] is True

    summary_event_types = [event["type"] for event in summary["events"]]
    full_event_types = [event["type"] for event in full["events"]]

    assert "mouse_move" not in summary_event_types
    assert summary_event_types == [
        "mouse_button_down",
        "key_down",
        "mouse_button_up",
        "key_up",
    ]
    assert full_event_types == [
        "mouse_move",
        "mouse_button_down",
        "key_down",
        "mouse_button_up",
        "key_up",
    ]

    for event in summary["events"]:
        assert "time_ms" in event
        assert "time_seconds" in event

    mouse_move = full["events"][0]
    assert mouse_move == {"type": "mouse_move", "x": 15, "y": 25}
    for event in full["events"][1:]:
        assert "time_ms" in event
        assert "time_seconds" in event


def test_user_action_recorder_honors_global_disable(tmp_path):
    provider = _FakeInputProvider([_snapshot(1, 2), _snapshot(3, 4, keys={"A"})])
    recorder = UserActionRecorder(
        _settings(enabled=False),
        input_provider=provider,
    )

    recorder.start(tmp_path)
    recorder._poll()

    assert recorder.stop(tmp_path) == ()
    assert list(tmp_path.iterdir()) == []


def test_user_action_recorder_can_write_only_full_document(tmp_path):
    provider = _FakeInputProvider(
        [
            _snapshot(1, 2),
            _snapshot(3, 4, keys={"Enter"}),
        ]
    )
    recorder = UserActionRecorder(
        _settings(summary_document=False, full_document=True),
        input_provider=provider,
    )

    recorder.start(tmp_path)
    recorder._poll()
    paths = recorder.stop(tmp_path)

    assert len(paths) == 1
    assert paths[0].endswith("_full.json")
    payload = json.loads(Path(paths[0]).read_text(encoding="utf-8"))
    assert [event["type"] for event in payload["events"]] == [
        "mouse_move",
        "key_down",
    ]


def test_duplicate_start_and_same_timestamp_sessions_preserve_logs(monkeypatch, tmp_path):
    from datetime import datetime, timezone
    from screen_selector.capture.application import user_action_recorder as module

    fixed = datetime(2026, 9, 9, tzinfo=timezone.utc)
    monkeypatch.setattr(module, "datetime", SimpleNamespace(now=lambda _tz: fixed))
    provider = _FakeInputProvider([_snapshot(0, 0), _snapshot(0, 0, keys={"A"})])
    recorder = UserActionRecorder(_settings(), input_provider=provider)
    recorder.start(tmp_path)
    recorder._poll()
    recorder.start(tmp_path)
    first = recorder.stop()
    original = {path: Path(path).read_bytes() for path in first}
    assert len(original) == 2
    assert json.loads(next(iter(original.values())))["events"][0]["key"] == "A"
    recorder.start(tmp_path)
    second = recorder.stop()
    assert len(second) == 2 and set(first).isdisjoint(second)
    assert {path: Path(path).read_bytes() for path in first} == original


def test_log_pair_failure_is_retryable_without_losing_events(monkeypatch, tmp_path):
    recorder = UserActionRecorder(
        _settings(), input_provider=_FakeInputProvider([_snapshot(0, 0), _snapshot(0, 0, keys={"A"})])
    )
    original_write = recorder._write_json
    failed = False
    errors = []

    def write(path, payload):
        nonlocal failed
        if path.name.endswith("_full.json") and not failed:
            failed = True
            raise OSError("disk full")
        original_write(path, payload)

    monkeypatch.setattr(recorder, "_write_json", write)
    recorder.error_occurred.connect(errors.append)
    recorder.start(tmp_path)
    recorder._poll()
    assert recorder.stop() == ()
    assert len(errors) == 1 and "disk full" in errors[0]
    assert list(tmp_path.iterdir()) == []

    ended_at = recorder._session_ended_at.isoformat()
    paths = recorder.stop()
    assert len(paths) == 2
    for path in paths:
        payload = json.loads(Path(path).read_text(encoding="utf-8"))
        assert payload["events"][0]["key"] == "A"
        assert payload["session_ended_at"] == ended_at
    assert recorder.stop() == paths


def test_unavailable_action_recording_is_rejected_before_provider_or_timer(qapp, monkeypatch, tmp_path):
    from unittest.mock import Mock
    from screen_selector.capture.application import user_action_recorder as module

    monkeypatch.setattr(module, "supports_action_recording", lambda: False)
    provider_factory = Mock(side_effect=AssertionError("must not load Win32 input"))
    monkeypatch.setattr(module, "Win32InputStateProvider", provider_factory)
    recorder = UserActionRecorder(_settings())
    errors = []
    recorder.error_occurred.connect(errors.append)
    try:
        recorder.start(tmp_path)
        assert not recorder.is_recording and not recorder._timer.isActive()
        provider_factory.assert_not_called()
        assert len(errors) == 1 and "только в Windows" in errors[0]
        assert recorder.stop() == ()
        assert list(tmp_path.iterdir()) == []
    finally:
        recorder.cleanup()
        recorder.deleteLater()


def test_existing_log_is_never_truncated_and_can_be_retried(tmp_path):
    recorder = UserActionRecorder(_settings(), input_provider=_FakeInputProvider([_snapshot(0, 0)]))
    recorder.start(tmp_path)
    existing = tmp_path / f"user_actions_{recorder._session_slug}_summary.json"
    existing.write_bytes(b"previous log")
    assert recorder.stop() == ()
    assert existing.read_bytes() == b"previous log"
    assert list(tmp_path.iterdir()) == [existing]
    existing.unlink()
    assert len(recorder.stop()) == 2


def test_cleanup_saves_active_user_action_session(tmp_path):
    recorder = UserActionRecorder(
        _settings(), input_provider=_FakeInputProvider([_snapshot(0, 0), _snapshot(0, 0, keys={"A"})])
    )
    recorder.start(tmp_path)
    recorder._poll()
    recorder.cleanup()
    assert not recorder.is_recording
    assert len(recorder.last_output_paths) == 2
    payload = json.loads(Path(recorder.last_output_paths[0]).read_text(encoding="utf-8"))
    assert payload["events"][0]["key"] == "A"
