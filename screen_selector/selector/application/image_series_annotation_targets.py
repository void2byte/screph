from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass
from typing import Iterable

from screen_selector.selector.domain.models import ImageAnnotationEntry, ScreenElement


_TARGET_PREFIX = "imgseries"
ANNOTATION_STATE_MISSING = "missing"
ANNOTATION_STATE_AUTO = "auto"
ANNOTATION_STATE_HUMAN = "human"

_HUMAN_ORIGINS = {"human", "manual", "voice"}
_AUTO_ORIGINS = {
    "auto",
    "generated",
    "numeric_auto",
    "cv_auto",
    "element_view_auto",
}
_AUTO_ANNOTATION_PREFIXES = (
    "cv_result",
    "cv_mask",
    "cv_segment",
    "cv_segs",
    "element_initial_view",
    "element_series_view",
    "auto label",
)


def _safe_id_part(value: str) -> str:
    cleaned = re.sub(r"[^A-Za-z0-9_]+", "_", str(value or "").strip())
    cleaned = cleaned.strip("_")
    return cleaned[:48] or "element"


def image_series_annotation_target_id(
    element_id: str | None,
    entry: ImageAnnotationEntry,
) -> str:
    existing = str(getattr(entry, "annotation_target_id", "") or "").strip()
    if existing:
        return existing
    identity_parts = [
        str(element_id or ""),
        str(getattr(entry, "cv_run_id", "") or ""),
        str(getattr(entry, "artifact_ref", "") or ""),
        str(getattr(entry, "output_kind", "") or ""),
        str(getattr(entry, "region_id", "") or ""),
        str(getattr(entry, "image_path", "") or ""),
        str(getattr(entry, "timestamp", "") or ""),
    ]
    for asset in list(getattr(entry, "assets", []) or []):
        if not isinstance(asset, dict):
            continue
        identity_parts.append(str(asset.get("ref") or asset.get("artifact_ref") or ""))
        identity_parts.append(str(asset.get("path") or ""))
    digest = hashlib.sha1(
        "|".join(identity_parts).encode("utf-8"),
        usedforsecurity=False,
    ).hexdigest()[:12]
    return f"{_TARGET_PREFIX}_{_safe_id_part(str(element_id or 'element'))}_{digest}"


def ensure_image_series_annotation_target_id(
    element_id: str | None,
    entry: ImageAnnotationEntry,
) -> str:
    target_id = image_series_annotation_target_id(element_id, entry)
    try:
        entry.annotation_target_id = target_id
    except Exception:
        pass
    return target_id


def classify_image_series_annotation(
    annotation: str | None,
    *,
    origin: str | None = None,
) -> dict[str, object]:
    text = str(annotation or "").strip()
    normalized_origin = str(origin or "").strip().lower()
    if not text:
        return {
            "state": ANNOTATION_STATE_MISSING,
            "origin": normalized_origin or "empty",
            "needs_review": True,
        }
    if normalized_origin in _HUMAN_ORIGINS:
        return {
            "state": ANNOTATION_STATE_HUMAN,
            "origin": normalized_origin,
            "needs_review": False,
        }
    if normalized_origin in _AUTO_ORIGINS:
        return {
            "state": ANNOTATION_STATE_AUTO,
            "origin": normalized_origin,
            "needs_review": True,
        }
    lowered = text.lower()
    if text.isdigit():
        return {
            "state": ANNOTATION_STATE_AUTO,
            "origin": normalized_origin or "numeric_auto",
            "needs_review": True,
        }
    if any(lowered.startswith(prefix) for prefix in _AUTO_ANNOTATION_PREFIXES):
        return {
            "state": ANNOTATION_STATE_AUTO,
            "origin": normalized_origin or "generated",
            "needs_review": True,
        }
    return {
        "state": ANNOTATION_STATE_HUMAN,
        "origin": normalized_origin or "manual",
        "needs_review": False,
    }


def refresh_image_series_annotation_state(
    entry: ImageAnnotationEntry,
    *,
    origin: str | None = None,
) -> dict[str, object]:
    explicit_origin = origin
    if explicit_origin is None:
        explicit_origin = str(getattr(entry, "annotation_origin", "") or "").strip()
    status = classify_image_series_annotation(
        str(getattr(entry, "annotation", "") or ""),
        origin=explicit_origin,
    )
    try:
        entry.annotation_state = str(status["state"])
        entry.annotation_origin = str(status["origin"])
        entry.annotation_needs_review = bool(status["needs_review"])
    except Exception:
        pass
    return status


@dataclass
class ImageSeriesAnnotationTarget:
    id: str
    element_id: str
    entry: ImageAnnotationEntry

    @property
    def description_human(self) -> str:
        return str(getattr(self.entry, "annotation", "") or "")

    @description_human.setter
    def description_human(self, value: str) -> None:
        self.entry.annotation = str(value or "")
        refresh_image_series_annotation_state(self.entry, origin="manual")


def image_series_annotation_target(
    element: ScreenElement,
    entry: ImageAnnotationEntry,
) -> ImageSeriesAnnotationTarget:
    element_id = str(getattr(element, "id", "") or "")
    return ImageSeriesAnnotationTarget(
        id=ensure_image_series_annotation_target_id(element_id, entry),
        element_id=element_id,
        entry=entry,
    )


def iter_image_series_annotation_targets(
    elements: Iterable[ScreenElement],
) -> Iterable[ImageSeriesAnnotationTarget]:
    for element in elements:
        element_id = str(getattr(element, "id", "") or "")
        for entry in list(getattr(element, "image_series", []) or []):
            if isinstance(entry, ImageAnnotationEntry):
                yield image_series_annotation_target(element, entry)


def find_image_series_annotation_target(
    elements: Iterable[ScreenElement],
    target_id: str | None,
) -> ImageSeriesAnnotationTarget | None:
    resolved_target_id = str(target_id or "").strip()
    if not resolved_target_id:
        return None
    for target in iter_image_series_annotation_targets(elements):
        if target.id == resolved_target_id:
            return target
    return None
