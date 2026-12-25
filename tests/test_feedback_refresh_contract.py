"""Explicit refresh replaces one draft snapshot, never an immutable pending send."""

from dataclasses import replace

import pytest

from feedback.draft import FeedbackDraft
from feedback.media_contract import MediaDescriptor
from feedback.submission import Submission
from ui_common.context_picker.contracts import Observation, Rect, TargetRef


def observation(**changes):
    item = Observation("original", TargetRef("ui", "test", "button"), "test", "now",
                       "Button", Rect(0, 0, 20, 20), '{"kind":"button","enabled":true}')
    return replace(item, **changes)


def test_refresh_compare_and_replace_keeps_original_frozen_bytes_and_other_cards():
    old, other = observation(), observation(id="other", target=TargetRef("ui", "test", "other"))
    draft = FeedbackDraft(observations=(old, other), text="report")
    frozen = draft.context.to_dict()
    support = {"schema": "feedback-submission.v1", "context_schema": "feedback-context.v3",
               "policy_revision": "ui-metadata.v2", "supported_policy_revisions": ["ui-metadata.v2"],
               "recipient_scope": "synthetic", "media": False,
               "max_observations": 16, "max_context_bytes": 131072}
    pending = Submission.freeze(draft, support, "https://example.invalid")
    pending_bytes = pending.wire_bytes
    updated = replace(old, id="new", properties_json='{"kind":"button","enabled":false}')
    draft.replace_observation(old, updated, expected_draft_id=draft.draft_id, expected_revision=0)
    assert draft.observations == (updated, other)
    assert draft.revision == 1 and draft.text == "report"
    assert frozen["observations"][0] == old.to_dict()
    assert pending.wire_bytes == pending_bytes
    assert pending.wire["context"]["observations"][0]["id"] == old.id
    assert pending.wire["context"]["observations"][0]["size"] == {"width": 20, "height": 20}


@pytest.mark.parametrize("change", ["draft_id", "revision", "entity", "surface", "reused_id", "project"])
def test_refresh_rejects_stale_draft_or_wrong_replacement_without_changes(change):
    old = observation()
    draft = FeedbackDraft(observations=(old,))
    updated = replace(old, id="new")
    draft_id, revision = draft.draft_id, draft.revision
    if change == "draft_id":
        draft_id = "other"
    elif change == "revision":
        draft.set_text("concurrent edit")
    elif change == "entity":
        updated = replace(updated, target=replace(old.target, key="another"))
    elif change == "surface":
        updated = replace(updated, surface_id="another-window")
    elif change == "reused_id":
        updated = old
    elif change == "project":
        updated = replace(updated, target=replace(old.target, project_id="another-project"))
    before = draft.to_dict()
    with pytest.raises(ValueError):
        draft.replace_observation(old, updated, expected_draft_id=draft_id, expected_revision=revision)
    assert draft.to_dict() == before


def test_refresh_never_transfers_prior_image_approval_to_new_observation():
    old = observation(target=TargetRef("visual", "test", "region:fixture"), level="visual")
    media = MediaDescriptor("a" * 32, old.id, "b" * 64, 100, 10, 10)
    draft = FeedbackDraft(observations=(old,), media=(media,))
    draft.replace_observation(old, replace(old, id="new"), expected_draft_id=draft.draft_id, expected_revision=0)
    assert draft.media == ()
