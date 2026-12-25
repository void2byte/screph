"""Portable explicit source identity; acquisition indices are never identities."""
from dataclasses import asdict, dataclass
import re
from uuid import UUID

from vision.calibration import CalibrationError
from vision.calibration.contracts import checked_text, image_size_checked


@dataclass(frozen=True)
class ProfileRef:
    id: str
    revision: int
    digest: str

    def __post_init__(self):
        try:
            if str(UUID(self.id)) != self.id:
                raise ValueError()
        except (TypeError, ValueError, AttributeError) as exc:
            raise CalibrationError("Invalid exact profile identity") from exc
        if type(self.revision) is not int or not 1 <= self.revision <= 2**31 - 1:
            raise CalibrationError("Invalid exact profile revision")
        if not isinstance(self.digest, str) or not re.fullmatch("[0-9a-f]{64}", self.digest):
            raise CalibrationError("Invalid exact profile digest")

    @classmethod
    def of(cls, profile):
        return cls(profile.id, profile.revision, profile.digest)


@dataclass(frozen=True)
class AcquisitionGeometry:
    image_size: tuple[int, int]
    sensor_mode: str
    orientation: int = 0
    crop: tuple[int, int, int, int] | None = None
    binning: tuple[int, int] = (1, 1)
    processing_chain: tuple[str, ...] = ()

    def __post_init__(self):
        object.__setattr__(self, "image_size", image_size_checked(self.image_size))
        checked_text(self.sensor_mode, "sensor mode")
        if type(self.orientation) is not int or self.orientation not in (0, 90, 180, 270):
            raise CalibrationError("Invalid acquisition orientation")
        if self.crop is not None:
            if not isinstance(self.crop, (tuple, list)) or len(self.crop) != 4 or any(type(v) is not int for v in self.crop):
                raise CalibrationError("Invalid acquisition crop")
            x, y, w, h = self.crop
            if x < 0 or y < 0 or w <= 0 or h <= 0 or max(x + w, y + h) > 65536:
                raise CalibrationError("Invalid acquisition crop bounds")
            object.__setattr__(self, "crop", tuple(self.crop))
        if not isinstance(self.binning, (tuple, list)) or len(self.binning) != 2 or any(type(v) is not int or not 1 <= v <= 64 for v in self.binning):
            raise CalibrationError("Invalid acquisition binning")
        object.__setattr__(self, "binning", tuple(self.binning))
        if not isinstance(self.processing_chain, (tuple, list)) or len(self.processing_chain) > 32:
            raise CalibrationError("Invalid processing chain")
        for item in self.processing_chain:
            checked_text(item, "processing stage")
        object.__setattr__(self, "processing_chain", tuple(self.processing_chain))


@dataclass(frozen=True)
class SourceBinding:
    source_id: str
    source_revision: str
    camera_identity: str
    identity_basis: str
    lens_state: str
    geometry: AcquisitionGeometry
    profile_ref: ProfileRef

    def __post_init__(self):
        for field in ("source_id", "source_revision", "camera_identity", "lens_state"):
            checked_text(getattr(self, field), field)
        if self.identity_basis not in ("hardware", "operator_confirmed", "asset_content"):
            raise CalibrationError("Source identity needs an explicit matching basis")
        if not isinstance(self.geometry, AcquisitionGeometry) or not isinstance(self.profile_ref, ProfileRef):
            raise CalibrationError("Invalid source binding contracts")

    def to_dict(self):
        from camera_calibration.domain.profile import canonical_bytes
        import json
        return json.loads(canonical_bytes(asdict(self)))

    @classmethod
    def from_dict(cls, value):
        from camera_calibration.persistence.codec import _exact_fields, _keys
        _exact_fields(value, _keys(cls), "source binding")
        geometry = AcquisitionGeometry(**_exact_fields(value["geometry"], _keys(AcquisitionGeometry), "acquisition geometry"))
        ref = ProfileRef(**_exact_fields(value["profile_ref"], _keys(ProfileRef), "exact profile reference"))
        return cls(**{**value, "geometry": geometry, "profile_ref": ref})
