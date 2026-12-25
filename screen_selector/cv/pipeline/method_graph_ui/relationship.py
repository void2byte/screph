from __future__ import annotations

"""Evidence-backed relationship between linear and graph CV drafts.

The model has no Qt, persistence, agent, or domain-workflow dependencies.
It keeps semantic relationship, graph-to-linear projection support, graph
validity, and layout protection as separate facts.
"""

import hashlib
import json
from dataclasses import dataclass
from enum import Enum
from typing import Any, Mapping

from ..models import PipelineSpec, pipeline_spec_semantic_digest
from ..mutation_service import clone_pipeline_spec
from .adapters import graph_spec_to_pipeline_spec
from .models import (
    GraphSpec,
    graph_spec_layout_payload,
    graph_spec_semantic_digest,
)


DRAFT_RELATIONSHIP_SCHEMA_VERSION = "0.1.0"


class DraftSemanticRelation(str, Enum):
    EQUIVALENT = "equivalent"
    STALE = "stale"
    DIVERGED = "diverged"


class LinearProjectionSupport(str, Enum):
    EXPORTABLE = "exportable"
    UNSUPPORTED = "unsupported"
    INVALID = "invalid"


class DraftRelationshipState(str, Enum):
    """Compact UI projection retained for the Plan 49I vocabulary."""

    EQUIVALENT = "equivalent"
    STALE = "stale"
    DIVERGED = "diverged"
    UNSUPPORTED = "unsupported"


@dataclass(frozen=True)
class DraftRelationshipEvidence:
    schema_version: str
    semantic_relation: DraftSemanticRelation
    linear_projection: LinearProjectionSupport
    linear_semantic_digest: str
    graph_semantic_digest: str
    graph_layout_digest: str
    baseline_linear_semantic_digest: str = ""
    baseline_graph_semantic_digest: str = ""
    baseline_graph_layout_digest: str = ""
    baseline_pair_digest: str = ""
    stale_side: str = ""
    graph_semantic_local: bool = False
    graph_layout_local: bool = False
    graph_valid: bool = True
    projection_matches_current_linear: bool = False
    transition_failure_reason: str = ""
    reason_codes: tuple[str, ...] = ()
    projection_issues: tuple[str, ...] = ()
    linear_spec_id: str = ""
    graph_spec_id: str = ""
    linear_revision: tuple[int, int] = (0, 0)
    graph_revision: tuple[int, int] = (0, 0)

    @property
    def state(self) -> DraftRelationshipState:
        if self.linear_projection is LinearProjectionSupport.UNSUPPORTED:
            return DraftRelationshipState.UNSUPPORTED
        return DraftRelationshipState(self.semantic_relation.value)

    @property
    def has_graph_local_edits(self) -> bool:
        return self.graph_semantic_local or self.graph_layout_local

    @property
    def linearly_exportable(self) -> bool:
        return self.linear_projection is LinearProjectionSupport.EXPORTABLE


# Compatibility name for callers introduced during 49I.4.
DraftRelationship = DraftRelationshipEvidence


def _payload_digest(payload: Mapping[str, Any]) -> str:
    encoded = json.dumps(
        dict(payload),
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    ).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def _canonical_linear_digest(spec: PipelineSpec) -> str:
    return pipeline_spec_semantic_digest(clone_pipeline_spec(spec))


def graph_spec_layout_digest(graph_spec: GraphSpec) -> str:
    """Return the canonical digest used by relationship evidence."""

    return _payload_digest(graph_spec_layout_payload(graph_spec))


def relationship_evidence_matches_graph_spec(
    evidence: DraftRelationshipEvidence,
    graph_spec: GraphSpec,
) -> bool:
    """Check that persisted current-graph evidence belongs to ``graph_spec``."""

    return bool(
        evidence.graph_semantic_digest
        and evidence.graph_layout_digest
        and evidence.graph_semantic_digest
        == graph_spec_semantic_digest(graph_spec)
        and evidence.graph_layout_digest == graph_spec_layout_digest(graph_spec)
    )


def _baseline_pair_digest(
    linear_digest: str,
    graph_semantic_digest: str,
    graph_layout_digest: str,
) -> str:
    if not (
        str(linear_digest or "").strip()
        and str(graph_semantic_digest or "").strip()
        and str(graph_layout_digest or "").strip()
    ):
        return ""
    return _payload_digest(
        {
            "linear_semantic_digest": str(linear_digest),
            "graph_semantic_digest": str(graph_semantic_digest),
            "graph_layout_digest": str(graph_layout_digest),
        }
    )


def _revision_pair(revision) -> tuple[int, int]:
    return (
        int(getattr(revision, "semantic", 0) or 0),
        int(getattr(revision, "layout", 0) or 0),
    )


def _normalized_reasons(*values: str) -> tuple[str, ...]:
    seen: set[str] = set()
    result: list[str] = []
    for value in values:
        normalized = str(value or "").strip()
        if normalized and normalized not in seen:
            seen.add(normalized)
            result.append(normalized)
    return tuple(result)


def _projection_evidence(
    graph_spec: GraphSpec,
) -> tuple[
    LinearProjectionSupport,
    bool,
    PipelineSpec | None,
    tuple[str, ...],
]:
    try:
        conversion = graph_spec_to_pipeline_spec(graph_spec)
    except Exception as exc:
        return (
            LinearProjectionSupport.INVALID,
            False,
            None,
            (str(exc),),
        )

    issues = tuple(
        str(item or "").strip()
        for item in tuple(conversion.issues or ())
        if str(item or "").strip()
    )
    if not bool(getattr(conversion, "source_valid", True)):
        return LinearProjectionSupport.INVALID, False, None, issues
    if not conversion.compatible or conversion.spec is None:
        return LinearProjectionSupport.UNSUPPORTED, True, None, issues
    return (
        LinearProjectionSupport.EXPORTABLE,
        True,
        conversion.spec,
        issues,
    )


def _projection_matches_linear(
    linear_spec: PipelineSpec,
    projected_spec: PipelineSpec | None,
) -> bool:
    return bool(
        projected_spec is not None
        and _canonical_linear_digest(projected_spec)
        == _canonical_linear_digest(linear_spec)
    )


def establish_equivalent_relationship(
    linear_spec: PipelineSpec,
    graph_spec: GraphSpec,
    *,
    reason_code: str = "linear_graph_sync_succeeded",
) -> DraftRelationshipEvidence:
    """Create new baseline anchors after a successful explicit sync."""

    linear_digest = _canonical_linear_digest(linear_spec)
    graph_semantic_digest = graph_spec_semantic_digest(graph_spec)
    graph_layout_digest = graph_spec_layout_digest(graph_spec)
    projection, graph_valid, projected_spec, issues = _projection_evidence(
        graph_spec
    )
    projection_equal = _projection_matches_linear(
        linear_spec,
        projected_spec,
    )
    semantic_relation = (
        DraftSemanticRelation.EQUIVALENT
        if projection is LinearProjectionSupport.EXPORTABLE
        else DraftSemanticRelation.DIVERGED
    )
    reasons = [reason_code]
    if (
        projection is LinearProjectionSupport.EXPORTABLE
        and not projection_equal
    ):
        reasons.append("reverse_projection_differs_from_current_linear")
    elif not projection_equal:
        reasons.append("sync_projection_unavailable")
    return DraftRelationshipEvidence(
        schema_version=DRAFT_RELATIONSHIP_SCHEMA_VERSION,
        semantic_relation=semantic_relation,
        linear_projection=projection,
        linear_semantic_digest=linear_digest,
        graph_semantic_digest=graph_semantic_digest,
        graph_layout_digest=graph_layout_digest,
        baseline_linear_semantic_digest=linear_digest,
        baseline_graph_semantic_digest=graph_semantic_digest,
        baseline_graph_layout_digest=graph_layout_digest,
        baseline_pair_digest=_baseline_pair_digest(
            linear_digest,
            graph_semantic_digest,
            graph_layout_digest,
        ),
        graph_valid=graph_valid,
        projection_matches_current_linear=projection_equal,
        reason_codes=_normalized_reasons(*reasons),
        projection_issues=issues,
        linear_spec_id=str(linear_spec.spec_id or ""),
        graph_spec_id=str(graph_spec.spec_id or ""),
        linear_revision=_revision_pair(linear_spec.revision),
        graph_revision=_revision_pair(graph_spec.revision),
    )


def classify_draft_relationship(
    linear_spec: PipelineSpec,
    graph_spec: GraphSpec,
    *,
    previous: DraftRelationshipEvidence | None = None,
    legacy_graph_dirty: bool | None = None,
    reason_code: str = "",
    transition_failure_reason: str | None = None,
) -> DraftRelationshipEvidence:
    """Classify current drafts against the last proven equivalent baseline."""

    linear_digest = _canonical_linear_digest(linear_spec)
    graph_semantic_digest = graph_spec_semantic_digest(graph_spec)
    graph_layout_digest = graph_spec_layout_digest(graph_spec)
    projection, graph_valid, projected_spec, issues = _projection_evidence(
        graph_spec
    )
    projection_equal = _projection_matches_linear(
        linear_spec,
        projected_spec,
    )

    baseline_linear = str(
        getattr(previous, "baseline_linear_semantic_digest", "") or ""
    )
    baseline_graph = str(
        getattr(previous, "baseline_graph_semantic_digest", "") or ""
    )
    baseline_layout = str(
        getattr(previous, "baseline_graph_layout_digest", "") or ""
    )
    baseline_pair = str(
        getattr(previous, "baseline_pair_digest", "") or ""
    )
    has_baseline = bool(baseline_linear and baseline_graph and baseline_layout)
    if has_baseline and baseline_pair != _baseline_pair_digest(
        baseline_linear,
        baseline_graph,
        baseline_layout,
    ):
        baseline_linear = ""
        baseline_graph = ""
        baseline_layout = ""
        baseline_pair = ""
        has_baseline = False

    linear_changed = has_baseline and linear_digest != baseline_linear
    graph_semantic_local = (
        has_baseline and graph_semantic_digest != baseline_graph
    )
    graph_layout_local = (
        has_baseline and graph_layout_digest != baseline_layout
    )
    reasons: list[str] = []
    stale_side = ""
    active_transition_failure = (
        str(
            getattr(previous, "transition_failure_reason", "") or ""
        ).strip()
        if transition_failure_reason is None
        else str(transition_failure_reason or "").strip()
    )

    if projection_equal:
        semantic_relation = DraftSemanticRelation.EQUIVALENT
        reasons.append("current_projection_equivalent")
        if not has_baseline and legacy_graph_dirty is True:
            graph_layout_local = True
            reasons.extend(("evidence_missing", "legacy_dirty_layout_protection"))
    elif has_baseline:
        if not linear_changed and not graph_semantic_local:
            semantic_relation = DraftSemanticRelation.EQUIVALENT
            reasons.append("baseline_pair_unchanged")
        elif graph_semantic_local:
            semantic_relation = DraftSemanticRelation.DIVERGED
            reasons.append(
                "both_drafts_changed"
                if linear_changed
                else "graph_semantic_changed"
            )
            stale_side = "both" if linear_changed else "linear"
        elif linear_changed:
            semantic_relation = DraftSemanticRelation.STALE
            stale_side = "graph"
            reasons.append("linear_changed")
        else:
            semantic_relation = DraftSemanticRelation.DIVERGED
            reasons.append("evidence_mismatch")
    elif legacy_graph_dirty is True:
        semantic_relation = DraftSemanticRelation.DIVERGED
        graph_semantic_local = True
        reasons.extend(("evidence_missing", "legacy_dirty_hint"))
    else:
        semantic_relation = DraftSemanticRelation.STALE
        stale_side = "graph"
        reasons.append("evidence_missing")

    if graph_layout_local:
        reasons.append("graph_layout_changed")
    if projection is LinearProjectionSupport.UNSUPPORTED:
        reasons.append("graph_not_linearly_exportable")
    elif projection is LinearProjectionSupport.INVALID:
        reasons.append("projection_invalid")
    if reason_code:
        reasons.append(reason_code)
    if active_transition_failure:
        semantic_relation = (
            DraftSemanticRelation.DIVERGED
            if graph_semantic_local
            else DraftSemanticRelation.STALE
        )
        stale_side = "both" if graph_semantic_local else "graph"
        reasons.append(active_transition_failure)

    return DraftRelationshipEvidence(
        schema_version=DRAFT_RELATIONSHIP_SCHEMA_VERSION,
        semantic_relation=semantic_relation,
        linear_projection=projection,
        linear_semantic_digest=linear_digest,
        graph_semantic_digest=graph_semantic_digest,
        graph_layout_digest=graph_layout_digest,
        baseline_linear_semantic_digest=baseline_linear,
        baseline_graph_semantic_digest=baseline_graph,
        baseline_graph_layout_digest=baseline_layout,
        baseline_pair_digest=baseline_pair,
        stale_side=stale_side,
        graph_semantic_local=graph_semantic_local,
        graph_layout_local=graph_layout_local,
        graph_valid=graph_valid,
        projection_matches_current_linear=projection_equal,
        transition_failure_reason=active_transition_failure,
        reason_codes=_normalized_reasons(*reasons),
        projection_issues=issues,
        linear_spec_id=str(linear_spec.spec_id or ""),
        graph_spec_id=str(graph_spec.spec_id or ""),
        linear_revision=_revision_pair(linear_spec.revision),
        graph_revision=_revision_pair(graph_spec.revision),
    )


def serialize_draft_relationship_evidence(
    evidence: DraftRelationshipEvidence,
) -> dict[str, Any]:
    return {
        "schema_version": DRAFT_RELATIONSHIP_SCHEMA_VERSION,
        "semantic_relation": evidence.semantic_relation.value,
        "linear_projection": evidence.linear_projection.value,
        "linear_semantic_digest": evidence.linear_semantic_digest,
        "graph_semantic_digest": evidence.graph_semantic_digest,
        "graph_layout_digest": evidence.graph_layout_digest,
        "baseline_linear_semantic_digest": (
            evidence.baseline_linear_semantic_digest
        ),
        "baseline_graph_semantic_digest": (
            evidence.baseline_graph_semantic_digest
        ),
        "baseline_graph_layout_digest": evidence.baseline_graph_layout_digest,
        "baseline_pair_digest": evidence.baseline_pair_digest,
        "stale_side": evidence.stale_side,
        "graph_semantic_local": evidence.graph_semantic_local,
        "graph_layout_local": evidence.graph_layout_local,
        "graph_valid": evidence.graph_valid,
        "projection_matches_current_linear": (
            evidence.projection_matches_current_linear
        ),
        "transition_failure_reason": evidence.transition_failure_reason,
        "reason_codes": list(evidence.reason_codes),
        "projection_issues": list(evidence.projection_issues),
        "linear_spec_id": evidence.linear_spec_id,
        "graph_spec_id": evidence.graph_spec_id,
        "linear_revision": list(evidence.linear_revision),
        "graph_revision": list(evidence.graph_revision),
    }


def deserialize_draft_relationship_evidence(
    payload: Mapping[str, Any],
) -> DraftRelationshipEvidence:
    raw = dict(payload or {})
    if str(raw.get("schema_version") or "") != (
        DRAFT_RELATIONSHIP_SCHEMA_VERSION
    ):
        raise ValueError("Unsupported draft relationship evidence schema.")

    def _pair(key: str) -> tuple[int, int]:
        value = raw.get(key)
        if not isinstance(value, (list, tuple)) or len(value) != 2:
            return (0, 0)
        return (int(value[0] or 0), int(value[1] or 0))

    def _strings(key: str) -> tuple[str, ...]:
        value = raw.get(key)
        if not isinstance(value, (list, tuple)):
            return ()
        return _normalized_reasons(*(str(item or "") for item in value))

    baseline_linear = str(
        raw.get("baseline_linear_semantic_digest") or ""
    )
    baseline_graph = str(
        raw.get("baseline_graph_semantic_digest") or ""
    )
    baseline_layout = str(raw.get("baseline_graph_layout_digest") or "")
    baseline_pair = str(raw.get("baseline_pair_digest") or "")
    expected_pair = _baseline_pair_digest(
        baseline_linear,
        baseline_graph,
        baseline_layout,
    )
    if expected_pair and baseline_pair != expected_pair:
        raise ValueError("Draft relationship baseline pair digest mismatch.")

    return DraftRelationshipEvidence(
        schema_version=DRAFT_RELATIONSHIP_SCHEMA_VERSION,
        semantic_relation=DraftSemanticRelation(
            str(raw.get("semantic_relation") or "")
        ),
        linear_projection=LinearProjectionSupport(
            {
                "lossless": LinearProjectionSupport.EXPORTABLE.value,
                "lowered": LinearProjectionSupport.EXPORTABLE.value,
            }.get(
                str(raw.get("linear_projection") or ""),
                str(raw.get("linear_projection") or ""),
            )
        ),
        linear_semantic_digest=str(
            raw.get("linear_semantic_digest") or ""
        ),
        graph_semantic_digest=str(raw.get("graph_semantic_digest") or ""),
        graph_layout_digest=str(raw.get("graph_layout_digest") or ""),
        baseline_linear_semantic_digest=baseline_linear,
        baseline_graph_semantic_digest=baseline_graph,
        baseline_graph_layout_digest=baseline_layout,
        baseline_pair_digest=baseline_pair,
        stale_side=str(raw.get("stale_side") or ""),
        graph_semantic_local=bool(raw.get("graph_semantic_local", False)),
        graph_layout_local=bool(raw.get("graph_layout_local", False)),
        graph_valid=bool(raw.get("graph_valid", False)),
        projection_matches_current_linear=bool(
            raw.get("projection_matches_current_linear", False)
        ),
        transition_failure_reason=str(
            raw.get("transition_failure_reason") or ""
        ),
        reason_codes=_strings("reason_codes"),
        projection_issues=_strings("projection_issues"),
        linear_spec_id=str(raw.get("linear_spec_id") or ""),
        graph_spec_id=str(raw.get("graph_spec_id") or ""),
        linear_revision=_pair("linear_revision"),
        graph_revision=_pair("graph_revision"),
    )


def parse_draft_relationship_state(
    value,
    *,
    default: DraftRelationshipState = DraftRelationshipState.EQUIVALENT,
) -> DraftRelationshipState:
    if isinstance(value, DraftRelationshipState):
        return value
    try:
        return DraftRelationshipState(str(value or "").strip().lower())
    except ValueError:
        return default


__all__ = [
    "DRAFT_RELATIONSHIP_SCHEMA_VERSION",
    "DraftRelationship",
    "DraftRelationshipEvidence",
    "DraftRelationshipState",
    "DraftSemanticRelation",
    "LinearProjectionSupport",
    "graph_spec_layout_digest",
    "relationship_evidence_matches_graph_spec",
    "classify_draft_relationship",
    "deserialize_draft_relationship_evidence",
    "establish_equivalent_relationship",
    "parse_draft_relationship_state",
    "serialize_draft_relationship_evidence",
]
