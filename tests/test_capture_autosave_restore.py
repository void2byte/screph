"""Project-bound durable captured timeline contracts."""
from copy import deepcopy
from pathlib import Path
from threading import Event
import json
import shutil

import pytest
from PySide6.QtGui import QColor, QPixmap

from screen_selector.capture.domain.frame_manager import FrameManager
from screen_selector.capture.domain.project_timeline_state import (
    ProjectTimelineStateError, build_project_timeline_state,
    prepare_project_timeline_state, project_timeline_state_path,
    read_project_timeline_state, write_project_timeline_state,
)
from screen_selector.capture.domain.recorded_timeline_persistence import verify_recorded_files


def frame(color="red"):
    image = QPixmap(8, 8)
    image.fill(QColor(color))
    return image


def snapshot(manager):
    recorded, barrier = manager.recorded_timeline_snapshot()
    return build_project_timeline_state(kind="recorded", sources=[], clips=[],
        frame_count=manager.get_frame_count(), current_frame=manager.current_frame,
        timeline_id=manager.timeline_id, timeline_revision=manager.timeline_revision,
        recorded=recorded, recorded_wait_handle=barrier)


def manager_with_frames(qapp, tmp_path):
    manager = FrameManager()
    manager.configure_storage(output_dir=tmp_path / "source")
    manager.add_frame(frame("red"), {"capture_origin": {"x": -20}, "action_id": "a1"})
    manager.add_frame(frame("blue"), {"capture_provenance": "explicit"})
    manager.current_frame = 0
    return manager


def test_snapshot_roundtrip_retains_exact_identity_metadata_timestamps_and_sidecars(qapp, tmp_path):
    manager = manager_with_frames(qapp, tmp_path)
    manager.flush_storage()
    (manager.storage_directory / "action_events.jsonl").write_text('{"action_id":"a1"}\n', encoding="utf-8")
    nested = manager.storage_directory / "automation_context" / "raw"
    nested.mkdir(parents=True)
    (nested / "events.jsonl").write_text('{"event":"one"}\n', encoding="utf-8")
    expected = manager.timeline_mapping_service().resolve_placement(0).to_dict()
    state = snapshot(manager)
    times = tuple(manager.frame_timestamps)
    project = tmp_path / "project" / "main.json"
    write_project_timeline_state(project, state)
    manager.clear_frames()
    manager.cleanup_storage()
    shutil.rmtree(tmp_path / "source")
    loaded = read_project_timeline_state(project)
    verify_recorded_files(loaded.recorded)
    restored = FrameManager()
    restored.restore_recorded_timeline(loaded)
    assert restored.timeline_mapping_service().resolve_placement(0).to_dict() == expected
    assert restored.frame_timestamps == list(times)
    assert restored.get_frame_metadata(0) == {"capture_origin": {"x": -20}, "action_id": "a1"}
    assert restored.get_frame(0).toImage().pixelColor(0, 0) == QColor("red")
    assert any(Path(item["path"]).read_text() == '{"event":"one"}\n' for item in loaded.recorded["sidecars"])
    restored.cleanup_storage()


def test_snapshot_retains_pending_entries_through_clear_and_new_frames(qapp, tmp_path, monkeypatch):
    manager = FrameManager()
    manager.configure_storage(output_dir=tmp_path / "source")
    admitted, release = Event(), Event()
    original = manager._frame_store._write
    def delayed(entry):
        admitted.set()
        assert release.wait(5)
        return original(entry)
    monkeypatch.setattr(manager._frame_store, "_write", delayed)
    manager.add_frame(frame("green"))
    assert admitted.wait(5)
    frozen = deepcopy(snapshot(manager))
    manager.clear_frames()
    manager.add_frame(frame("blue"))
    release.set()
    project = tmp_path / "project.json"
    write_project_timeline_state(project, frozen)
    loaded = read_project_timeline_state(project)
    assert loaded.frame_count == 1
    assert QPixmap(loaded.recorded["frames"][0]["path"]).toImage().pixelColor(0, 0) == QColor("green")
    manager.flush_storage()
    manager.cleanup_storage()


def test_unchanged_save_reuses_verified_assets_and_survives_project_copy(qapp, tmp_path):
    manager = manager_with_frames(qapp, tmp_path)
    project = tmp_path / "project" / "main.json"
    state = snapshot(manager)
    prepared = prepare_project_timeline_state(project, state)
    write_project_timeline_state(project, prepared)
    first = read_project_timeline_state(project)
    write_project_timeline_state(project, snapshot(manager))
    second = read_project_timeline_state(project)
    assert first.recorded == second.recorded
    assert len(list((project.parent / "main.timeline-assets").iterdir())) == 1
    moved = tmp_path / "copy"
    shutil.copytree(project.parent, moved)
    project_timeline_state_path(moved / "main.json").rename(project_timeline_state_path(moved / "renamed.json"))
    shutil.rmtree(project.parent)
    loaded = read_project_timeline_state(moved / "renamed.json")
    verify_recorded_files(loaded.recorded)
    manager.flush_storage()
    manager.cleanup_storage()


def test_explicit_empty_does_not_resurrect_previous_frames(qapp, tmp_path):
    manager = manager_with_frames(qapp, tmp_path)
    project = tmp_path / "project.json"
    write_project_timeline_state(project, snapshot(manager))
    manager.clear_frames()
    empty = build_project_timeline_state(kind="empty", sources=[], clips=[], frame_count=0,
        current_frame=0, timeline_id=manager.timeline_id, timeline_revision=manager.timeline_revision)
    write_project_timeline_state(project, empty)
    loaded = read_project_timeline_state(project)
    assert loaded.kind == "empty" and loaded.frame_count == 0
    manager.cleanup_storage()


@pytest.mark.parametrize("corruption", ["digest", "escape", "identity", "missing"])
def test_corrupted_recorded_project_rejected(qapp, tmp_path, corruption):
    manager = manager_with_frames(qapp, tmp_path)
    project = tmp_path / "project.json"
    write_project_timeline_state(project, snapshot(manager))
    sidecar = project_timeline_state_path(project)
    payload = json.loads(sidecar.read_text(encoding="utf-8"))
    first = payload["recorded"]["frames"][0]
    if corruption == "digest":
        first["sha256"] = "0" * 64
    elif corruption == "escape":
        first["path"] = "../outside.png"
    elif corruption == "identity":
        first["source_frame_ref"]["asset_id"] = "other"
    else:
        (project.parent / first["path"]).unlink()
    sidecar.write_text(json.dumps(payload), encoding="utf-8")
    with pytest.raises(ProjectTimelineStateError):
        loaded = read_project_timeline_state(project)
        verify_recorded_files(loaded.recorded)
    manager.cleanup_storage()


def test_recorded_manifest_rejects_linked_asset_directory(qapp, tmp_path):
    manager = manager_with_frames(qapp, tmp_path)
    project = tmp_path / "project" / "main.json"
    write_project_timeline_state(project, snapshot(manager))
    manager.cleanup_storage()
    assets = project.parent / "main.timeline-assets"
    moved = tmp_path / "elsewhere"
    assets.rename(moved)
    try:
        assets.symlink_to(moved, target_is_directory=True)
    except OSError as exc:
        pytest.skip(f"Creating a directory symlink is unavailable: {exc}")
    with pytest.raises(ProjectTimelineStateError, match="link"):
        read_project_timeline_state(project)
