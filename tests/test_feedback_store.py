from dataclasses import replace
from pathlib import Path
import hashlib
import json

import pytest

from feedback import FeedbackDraft, FeedbackStore, export_context
from feedback.paths import get_feedback_dir
from feedback.privacy import build_feedback_data_provider
from data_privacy_center.contracts import InventoryRequest
from ui_common.context_picker.contracts import ContextEnvelope, Observation, Rect, TargetRef, canonical_bytes


def observation(identifier: str) -> Observation:
    return Observation(identifier, TargetRef("visual", "session:abc", "area:" + identifier),
                       "main", "2026-09-26T09:00:00Z", "Area", Rect(1, 2, 3, 4))


def test_draft_changes_are_ordered_atomic_and_notified():
    draft = FeedbackDraft("Initial")
    events = []
    draft.subscribe(lambda changed: events.append((changed.revision, changed.observations)))
    draft.add_observations((observation("a"), observation("b")))
    prior_revision = draft.revision
    with pytest.raises(ValueError, match="Duplicate"):
        draft.add_observations((observation("c"), replace(observation("d"), id="a")))
    assert draft.revision == prior_revision
    assert [item.id for item in draft.observations] == ["a", "b"]
    draft.remove("a")
    draft.set_text("Revised")
    assert [item.id for item in draft.observations] == ["b"]
    assert len(events) == 3
    draft.clear()
    assert draft.text == "" and draft.observations == ()


def test_store_round_trip_and_export_excludes_local_media_path(tmp_path: Path):
    draft = FeedbackDraft("User message")
    draft.add_observations((observation("a"),))
    draft.set_image_file_path(str(tmp_path / "local.png"))
    store = FeedbackStore(tmp_path / "draft.json")
    store.save(draft)
    restored = store.load()
    expected = draft.to_dict()
    expected["image_file_path"] = ""
    assert restored.to_dict() == expected
    assert draft.image_file_path == str(tmp_path / "local.png")
    assert b"local.png" not in store.path.read_bytes()
    output = tmp_path / "reviewed.json"
    export_context(restored.context, output)
    assert b"local.png" not in output.read_bytes()
    assert b"feedback-context.v1" in output.read_bytes()


def test_restore_drops_manifest_attachment_without_accessing_path(tmp_path, monkeypatch):
    store = FeedbackStore(tmp_path / "draft.json")
    store.save(FeedbackDraft("keep text"))
    payload = json.loads(store.path.read_text(encoding="utf-8"))
    payload["draft"]["image_file_path"] = r"\\untrusted-host\share\private.png"
    payload["sha256"] = hashlib.sha256(canonical_bytes(payload["draft"])).hexdigest()
    store.path.write_bytes(canonical_bytes(payload))
    original_stat = Path.stat

    def local_stat(path, *args, **kwargs):
        assert not str(path).startswith("\\\\"), "Manifest path must not be accessed"
        return original_stat(path, *args, **kwargs)

    monkeypatch.setattr(Path, "stat", local_stat)
    restored = store.load()
    assert restored.text == "keep text"
    assert restored.image_file_path == ""


def test_restore_rejects_huge_geometry_as_validation_error(tmp_path):
    store = FeedbackStore(tmp_path / "draft.json")
    draft = FeedbackDraft(observations=(observation("a"),))
    store.save(draft)
    payload = json.loads(store.path.read_text(encoding="utf-8"))
    payload["draft"]["objects"][0]["observations"][0]["rect"]["x"] = 10**400
    payload["sha256"] = hashlib.sha256(canonical_bytes(payload["draft"])).hexdigest()
    store.path.write_bytes(canonical_bytes(payload))
    with pytest.raises(ValueError, match="rectangle"):
        store.load()


def test_failed_replace_keeps_previous_file_and_live_draft(tmp_path: Path, monkeypatch):
    store = FeedbackStore(tmp_path / "draft.json")
    draft = FeedbackDraft("before")
    store.save(draft)
    original = store.path.read_bytes()
    draft.set_text("after")

    def fail_replace(_source, _target):
        raise OSError("Disk failure")

    monkeypatch.setattr("feedback.store.os.replace", fail_replace)
    with pytest.raises(OSError, match="Disk failure"):
        store.save(draft)
    assert store.path.read_bytes() == original
    assert draft.text == "after"
    assert list(tmp_path.glob("*.tmp")) == []


def test_concurrent_draft_owners_do_not_overwrite_unseen_changes(tmp_path):
    path = tmp_path / "draft.json"
    first, second = FeedbackStore(path), FeedbackStore(path)
    first.save(FeedbackDraft("Original"))
    stale = second.load()
    first.save(FeedbackDraft("Updated by first process"))
    stale.set_text("Updated by second process")
    with pytest.raises(OSError, match="another process"):
        second.save(stale)
    assert FeedbackStore(path).load().text == "Updated by first process"
    assert stale.text == "Updated by second process"


def test_malformed_stored_draft_is_rejected_without_mutating_live_draft(tmp_path: Path):
    active = FeedbackDraft("keep me")
    store = FeedbackStore(tmp_path / "draft.json")
    store.path.write_text('{"schema":"unknown"}', encoding="utf-8")
    with pytest.raises(ValueError):
        store.load()
    assert active.text == "keep me"


def test_modified_saved_draft_fails_integrity_check(tmp_path: Path):
    store = FeedbackStore(tmp_path / "draft.json")
    store.save(FeedbackDraft("original"))
    payload = json.loads(store.path.read_text(encoding="utf-8"))
    payload["draft"]["text"] = "changed"
    store.path.write_text(json.dumps(payload), encoding="utf-8")
    with pytest.raises(ValueError, match="integrity"):
        store.load()


def test_feedback_path_override_is_side_effect_free(tmp_path: Path, monkeypatch):
    monkeypatch.setenv("SCREPH_CONFIG_DIR", str(tmp_path / "config"))
    path = get_feedback_dir()
    assert path == tmp_path / "config" / "feedback"
    assert not path.exists()


def test_privacy_inventory_reports_size_without_content(tmp_path: Path, monkeypatch):
    monkeypatch.setenv("SCREPH_CONFIG_DIR", str(tmp_path))
    draft = FeedbackDraft("private user message")
    store = FeedbackStore(get_feedback_dir() / "draft.json")
    store.save(draft)
    provider = build_feedback_data_provider()
    descriptor, = provider.descriptors()
    assert descriptor.area_id == "feedback.drafts"
    assert descriptor.authoritative
    result, = provider.inventory(InventoryRequest())
    assert result.file_count == 2  # Draft and persistent OS lock file.
    assert result.byte_count == sum(path.stat().st_size for path in get_feedback_dir().iterdir())
    assert "private user message" not in str(result.to_dict())
