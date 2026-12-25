"""One portable catalog of immutable versions and explicit exact source bindings."""
from __future__ import annotations

import hashlib

from camera_calibration.domain.binding import AcquisitionGeometry, ProfileRef, SourceBinding
from camera_calibration.domain.profile import CalibrationProfile, canonical_bytes
from camera_calibration.persistence.codec import profile_from_dict, profile_to_dict, _exact_fields
from vision.calibration import CalibrationError

LIBRARY_SCHEMA = "screph.camera-calibration-library.v1"
MAX_LIBRARY_BYTES = 16_000_000
MAX_PROFILES = 256
MAX_BINDINGS = 1024


class CalibrationLibrary:
    def __init__(self):
        self._profiles: dict[tuple[str, int], CalibrationProfile] = {}
        self._bindings: dict[str, SourceBinding] = {}
        self._advanced: dict[tuple[str, int], dict] = {}
        self.revision = 0

    @property
    def profiles(self):
        return tuple(self._profiles.values())

    @property
    def bindings(self):
        return tuple(self._bindings.values())

    @property
    def advanced_artifacts(self):
        from copy import deepcopy
        return tuple(deepcopy(value) for value in self._advanced.values())

    def add_advanced(self, artifact):
        from camera_calibration.application.advanced import advanced_from_dict
        from copy import deepcopy
        checked = advanced_from_dict(artifact)
        # Codec validates all spatial/task semantics; retain the exact envelope.
        del checked
        self._check_optical_refs(artifact["result"])
        key = (artifact["id"], artifact["revision"])
        existing = self._advanced.get(key)
        if existing is not None and existing != artifact:
            raise CalibrationError("Immutable advanced artifact revision differs")
        if existing is None:
            if len(self._advanced) >= 256:
                raise CalibrationError("Advanced calibration artifact limit reached")
            self._advanced[key] = deepcopy(artifact)
            self.revision += 1

    def resolve_advanced(self, ref):
        """Return a verified copy of one exact historical spatial artifact."""
        from camera_calibration.application.advanced import advanced_from_dict
        from copy import deepcopy
        if not isinstance(ref, dict):
            raise CalibrationError("An exact advanced artifact reference is required")
        checked = ProfileRef(**_exact_fields(ref, ("id", "revision", "digest"), "advanced artifact reference"))
        artifact = self._advanced.get((checked.id, checked.revision))
        if artifact is None:
            raise CalibrationError("Exact advanced calibration artifact is missing")
        if artifact["digest"] != checked.digest:
            raise CalibrationError("Exact advanced calibration artifact digest mismatch")
        normalized = advanced_from_dict(deepcopy(artifact))
        self._check_optical_refs(normalized["result"])
        return normalized

    def _check_optical_refs(self, item):
        if isinstance(item, dict):
            if set(item) == {"id", "revision", "digest"}:
                self.resolve(item)
            else:
                for nested in item.values():
                    self._check_optical_refs(nested)
        elif isinstance(item, list):
            for nested in item:
                self._check_optical_refs(nested)

    def add(self, profile: CalibrationProfile) -> ProfileRef:
        if not isinstance(profile, CalibrationProfile):
            raise CalibrationError("Expected immutable calibration profile")
        key = (profile.id, profile.revision)
        existing = self._profiles.get(key)
        if existing is not None:
            if existing != profile:
                raise CalibrationError("Immutable profile revision already has different content")
            return ProfileRef.of(existing)
        if len(self._profiles) >= MAX_PROFILES:
            raise CalibrationError("Calibration profile library limit reached")
        self._profiles[key] = profile
        self.revision += 1
        return ProfileRef.of(profile)

    def resolve(self, ref: ProfileRef | dict) -> CalibrationProfile:
        if isinstance(ref, dict):
            ref = ProfileRef(**_exact_fields(ref, ("id", "revision", "digest"), "exact profile reference"))
        if not isinstance(ref, ProfileRef):
            raise CalibrationError("An exact profile reference is required")
        profile = self._profiles.get((ref.id, ref.revision))
        if profile is None:
            raise CalibrationError("Exact calibration profile is missing")
        if profile.digest != ref.digest:
            raise CalibrationError("Exact calibration profile digest mismatch")
        return profile

    def binding_for_source(self, source_id: str) -> SourceBinding | None:
        return self._bindings.get(source_id)

    def bind(self, binding: SourceBinding):
        if not isinstance(binding, SourceBinding):
            raise CalibrationError("Expected explicit source binding")
        profile = self.resolve(binding.profile_ref)
        if profile.image_size != binding.geometry.image_size:
            raise CalibrationError("Profile and acquisition image sizes differ")
        if binding.geometry.processing_chain:
            raise CalibrationError("Optical source binding requires an uncorrected raw raster")
        if binding.source_id not in self._bindings and len(self._bindings) >= MAX_BINDINGS:
            raise CalibrationError("Calibration binding limit reached")
        if self._bindings.get(binding.source_id) != binding:
            self._bindings[binding.source_id] = binding
            self.revision += 1

    def unbind(self, source_id: str):
        if source_id in self._bindings:
            del self._bindings[source_id]
            self.revision += 1

    def resolve_for_source(self, ref: ProfileRef | dict, *, source_id: str,
                           source_revision: str, camera_identity: str,
                           lens_state: str, geometry: AcquisitionGeometry):
        """Matching image dimensions alone grant no applicability."""
        profile = self.resolve(ref)
        binding = self.binding_for_source(source_id)
        if binding is None:
            raise CalibrationError("Source has no explicit calibration binding")
        if binding.profile_ref != ProfileRef.of(profile):
            raise CalibrationError("Source is bound to a different exact profile version")
        if (source_revision, camera_identity, lens_state, geometry) != (
                binding.source_revision, binding.camera_identity, binding.lens_state, binding.geometry):
            raise CalibrationError("Calibration binding is stale or source/optical geometry differs")
        return profile

    def to_dict(self):
        payload = {"schema": LIBRARY_SCHEMA, "revision": self.revision,
                   "profiles": [profile_to_dict(value) for value in self.profiles],
                   "bindings": [value.to_dict() for value in self.bindings],
                   "advanced_artifacts": list(self.advanced_artifacts)}
        encoded = canonical_bytes(payload)
        if len(encoded) > MAX_LIBRARY_BYTES:
            raise CalibrationError("Calibration library exceeds size limit")
        return {**payload, "digest": hashlib.sha256(encoded).hexdigest()}

    @classmethod
    def from_dict(cls, value):
        _exact_fields(value, ("schema", "revision", "profiles", "bindings", "advanced_artifacts", "digest"), "calibration library")
        if value["schema"] != LIBRARY_SCHEMA or type(value["revision"]) is not int or value["revision"] < 0:
            raise CalibrationError("Invalid calibration library schema/revision")
        encoded = canonical_bytes({key: item for key, item in value.items() if key != "digest"})
        if len(encoded) > MAX_LIBRARY_BYTES or hashlib.sha256(encoded).hexdigest() != value["digest"]:
            raise CalibrationError("Calibration library integrity mismatch")
        if not isinstance(value["profiles"], list) or len(value["profiles"]) > MAX_PROFILES or not isinstance(value["bindings"], list) or len(value["bindings"]) > MAX_BINDINGS:
            raise CalibrationError("Calibration library entry limit exceeded")
        library = cls()
        if not isinstance(value["advanced_artifacts"], list) or len(value["advanced_artifacts"]) > 256:
            raise CalibrationError("Advanced artifact limit exceeded")
        for payload in value["profiles"]:
            profile = profile_from_dict(payload)
            if (profile.id, profile.revision) in library._profiles:
                raise CalibrationError("Duplicate immutable profile revision")
            library.add(profile)
        for payload in value["bindings"]:
            binding = SourceBinding.from_dict(payload)
            if binding.source_id in library._bindings:
                raise CalibrationError("Duplicate source calibration binding")
            library.bind(binding)
        # Advanced results containing optical parents are pinned to portable
        # exact profiles; missing parents cannot become a successful catalog.
        for artifact in value["advanced_artifacts"]:
            if not isinstance(artifact, dict) or (artifact.get("id"), artifact.get("revision")) in library._advanced:
                raise CalibrationError("Duplicate or invalid advanced artifact")
            library.add_advanced(artifact)
        library.revision = value["revision"]
        return library
