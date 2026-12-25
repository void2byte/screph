from __future__ import annotations

from datetime import datetime, timezone
import json
from pathlib import Path
from typing import Any, Mapping

from utils.app_paths import get_runtime_file

from .models import (
    TimelineInterval,
    TimelineIntervalSelection,
    TimelineSelectionSnapshot,
)

TIMELINE_SELECTION_SCHEMA_VERSION = "0.1.0"
TIMELINE_SELECTION_STORAGE_VERSION = 1
PRODUCER = "Screph"


def timeline_selection_state_path() -> Path:
    return get_runtime_file("screen_selector", "cv", "timeline_selection_state.json")


def timeline_selection_manifest_path() -> Path:
    return get_runtime_file("screen_selector", "cv", "timeline_selection_manifest.json")


def snapshot_to_dict(snapshot: TimelineSelectionSnapshot) -> dict[str, Any]:
    selections = []
    for selection in snapshot.selections:
        if selection.interval is None:
            continue
        selections.append(
            {
                "selection_id": selection.selection_id,
                "source": selection.source,
                "start_frame": selection.interval.normalized_start_frame,
                "end_frame": selection.interval.normalized_end_frame,
                "label": selection.label,
                "tags": list(selection.tags),
                "note": selection.note,
                "coordinate_contract": _timeline_frame_coordinate_contract(),
            }
        )

    active_selection_id = ""
    if (
        snapshot.active is not None
        and not snapshot.active.is_draft
        and snapshot.active.selection_id
        and any(
            selection.selection_id == snapshot.active.selection_id
            for selection in snapshot.selections
        )
    ):
        active_selection_id = snapshot.active.selection_id

    return {
        "json_role": "timeline_selection_snapshot",
        "schema_version": TIMELINE_SELECTION_STORAGE_VERSION,
        "schema_version_semver": TIMELINE_SELECTION_SCHEMA_VERSION,
        "producer": PRODUCER,
        "coordinate_contract": _timeline_frame_coordinate_contract(),
        "active_selection_id": active_selection_id,
        "selections": selections,
    }


def selection_manifest_to_dict(
    snapshot: TimelineSelectionSnapshot,
    context: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    normalized_context = dict(context or {})
    dataset_entries = _build_dataset_entries(snapshot)
    coordinate_contract = _timeline_frame_coordinate_contract(normalized_context)
    return {
        "manifest_type": "timeline_selection_manifest",
        "json_role": "timeline_selection_manifest",
        "schema_version": TIMELINE_SELECTION_STORAGE_VERSION,
        "schema_version_semver": TIMELINE_SELECTION_SCHEMA_VERSION,
        "producer": PRODUCER,
        "created_at": datetime.now(timezone.utc).isoformat(),
        "timeline_selection": snapshot_to_dict(snapshot),
        "context": normalized_context,
        "coordinate_contract": coordinate_contract,
        "assets": _build_source_asset_entries(normalized_context),
        "provenance": {
            "producer": PRODUCER,
            "module": "cv.timeline.selection_manifest",
            "implementation": str(normalized_context.get("implementation") or ""),
            "source_type": str(normalized_context.get("source_type") or ""),
            "frame_count": int(normalized_context.get("frame_count") or 0),
            "frame_rate": float(normalized_context.get("frame_rate") or 0.0),
            "current_frame": int(normalized_context.get("current_frame") or 0),
        },
        "dataset_entries": dataset_entries,
        "dataset_summary": _build_dataset_summary(dataset_entries),
    }


def snapshot_from_mapping(data: Mapping[str, Any] | None) -> TimelineSelectionSnapshot:
    if not data:
        return TimelineSelectionSnapshot()

    raw_selections = data.get("selections")
    active_selection_id = str(data.get("active_selection_id") or "")
    if not isinstance(raw_selections, list):
        return TimelineSelectionSnapshot()

    selections: list[TimelineIntervalSelection] = []
    active_selection: TimelineIntervalSelection | None = None
    for raw_selection in raw_selections:
        if not isinstance(raw_selection, Mapping):
            continue
        try:
            start_frame = int(raw_selection.get("start_frame", 0))
            end_frame = int(raw_selection.get("end_frame", 0))
        except (TypeError, ValueError):
            continue
        selection = TimelineIntervalSelection(
            interval=TimelineInterval(start_frame, end_frame),
            is_draft=False,
            source=str(raw_selection.get("source") or "timeline"),
            selection_id=str(raw_selection.get("selection_id") or ""),
            label=str(raw_selection.get("label") or ""),
            tags=tuple(
                tag
                for tag in (
                    str(item).strip()
                    for item in raw_selection.get("tags", [])
                    if item is not None
                )
                if tag
            ),
            note=str(raw_selection.get("note") or ""),
        )
        selections.append(selection)
        if selection.selection_id and selection.selection_id == active_selection_id:
            active_selection = selection

    return TimelineSelectionSnapshot(
        selections=tuple(selections),
        active=active_selection,
    )


def selection_manifest_from_mapping(
    data: Mapping[str, Any] | None,
) -> TimelineSelectionSnapshot:
    if not data:
        return TimelineSelectionSnapshot()
    timeline_selection = data.get("timeline_selection")
    if isinstance(timeline_selection, Mapping):
        return snapshot_from_mapping(timeline_selection)
    return snapshot_from_mapping(data)


def load_timeline_selection_snapshot(
    path: Path | None = None,
) -> TimelineSelectionSnapshot:
    target_path = path or timeline_selection_state_path()
    try:
        if not target_path.exists():
            return TimelineSelectionSnapshot()
        raw = json.loads(target_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return TimelineSelectionSnapshot()
    if not isinstance(raw, Mapping):
        return TimelineSelectionSnapshot()
    return snapshot_from_mapping(raw)


def save_timeline_selection_snapshot(
    snapshot: TimelineSelectionSnapshot,
    path: Path | None = None,
) -> Path:
    target_path = path or timeline_selection_state_path()
    target_path.parent.mkdir(parents=True, exist_ok=True)
    target_path.write_text(
        json.dumps(snapshot_to_dict(snapshot), ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    return target_path


def load_timeline_selection_manifest(
    path: Path | None = None,
) -> TimelineSelectionSnapshot:
    target_path = path or timeline_selection_manifest_path()
    try:
        if not target_path.exists():
            return TimelineSelectionSnapshot()
        raw = json.loads(target_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return TimelineSelectionSnapshot()
    if not isinstance(raw, Mapping):
        return TimelineSelectionSnapshot()
    return selection_manifest_from_mapping(raw)


def save_timeline_selection_manifest(
    snapshot: TimelineSelectionSnapshot,
    path: Path | None = None,
    context: Mapping[str, Any] | None = None,
) -> Path:
    target_path = path or timeline_selection_manifest_path()
    target_path.parent.mkdir(parents=True, exist_ok=True)
    target_path.write_text(
        json.dumps(
            selection_manifest_to_dict(snapshot, context=context),
            ensure_ascii=False,
            indent=2,
        ),
        encoding="utf-8",
    )
    return target_path


def _build_dataset_entries(
    snapshot: TimelineSelectionSnapshot,
) -> list[dict[str, Any]]:
    entries: list[dict[str, Any]] = []
    for index, selection in enumerate(snapshot.selections, start=1):
        if selection.interval is None:
            continue
        label = str(selection.label or "").strip()
        tags = tuple(
            tag for tag in (str(tag).strip() for tag in selection.tags) if tag
        )
        split = _infer_dataset_split(tags)
        entries.append(
            {
                "sample_id": selection.selection_id or f"selection_{index:03d}",
                "selection_id": selection.selection_id,
                "start_frame": selection.interval.normalized_start_frame,
                "end_frame": selection.interval.normalized_end_frame,
                "frame_span": (
                    selection.interval.normalized_end_frame
                    - selection.interval.normalized_start_frame
                    + 1
                ),
                "coordinate_contract": _timeline_frame_coordinate_contract(),
                "label": label,
                "tags": list(tags),
                "note": selection.note,
                "split": split,
                "is_active": (
                    snapshot.active is not None
                    and snapshot.active.selection_id == selection.selection_id
                ),
            }
        )
    return entries


def _build_dataset_summary(
    dataset_entries: list[dict[str, Any]],
) -> dict[str, Any]:
    label_catalog: dict[str, int] = {}
    tag_catalog: dict[str, int] = {}
    split_counts = {"train": 0, "val": 0, "test": 0, "unspecified": 0}

    for entry in dataset_entries:
        label = str(entry.get("label") or "").strip()
        if label:
            label_catalog[label] = label_catalog.get(label, 0) + 1

        for tag in entry.get("tags", []):
            normalized_tag = str(tag).strip()
            if not normalized_tag:
                continue
            tag_catalog[normalized_tag] = tag_catalog.get(normalized_tag, 0) + 1

        split = str(entry.get("split") or "unspecified").strip().lower()
        if split not in split_counts:
            split = "unspecified"
        split_counts[split] += 1

    return {
        "selection_count": len(dataset_entries),
        "labeled_count": sum(label_catalog.values()),
        "label_catalog": label_catalog,
        "tag_catalog": tag_catalog,
        "split_counts": split_counts,
    }


def _infer_dataset_split(tags: tuple[str, ...]) -> str:
    normalized_tags = {tag.strip().lower() for tag in tags if tag.strip()}
    if "train" in normalized_tags:
        return "train"
    if "val" in normalized_tags or "valid" in normalized_tags or "validation" in normalized_tags:
        return "val"
    if "test" in normalized_tags:
        return "test"
    return "unspecified"


def _timeline_frame_coordinate_contract(
    context: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    normalized_context = dict(context or {})
    contract: dict[str, Any] = {
        "space": "capture_timeline_frame_index",
        "units": "frame",
        "origin": "zero_based",
    }
    if "frame_rate" in normalized_context:
        contract["fps"] = _float(normalized_context.get("frame_rate"), default=0.0)
    if "frame_count" in normalized_context:
        contract["frame_count"] = _int(normalized_context.get("frame_count"), default=0)
    if normalized_context.get("source_type"):
        contract["source_type"] = str(normalized_context.get("source_type") or "")
    return contract


def _build_source_asset_entries(context: Mapping[str, Any]) -> list[dict[str, Any]]:
    entries: list[dict[str, Any]] = []
    for key, role in (
        ("source_artifact_ref", "timeline_source"),
        ("source_ref", "timeline_source"),
        ("source_path", "timeline_source"),
        ("capture_path", "capture_source"),
        ("video_path", "video_source"),
    ):
        value = str(context.get(key) or "").strip()
        if not value:
            continue
        entry: dict[str, Any] = {"role": role}
        if key.endswith("_path"):
            entry["path"] = value
        else:
            entry["ref"] = value
        source_type = str(context.get("source_type") or "").strip()
        if source_type:
            entry["source_type"] = source_type
        if entry not in entries:
            entries.append(entry)
    return entries


def _int(value: object, *, default: int) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


def _float(value: object, *, default: float) -> float:
    try:
        return float(value)
    except (TypeError, ValueError):
        return default
