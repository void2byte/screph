"""Explicit recovery of a project timeline whose sources moved to another computer."""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from PySide6.QtWidgets import QMessageBox

from screen_selector.capture.domain.external_sources import SOURCE_KIND_IMAGE_FILE, MediaSourceSpec
from screen_selector.capture.domain.project_timeline_recovery import (
    REASON_MISSING,
    REASON_SIZE_MISMATCH,
    STATUS_RELOCATED,
    STATUS_UNAVAILABLE,
    plan_project_timeline_recovery,
    verify_relocated_content,
)
from screen_selector.capture.domain.project_timeline_state import (
    build_project_timeline_state,
    read_project_timeline_state,
    write_project_timeline_state,
)
from screen_selector.capture.domain.source_fingerprint import fingerprint_file
from screen_selector.selector.application import project_timeline_state_service as service


def _png(path: Path, payload: bytes) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"\x89PNG\r\n\x1a\n" + payload)
    return path


def _source(stored: Path, *, proof: Path | None = None, size: int = 0) -> MediaSourceSpec:
    fields = {}
    if proof is not None:
        fingerprint = fingerprint_file(proof)
        fields = dict(
            fingerprint_algorithm="sha256", fingerprint_digest=fingerprint.digest,
            fingerprint_size_bytes=size or fingerprint.size_bytes,
            fingerprint_verification_level="content_verified",
        )
    return MediaSourceSpec(kind=SOURCE_KIND_IMAGE_FILE, path=str(stored), frame_count=1, **fields)


def _state(sources, *, current_frame=0, groups=()):
    clips = [{
        "clip_id": source.clip_id, "asset_id": source.asset_id,
        "asset_revision_id": source.asset_revision_id, "source_path": source.path,
        "frame_count": 1, "source_start_frame": 0,
    } for source in sources]
    return build_project_timeline_state(
        sources=sources, clips=clips, frame_count=len(sources),
        current_frame=current_frame, timeline_revision=7, clip_groups=list(groups),
    )


def _group(group_id, members):
    return {"group_id": group_id, "label": group_id, "branch_element_id": "1",
            "member_clip_ids": [m.clip_id for m in members],
            "entry_clip_id": members[0].clip_id, "entry_frame_offset": 0}


@pytest.fixture
def moved(tmp_path):
    """Old PC paths are absent; the share keeps the same layout below another root."""
    old = tmp_path / "old_pc" / "ScrephData"
    share = tmp_path / "new_pc" / "ScrephProjects"
    project_dir = share / "autosave" / "autosave_session" / "SCREPH_SOURCE_PROJECT"
    project = project_dir / "autosave_session.json"
    project_dir.mkdir(parents=True)
    project.write_text('{"json_role": "canonical_project"}', encoding="utf-8")
    imported = Path("autosave_session_artifacts", "imports", "x", "a.png")
    a_copy = _png(project_dir / imported, b"a")
    # The volatile autosave slot keeps a second copy; the nearest one wins.
    _png(share / "autosave" / imported, b"a")
    b_new = _png(share / "Bot" / "workspaces" / "frames" / "b.png", b"b")
    d_new = _png(project_dir / "autosave_session_artifacts" / "imports" / "x" / "d.png", b"d")
    sources = [
        _source(old / "projects" / "autosave" / imported, proof=a_copy),
        _source(old / "automation_runtime" / "project" / "Bot" / "workspaces" / "frames" / "b.png"),
        _source(old / "automation_runtime" / "project" / "Bot" / ".local" / "c.png"),
        _source(old / "projects" / "autosave" / "autosave_session_artifacts" / "imports" / "x" / "d.png",
                proof=d_new, size=999),
    ]
    return SimpleNamespace(project=project, project_dir=project_dir, share=share, sources=sources,
                           a_copy=a_copy, b_new=b_new)


def test_plan_relocates_by_relative_position_and_reports_losses(moved):
    a, b, c, d = moved.sources
    state = _state(moved.sources, current_frame=2, groups=[_group("g1", [a, c]), _group("g2", [d])])

    plan = plan_project_timeline_recovery(state, moved.project_dir)

    assert [item.status for item in plan.items] == [
        STATUS_RELOCATED, STATUS_RELOCATED, STATUS_UNAVAILABLE, STATUS_UNAVAILABLE]
    assert Path(plan.items[0].source.path) == moved.a_copy
    assert plan.items[0].content_check == "sha256"
    assert Path(plan.items[1].source.path) == moved.b_new
    assert plan.items[1].content_check == ""
    assert [item.reason for item in plan.unavailable] == [REASON_MISSING, REASON_SIZE_MISMATCH]
    assert (plan.total_frames, plan.relocated_frames, plan.unchecked_relocated_frames, plan.lost_frames) == (4, 2, 1, 2)
    assert {new for _old, new in plan.relocations} == {str(moved.project_dir), str(moved.share)}

    recovered = plan.recovered_state()
    assert [Path(source.path) for source in recovered.sources] == [moved.a_copy, moved.b_new]
    assert [source.clip_id for source in recovered.sources] == [a.clip_id, b.clip_id]
    assert recovered.frame_count == 2
    assert recovered.timeline_id == state.timeline_id
    assert recovered.timeline_revision == state.timeline_revision + 1
    # The current frame was a lost clip: the next retained frame is selected.
    assert recovered.current_frame == 1
    assert [(g["group_id"], g["member_clip_ids"]) for g in recovered.clip_groups] == [("g1", [a.clip_id])]


def test_relocation_without_losses_keeps_timeline_revision(moved):
    a, b, *_ = moved.sources
    plan = plan_project_timeline_recovery(_state([a, b], current_frame=1), moved.project_dir)

    recovered = plan.recovered_state()

    assert plan.lost_frames == 0
    assert recovered.timeline_revision == 7
    assert recovered.current_frame == 1


def test_all_sources_lost_recovers_an_explicitly_empty_timeline(moved):
    plan = plan_project_timeline_recovery(_state([moved.sources[2]]), moved.project_dir)

    recovered = plan.recovered_state()

    assert recovered.kind == "empty"
    assert recovered.frame_count == 0
    assert recovered.timeline_revision == 8


def test_content_verification_rejects_same_size_different_bytes(moved):
    plan = plan_project_timeline_recovery(_state(moved.sources[:2]), moved.project_dir)
    assert verify_relocated_content(plan) == ()

    moved.a_copy.write_bytes(moved.a_copy.read_bytes()[:-1] + b"z")

    assert verify_relocated_content(plan) == (str(moved.a_copy),)


@pytest.fixture
def opened(moved, monkeypatch, qapp):
    """A project whose saved sidecar still points at the old computer."""
    sources = moved.sources[1:3]  # b: relocated without a hash, c: lost
    write_project_timeline_state(moved.project, _state(sources))
    capture = SimpleNamespace(
        clear_project_timeline=Mock(), restore_project_timeline_state=Mock(return_value=True),
        report_project_timeline_restore_failure=Mock(), has_pending_media_import=Mock(return_value=False),
        get_project_timeline_state=Mock(side_effect=RuntimeError("not restored")),
    )
    window = SimpleNamespace(
        canvas_controller=SimpleNamespace(current_project_file_path=str(moved.project), data_manager=SimpleNamespace()),
        screen_capture_widget=capture, update_status_bar=Mock(), mark_dirty=Mock(),
    )
    offered = []
    monkeypatch.setattr(service, "show_non_blocking_action_message",
                        lambda dialog, actions, owner=None: offered.append((dialog, actions)) or dialog)
    messages = Mock()
    monkeypatch.setattr(service, "show_non_blocking_message_box", messages)
    return SimpleNamespace(window=window, capture=capture, offered=offered, messages=messages, moved=moved)


def _recover_button(dialog: QMessageBox):
    return next(button for button in dialog.buttons() if button.text() == "Восстановить таймлайн")


def test_missing_sources_offer_recovery_without_applying_it(opened):
    assert not service.restore_project_timeline_state(opened.window)

    opened.capture.restore_project_timeline_state.assert_not_called()
    opened.capture.report_project_timeline_restore_failure.assert_called_once()
    opened.window.mark_dirty.assert_not_called()
    (dialog, actions), = opened.offered
    text = dialog.informativeText()
    assert "Кадров в сохранённом таймлайне: 2." in text
    assert "Без проверки содержимого, так как хэш не записан: 1 кадров." in text
    assert "Недоступно: 1 кадров." in text
    assert "c.png" in dialog.detailedText()
    assert dialog.defaultButton().text() == "Закрыть"
    assert set(actions) == {_recover_button(dialog)}


def test_explicit_recovery_applies_plan_and_marks_project_unsaved(opened):
    service.restore_project_timeline_state(opened.window)
    (dialog, actions), = opened.offered

    actions[_recover_button(dialog)]()

    recovered = opened.capture.restore_project_timeline_state.call_args.args[0]
    assert [Path(source.path) for source in recovered.sources] == [opened.moved.b_new]
    assert recovered.frame_count == 1
    opened.window.mark_dirty.assert_called_once()


@pytest.mark.parametrize("change", ["other_project", "already_restored", "sidecar_changed"])
def test_recovery_is_cancelled_when_the_document_changed(opened, change):
    service.restore_project_timeline_state(opened.window)
    (dialog, actions), = opened.offered
    if change == "other_project":
        opened.window.canvas_controller.current_project_file_path = str(opened.moved.share / "other.json")
    elif change == "already_restored":
        opened.capture.get_project_timeline_state = Mock(return_value={"kind": "empty"})
    else:
        write_project_timeline_state(opened.moved.project, _state(opened.moved.sources[1:2]))

    actions[_recover_button(dialog)]()

    opened.capture.restore_project_timeline_state.assert_not_called()
    opened.window.mark_dirty.assert_not_called()
    opened.messages.assert_called_once()


def test_content_mismatch_keeps_timeline_unrestored(opened):
    service.restore_project_timeline_state(opened.window)
    plan = plan_project_timeline_recovery(
        read_project_timeline_state(opened.moved.project), opened.moved.project_dir)

    assert not service._finish_timeline_recovery(
        opened.window, plan, str(opened.moved.project), (str(opened.moved.b_new),), "")

    opened.capture.restore_project_timeline_state.assert_not_called()
    opened.messages.assert_called_once()
    assert service._finish_timeline_recovery(opened.window, plan, str(opened.moved.project), (), "")
    opened.capture.restore_project_timeline_state.assert_called_once()
