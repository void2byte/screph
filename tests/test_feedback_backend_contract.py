"""A real desktop snapshot must survive the independently owned server contract."""

from pathlib import Path
import hashlib
import json
import runpy
import sys
from types import ModuleType

import pytest

from feedback.draft import FeedbackDraft
from feedback.submission import Submission, validate_wire
from feedback.delivery_store import DeliveryStore
from ui_common.context_picker.contracts import Observation, Rect, TargetRef, canonical_bytes


SUPPORT = {"schema": "feedback-submission.v1", "context_schema": "feedback-context.v3",
           "context_schemas": ["feedback-context.v1", "feedback-context.v2", "feedback-context.v3"],
           "max_observations": 16, "max_context_bytes": 131072, "media": False,
           "policy_revision": "metadata.v6", "supported_policy_revisions": ["ui-metadata.v1", "ui-metadata.v2", "metadata.v2", "metadata.v3", "metadata.v6"],
           "recipient_scope": "synthetic-account-scope"}


def domain_observation(kind="element", source="canvas"):
    properties = {"schema": "selector-feedback.v1", "source": source, "object_kind": kind,
        "entity_kind": {"element": "selection_area", "feature": "feature", "edge": "relation"}[kind],
        "revision_status": "unknown", "selection": {"active": True, "in_set": True},
        "context": {"coordinate_space": "screenshot_raw_px", "geometry_source_fingerprint": "a" * 64,
                    "source_fingerprint": "b" * 64, "frame_fingerprint": "", "presentation_fingerprint": "",
                    "identity_status": "opaque"},
        "geometry": None if kind != "element" else {"kind": "rect",
            "bounds": {"x": -2, "y": 0, "width": 20, "height": 10},
            "point_count": 0, "closed": True, "geometry_revision": 3},
        "relation": {"kind": "hierarchy", "source_kind": "element", "target_kind": "element"}
                    if kind == "edge" else None}
    key = json.dumps(["project-1", kind, "object-1", ""], separators=(",", ":"))
    return Observation("domain-" + kind, TargetRef("domain", "selector", key, project_id="project-1"),
        "selector-session", "2026-09-26T12:00:00Z", "Объект", Rect(0, 0, 20, 10),
        canonical_bytes(properties).decode(), level="domain")


def backend_contract(monkeypatch):
    root = Path(__file__).parents[1]
    # Import only this Qt/Django-free contract, without the package's model exports.
    package = ModuleType("support_contract_boundary")
    folder = root / "WebSite/src/user_management/profile_support"
    if not folder.is_dir():
        pytest.skip("the website backend is not part of this copy")
    package.__path__ = [str(folder)]
    monkeypatch.setitem(sys.modules, package.__name__, package)
    return runpy.run_path(str(folder / "context_contract.py"),
                          run_name=package.__name__ + ".context_contract")


def test_desktop_snapshot_digest_and_content_match_backend_validator(monkeypatch):
    contract = backend_contract(monkeypatch)
    observation = Observation(
        "sample-observation", TargetRef("ui", "settings:test", "settings.navigation"),
        "settings:test", "2026-09-26T10:00:00+00:00", "Разделы настроек 🧭",
        Rect(-120, 0, 100, 50), properties_json='{"enabled":true,"kind":"widget"}',
    )
    draft = FeedbackDraft("Сообщение пользователя", observations=(observation,))
    support = {"schema": "feedback-submission.v1", "context_schema": "feedback-context.v3",
               "context_schemas": ["feedback-context.v3"],
               "max_observations": 16, "max_context_bytes": 131072, "media": False,
               "policy_revision": "ui-metadata.v2", "supported_policy_revisions": ["ui-metadata.v2"],
               "recipient_scope": "synthetic-account-scope"}
    submission = Submission.freeze(draft, support, "https://example.invalid")
    accepted = contract["validate_submission"](submission.wire)
    assert str(accepted.key) == submission.wire["idempotency_key"]
    assert accepted.sha256 == submission.wire["sha256"]
    assert accepted.payload["context"] == draft.delivery_context.to_dict()
    assert accepted.payload["body"] == draft.text


def test_code_v3_preserves_exact_unicode_excerpt_and_requires_explicit_policy(monkeypatch):
    excerpt = " \t😀\r\nline \t "
    host, document = "a" * 32, "b" * 32
    properties = {"schema": "editor-feedback.v1", "host_token": host,
        "document_token": document, "generation": 1, "document_version": 2,
        "revision_status": "exact", "language": "python",
        "range": {"start_line": 1, "start_column": 1, "end_line": 2, "end_column": 8},
        "excerpt": excerpt, "excerpt_sha256": hashlib.sha256(excerpt.encode()).hexdigest()}
    code = Observation("code-1", TargetRef("code", "codegen",
        json.dumps([host, document], separators=(",", ":")), "1:2", "project-navigation-1"),
        "codegen:" + host, "2026-09-26T12:00:00Z", "Selected code", Rect(1, 2, 80, 20),
        canonical_bytes(properties).decode(), level="code")
    draft = FeedbackDraft(observations=(domain_observation(), code))
    support = {**SUPPORT, "policy_revision": "metadata.v3",
               "supported_policy_revisions": ["ui-metadata.v1", "metadata.v2", "metadata.v3"]}
    frozen = Submission.freeze(draft, support, "https://example.invalid")
    assert frozen.wire["policy_revision"] == "metadata.v3"
    accepted = backend_contract(monkeypatch)["validate_submission"](frozen.wire)
    assert accepted.payload["context"] == draft.context.to_dict()
    assert json.loads(accepted.payload["context"]["observations"][1]["properties_json"])["excerpt"] == excerpt
    with pytest.raises(ValueError):
        Submission.freeze(draft, {**SUPPORT, "supported_policy_revisions": ["ui-metadata.v2"]},
                          "https://example.invalid")


@pytest.mark.parametrize("kind", ["element", "feature", "edge"])
@pytest.mark.parametrize("source", ["canvas", "tree", "selection"])
def test_domain_and_ui_share_metadata_policy_and_round_trip_exactly(monkeypatch, kind, source):
    ui = Observation("ui", TargetRef("ui", "main", "button"), "main", "today", "Кнопка",
                     Rect(0, 0, 10, 10), '{"enabled":true,"kind":"button"}')
    draft = FeedbackDraft(observations=(ui, domain_observation(kind, source)))
    submission = Submission.freeze(draft, SUPPORT, "https://example.invalid")
    assert submission.wire["policy_revision"] == "metadata.v6"
    accepted = backend_contract(monkeypatch)["validate_submission"](submission.wire)
    assert accepted.payload["context"] == draft.delivery_context.to_dict()
    assert accepted.sha256 == submission.wire["sha256"]


@pytest.mark.parametrize("mutation", [
    lambda item, prop: prop.update(name="private name"),
    lambda item, prop: prop.update(source="unbounded source"),
    lambda item, prop: prop.update(entity_kind="feature"),
    lambda item, prop: prop.update(revision_status="exact"),
    lambda item, prop: item["target"].update(revision="guessed revision"),
    lambda item, prop: item["target"].update(project_id="other-project"),
    lambda item, prop: item["target"].update(key='["project-1","feature","object-1",""]'),
    lambda item, prop: prop["context"].update(source_fingerprint="C:/private/file.png"),
    lambda item, prop: prop["context"].update(identity_status="exact"),
    lambda item, prop: prop["context"].update(coordinate_space="file_px"),
    lambda item, prop: prop["context"].update(frame_fingerprint="A" * 64),
    lambda item, prop: prop["selection"].update(active=1),
    lambda item, prop: prop["geometry"].update(point_count=8193),
    lambda item, prop: prop["geometry"].update(geometry_revision=2**53),
    lambda item, prop: prop["geometry"]["bounds"].update(x=10**400),
    lambda item, prop: prop["geometry"]["bounds"].update(width=-1),
    lambda item, prop: prop.update(geometry=None),
    lambda item, prop: prop.update(relation={"kind": "hierarchy"}),
])
def test_both_boundaries_reject_malformed_domain_metadata(monkeypatch, mutation):
    wire = Submission.freeze(FeedbackDraft(observations=(domain_observation(),)),
                             SUPPORT, "https://example.invalid").wire
    item = wire["context"]["observations"][0]
    properties = json.loads(item["properties_json"])
    mutation(item, properties)
    item["properties_json"] = canonical_bytes(properties).decode()
    wire["sha256"] = hashlib.sha256(canonical_bytes({k: v for k, v in wire.items()
                                if k not in {"sha256", "idempotency_key"}})).hexdigest()
    with pytest.raises(ValueError):
        validate_wire(wire, SUPPORT)
    with pytest.raises(ValueError):
        backend_contract(monkeypatch)["validate_submission"](wire)


@pytest.mark.parametrize("field", ["project_id", "object_id"])
@pytest.mark.parametrize("token,accepted", [
    ("C:/private/project.json", False), ("folder/object", False),
    (r"folder\object", False), ("private object", False),
    ("объект", False), ("id\n", False), ("a" * 257, False),
    ("45fd2815-1e4a-492e-a5a4-1f44b0a586b9", True),
    ("feat_a2B9_017", True),
])
def test_domain_ids_are_bounded_ascii_tokens_on_both_boundaries(monkeypatch, field, token, accepted):
    wire = Submission.freeze(FeedbackDraft(observations=(domain_observation(),)),
                             SUPPORT, "https://example.invalid").wire
    target = wire["context"]["observations"][0]["target"]
    key = json.loads(target["key"])
    key[0 if field == "project_id" else 2] = token
    target["project_id"] = key[0]
    target["key"] = json.dumps(key, ensure_ascii=False, separators=(",", ":"))
    wire["sha256"] = hashlib.sha256(canonical_bytes({k: v for k, v in wire.items()
                                if k not in {"sha256", "idempotency_key"}})).hexdigest()
    server_validate = backend_contract(monkeypatch)["validate_submission"]
    if accepted:
        assert validate_wire(wire, SUPPORT)["context"]["observations"][0]["target"] == target
        assert server_validate(wire).payload["context"]["observations"][0]["target"] == target
    else:
        with pytest.raises(ValueError):
            validate_wire(wire, SUPPORT)
        with pytest.raises(ValueError):
            server_validate(wire)


def test_domain_requires_explicit_capability_and_old_policy_retries_are_immutable(tmp_path):
    old_support = {key: value for key, value in SUPPORT.items() if key != "supported_policy_revisions"}
    old_support["policy_revision"] = "ui-metadata.v1"
    domain_draft = FeedbackDraft(observations=(domain_observation(),))
    with pytest.raises(ValueError):
        Submission.freeze(domain_draft, old_support, "https://example.invalid")
    implicit_v2 = {**old_support, "policy_revision": "metadata.v2"}
    with pytest.raises(ValueError):
        Submission.freeze(domain_draft, implicit_v2, "https://example.invalid")
    with pytest.raises(ValueError):
        Submission.freeze(domain_draft, {**old_support, "supported_policy_revisions": None}, "https://example.invalid")
    ui = Observation("ui", TargetRef("ui", "main", "button"), "main", "today", "Кнопка",
                     Rect(0, 0, 10, 10), '{"enabled":true,"kind":"button"}')
    draft = FeedbackDraft(observations=(ui,))
    with pytest.raises(ValueError):
        Submission.freeze(draft, old_support, "https://example.invalid")
    frozen = Submission.freeze(draft, SUPPORT, "https://example.invalid")
    store = DeliveryStore(tmp_path / "pending.json")
    store.save(frozen)
    loaded, accepted = store.load()
    validate_wire(loaded.wire, SUPPORT)
    assert not accepted and loaded.wire_bytes == frozen.wire_bytes
    assert loaded.matches(draft, SUPPORT, "https://example.invalid")
    assert Submission.freeze(draft, SUPPORT, "https://example.invalid").wire["policy_revision"] == "ui-metadata.v2"
    with pytest.raises(ValueError):
        validate_wire(loaded.wire, {**SUPPORT, "supported_policy_revisions": ["metadata.v2"]})
