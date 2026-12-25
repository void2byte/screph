"""Frozen media manifests. Pixel bytes stay in the owned content-addressed store."""

import hashlib
import json
from uuid import uuid4

from ui_common.context_picker.contracts import ContextEnvelope, ProjectedUIObservation, canonical_bytes
from .submission import (Submission, validate_wire, validate_identity, SCHEMA as METADATA_SCHEMA,
                         EXTENDED_POLICY, PROJECTED_POLICY, CONTEXT_SCHEMAS, supported_context_schemas)
from .server_support import additional_schemas, for_server, required_schemas
from .media_contract import (MediaDescriptor, MAX_MEDIA, MAX_MEDIA_BYTES, MAX_PIXELS, MAX_SIDE, validate_media_kind,
                             validate_media_set, validate_visual)

SCHEMA = "feedback-submission.v2"
POLICY = "reviewed-media.v1"


def media_capability(value):
    if (type(value) is not dict or value.get("schema") != SCHEMA
            or value.get("context_schema") not in CONTEXT_SCHEMAS
            or value.get("policy_revision") != POLICY or value.get("media") is not True
            or value.get("content_types") != ["image/png"]
            or type(value.get("recipient_scope")) is not str or not 1 <= len(value["recipient_scope"]) <= 128):
        raise ValueError("Media delivery capability unavailable")
    for key, maximum in (("max_observations", 16), ("max_context_bytes", 131072),
                         ("max_media", MAX_MEDIA), ("max_media_bytes", MAX_MEDIA_BYTES),
                         ("max_pixels", MAX_PIXELS), ("max_side", MAX_SIDE)):
        if type(value.get(key)) is not int or not 1 <= value[key] <= maximum:
            raise ValueError("Invalid media capability limits")
    policies = value.get("observation_policies")
    if (type(policies) is not list or not 1 <= len(policies) <= 16
            or any(type(item) is not str or not 1 <= len(item) <= 128 for item in policies)
            or len(set(policies)) != len(policies)):
        raise ValueError("Invalid media observation policies")
    supported_context_schemas(value)
    additional_schemas(value)
    return value


def _metadata_projection(wire):
    value = {key: wire[key] for key in ("recipient_scope", "body", "idempotency_key")}
    value.update(schema=METADATA_SCHEMA, policy_revision=(PROJECTED_POLICY if
                 wire["context"]["schema"] == "feedback-context.v3" else EXTENDED_POLICY),
                 context={**wire["context"], "observations": [item for item in wire["context"]["observations"]
                         if item["target"]["kind"] != "visual"]})
    value["sha256"] = hashlib.sha256(canonical_bytes({key: val for key, val in value.items()
                                                    if key != "idempotency_key"})).hexdigest()
    return value


def validate_media_wire(value, support=None):
    fields = {"schema", "recipient_scope", "policy_revision", "body", "context", "sha256", "idempotency_key", "media"}
    if type(value) is not dict or set(value) != fields or value["schema"] != SCHEMA or value["policy_revision"] != POLICY:
        raise ValueError("Invalid media submission fields")
    validate_identity(value)
    context = ContextEnvelope.from_dict(value["context"])
    if type(value["media"]) is not list or not value["media"]:
        raise ValueError("Media submission requires approved pixels")
    media = tuple(MediaDescriptor.from_dict(item) for item in value["media"])
    validate_media_set(media, context.observations, require_visual=True)
    # Reuse the exact identity/body and metadata boundary, without allowing visual
    # content to bypass its separate closed validator.
    projection = _metadata_projection(value)
    if projection["context"]["observations"]:
        validate_wire(projection)
    required_policies = set()
    pixels = {item.observation_id: item for item in media}
    for item, raw in zip(context.observations, value["context"]["observations"]):
        if raw["properties_json"] != item.properties_json:
            raise ValueError("Media observation properties must be canonical")
        properties = json.loads(item.properties_json)
        if item.target.kind == "visual":
            validate_visual(item.to_dict(), properties)
            validate_media_kind(pixels[item.id], properties)
        required_policies.add("ui-metadata.v1" if item.target.kind == "ui"
                              and not isinstance(item, ProjectedUIObservation) else properties.get("schema"))
    if len(canonical_bytes(value)) > 256 * 1024:
        raise ValueError("Media manifest exceeds limit")
    digest = hashlib.sha256(canonical_bytes({k: v for k, v in value.items()
                                           if k not in {"sha256", "idempotency_key"}})).hexdigest()
    if value["sha256"] != digest:
        raise ValueError("Media submission digest mismatch")
    if support is not None:
        support = media_capability(support)
        if (value["recipient_scope"] != support["recipient_scope"]
                or value["context"]["schema"] not in supported_context_schemas(support)
                or len(context.observations) > support["max_observations"]
                or len(canonical_bytes(value["context"])) > support["max_context_bytes"]
                or len(media) > support["max_media"]
                or sum(item.byte_length for item in media) > support["max_media_bytes"]
                or sum(item.width * item.height for item in media) > support["max_pixels"]
                or any(max(item.width, item.height) > support["max_side"] for item in media)
                or not required_schemas(context) <= additional_schemas(support)
                or not required_policies <= {*support["observation_policies"], *additional_schemas(support)}):
            raise ValueError("Media recipient, policy or limits changed")
    return value


class MediaSubmission(Submission):
    @classmethod
    def freeze(cls, draft, support, base_url):
        support = media_capability(support)
        if draft.image_file_path:
            raise ValueError("Legacy file attachments cannot be mixed with reviewed media")
        value = {"schema": SCHEMA, "policy_revision": POLICY, "recipient_scope": support["recipient_scope"],
                 "body": draft.delivery_text.strip(), "context": for_server(draft.delivery_context, support).to_dict(),
                 "media": [item.to_dict() for item in draft.delivery_media]}
        value["sha256"] = hashlib.sha256(canonical_bytes(value)).hexdigest()
        value["idempotency_key"] = str(uuid4())
        validate_media_wire(value, support)
        return cls(canonical_bytes(value), draft.draft_id, draft.revision, base_url.rstrip("/"),
                   cls.source_digest(draft))


def validate_submission_wire(value, support=None):
    return validate_media_wire(value, support) if type(value) is dict and value.get("schema") == SCHEMA else validate_wire(value, support)


def submission_class(value):
    return MediaSubmission if value.get("schema") == SCHEMA else Submission
