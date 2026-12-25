"""Versioned runtime context remains visible, bounded and frozen across retry."""

from copy import deepcopy
from dataclasses import replace
import hashlib
import json

import pytest

from feedback.delivery_store import DeliveryStore
from feedback.draft import FeedbackDraft
from feedback.runtime_identity import collect_runtime_identity, _packaged_profile
from feedback.submission import Submission, validate_wire, SUPPORTED_POLICIES
from ui_common.context_picker.contracts import ContextEnvelope, canonical_bytes
from ui_common.context_picker.runtime_identity import RuntimeIdentity
from test_feedback_backend_contract import SUPPORT as OLD_SUPPORT, backend_contract, domain_observation


SUPPORT = {**OLD_SUPPORT, "context_schema": "feedback-context.v2",
           "context_schemas": ["feedback-context.v1", "feedback-context.v2"],
           "policy_revision": "metadata.v5", "supported_policy_revisions": list(SUPPORTED_POLICIES)}
RUNTIME = RuntimeIdentity("0.3.34", "full", "packaged", "3.12.10", "6.8.3", "6.8.3", "available",
                          (("com.screph.boteye.app.core", "0.3.34"),))


def test_runtime_roundtrip_pending_stability_and_old_context_bytes(monkeypatch, tmp_path):
    old = FeedbackDraft(observations=(domain_observation(),))
    pending = Submission.freeze(old, OLD_SUPPORT, "https://example.invalid")
    store = DeliveryStore(tmp_path / "pending.json")
    store.save(pending)
    old.set_runtime(RUNTIME)
    assert FeedbackDraft.from_dict(old.to_dict()).context == old.context
    with pytest.raises(ValueError):
        Submission.freeze(old, OLD_SUPPORT, "https://example.invalid")
    current = Submission.freeze(old, SUPPORT, "https://example.invalid")
    assert current.wire["policy_revision"] == "metadata.v5"
    assert backend_contract(monkeypatch)["validate_submission"](current.wire).payload["context"] == old.context.to_dict()
    assert store.load()[0].wire_bytes == pending.wire_bytes
    assert pending.wire["context"]["schema"] == "feedback-context.v1"
    assert "runtime" not in pending.wire["context"]


@pytest.mark.parametrize("mutation", [
    lambda value: value.update(path="C:/private"),
    lambda value: value.update(app_version="C:/private/0.3.34"),
    lambda value: value.update(distribution_profile="customer-secret"),
    lambda value: value.update(python_version=True),
    lambda value: value["installed_components"][0].update(id="user.private.component"),
    lambda value: value["installed_components"].append(value["installed_components"][0]),
    lambda value: value.update(component_inventory_status="unavailable"),
])
def test_runtime_rejected_at_both_trust_boundaries(monkeypatch, mutation):
    value = Submission.freeze(FeedbackDraft(observations=(domain_observation(),), runtime=RUNTIME),
                              SUPPORT, "https://example.invalid").wire
    mutation(value["context"]["runtime"])
    value["sha256"] = hashlib.sha256(canonical_bytes({key: val for key, val in value.items()
                                                     if key not in ("sha256", "idempotency_key")})).hexdigest()
    with pytest.raises(ValueError):
        validate_wire(value)
    with pytest.raises(ValueError):
        backend_contract(monkeypatch)["validate_submission"](value)


def test_runtime_context_requires_separate_capability_even_with_new_policy():
    draft = FeedbackDraft(observations=(domain_observation(),), runtime=RUNTIME)
    with pytest.raises(ValueError):
        Submission.freeze(draft, {**SUPPORT, "context_schema": "feedback-context.v1",
                                  "context_schemas": ["feedback-context.v1"]}, "https://example.invalid")


def test_packaged_profile_is_bound_to_actual_bundle_version(monkeypatch, tmp_path):
    import utils.app_paths
    path = tmp_path / "build-identity.json"
    monkeypatch.setattr(utils.app_paths, "get_resource_file", lambda _: path)
    assert _packaged_profile("0.3.34") == "unknown"
    path.write_text(json.dumps({"schema": "screph-build-identity.v1", "profile": "public",
                               "version": "0.3.34", "source_fingerprint": "a" * 64}), encoding="utf-8")
    assert _packaged_profile("0.3.34") == "public"
    assert _packaged_profile("0.3.35") == "unknown"
    path.write_bytes(b" " * 4097)
    assert _packaged_profile("0.3.34") == "unknown"


def test_collection_never_infers_profile_from_environment_or_imports_runtimes(monkeypatch):
    import feedback.runtime_identity as collector
    import utils.app_version

    monkeypatch.setattr(collector, "is_packaged_runtime", lambda **_: False)
    monkeypatch.setattr(utils.app_version, "get_app_version", lambda: "C:/private/version")
    monkeypatch.setenv("SCREPH_PACKAGE_PROFILE", "full")
    identity = collect_runtime_identity()
    assert identity.distribution_profile == "source"
    assert identity.app_version is None
    assert identity.installed_components == ()
    assert identity.component_inventory_status == "not_applicable"


def test_runtime_media_projection_keeps_context_exact(monkeypatch, tmp_path):
    from test_feedback_media import media_draft, SUPPORT as MEDIA_SUPPORT, backend
    from feedback.media_submission import MediaSubmission

    draft, _ = media_draft(tmp_path)
    draft.set_runtime(RUNTIME)
    support = {**MEDIA_SUPPORT, "context_schema": "feedback-context.v2",
               "context_schemas": ["feedback-context.v1", "feedback-context.v2"]}
    frozen = MediaSubmission.freeze(draft, support, "https://example.invalid")
    assert backend(monkeypatch)["validate_media_submission"](frozen.wire).payload["context"] == draft.context.to_dict()
