"""One calibration draft shared by simple and detailed presentations."""
from __future__ import annotations

from dataclasses import dataclass, field
import math
from copy import deepcopy

from vision.calibration import Observation, ObservationQuality, TargetSpec
from vision.calibration.contracts import checked_text
from .autocapture import diverse_views, projective_axes, validate_provenance, sequence_provenance


MAX_SAMPLES = 200
ROLES = ("training", "validation", "excluded")


@dataclass
class Sample:
    uid: str
    name: str
    path: str
    preview_path: str
    observation: Observation | None
    reason: str = ""
    role: str = "excluded"
    development: bool = False
    provenance: dict = field(default_factory=dict)


def observation_from_dict(value: dict) -> Observation:
    data = dict(value)
    data["quality"] = ObservationQuality(**data.get("quality", {}))
    return Observation(**data)


@dataclass
class CalibrationSession:
    target: TargetSpec = field(default_factory=TargetSpec)
    model: str = "pinhole_brown5"
    samples: list[Sample] = field(default_factory=list)
    revision: int = 0
    source_key: str = ""
    profile_path: str = ""

    @property
    def observations(self) -> tuple[Observation, ...]:
        return tuple(s.observation for s in self.samples if s.role != "excluded" and s.observation)

    @property
    def validation_ids(self) -> tuple[str, ...]:
        return tuple(s.uid for s in self.samples if s.role == "validation" and s.observation)

    @property
    def training_count(self) -> int:
        return sum(s.role == "training" and s.observation is not None for s in self.samples)

    @property
    def ready(self) -> bool:
        return self.training_count >= 8 and len(self.validation_ids) >= 3

    def diversity_summary(self) -> dict:
        return diverse_views(s.observation for s in self.samples if s.role == "training" and s.observation)

    def invalidate(self) -> None:
        self.revision += 1
        self.profile_path = ""

    def add(self, items: list[dict], *, automatic: bool = True, min_blur: float = 25.0) -> None:
        if len(self.samples) + len(items) > MAX_SAMPLES:
            raise ValueError("sample_limit")
        prepared = []
        identities = {sample.uid for sample in self.samples}
        accepted = list(self.observations)
        for item in items:
            observation = observation_from_dict(item["observation"]) if item.get("observation") else None
            uid = checked_text(item["uid"], "sample identity")
            if uid in identities or (observation is not None and observation.uid != uid):
                raise ValueError("invalid_sample_identity")
            identities.add(uid)
            provenance = deepcopy(item.get("provenance", {}))
            if item.get("sequence_provenance"):
                provenance = sequence_provenance(item["sequence_provenance"])
            validate_provenance(provenance, observation)
            sample = Sample(item["uid"], item["name"], item["path"], item.get("preview_path", ""),
                            observation, item.get("reason", ""), provenance=provenance)
            if observation:
                if any(o.image_digest == observation.image_digest for o in accepted):
                    sample.reason = "duplicate_image"
                elif any((o.object_points, o.image_points) == (observation.object_points, observation.image_points) for o in accepted):
                    sample.reason = "duplicate_correspondences"
                elif accepted and observation.image_size != accepted[0].image_size:
                    sample.reason = "image_size_mismatch"
                elif automatic and observation.quality.blur < min_blur:
                    sample.reason = "low_sharpness"
                elif automatic and any(_similar(observation, o) for o in accepted):
                    sample.reason = "similar_view"
                else:
                    # Early, visible split; never reshuffle already assigned views.
                    sample.role = "validation" if len(accepted) % 4 == 2 else "training"
                    accepted.append(observation)
            prepared.append(sample)
        self.samples.extend(prepared)
        self.invalidate()

    def set_role(self, index: int, role: str) -> None:
        if role not in ROLES:
            raise ValueError("invalid_sample_role")
        sample = self.samples[index]
        if role == "validation" and sample.development:
            raise ValueError("model_selection_development")
        if role != "excluded":
            if sample.observation is None:
                raise ValueError("target_not_detected")
            for other in self.samples:
                if other is sample or other.role == "excluded" or other.observation is None:
                    continue
                if other.observation.image_digest == sample.observation.image_digest:
                    raise ValueError("duplicate_image")
                if (other.observation.object_points, other.observation.image_points) == (sample.observation.object_points, sample.observation.image_points):
                    raise ValueError("duplicate_correspondences")
                if other.observation.image_size != sample.observation.image_size:
                    raise ValueError("image_size_mismatch")
        if sample.role != role:
            sample.role = role
            self.invalidate()

    def clear(self) -> None:
        self.samples.clear()
        self.source_key = ""
        self.invalidate()


def _similar(left: Observation, right: Observation) -> bool:
    """Conservative suggestion only; manual role assignment can override it."""
    a, b = left.quality, right.quality
    distance = math.hypot(a.center_x - b.center_x, a.center_y - b.center_y)
    scale = abs(math.log(max(a.coverage, 1e-6) / max(b.coverage, 1e-6)))
    axes = max(abs(x-y) for x, y in zip(projective_axes(left), projective_axes(right)))
    return distance < .035 and scale < .10 and abs(a.tilt - b.tilt) < .04 and axes < .04
