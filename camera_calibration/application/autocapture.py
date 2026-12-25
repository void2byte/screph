"""Bounded static-target acquisition policy; owns no camera or Qt objects."""
from collections import deque
from copy import deepcopy
from dataclasses import dataclass
import hashlib
import math

import cv2
import numpy as np

from vision.calibration import Observation


PROVENANCE_SCHEMA = "screph.calibration-frame-provenance.v1"


def frame_provenance(frame: dict) -> dict:
    """Keep opaque acquisition identity and raw geometry, never camera URLs."""
    key = frame.get("source_key")
    sequence = frame.get("sequence")
    if not isinstance(key, str) or not key or len(key) > 32768 or type(sequence) is not int or sequence < 0:
        raise ValueError("invalid_capture_identity")
    metadata = frame.get("provenance", {})
    if not isinstance(metadata, dict):
        raise ValueError("invalid_capture_provenance")
    source = metadata.get("calibration_source", {})
    if not isinstance(source, dict):
        raise ValueError("invalid_capture_provenance")
    geometry = source.get("geometry")
    if geometry is not None:
        from camera_calibration.domain import AcquisitionGeometry
        from dataclasses import asdict
        import json
        geometry = json.loads(json.dumps(asdict(AcquisitionGeometry(**geometry))))
        if geometry["processing_chain"]:
            raise ValueError("corrected_capture_frame")
        if tuple(geometry["image_size"]) != (frame["image"].shape[1], frame["image"].shape[0]):
            raise ValueError("capture_geometry_mismatch")
        if source.get("source_revision") != key:
            raise ValueError("capture_provenance_stale")
    result = {"schema": PROVENANCE_SCHEMA, "origin": "capture", "raw_evidence": "capture_owned" if geometry else "operator_asserted",
              "source_revision_digest": hashlib.sha256(key.encode("utf-8")).hexdigest(),
              "sequence": sequence, "physical_identity": "operator_confirmed_unknown_hardware"}
    if geometry:
        result["geometry"] = geometry
        identity = source.get("source_id")
        if not isinstance(identity, str) or not identity:
            raise ValueError("invalid_capture_provenance")
        result["source_identity_digest"] = hashlib.sha256(identity.encode("utf-8")).hexdigest()
    timestamp = metadata.get("acquired_monotonic_ns")
    if timestamp is not None:
        if type(timestamp) is not int or timestamp < 0:
            raise ValueError("invalid_capture_provenance")
        result["acquired_monotonic_ns"] = timestamp
    return result


def validate_provenance(value, observation=None):
    if value == {}:
        return  # Legacy/imported datasets have no claimed Capture authority.
    if not isinstance(value, dict) or value.get("schema") != PROVENANCE_SCHEMA:
        raise ValueError("invalid_sample_provenance")
    import json
    import re
    if len(json.dumps(value, allow_nan=False)) > 8192:
        raise ValueError("invalid_sample_provenance")
    if value.get("origin") == "capture_sequence":
        _validate_sequence_provenance(value)
        return
    allowed = {"schema", "origin", "raw_evidence", "source_revision_digest", "source_identity_digest", "sequence",
               "physical_identity", "geometry", "acquired_monotonic_ns"}
    if set(value) - allowed or value.get("origin") != "capture" or value.get("raw_evidence") not in {"capture_owned", "operator_asserted"}:
        raise ValueError("invalid_sample_provenance")
    if value.get("physical_identity") != "operator_confirmed_unknown_hardware":
        raise ValueError("invalid_sample_provenance")
    for key in ("source_revision_digest", "source_identity_digest"):
        if (key == "source_revision_digest" or key in value) and not re.fullmatch("[0-9a-f]{64}", str(value.get(key, ""))):
            raise ValueError("invalid_sample_provenance")
    for key in ("sequence", "acquired_monotonic_ns"):
        if (key == "sequence" or key in value) and (type(value.get(key)) is not int or value[key] < 0):
            raise ValueError("invalid_sample_provenance")
    if "geometry" in value:
        from camera_calibration.domain import AcquisitionGeometry
        geometry = AcquisitionGeometry(**value["geometry"])
        if geometry.processing_chain or (observation and geometry.image_size != observation.image_size):
            raise ValueError("capture_geometry_mismatch")
    if value["raw_evidence"] == "capture_owned" and ("geometry" not in value or "source_identity_digest" not in value):
        raise ValueError("invalid_sample_provenance")


def sequence_provenance(value):
    result = {"schema": PROVENANCE_SCHEMA, "origin": "capture_sequence", "raw_evidence": "operator_asserted", **deepcopy(value)}
    validate_provenance(result)
    return result


def _validate_sequence_provenance(value):
    from screen_selector.capture.domain.temporal_identity import SourceFrameRef, TimelinePlacement
    from vision.calibration.contracts import checked_text
    import re
    required = {"schema", "origin", "raw_evidence", "snapshot_id", "source_frame_ref", "timeline_placement", "source_file_sha256", "identity_basis"}
    optional = {"decoded_timestamp_ns", "decoded_duration_ns", "timestamp_quality", "capture_revision_verification"}
    if not required <= set(value) or set(value) - required - optional or value["raw_evidence"] != "operator_asserted" or value["identity_basis"] != "frozen_file_bytes_not_physical_camera":
        raise ValueError("invalid_sample_provenance")
    checked_text(value["snapshot_id"], "sequence snapshot")
    if not re.fullmatch("[0-9a-f]{64}", str(value["source_file_sha256"])):
        raise ValueError("invalid_sample_provenance")
    def ref(data):
        if not isinstance(data, dict) or set(data) - {"asset_id", "asset_revision_id", "source_frame_ordinal", "pts_ns", "duration_ns", "member_revision_id"}:
            raise ValueError("invalid_sample_provenance")
        for key in ("asset_id", "asset_revision_id", "member_revision_id"):
            if key in data and data[key] is not None:
                checked_text(data[key], key)
        for key in ("source_frame_ordinal", "pts_ns", "duration_ns"):
            if data.get(key) is not None and (type(data[key]) is not int or abs(data[key]) > 2**63 - 1):
                raise ValueError("invalid_sample_provenance")
        if data.get("source_frame_ordinal") is None and data.get("pts_ns") is None:
            raise ValueError("invalid_sample_provenance")
        return SourceFrameRef.from_dict(data)
    source = ref(value["source_frame_ref"])
    for key in ("decoded_timestamp_ns", "decoded_duration_ns"):
        if value.get(key) is not None and (type(value[key]) is not int or abs(value[key]) > 2**63 - 1 or (key == "decoded_duration_ns" and value[key] < 0)):
            raise ValueError("invalid_sample_provenance")
    if "timestamp_quality" in value and value["timestamp_quality"] not in {"exact_pts", "declared_source_pts", "unavailable"}:
        raise ValueError("invalid_sample_provenance")
    if "capture_revision_verification" in value and value["capture_revision_verification"] not in {"sha256_match", "selected_bytes_hashed_unverified_catalog_revision"}:
        raise ValueError("invalid_sample_provenance")
    placement = value["timeline_placement"]
    if placement is not None:
        if not isinstance(placement, dict) or set(placement) != {"timeline_id", "timeline_revision", "clip_id", "timeline_frame_index", "source_frame_ref"}:
            raise ValueError("invalid_sample_provenance")
        for key in ("timeline_id", "clip_id"):
            checked_text(placement[key], key)
        for key in ("timeline_revision", "timeline_frame_index"):
            if type(placement[key]) is not int or not 0 <= placement[key] <= 2**63-1:
                raise ValueError("invalid_sample_provenance")
        parsed = TimelinePlacement(**{**placement, "source_frame_ref": ref(placement["source_frame_ref"])})
        if parsed.source_frame_ref != source:
            raise ValueError("capture_provenance_stale")


def projective_axes(observation: Observation) -> tuple[float, float]:
    """Signed perspective change along both board axes; no pose/K claim."""
    objects = np.asarray(observation.object_points)[:, :2]
    extent = np.ptp(objects, axis=0)
    if (extent <= 0).any():
        return 0., 0.
    normalized = (objects - objects.mean(axis=0)) / extent
    homography, _ = cv2.findHomography(normalized, np.asarray(observation.image_points), 0)
    if homography is None or abs(homography[2, 2]) < 1e-12:
        return 0., 0.
    return tuple(float(v) for v in np.clip(homography[2, :2] / homography[2, 2], -2, 2))


def diverse_views(observations) -> dict:
    views = tuple(observations)
    if not views:
        return {"quadrants": 0, "edge_views": 0, "scale_span": 0., "axis_spans": (0., 0.), "ready": False}
    qualities = [o.quality for o in views]
    axes = np.asarray([projective_axes(o) for o in views])
    quadrants = len({(q.center_x > .5, q.center_y > .5) for q in qualities})
    edges = sum(min(q.center_x, 1-q.center_x, q.center_y, 1-q.center_y) < .3 for q in qualities)
    scale = max(q.coverage for q in qualities) - min(q.coverage for q in qualities)
    spans = tuple(float(v) for v in np.ptp(axes, axis=0))
    return {"quadrants": quadrants, "edge_views": edges, "scale_span": scale, "axis_spans": spans,
            "ready": quadrants == 4 and edges >= 2 and scale >= .05 and min(spans) >= .08}


@dataclass
class CaptureDecision:
    selected: dict | None
    reason: str
    released: tuple[dict, ...] = ()


class StableCaptureGate:
    """Three new detections over >=0.6s, <=0.25% image motion, 1s cooldown."""
    def __init__(self):
        self.pending = deque(maxlen=3)
        self.seen = deque(maxlen=24)
        self.source = ""
        self.cooldown_until = 0.

    def reset(self):
        released = tuple(row for _, row, _ in self.pending)
        self.pending.clear()
        self.seen.clear()
        self.source = ""
        self.cooldown_until = 0.
        return released

    def offer(self, row, now, *, min_blur):
        observation = row.get("observation")
        from .session import observation_from_dict
        observation = observation_from_dict(observation) if observation else None
        source = row.get("provenance", {}).get("source_revision_digest", "")
        released = []
        if self.source and source != self.source:
            released.extend(self.reset())
        self.source = source
        if observation is None or observation.quality.blur < min_blur:
            released.extend(row for _, row, _ in self.pending)
            self.pending.clear()
            return CaptureDecision(None, row.get("reason", "target_not_found") if observation is None else "low_sharpness", tuple(released + [row]))
        identity = (row.get("provenance", {}).get("sequence"), observation.image_digest)
        if (self.seen and identity[0] <= self.seen[-1][0]) or any(identity[1] == digest for seq, digest in self.seen):
            return CaptureDecision(None, "frozen_capture_frame", (row,))
        self.seen.append(identity)
        if now < self.cooldown_until:
            return CaptureDecision(None, "capture_cooldown", (row,))
        if self.pending and not self._stable(self.pending[0][2], observation):
            released.extend(row for _, row, _ in self.pending)
            self.pending.clear()
        if len(self.pending) == self.pending.maxlen:
            released.append(self.pending.popleft()[1])
        acquired = row.get("provenance", {}).get("acquired_monotonic_ns")
        sample_time = acquired / 1e9 if acquired is not None else now
        if self.pending and sample_time <= self.pending[-1][0]:
            released.extend(row for _, row, _ in self.pending)
            self.pending.clear()
        self.pending.append((sample_time, row, observation))
        if len(self.pending) < 3 or sample_time - self.pending[0][0] < .6:
            return CaptureDecision(None, "hold_target_still", tuple(released))
        selected = max(self.pending, key=lambda value: value[2].quality.blur)[1]
        selected = deepcopy(selected)
        released.extend(row for _, row, _ in self.pending if row["uid"] != selected["uid"])
        self.pending.clear()
        self.cooldown_until = now + 1.
        return CaptureDecision(selected, "stable_capture", tuple(released))

    @staticmethod
    def _stable(left, right):
        if left.image_size != right.image_size:
            return False
        old = dict(zip(left.object_points, left.image_points))
        pairs = [(old[point], pixel) for point, pixel in zip(right.object_points, right.image_points) if point in old]
        if len(pairs) < max(6, .8 * max(len(left.image_points), len(right.image_points))):
            return False
        shifts = np.linalg.norm(np.asarray([b for a, b in pairs]) - np.asarray([a for a, b in pairs]), axis=1)
        return float(np.max(shifts)) <= max(1.5, .0025 * math.hypot(*left.image_size))


class PreliminaryProgress:
    """Training-only, bounded estimates. Plateau is an acquisition hint."""
    def __init__(self):
        self.estimates = deque(maxlen=3)
        self.last_training_count = 0
        self.attempts = 0

    def due(self, training_count):
        return training_count >= 8 and training_count - self.last_training_count >= 3 and self.attempts < 12

    def started(self, training_count):
        self.last_training_count = training_count
        self.attempts += 1

    def record(self, result):
        self.estimates.append(result)

    @property
    def plateau(self):
        if len(self.estimates) != 3:
            return False
        baseline = self.estimates[0]
        camera = np.asarray(baseline["K"])
        distortion = np.asarray(baseline["D"])
        width, height = baseline["image_size"]
        for estimate in tuple(self.estimates)[1:]:
            other = np.asarray(estimate["K"])
            if max(abs(other[0,0]-camera[0,0])/camera[0,0], abs(other[1,1]-camera[1,1])/camera[1,1],
                   abs(other[0,2]-camera[0,2])/width, abs(other[1,2]-camera[1,2])/height) > .005:
                return False
            if np.max(np.abs(np.asarray(estimate["D"])-distortion) / np.maximum(.1, np.abs(distortion))) > .02:
                return False
        return True
