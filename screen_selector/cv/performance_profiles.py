"""Qt-free identities for reproducible CV performance qualification inputs."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone
import hashlib
import json
import math
import os
import platform
import re
from typing import Any, Mapping


CV_PERFORMANCE_PROFILE_SCHEMA = "1.0.0"
CV_PERFORMANCE_HOST_ROLE = "cv_performance_host_profile"
CV_PERFORMANCE_WORKLOAD_ROLE = "cv_performance_workload_profile"
CV_PERFORMANCE_ENVIRONMENT_ROLE = "cv_performance_environment_record"
CV_PERFORMANCE_UNQUALIFIED = "unqualified"

_WORKLOAD_FAMILIES = {
    "authoring_ui",
    "still_image",
    "live_capture",
    "sequence_query",
    "temporal_video",
    "soak",
}
_PROCEDURE_STATES = {"cold", "warm"}
_FORBIDDEN_PARAMETER_KEYS = {
    "access_token",
    "api_key",
    "apikey",
    "auth_token",
    "computer_name",
    "cwd",
    "dir",
    "directory",
    "environment",
    "home",
    "home_dir",
    "host",
    "host_name",
    "hostname",
    "path",
    "passwd",
    "password",
    "private_key",
    "secret",
    "user",
    "username",
}
_FORBIDDEN_KEY_PARTS = {"passwd", "password", "private", "secret", "token"}
_FORBIDDEN_KEY_SUFFIXES = ("_dir", "_directory", "_home", "_host", "_path", "_user", "_username")
_SHA256_RE = re.compile(r"sha256:[0-9a-f]{64}\Z")

JSONScalar = str | int | float | bool | None
ParameterItems = tuple[tuple[str, JSONScalar], ...]


def _required_text(value: object, field_name: str) -> str:
    text = str(value or "").strip()
    if not text:
        raise ValueError(f"{field_name} is required")
    return text


def _positive_int(value: object, field_name: str) -> int:
    normalized = _strict_int(value, field_name)
    if normalized <= 0:
        raise ValueError(f"{field_name} must be positive")
    return normalized


def _non_negative_int(value: object, field_name: str) -> int:
    normalized = _strict_int(value, field_name)
    if normalized < 0:
        raise ValueError(f"{field_name} must be non-negative")
    return normalized


def _strict_int(value: object, field_name: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise TypeError(f"{field_name} must be an integer")
    return value


def _positive_float(value: object, field_name: str) -> float:
    normalized = float(value)
    if not math.isfinite(normalized) or normalized <= 0:
        raise ValueError(f"{field_name} must be finite and positive")
    return normalized


def _normalize_parameters(value: Mapping[str, JSONScalar], field_name: str) -> ParameterItems:
    normalized: list[tuple[str, JSONScalar]] = []
    for raw_key, raw_value in dict(value or {}).items():
        key = _required_text(raw_key, f"{field_name} key")
        lowered = key.lower().replace("-", "_")
        key_parts = {part for part in lowered.split("_") if part}
        if (
            lowered in _FORBIDDEN_PARAMETER_KEYS
            or key_parts & _FORBIDDEN_KEY_PARTS
            or lowered.endswith(_FORBIDDEN_KEY_SUFFIXES)
        ):
            raise ValueError(f"{field_name} contains forbidden sensitive key: {key}")
        if raw_value is not None and not isinstance(raw_value, (str, int, float, bool)):
            raise TypeError(f"{field_name}.{key} must be a JSON scalar")
        if isinstance(raw_value, float) and not math.isfinite(raw_value):
            raise ValueError(f"{field_name}.{key} must be finite")
        if isinstance(raw_value, str) and _looks_like_sensitive_path(raw_value):
            raise ValueError(f"{field_name}.{key} must use an artifact/profile ID, not a local path")
        normalized.append((key, raw_value))
    normalized.sort(key=lambda item: item[0])
    return tuple(normalized)


def _looks_like_sensitive_path(value: str) -> bool:
    text = str(value or "").strip()
    lowered = text.lower()
    return bool(
        lowered.startswith("file:")
        or text.startswith(("/", "\\", "~/", "~\\"))
        or re.match(r"^[a-zA-Z]:[\\/]", text)
    )


def _required_portable_text(value: object, field_name: str) -> str:
    text = _required_text(value, field_name)
    if _looks_like_sensitive_path(text):
        raise ValueError(f"{field_name} must be portable and must not contain a local path")
    return text


def _required_digest(value: object, field_name: str) -> str:
    text = _required_text(value, field_name)
    if not _SHA256_RE.fullmatch(text):
        raise ValueError(f"{field_name} must use canonical sha256:<64 lowercase hex>")
    return text


def _required_utc_timestamp(value: object, field_name: str) -> str:
    text = _required_text(value, field_name)
    try:
        parsed = datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError as exc:
        raise ValueError(f"{field_name} must be an ISO-8601 UTC timestamp") from exc
    if parsed.tzinfo is None or parsed.utcoffset() != timezone.utc.utcoffset(parsed):
        raise ValueError(f"{field_name} must include the UTC offset")
    return parsed.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")


def _parameter_dict(items: ParameterItems) -> dict[str, JSONScalar]:
    return {key: value for key, value in items}


def _strict_payload(payload: Mapping[str, Any], *, role: str, fields: tuple[str, ...]) -> dict[str, Any]:
    data = dict(payload or {})
    expected = set(fields) | {"json_role", "schema_version"}
    unknown = set(data) - expected
    missing = expected - set(data)
    if unknown:
        raise ValueError(f"unexpected performance profile fields: {sorted(unknown)}")
    if missing:
        raise ValueError(f"missing performance profile fields: {sorted(missing)}")
    if data["json_role"] != role:
        raise ValueError(f"unexpected performance profile role: {data['json_role']!r}")
    if data["schema_version"] != CV_PERFORMANCE_PROFILE_SCHEMA:
        raise ValueError(f"unsupported performance profile schema: {data['schema_version']!r}")
    return data


@dataclass(frozen=True, slots=True)
class CVPerformanceHostProfile:
    profile_id: str
    os_family: str
    os_version: str
    os_build: str
    machine_architecture: str
    python_implementation: str
    python_version: str
    cpu_id: str
    logical_cpu_count: int
    ram_bytes: int
    gpu_id: str
    gpu_driver_version: str
    gpu_vram_bytes: int
    storage_class: str
    build_profile: str
    code_identity: str
    qt_version: str
    display_backend: str
    display_width_px: int
    display_height_px: int
    display_scale_factor: float
    font_point_size: float
    background_load_profile: str
    schema_version: str = field(default=CV_PERFORMANCE_PROFILE_SCHEMA, init=False)

    def __post_init__(self) -> None:
        for name in (
            "profile_id", "os_family", "os_version", "os_build", "machine_architecture",
            "python_implementation", "python_version", "cpu_id", "gpu_id",
            "gpu_driver_version", "storage_class", "build_profile", "code_identity",
            "qt_version", "display_backend", "background_load_profile",
        ):
            object.__setattr__(
                self,
                name,
                _required_portable_text(getattr(self, name), name),
            )
        object.__setattr__(self, "logical_cpu_count", _positive_int(self.logical_cpu_count, "logical_cpu_count"))
        object.__setattr__(self, "ram_bytes", _positive_int(self.ram_bytes, "ram_bytes"))
        object.__setattr__(self, "gpu_vram_bytes", _non_negative_int(self.gpu_vram_bytes, "gpu_vram_bytes"))
        object.__setattr__(self, "display_width_px", _positive_int(self.display_width_px, "display_width_px"))
        object.__setattr__(self, "display_height_px", _positive_int(self.display_height_px, "display_height_px"))
        object.__setattr__(
            self,
            "display_scale_factor",
            _positive_float(self.display_scale_factor, "display_scale_factor"),
        )
        object.__setattr__(self, "font_point_size", _positive_float(self.font_point_size, "font_point_size"))
        if self.gpu_id == "none" and self.gpu_driver_version != "none":
            raise ValueError("gpu_driver_version must be 'none' when gpu_id is 'none'")
        if self.gpu_id != "none" and self.gpu_driver_version == "none":
            raise ValueError("gpu_driver_version is required when gpu_id is present")

    def to_dict(self) -> dict[str, Any]:
        return {
            "json_role": CV_PERFORMANCE_HOST_ROLE,
            "schema_version": self.schema_version,
            **{name: getattr(self, name) for name in _HOST_FIELDS},
        }

    @classmethod
    def from_dict(cls, payload: Mapping[str, Any]) -> "CVPerformanceHostProfile":
        data = _strict_payload(payload, role=CV_PERFORMANCE_HOST_ROLE, fields=_HOST_FIELDS)
        return cls(**{name: data[name] for name in _HOST_FIELDS})


_HOST_FIELDS = (
    "profile_id", "os_family", "os_version", "os_build", "machine_architecture",
    "python_implementation", "python_version", "cpu_id", "logical_cpu_count",
    "ram_bytes", "gpu_id", "gpu_driver_version", "gpu_vram_bytes", "storage_class",
    "build_profile", "code_identity", "qt_version", "display_backend",
    "display_width_px", "display_height_px", "display_scale_factor",
    "font_point_size", "background_load_profile",
)


@dataclass(frozen=True, slots=True)
class CVPerformanceWorkloadProfile:
    workload_id: str
    revision: str
    family: str
    capability_id: str
    fixture_id: str
    fixture_digest: str
    procedure_state: str
    warmup_iterations: int
    sample_count: int
    concurrency: int
    settings_digest: str
    seed: int
    workload_parameters: ParameterItems | Mapping[str, JSONScalar]
    runtime_parameters: ParameterItems | Mapping[str, JSONScalar]
    schema_version: str = field(default=CV_PERFORMANCE_PROFILE_SCHEMA, init=False)

    def __post_init__(self) -> None:
        for name in (
            "workload_id", "revision", "capability_id", "fixture_id",
        ):
            object.__setattr__(self, name, _required_text(getattr(self, name), name))
        object.__setattr__(self, "fixture_digest", _required_digest(self.fixture_digest, "fixture_digest"))
        object.__setattr__(self, "settings_digest", _required_digest(self.settings_digest, "settings_digest"))
        family = _required_text(self.family, "family")
        if family not in _WORKLOAD_FAMILIES:
            raise ValueError(f"unsupported performance workload family: {family!r}")
        object.__setattr__(self, "family", family)
        state = _required_text(self.procedure_state, "procedure_state")
        if state not in _PROCEDURE_STATES:
            raise ValueError(f"unsupported performance procedure state: {state!r}")
        object.__setattr__(self, "procedure_state", state)
        object.__setattr__(self, "warmup_iterations", _non_negative_int(self.warmup_iterations, "warmup_iterations"))
        object.__setattr__(self, "sample_count", _positive_int(self.sample_count, "sample_count"))
        object.__setattr__(self, "concurrency", _positive_int(self.concurrency, "concurrency"))
        object.__setattr__(self, "seed", _strict_int(self.seed, "seed"))
        object.__setattr__(
            self, "workload_parameters",
            _normalize_parameters(dict(self.workload_parameters), "workload_parameters"),
        )
        object.__setattr__(
            self, "runtime_parameters",
            _normalize_parameters(dict(self.runtime_parameters), "runtime_parameters"),
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "json_role": CV_PERFORMANCE_WORKLOAD_ROLE,
            "schema_version": self.schema_version,
            "workload_id": self.workload_id,
            "revision": self.revision,
            "family": self.family,
            "capability_id": self.capability_id,
            "fixture_id": self.fixture_id,
            "fixture_digest": self.fixture_digest,
            "procedure_state": self.procedure_state,
            "warmup_iterations": self.warmup_iterations,
            "sample_count": self.sample_count,
            "concurrency": self.concurrency,
            "settings_digest": self.settings_digest,
            "seed": self.seed,
            "workload_parameters": _parameter_dict(self.workload_parameters),
            "runtime_parameters": _parameter_dict(self.runtime_parameters),
        }

    @classmethod
    def from_dict(cls, payload: Mapping[str, Any]) -> "CVPerformanceWorkloadProfile":
        data = _strict_payload(payload, role=CV_PERFORMANCE_WORKLOAD_ROLE, fields=_WORKLOAD_FIELDS)
        return cls(**{name: data[name] for name in _WORKLOAD_FIELDS})


_WORKLOAD_FIELDS = (
    "workload_id", "revision", "family", "capability_id", "fixture_id",
    "fixture_digest", "procedure_state", "warmup_iterations", "sample_count",
    "concurrency", "settings_digest", "seed", "workload_parameters",
    "runtime_parameters",
)


@dataclass(frozen=True, slots=True)
class CVPerformanceEnvironmentRecord:
    record_id: str
    captured_at_utc: str
    host_profile: CVPerformanceHostProfile | Mapping[str, Any]
    workload_profile: CVPerformanceWorkloadProfile | Mapping[str, Any]
    build_profile_manifest_digest: str
    status: str = field(default=CV_PERFORMANCE_UNQUALIFIED, init=False)
    schema_version: str = field(default=CV_PERFORMANCE_PROFILE_SCHEMA, init=False)

    def __post_init__(self) -> None:
        object.__setattr__(
            self,
            "record_id",
            _required_portable_text(self.record_id, "record_id"),
        )
        object.__setattr__(
            self,
            "captured_at_utc",
            _required_utc_timestamp(self.captured_at_utc, "captured_at_utc"),
        )
        host = self.host_profile
        if isinstance(host, Mapping):
            host = CVPerformanceHostProfile.from_dict(host)
        if not isinstance(host, CVPerformanceHostProfile):
            raise TypeError("host_profile must be a strict CVPerformanceHostProfile")
        object.__setattr__(self, "host_profile", host)
        workload = self.workload_profile
        if isinstance(workload, Mapping):
            workload = CVPerformanceWorkloadProfile.from_dict(workload)
        if not isinstance(workload, CVPerformanceWorkloadProfile):
            raise TypeError("workload_profile must be a strict CVPerformanceWorkloadProfile")
        object.__setattr__(self, "workload_profile", workload)
        object.__setattr__(
            self,
            "build_profile_manifest_digest",
            _required_digest(
                self.build_profile_manifest_digest,
                "build_profile_manifest_digest",
            ),
        )

    def to_dict(self) -> dict[str, Any]:
        host_payload = self.host_profile.to_dict()
        workload_payload = self.workload_profile.to_dict()
        return {
            "json_role": CV_PERFORMANCE_ENVIRONMENT_ROLE,
            "schema_version": self.schema_version,
            "record_id": self.record_id,
            "captured_at_utc": self.captured_at_utc,
            "status": self.status,
            "host_profile": host_payload,
            "host_profile_digest": performance_profile_digest(host_payload),
            "workload_profile": workload_payload,
            "workload_profile_digest": performance_profile_digest(workload_payload),
            "build_profile_manifest_digest": self.build_profile_manifest_digest,
        }

    @classmethod
    def from_dict(
        cls,
        payload: Mapping[str, Any],
        *,
        expected_build_profile_manifest_bytes: bytes,
    ) -> "CVPerformanceEnvironmentRecord":
        data = _strict_payload(
            payload,
            role=CV_PERFORMANCE_ENVIRONMENT_ROLE,
            fields=_ENVIRONMENT_FIELDS,
        )
        if data["status"] != CV_PERFORMANCE_UNQUALIFIED:
            raise ValueError("performance environment records must remain unqualified")
        host = CVPerformanceHostProfile.from_dict(data["host_profile"])
        workload = CVPerformanceWorkloadProfile.from_dict(data["workload_profile"])
        if data["host_profile_digest"] != performance_profile_digest(host):
            raise ValueError("performance environment host profile digest mismatch")
        if data["workload_profile_digest"] != performance_profile_digest(workload):
            raise ValueError("performance environment workload profile digest mismatch")
        expected_digest = _build_profile_manifest_digest(
            expected_build_profile_manifest_bytes,
            host.build_profile,
        )
        if data["build_profile_manifest_digest"] != expected_digest:
            raise ValueError("performance environment build profile manifest digest mismatch")
        return cls(
            record_id=data["record_id"],
            captured_at_utc=data["captured_at_utc"],
            host_profile=host,
            workload_profile=workload,
            build_profile_manifest_digest=data["build_profile_manifest_digest"],
        )


_ENVIRONMENT_FIELDS = (
    "record_id", "captured_at_utc", "status", "host_profile",
    "host_profile_digest", "workload_profile", "workload_profile_digest",
    "build_profile_manifest_digest",
)


def _build_profile_manifest_digest(manifest_bytes: bytes, build_profile: str) -> str:
    if not isinstance(manifest_bytes, bytes) or not manifest_bytes:
        raise TypeError("build profile manifest must be non-empty bytes")
    try:
        manifest = json.loads(manifest_bytes.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise ValueError("build profile manifest must be valid UTF-8 JSON") from exc
    if not isinstance(manifest, dict) or not isinstance(manifest.get("profiles"), dict):
        raise ValueError("build profile manifest must contain a profiles object")
    if build_profile not in manifest["profiles"]:
        raise ValueError("host build_profile is absent from the build profile manifest")
    return "sha256:" + hashlib.sha256(manifest_bytes).hexdigest()


def capture_stdlib_host_profile(
    *,
    profile_id: str,
    cpu_id: str,
    ram_bytes: int,
    gpu_id: str,
    gpu_driver_version: str,
    gpu_vram_bytes: int,
    storage_class: str,
    build_profile: str,
    code_identity: str,
    qt_version: str,
    display_backend: str,
    display_width_px: int,
    display_height_px: int,
    display_scale_factor: float,
    font_point_size: float,
    background_load_profile: str,
) -> CVPerformanceHostProfile:
    """Capture non-sensitive stdlib facts; hardware/UI facts stay explicit."""

    return CVPerformanceHostProfile(
        profile_id=profile_id,
        os_family=platform.system(),
        os_version=platform.release(),
        os_build=platform.version(),
        machine_architecture=platform.machine(),
        python_implementation=platform.python_implementation(),
        python_version=platform.python_version(),
        cpu_id=cpu_id,
        logical_cpu_count=os.cpu_count() or 1,
        ram_bytes=ram_bytes,
        gpu_id=gpu_id,
        gpu_driver_version=gpu_driver_version,
        gpu_vram_bytes=gpu_vram_bytes,
        storage_class=storage_class,
        build_profile=build_profile,
        code_identity=code_identity,
        qt_version=qt_version,
        display_backend=display_backend,
        display_width_px=display_width_px,
        display_height_px=display_height_px,
        display_scale_factor=display_scale_factor,
        font_point_size=font_point_size,
        background_load_profile=background_load_profile,
    )


def build_performance_environment_record(
    *,
    record_id: str,
    captured_at_utc: str,
    host_profile: CVPerformanceHostProfile,
    workload_profile: CVPerformanceWorkloadProfile,
    build_profile_manifest_bytes: bytes,
) -> CVPerformanceEnvironmentRecord:
    """Bind profiles to exact build-profile bytes without owning persistence."""

    build_digest = _build_profile_manifest_digest(
        build_profile_manifest_bytes,
        host_profile.build_profile,
    )
    return CVPerformanceEnvironmentRecord(
        record_id=record_id,
        captured_at_utc=captured_at_utc,
        host_profile=host_profile,
        workload_profile=workload_profile,
        build_profile_manifest_digest=build_digest,
    )


def canonical_performance_profile_json(profile: object) -> str:
    if isinstance(profile, CVPerformanceHostProfile):
        payload = profile.to_dict()
    elif isinstance(profile, CVPerformanceWorkloadProfile):
        payload = profile.to_dict()
    elif isinstance(profile, Mapping):
        role = str(profile.get("json_role") or "")
        if role == CV_PERFORMANCE_HOST_ROLE:
            payload = CVPerformanceHostProfile.from_dict(profile).to_dict()
        elif role == CV_PERFORMANCE_WORKLOAD_ROLE:
            payload = CVPerformanceWorkloadProfile.from_dict(profile).to_dict()
        else:
            raise ValueError(f"unknown performance profile role: {role!r}")
    else:
        raise TypeError("performance profile must be a known profile or strict profile mapping")
    return json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)


def performance_profile_digest(profile: object) -> str:
    digest = hashlib.sha256(canonical_performance_profile_json(profile).encode("utf-8")).hexdigest()
    return f"sha256:{digest}"
