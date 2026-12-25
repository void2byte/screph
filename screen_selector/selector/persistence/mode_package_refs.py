from __future__ import annotations

import copy
import json
from typing import Any, Dict, Iterable

from screen_selector.cv.review_targets import normalize_review_target_payload


def collect_mode_package_refs_from_elements(
    elements: Iterable[Dict[str, Any]],
) -> list[Dict[str, Any]]:
    refs: list[Dict[str, Any]] = []
    seen: set[str] = set()

    def add(ref: Dict[str, Any]) -> None:
        payload = _drop_empty(copy.deepcopy(ref))
        if not payload:
            return
        key = json.dumps(
            _stable(payload),
            ensure_ascii=False,
            sort_keys=True,
            separators=(",", ":"),
        )
        if key in seen:
            return
        seen.add(key)
        refs.append(payload)

    for element in elements:
        element_id = str(element.get("id") or "")
        properties = (
            dict(element.get("properties") or {})
            if isinstance(element.get("properties"), dict)
            else {}
        )
        type_catalog_id = str(
            element.get("type_catalog_id") or properties.get("type_catalog_id") or ""
        )
        type_namespace = str(
            element.get("type_namespace") or properties.get("type_namespace") or ""
        )
        type_id = str(element.get("type_id") or properties.get("type_id") or "")
        base = {
            "element_id": element_id,
            "cv_mode": str(properties.get("cv_mode") or ""),
            "type_namespace": type_namespace,
            "type_catalog_id": type_catalog_id,
            "type_id": type_id,
        }
        markup_refs_ref = str(properties.get("markup_refs_ref") or "").strip()
        mode_package_ref = str(properties.get("mode_package_ref") or "").strip()
        if markup_refs_ref and mode_package_ref and markup_refs_ref != mode_package_ref:
            raise ValueError(
                "mode_package_ref does not match markup_refs_ref "
                f"for element[{element_id}]."
            )
        if markup_refs_ref:
            base["markup_refs_ref"] = markup_refs_ref
        elif mode_package_ref:
            base["markup_refs_ref"] = mode_package_ref
        if mode_package_ref:
            base["mode_package_ref"] = mode_package_ref
        for key in (
            "markup_ref",
            "markup_candidate_ref",
            "markup_candidate_id",
            "run_ref",
            "run_id",
            "action_id",
            "frame_id",
            "track_group_id",
            "source_artifact_key",
            "source_artifact_ref",
        ):
            value = properties.get(key)
            if value not in (None, "", [], {}):
                base[key] = copy.deepcopy(value)
        review = properties.get("review")
        if isinstance(review, dict):
            base["review_ref"] = _drop_empty(
                {
                    "decision_id": str(review.get("decision_id") or ""),
                    "decision": str(review.get("decision") or ""),
                    "artifact_ref": str(review.get("artifact_ref") or ""),
                    "target_ref": str(review.get("target_ref") or ""),
                }
            )
            review_target = review.get("review_target")
            if isinstance(review_target, dict):
                base["review_target"] = normalize_review_target_payload(
                    review_target,
                    context=f"element[{element_id}].properties.review.review_target",
                )
        review_target = properties.get("review_target")
        if isinstance(review_target, dict):
            base["review_target"] = normalize_review_target_payload(
                review_target,
                context=f"element[{element_id}].properties.review_target",
            )
        evidence_refs = properties.get("evidence_refs")
        if isinstance(evidence_refs, list):
            base["evidence_refs"] = [
                copy.deepcopy(item) for item in evidence_refs if isinstance(item, dict)
            ]
        elif isinstance(evidence_refs, dict):
            base["evidence_refs"] = [copy.deepcopy(evidence_refs)]
        if _has_signal(base):
            add(base)

        for index, entry in enumerate(_iter_dicts(element.get("image_series"))):
            metadata = (
                dict(entry.get("cv_metadata") or {})
                if isinstance(entry.get("cv_metadata"), dict)
                else {}
            )
            artifact_refs = metadata.get("artifact_refs")
            if not isinstance(artifact_refs, dict):
                artifact_refs = {}
            series_ref = {
                "element_id": element_id,
                "image_series_index": index,
                "cv_mode": str(
                    metadata.get("cv_mode")
                    or metadata.get("mode")
                    or metadata.get("run_kind")
                    or ""
                ),
                "run_id": str(entry.get("cv_run_id") or metadata.get("run_id") or ""),
                "output_kind": str(entry.get("output_kind") or ""),
                "artifact_refs": copy.deepcopy(artifact_refs),
                "primary_output_artifact_ref": str(
                    metadata.get("primary_output_artifact_ref") or ""
                ),
                "cv_metadata_path": str(entry.get("cv_metadata_path") or ""),
            }
            if _has_signal(series_ref):
                add(series_ref)
    return refs


def _iter_dicts(value: Any) -> list[Dict[str, Any]]:
    if not isinstance(value, list):
        return []
    return [item for item in value if isinstance(item, dict)]


def _drop_empty(value: Dict[str, Any]) -> Dict[str, Any]:
    return {
        key: item
        for key, item in value.items()
        if item not in (None, "", [], {})
    }


def _stable(value: Any) -> Any:
    if isinstance(value, dict):
        return {
            str(key): _stable(item)
            for key, item in sorted(value.items(), key=lambda pair: str(pair[0]))
        }
    if isinstance(value, list):
        normalized = [_stable(item) for item in value]
        return sorted(
            normalized,
            key=lambda item: json.dumps(
                item,
                ensure_ascii=False,
                sort_keys=True,
                separators=(",", ":"),
            ),
        )
    return value


def _has_signal(payload: Dict[str, Any]) -> bool:
    for key, value in payload.items():
        if key in {"element_id", "image_series_index"}:
            continue
        if value not in (None, "", [], {}):
            return True
    return False
