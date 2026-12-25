"""Rejected incomplete durable publication must retain the old project sidecar."""
import json
import pytest
from PySide6.QtGui import QColor, QPixmap
from screen_selector.capture.domain.frame_manager import FrameManager
from screen_selector.capture.domain.project_timeline_state import ProjectTimelineStateError, build_project_timeline_state, write_project_timeline_state, project_timeline_state_path


def test_failed_frame_write_does_not_replace_previous_manifest(qapp, tmp_path, monkeypatch):
    project = tmp_path / "project.json"
    empty = build_project_timeline_state(sources=[], clips=[], kind="empty", frame_count=0, current_frame=0)
    write_project_timeline_state(project, empty)
    before = project_timeline_state_path(project).read_bytes()
    manager = FrameManager()
    manager.configure_storage(output_dir=tmp_path / "source")
    def fail(_entry):
        raise OSError("disk failure")
    monkeypatch.setattr(manager._frame_store, "_write", fail)
    image = QPixmap(8, 8)
    image.fill(QColor("red"))
    manager.add_frame(image)
    payload, barrier = manager.recorded_timeline_snapshot()
    state = build_project_timeline_state(sources=[], clips=[], kind="recorded", frame_count=1,
        current_frame=0, recorded=payload, recorded_wait_handle=barrier)
    with pytest.raises(ProjectTimelineStateError, match="disk failure"):
        write_project_timeline_state(project, state)
    assert project_timeline_state_path(project).read_bytes() == before
    assert not list(tmp_path.glob("*.timeline-assets"))
    manager.cleanup_storage()
