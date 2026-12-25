from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Mapping

from ..selection.models import TimelineSelectionSnapshot
from .manifest_adapter import (
    otio_like_dict_to_selection_manifest,
    selection_manifest_to_otio_like_dict,
    selection_snapshot_to_otio_like_dict,
)


def save_selection_manifest_as_otio_like(
    manifest: Mapping[str, Any],
    path: Path,
) -> Path:
    payload = selection_manifest_to_otio_like_dict(manifest)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    return path


def save_selection_snapshot_as_otio_like(
    snapshot: TimelineSelectionSnapshot,
    path: Path,
    context: Mapping[str, Any] | None = None,
) -> Path:
    payload = selection_snapshot_to_otio_like_dict(snapshot, context=context)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    return path


def load_otio_like_as_selection_manifest(path: Path) -> dict[str, Any]:
    raw = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(raw, Mapping):
        return {}
    return otio_like_dict_to_selection_manifest(raw)
