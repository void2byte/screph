"""Capture-time UI selection across draft, wire and independent server boundary."""

import copy
import hashlib
import json
from pathlib import Path
import runpy
import sys
from types import ModuleType

import pytest

from feedback.draft import FeedbackDraft
from feedback.media_contract import MediaDescriptor
from feedback.media_submission import MediaSubmission, validate_media_wire
from feedback.submission import Submission, validate_wire
from feedback.text_references import link_text, observation_url
from feedback.ui_selection import available_fields
from ui_common.context_picker.contracts import Observation, Rect, TargetRef, canonical_bytes


SUPPORT = {"schema": "feedback-submission.v1", "context_schema": "feedback-context.v3",
           "context_schemas": ["feedback-context.v1", "feedback-context.v2", "feedback-context.v3"],
           "policy_revision": "metadata.v6", "supported_policy_revisions": ["ui-metadata.v2", "metadata.v6"],
           "media": False, "max_observations": 16, "max_context_bytes": 131072,
           "recipient_scope": "synthetic"}
MEDIA_SUPPORT = {**{key: value for key, value in SUPPORT.items()
                    if key not in {"supported_policy_revisions"}},
                 "schema": "feedback-submission.v2", "policy_revision": "reviewed-media.v1",
                 "media": True, "content_types": ["image/png"], "max_media": 8,
                 "max_media_bytes": 8 * 1024 * 1024, "max_pixels": 16 * 1024 * 1024,
                 "max_side": 4096, "observation_policies": ["ui-feedback.v2", "qt-visual.v1"]}


def ui(identifier, *, checked=True, width=30, key=None):
    properties = {"kind": "button", "enabled": True}
    if checked is not None:
        properties["checked"] = checked
    return Observation(identifier, TargetRef("ui", "main", key or identifier), "main", "captured-once",
                       "Button", Rect(10, 20, width, 40), canonical_bytes(properties).decode())


def backend(monkeypatch, name):
    package = ModuleType("ui_selection_backend")
    folder = Path(__file__).parents[1] / "WebSite/src/user_management/profile_support"
    if not folder.is_dir():
        pytest.skip("the website backend is not part of this copy")
    package.__path__ = [str(folder)]
    monkeypatch.setitem(sys.modules, package.__name__, package)
    return runpy.run_path(str(folder / name), run_name=package.__name__ + "." + name[:-3])


def resign(wire):
    wire["sha256"] = hashlib.sha256(canonical_bytes({key: value for key, value in wire.items()
                                if key not in {"sha256", "idempotency_key"}})).hexdigest()


def test_per_observation_fields_persist_and_freeze_only_selected_capture_values(tmp_path, monkeypatch):
    first, second = ui("first"), ui("second", checked=None, width=70)
    draft = FeedbackDraft("Please inspect", observations=(first, second))
    assert available_fields(first) == ("size", "position", "enabled", "checked")
    assert available_fields(second) == ("size", "position", "enabled")
    with pytest.raises(ValueError):
        draft.set_selected_fields("second", ("checked",))
    draft.set_selected_fields("first", ("position", "checked"))
    draft.set_selected_fields("second", ())
    draft.set_text("Please inspect " + link_text("first", observation_url("first")) +
                   " and " + link_text("second", observation_url("second")))
    draft.set_inline_references(True)
    restored = FeedbackDraft.from_dict(draft.to_dict())
    assert restored.observations == (first, second)
    assert restored.selected_fields("first") == ("position", "checked")
    assert restored.selected_fields("second") == ()
    frozen = Submission.freeze(restored, SUPPORT, "https://example.invalid")
    first_wire, second_wire = frozen.wire["context"]["observations"]
    assert frozen.wire["context"]["schema"] == "feedback-context.v3"
    assert first_wire["position"] == {"x": 10, "y": 20}
    assert "size" not in first_wire and "rect" not in first_wire
    assert "size" not in second_wire and "position" not in second_wire
    assert json.loads(first_wire["properties_json"]) == {"schema": "ui-feedback.v2", "kind": "button", "checked": True}
    assert json.loads(second_wire["properties_json"]) == {"schema": "ui-feedback.v2", "kind": "button"}
    assert backend(monkeypatch, "context_contract.py")["validate_submission"](frozen.wire).payload["context"] == frozen.wire["context"]
    restored.set_selected_fields("first", ("size",))
    assert frozen.wire["context"]["observations"][0] == first_wire


def test_inline_link_removal_refresh_and_denied_capability(monkeypatch):
    first = ui("first")
    draft = FeedbackDraft(link_text("first", observation_url("first")), observations=(first,))
    draft.set_inline_references(True)
    frozen = Submission.freeze(draft, SUPPORT, "https://example.invalid")
    draft.set_text("No link")
    assert draft.delivery_context.observations == ()
    with pytest.raises(ValueError):
        Submission.freeze(draft, SUPPORT, "https://example.invalid")
    assert frozen.wire["context"]["observations"]
    draft.set_text(link_text("first", observation_url("first")))
    refreshed = ui("fresh", width=99, key="first")
    draft.replace_observation(first, refreshed, expected_draft_id=draft.draft_id,
                              expected_revision=draft.revision)
    assert observation_url("fresh") in draft.text
    assert draft.delivery_context.observations[0].size == (99, 40)
    with pytest.raises(ValueError):
        Submission.freeze(draft, {**SUPPORT, "context_schemas": ["feedback-context.v1"]}, "https://example.invalid")
    with pytest.raises(ValueError):
        Submission.freeze(draft, {**SUPPORT, "supported_policy_revisions": ["metadata.v6"]}, "https://example.invalid")


@pytest.mark.parametrize("change", [
    lambda item: item.update(size={"width": 1, "height": 2, "depth": 3}),
    lambda item: item.update(position={"x": 10**400, "y": 0}),
    lambda item: item.update(rect={"x": 0, "y": 0, "width": 1, "height": 1}),
    lambda item: item.update(properties_json='{"kind":"button","schema":"ui-feedback.v2","value":"secret"}'),
])
def test_desktop_and_backend_reject_unknown_projected_data(monkeypatch, change):
    wire = Submission.freeze(FeedbackDraft(observations=(ui("first"),)), SUPPORT,
                             "https://example.invalid").wire
    change(wire["context"]["observations"][0])
    resign(wire)
    with pytest.raises(ValueError):
        validate_wire(wire)
    with pytest.raises(ValueError):
        backend(monkeypatch, "context_contract.py")["validate_submission"](wire)


def test_media_manifest_uses_same_ui_projection_and_filters_unlinked_media(monkeypatch):
    visual = Observation("visual", TargetRef("visual", "main", "region:" + "1" * 32),
        "main", "captured-once", "Image", Rect(0, 0, 3, 2),
        canonical_bytes({"schema": "qt-visual.v1", "capture_kind": "widget-render",
            "privacy_policy": "qt-fields-masked.v1", "device_pixel_ratio": 1, "mask_count": 1}).decode(),
        level="visual")
    descriptor = MediaDescriptor("1" * 32, "visual", "a" * 64, 12, 3, 2)
    draft = FeedbackDraft(observations=(ui("first"), visual), media=(descriptor,))
    draft.set_text(link_text("first", observation_url("first")) + " " +
                   link_text("image", observation_url("visual")))
    draft.set_inline_references(True)
    frozen = MediaSubmission.freeze(draft, MEDIA_SUPPORT, "https://example.invalid")
    assert validate_media_wire(frozen.wire)["context"]["observations"][0]["size"] == {"width": 30, "height": 40}
    assert backend(monkeypatch, "context_media_contract.py")["validate_media_submission"](frozen.wire).payload["media"] == [descriptor.to_dict()]
    with pytest.raises(ValueError):
        MediaSubmission.freeze(draft, {**MEDIA_SUPPORT, "observation_policies": ["qt-visual.v1"]},
                               "https://example.invalid")
    draft.set_text(link_text("first", observation_url("first")))
    assert draft.delivery_media == ()
    assert len(draft.delivery_context.observations) == 1
    assert frozen.wire["media"] == [descriptor.to_dict()]
