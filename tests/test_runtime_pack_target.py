from dataclasses import FrozenInstanceError, replace
import hashlib
import json
from pathlib import Path
import zipfile

import pytest
from packaging import markers, tags
from packaging.version import Version

from runtime.pack_target import (
    InterpreterObservation, NativePackTarget, PackTargetError, PEP508_MARKER_KEYS,
    validate_interpreter_target,
)
from runtime.dependencies import pack_wheels
from runtime.dependencies.pack_wheels import (
    WheelCompatibilityError, compatible_wheel_tags, inspect_wheel,
    validate_wheel_collection, validate_wheel_interpreter, validate_wheel_target,
)


def target(platform="windows", *, compute="cpu", cuda=None, glibc=None):
    return NativePackTarget(platform, "x86_64", "cpython", (3, 12), "cp312", compute, cuda, glibc)


def observation(platform="windows", *, version="3.12.8", libc=(2, 31)):
    windows = platform == "windows"
    environment = {
        "implementation_name": "cpython", "implementation_version": version,
        "os_name": "nt" if windows else "posix", "platform_machine": "AMD64" if windows else "x86_64",
        "platform_python_implementation": "CPython", "platform_release": "10" if windows else "6.8.0",
        "platform_system": "Windows" if windows else "Linux", "platform_version": "test-selected-host",
        "python_full_version": version, "python_version": ".".join(version.split(".")[:2]),
        "sys_platform": "win32" if windows else "linux",
    }
    return InterpreterObservation(tuple(environment.items()), 64, False, False, "",
                                  "cp312-win_amd64" if windows else "cpython-312-x86_64-linux-gnu",
                                  "cpython-312", None if windows else "glibc", None if windows else libc)


def wheel(tmp_path, *, name="demo", version="1.0", tag="py3-none-any", internal_tags=None,
          requires_python=None, requirements=(), metadata_name=None, metadata_version=None,
          compute_source=None, extra_members=(), metadata_extra="", wheel_extra="", purelib="false"):
    path = tmp_path / f"{name}-{version}-{tag}.whl"
    dist_info = f"{name}-{version}.dist-info"
    header = f"Wheel-Version: 1.0\nRoot-Is-Purelib: {purelib}\n"
    header += "".join(f"Tag: {value}\n" for value in (internal_tags or (tag,))) + wheel_extra + "\n"
    metadata = f"Metadata-Version: 2.1\nName: {metadata_name or name}\nVersion: {metadata_version or version}\n"
    if requires_python is not None:
        metadata += f"Requires-Python: {requires_python}\n"
    metadata += "".join(f"Requires-Dist: {value}\n" for value in requirements) + metadata_extra + "\n"
    with zipfile.ZipFile(path, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        archive.writestr(f"{dist_info}/WHEEL", header)
        archive.writestr(f"{dist_info}/METADATA", metadata)
        if compute_source is not None:
            archive.writestr("torch/version.py", compute_source)
        for member, value in extra_members:
            archive.writestr(member, value)
    return path


def torch_source(*, version="2.6.0+cpu", cuda=None, hip=None, xpu=None):
    return ("from typing import Optional\n"
            f"__version__ = {version!r}\ndebug = False\n"
            f"cuda: Optional[str] = {cuda!r}\nhip: Optional[str] = {hip!r}\nxpu: Optional[str] = {xpu!r}\n")


@pytest.mark.parametrize("declared", [target(), target("linux", glibc=(2, 17)),
                                      target("linux", compute="cuda", cuda=(12, 4), glibc=(2, 28))])
def test_target_exact_roundtrip_and_stable_key(declared):
    value = declared.canonical_bytes()
    assert NativePackTarget.from_bytes(value) == declared
    assert NativePackTarget.from_document(declared.to_document()) == declared
    assert declared.sha256_key == "sha256:" + hashlib.sha256(value).hexdigest()
    assert value == json.dumps(declared.to_document(), ensure_ascii=False, allow_nan=False,
                               sort_keys=True, separators=(",", ":")).encode()
    with pytest.raises(FrozenInstanceError):
        declared.platform = "linux"


@pytest.mark.parametrize("change", [dict(platform="darwin"), dict(architecture="aarch64"),
                                    dict(python_version=(3, 13)), dict(python_version=(True, 12)),
                                    dict(python_version=[3, 12]), dict(python_abi="cp312d"),
                                    dict(compute_kind="cuda"), dict(cuda_version=(12, 4)),
                                    dict(glibc_minimum=(2, 17)), dict(platform="linux"),
                                    dict(platform="linux", glibc_minimum=(True, 17)),
                                    dict(platform="linux", glibc_minimum=(3, 0))])
def test_target_rejects_coercion_unsupported_and_undeclared_compute(change):
    with pytest.raises(PackTargetError):
        replace(target(), **change)


@pytest.mark.parametrize("mutate", [lambda value: value.update(unknown=1),
                                    lambda value: value.update(format="screph.native-pack-target.v1"),
                                    lambda value: value.update(python_version=(3, 12)),
                                    lambda value: value.pop("cuda_version")])
def test_target_document_is_breaking_and_exact(mutate):
    value = target().to_document()
    mutate(value)
    with pytest.raises(PackTargetError):
        NativePackTarget.from_document(value)


@pytest.mark.parametrize("value", [b'{"format":"x","format":"x"}', b'{"a":NaN}',
                                   b'{} ', b'\xff', bytearray(b'{}'), b'"' + b'x' * (64 * 1024) + b'"'],
                         ids=["duplicate", "nan", "noncanonical", "invalid_utf8", "not_bytes", "oversized"])
def test_target_bytes_reject_duplicate_noncanonical_and_unbounded_documents(value):
    with pytest.raises(PackTargetError):
        NativePackTarget.from_bytes(value)


def test_target_key_binds_platform_floor_and_actual_declared_compute():
    values = [target(), target(compute="cuda", cuda=(12, 4)), target("linux", glibc=(2, 17)),
              target("linux", glibc=(2, 28))]
    assert len({value.sha256_key for value in values}) == len(values)


@pytest.mark.parametrize("platform", ["windows", "linux"])
def test_observation_exact_roundtrip_and_explicit_marker_environment(platform):
    value = observation(platform)
    assert set(dict(value.marker_environment)) == PEP508_MARKER_KEYS
    assert InterpreterObservation.from_bytes(value.canonical_bytes()) == value
    assert InterpreterObservation.from_document(value.to_document()) == value
    validate_interpreter_target(target(platform, glibc=(2, 17) if platform == "linux" else None), value)


@pytest.mark.parametrize("change", [dict(debug=True), dict(gil_disabled=True), dict(pointer_bits=32),
                                    dict(abiflags="d"), dict(cache_tag="cpython-313"), dict(soabi=""),
                                    dict(soabi="cp312-win32")])
def test_interpreter_facts_do_not_admit_unsupported_abi(change):
    value = replace(observation(), **change)
    assert InterpreterObservation.from_document(value.to_document()) == value
    with pytest.raises(PackTargetError):
        validate_interpreter_target(target(), value)


@pytest.mark.parametrize("change", [dict(pointer_bits=True), dict(debug=1), dict(gil_disabled=0),
                                    dict(libc_name="musl", libc_version=(1, 2))])
def test_observation_rejects_type_coercion_and_unsupported_libc(change):
    with pytest.raises(PackTargetError):
        replace(observation("linux"), **change)


@pytest.mark.parametrize("mutation", ["missing", "extra", "duplicate", "platform", "version"])
def test_observation_markers_are_complete_and_coherent(mutation):
    values = list(observation().marker_environment)
    if mutation == "missing":
        values.pop()
    elif mutation == "extra":
        values.append(("extra", "gpu"))
    elif mutation == "duplicate":
        values[-1] = values[0]
    else:
        environment = dict(values)
        environment["os_name" if mutation == "platform" else "python_version"] = "posix" if mutation == "platform" else "3.13"
        values = list(environment.items())
    with pytest.raises(PackTargetError):
        replace(observation(), marker_environment=tuple(values))


def test_interpreter_admission_requires_actual_platform_python_and_glibc():
    with pytest.raises(PackTargetError):
        validate_interpreter_target(target(), observation("linux"))
    with pytest.raises(PackTargetError):
        validate_interpreter_target(target(), observation(version="3.13.1"))
    linux = target("linux", glibc=(2, 28))
    for observed in (observation("linux", libc=(2, 17)),
                     replace(observation("linux"), libc_name=None, libc_version=None)):
        with pytest.raises(PackTargetError):
            validate_interpreter_target(linux, observed)


def test_observation_constructor_respects_canonical_byte_budget():
    environment = dict(observation().marker_environment)
    environment["platform_release"] = "\x01" * 4096
    environment["platform_version"] = "\x01" * 4096
    with pytest.raises(PackTargetError, match="interpreter_document_budget_exceeded"):
        replace(observation(), marker_environment=tuple(environment.items()), soabi="\x01" * 4096)


def test_codec_import_has_only_stdlib_dependencies_and_no_host_calls(monkeypatch):
    import ast
    import importlib.util
    import platform
    import subprocess
    import sys
    path = Path(__file__).parents[1] / "runtime" / "pack_target.py"
    module_ast = ast.parse(path.read_text(encoding="utf-8"))
    imports = {item.module.split(".")[0] for item in ast.walk(module_ast) if isinstance(item, ast.ImportFrom)}
    imports.update(alias.name.split(".")[0] for item in ast.walk(module_ast) if isinstance(item, ast.Import) for alias in item.names)
    assert imports <= {"__future__", "dataclasses", "hashlib", "json", "re"}

    def forbidden(*_args, **_kwargs):
        raise AssertionError("codec attempted host discovery")

    monkeypatch.setattr(platform, "uname", forbidden)
    monkeypatch.setattr(subprocess, "Popen", forbidden)
    spec = importlib.util.spec_from_file_location("_test_portable_pack_target", path)
    module = importlib.util.module_from_spec(spec)
    monkeypatch.setitem(sys.modules, spec.name, module)
    spec.loader.exec_module(module)
    assert module.NativePackTarget.from_bytes(target().canonical_bytes()).to_document() == target().to_document()


@pytest.mark.parametrize("platform,tag,allowed", [
    ("windows", "py3-none-any", True), ("windows", "py2.py3-none-any", True),
    ("windows", "cp312-cp312-win_amd64", True), ("windows", "cp38-abi3-win_amd64", True),
    ("windows", "cp311-cp311-win_amd64", False), ("windows", "cp313-abi3-win_amd64", False),
    ("windows", "cp312-cp312-win32", False), ("windows", "cp312-cp312-manylinux_2_17_x86_64", False),
    ("linux", "cp312-cp312-manylinux_2_17_x86_64", True),
    ("linux", "cp38-abi3-manylinux2014_x86_64", True),
    ("linux", "cp312-cp312-manylinux_2_28_x86_64", False),
    ("linux", "cp312-cp312-linux_x86_64", False),
    ("linux", "cp312-cp312-musllinux_1_2_x86_64", False),
    ("linux", "cp312-cp312-manylinux_2_17_aarch64", False),
])
def test_wheel_target_tags_are_explicit_and_plain_linux_fails_admission(tmp_path, platform, tag, allowed):
    value = inspect_wheel(wheel(tmp_path, tag=tag))
    declared = target(platform, glibc=(2, 17) if platform == "linux" else None)
    if allowed:
        validate_wheel_target(value, declared)
    else:
        with pytest.raises(WheelCompatibilityError, match="wheel_target_incompatible"):
            validate_wheel_target(value, declared)


def test_tag_generation_never_uses_ambient_sys_tags_platform_or_abi(monkeypatch):
    def forbidden(*_args, **_kwargs):
        raise AssertionError("ambient tag discovery")

    for name in ("sys_tags", "platform_tags", "_cpython_abis"):
        monkeypatch.setattr(tags, name, forbidden)
    windows = compatible_wheel_tags(target())
    linux = compatible_wheel_tags(target("linux", glibc=(2, 17)))
    assert tags.Tag("cp312", "cp312", "win_amd64") in windows
    assert tags.Tag("cp312", "cp312", "manylinux_2_17_x86_64") in linux
    assert tags.Tag("cp312", "cp312", "linux_x86_64") not in linux


@pytest.mark.parametrize("changes,code", [
    (dict(internal_tags=("cp311-cp311-win_amd64",)), "wheel_tags_mismatch"),
    (dict(internal_tags=("py3-none-any", "py3-none-any")), "wheel_tags_invalid"),
    (dict(metadata_name="other"), "wheel_identity_mismatch"),
    (dict(metadata_version="2.0"), "wheel_identity_mismatch"),
    (dict(metadata_extra="Name: second\n"), "wheel_metadata_invalid"),
    (dict(extra_members=(("other-1.0.dist-info/METADATA", "Name: other\n"),)), "wheel_metadata_ambiguous"),
    (dict(extra_members=(("../escape", "x"),)), "wheel_archive_invalid"),
    (dict(requirements=("not a requirement ??",)), "wheel_archive_invalid"),
])
def test_wheel_internal_metadata_cannot_substitute_filename_contract(tmp_path, changes, code):
    with pytest.raises(WheelCompatibilityError, match=code):
        inspect_wheel(wheel(tmp_path, **changes))


@pytest.mark.parametrize("purelib", ["true", "false", "True", "False", "TRUE", "FALSE", "tRuE", "fAlSe"])
def test_wheel_purelib_boolean_accepts_case_variants(tmp_path, purelib):
    assert inspect_wheel(wheel(tmp_path, purelib=purelib)).name == "demo"


@pytest.mark.parametrize("purelib", ["", "1", "0", "yes", "no", "true false", "true\0", "true "])
def test_wheel_purelib_boolean_rejects_other_values(tmp_path, purelib):
    with pytest.raises(WheelCompatibilityError, match="wheel_metadata_invalid"):
        inspect_wheel(wheel(tmp_path, purelib=purelib))


def test_wheel_purelib_boolean_rejects_duplicate_headers(tmp_path):
    with pytest.raises(WheelCompatibilityError, match="wheel_metadata_invalid"):
        inspect_wheel(wheel(tmp_path, purelib="True", wheel_extra="Root-Is-Purelib: true\n"))


def test_wheel_metadata_decompression_is_bounded(tmp_path, monkeypatch):
    path = wheel(tmp_path, metadata_extra="Summary: " + "x" * 512 + "\n")
    monkeypatch.setattr(pack_wheels, "MAX_METADATA_BYTES", 128)
    with pytest.raises(WheelCompatibilityError, match="wheel_metadata_budget_exceeded"):
        inspect_wheel(path)


def test_central_directory_budget_is_checked_before_zipfile_allocates(tmp_path, monkeypatch):
    path = wheel(tmp_path)
    monkeypatch.setattr(pack_wheels, "MAX_CENTRAL_DIRECTORY_BYTES", 1)

    def forbidden(*_args, **_kwargs):
        raise AssertionError("ZipFile allocated before directory budget check")

    monkeypatch.setattr(zipfile, "ZipFile", forbidden)
    with pytest.raises(WheelCompatibilityError, match="wheel_archive_budget_exceeded"):
        inspect_wheel(path)


def test_zip64_directory_remains_inspectable_with_bounded_metadata(tmp_path, monkeypatch):
    monkeypatch.setattr(zipfile, "ZIP_FILECOUNT_LIMIT", 0)
    path = wheel(tmp_path)
    assert b"PK\x06\x06" in path.read_bytes()
    assert inspect_wheel(path).name == "demo"


def test_truncated_zip_end_record_fails_closed(tmp_path):
    path = wheel(tmp_path)
    path.write_bytes(path.read_bytes()[:-1])
    with pytest.raises(WheelCompatibilityError, match="wheel_archive_invalid"):
        inspect_wheel(path)


def test_false_low_eocd_count_cannot_bypass_actual_member_budget(tmp_path, monkeypatch):
    import struct
    path = wheel(tmp_path)
    content = bytearray(path.read_bytes())
    offset = content.rfind(b"PK\x05\x06")
    struct.pack_into("<HH", content, offset + 8, 0, 0)
    path.write_bytes(content)
    monkeypatch.setattr(pack_wheels, "MAX_WHEEL_MEMBERS", 1)

    def forbidden(*_args, **_kwargs):
        raise AssertionError("ZipFile allocated under a false EOCD count")

    monkeypatch.setattr(zipfile, "ZipFile", forbidden)
    with pytest.raises(WheelCompatibilityError, match="wheel_archive_budget_exceeded"):
        inspect_wheel(path)


def test_neutral_archive_preflight_preserves_borrowed_stream_and_checks_count(tmp_path):
    import struct
    from runtime.pack_archive import ArchiveBoundsError, check_zip_bounds
    path = wheel(tmp_path)
    content = bytearray(path.read_bytes())
    offset = content.rfind(b"PK\x05\x06")
    struct.pack_into("<HH", content, offset + 8, 1, 1)
    path.write_bytes(content)
    with path.open("rb") as stream:
        with pytest.raises(ArchiveBoundsError, match="archive_invalid"):
            check_zip_bounds(stream, max_archive_bytes=1024 * 1024, max_members=10,
                             max_central_directory_bytes=1024 * 1024)
        assert stream.tell() == 0 and not stream.closed


def test_compressed_tag_cartesian_budget_precedes_packaging_expansion(tmp_path, monkeypatch):
    path = wheel(tmp_path, internal_tags=("py2.py3-none-any",))
    monkeypatch.setattr(pack_wheels, "MAX_WHEEL_TAGS", 1)
    original = pack_wheels.parse_tag

    def guarded(value):
        if "." in value:
            raise AssertionError("expanded over budget")
        return original(value)

    monkeypatch.setattr(pack_wheels, "parse_tag", guarded)
    with pytest.raises(WheelCompatibilityError, match="wheel_tags_invalid"):
        inspect_wheel(path)


def test_wheel_collection_is_deterministic_and_rejects_mixed_or_duplicate_projects(tmp_path):
    first = wheel(tmp_path, name="zeta")
    second = wheel(tmp_path, name="alpha")
    assert [value.name for value in validate_wheel_collection((first, second), target())] == ["alpha", "zeta"]
    incompatible = wheel(tmp_path, name="wrong", tag="cp312-cp312-manylinux_2_17_x86_64")
    with pytest.raises(WheelCompatibilityError, match="wheel_target_incompatible"):
        validate_wheel_collection((first, incompatible), target())
    duplicate = wheel(tmp_path, name="zeta", version="2.0")
    with pytest.raises(WheelCompatibilityError, match="wheel_project_ambiguous"):
        validate_wheel_collection((first, duplicate), target())


def test_offline_wheel_metadata_rejects_direct_dependency_urls(tmp_path):
    with pytest.raises(WheelCompatibilityError, match="wheel_dependency_url_unsupported"):
        inspect_wheel(wheel(tmp_path, requirements=("external @ https://example.invalid/dependency.whl",)))


def test_license_inventory_uses_the_same_unique_bounded_metadata(tmp_path):
    path = wheel(tmp_path, metadata_extra="License: MIT\nLicense-Expression: MIT\nClassifier: License :: OSI Approved :: MIT License\n")
    value = inspect_wheel(path)
    assert (value.license_name, value.license_expression, value.license_classifiers) == (
        "MIT", "MIT", ("License :: OSI Approved :: MIT License",))
    assert inspect_wheel(wheel(tmp_path, name="unknown")).license_name == "UNKNOWN"


def test_optional_license_inventory_preserves_bounded_long_text_and_empty_unknown(tmp_path):
    text = "x" * (70 * 1024)
    value = inspect_wheel(wheel(tmp_path, metadata_extra=f"License: {text}\n"))
    assert value.license_name == text
    assert inspect_wheel(wheel(tmp_path, name="empty", metadata_extra="License: \nLicense-Expression: \n")).license_name == "UNKNOWN"


def test_marker_projection_and_requires_python_use_selected_interpreter_not_desktop(tmp_path, monkeypatch):
    value = inspect_wheel(wheel(tmp_path, requires_python=">=3.12.7,<3.13", requirements=(
        'linux-dep>=1; sys_platform == "linux" and platform_machine == "x86_64"',
        'windows-dep; os_name == "nt"',
        'patch-dep; python_full_version >= "3.12.7"',
        'extra-dep; extra == "gpu"',
        'host-dep; platform_release == "poison" or platform_version == "poison"',
        'impl-dep; implementation_name == "cpython" and platform_python_implementation == "CPython" and implementation_version == "3.12.8" and python_version == "3.12" and platform_system == "Linux"',
    )))
    monkeypatch.setattr(markers, "default_environment", lambda: {key: "poison" for key in PEP508_MARKER_KEYS})
    result = validate_wheel_interpreter(value, target("linux", glibc=(2, 17)), observation("linux"), extras=("gpu",))
    assert result == ("linux-dep>=1", "patch-dep", "extra-dep", "impl-dep")
    # Build inspection does not fabricate a selected Python patch version.
    validate_wheel_target(value, target())
    with pytest.raises(WheelCompatibilityError, match="wheel_python_incompatible"):
        validate_wheel_interpreter(value, target(), observation(version="3.12.6"))


def test_torch_cpu_literal_accepts_public_version_and_does_not_import_or_execute(tmp_path):
    path = wheel(tmp_path, name="torch", version="2.6.0", tag="cp312-cp312-win_amd64", compute_source=torch_source())
    value = inspect_wheel(path)
    assert value.compute_build.version == Version("2.6.0+cpu")
    validate_wheel_target(value, target())
    with pytest.raises(WheelCompatibilityError, match="wheel_compute_incompatible"):
        validate_wheel_target(value, target(compute="cuda", cuda=(12, 4)))


@pytest.mark.parametrize("cuda,hip,xpu,allowed", [("12.4", None, None, True), ("12.1", None, None, False),
                                               (None, "6.0", None, False), (None, None, "2025.1", False)])
def test_torch_explicit_cuda_and_other_backends_are_checked(tmp_path, cuda, hip, xpu, allowed):
    value = inspect_wheel(wheel(tmp_path, name="torch", version="2.6.0", compute_source=torch_source(
        version="2.6.0", cuda=cuda, hip=hip, xpu=xpu)))
    declared = target(compute="cuda", cuda=(12, 4))
    if allowed:
        validate_wheel_target(value, declared)
    else:
        with pytest.raises(WheelCompatibilityError, match="wheel_compute_incompatible"):
            validate_wheel_target(value, declared)


@pytest.mark.parametrize("source,code", [(torch_source(version="2.7.0+cpu"), "wheel_compute_version_mismatch"),
                                       (torch_source() + "cuda = '12.4'\n", "wheel_compute_unproven"),
                                       (torch_source() + "other = mutate_globals()\n", "wheel_compute_unproven"),
                                       (torch_source().replace("cuda: Optional[str] = None", "cuda = discover_gpu()"), "wheel_compute_unproven"),
                                       (torch_source() + "raise RuntimeError('must never execute')\n", "wheel_compute_unproven"),
                                       ("__version__ = '2.6.0'\ncuda = None\n", "wheel_compute_unproven")])
def test_torch_missing_conflicting_or_nonliteral_build_facts_fail_closed(tmp_path, source, code):
    with pytest.raises(WheelCompatibilityError, match=code):
        inspect_wheel(wheel(tmp_path, name="torch", version="2.6.0", compute_source=source))
