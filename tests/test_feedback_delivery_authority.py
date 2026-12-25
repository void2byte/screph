"""A receipt acknowledges frozen bytes, never an independently edited draft."""

from dataclasses import replace
import hashlib
import json
import shutil

import pytest

from feedback.delivery_store import DeliveryStore
from feedback.draft import FeedbackDraft
from feedback.media_submission import MediaSubmission
from feedback.submission import Submission
from ui_common.context_picker.contracts import canonical_bytes
from test_feedback_submission import BASE, SUPPORT, draft, result, session
from test_feedback_media import SUPPORT as MEDIA_SUPPORT, media_draft


def branch(value, **changes):
    raw = value.to_dict()
    raw.update(changes)
    return FeedbackDraft.from_dict(raw)


def start_restored(tmp_path, monkeypatch, original, current, support=SUPPORT):
    cls = MediaSubmission if original.media else Submission
    frozen = cls.freeze(original, support, BASE)
    DeliveryStore(tmp_path / "pending.json").save(frozen)
    owner = session(tmp_path, monkeypatch, current)
    if original.media:
        owner._on_thread_loaded({"messages": [], "context_media_support": support})
    assert owner.retry_pending_context()
    return owner, frozen


@pytest.mark.parametrize("change", ["body", "whitespace", "context", "hidden", "approval"])
def test_same_revision_branch_is_preserved_after_receipt(qapp, tmp_path, monkeypatch, change):
    original = draft()
    if change == "body":
        current = branch(original, text="Another process's report")
    elif change == "whitespace":
        current = branch(original, text="  " + original.text + "  ")
    elif change == "context":
        current = FeedbackDraft(original.text, observations=(replace(original.observations[0],
            rect=replace(original.observations[0].rect, width=20)),),
            draft_id=original.draft_id, revision=original.revision)
    elif change == "approval":
        # The local approval state differs even though no file bytes are sent.
        current = branch(original, image_file_path="synthetic-local-selection.png")
    else:
        original = branch(original, text="[Button](screph-context:one)", inline_references=True)
        hidden = original.observations[0]
        current = FeedbackDraft(original.text, observations=(hidden, replace(
            hidden, id="hidden", label="Unlinked capture", target=replace(hidden.target, key="hidden"))),
            draft_id=original.draft_id, revision=original.revision, inline_references=True)
    before = current.to_dict()
    owner, frozen = start_restored(tmp_path, monkeypatch, original, current)
    assert (current.draft_id, current.revision) == (frozen.draft_id, frozen.revision)
    owner.controller.context_submitted.emit(result(frozen))
    assert current.to_dict() == before
    assert owner.pending_context_submission is None
    assert owner._delivery.store.accepted_submission(frozen) == frozen
    owner.cleanup()


@pytest.mark.parametrize("change", ["pixels", "approval"])
def test_same_revision_media_branch_preserves_pixels_and_approval(qapp, tmp_path, monkeypatch, change):
    original, _ = media_draft(tmp_path)
    descriptor = replace(original.media[0], **({"sha256": "f" * 64} if change == "pixels"
                                             else {"id": "2" * 32}))
    current = FeedbackDraft(original.text, observations=original.observations,
        media=(descriptor,), draft_id=original.draft_id, revision=original.revision)
    before = current.to_dict()
    owner, frozen = start_restored(tmp_path, monkeypatch, original, current, MEDIA_SUPPORT)
    owner.controller.context_submitted.emit(result(frozen))
    assert current.to_dict() == before
    assert owner._delivery.store.accepted_submission(frozen) == frozen
    owner.cleanup()


@pytest.mark.parametrize("media", [False, True])
def test_exact_source_clears_after_persisted_receipt(qapp, tmp_path, monkeypatch, media):
    original = media_draft(tmp_path)[0] if media else draft()
    owner, frozen = start_restored(tmp_path, monkeypatch, original, branch(original),
                                  MEDIA_SUPPORT if media else SUPPORT)
    owner.controller.context_submitted.emit(result(frozen))
    assert not owner.draft.text and not owner.draft.observations and not owner.draft.media
    assert owner._delivery.store.accepted_submission(frozen) == frozen
    owner.cleanup()


@pytest.mark.parametrize("change", ["missing", "schema", "scope", "body"])
def test_reentrant_delivery_change_cannot_clear_unproven_source(qapp, tmp_path, monkeypatch, change):
    original = draft()
    owner, frozen = start_restored(tmp_path, monkeypatch, original, branch(original))
    def changed():
        if change == "body":
            owner.draft.set_text("Edited inside receipt notification")
        else:
            owner._thread = {"messages": [], "context_support": (
                None if change == "missing" else {**SUPPORT, **(
                    {"schema": "feedback-submission.v2"} if change == "schema"
                    else {"recipient_scope": "different-recipient"})})}
    owner.delivery_changed.connect(changed)
    owner.controller.context_submitted.emit(result(frozen))
    assert owner.draft.observations
    assert owner._delivery.store.accepted_submission(frozen) == frozen
    assert owner._send_result == "accepted"
    owner.cleanup()


def released_record(store, frozen):
    """Released programs keep the accepted record in the pending file as well."""
    shutil.copyfile(store._receipt_path(frozen), store.path)


@pytest.mark.parametrize("receipt_ledger", [False, True])
def test_accepted_fast_path_uses_original_source_not_fresh_candidate(qapp, tmp_path, monkeypatch, receipt_ledger):
    original = draft()
    frozen = Submission.freeze(original, SUPPORT, BASE)
    store = DeliveryStore(tmp_path / "pending.json")
    store.save(frozen, receipt=result(frozen)["receipt"])
    released_record(store, frozen)
    current = branch(original, text=" " + original.text + " ")
    owner = session(tmp_path, monkeypatch, current)
    if not receipt_ledger:
        monkeypatch.setattr(store, "accepted_submission", lambda value: None)
        owner._delivery.store = store
    before = current.to_dict()
    assert owner.send_draft()
    assert current.to_dict() == before
    assert owner.pending_context_submission is None
    owner.cleanup()


@pytest.mark.parametrize("accepted", [False, True])
def test_legacy_delivery_keeps_exact_retry_but_never_clears_source(qapp, tmp_path, monkeypatch, accepted):
    original = draft()
    frozen = Submission.freeze(original, SUPPORT, BASE)
    store = DeliveryStore(tmp_path / "pending.json")
    store.save(frozen, receipt=result(frozen)["receipt"] if accepted else None)
    # A durable pre-fingerprint record is valid evidence of the remote request,
    # but carries no evidence of the full source draft.
    paths = [store.path]
    if accepted:
        released_record(store, frozen)
        paths.extend((tmp_path / "delivery-receipts").glob("*.json"))
    for path in paths:
        payload = json.loads(path.read_bytes())["record"]
        payload["schema"] = "feedback-delivery-store.v1"
        del payload["source_sha256"]
        path.write_bytes(canonical_bytes({"record": payload,
            "sha256": hashlib.sha256(canonical_bytes(payload)).hexdigest()}))
    restored, _ = store.load()
    assert restored.source_sha256 is None and restored.wire_bytes == frozen.wire_bytes
    current = branch(original)
    before = current.to_dict()
    owner = session(tmp_path, monkeypatch, current)
    if accepted:
        assert owner.send_draft()
    else:
        assert owner.retry_pending_context()
        assert owner._delivery.inflight.wire_bytes == frozen.wire_bytes
        owner.controller.context_submitted.emit(result(restored))
    assert current.to_dict() == before
    assert owner._delivery.store.accepted_submission(frozen).source_sha256 is None
    owner.cleanup()
