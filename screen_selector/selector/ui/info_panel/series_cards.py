from __future__ import annotations

from collections import OrderedDict
from copy import deepcopy
from typing import Callable

from screen_selector.cv.methods.core.output_modes import (
    output_display_label,
    output_mode_to_kind,
    resolve_selected_output_modes,
)
from screen_selector.selector.application.image_series_annotation_targets import (
    refresh_image_series_annotation_state,
)
from screen_selector.selector.domain.models import ImageAnnotationEntry
from screen_selector.selector.persistence.project_cv_store import CvMetadataView


_STANDARD_OUTPUT_KIND_ORDER = ("mask", "grayscale", "cutout")
_CUSTOM_OUTPUT_LABELS = {
    "image": "Image",
    "text": "Text",
    "values": "Values",
    "elements": "Elements",
    "detections": "Detections",
    "contours": "Contours",
}


def _declared_output_kinds(metadata: dict) -> tuple[str, ...]:
    value = metadata.get("declared_output_kinds")
    if not isinstance(value, (list, tuple, set)):
        return ()
    return tuple(
        kind
        for item in value
        if (kind := str(item or "").strip().lower())
    )


def _is_display_output(payload: dict) -> bool:
    """Exclude saved structured payloads and previews from the result gallery."""

    role = str(payload.get("role") or "").strip().lower()
    return role not in {"structured_result", "step_preview", "geometry"}


def _structured_payloads(metadata: dict) -> dict:
    """Read owner-authorized data, without resolving arbitrary artifact paths."""
    payloads = {}
    for descriptor in metadata.get("structured_results") or ():
        if isinstance(descriptor, dict) and descriptor.get("kind") == "returned_data" and descriptor.get("storage") == "inline":
            if isinstance(descriptor.get("value"), dict):
                payloads.update(descriptor["value"])
    for key in ("returned_data", "result_payloads"):
        if isinstance(metadata.get(key), dict):
            payloads.update(metadata[key])
    return payloads


def _structured_text(metadata: dict) -> str | None:
    """Read already-authorized canonical text without resolving artifact paths."""

    for key in ("result_payloads", "returned_data"):
        payload = metadata.get(key)
        if isinstance(payload, dict) and isinstance(payload.get("text"), str):
            return payload["text"]

    structured_results = metadata.get("structured_results")
    if not isinstance(structured_results, list):
        return None
    for descriptor in structured_results:
        if not isinstance(descriptor, dict):
            continue
        if str(descriptor.get("kind") or "").strip().lower() != "returned_data":
            continue
        if str(descriptor.get("storage") or "").strip().lower() != "inline":
            continue
        payload = descriptor.get("value")
        if isinstance(payload, dict) and isinstance(payload.get("text"), str):
            return payload["text"]
    return None


def _first_entry_asset(entry: ImageAnnotationEntry) -> dict:
    assets = getattr(entry, "assets", []) or []
    if not isinstance(assets, list):
        return {}
    fallback: dict = {}
    target_ref = str(getattr(entry, "artifact_ref", "") or "").strip()
    target_kind = str(getattr(entry, "output_kind", "") or "").strip().lower()
    for asset in assets:
        if not isinstance(asset, dict):
            continue
        if not fallback:
            fallback = asset
        role = str(asset.get("role") or "").strip().lower()
        kind = str(asset.get("kind") or "").strip().lower()
        ref = str(asset.get("artifact_ref") or asset.get("ref") or "").strip()
        if target_ref and ref == target_ref:
            return asset
        if target_kind and kind == target_kind:
            return asset
        if role == "image_series" or kind == "element_view":
            return asset
    return fallback


def _entry_asset_ref(entry: ImageAnnotationEntry) -> str:
    asset = _first_entry_asset(entry)
    return str(
        asset.get("artifact_ref")
        or asset.get("ref")
        or getattr(entry, "artifact_ref", "")
        or ""
    ).strip()


def _entry_image_path(entry: ImageAnnotationEntry) -> str:
    asset = _first_entry_asset(entry)
    return str(asset.get("path") or getattr(entry, "image_path", "") or "").strip()


def _entry_output_kind(entry: ImageAnnotationEntry) -> str:
    asset = _first_entry_asset(entry)
    return str(
        getattr(entry, "output_kind", "")
        or asset.get("kind")
        or asset.get("role")
        or ""
    ).strip()


def _entry_output_label(kind: str) -> str:
    kind_key = str(kind or "").strip().lower()
    if kind_key in {"element_view", "image_series"}:
        return "View"
    if kind_key in _CUSTOM_OUTPUT_LABELS:
        return _CUSTOM_OUTPUT_LABELS[kind_key]
    return output_display_label(kind_key)


def _entry_human_note(entry: ImageAnnotationEntry) -> str:
    metadata = getattr(entry, "cv_metadata", {}) or {}
    if not isinstance(metadata, dict):
        return ""
    return str(metadata.get("human_note") or metadata.get("run_human_note") or "").strip()


def ordered_output_items(
    standard_outputs: dict[str, dict],
    extra_outputs: list[dict],
) -> list[tuple[str, dict]]:
    ordered: list[tuple[str, dict]] = []
    for kind in _STANDARD_OUTPUT_KIND_ORDER:
        payload = standard_outputs.get(kind)
        if isinstance(payload, dict) and payload:
            ordered.append((kind, payload))
    for item in extra_outputs:
        if not isinstance(item, dict):
            continue
        kind = str(item.get("kind") or "").strip()
        if not kind:
            continue
        ordered.append((kind, item))
    return ordered


def build_output_tiles_for_entry(
    entry: ImageAnnotationEntry,
    resolve_path: Callable[[str], str],
) -> list[dict]:
    metadata = getattr(entry, "cv_metadata", {}) or {}
    if not isinstance(metadata, dict):
        metadata = {}
    metadata_view = CvMetadataView.from_mapping(
        metadata,
        fallback_output_kind=str(getattr(entry, "output_kind", "") or ""),
    )

    standard_outputs = metadata_view.standard_outputs or {}
    extra_outputs = metadata_view.extra_outputs or []
    declared_output_kinds = _declared_output_kinds(metadata)

    available_output_kinds = [
        kind
        for kind, payload in ordered_output_items(standard_outputs, extra_outputs)
        if _is_display_output(payload)
    ]
    selected_modes = resolve_selected_output_modes(
        metadata,
        available_output_kinds=available_output_kinds,
    )
    selected_output_kinds = {
        output_mode_to_kind(mode)
        for mode in selected_modes
        if output_mode_to_kind(mode)
    }
    if declared_output_kinds:
        selected_output_kinds = set(declared_output_kinds)
    elif not selected_output_kinds:
        selected_output_kinds = set(available_output_kinds)

    primary_output_kind = metadata_view.primary_output_kind
    primary_resolved_path = resolve_path(str(getattr(entry, "image_path", "") or ""))

    tiles: list[dict] = []
    for kind, payload in ordered_output_items(standard_outputs, extra_outputs):
        kind_key = str(kind or "").strip().lower()
        if not _is_display_output(payload):
            continue
        if selected_output_kinds and kind_key not in selected_output_kinds:
            continue
        image_path = str(payload.get("path") or "").strip()
        resolved_path = resolve_path(image_path) if image_path else ""
        tiles.append(
            {
                "kind": kind_key,
                "label": _entry_output_label(kind_key),
                "image_path": resolved_path,
                "artifact_ref": str(
                    payload.get("artifact_ref") or payload.get("ref") or ""
                ).strip(),
                "cv_run_id": str(getattr(entry, "cv_run_id", "") or "").strip(),
                "is_primary": bool(
                    (primary_output_kind and primary_output_kind == kind_key)
                    or (resolved_path and resolved_path == primary_resolved_path)
                ),
            }
        )

    if "text" in declared_output_kinds:
        text = _structured_text(metadata_view.payload)
        if text is not None:
            tiles.append(
                {
                    "kind": "text",
                    "label": _entry_output_label("text"),
                    "text": text,
                    "cv_run_id": str(getattr(entry, "cv_run_id", "") or "").strip(),
                    "is_primary": primary_output_kind == "text",
                }
            )

    structured = _structured_payloads(metadata_view.payload)
    for kind in declared_output_kinds:
        if kind not in {"values", "elements", "detections", "contours"}:
            continue
        from screen_selector.cv.pipeline.method_graph_ui.graph_runtime import _describe_payload
        from screen_selector.cv.programmable.values import CVValuePayload
        value = structured.get(kind)
        if kind == "values" and value is not None:
            try:
                value = value if isinstance(value, CVValuePayload) else CVValuePayload.from_data(value)
            except (ValueError, TypeError) as exc:
                projected = {"kind": kind, "summary": str(exc), "table": None, "available": False}
            else:
                projected = _describe_payload(kind, value)
        else:
            projected = _describe_payload(kind, value)
        tiles.append({
            "kind": kind,
            "label": _entry_output_label(kind),
            "structured_payload": projected,
            "coordinate_contract": deepcopy((structured.get("contours_coordinate_contract") if kind == "contours" else None) or structured.get("spatial_mapping") or {}),
            "cv_run_id": str(getattr(entry, "cv_run_id", "") or "").strip(),
            "is_primary": primary_output_kind == kind,
        })

    if tiles:
        return tiles

    if declared_output_kinds:
        # An absent declared result must never be replaced by an entry/source image.
        return []

    fallback_kind = _entry_output_kind(entry).strip().lower()
    fallback_path = resolve_path(_entry_image_path(entry))
    return [
        {
            "kind": fallback_kind,
            "label": _entry_output_label(fallback_kind),
            "image_path": fallback_path,
            "artifact_ref": _entry_asset_ref(entry),
            "cv_run_id": str(getattr(entry, "cv_run_id", "") or "").strip(),
            "is_primary": True,
        }
    ]


def build_image_series_cards(
    image_series: list[ImageAnnotationEntry],
    resolve_path: Callable[[str], str],
) -> list[dict]:
    cards: list[dict] = []
    grouped_runs: OrderedDict[str, dict] = OrderedDict()

    for entry in list(image_series or []):
        annotation_status = refresh_image_series_annotation_state(entry)
        run_id = str(getattr(entry, "cv_run_id", "") or "").strip()
        entry_ref = {
            "image_path": resolve_path(_entry_image_path(entry)),
            "cv_run_id": run_id,
            "output_kind": _entry_output_kind(entry),
            "artifact_ref": _entry_asset_ref(entry),
            "annotation_target_id": str(
                getattr(entry, "annotation_target_id", "") or ""
            ).strip(),
            "annotation_state": str(annotation_status.get("state") or ""),
            "annotation_origin": str(annotation_status.get("origin") or ""),
            "annotation_needs_review": bool(
                annotation_status.get("needs_review") or False
            ),
        }
        if run_id:
            card = grouped_runs.get(run_id)
            if card is None:
                card = {
                    "entry_ref": entry_ref,
                    "annotation": getattr(entry, "annotation", ""),
                    "human_note": _entry_human_note(entry),
                    "annotation_state": str(annotation_status.get("state") or ""),
                    "annotation_origin": str(annotation_status.get("origin") or ""),
                    "annotation_needs_review": bool(
                        annotation_status.get("needs_review") or False
                    ),
                    "timestamp": getattr(entry, "timestamp", ""),
                    "outputs": [],
                }
                grouped_runs[run_id] = card
                cards.append(card)
            elif not str(card.get("human_note") or "").strip():
                card["human_note"] = _entry_human_note(entry)
            tiles = build_output_tiles_for_entry(entry, resolve_path)
            existing_kinds = {
                str(item.get("kind") or "").strip().lower()
                for item in card["outputs"]
            }
            for tile in tiles:
                tile_kind = str(tile.get("kind") or "").strip().lower()
                if tile_kind in existing_kinds:
                    continue
                card["outputs"].append(tile)
            continue

        cards.append(
            {
                "entry_ref": entry_ref,
                "annotation": getattr(entry, "annotation", ""),
                "human_note": _entry_human_note(entry),
                "annotation_state": str(annotation_status.get("state") or ""),
                "annotation_origin": str(annotation_status.get("origin") or ""),
                "annotation_needs_review": bool(
                    annotation_status.get("needs_review") or False
                ),
                "timestamp": getattr(entry, "timestamp", ""),
                "outputs": build_output_tiles_for_entry(entry, resolve_path),
            }
        )

    return cards
