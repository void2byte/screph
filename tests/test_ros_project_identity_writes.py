"""Real project writer and synthetic GUI scheduling; no ROS process or SDK."""
import json
from pathlib import Path
import threading
from types import SimpleNamespace

import pytest

from ros_integration import project_input
from ros_integration.node_input import topic_input
from ros_integration.settings_schema import RosConfig
from ros_integration.ui.subjects import SavedProjectSelection
from tests.test_ros_integration_ui import make_dialog


def _project(path, identity="project_A"):
    path.write_text(json.dumps({"json_role": "canonical_project",
                               "project_info": {"project_id": identity}}), encoding="utf-8")
    return path


def _owner(path):
    class Owner:
        pass
    owner = Owner()
    owner._project_generation = 1
    owner.current_project_file_path = str(path)
    owner.data_manager = SimpleNamespace(current_project_id="project_A")
    return owner


def test_durable_writer_rejects_replaced_path_and_preserves_original_sidecar(tmp_path):
    path = _project(tmp_path / "project.json")
    project_input.write_project_input(path, topic_input("/original"), expected_project_id="project_A")
    sidecar = path.parent / project_input.REF
    original = sidecar.read_bytes()
    _project(path, "project_B")
    with pytest.raises(ValueError, match="project changed"):
        project_input.write_project_input(path, topic_input("/A/input"), expected_project_id="project_A")
    assert sidecar.read_bytes() == original


def test_durable_writer_rechecks_identity_immediately_before_publication(tmp_path, monkeypatch):
    path = _project(tmp_path / "project.json")
    fsync = project_input.os.fsync

    def replace_after_fsync(fd):
        fsync(fd)
        _project(path, "project_B")

    monkeypatch.setattr(project_input.os, "fsync", replace_after_fsync)
    with pytest.raises(ValueError, match="project changed"):
        project_input.write_project_input(path, topic_input("/A/input"), expected_project_id="project_A")
    assert not (path.parent / project_input.REF).exists()
    assert not list((path.parent / ".screph").glob(".ros-input-*"))


@pytest.mark.parametrize("change", ["canvas", "file", "form", "cancel", "agent_form"])
def test_queued_ui_write_cannot_retarget_new_canvas_file_or_draft(qtbot, tmp_path, monkeypatch, change):
    path = _project(tmp_path / "project.json")
    owner = _owner(path)
    dialog, _ = make_dialog(qtbot, RosConfig(), project_owner=owner, list_subjects=lambda _: [])
    dialog.node_input.set_input(topic_input("/A/input"))
    queued = []
    monkeypatch.setattr(dialog, "_run", lambda operation, callback, **kwargs: queued.append(callback))
    dialog._apply_node_input()
    assert len(queued) == 1
    if change == "canvas":
        owner._project_generation += 1
        owner.data_manager.current_project_id = "project_B"
    elif change == "file":
        _project(path, "project_B")
    elif change == "form":
        dialog.node_input.set_input(topic_input("/B/input"))
    elif change == "cancel":
        dialog._user_cancelled = True
    else:
        from ros_integration.ui.settings_binding import bind_ros
        binding = bind_ros(SimpleNamespace(panel=dialog, refresh_subjects_when_idle=lambda: None))
        binding.sync({"ros_integration.result_topic": "/B/result"})
    with pytest.raises(ValueError, match="project changed"):
        queued[0]()
    assert not (path.parent / project_input.REF).exists()


def test_ui_origin_is_checked_again_after_staging(qtbot, tmp_path, monkeypatch):
    path = _project(tmp_path / "project.json")
    owner = _owner(path)
    dialog, _ = make_dialog(qtbot, RosConfig(), project_owner=owner, list_subjects=lambda _: [])
    queued = []
    monkeypatch.setattr(dialog, "_run", lambda operation, callback, **kwargs: queued.append(callback))
    dialog._apply_node_input()
    fsync = project_input.os.fsync

    def change_canvas(fd):
        fsync(fd)
        owner._project_generation += 1

    monkeypatch.setattr(project_input.os, "fsync", change_canvas)
    with pytest.raises(ValueError, match="selected project changed"):
        queued[0]()
    assert not (path.parent / project_input.REF).exists()


def test_missing_receipt_captures_on_worker_and_continues_same_save(qtbot, tmp_path, monkeypatch):
    path = _project(tmp_path / "project.json")
    dialog, _ = make_dialog(qtbot, RosConfig(), list_subjects=lambda _: [])
    dialog.project_path.setText(str(path))
    dialog.node_input.set_input(topic_input("/A/requested"))
    reads = []
    read_identity = project_input._project_id

    def read_on_worker(value):
        reads.append(threading.get_ident())
        return read_identity(value)

    monkeypatch.setattr(project_input, "_project_id", read_on_worker)
    dialog._apply_node_input()
    qtbot.waitUntil(lambda: not dialog.jobs.is_running, timeout=5000)
    assert reads and all(thread != threading.get_ident() for thread in reads)
    assert "Настройки программы сохранены" in dialog._status_source
    monkeypatch.setattr(project_input, "_project_id", read_identity)
    assert project_input.read_project_binding(path)["input"]["topic"] == "/A/requested"


def test_existing_receipt_does_not_refresh_and_authorize_replaced_file(qtbot, tmp_path):
    path = _project(tmp_path / "project.json")
    reads = []
    dialog, _ = make_dialog(qtbot, RosConfig(project_path=str(path)),
                            list_subjects=lambda value: reads.append(value) or [])
    assert dialog._selected_project_receipt.project_id == "project_A"
    _project(path, "project_B")
    dialog._apply_node_input()
    qtbot.waitUntil(lambda: not dialog.jobs.is_running, timeout=5000)
    assert len(reads) == 1 and dialog._selected_project_receipt.project_id == "project_A"
    assert "project changed" in dialog._status_detail
    assert not (path.parent / project_input.REF).exists()


def test_late_subject_receipt_and_save_success_cannot_update_replaced_origin(qtbot, tmp_path):
    path = _project(tmp_path / "project.json")
    owner = _owner(path)
    dialog, _ = make_dialog(qtbot, RosConfig(), project_owner=owner, list_subjects=lambda _: [])
    origin = dialog._project_origin()
    status = dialog._status_source
    owner._project_generation += 1
    for operation in ("subjects", "node_input"):
        dialog._finished(SimpleNamespace(
            request=SimpleNamespace(operation="ros." + operation, context_revision=repr(origin)), ok=True,
            value=SavedProjectSelection(str(path), "project_A", ({"id": "old", "label": "Old"},), None),
        ))
        assert dialog._status_source == status
        assert dialog._subject_rows == []


def test_pending_initial_save_is_revoked_by_selection_change(qtbot, tmp_path, monkeypatch):
    from ros_integration.ui import subjects

    path = _project(tmp_path / "A.json")
    other = _project(tmp_path / "B.json", "project_B")
    dialog, _ = make_dialog(qtbot, RosConfig(), list_subjects=lambda _: [])
    dialog.project_path.setText(str(path))
    captured, release = threading.Event(), threading.Event()
    capture = subjects.capture_saved_project_selection

    def delayed(*args):
        receipt = capture(*args)
        captured.set()
        assert release.wait(5)
        return receipt

    monkeypatch.setattr(subjects, "capture_saved_project_selection", delayed)
    dialog._apply_node_input()
    try:
        qtbot.waitUntil(captured.is_set, timeout=5000)
        dialog.project_path.setText(str(other))
    finally:
        release.set()
    qtbot.waitUntil(lambda: not dialog.jobs.is_running, timeout=5000)
    assert dialog._selected_project_receipt is None and dialog._pending_input_save is None
    assert not (path.parent / project_input.REF).exists()
