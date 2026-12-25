"""Pure Capture identity checks used when binding transient CV metrics."""

from __future__ import annotations

from typing import Mapping

from screen_selector.capture.domain.temporal_identity import SourceFrameRef


def capture_frame_manager(*sources: object) -> object | None:
    candidates = list(sources)
    seen: set[int] = set()
    while candidates:
        candidate = candidates.pop(0)
        if candidate is None or id(candidate) in seen:
            continue
        seen.add(id(candidate))
        if callable(getattr(candidate, "timeline_mapping_service", None)):
            return candidate
        candidates.extend(
            getattr(candidate, attribute, None)
            for attribute in ("frame_manager", "model", "_capture_model")
        )
    return None


def scope_from_placement(placement: object) -> dict[str, object]:
    source_ref = getattr(placement, "source_frame_ref", None)
    serializer = getattr(source_ref, "to_dict", None)
    return {
        "timeline_id": str(getattr(placement, "timeline_id", "") or ""),
        "timeline_revision": int(getattr(placement, "timeline_revision", 0)),
        "clip_id": str(getattr(placement, "clip_id", "") or ""),
        "source_frame_ref": serializer() if callable(serializer) else None,
    }


def scope_for_frame(manager: object | None, frame_index: int) -> dict[str, object] | None:
    mapping_getter = getattr(manager, "timeline_mapping_service", None)
    if not callable(mapping_getter):
        return None
    try:
        return scope_from_placement(mapping_getter().resolve_placement(int(frame_index)))
    except (AttributeError, LookupError, TypeError, ValueError):
        return None


def payload_frame_index(payload: object) -> int | None:
    if not isinstance(payload, Mapping):
        return None
    for key in ("timeline_frame_index", "frame_index"):
        value = payload.get(key)
        if value is not None:
            try:
                return max(0, int(value))
            except (TypeError, ValueError):
                return None
    placement = payload.get("timeline_placement")
    if isinstance(placement, Mapping) and placement.get("timeline_frame_index") is not None:
        try:
            return max(0, int(placement["timeline_frame_index"]))
        except (TypeError, ValueError):
            return None
    return None


def payload_scope(payload: object) -> dict[str, object]:
    if not isinstance(payload, Mapping):
        return {}
    placement = payload.get("timeline_placement")
    source = placement if isinstance(placement, Mapping) else payload
    source_ref = source.get("source_frame_ref")
    return {
        "timeline_id": str(source.get("timeline_id") or "").strip(),
        "timeline_revision": source.get("timeline_revision"),
        "clip_id": str(source.get("clip_id") or "").strip(),
        "source_frame_ref": dict(source_ref) if isinstance(source_ref, Mapping) else None,
    }


def has_exact_scope(scope: Mapping[str, object]) -> bool:
    source_ref = scope.get("source_frame_ref")
    if not (
        str(scope.get("timeline_id") or "").strip()
        and scope.get("timeline_revision") is not None
        and str(scope.get("clip_id") or "").strip()
        and isinstance(source_ref, Mapping)
        and str(source_ref.get("asset_id") or "").strip()
        and str(source_ref.get("asset_revision_id") or "").strip()
    ):
        return False
    try:
        return int(source_ref["source_frame_ordinal"]) >= 0
    except (KeyError, TypeError, ValueError):
        return False


def resolve_result_scope(
    manager: object | None,
    result_scope: Mapping[str, object],
    fallback_frame_index: int,
) -> tuple[int, dict[str, object] | None, bool]:
    source_payload = result_scope.get("source_frame_ref")
    mapping_getter = getattr(manager, "timeline_mapping_service", None)
    if callable(mapping_getter) and isinstance(source_payload, Mapping):
        try:
            source_ref = SourceFrameRef.from_dict(source_payload)
            candidates = tuple(mapping_getter().project_source_ref(source_ref))
        except (AttributeError, LookupError, TypeError, ValueError):
            candidates = ()
        expected_clip_id = str(result_scope.get("clip_id") or "")
        if expected_clip_id:
            candidates = tuple(
                item
                for item in candidates
                if str(getattr(item, "clip_id", "") or "") == expected_clip_id
            )
        if len(candidates) == 1:
            placement = candidates[0]
            return int(getattr(placement, "timeline_frame_index")), scope_from_placement(placement), True
    return fallback_frame_index, scope_for_frame(manager, fallback_frame_index), False


def scopes_match(
    expected: Mapping[str, object],
    actual: Mapping[str, object] | None,
    *,
    source_projected: bool = False,
) -> bool:
    if actual is None:
        return not any(expected.values())
    if expected.get("timeline_id") and expected.get("timeline_id") != actual.get("timeline_id"):
        return False
    if expected.get("timeline_revision") is not None:
        try:
            if int(expected["timeline_revision"]) != int(actual.get("timeline_revision")) and not source_projected:
                return False
        except (TypeError, ValueError):
            return False
    expected_ref, actual_ref = expected.get("source_frame_ref"), actual.get("source_frame_ref")
    if isinstance(expected_ref, Mapping):
        if not isinstance(actual_ref, Mapping):
            return False
        for key in ("asset_id", "asset_revision_id", "source_frame_ordinal", "pts_ns"):
            if key in expected_ref and expected_ref.get(key) != actual_ref.get(key):
                return False
    return True


def record_matches_current_placement(manager: object | None, record: object) -> bool:
    source_payload = getattr(record, "source_frame_ref", None)
    clip_id = str(getattr(record, "clip_id", "") or "")
    timeline_id = str(getattr(record, "timeline_id", "") or "")
    mapping_getter = getattr(manager, "timeline_mapping_service", None)
    if not clip_id or not isinstance(source_payload, Mapping) or not callable(mapping_getter):
        return False
    try:
        source_ref = SourceFrameRef.from_dict(source_payload)
        candidates = tuple(mapping_getter().project_source_ref(source_ref))
    except (AttributeError, LookupError, TypeError, ValueError):
        return False
    prior_clip_matches = tuple(
        item
        for item in candidates
        if str(getattr(item, "clip_id", "") or "") == clip_id
    )
    if prior_clip_matches:
        candidate = prior_clip_matches[0]
        return (
            len(prior_clip_matches) == 1
            and (not timeline_id or str(getattr(candidate, "timeline_id", "") or "") == timeline_id)
            and int(getattr(candidate, "timeline_frame_index"))
            == int(getattr(record, "frame_index"))
        )
    # External-frame deletion replaces its surviving slices with new clip IDs.
    # Once the old clip is absent, source identity alone is sufficient only when
    # it yields exactly one current placement at the controller-remapped frame.
    candidate = candidates[0] if len(candidates) == 1 else None
    return (
        candidate is not None
        and (not timeline_id or str(getattr(candidate, "timeline_id", "") or "") == timeline_id)
        and int(getattr(candidate, "timeline_frame_index"))
        == int(getattr(record, "frame_index"))
    )
