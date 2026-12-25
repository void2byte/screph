"""Only reviewed fields and approved bytes can enter a new task of Screph Code."""
from dataclasses import replace
from hashlib import sha256
import json
from pathlib import Path
import sys
from types import SimpleNamespace

import pytest

from feedback.agent_context import FrozenTaskContext, prepare_context_task, read_context_package
from feedback.draft import FeedbackDraft
from feedback.store import FeedbackStore
from feedback.text_references import link_text, observation_url
from gui.feedback.workspace import FeedbackWorkspace
from test_feedback_media import media_draft, png
from test_feedback_ui_selection import ui


def test_package_projects_selected_fields_and_has_every_object_of_the_list(tmp_path):
    draft = FeedbackDraft("Describe", observations=(ui("first"), ui("unlinked"), ui("removed")))
    draft.set_selected_fields("first", ("checked",))
    draft.set_inline_references(True)
    draft.set_text("Please change " + link_text("first", observation_url("first")))
    draft.remove("removed")
    receipt = FrozenTaskContext.from_draft(draft).publish(root=tmp_path)
    packet = read_context_package(receipt["path"], expected_sha256=receipt["document_sha256"])
    context = packet["payload"]["context"]
    assert context == draft.task_context.to_dict()
    assert [item["id"] for item in context["observations"]] == ["first", "unlinked"]
    assert context["observations"][0] == draft.delivery_context.observations[0].to_dict()
    assert not packet["image_paths"]
    assert receipt["revision"] == draft.revision


def test_packet_keeps_approved_pixels_and_rejects_tampering(tmp_path):
    draft, store = media_draft(tmp_path)
    frozen = FrozenTaskContext.from_draft(draft)
    receipt = frozen.publish(root=tmp_path / "tasks", media_store=store)
    packet = read_context_package(receipt["path"], expected_sha256=receipt["document_sha256"])
    image = Path(packet["image_paths"][0])
    assert sha256(image.read_bytes()).hexdigest() == draft.media[0].sha256
    image.write_bytes(b"changed")
    with pytest.raises(ValueError):
        read_context_package(receipt["path"], expected_sha256=receipt["document_sha256"])
    document = Path(receipt["path"]) / "context.json"
    document.write_text("{}", encoding="utf-8")
    with pytest.raises(ValueError, match="document_changed"):
        read_context_package(receipt["path"], expected_sha256=receipt["document_sha256"])


@pytest.mark.parametrize("field, value", [
    ("revision", True), ("revision", 999), ("draft_id", "another"), ("media_count", 0), ("document_sha256", "0" * 64)])
def test_a_changed_receipt_opens_nothing(tmp_path, field, value):
    draft, store = media_draft(tmp_path)
    receipt = FrozenTaskContext.from_draft(draft).publish(root=tmp_path / "tasks", media_store=store)
    with pytest.raises(ValueError):
        prepare_context_task({**receipt, field: value})


@pytest.mark.parametrize("part", ["document", "receipt", "paths", "picture"])
def test_a_prepared_task_is_whole(tmp_path, part):
    draft, store = media_draft(tmp_path)
    prepared = FrozenTaskContext.from_draft(draft).publish_for_task(root=tmp_path / "tasks", media_store=store)
    detached = prepared.payload
    detached["media"].clear()
    assert len(prepared.payload["media"]) == 1  # nobody changes it through what it gives
    changed = {"document": {"document": json.dumps({**prepared.payload, "text": "Changed"}).encode()},
               "receipt": {"receipt_json": json.dumps({**prepared.receipt, "media_count": 0}).encode()},
               "paths": {"image_paths": (str(tmp_path / "unreviewed.png"),)}}.get(part)
    if changed is None:
        Path(prepared.image_paths[0]).write_bytes(png(rows=(b"\0" + b"\x99\x20\x30" * 3) * 2))
    with pytest.raises(ValueError):
        replace(prepared, **changed) if changed is not None else prepare_context_task(prepared.receipt)


@pytest.fixture
def handoff(tmp_path, monkeypatch):
    """The draft on its way to Screph Code; the file is written when a test says so."""
    workspace = FeedbackWorkspace(None, store=FeedbackStore(tmp_path / "draft.json"))
    workspace.draft.set_text("Improve the selected interface")
    state = SimpleNamespace(workspace=workspace, handoff=workspace.agent_handoff, opened=[], said=[], pending=[])
    workspace.status_changed.connect(state.said.append)
    monkeypatch.setattr(state.handoff.io, "submit", lambda token, _operation: state.pending.append(token))
    monkeypatch.setitem(sys.modules, "ide_interaction.codegen.workspace_entry", SimpleNamespace(
        open_codegen_context_task=lambda **task: state.opened.append(task) or {"opened": True, "task_submitted": False}))
    yield state
    workspace.cleanup()


@pytest.mark.parametrize("change", ["edit", "cancel", "cleanup"])
def test_a_late_result_opens_nothing_after_the_intent_has_changed(qtbot, handoff, change):
    assert handoff.handoff.stage()
    if change == "edit":
        handoff.workspace.draft.set_text("New intent")
    elif change == "cancel":
        handoff.handoff.cancel()
    else:
        handoff.workspace.cleanup()
    handoff.handoff._finished(handoff.pending[0], {"path": "never open"})
    assert not handoff.opened


def test_the_task_opens_in_screph_code_and_the_draft_stays(qtbot, handoff):
    before = handoff.workspace.draft.to_dict()
    assert handoff.handoff.stage()
    handoff.handoff._finished(handoff.pending[0], prepared := {"path": "prepared"})
    assert handoff.opened == [{"prepared": prepared, "settings_manager": None}]
    assert handoff.workspace.draft.to_dict() == before and "Открыта новая задача" in handoff.said[-1]
