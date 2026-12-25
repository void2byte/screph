"""Immutable, human-reviewed proposal sets for instance segmentation."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from enum import StrEnum
from hashlib import sha256
from uuid import uuid4

from project_core import ArtifactStore, canonical_json_bytes
from project_core.validation import validate_sha256_digest

from .image_draft import require_stable_id
from .instance_mask import BinaryInstanceMask, INSTANCE_MASK_FORMAT

SEGMENTATION_PROPOSAL_SET_FORMAT = "screph.segmentation-proposal-set.v1"
SEGMENTATION_PROPOSAL_DECISIONS_FORMAT = "screph.segmentation-proposal-decisions.v3"
SEGMENTATION_PROPOSAL_DECISION_HEAD_FORMAT = (
    "screph.segmentation-proposal-decision-head.v3"
)


class SegmentationProposalDecisionKind(StrEnum):
    ACCEPT = "accept"
    REJECT = "reject"
    UNSURE = "unsure"


class SegmentationProposalDecisionOperation(StrEnum):
    INITIAL = "initial"
    RESOLVE_UNSURE = "resolve_unsure"
    CORRECT_TERMINAL = "correct_terminal"


@dataclass(frozen=True, slots=True)
class NewSegmentationProposal:
    sample_id: str
    class_id: str
    confidence: float
    mask: BinaryInstanceMask

    def __post_init__(self) -> None:
        require_stable_id(self.sample_id, "sample_id")
        require_stable_id(self.class_id, "class_id")
        confidence = float(self.confidence)
        if not 0.0 <= confidence <= 1.0:
            raise ValueError("proposal confidence must be in 0..1")
        object.__setattr__(self, "confidence", confidence)
        if not isinstance(self.mask, BinaryInstanceMask):
            raise TypeError("proposal mask must be BinaryInstanceMask")


@dataclass(frozen=True, slots=True)
class SegmentationProposal:
    proposal_id: str
    sample_id: str
    class_id: str
    confidence: float
    mask_ref: str
    mask_digest: str
    mask_area: int
    source_ref: str


@dataclass(frozen=True, slots=True)
class SegmentationProposalSet:
    proposal_set_id: str
    draft_id: str
    draft_revision: int
    input_digest: str
    sample_inputs: tuple[Mapping[str, object], ...]
    model_id: str
    model_manifest_ref: str
    model_manifest_digest: str
    provider_ref: str
    parameters: Mapping[str, object]
    proposals: tuple[SegmentationProposal, ...]
    manifest_ref: str
    manifest_digest: str
    created_at: str


@dataclass(frozen=True, slots=True)
class SegmentationProposalDecision:
    proposal_id: str
    decision: SegmentationProposalDecisionKind

    def __post_init__(self) -> None:
        require_stable_id(self.proposal_id, "proposal_id")
        object.__setattr__(
            self,
            "decision",
            SegmentationProposalDecisionKind(self.decision),
        )


@dataclass(frozen=True, slots=True)
class SegmentationProposalDecisionBatch:
    decision_id: str
    decisions: tuple[SegmentationProposalDecision, ...]
    decision_ref: str
    decision_digest: str
    head_ref: str
    head_digest: str
    decided_at: str


def create_segmentation_proposal_set(
    artifacts: ArtifactStore,
    *,
    draft_id: str,
    draft_revision: int,
    sample_inputs: Sequence[Mapping[str, object]],
    model_id: str,
    model_manifest_ref: str,
    model_manifest_digest: str,
    provider_ref: str,
    parameters: Mapping[str, object],
    proposals: Sequence[NewSegmentationProposal],
) -> SegmentationProposalSet:
    if not isinstance(artifacts, ArtifactStore):
        raise TypeError("artifacts must be ArtifactStore")
    require_stable_id(draft_id, "draft_id")
    require_stable_id(model_id, "model_id")
    require_stable_id(provider_ref, "provider_ref")
    if isinstance(draft_revision, bool) or not isinstance(draft_revision, int):
        raise TypeError("draft_revision must be an integer")
    if draft_revision < 0:
        raise ValueError("draft_revision must be non-negative")
    validate_sha256_digest(model_manifest_digest)
    if artifacts.current_digest(model_manifest_ref) != model_manifest_digest:
        raise ValueError("proposal model manifest digest changed")
    if not isinstance(parameters, Mapping):
        raise TypeError("proposal parameters must be a mapping")
    candidates = tuple(proposals)
    if not all(isinstance(item, NewSegmentationProposal) for item in candidates):
        raise TypeError("proposals must contain NewSegmentationProposal values")
    if not all(isinstance(item, Mapping) for item in sample_inputs):
        raise TypeError("sample_inputs must contain mappings")
    inputs = [dict(item) for item in sample_inputs]
    sample_ids = tuple(str(item.get("sample_id") or "") for item in inputs)
    if not sample_ids or len(sample_ids) != len(set(sample_ids)):
        raise ValueError("sample_inputs must identify unique samples")
    for sample_id in sample_ids:
        require_stable_id(sample_id, "sample_id")
    if any(candidate.sample_id not in sample_ids for candidate in candidates):
        raise ValueError("proposal refers to an unknown sample input")
    input_payload = {
        "draft_id": draft_id,
        "draft_revision": draft_revision,
        "samples": inputs,
    }
    input_digest = f"sha256:{sha256(canonical_json_bytes(input_payload)).hexdigest()}"

    set_token = uuid4().hex
    proposal_set_id = f"proposal-set:{set_token}"
    draft_token = sha256(draft_id.encode("utf-8")).hexdigest()[:20]
    prefix = f"datasets/derived-proposals/{draft_token}/{set_token}"
    created_at = _utc_now()
    resolved: list[SegmentationProposal] = []
    seen_ids: set[str] = set()
    for candidate in candidates:
        identity_digest = sha256(
            b"\0".join(
                (
                    model_manifest_digest.encode("utf-8"),
                    candidate.sample_id.encode("utf-8"),
                    candidate.class_id.encode("utf-8"),
                    candidate.mask.to_bytes(),
                )
            )
        ).hexdigest()
        proposal_id = f"proposal:{identity_digest[:40]}"
        if proposal_id in seen_ids:
            raise ValueError("proposal provider returned duplicate masks")
        seen_ids.add(proposal_id)
        mask_record = artifacts.write_bytes(
            f"{prefix}/masks/{identity_digest}.scmask",
            candidate.mask.to_bytes(),
            media_type="application/x-screph-instance-mask",
            file_ext="scmask",
            producer="learning_data.segmentation_proposals",
            metadata={"format": INSTANCE_MASK_FORMAT},
        )
        resolved.append(
            SegmentationProposal(
                proposal_id=proposal_id,
                sample_id=candidate.sample_id,
                class_id=candidate.class_id,
                confidence=candidate.confidence,
                mask_ref=mask_record.artifact_ref,
                mask_digest=mask_record.content_sha256,
                mask_area=candidate.mask.area,
                source_ref=(f"proposal-source:{set_token}:{identity_digest[:40]}"),
            )
        )

    manifest_payload = {
        "format": SEGMENTATION_PROPOSAL_SET_FORMAT,
        "proposal_set_id": proposal_set_id,
        "draft_id": draft_id,
        "draft_revision": draft_revision,
        "input_digest": input_digest,
        "sample_inputs": inputs,
        "model_id": model_id,
        "model_manifest_ref": model_manifest_ref,
        "model_manifest_digest": model_manifest_digest,
        "provider_ref": provider_ref,
        "parameters": dict(parameters),
        "proposals": [
            {
                "proposal_id": item.proposal_id,
                "sample_id": item.sample_id,
                "class_id": item.class_id,
                "confidence": item.confidence,
                "mask_ref": item.mask_ref,
                "mask_digest": item.mask_digest,
                "mask_area": item.mask_area,
                "source_ref": item.source_ref,
            }
            for item in resolved
        ],
        "created_at": created_at,
    }
    manifest_record = artifacts.write_json(
        f"{prefix}/manifest.json",
        manifest_payload,
        producer="learning_data.segmentation_proposals",
    )
    return SegmentationProposalSet(
        proposal_set_id=proposal_set_id,
        draft_id=draft_id,
        draft_revision=draft_revision,
        input_digest=input_digest,
        sample_inputs=tuple(inputs),
        model_id=model_id,
        model_manifest_ref=model_manifest_ref,
        model_manifest_digest=model_manifest_digest,
        provider_ref=provider_ref,
        parameters=dict(parameters),
        proposals=tuple(resolved),
        manifest_ref=manifest_record.artifact_ref,
        manifest_digest=manifest_record.content_sha256,
        created_at=created_at,
    )


def load_segmentation_proposal_set(
    artifacts: ArtifactStore,
    manifest_ref: str,
    *,
    expected_digest: str | None = None,
) -> SegmentationProposalSet:
    """Restore one immutable proposal set and verify its artifact bindings."""

    if not isinstance(artifacts, ArtifactStore):
        raise TypeError("artifacts must be ArtifactStore")
    current_digest = artifacts.current_digest(manifest_ref)
    if current_digest is None:
        raise FileNotFoundError(manifest_ref)
    if expected_digest is not None and current_digest != expected_digest:
        raise ValueError("proposal set manifest digest changed")
    payload = artifacts.load_json(manifest_ref)
    if (
        not isinstance(payload, Mapping)
        or payload.get("format") != SEGMENTATION_PROPOSAL_SET_FORMAT
    ):
        raise ValueError("proposal set manifest format is unsupported")

    proposal_set_id = str(payload.get("proposal_set_id") or "")
    draft_id = str(payload.get("draft_id") or "")
    model_id = str(payload.get("model_id") or "")
    provider_ref = str(payload.get("provider_ref") or "")
    for value, name in (
        (proposal_set_id, "proposal_set_id"),
        (draft_id, "draft_id"),
        (model_id, "model_id"),
        (provider_ref, "provider_ref"),
    ):
        require_stable_id(value, name)
    draft_revision = payload.get("draft_revision")
    if (
        isinstance(draft_revision, bool)
        or not isinstance(draft_revision, int)
        or draft_revision < 0
    ):
        raise ValueError("proposal set draft revision is invalid")
    input_digest = validate_sha256_digest(str(payload.get("input_digest") or ""))
    model_manifest_ref = str(payload.get("model_manifest_ref") or "")
    model_manifest_digest = validate_sha256_digest(
        str(payload.get("model_manifest_digest") or "")
    )
    if artifacts.current_digest(model_manifest_ref) != model_manifest_digest:
        raise ValueError("proposal model manifest digest changed")
    parameters = payload.get("parameters")
    sample_inputs = payload.get("sample_inputs")
    raw_proposals = payload.get("proposals")
    if not isinstance(parameters, Mapping):
        raise ValueError("proposal set parameters are invalid")
    if not isinstance(sample_inputs, list) or not all(
        isinstance(item, Mapping) for item in sample_inputs
    ):
        raise ValueError("proposal set sample inputs are invalid")
    normalized_inputs = tuple(dict(item) for item in sample_inputs)
    sample_ids = tuple(str(item.get("sample_id") or "") for item in normalized_inputs)
    if not sample_ids or len(sample_ids) != len(set(sample_ids)):
        raise ValueError("proposal set sample inputs must be unique")
    for sample_id in sample_ids:
        require_stable_id(sample_id, "sample_id")
    recalculated_input_digest = (
        "sha256:"
        + sha256(
            canonical_json_bytes(
                {
                    "draft_id": draft_id,
                    "draft_revision": draft_revision,
                    "samples": list(normalized_inputs),
                }
            )
        ).hexdigest()
    )
    if recalculated_input_digest != input_digest:
        raise ValueError("proposal set input digest is invalid")
    if not isinstance(raw_proposals, list) or not all(
        isinstance(item, Mapping) for item in raw_proposals
    ):
        raise ValueError("proposal list is invalid")

    proposals: list[SegmentationProposal] = []
    seen_ids: set[str] = set()
    for raw in raw_proposals:
        proposal_id = str(raw.get("proposal_id") or "")
        sample_id = str(raw.get("sample_id") or "")
        class_id = str(raw.get("class_id") or "")
        source_ref = str(raw.get("source_ref") or "")
        for value, name in (
            (proposal_id, "proposal_id"),
            (sample_id, "sample_id"),
            (class_id, "class_id"),
            (source_ref, "source_ref"),
        ):
            require_stable_id(value, name)
        if sample_id not in sample_ids:
            raise ValueError("proposal refers to an unknown sample input")
        if proposal_id in seen_ids:
            raise ValueError("proposal IDs must be unique")
        seen_ids.add(proposal_id)
        confidence = raw.get("confidence")
        mask_area = raw.get("mask_area")
        if (
            isinstance(confidence, bool)
            or not isinstance(confidence, (int, float))
            or not 0.0 <= float(confidence) <= 1.0
        ):
            raise ValueError("proposal confidence is invalid")
        if (
            isinstance(mask_area, bool)
            or not isinstance(mask_area, int)
            or mask_area < 0
        ):
            raise ValueError("proposal mask area is invalid")
        mask_ref = str(raw.get("mask_ref") or "")
        mask_digest = validate_sha256_digest(str(raw.get("mask_digest") or ""))
        if artifacts.current_digest(mask_ref) != mask_digest:
            raise ValueError("proposal mask digest changed")
        proposals.append(
            SegmentationProposal(
                proposal_id=proposal_id,
                sample_id=sample_id,
                class_id=class_id,
                confidence=float(confidence),
                mask_ref=mask_ref,
                mask_digest=mask_digest,
                mask_area=mask_area,
                source_ref=source_ref,
            )
        )

    created_at = str(payload.get("created_at") or "")
    if not created_at:
        raise ValueError("proposal set creation time is missing")
    return SegmentationProposalSet(
        proposal_set_id=proposal_set_id,
        draft_id=draft_id,
        draft_revision=draft_revision,
        input_digest=input_digest,
        sample_inputs=normalized_inputs,
        model_id=model_id,
        model_manifest_ref=model_manifest_ref,
        model_manifest_digest=model_manifest_digest,
        provider_ref=provider_ref,
        parameters=dict(parameters),
        proposals=tuple(proposals),
        manifest_ref=manifest_ref,
        manifest_digest=current_digest,
        created_at=created_at,
    )


def list_segmentation_proposal_sets(
    artifacts: ArtifactStore,
    *,
    draft_id: str,
) -> tuple[SegmentationProposalSet, ...]:
    """Discover manifests using the immutable-directory pattern used by models."""

    if not isinstance(artifacts, ArtifactStore):
        raise TypeError("artifacts must be ArtifactStore")
    require_stable_id(draft_id, "draft_id")
    draft_token = sha256(draft_id.encode("utf-8")).hexdigest()[:20]
    root = artifacts.root_dir / "datasets" / "derived-proposals" / draft_token
    if not root.is_dir():
        return ()
    proposal_sets = tuple(
        load_segmentation_proposal_set(
            artifacts,
            path.relative_to(artifacts.root_dir).as_posix(),
        )
        for path in root.glob("*/manifest.json")
    )
    if any(item.draft_id != draft_id for item in proposal_sets):
        raise ValueError("proposal directory contains a different draft")
    return tuple(
        sorted(
            proposal_sets,
            key=lambda item: (item.created_at, item.proposal_set_id),
            reverse=True,
        )
    )


def load_segmentation_proposal_decisions(
    artifacts: ArtifactStore,
    proposal_set: SegmentationProposalSet,
) -> dict[str, SegmentationProposalDecisionKind]:
    """Return the current immutable decision projection for a proposal set."""

    if not isinstance(artifacts, ArtifactStore):
        raise TypeError("artifacts must be ArtifactStore")
    if not isinstance(proposal_set, SegmentationProposalSet):
        raise TypeError("proposal_set must be SegmentationProposalSet")
    head_ref = proposal_set.manifest_ref.rsplit("/", 1)[0] + "/decision-head.json"
    if artifacts.current_digest(head_ref) is None:
        return {}
    head = artifacts.load_json(head_ref)
    if (
        not isinstance(head, Mapping)
        or head.get("format") != SEGMENTATION_PROPOSAL_DECISION_HEAD_FORMAT
        or head.get("proposal_set_ref") != proposal_set.manifest_ref
        or head.get("proposal_set_digest") != proposal_set.manifest_digest
        or not isinstance(head.get("decisions"), Mapping)
    ):
        raise ValueError("proposal decision head does not match its set")
    proposal_ids = {item.proposal_id for item in proposal_set.proposals}
    resolved: dict[str, SegmentationProposalDecisionKind] = {}
    for proposal_id, raw in head["decisions"].items():
        if proposal_id not in proposal_ids or not isinstance(raw, Mapping):
            raise ValueError("proposal decision head contains an invalid decision")
        decision_ref = str(raw.get("decision_ref") or "")
        decision_digest = validate_sha256_digest(str(raw.get("decision_digest") or ""))
        if artifacts.current_digest(decision_ref) != decision_digest:
            raise ValueError("proposal decision artifact digest changed")
        decision = SegmentationProposalDecisionKind(str(raw.get("decision") or ""))
        operation = SegmentationProposalDecisionOperation(
            str(raw.get("operation") or "")
        )
        supersedes = raw.get("supersedes")
        correction_reason = raw.get("correction_reason")
        if operation is SegmentationProposalDecisionOperation.INITIAL:
            if supersedes is not None or correction_reason is not None:
                raise ValueError("initial proposal decision lineage is invalid")
        else:
            if not isinstance(supersedes, Mapping):
                raise ValueError("proposal decision supersession is invalid")
            previous_kind = SegmentationProposalDecisionKind(
                str(supersedes.get("decision") or "")
            )
            previous_ref = str(supersedes.get("decision_ref") or "")
            previous_digest = validate_sha256_digest(
                str(supersedes.get("decision_digest") or "")
            )
            if artifacts.current_digest(previous_ref) != previous_digest:
                raise ValueError("superseded proposal decision digest changed")
            if operation is SegmentationProposalDecisionOperation.RESOLVE_UNSURE:
                if (
                    previous_kind is not SegmentationProposalDecisionKind.UNSURE
                    or decision is SegmentationProposalDecisionKind.UNSURE
                    or correction_reason is not None
                ):
                    raise ValueError("unsure proposal resolution is invalid")
            elif (
                previous_kind
                not in {
                    SegmentationProposalDecisionKind.ACCEPT,
                    SegmentationProposalDecisionKind.REJECT,
                }
                or decision
                not in {
                    SegmentationProposalDecisionKind.ACCEPT,
                    SegmentationProposalDecisionKind.REJECT,
                }
                or decision is previous_kind
                or not isinstance(correction_reason, str)
                or not correction_reason
            ):
                raise ValueError("terminal proposal correction is invalid")
            else:
                require_stable_id(correction_reason, "correction_reason")
        resolved[str(proposal_id)] = decision
    return resolved


def record_segmentation_proposal_decisions(
    artifacts: ArtifactStore,
    proposal_set: SegmentationProposalSet,
    decisions: Sequence[SegmentationProposalDecision],
    *,
    actor_ref: str = "actor:human:local",
) -> SegmentationProposalDecisionBatch:
    """Record initial decisions or resolve earlier ``unsure`` decisions."""

    return _record_segmentation_proposal_decisions(
        artifacts,
        proposal_set,
        decisions,
        actor_ref=actor_ref,
        correction_reason=None,
    )


def correct_segmentation_proposal_decisions(
    artifacts: ArtifactStore,
    proposal_set: SegmentationProposalSet,
    decisions: Sequence[SegmentationProposalDecision],
    *,
    actor_ref: str = "actor:human:local",
    correction_reason: str = "human_review",
) -> SegmentationProposalDecisionBatch:
    """Replace terminal accept/reject decisions with explicit immutable lineage."""

    require_stable_id(correction_reason, "correction_reason")
    return _record_segmentation_proposal_decisions(
        artifacts,
        proposal_set,
        decisions,
        actor_ref=actor_ref,
        correction_reason=correction_reason,
    )


def _record_segmentation_proposal_decisions(
    artifacts: ArtifactStore,
    proposal_set: SegmentationProposalSet,
    decisions: Sequence[SegmentationProposalDecision],
    *,
    actor_ref: str,
    correction_reason: str | None,
) -> SegmentationProposalDecisionBatch:
    if not isinstance(artifacts, ArtifactStore):
        raise TypeError("artifacts must be ArtifactStore")
    if not isinstance(proposal_set, SegmentationProposalSet):
        raise TypeError("proposal_set must be SegmentationProposalSet")
    require_stable_id(actor_ref, "actor_ref")
    items = tuple(decisions)
    if not items:
        raise ValueError("at least one proposal decision is required")
    if not all(isinstance(item, SegmentationProposalDecision) for item in items):
        raise TypeError("decisions must contain SegmentationProposalDecision values")
    ids = tuple(item.proposal_id for item in items)
    if len(ids) != len(set(ids)):
        raise ValueError("proposal decisions must be unique")
    proposal_ids = {item.proposal_id for item in proposal_set.proposals}
    unknown = tuple(item for item in ids if item not in proposal_ids)
    if unknown:
        raise KeyError(unknown[0])
    if artifacts.current_digest(proposal_set.manifest_ref) != (
        proposal_set.manifest_digest
    ):
        raise ValueError("proposal set manifest digest changed")

    prefix = proposal_set.manifest_ref.rsplit("/", 1)[0]
    head_ref = f"{prefix}/decision-head.json"
    current_head_digest = artifacts.current_digest(head_ref)
    if current_head_digest is None:
        revision = 1
        resolved: dict[str, object] = {}
    else:
        current_head = artifacts.load_json(head_ref)
        if (
            not isinstance(current_head, Mapping)
            or current_head.get("format") != SEGMENTATION_PROPOSAL_DECISION_HEAD_FORMAT
            or current_head.get("proposal_set_ref") != proposal_set.manifest_ref
            or current_head.get("proposal_set_digest") != proposal_set.manifest_digest
        ):
            raise ValueError("proposal decision head does not match its set")
        revision = int(current_head["revision"]) + 1
        raw_resolved = current_head.get("decisions")
        if not isinstance(raw_resolved, Mapping):
            raise ValueError("proposal decision head is invalid")
        resolved = dict(raw_resolved)
    superseded: dict[str, dict[str, str]] = {}
    operations: dict[str, SegmentationProposalDecisionOperation] = {}
    for item in items:
        previous = resolved.get(item.proposal_id)
        if previous is None:
            if correction_reason is not None:
                raise ValueError(
                    "terminal proposal correction requires an existing decision: "
                    f"{item.proposal_id}"
                )
            operations[item.proposal_id] = SegmentationProposalDecisionOperation.INITIAL
            continue
        if not isinstance(previous, Mapping):
            raise ValueError("proposal decision head is invalid")
        previous_kind = SegmentationProposalDecisionKind(
            str(previous.get("decision") or "")
        )
        if correction_reason is None:
            if (
                previous_kind is not SegmentationProposalDecisionKind.UNSURE
                or item.decision is SegmentationProposalDecisionKind.UNSURE
            ):
                raise ValueError(
                    "proposal already has a decision and it is terminal: "
                    f"{item.proposal_id}"
                )
            operations[item.proposal_id] = (
                SegmentationProposalDecisionOperation.RESOLVE_UNSURE
            )
        else:
            if (
                previous_kind
                not in {
                    SegmentationProposalDecisionKind.ACCEPT,
                    SegmentationProposalDecisionKind.REJECT,
                }
                or item.decision
                not in {
                    SegmentationProposalDecisionKind.ACCEPT,
                    SegmentationProposalDecisionKind.REJECT,
                }
                or item.decision is previous_kind
            ):
                raise ValueError(
                    "terminal proposal correction must change accept to reject "
                    f"or reject to accept: {item.proposal_id}"
                )
            operations[item.proposal_id] = (
                SegmentationProposalDecisionOperation.CORRECT_TERMINAL
            )
        superseded[item.proposal_id] = {
            "decision": previous_kind.value,
            "decision_ref": str(previous["decision_ref"]),
            "decision_digest": str(previous["decision_digest"]),
        }

    decision_token = uuid4().hex
    decision_id = f"proposal-decision:{decision_token}"
    decided_at = _utc_now()
    decision_payload = {
        "format": SEGMENTATION_PROPOSAL_DECISIONS_FORMAT,
        "decision_id": decision_id,
        "proposal_set_ref": proposal_set.manifest_ref,
        "proposal_set_digest": proposal_set.manifest_digest,
        "actor_ref": actor_ref,
        "decisions": [
            {
                "proposal_id": item.proposal_id,
                "decision": item.decision.value,
                "operation": operations[item.proposal_id].value,
                "supersedes": superseded.get(item.proposal_id),
                "correction_reason": (
                    correction_reason
                    if operations[item.proposal_id]
                    is SegmentationProposalDecisionOperation.CORRECT_TERMINAL
                    else None
                ),
            }
            for item in items
        ],
        "decided_at": decided_at,
    }
    decision_record = artifacts.write_json(
        f"{prefix}/decisions/{decision_token}.json",
        decision_payload,
        producer="learning_data.segmentation_proposals",
    )
    resolved.update(
        {
            item.proposal_id: {
                "decision": item.decision.value,
                "operation": operations[item.proposal_id].value,
                "decision_ref": decision_record.artifact_ref,
                "decision_digest": decision_record.content_sha256,
                "actor_ref": actor_ref,
                "decided_at": decided_at,
                "supersedes": superseded.get(item.proposal_id),
                "correction_reason": (
                    correction_reason
                    if operations[item.proposal_id]
                    is SegmentationProposalDecisionOperation.CORRECT_TERMINAL
                    else None
                ),
            }
            for item in items
        }
    )
    head_payload = {
        "format": SEGMENTATION_PROPOSAL_DECISION_HEAD_FORMAT,
        "proposal_set_ref": proposal_set.manifest_ref,
        "proposal_set_digest": proposal_set.manifest_digest,
        "revision": revision,
        "previous_digest": current_head_digest,
        "decisions": resolved,
        "updated_at": decided_at,
    }
    if current_head_digest is None:
        head_record = artifacts.write_json(
            head_ref,
            head_payload,
            producer="learning_data.segmentation_proposals",
        )
    else:
        head_record = artifacts.replace_json(
            head_ref,
            head_payload,
            expected_current_digest=current_head_digest,
            producer="learning_data.segmentation_proposals",
        )
    return SegmentationProposalDecisionBatch(
        decision_id=decision_id,
        decisions=items,
        decision_ref=decision_record.artifact_ref,
        decision_digest=decision_record.content_sha256,
        head_ref=head_record.artifact_ref,
        head_digest=head_record.content_sha256,
        decided_at=decided_at,
    )


def _utc_now() -> str:
    return datetime.now(UTC).isoformat().replace("+00:00", "Z")


__all__ = [
    "NewSegmentationProposal",
    "SEGMENTATION_PROPOSAL_DECISION_HEAD_FORMAT",
    "SEGMENTATION_PROPOSAL_DECISIONS_FORMAT",
    "SEGMENTATION_PROPOSAL_SET_FORMAT",
    "SegmentationProposal",
    "SegmentationProposalDecision",
    "SegmentationProposalDecisionBatch",
    "SegmentationProposalDecisionKind",
    "SegmentationProposalDecisionOperation",
    "SegmentationProposalSet",
    "correct_segmentation_proposal_decisions",
    "create_segmentation_proposal_set",
    "list_segmentation_proposal_sets",
    "load_segmentation_proposal_decisions",
    "load_segmentation_proposal_set",
    "record_segmentation_proposal_decisions",
]
