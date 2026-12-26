from pathlib import Path
import hashlib

import pytest

from screen_selector.cv import performance_profiles as profiles


_TEST_BUILD_MANIFEST_BYTES = b'{"profiles":{"full":{}}}'


def _host(**overrides):
    values = {
        "profile_id": "reference-cpu",
        "os_family": "Windows",
        "os_version": "11",
        "os_build": "10.0.26100",
        "machine_architecture": "AMD64",
        "python_implementation": "CPython",
        "python_version": "3.12.4",
        "cpu_id": "vendor:model:stepping",
        "logical_cpu_count": 16,
        "ram_bytes": 32 * 1024**3,
        "gpu_id": "none",
        "gpu_driver_version": "none",
        "gpu_vram_bytes": 0,
        "storage_class": "nvme",
        "build_profile": "full",
        "code_identity": "commit:abc123",
        "qt_version": "6.8.2",
        "display_backend": "windows",
        "display_width_px": 2560,
        "display_height_px": 1440,
        "display_scale_factor": 1.5,
        "font_point_size": 9.0,
        "background_load_profile": "idle",
    }
    values.update(overrides)
    return profiles.CVPerformanceHostProfile(**values)


def _workload(**overrides):
    values = {
        "workload_id": "method-graph-ui-medium",
        "revision": "1",
        "family": "authoring_ui",
        "capability_id": "cv.method_graph.authoring",
        "fixture_id": "ui-medium",
        "fixture_digest": "sha256:" + "a" * 64,
        "procedure_state": "warm",
        "warmup_iterations": 1,
        "sample_count": 100,
        "concurrency": 1,
        "settings_digest": "sha256:" + "b" * 64,
        "seed": 0,
        "workload_parameters": {"nodes": 64, "edges": 96, "comment_frames": 8},
        "runtime_parameters": {"layout_update": True},
    }
    values.update(overrides)
    return profiles.CVPerformanceWorkloadProfile(**values)


def _environment(**overrides):
    values = {
        "record_id": "dev-environment-1",
        "captured_at_utc": "2026-07-27T12:30:00Z",
        "host_profile": _host(),
        "workload_profile": _workload(),
        "build_profile_manifest_digest": (
            "sha256:" + hashlib.sha256(_TEST_BUILD_MANIFEST_BYTES).hexdigest()
        ),
    }
    values.update(overrides)
    return profiles.CVPerformanceEnvironmentRecord(**values)


def test_performance_host_profile_round_trip_and_digest_are_canonical():
    host = _host()
    payload = host.to_dict()

    assert profiles.CVPerformanceHostProfile.from_dict(payload) == host
    assert payload["json_role"] == profiles.CV_PERFORMANCE_HOST_ROLE
    assert payload["schema_version"] == profiles.CV_PERFORMANCE_PROFILE_SCHEMA
    assert len(profiles.performance_profile_digest(host)) == 71
    assert profiles.performance_profile_digest(host).startswith("sha256:")
    assert profiles.performance_profile_digest(host) == profiles.performance_profile_digest(payload)


def test_workload_profile_normalizes_parameter_order_without_timing_budget():
    forward = _workload()
    reverse = _workload(
        workload_parameters={"comment_frames": 8, "edges": 96, "nodes": 64},
        runtime_parameters={"layout_update": True},
    )

    assert forward == reverse
    assert profiles.CVPerformanceWorkloadProfile.from_dict(forward.to_dict()) == forward
    assert profiles.canonical_performance_profile_json(forward) == profiles.canonical_performance_profile_json(reverse)
    assert set(forward.to_dict()["workload_parameters"]) == {"nodes", "edges", "comment_frames"}
    assert "latency" not in forward.to_dict() and "budget" not in forward.to_dict()


def test_stdlib_host_capture_includes_only_the_declared_fields(monkeypatch):
    monkeypatch.setattr(profiles.platform, "system", lambda: "TestOS")
    monkeypatch.setattr(profiles.platform, "release", lambda: "1")
    monkeypatch.setattr(profiles.platform, "version", lambda: "build-1")
    monkeypatch.setattr(profiles.platform, "machine", lambda: "test-arch")
    monkeypatch.setattr(profiles.platform, "python_implementation", lambda: "CPython")
    monkeypatch.setattr(profiles.platform, "python_version", lambda: "3.12.0")
    monkeypatch.setattr(profiles.os, "cpu_count", lambda: 12)

    captured = profiles.capture_stdlib_host_profile(
        profile_id="reference", cpu_id="test-cpu", ram_bytes=16 * 1024**3,
        gpu_id="none", gpu_driver_version="none", gpu_vram_bytes=0,
        storage_class="ssd", build_profile="public",
        code_identity="commit:def456", qt_version="6.8.2", display_backend="offscreen",
        display_width_px=1920, display_height_px=1080, display_scale_factor=1.0,
        font_point_size=9.0, background_load_profile="idle",
    )

    payload = captured.to_dict()
    assert (payload["os_family"], payload["os_build"], payload["cpu_id"]) == ("TestOS", "build-1", "test-cpu")
    assert (payload["display_width_px"], payload["display_height_px"]) == (1920, 1080)
    assert not ({"hostname", "username", "home", "cwd", "environment"} & set(payload))
    assert "captured_at" not in payload


@pytest.mark.parametrize(
    ("overrides", "message"),
    [
        ({"family": "uav"}, "family"),
        ({"procedure_state": "sometimes-warm"}, "procedure state"),
        ({"sample_count": 0}, "sample_count"),
        ({"concurrency": 0}, "concurrency"),
    ],
)
def test_workload_profile_rejects_ambiguous_identity(overrides, message):
    with pytest.raises(ValueError, match=message):
        _workload(**overrides)


@pytest.mark.parametrize(
    "parameters",
    [
        {"api_key": "secret"},
        {"client_secret": "secret"},
        {"refresh_token": "secret"},
        {"host_name": "private-host"},
        {"path": "input.png"},
        {"fixture_path": "C:/private/input.png"},
        {"source": "C:/private/input.png"},
        {"source": "\\\\server\\share\\input.png"},
        {"source": "~/private/input.png"},
        {"source": "file:///private/input.png"},
    ],
)
def test_workload_profile_preserves_named_fields_and_paths(parameters):
    payload = _workload(workload_parameters=parameters).to_dict()
    assert payload["workload_parameters"] == parameters
    assert profiles.CVPerformanceWorkloadProfile.from_dict(payload).to_dict() == payload


@pytest.mark.parametrize("parameters", [{"nested": {"not": "scalar"}}, {"ratio": float("nan")}])
def test_workload_profile_rejects_noncanonical_parameters(parameters):
    with pytest.raises((TypeError, ValueError)):
        _workload(workload_parameters=parameters)


def test_profile_readers_fail_closed_on_role_version_and_unknown_fields():
    payload = _host().to_dict()
    for key, value in (
        ("json_role", "wrong_role"),
        ("schema_version", "2.0.0"),
        ("unexpected", True),
    ):
        changed = dict(payload)
        changed[key] = value
        with pytest.raises(ValueError):
            profiles.CVPerformanceHostProfile.from_dict(changed)


@pytest.mark.parametrize("value", [True, 1.5, "2"])
def test_profile_integer_fields_reject_bool_and_coercion(value):
    with pytest.raises(TypeError):
        _workload(sample_count=value)


@pytest.mark.parametrize("field_name", ["fixture_digest", "settings_digest"])
def test_workload_profile_requires_canonical_sha256(field_name):
    with pytest.raises(ValueError, match="sha256"):
        _workload(**{field_name: "ABC123"})


def test_profile_digest_revalidates_raw_mappings_and_rejects_duck_types():
    invalid = _host().to_dict()
    invalid["logical_cpu_count"] = True

    with pytest.raises(TypeError):
        profiles.performance_profile_digest(invalid)
    with pytest.raises(ValueError, match="role"):
        profiles.performance_profile_digest({"json_role": "unknown"})
    with pytest.raises(TypeError):
        profiles.performance_profile_digest(type("Duck", (), {"to_dict": lambda self: _host().to_dict()})())


def test_host_profile_requires_coherent_gpu_driver_identity():
    with pytest.raises(ValueError, match="gpu_driver_version"):
        _host(gpu_id="gpu-1", gpu_driver_version="none")
    with pytest.raises(ValueError, match="gpu_driver_version"):
        _host(gpu_id="none", gpu_driver_version="driver-1")


def test_host_profile_preserves_local_paths_in_persisted_text_fields():
    fields = {"gpu_id": "test-gpu", "gpu_driver_version": "1"}
    payload = _host(**fields).to_dict()
    text_fields = {
        key for key, value in payload.items()
        if key not in {"json_role", "schema_version"} and isinstance(value, str)
    }
    for field_name in text_fields:
        host = _host(**{**fields, field_name: "C:/Users/private/value"})
        assert host.to_dict()[field_name] == "C:/Users/private/value"


def test_environment_record_embeds_strict_profiles_and_verifies_all_digests():
    record = _environment()
    payload = record.to_dict()

    assert payload["status"] == profiles.CV_PERFORMANCE_UNQUALIFIED
    assert payload["host_profile_digest"] == profiles.performance_profile_digest(_host())
    assert payload["workload_profile_digest"] == profiles.performance_profile_digest(_workload())
    assert profiles.CVPerformanceEnvironmentRecord.from_dict(
        payload,
        expected_build_profile_manifest_bytes=_TEST_BUILD_MANIFEST_BYTES,
    ) == record


@pytest.mark.parametrize(
    "field_name",
    ["host_profile_digest", "workload_profile_digest"],
)
def test_environment_record_rejects_tampered_digests(field_name):
    payload = _environment().to_dict()
    payload[field_name] = "sha256:" + "0" * 64

    with pytest.raises(ValueError, match="digest"):
        profiles.CVPerformanceEnvironmentRecord.from_dict(
            payload,
            expected_build_profile_manifest_bytes=_TEST_BUILD_MANIFEST_BYTES,
        )


@pytest.mark.build_tooling
def test_environment_record_links_current_build_profile_manifest_without_paths():
    build_manifest = Path("scripts/build_profile_manifest.json").read_bytes()
    build_digest = "sha256:" + hashlib.sha256(build_manifest).hexdigest()
    record = profiles.build_performance_environment_record(
        record_id="local-environment-1",
        captured_at_utc="2026-07-27T12:30:00Z",
        host_profile=_host(),
        workload_profile=_workload(),
        build_profile_manifest_bytes=build_manifest,
    )
    payload = record.to_dict()

    assert payload["build_profile_manifest_digest"] == build_digest
    assert not ({"hostname", "username", "environment", "path"} & set(payload))
    assert "scripts/build_profile_manifest.json" not in str(payload)
    assert profiles.CVPerformanceEnvironmentRecord.from_dict(
        payload,
        expected_build_profile_manifest_bytes=build_manifest,
    ) == record

    tampered = dict(payload)
    tampered["build_profile_manifest_digest"] = "sha256:" + "0" * 64
    with pytest.raises(ValueError, match="build profile manifest digest"):
        profiles.CVPerformanceEnvironmentRecord.from_dict(
            tampered,
            expected_build_profile_manifest_bytes=build_manifest,
        )


def test_environment_reader_rechecks_build_profile_membership_in_exact_bytes():
    payload = _environment(host_profile=_host(build_profile="unknown")).to_dict()

    with pytest.raises(ValueError, match="absent"):
        profiles.CVPerformanceEnvironmentRecord.from_dict(
            payload,
            expected_build_profile_manifest_bytes=_TEST_BUILD_MANIFEST_BYTES,
        )


def test_environment_record_remains_generated_local_and_unqualified():
    payload = _environment().to_dict()
    payload["status"] = "qualified"
    with pytest.raises(ValueError, match="unqualified"):
        profiles.CVPerformanceEnvironmentRecord.from_dict(
            payload,
            expected_build_profile_manifest_bytes=_TEST_BUILD_MANIFEST_BYTES,
        )

    record = _environment(record_id="C:/private/environment.json")
    assert record.to_dict()["record_id"] == "C:/private/environment.json"


def test_performance_profiles_remain_qt_free_and_do_not_probe_optional_runtime():
    source = Path("screen_selector/cv/performance_profiles.py").read_text(encoding="utf-8")

    assert "PySide6" not in source
    assert "psutil" not in source
    assert "socket.gethostname" not in source
    assert "perf_counter" not in source
