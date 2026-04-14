from __future__ import annotations

from collections import OrderedDict
from typing import Callable

from screen_selector.cv.methods.core.output_modes import (
    output_display_label,
    output_mode_to_kind,
    resolve_selected_output_modes,
)
from screen_selector.selector.domain.models import ImageAnnotationEntry


_STANDARD_OUTPUT_KIND_ORDER = ("mask", "grayscale", "cutout")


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

    standard_outputs = metadata.get("standard_outputs")
    if not isinstance(standard_outputs, dict):
        standard_outputs = {}
    extra_outputs = metadata.get("extra_outputs")
    if not isinstance(extra_outputs, list):
        extra_outputs = []

    available_output_kinds = [
        kind for kind, _payload in ordered_output_items(standard_outputs, extra_outputs)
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
    if not selected_output_kinds:
        selected_output_kinds = set(available_output_kinds)

    primary_output_kind = str(
        metadata.get("primary_output_kind") or getattr(entry, "output_kind", "") or ""
    ).strip().lower()
    primary_resolved_path = resolve_path(str(getattr(entry, "image_path", "") or ""))

    tiles: list[dict] = []
    for kind, payload in ordered_output_items(standard_outputs, extra_outputs):
        kind_key = str(kind or "").strip().lower()
        if selected_output_kinds and kind_key not in selected_output_kinds:
            continue
        image_path = str(payload.get("path") or "").strip()
        resolved_path = resolve_path(image_path) if image_path else ""
        tiles.append(
            {
                "kind": kind_key,
                "label": output_display_label(kind_key),
                "image_path": resolved_path,
                "artifact_ref": str(payload.get("artifact_ref") or "").strip(),
                "cv_run_id": str(getattr(entry, "cv_run_id", "") or "").strip(),
                "is_primary": bool(
                    (primary_output_kind and primary_output_kind == kind_key)
                    or (resolved_path and resolved_path == primary_resolved_path)
                ),
            }
        )

    if tiles:
        return tiles

    fallback_kind = str(getattr(entry, "output_kind", "") or "").strip().lower()
    fallback_path = resolve_path(str(getattr(entry, "image_path", "") or ""))
    return [
        {
            "kind": fallback_kind,
            "label": output_display_label(fallback_kind),
            "image_path": fallback_path,
            "artifact_ref": str(getattr(entry, "artifact_ref", "") or "").strip(),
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
        run_id = str(getattr(entry, "cv_run_id", "") or "").strip()
        entry_ref = {
            "image_path": resolve_path(str(getattr(entry, "image_path", "") or "")),
            "cv_run_id": run_id,
            "output_kind": str(getattr(entry, "output_kind", "") or "").strip(),
        }
        if run_id:
            card = grouped_runs.get(run_id)
            if card is None:
                card = {
                    "entry_ref": entry_ref,
                    "annotation": getattr(entry, "annotation", ""),
                    "timestamp": getattr(entry, "timestamp", ""),
                    "outputs": [],
                }
                grouped_runs[run_id] = card
                cards.append(card)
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
                "timestamp": getattr(entry, "timestamp", ""),
                "outputs": build_output_tiles_for_entry(entry, resolve_path),
            }
        )

    return cards
