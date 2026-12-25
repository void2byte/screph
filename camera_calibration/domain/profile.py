"""Immutable standalone optical profile; canonical project binding is separate."""
from __future__ import annotations

from dataclasses import asdict, dataclass
import hashlib
import json
import re
from uuid import UUID, uuid4

from vision.calibration import CalibrationError, CalibrationResult, TargetSpec, check_undistortion_geometry
from vision.calibration.contracts import checked_text, validate_intrinsics

PROFILE_SCHEMA = "screph.camera-calibration-profile"
PROFILE_VERSION = 2


def canonical_bytes(payload: dict) -> bytes:
    try:
        return json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False).encode("utf-8")
    except (ValueError, TypeError, OverflowError, RecursionError) as exc:
        raise CalibrationError("Profile contains invalid JSON values") from exc


def profile_payload(profile) -> dict:
    """Closed schema payload; digest authenticates all these fields."""
    return {
        "schema": PROFILE_SCHEMA, "version": PROFILE_VERSION,
        "id": profile.id, "revision": profile.revision,
        "name": profile.name, "camera_label": profile.camera_label,
        "model": profile.model, "image_size": list(profile.image_size),
        "K": [list(row) for row in profile.K], "D": list(profile.D),
        "target": asdict(profile.target) if profile.target is not None else None,
        "report": json.loads(canonical_bytes(asdict(profile.report))) if profile.report is not None else None,
        "origin": profile.origin, "external_format": profile.external_format,
        "external_version": profile.external_version, "external_sha256": profile.external_sha256,
    }


def profile_digest(profile) -> str:
    return hashlib.sha256(canonical_bytes(profile_payload(profile))).hexdigest()


@dataclass(frozen=True)
class CalibrationProfile:
    id: str
    revision: int
    name: str
    camera_label: str
    model: str
    image_size: tuple[int, int]
    K: tuple[tuple[float, float, float], ...]
    D: tuple[float, ...]
    target: TargetSpec | None
    report: CalibrationResult | None
    digest: str
    origin: str = "solved"
    external_format: str = ""
    external_version: str = ""
    external_sha256: str = ""

    def __post_init__(self):
        try:
            if str(UUID(self.id)) != self.id:
                raise ValueError("noncanonical uuid")
        except (TypeError, ValueError, AttributeError) as exc:
            raise CalibrationError("Invalid profile identity") from exc
        if type(self.revision) is not int or not 1 <= self.revision <= 2**31 - 1:
            raise CalibrationError("Invalid profile revision")
        checked_text(self.name, "profile name")
        checked_text(self.camera_label, "camera label", empty=True)
        size, matrix, distortion = validate_intrinsics(self.model, self.image_size, self.K, self.D)
        object.__setattr__(self, "image_size", size)
        object.__setattr__(self, "K", matrix)
        object.__setattr__(self, "D", distortion)
        if self.origin == "solved":
            if not isinstance(self.target, TargetSpec) or not isinstance(self.report, CalibrationResult):
                raise CalibrationError("Invalid target or calibration report")
            if (self.report.model, self.report.image_size, self.report.K, self.report.D) != (self.model, size, matrix, distortion):
                raise CalibrationError("Profile geometry does not match its report")
            if any((self.external_format, self.external_version, self.external_sha256)):
                raise CalibrationError("Solved profile must not claim an external origin")
        elif self.origin == "external":
            if self.target is not None or self.report is not None:
                raise CalibrationError("External optical parameters have no Screph validation report")
            checked_text(self.external_format, "external format")
            checked_text(self.external_version, "external format version")
            if not isinstance(self.external_sha256, str) or not re.fullmatch("[0-9a-f]{64}", self.external_sha256):
                raise CalibrationError("External profile requires source content digest")
        else:
            raise CalibrationError("Unsupported profile origin")
        check_undistortion_geometry(self.model, size, matrix, distortion)
        if not isinstance(self.digest, str) or not re.fullmatch("[0-9a-f]{64}", self.digest) or self.digest != profile_digest(self):
            raise CalibrationError("Profile integrity digest mismatch")


def create_profile(result: CalibrationResult, target: TargetSpec, name: str, camera_label: str = "") -> CalibrationProfile:
    if not isinstance(result, CalibrationResult) or not isinstance(target, TargetSpec):
        raise CalibrationError("Expected solved calibration and target")
    # Build digest without constructing a temporarily invalid public profile.
    from types import SimpleNamespace
    values = dict(id=str(uuid4()), revision=1, name=name, camera_label=camera_label, model=result.model, image_size=result.image_size, K=result.K, D=result.D, target=target, report=result, origin="solved", external_format="", external_version="", external_sha256="")
    digest = profile_digest(SimpleNamespace(**values))
    return CalibrationProfile(**values, digest=digest)


def create_external_profile(*, name, model, image_size, K, D, format_name,
                            format_version, source_sha256, camera_label=""):
    """Imported numerics never fabricate solved or independent-validation evidence."""
    from types import SimpleNamespace
    values = dict(id=str(uuid4()), revision=1, name=name, camera_label=camera_label,
                  model=model, image_size=image_size, K=K, D=D, target=None, report=None,
                  origin="external", external_format=format_name,
                  external_version=format_version, external_sha256=source_sha256)
    # Normalize before hashing: canonical payload must match the immutable DTO.
    size, matrix, distortion = validate_intrinsics(model, image_size, K, D)
    values.update(image_size=size, K=matrix, D=distortion)
    return CalibrationProfile(**values, digest=profile_digest(SimpleNamespace(**values)))


def revise_profile(profile: CalibrationProfile, **changes) -> CalibrationProfile:
    """A revision has the same logical ID; the previous value remains immutable."""
    from dataclasses import replace
    from types import SimpleNamespace
    allowed = {"name", "camera_label"}
    if set(changes) - allowed:
        raise CalibrationError("Optical changes require a new solved/imported profile")
    values = {key: getattr(profile, key) for key in profile.__dataclass_fields__ if key != "digest"}
    values.update(changes, revision=profile.revision + 1)
    return replace(profile, **changes, revision=values["revision"], digest=profile_digest(SimpleNamespace(**values)))
