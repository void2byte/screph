from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Mapping


_PRIORITIES = {
    "markup_ref": 0,
    "markup_candidate_ref": 1,
    "artifact_ref": 2,
    "run_ref": 3,
    "source_ref": 4,
}

_MARKUP_REF_KINDS = {"element_id", "region_id", "feature_id", "track_group_id"}


@dataclass(frozen=True)
class ReviewTarget:
    target_kind: str
    target_ref: str
    target_priority: int
    markup_ref_kind: str = ""
    artifact_ref: str = ""
    run_ref: str = ""
    source_ref: str = ""

    def to_dict(self) -> dict[str, Any]:
        payload = {
            "target_kind": self.target_kind,
            "target_ref": self.target_ref,
            "target_priority": self.target_priority,
        }
        if self.markup_ref_kind:
            payload["markup_ref_kind"] = self.markup_ref_kind
        if self.artifact_ref:
            payload["artifact_ref"] = self.artifact_ref
        if self.run_ref:
            payload["run_ref"] = self.run_ref
        if self.source_ref:
            payload["source_ref"] = self.source_ref
        return payload


def build_review_target(
    *,
    element_id: object = "",
    region_id: object = "",
    feature_id: object = "",
    track_group_id: object = "",
    markup_candidate_id: object = "",
    artifact_ref: object = "",
    run_ref: object = "",
    source_ref: object = "",
    legacy_target_ref: object = "",
) -> ReviewTarget:
    """Choose the highest-priority review target without silently downgrading."""
    for kind, raw_ref in (
        ("element_id", element_id),
        ("region_id", region_id),
        ("feature_id", feature_id),
        ("track_group_id", track_group_id),
    ):
        ref = _text(raw_ref)
        if ref:
            return ReviewTarget(
                target_kind="markup_ref",
                target_ref=ref,
                target_priority=_PRIORITIES["markup_ref"],
                markup_ref_kind=kind,
                artifact_ref=_text(artifact_ref),
                run_ref=_text(run_ref),
                source_ref=_text(source_ref),
            )
    candidate = _text(markup_candidate_id)
    if candidate:
        return ReviewTarget(
            target_kind="markup_candidate_ref",
            target_ref=candidate,
            target_priority=_PRIORITIES["markup_candidate_ref"],
            artifact_ref=_text(artifact_ref),
            run_ref=_text(run_ref),
            source_ref=_text(source_ref),
        )
    artifact = _text(artifact_ref)
    if artifact:
        return ReviewTarget(
            target_kind="artifact_ref",
            target_ref=artifact,
            target_priority=_PRIORITIES["artifact_ref"],
            artifact_ref=artifact,
            run_ref=_text(run_ref),
            source_ref=_text(source_ref),
        )
    run = _text(run_ref) or _text(legacy_target_ref)
    if run:
        return ReviewTarget(
            target_kind="run_ref",
            target_ref=run,
            target_priority=_PRIORITIES["run_ref"],
            run_ref=run,
            source_ref=_text(source_ref),
        )
    source = _text(source_ref)
    if source:
        return ReviewTarget(
            target_kind="source_ref",
            target_ref=source,
            target_priority=_PRIORITIES["source_ref"],
            source_ref=source,
        )
    raise ValueError("Review target requires markup, candidate, artifact, run or source ref.")


def enrich_metadata_with_review_target(
    metadata: Mapping[str, Any] | None,
    *,
    element_id: object = "",
    region_id: object = "",
    feature_id: object = "",
    track_group_id: object = "",
    markup_candidate_id: object = "",
    artifact_ref: object = "",
    run_ref: object = "",
    source_ref: object = "",
    legacy_target_ref: object = "",
) -> dict[str, Any]:
    payload = dict(metadata or {})
    target = build_review_target(
        element_id=element_id,
        region_id=region_id,
        feature_id=feature_id,
        track_group_id=track_group_id,
        markup_candidate_id=markup_candidate_id,
        artifact_ref=artifact_ref,
        run_ref=run_ref,
        source_ref=source_ref,
        legacy_target_ref=legacy_target_ref,
    ).to_dict()
    existing = payload.get("review_target")
    if isinstance(existing, Mapping):
        normalized_existing = normalize_review_target_payload(
            existing,
            context="metadata.review_target",
        )
        priority = int(normalized_existing["target_priority"])
        if priority < int(target["target_priority"]):
            raise ValueError(
                "Existing review_target has higher priority than review fields; "
                "update the explicit markup fields instead of downgrading target."
            )
    payload["review_target"] = target
    return payload


def review_targets_selected_artifacts(
    review_target: Mapping[str, Any] | None,
    *,
    artifact_refs: set[str],
    has_markup_refs_artifact: bool,
) -> bool:
    if not isinstance(review_target, Mapping):
        return False
    normalized = normalize_review_target_payload(
        review_target,
        context="review_target",
    )
    target_kind = str(normalized["target_kind"])
    target_ref = str(normalized["target_ref"])
    artifact_ref = _text(normalized.get("artifact_ref"))
    if target_kind == "artifact_ref":
        return target_ref in artifact_refs
    if target_kind in {"markup_ref", "markup_candidate_ref"}:
        return artifact_ref in artifact_refs or has_markup_refs_artifact
    return False


def normalize_review_target_payload(
    review_target: Mapping[str, Any],
    *,
    context: str = "review_target",
) -> dict[str, Any]:
    """Validate review target refs before they are stored or exported."""
    if not isinstance(review_target, Mapping):
        raise ValueError(f"{context} must be an object.")
    target_kind = _text(review_target.get("target_kind"))
    if target_kind not in _PRIORITIES:
        raise ValueError(
            f"{context}.target_kind must be one of {sorted(_PRIORITIES)}; "
            f"got {target_kind!r}."
        )
    target_ref = _text(review_target.get("target_ref"))
    if not target_ref:
        raise ValueError(f"{context}.target_ref is required.")
    try:
        target_priority = int(review_target.get("target_priority"))
    except (TypeError, ValueError):
        raise ValueError(f"{context}.target_priority must be an integer.") from None
    expected_priority = _PRIORITIES[target_kind]
    if target_priority != expected_priority:
        raise ValueError(
            f"{context}.target_priority must be {expected_priority} for "
            f"{target_kind}; got {target_priority}."
        )

    payload: dict[str, Any] = {
        "target_kind": target_kind,
        "target_ref": target_ref,
        "target_priority": expected_priority,
    }
    markup_ref_kind = _text(review_target.get("markup_ref_kind"))
    if target_kind == "markup_ref":
        if markup_ref_kind not in _MARKUP_REF_KINDS:
            raise ValueError(
                f"{context}.markup_ref_kind must be one of "
                f"{sorted(_MARKUP_REF_KINDS)} for markup_ref targets."
            )
        payload["markup_ref_kind"] = markup_ref_kind
    elif markup_ref_kind:
        raise ValueError(
            f"{context}.markup_ref_kind is only valid for markup_ref targets."
        )

    for key in ("artifact_ref", "run_ref", "source_ref"):
        value = _text(review_target.get(key))
        if value:
            payload[key] = value
    if target_kind == "artifact_ref":
        artifact_ref = _text(payload.get("artifact_ref"))
        if artifact_ref and artifact_ref != target_ref:
            raise ValueError(
                f"{context}.artifact_ref must match target_ref for artifact_ref targets."
            )
        payload["artifact_ref"] = target_ref
    elif target_kind == "run_ref":
        run_ref = _text(payload.get("run_ref"))
        if run_ref and run_ref != target_ref:
            raise ValueError(
                f"{context}.run_ref must match target_ref for run_ref targets."
            )
        payload["run_ref"] = target_ref
    elif target_kind == "source_ref":
        source_ref = _text(payload.get("source_ref"))
        if source_ref and source_ref != target_ref:
            raise ValueError(
                f"{context}.source_ref must match target_ref for source_ref targets."
            )
        payload["source_ref"] = target_ref
    return payload


def _text(value: object) -> str:
    return str(value or "").strip()
