"""New artifact metadata never widens frozen older transport policies."""

import hashlib
import json
from uuid import uuid4

import pytest

from feedback.delivery_store import DeliveryStore
from feedback.draft import FeedbackDraft
from feedback.media_submission import MediaSubmission
from feedback.submission import Submission, validate_wire
from ui_common.context_picker.contracts import Observation, TargetRef, Rect, canonical_bytes
from test_feedback_backend_contract import backend_contract, domain_observation
from test_feedback_media import backend as media_backend, media_draft, SUPPORT as MEDIA_SUPPORT


SUPPORT = {"schema": "feedback-submission.v1", "context_schema": "feedback-context.v1",
    "max_observations": 16, "max_context_bytes": 131072, "media": False,
    "policy_revision": "metadata.v4", "recipient_scope": "synthetic",
    "supported_policy_revisions": ["ui-metadata.v1", "metadata.v2", "metadata.v3", "metadata.v4"]}
SCHEMAS = ("learning-artifact-feedback.v1", "cv-run-feedback.v1")


def artifact_observation(kind):
    digest = "sha256:" + "a" * 64
    if kind == "cv_run":
        properties = {"schema": SCHEMAS[1], "source": "variant_run", "run_id": "run_1",
            "case_id": "case_1", "input_id": "input_1", "case_digest": "a" * 64,
            "input_digest": "b" * 64, "compiled_digest": "c" * 64,
            "state": "completed", "revision_status": "unknown"}
        owner, key, revision = "cv", ["variant_run", "run_1"], ""
    else:
        data = {
            "model": {"model_id": "model:synthetic", "manifest_digest": digest, "checkpoint_digest": digest},
            "training_result": {"run_id": "run:synthetic", "candidate_manifest_digest": digest,
                "dataset_version_digest": digest, "checkpoint_digest": digest,
                "experiment_spec_digest": digest, "metrics_digest": digest},
            "dataset_version": {"dataset_version_digest": digest, "provenance_run_id": "run:synthetic"},
        }[kind]
        properties = {"schema": SCHEMAS[0], "source": "selection", "entity_kind": kind, "data": data}
        identity = data[{"model": "model_id", "training_result": "run_id", "dataset_version": "dataset_version_digest"}[kind]]
        owner, key, revision = "learning", [kind, identity], digest
    return Observation("artifact-" + kind,
        TargetRef("domain", owner, json.dumps(key, separators=(",", ":")), revision, "project-1"),
        owner + ":synthetic", "2026-09-26T12:00:00Z", "Artifact", Rect(0, 0, 20, 10),
        canonical_bytes(properties).decode(), level="domain")


def code_observation():
    host, document = "a" * 32, "b" * 32
    props = {"schema": "editor-feedback.v1", "host_token": host, "document_token": document,
        "generation": 1, "document_version": 1, "revision_status": "exact", "language": "python",
        "range": {"start_line": 1, "start_column": 1, "end_line": 1, "end_column": 2},
        "excerpt": "x", "excerpt_sha256": hashlib.sha256(b"x").hexdigest()}
    return Observation("code", TargetRef("code", "codegen", json.dumps([host, document], separators=(",", ":")), "1:1", "project-1"),
        "codegen:" + host, "now", "Code", Rect(0, 0, 10, 10), canonical_bytes(props).decode(), level="code")


@pytest.mark.parametrize("kind", ["model", "training_result", "dataset_version", "cv_run"])
def test_v4_roundtrip_and_older_policy_refusal(monkeypatch, kind):
    draft = FeedbackDraft(observations=(domain_observation(), code_observation(), artifact_observation(kind)))
    frozen = Submission.freeze(draft, SUPPORT, "https://example.invalid")
    assert frozen.wire["policy_revision"] == "metadata.v4"
    validate = backend_contract(monkeypatch)["validate_submission"]
    assert validate(frozen.wire).payload["context"] == draft.context.to_dict()
    for policy in SUPPORT["supported_policy_revisions"][:-1]:
        old = {**SUPPORT, "policy_revision": policy,
               "supported_policy_revisions": SUPPORT["supported_policy_revisions"][:-1]}
        with pytest.raises(ValueError):
            Submission.freeze(draft, old, "https://example.invalid")
        wire = frozen.wire
        wire["policy_revision"] = policy
        wire["sha256"] = hashlib.sha256(canonical_bytes({k: v for k, v in wire.items()
            if k not in {"idempotency_key", "sha256"}})).hexdigest()
        with pytest.raises(ValueError):
            validate_wire(wire)
        with pytest.raises(ValueError):
            validate(wire)


@pytest.mark.parametrize("policy", ["ui-metadata.v1", "metadata.v2", "metadata.v3"])
def test_old_pending_and_receipt_bytes_remain_unchanged_under_v4(tmp_path, policy):
    item = (Observation("ui", TargetRef("ui", "main", "button"), "main", "now", "Button",
                       Rect(0, 0, 10, 10), '{"enabled":true,"kind":"button"}')
            if policy == "ui-metadata.v1" else domain_observation() if policy == "metadata.v2" else code_observation())
    draft = FeedbackDraft(observations=(item,))
    if policy == "ui-metadata.v1":
        # Historical pending bytes remain valid even though a new UI send
        # requires the projected v3 capability.
        wire = {"schema": "feedback-submission.v1", "recipient_scope": "synthetic",
                "policy_revision": policy, "body": "", "context": draft.context.to_dict()}
        wire["sha256"] = hashlib.sha256(canonical_bytes(wire)).hexdigest()
        wire["idempotency_key"] = str(uuid4())
        frozen = Submission(canonical_bytes(wire), draft.draft_id, draft.revision,
                            "https://example.invalid", None)
        with pytest.raises(ValueError):
            Submission.freeze(draft, SUPPORT, "https://example.invalid")
    else:
        frozen = Submission.freeze(draft, {**SUPPORT, "policy_revision": policy,
                                          "supported_policy_revisions": [policy]}, "https://example.invalid")
        assert Submission.freeze(draft, SUPPORT, "https://example.invalid").wire["policy_revision"] == policy
    store = DeliveryStore(tmp_path / "pending.json")
    store.save(frozen)
    loaded, accepted = store.load()
    assert not accepted and loaded.wire_bytes == frozen.wire_bytes
    validate_wire(loaded.wire, SUPPORT)
    wire = frozen.wire
    receipt = {"schema": "feedback-receipt.v1", "key": wire["idempotency_key"],
        "sha256": wire["sha256"], "recipient_scope": wire["recipient_scope"],
        "status": "accepted", "thread_id": 1, "message_id": 1}
    store.save(loaded, receipt=receipt)
    assert store.load() is None and store.accepted_submission(frozen) == frozen


@pytest.mark.parametrize("kind", ["model", "cv_run"])
def test_media_requires_advertised_artifact_schema_and_roundtrips(tmp_path, monkeypatch, kind):
    draft, _ = media_draft(tmp_path)
    draft.add_observations((artifact_observation(kind),))
    with pytest.raises(ValueError):
        MediaSubmission.freeze(draft, MEDIA_SUPPORT, "https://example.invalid")
    support = {**MEDIA_SUPPORT, "observation_policies": [*MEDIA_SUPPORT["observation_policies"], *SCHEMAS]}
    frozen = MediaSubmission.freeze(draft, support, "https://example.invalid")
    accepted = media_backend(monkeypatch)["validate_media_submission"](frozen.wire)
    assert accepted.payload["context"] == draft.context.to_dict()
