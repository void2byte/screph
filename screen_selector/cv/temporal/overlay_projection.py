"""Project stored temporal observations into a canvas overlay at the playhead."""

from __future__ import annotations

from bisect import bisect_left, bisect_right
from operator import itemgetter


class TemporalOverlayProjectionService:
    def __init__(self, query_service, mapping_service_factory) -> None:
        self._query = query_service
        self._mapping_factory = mapping_service_factory
        self._projection = None

    def _project_tracks(self, run_id, placement, mapping):
        boxes = self._query.query_track_boxes(run_id)
        revision = (run_id, placement.timeline_id, placement.timeline_revision)
        cached = self._projection
        if cached is not None and cached[0] == revision and cached[1] is boxes:
            return cached[2]
        by_track = {}
        for box in boxes:
            for occurrence in mapping.project_source_ref(box.source_frame_ref):
                by_track.setdefault(box.track_id, []).append(
                    (occurrence.timeline_frame_index, box.bbox)
                )
        for values in by_track.values():
            values.sort()
        self._projection = revision, boxes, by_track
        return by_track

    def motion_overlay(self, run_id: str, timeline_frame_index: int, *, trail_length: int = 20) -> dict:
        mapping = self._mapping_factory()
        placement = mapping.resolve_placement(int(timeline_frame_index))
        observations = self._query.query_frame(run_id, placement.source_frame_ref)
        regions = []
        vectors = []
        badges = []
        for observation in observations:
            candidate_regions = ()
            if observation.output_kind == "motion_regions":
                candidate_regions = observation.payload.get("regions") or ()
            elif observation.output_kind == "track_observation":
                bbox = observation.payload.get("bbox")
                if observation.payload.get("state") == "tracked" and bbox:
                    candidate_regions = (
                        {
                            "bbox": bbox,
                            "confidence": observation.payload.get("confidence"),
                            "track_id": observation.payload.get("track_id", ""),
                        },
                    )
            elif observation.output_kind in {"detections", "detection_series"}:
                candidate_regions = tuple(
                    {
                        **dict(item),
                        "track_id": str(item.get("track_id") or item.get("detection_id") or ""),
                        "overlay_kind": "detection",
                    }
                    for item in observation.payload.get("detections") or ()
                    if isinstance(item, dict)
                )
            elif observation.output_kind in {"candidate_regions", "mask_candidate"}:
                candidate_regions = tuple(
                    {**dict(item), "overlay_kind": "candidate"}
                    for item in observation.payload.get("regions") or ()
                    if isinstance(item, dict)
                )
            elif observation.output_kind == "optical_flow_metric":
                vectors.extend(
                    {
                        **dict(item),
                        "kind": "optical_flow",
                        "temporal_node_id": str(
                            observation.payload.get("temporal_node_id") or ""
                        ),
                    }
                    for item in observation.payload.get("vectors") or ()
                    if isinstance(item, dict)
                )
            elif observation.output_kind == "temporal_event":
                state = str(observation.payload.get("state") or "")
                if state != "inactive":
                    badges.append(
                        {
                            "kind": "event",
                            "label": str(observation.payload.get("event_id") or "event"),
                            "state": state,
                        }
                    )
            elif observation.output_kind == "uav_stabilization_transform":
                state = str(observation.payload.get("state") or "invalid")
                valid_rect = observation.payload.get("valid_rect")
                if isinstance(valid_rect, dict) and state in {"warmup", "valid"}:
                    candidate_regions = (
                        {
                            "bbox": [
                                valid_rect.get("x", 0), valid_rect.get("y", 0),
                                valid_rect.get("width", 0), valid_rect.get("height", 0),
                            ],
                            "confidence": 1.0,
                            "label": "stabilization valid crop",
                            "overlay_kind": "stabilization_crop",
                        },
                    )
                for track in dict(observation.payload.get("tracks") or {}).get("sample") or ():
                    if not isinstance(track, dict):
                        continue
                    point = track.get("target")
                    if not isinstance(point, (list, tuple)) or len(point) != 2:
                        continue
                    candidate_regions = tuple(candidate_regions) + (
                        {
                            "bbox": [float(point[0]) - 2.0, float(point[1]) - 2.0, 4.0, 4.0],
                            "confidence": 1.0,
                            "track_id": str(track.get("track_id") or ""),
                            "label": (
                                "RANSAC inlier" if track.get("ransac_inlier")
                                else "LK accepted" if track.get("lk_accepted")
                                else "rejected track"
                            ),
                            "overlay_kind": "stabilization_track",
                        },
                    )
                if state != "valid":
                    issue = dict(observation.payload.get("issue") or {})
                    badges.append(
                        {
                            "kind": "stabilization",
                            "label": (
                                "Warm-up" if state == "warmup"
                                else f"Not stabilized: {issue.get('code', 'invalid')}"
                            ),
                            "state": state,
                        }
                    )
            for region in candidate_regions:
                bbox = region.get("bbox") if isinstance(region, dict) else None
                if not isinstance(bbox, (list, tuple)) or len(bbox) != 4:
                    continue
                x, y, width, height = (float(value) for value in bbox)
                if width <= 0 or height <= 0:
                    continue
                regions.append(
                    {
                        "x": x,
                        "y": y,
                        "width": width,
                        "height": height,
                        "confidence": float(region["confidence"]) if region.get("confidence") is not None else None,
                        "track_id": str(region.get("track_id") or ""),
                        "kind": str(
                            region.get("overlay_kind")
                            or ("track" if observation.output_kind == "track_observation" else "motion")
                        ),
                        "state": str(observation.payload.get("state") or ""),
                        "keyframe": bool(observation.payload.get("keyframe", False)),
                        "label": str(
                            region.get("label")
                            or region.get("class_name")
                            or region.get("detection_id")
                            or observation.payload.get("label")
                            or observation.payload.get("track_id")
                            or ("motion" if observation.output_kind == "motion_regions" else "")
                        ),
                        "temporal_node_id": str(
                            observation.payload.get("temporal_node_id") or ""
                        ),
                        "outline": [list(point) for point in region.get("outline") or ()],
                    }
                )
        trajectories = []
        ghosts = []
        tracks = self._project_tracks(run_id, placement, mapping)
        start_frame = timeline_frame_index - max(1, trail_length)
        for track_id, ordered in tracks.items():
            start = bisect_left(ordered, start_frame, key=itemgetter(0))
            current = bisect_left(ordered, timeline_frame_index, lo=start, key=itemgetter(0))
            after = bisect_right(ordered, timeline_frame_index, lo=current, key=itemgetter(0))
            if start < after:
                trajectories.append({
                    "track_id": track_id,
                    "points": [
                        [x + w / 2.0, y + h / 2.0]
                        for _, (x, y, w, h) in ordered[start:after]
                    ],
                })
            for relation, index in (("previous", current - 1), ("next", after)):
                if 0 <= index < len(ordered):
                    frame, bbox = ordered[index]
                    ghosts.append({
                        "track_id": track_id, "relation": relation,
                        "frame": frame, "bbox": list(bbox),
                    })
        if self._mapping_factory().resolve_placement(int(timeline_frame_index)) != placement:
            self._projection = None
            raise LookupError("Timeline changed during temporal overlay projection.")
        return {
            "run_id": run_id,
            "timeline_frame_index": int(timeline_frame_index),
            "regions": regions,
            "color": "#f59e0b",
            "trajectories": trajectories,
            "ghosts": ghosts,
            "vectors": vectors,
            "badges": badges,
        }


__all__ = ["TemporalOverlayProjectionService"]
