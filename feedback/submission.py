"""Immutable, metadata-only support delivery contract (no credentials)."""

from dataclasses import dataclass
import hashlib
import json
from uuid import UUID, uuid4

from ui_common.context_picker.contracts import ContextEnvelope, ProjectedUIObservation, canonical_bytes
from .draft import MAX_DELIVERY_TEXT, FeedbackDraft
from .domain_policy import validate_domain_metadata
from .code_policy import validate_code_metadata
from .server_support import additional_schemas, for_server, required_schemas
from .ui_selection import validate_projected_ui

SCHEMA = "feedback-submission.v1"
UI_POLICY = "ui-metadata.v1"
UI_PROJECTED_POLICY = "ui-metadata.v2"
POLICY = "metadata.v2"
CODE_POLICY = "metadata.v3"
ARTIFACT_POLICY = "metadata.v4"
EXTENDED_POLICY = "metadata.v5"
PROJECTED_POLICY = "metadata.v6"
ARTIFACT_SCHEMAS = ("learning-artifact-feedback.v1", "cv-run-feedback.v1")
EXTENDED_SCHEMAS = ("cv-result-feedback.v1", "learning-entity-feedback.v1",
                    "selector-group-feedback.v1", "capture-track-feedback.v1")
SUPPORTED_POLICIES = (UI_POLICY, POLICY, CODE_POLICY, ARTIFACT_POLICY,
                      EXTENDED_POLICY, UI_PROJECTED_POLICY, PROJECTED_POLICY)
CONTEXT_SCHEMAS = ("feedback-context.v1", "feedback-context.v2", "feedback-context.v3")


def supported_context_schemas(value):
    schemas = value.get("context_schemas", [value.get("context_schema")])
    if (type(schemas) is not list or not 1 <= len(schemas) <= 3
            or any(type(item) is not str or item not in CONTEXT_SCHEMAS for item in schemas)
            or len(set(schemas)) != len(schemas) or value.get("context_schema") not in schemas):
        raise ValueError("Context schema capability unavailable")
    return schemas


def capability(value: object) -> dict:
    if (type(value) is not dict or value.get("schema") != SCHEMA
            or value.get("context_schema") not in CONTEXT_SCHEMAS
            or value.get("policy_revision") not in SUPPORTED_POLICIES or value.get("media") is not False
            or type(value.get("max_observations")) is not int
            or not 1 <= value["max_observations"] <= 16
            or type(value.get("max_context_bytes")) is not int
            or not 1 <= value["max_context_bytes"] <= 131072
            or type(value.get("recipient_scope")) is not str
            or not 1 <= len(value["recipient_scope"]) <= 128):
        raise ValueError("Context delivery capability unavailable")
    # An older UI-only capability never authorizes domain delivery.
    policies = value.get("supported_policy_revisions",
                         [UI_POLICY] if value["policy_revision"] == UI_POLICY else [])
    if (type(policies) is not list or not policies or len(policies) > 8
            or any(type(policy) is not str or policy not in SUPPORTED_POLICIES for policy in policies)
            or len(set(policies)) != len(policies) or value["policy_revision"] not in policies):
        raise ValueError("Context delivery policies unavailable")
    supported_context_schemas(value)
    additional_schemas(value)
    return dict(value)


def supported_policies(support: dict) -> list[str]:
    return support.get("supported_policy_revisions", [UI_POLICY])


def validate_identity(value):
    if (type(value["body"]) is not str or len(value["body"]) > MAX_DELIVERY_TEXT
            or value["body"] != value["body"].strip()
            or type(value["recipient_scope"]) is not str
            or not 1 <= len(value["recipient_scope"]) <= 128
            or type(value["idempotency_key"]) is not str):
        raise ValueError("Invalid submission identity or body")
    try:
        if not UUID(value["idempotency_key"]).int or str(UUID(value["idempotency_key"])) != value["idempotency_key"]:
            raise ValueError("Noncanonical UUID")
    except (ValueError, AttributeError) as exc:
        raise ValueError("Invalid submission key") from exc


@dataclass(frozen=True)
class Submission:
    """Canonical bytes prevent mutable payload changes after preview/freeze."""

    wire_bytes: bytes
    draft_id: str
    revision: int
    base_url: str
    source_sha256: str | None

    @staticmethod
    def source_digest(draft: FeedbackDraft) -> str:
        """Bind local cleanup to every captured value, including unsent state."""
        return hashlib.sha256(canonical_bytes(draft.to_dict())).hexdigest()

    @property
    def wire(self) -> dict:
        return json.loads(self.wire_bytes)

    @classmethod
    def freeze(cls, draft: FeedbackDraft, support: object, base_url: str) -> "Submission":
        support = capability(support)
        if draft.image_file_path:
            raise ValueError("Context delivery does not support image attachments")
        context = for_server(draft.delivery_context, support)
        if any(isinstance(item, ProjectedUIObservation) for item in context.observations):
            policy = (UI_PROJECTED_POLICY if context.runtime is None and all(
                item.target.kind == "ui" for item in context.observations) else PROJECTED_POLICY)
        else:
            policy = (EXTENDED_POLICY if context.runtime is not None or any(
                      json.loads(item.properties_json).get("schema") in EXTENDED_SCHEMAS for item in context.observations)
                  else ARTIFACT_POLICY if any(json.loads(item.properties_json).get("schema") in ARTIFACT_SCHEMAS
                                        for item in context.observations)
                  else CODE_POLICY if any(item.target.kind == "code" for item in context.observations)
                  else POLICY if any(item.target.kind != "ui" for item in context.observations) else UI_POLICY)
        wire = {"schema": SCHEMA, "recipient_scope": support["recipient_scope"],
                "policy_revision": policy, "body": draft.delivery_text.strip(),
                "context": context.to_dict()}
        wire["sha256"] = hashlib.sha256(canonical_bytes(wire)).hexdigest()
        wire["idempotency_key"] = str(uuid4())
        validate_wire(wire, support)
        return cls(canonical_bytes(wire), draft.draft_id, draft.revision, base_url.rstrip("/"),
                   cls.source_digest(draft))

    def matches(self, draft: FeedbackDraft, support: object, base_url: str) -> bool:
        # A restored delivery without source evidence remains retryable, but
        # its receipt cannot authorize clearing any current mutable draft.
        if self.source_sha256 is None or self.source_sha256 != self.source_digest(draft):
            return False
        candidate = self.freeze(draft, support, base_url)
        return (self.draft_id, self.revision, self.base_url, self.wire["sha256"]) == (
            candidate.draft_id, candidate.revision, candidate.base_url, candidate.wire["sha256"])


def validate_wire(value: object, support: object | None = None) -> dict:
    fields = {"schema", "recipient_scope", "policy_revision", "body", "context",
              "sha256", "idempotency_key"}
    if type(value) is not dict or set(value) != fields:
        raise ValueError("Invalid submission fields")
    if value["schema"] != SCHEMA or value["policy_revision"] not in SUPPORTED_POLICIES:
        raise ValueError("Unsupported submission policy")
    validate_identity(value)
    context = ContextEnvelope.from_dict(value["context"])
    projected = value["context"]["schema"] == "feedback-context.v3"
    if projected and value["policy_revision"] not in (UI_PROJECTED_POLICY, PROJECTED_POLICY):
        raise ValueError("Projected UI requires new metadata policy")
    if not projected and value["policy_revision"] in (UI_PROJECTED_POLICY, PROJECTED_POLICY):
        raise ValueError("Projected policy requires context v3")
    if context.runtime is not None and value["policy_revision"] not in (EXTENDED_POLICY, PROJECTED_POLICY):
        raise ValueError("Runtime identity requires metadata.v5")
    if not context.observations:
        raise ValueError("Metadata delivery requires observations")
    for item in context.observations:
        properties = json.loads(item.properties_json)
        raw_item = next(raw for raw in value["context"]["observations"] if raw["id"] == item.id)
        if raw_item["properties_json"] != item.properties_json:
            raise ValueError("Metadata must be canonical")
        if isinstance(item, ProjectedUIObservation):
            validate_projected_ui(item)
            if value["policy_revision"] == UI_PROJECTED_POLICY and (
                    context.runtime is not None or any(other.target.kind != "ui" for other in context.observations)):
                raise ValueError("UI projected policy cannot carry domain or runtime")
            continue
        if properties.get("schema") in EXTENDED_SCHEMAS and value["policy_revision"] != EXTENDED_POLICY:
            if value["policy_revision"] != PROJECTED_POLICY:
                raise ValueError("Extended observations require metadata.v5")
        if properties.get("schema") in ARTIFACT_SCHEMAS and value["policy_revision"] not in (ARTIFACT_POLICY, EXTENDED_POLICY, PROJECTED_POLICY):
            raise ValueError("Artifact observations require metadata.v4")
        if item.target.kind == "code" and value["policy_revision"] in (CODE_POLICY, ARTIFACT_POLICY, EXTENDED_POLICY, PROJECTED_POLICY):
            validate_code_metadata(item.to_dict(), properties)
            continue
        if item.target.kind == "domain" and value["policy_revision"] in (POLICY, CODE_POLICY, ARTIFACT_POLICY, EXTENDED_POLICY, PROJECTED_POLICY):
            validate_domain_metadata(item.to_dict(), properties)
            continue
        if (item.target.kind != "ui" or item.level != "ui" or item.status != "ready"
                or item.target.owner != item.surface_id
                or set(properties) not in ({"enabled", "kind"}, {"enabled", "kind", "checked"})
                or type(properties.get("enabled")) is not bool
                or ("checked" in properties and type(properties["checked"]) is not bool)
                or type(properties.get("kind")) is not str
                or properties["kind"] not in {"widget", "choice", "button", "combo", "field", "tabs", "menu", "menu_action", "tab"}):
            raise ValueError("Unsupported UI metadata policy")
    digest = hashlib.sha256(canonical_bytes({key: value[key] for key in fields
                                           if key not in {"sha256", "idempotency_key"}})).hexdigest()
    if value["sha256"] != digest:
        raise ValueError("Submission digest mismatch")
    if support is not None:
        support = capability(support)
        if (value["policy_revision"] not in supported_policies(support)
                or value["context"]["schema"] not in supported_context_schemas(support)
                or not required_schemas(context) <= additional_schemas(support)
                or value["recipient_scope"] != support["recipient_scope"]
                or len(context.observations) > support["max_observations"]
                or len(canonical_bytes(value["context"])) > support["max_context_bytes"]):
            raise ValueError("Context recipient or limits changed")
    return value


def validate_receipt(result: object, wire: dict) -> dict:
    if type(result) is not dict or type(result.get("receipt")) is not dict:
        raise ValueError("Missing delivery receipt")
    receipt = result["receipt"]
    expected = {"schema": "feedback-receipt.v1", "key": wire["idempotency_key"],
                "sha256": wire["sha256"], "recipient_scope": wire["recipient_scope"],
                "status": "accepted"}
    if (set(receipt) != {*expected, "thread_id", "message_id"}
            or any(receipt.get(key) != value for key, value in expected.items())
            or any(type(receipt.get(key)) is not int or receipt[key] <= 0
                   for key in ("thread_id", "message_id"))):
        raise ValueError("Delivery receipt mismatch")
    thread = result.get("thread")
    if type(thread) is not dict or type(thread.get("messages")) is not list:
        raise ValueError("Delivery receipt thread mismatch")
    return dict(receipt)
