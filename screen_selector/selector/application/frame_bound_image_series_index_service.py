"""Standalone persistence service for frame-bound image-series indexes."""

from __future__ import annotations

import json
import logging
from dataclasses import replace
from pathlib import Path
from typing import Any, Mapping

from screen_selector.capture.domain.frame_bound_image_series_index import (
    FrameBoundImageSeriesCapture,
    FrameBoundImageSeriesIndex,
    FrameBoundImageSeriesIndexError,
)

logger = logging.getLogger(__name__)

FRAME_BOUND_IMAGE_SERIES_INDEX_SUFFIX = ".frame-bound-image-series-index.json"


class FrameBoundImageSeriesIndexService:
    """Mutable project-scoped facade over the immutable index model."""

    def __init__(self) -> None:
        self._index = FrameBoundImageSeriesIndex()
        self._project_file_path = ""
        self._project_state_available = True

    @property
    def index(self) -> FrameBoundImageSeriesIndex:
        return self._index

    def set_project_file_path(self, project_file_path: str | Path | None) -> None:
        """Synchronize the path of an already available project state.

        An unsaved project has no path but still owns a valid index. Path/UI
        projection cannot grant authority to a revoked index; transitions must
        explicitly revoke it, then clear or load the new owner's state.
        """
        self.require_project_state_available()
        self._project_file_path = str(project_file_path or "")

    def revoke_project_binding(self) -> None:
        """Retain recoverable data while denying both implicit and Save As writes."""
        self._project_file_path = ""
        self._project_state_available = False

    def require_project_state_available(self) -> None:
        if not self._project_state_available:
            raise FrameBoundImageSeriesIndexError(
                "Frame-bound project index is unavailable after a project transition."
            )

    def clear(self) -> None:
        self._index = FrameBoundImageSeriesIndex()
        self._project_state_available = True

    def snapshot(self) -> dict[str, Any]:
        """Return a detached project snapshot for Undo/Redo integration."""
        return dict(self._index.to_dict())

    def restore_snapshot(self, payload: Mapping[str, Any] | None) -> None:
        """Restore an in-memory index without writing its sidecar file."""
        self._index = FrameBoundImageSeriesIndex.from_dict(dict(payload or {}))

    def load(self, project_file_path: str | Path) -> FrameBoundImageSeriesIndex:
        self.revoke_project_binding()
        candidate = (
            read_frame_bound_image_series_index(project_file_path)
            or FrameBoundImageSeriesIndex()
        )
        self._index = candidate
        self._project_file_path = str(project_file_path)
        self._project_state_available = True
        return self._index

    def save(self, project_file_path: str | Path | None = None) -> Path | None:
        self.require_project_state_available()
        target = str(project_file_path or self._project_file_path or "")
        if not target:
            raise FrameBoundImageSeriesIndexError(
                "Cannot save frame-bound index without project file path."
            )
        self.set_project_file_path(target)
        if not self._index.areas:
            path = frame_bound_image_series_index_path(target)
            path.unlink(missing_ok=True)
            return None
        return write_frame_bound_image_series_index(target, self._index)

    def add_capture(
        self,
        area_id: str,
        capture: FrameBoundImageSeriesCapture | Mapping[str, Any],
    ) -> None:
        self.require_project_state_available()
        normalized = (
            capture
            if isinstance(capture, FrameBoundImageSeriesCapture)
            else FrameBoundImageSeriesCapture.from_dict(capture)
        )
        self._index = self._index.add_capture(
            area_id,
            normalized,
            last_known_bbox=normalized.bbox,
        )

    def captures_for_area(
        self,
        area_id: str,
    ) -> tuple[FrameBoundImageSeriesCapture, ...]:
        return self._index.captures_for_area(area_id)

    def remove_area(
        self,
        area_id: str,
    ) -> tuple[FrameBoundImageSeriesCapture, ...]:
        self.require_project_state_available()
        normalized = str(area_id or "").strip()
        area = self._index.areas.get(normalized)
        if area is None:
            return ()
        areas = dict(self._index.areas)
        del areas[normalized]
        self._index = replace(self._index, areas=areas)
        return tuple(area.captures)

    def remove_capture_for_entry(
        self,
        area_id: str,
        annotation_target_id: str,
    ) -> tuple[FrameBoundImageSeriesCapture, ...]:
        self.require_project_state_available()
        normalized_area_id = str(area_id or "").strip()
        normalized_target_id = str(annotation_target_id or "").strip()
        if not normalized_area_id or not normalized_target_id:
            return ()
        area = self._index.areas.get(normalized_area_id)
        if area is None:
            return ()
        removed = tuple(
            capture
            for capture in area.captures
            if normalized_target_id
            in {
                str(capture.image_series_entry_id or "").strip(),
                str(capture.annotation_target_id or "").strip(),
            }
        )
        if not removed:
            return ()
        removed_ids = {capture.capture_id for capture in removed}
        remaining = tuple(
            capture
            for capture in area.captures
            if capture.capture_id not in removed_ids
        )
        areas = dict(self._index.areas)
        if remaining:
            areas[normalized_area_id] = replace(area, captures=remaining)
        else:
            del areas[normalized_area_id]
        self._index = replace(self._index, areas=areas)
        return removed

    def count_records_in_frame_ranges(self, ranges: object) -> int:
        from screen_selector.shared.frame_range_remap import (
            normalize_frame_delete_ranges,
        )

        normalized = normalize_frame_delete_ranges(ranges or ())
        return sum(
            1
            for area in self._index.areas.values()
            for capture in area.captures
            if any(
                item.start_frame <= capture.frame_index <= item.end_frame
                for item in normalized
            )
        )

    def remap_after_frame_delete(self, ranges: object) -> None:
        self.require_project_state_available()
        from screen_selector.shared.frame_range_remap import (
            normalize_frame_delete_ranges,
            remap_frame_index_after_delete,
        )

        normalized = normalize_frame_delete_ranges(ranges or ())
        areas = {}
        for area_id, area in self._index.areas.items():
            by_frame: dict[int, FrameBoundImageSeriesCapture] = {}
            for capture in area.captures:
                remapped = remap_frame_index_after_delete(
                    capture.frame_index,
                    normalized,
                )
                if remapped is None:
                    continue
                updated = replace(capture, frame_index=remapped)
                previous = by_frame.get(remapped)
                if previous is None or updated.captured_at >= previous.captured_at:
                    by_frame[remapped] = updated
            captures = tuple(by_frame[index] for index in sorted(by_frame))
            if captures:
                areas[area_id] = replace(area, captures=captures)
        self._index = replace(self._index, areas=areas)

    def remap_reordered_frames(self, segments) -> None:
        self.require_project_state_available()
        from screen_selector.capture.domain.timeline_session_state import remap_reordered_frame
        self._index = replace(self._index, areas={
            key: replace(area, captures=tuple(sorted(
                (replace(capture, frame_index=remap_reordered_frame(capture.frame_index, segments))
                 for capture in area.captures), key=lambda capture: capture.frame_index)))
            for key, area in self._index.areas.items()
        })


def frame_bound_image_series_index_path(project_file_path: str | Path) -> Path:
    project_path = Path(project_file_path)
    return project_path.with_name(
        f"{project_path.stem}{FRAME_BOUND_IMAGE_SERIES_INDEX_SUFFIX}"
    )


def write_frame_bound_image_series_index(
    project_file_path: str | Path,
    index: FrameBoundImageSeriesIndex,
) -> Path:
    path = frame_bound_image_series_index_path(project_file_path)
    temp_path = path.with_suffix(path.suffix + ".tmp")
    payload = index.to_dict()
    payload["project_ref"] = {
        **dict(payload.get("project_ref") or {}),
        "path": Path(project_file_path).name,
    }
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        temp_path.write_text(
            json.dumps(payload, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
        temp_path.replace(path)
    except Exception as exc:
        logger.exception("Failed to write frame-bound image-series index: %s", path)
        try:
            temp_path.unlink(missing_ok=True)
        except OSError:
            logger.exception("Failed to remove temporary index file: %s", temp_path)
        raise FrameBoundImageSeriesIndexError(
            f"Failed to write frame-bound image-series index: {path}. {exc}"
        ) from exc
    return path


def read_frame_bound_image_series_index(
    project_file_path: str | Path,
) -> FrameBoundImageSeriesIndex | None:
    path = frame_bound_image_series_index_path(project_file_path)
    if not path.exists():
        return None
    if not path.is_file():
        raise FrameBoundImageSeriesIndexError(f"Index path is not a file: {path}")
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except Exception as exc:
        logger.exception("Failed to read frame-bound image-series index: %s", path)
        raise FrameBoundImageSeriesIndexError(
            f"Failed to read frame-bound image-series index: {path}. {exc}"
        ) from exc
    if not isinstance(payload, dict):
        raise FrameBoundImageSeriesIndexError("Index root must be an object.")
    index = FrameBoundImageSeriesIndex.from_dict(payload)
    project_ref = dict(index.project_ref)
    project_ref["path"] = str(
        (path.parent / str(project_ref.get("path") or "")).resolve(strict=False)
    )
    return replace(index, project_ref=project_ref)
