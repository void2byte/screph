from __future__ import annotations

from datetime import datetime
from pathlib import Path
import stat
from types import SimpleNamespace

import pytest

from ai_agent.adapters import capture_artifacts
from ai_agent.adapters.capture import _recording_dir_for_controller
from ai_agent.adapters.capture_artifacts import (
    action_cv_artifacts_payload,
    automation_context_payload,
    materialize_repro_bundle,
    repro_bundle_payload,
)


def _controller(*, action_dir: str, recording_dir: str, last_output: str = ""):
    return SimpleNamespace(
        action_sequence_controller=SimpleNamespace(
            get_recording_output_dir=lambda: action_dir
        ),
        recording_controller=SimpleNamespace(
            get_recording_output_dir=lambda: recording_dir
        ),
        _last_output_path=last_output,
    )


def _recording_with_manifest(tmp_path: Path) -> Path:
    recording_dir = tmp_path / "capture_session"
    recording_dir.mkdir()
    (recording_dir / "manifest.json").write_text("{}", encoding="utf-8")
    return recording_dir


def test_recording_directory_prefers_existing_fallback_over_stale_action_sequence(tmp_path):
    recording_dir = _recording_with_manifest(tmp_path)
    controller = _controller(
        action_dir=str(tmp_path / "stale_action_sequence"),
        recording_dir=str(recording_dir),
    )

    selected = _recording_dir_for_controller(controller)

    assert selected == recording_dir


def test_missing_last_output_path_does_not_select_its_existing_parent(tmp_path):
    (tmp_path / "manifest.json").write_text("{}", encoding="utf-8")
    missing_session = tmp_path / "deleted_capture_session"
    controller = _controller(
        action_dir="",
        recording_dir="",
        last_output=str(missing_session),
    )

    selected = _recording_dir_for_controller(controller)
    payload = repro_bundle_payload(selected, {})

    assert selected == missing_session
    assert payload["available"] is False
    assert payload["error_code"] == "agent.capture.repro_bundle_recording_dir_missing"


def test_automation_context_rejects_invalid_manifest_and_nested_mapping(tmp_path):
    recording_dir = _recording_with_manifest(tmp_path)
    context_dir = recording_dir / "automation_context"
    context_dir.mkdir()
    manifest_path = context_dir / "manifest.json"
    manifest_path.write_text("{broken", encoding="utf-8")

    invalid_json = automation_context_payload(recording_dir)

    assert invalid_json["available"] is False
    assert invalid_json["error_code"] == "agent.capture.automation_context_manifest_invalid"

    manifest_path.write_text('{"event_stream": ["bad"]}', encoding="utf-8")
    invalid_nested = automation_context_payload(recording_dir)

    assert invalid_nested["available"] is False
    assert invalid_nested["error_code"] == "agent.capture.automation_context_manifest_invalid"

    manifest_path.write_text("{}", encoding="utf-8")
    (context_dir / "diagnostics.json").write_text(
        '{"event_count": [], "step_count": "bad"}', encoding="utf-8"
    )
    invalid_counts = automation_context_payload(recording_dir)

    assert invalid_counts["available"] is False
    assert invalid_counts["error_code"] == "agent.capture.automation_context_diagnostics_invalid"


def test_action_cv_rejects_invalid_manifest_and_nested_types(tmp_path):
    recording_dir = _recording_with_manifest(tmp_path)
    action_cv_dir = recording_dir / "action_cv"
    action_cv_dir.mkdir()
    manifest_path = action_cv_dir / "manifest.json"
    manifest_path.write_text("{broken", encoding="utf-8")

    invalid_json = action_cv_artifacts_payload(recording_dir)

    assert invalid_json["available"] is False
    assert invalid_json["error_code"] == "agent.capture.action_cv_artifacts_manifest_invalid"

    manifest_path.write_text('{"artifacts": [], "stats": {}, "diagnostics": {}}', encoding="utf-8")
    invalid_nested = action_cv_artifacts_payload(recording_dir)

    assert invalid_nested["available"] is False
    assert invalid_nested["error_code"] == "agent.capture.action_cv_artifacts_manifest_invalid"


def test_repro_materialization_allocates_unique_final_dirs_in_one_second(monkeypatch, tmp_path):
    recording_dir = _recording_with_manifest(tmp_path)
    payload = repro_bundle_payload(recording_dir, {"source_type": "screen"})
    assert payload["available"] is True

    class _FrozenDatetime:
        @classmethod
        def now(cls):
            return datetime(2026, 9, 10, 12, 0, 0)

    monkeypatch.setattr(capture_artifacts, "datetime", _FrozenDatetime)

    first = materialize_repro_bundle(
        recording_dir=recording_dir,
        bundle_payload=payload,
        capture_state={"source_type": "screen"},
    )
    second = materialize_repro_bundle(
        recording_dir=recording_dir,
        bundle_payload=payload,
        capture_state={"source_type": "screen"},
    )

    assert Path(first["bundle_dir"]).is_dir()
    assert Path(second["bundle_dir"]).is_dir()
    assert first["bundle_dir"] != second["bundle_dir"]
    assert Path(second["bundle_dir"]).name.endswith("_2")


def test_repro_materialization_cleans_staging_after_manifest_write_failure(monkeypatch, tmp_path):
    recording_dir = _recording_with_manifest(tmp_path)
    payload = repro_bundle_payload(recording_dir, {"source_type": "screen"})
    assert payload["available"] is True

    monkeypatch.setattr(
        capture_artifacts,
        "_write_repro_manifest",
        lambda *args, **kwargs: (_ for _ in ()).throw(OSError("write failed")),
    )

    with pytest.raises(OSError, match="write failed"):
        materialize_repro_bundle(
            recording_dir=recording_dir,
            bundle_payload=payload,
            capture_state={"source_type": "screen"},
        )

    assert not list(recording_dir.glob("agent_repro_bundle_*"))
    assert not list(recording_dir.glob(".agent_repro_bundle_*.staging-*"))


@pytest.mark.parametrize("winerror", [5, 32])
def test_repro_materialization_retries_transient_windows_publication_denial(monkeypatch, tmp_path, winerror):
    recording_dir = _recording_with_manifest(tmp_path)
    payload = repro_bundle_payload(recording_dir, {"source_type": "screen"})
    original_rename = Path.rename
    attempts, delays = [], []

    def rename(source, destination):
        attempts.append((source, destination))
        if len(attempts) == 1:
            error = PermissionError("temporary reader denies delete sharing")
            error.winerror = winerror
            raise error
        return original_rename(source, destination)

    monkeypatch.setattr(Path, "rename", rename)
    monkeypatch.setattr(capture_artifacts.time, "sleep", delays.append)
    receipt = materialize_repro_bundle(recording_dir=recording_dir, bundle_payload=payload,
                                      capture_state={"source_type": "screen"})
    assert len(attempts) == 2 and attempts[0] == attempts[1]
    assert delays == [.02]
    assert (Path(receipt["bundle_dir"]) / "agent_repro_bundle_manifest.json").is_file()
    assert not list(recording_dir.glob(".agent_repro_bundle_*.staging-*"))


@pytest.mark.parametrize("winerror, expected_attempts", [(5, 11), (32, 11), (None, 1)])
def test_repro_materialization_permanent_denial_remains_failure_and_cleans_staging(
    monkeypatch, tmp_path, winerror, expected_attempts
):
    recording_dir = _recording_with_manifest(tmp_path)
    payload = repro_bundle_payload(recording_dir, {})
    attempts, delays = [], []

    def deny(source, destination):
        attempts.append((source, destination))
        error = PermissionError("publication denied")
        if winerror is not None:
            error.winerror = winerror
        raise error

    monkeypatch.setattr(Path, "rename", deny)
    monkeypatch.setattr(capture_artifacts.time, "sleep", delays.append)
    with pytest.raises(PermissionError, match="publication denied"):
        materialize_repro_bundle(recording_dir=recording_dir, bundle_payload=payload, capture_state={})
    assert len(attempts) == expected_attempts
    assert len(delays) == expected_attempts - 1
    assert not list(recording_dir.glob("agent_repro_bundle_*"))
    assert not list(recording_dir.glob(".agent_repro_bundle_*.staging-*"))


def test_repro_retry_never_removes_replacement_staging_directory(monkeypatch, tmp_path):
    recording_dir = _recording_with_manifest(tmp_path)
    payload = repro_bundle_payload(recording_dir, {})
    original_rename = Path.rename
    replacements = []

    def replaced(source, destination):
        original_rename(source, source.with_name("original-staging"))
        source.mkdir()
        (source / "other-owner.txt").write_text("preserve", encoding="utf-8")
        replacements.append(source)
        error = PermissionError("temporary Windows denial")
        error.winerror = 32
        raise error

    monkeypatch.setattr(Path, "rename", replaced)
    monkeypatch.setattr(capture_artifacts.time, "sleep", lambda _delay: None)
    with pytest.raises(RuntimeError, match="staging cleanup failed"):
        materialize_repro_bundle(recording_dir=recording_dir, bundle_payload=payload, capture_state={})
    assert len(replacements) == 1
    assert (replacements[0] / "other-owner.txt").read_text(encoding="utf-8") == "preserve"
    assert not list(recording_dir.glob("agent_repro_bundle_*"))


def test_repro_retry_preserves_a_destination_published_by_another_owner(monkeypatch, tmp_path):
    recording_dir = _recording_with_manifest(tmp_path)
    payload = repro_bundle_payload(recording_dir, {})
    targets = []

    def occupied(source, destination):
        destination.mkdir()
        (destination / "other-owner.txt").write_text("preserve", encoding="utf-8")
        targets.append(destination)
        error = PermissionError("temporary Windows denial")
        error.winerror = 5
        raise error

    monkeypatch.setattr(Path, "rename", occupied)
    monkeypatch.setattr(capture_artifacts.time, "sleep", lambda _delay: None)
    with pytest.raises(FileExistsError, match="destination already exists"):
        materialize_repro_bundle(recording_dir=recording_dir, bundle_payload=payload, capture_state={})
    assert len(targets) == 1
    assert (targets[0] / "other-owner.txt").read_text(encoding="utf-8") == "preserve"
    assert not list(recording_dir.glob(".agent_repro_bundle_*.staging-*"))


def test_repro_retry_never_publishes_or_cleans_a_replaced_root(monkeypatch, tmp_path):
    recording_dir = _recording_with_manifest(tmp_path)
    payload = repro_bundle_payload(recording_dir, {})
    original_rename = Path.rename
    replacements = []

    def root_replaced(source, destination):
        original_rename(recording_dir, recording_dir.with_name("original-root"))
        recording_dir.mkdir()
        source.mkdir()
        (source / "other-owner.txt").write_text("preserve", encoding="utf-8")
        replacements.append(source)
        error = PermissionError("temporary Windows denial")
        error.winerror = 32
        raise error

    monkeypatch.setattr(Path, "rename", root_replaced)
    monkeypatch.setattr(capture_artifacts.time, "sleep", lambda _delay: None)
    with pytest.raises(RuntimeError, match="staging cleanup failed"):
        materialize_repro_bundle(recording_dir=recording_dir, bundle_payload=payload, capture_state={})
    assert len(replacements) == 1
    assert (replacements[0] / "other-owner.txt").read_text(encoding="utf-8") == "preserve"
    assert not list(recording_dir.glob("agent_repro_bundle_*"))


def test_repro_payload_reports_a_nonexistent_recording_directory_precisely(tmp_path):
    payload = repro_bundle_payload(tmp_path / "missing_session", {})

    assert payload["available"] is False
    assert payload["error_code"] == "agent.capture.repro_bundle_recording_dir_missing"


def test_repro_materialization_cleans_readonly_staging_after_late_copy_failure(
    monkeypatch, tmp_path
):
    recording_dir = _recording_with_manifest(tmp_path)
    manifest_path = recording_dir / "manifest.json"
    action_events_path = recording_dir / "action_events.jsonl"
    action_events_path.write_text('{"event": "later"}\n', encoding="utf-8")
    manifest_path.chmod(stat.S_IREAD)
    payload = repro_bundle_payload(recording_dir, {"source_type": "screen"})
    original_copy2 = capture_artifacts.shutil.copy2
    copied_sources: list[Path] = []

    def fail_after_manifest(source, target, *args, **kwargs):
        copied_sources.append(Path(source))
        if Path(source).name == "action_events.jsonl":
            raise OSError("late copy failed")
        return original_copy2(source, target, *args, **kwargs)

    monkeypatch.setattr(capture_artifacts.shutil, "copy2", fail_after_manifest)
    try:
        with pytest.raises(OSError, match="late copy failed"):
            materialize_repro_bundle(
                recording_dir=recording_dir,
                bundle_payload=payload,
                capture_state={"source_type": "screen"},
            )
    finally:
        manifest_path.chmod(stat.S_IWRITE)

    assert [path.name for path in copied_sources[:2]] == [
        "manifest.json",
        "action_events.jsonl",
    ]
    assert not list(recording_dir.glob("agent_repro_bundle_*"))
    assert not list(recording_dir.glob(".agent_repro_bundle_*.staging-*"))


def test_repro_materialization_rejects_nested_link_before_publishing(monkeypatch, tmp_path):
    recording_dir = _recording_with_manifest(tmp_path)
    action_cv_dir = recording_dir / "action_cv"
    action_cv_dir.mkdir()
    (action_cv_dir / "copied_before_link.json").write_text("{}", encoding="utf-8")
    nested_link = action_cv_dir / "nested_link.json"
    nested_link.write_text("simulated link", encoding="utf-8")
    payload = repro_bundle_payload(recording_dir, {"source_type": "screen"})
    original_is_link = capture_artifacts._is_link_or_junction
    monkeypatch.setattr(
        capture_artifacts,
        "_is_link_or_junction",
        lambda path: Path(path) == nested_link or original_is_link(Path(path)),
    )

    with pytest.raises(ValueError, match="tree contains a link"):
        materialize_repro_bundle(
            recording_dir=recording_dir,
            bundle_payload=payload,
            capture_state={"source_type": "screen"},
        )

    assert not list(recording_dir.glob("agent_repro_bundle_*"))
    assert not list(recording_dir.glob(".agent_repro_bundle_*.staging-*"))


def test_repro_materialization_rejects_root_or_unknown_artifact_paths(tmp_path):
    recording_dir = _recording_with_manifest(tmp_path)
    root_payload = {
        "artifacts": [
            {"key": "action_cv", "path": str(recording_dir), "type": "dir"},
        ]
    }
    unknown_payload = {
        "artifacts": [
            {"key": "unknown", "path": str(recording_dir / "manifest.json"), "type": "file"},
        ]
    }

    for payload in (root_payload, unknown_payload):
        with pytest.raises(ValueError):
            materialize_repro_bundle(
                recording_dir=recording_dir,
                bundle_payload=payload,
                capture_state={"source_type": "screen"},
            )

    assert not list(recording_dir.glob("agent_repro_bundle_*"))
    assert not list(recording_dir.glob(".agent_repro_bundle_*.staging-*"))
