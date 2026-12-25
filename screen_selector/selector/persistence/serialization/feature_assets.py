"""Serialization: feature assets."""

from __future__ import annotations

from typing import Any, Dict

from screen_selector.cv.result_store.contracts import ArtifactEnvelope
from screen_selector.selector.domain.features import ImagePrimitiveFeature

from .contracts import _FEATURE_ASSET_SLOTS

_FEATURE_LEGACY_ASSET_KEYS = (
    "asset_ref",
    "asset_path",
    "mask_ref",
    "mask_path",
    "preview_ref",
    "preview_path",
    "asset_meta",
)


def _asset_slot_for_role(role: str) -> str:
    normalized = str(role or "").strip().lower()
    if normalized in {"source_crop", "crop", "asset", "template"}:
        return "crop"
    if normalized == "mask":
        return "mask"
    if normalized == "preview":
        return "preview"
    return normalized or "crop"


def feature_assets_from_feature_data(
    data: Dict[str, Any] | None,
) -> list[Dict[str, Any]]:
    payload = dict(data or {})
    asset_meta = _merge_asset_meta(payload.get("asset_meta"), payload.get("assets"))
    assets: list[Dict[str, Any]] = []
    for slot, default_role, ref_key, path_key in _FEATURE_ASSET_SLOTS:
        meta = dict(asset_meta.get(slot) or {})
        ref = str(meta.get("ref") or payload.get(ref_key) or "").strip()
        if not ref and not meta:
            continue
        source_hash = meta.get("created_from_screenshot_sha256") or meta.get(
            "created_from_source_image_hash"
        )
        lifecycle = {
            "stale": bool(meta.get("stale", False)),
            "generated_at": meta.get("generated_at"),
            "stale_reason": meta.get("stale_reason"),
        }
        entry = ArtifactEnvelope(
            kind=slot,
            role=str(meta.get("role") or default_role),
            artifact_ref=ref,
            mime=str(meta.get("mime") or ""),
            sha256=str(meta.get("sha256") or ""),
            path=str(meta.get("path") or payload.get(path_key) or ""),
            size_px=dict(meta.get("size_px") or {}),
            source={
                "created_from_screenshot_sha256": source_hash,
                "bbox_at_capture": meta.get("bbox_at_capture"),
            },
            lifecycle={
                key: value
                for key, value in lifecycle.items()
                if value not in (None, "", {}, [])
            },
        ).to_dict()
        for key, value in {
            "created_from_screenshot_sha256": source_hash,
            "bbox_at_capture": meta.get("bbox_at_capture"),
            "generated_at": meta.get("generated_at"),
        }.items():
            if value not in (None, "", {}, []):
                entry[key] = value
        assets.append(entry)
    return assets


def strip_feature_legacy_asset_fields(data: Dict[str, Any]) -> Dict[str, Any]:
    """Remove pre-envelope feature artifact fields from a serialized payload."""
    for key in _FEATURE_LEGACY_ASSET_KEYS:
        data.pop(key, None)
    return data


def _feature_asset_seed_from_feature(
    feature: ImagePrimitiveFeature,
) -> Dict[str, Any]:
    seed: Dict[str, Any] = {}
    if feature.asset_ref:
        seed["asset_ref"] = feature.asset_ref
    if feature.mask_ref:
        seed["mask_ref"] = feature.mask_ref
    if feature.preview_ref:
        seed["preview_ref"] = feature.preview_ref
    if feature.asset_meta:
        seed["asset_meta"] = dict(feature.asset_meta)
    return seed


def _asset_meta_from_assets(raw_assets: Any) -> Dict[str, Any]:
    if not isinstance(raw_assets, list):
        return {}
    result: Dict[str, Any] = {}
    for raw in raw_assets:
        if not isinstance(raw, dict):
            continue
        source = raw.get("source") if isinstance(raw.get("source"), dict) else {}
        lifecycle = (
            raw.get("lifecycle") if isinstance(raw.get("lifecycle"), dict) else {}
        )
        role = str(raw.get("role") or "").strip()
        kind = str(raw.get("kind") or "").strip()
        slot = _asset_slot_for_role(role or kind)
        meta: Dict[str, Any] = {
            "ref": str(raw.get("ref") or raw.get("artifact_ref") or ""),
            "role": role or ("source_crop" if slot == "crop" else slot),
            "stale": bool(raw.get("stale", lifecycle.get("stale", False))),
        }
        for key in (
            "path",
            "mime",
            "sha256",
            "size_px",
        ):
            value = raw.get(key)
            if value not in (None, "", {}, []):
                meta[key] = value
        bbox_at_capture = raw.get("bbox_at_capture", source.get("bbox_at_capture"))
        if bbox_at_capture not in (None, "", {}, []):
            meta["bbox_at_capture"] = bbox_at_capture
        generated_at = raw.get("generated_at", lifecycle.get("generated_at"))
        if generated_at not in (None, "", {}, []):
            meta["generated_at"] = generated_at
        stale_reason = raw.get("stale_reason", lifecycle.get("stale_reason"))
        if stale_reason not in (None, "", {}, []):
            meta["stale_reason"] = stale_reason
        source_hash = (
            raw.get("created_from_screenshot_sha256")
            or raw.get("created_from_source_image_hash")
            or source.get("created_from_screenshot_sha256")
            or source.get("created_from_source_image_hash")
        )
        if source_hash:
            meta["created_from_screenshot_sha256"] = source_hash
            meta["created_from_source_image_hash"] = source_hash
        result[slot] = meta
    return result


def _merge_asset_meta(raw_meta: Any, raw_assets: Any) -> Dict[str, Any]:
    merged = dict(raw_meta or {}) if isinstance(raw_meta, dict) else {}
    for slot, asset_meta in _asset_meta_from_assets(raw_assets).items():
        current = dict(merged.get(slot) or {})
        current.update(asset_meta)
        merged[slot] = current
    return merged


def _ref_from_asset_meta(asset_meta: Dict[str, Any], slot: str) -> str:
    meta = asset_meta.get(slot)
    return str(meta.get("ref") or "") if isinstance(meta, dict) else ""


def normalize_pattern_contract(pattern: Dict[str, Any] | None) -> Dict[str, Any]:
    payload = dict(pattern or {})
    try:
        min_score = float(payload.get("min_score", payload.get("similarity", 0.8)))
    except Exception:
        min_score = 0.8
    if bool(payload.get("exact", False)):
        min_score = max(min_score, 0.99)

    normalized = dict(payload)
    normalized.setdefault("similarity", min_score)
    normalized.setdefault("matcher", "opencv_template")
    normalized.setdefault("method", "TM_CCOEFF_NORMED")
    normalized.setdefault("min_score", min_score)
    normalized.setdefault("score_range", [0, 1])
    normalized.setdefault("score_direction", "higher_is_better")
    normalized.setdefault("grayscale", False)
    normalized.setdefault("mask_policy", "none")
    normalized.setdefault(
        "scale_policy",
        {
            "enabled": False,
            "min": 1.0,
            "max": 1.0,
            "step": 0.0,
        },
    )
    normalized.setdefault(
        "search_region",
        {
            "feature_id": "",
            "fallback": "full_screenshot",
        },
    )
    normalized.setdefault(
        "ambiguity_policy",
        {
            "max_matches": 1,
            "on_ambiguous": "fail",
            "tie_breaker": "highest_score",
            "min_score_margin": 0.05,
        },
    )
    normalized.setdefault(
        "failure_policy",
        {
            "on_not_found": "fail_step",
            "on_low_score": "fail_step",
            "timeout_ms": 3000,
        },
    )
    return normalized
