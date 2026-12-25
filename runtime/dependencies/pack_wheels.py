"""Bounded wheel metadata inspection and explicit native-pack compatibility.

Declared wheel tags are compatibility claims, not native execution evidence.
No tag or marker decision uses the desktop interpreter's platform or ABI.
"""
from __future__ import annotations

import ast
from dataclasses import dataclass
from email import policy
from email.parser import Parser
from pathlib import Path, PurePosixPath
import re
import stat
import zipfile

from packaging.requirements import InvalidRequirement, Requirement
from packaging.specifiers import InvalidSpecifier, SpecifierSet
from packaging.tags import Tag, compatible_tags, cpython_tags, parse_tag
from packaging.utils import InvalidName, InvalidWheelFilename, canonicalize_name, parse_wheel_filename
from packaging.version import InvalidVersion, Version

from runtime.pack_target import InterpreterObservation, NativePackTarget, validate_interpreter_target
from runtime.pack_archive import ArchiveBoundsError, check_zip_bounds

MAX_WHEEL_BYTES = 8 * 1024**3
MAX_WHEEL_MEMBERS = 100_000
MAX_CENTRAL_DIRECTORY_BYTES = 32 * 1024 * 1024
MAX_METADATA_BYTES = 1024 * 1024
MAX_WHEEL_HEADER_BYTES = 64 * 1024
MAX_COMPUTE_SOURCE_BYTES = 64 * 1024
MAX_REQUIREMENTS = 4096
MAX_WHEEL_TAGS = 4096
MAX_COLLECTION_WHEELS = 2048


class WheelCompatibilityError(ValueError):
    def __init__(self, code: str):
        self.code = code
        super().__init__(code)


@dataclass(frozen=True, slots=True)
class ComputeBuildObservation:
    version: Version
    cuda: tuple[int, int] | None
    hip: str | None
    xpu: str | None


@dataclass(frozen=True, slots=True)
class WheelInspection:
    name: str
    version: Version
    tags: frozenset[Tag]
    requires_python: str | None
    requires_dist: tuple[str, ...]
    compute_build: ComputeBuildObservation | None
    license_name: str
    license_expression: str
    license_classifiers: tuple[str, ...]


def _bounded_archive(stream):
    try:
        check_zip_bounds(stream, max_archive_bytes=MAX_WHEEL_BYTES, max_members=MAX_WHEEL_MEMBERS,
                         max_central_directory_bytes=MAX_CENTRAL_DIRECTORY_BYTES)
    except ArchiveBoundsError as error:
        code = "wheel_archive_budget_exceeded" if error.code == "archive_budget_exceeded" else "wheel_archive_invalid"
        raise WheelCompatibilityError(code) from error
    return stream


def _header(message, name, *, required=False, empty=False, maximum=MAX_WHEEL_HEADER_BYTES):
    values = message.get_all(name, [])
    if len(values) > 1 or (required and len(values) != 1):
        raise WheelCompatibilityError("wheel_metadata_invalid")
    if not values:
        return None
    value = str(values[0])
    if (not value and not empty) or len(value) > maximum or "\0" in value:
        raise WheelCompatibilityError("wheel_metadata_invalid")
    return value


def _read(archive, info, maximum):
    if (info.is_dir() or stat.S_ISLNK(info.external_attr >> 16)
            or info.file_size < 0 or info.file_size > maximum or info.flag_bits & 1):
        raise WheelCompatibilityError("wheel_metadata_budget_exceeded")
    # Bound actual decompression as well as the central-directory declaration.
    with archive.open(info) as member:
        value = member.read(maximum + 1)
    if len(value) != info.file_size or len(value) > maximum:
        raise WheelCompatibilityError("wheel_metadata_budget_exceeded")
    try:
        return value.decode("utf-8", errors="strict")
    except UnicodeError as error:
        raise WheelCompatibilityError("wheel_metadata_invalid") from error


def _message(source):
    message = Parser(policy=policy.default).parsestr(source)
    if message.defects:
        raise WheelCompatibilityError("wheel_metadata_invalid")
    return message


def _parse_tags(value):
    parts = value.split("-")
    if len(parts) != 3 or len(value) > MAX_WHEEL_HEADER_BYTES:
        raise WheelCompatibilityError("wheel_tags_invalid")
    count = 1
    for part in parts:
        if re.fullmatch(r"[a-z0-9_]+(?:\.[a-z0-9_]+)*", part) is None:
            raise WheelCompatibilityError("wheel_tags_invalid")
        alternatives = part.split(".")
        if len(set(alternatives)) != len(alternatives):
            raise WheelCompatibilityError("wheel_tags_invalid")
        count *= len(alternatives)
        if count > MAX_WHEEL_TAGS:
            raise WheelCompatibilityError("wheel_tags_invalid")
    return parse_tag(value)


def _compute_build(source, metadata_version):
    try:
        module = ast.parse(source)
        if sum(1 for _node in ast.walk(module)) > 2048:
            raise WheelCompatibilityError("wheel_compute_budget_exceeded")
        fields = {}
        wanted = {"__version__", "cuda", "hip", "xpu"}
        for statement in module.body:
            if isinstance(statement, (ast.Import, ast.ImportFrom)):
                continue
            if isinstance(statement, ast.Expr) and isinstance(statement.value, ast.Constant) and isinstance(statement.value.value, str):
                continue
            if isinstance(statement, ast.Assign):
                targets = statement.targets
                value = statement.value
            elif isinstance(statement, ast.AnnAssign):
                targets = [statement.target]
                value = statement.value
            else:
                raise WheelCompatibilityError("wheel_compute_unproven")
            if value is None:
                raise WheelCompatibilityError("wheel_compute_unproven")
            literal = ast.literal_eval(value)
            for target in targets:
                if not isinstance(target, ast.Name):
                    raise WheelCompatibilityError("wheel_compute_unproven")
                if target.id in wanted:
                    if target.id in fields or value is None:
                        raise WheelCompatibilityError("wheel_compute_unproven")
                    fields[target.id] = literal
        if set(fields) != wanted or type(fields["__version__"]) is not str:
            raise WheelCompatibilityError("wheel_compute_unproven")
        version = Version(fields["__version__"])
        if version.public != metadata_version.public:
            raise WheelCompatibilityError("wheel_compute_version_mismatch")
        cuda = fields["cuda"]
        if cuda is not None:
            if type(cuda) is not str or re.fullmatch(r"[1-9][0-9]{0,2}\.(0|[1-9][0-9]{0,2})", cuda) is None:
                raise WheelCompatibilityError("wheel_compute_unproven")
            cuda = tuple(int(part) for part in cuda.split("."))
        for name in ("hip", "xpu"):
            if fields[name] is not None and (type(fields[name]) is not str or not fields[name] or len(fields[name]) > 128):
                raise WheelCompatibilityError("wheel_compute_unproven")
        return ComputeBuildObservation(version, cuda, fields["hip"], fields["xpu"])
    except (SyntaxError, ValueError, TypeError, RecursionError) as error:
        if isinstance(error, WheelCompatibilityError):
            raise
        raise WheelCompatibilityError("wheel_compute_unproven") from error


def inspect_wheel(path) -> WheelInspection:
    """Read one wheel's unique metadata and static compute facts without execution."""
    try:
        path = Path(path)
        # Check compressed tag expansion before packaging constructs its set.
        if not path.name.endswith(".whl"):
            raise WheelCompatibilityError("wheel_archive_invalid")
        _parse_tags("-".join(path.name[:-4].rsplit("-", 3)[-3:]))
        name, version, _build, filename_tags = parse_wheel_filename(path.name)
        if not filename_tags or len(filename_tags) > MAX_WHEEL_TAGS:
            raise WheelCompatibilityError("wheel_tags_invalid")
        # Use the same opened file for the budget check and metadata inspection.
        with path.open("rb") as stream, zipfile.ZipFile(_bounded_archive(stream)) as archive:
            infos = archive.infolist()
            if len(infos) > MAX_WHEEL_MEMBERS:
                raise WheelCompatibilityError("wheel_archive_budget_exceeded")
            members = {}
            dist_infos = set()
            for info in infos:
                parts = PurePosixPath(info.filename).parts
                if (not parts or info.filename.startswith("/") or "\\" in info.filename or "\0" in info.filename
                        or any(part in {".", ".."} for part in info.filename.split("/"))
                        or info.filename in members):
                    raise WheelCompatibilityError("wheel_archive_invalid")
                members[info.filename] = info
                if parts[0].endswith(".dist-info"):
                    dist_infos.add(parts[0])
            if len(dist_infos) != 1:
                raise WheelCompatibilityError("wheel_metadata_ambiguous")
            dist_info = next(iter(dist_infos))
            dist_name, separator, dist_version = dist_info[:-10].rpartition("-")
            if (not separator or canonicalize_name(dist_name, validate=True) != name
                    or Version(dist_version) != version):
                raise WheelCompatibilityError("wheel_identity_mismatch")
            wheel_info = members.get(f"{dist_info}/WHEEL")
            metadata_info = members.get(f"{dist_info}/METADATA")
            if wheel_info is None or metadata_info is None:
                raise WheelCompatibilityError("wheel_metadata_missing")
            wheel = _message(_read(archive, wheel_info, MAX_WHEEL_HEADER_BYTES))
            metadata = _message(_read(archive, metadata_info, MAX_METADATA_BYTES))
            if (_header(wheel, "Wheel-Version", required=True) != "1.0"
                    or _header(wheel, "Root-Is-Purelib", required=True).lower() not in {"true", "false"}):
                raise WheelCompatibilityError("wheel_metadata_invalid")
            tag_values = wheel.get_all("Tag", [])
            if not tag_values or len(tag_values) > MAX_WHEEL_TAGS:
                raise WheelCompatibilityError("wheel_tags_invalid")
            tags = set()
            for value in tag_values:
                parsed = _parse_tags(str(value))
                if tags.intersection(parsed):
                    raise WheelCompatibilityError("wheel_tags_invalid")
                tags.update(parsed)
                if len(tags) > MAX_WHEEL_TAGS:
                    raise WheelCompatibilityError("wheel_tags_invalid")
            if tags != filename_tags:
                raise WheelCompatibilityError("wheel_tags_mismatch")
            if (canonicalize_name(_header(metadata, "Name", required=True), validate=True) != name
                    or Version(_header(metadata, "Version", required=True)) != version):
                raise WheelCompatibilityError("wheel_identity_mismatch")
            if re.fullmatch(r"[12]\.[0-9]+", _header(metadata, "Metadata-Version", required=True)) is None:
                raise WheelCompatibilityError("wheel_metadata_invalid")
            requires_python = _header(metadata, "Requires-Python")
            if requires_python is not None:
                SpecifierSet(requires_python)
            requirements = tuple(str(value) for value in metadata.get_all("Requires-Dist", []))
            if len(requirements) > MAX_REQUIREMENTS:
                raise WheelCompatibilityError("wheel_metadata_budget_exceeded")
            for value in requirements:
                if not value or "\0" in value:
                    raise WheelCompatibilityError("wheel_metadata_invalid")
                if Requirement(value).url is not None:
                    raise WheelCompatibilityError("wheel_dependency_url_unsupported")
            compute = None
            if name == "torch":
                version_info = members.get("torch/version.py")
                if version_info is None:
                    raise WheelCompatibilityError("wheel_compute_unproven")
                compute = _compute_build(_read(archive, version_info, MAX_COMPUTE_SOURCE_BYTES), version)
            license_expression = _header(metadata, "License-Expression", empty=True) or ""
            license_classifiers = tuple(str(value) for value in metadata.get_all("Classifier", [])
                                        if str(value).startswith("License ::"))
            license_name = (_header(metadata, "License", empty=True, maximum=MAX_METADATA_BYTES)
                            or (license_classifiers[0] if license_classifiers else "")
                            or license_expression or "UNKNOWN")
            return WheelInspection(str(name), version, frozenset(tags), requires_python, requirements, compute,
                                   license_name, license_expression, license_classifiers)
    except (OSError, zipfile.BadZipFile, RuntimeError, NotImplementedError, InvalidWheelFilename, InvalidName, InvalidVersion,
            InvalidRequirement, InvalidSpecifier, UnicodeError, ValueError, TypeError) as error:
        if isinstance(error, WheelCompatibilityError):
            raise
        raise WheelCompatibilityError("wheel_archive_invalid") from error


def compatible_wheel_tags(target: NativePackTarget) -> frozenset[Tag]:
    """Generate tags from the declared narrow target, with no host probes."""
    if type(target) is not NativePackTarget:
        raise WheelCompatibilityError("wheel_target_required")
    if target.platform == "windows":
        platforms = ["win_amd64"]
    else:
        # PEP 600 versioned tags and the three historical manylinux aliases.
        # The lower standard baseline is not a default target glibc floor.
        platforms = [f"manylinux_2_{minor}_x86_64" for minor in range(target.glibc_minimum[1], 4, -1)]
        for minimum, alias in ((5, "manylinux1"), (12, "manylinux2010"), (17, "manylinux2014")):
            if target.glibc_minimum[1] >= minimum:
                platforms.append(f"{alias}_x86_64")
    result = set()
    if platforms:
        result.update(cpython_tags(python_version=target.python_version, abis=(target.python_abi,), platforms=platforms))
    result.update(compatible_tags(python_version=target.python_version, interpreter=target.python_abi,
                                  platforms=platforms or ("any",)))
    return frozenset(result)


def validate_wheel_target(wheel: WheelInspection, target: NativePackTarget) -> None:
    if type(wheel) is not WheelInspection:
        raise WheelCompatibilityError("wheel_inspection_required")
    if not wheel.tags.intersection(compatible_wheel_tags(target)):
        raise WheelCompatibilityError("wheel_target_incompatible")
    if wheel.name == "torch":
        compute = wheel.compute_build
        if compute is None or compute.hip is not None or compute.xpu is not None:
            raise WheelCompatibilityError("wheel_compute_incompatible")
        if ((target.compute_kind == "cpu" and compute.cuda is not None)
                or (target.compute_kind == "cuda" and compute.cuda != target.cuda_version)):
            raise WheelCompatibilityError("wheel_compute_incompatible")


def validate_wheel_collection(paths, target: NativePackTarget) -> tuple[WheelInspection, ...]:
    wheels = {}
    for index, path in enumerate(paths):
        if index >= MAX_COLLECTION_WHEELS:
            raise WheelCompatibilityError("wheel_collection_budget_exceeded")
        wheel = inspect_wheel(path)
        validate_wheel_target(wheel, target)
        if wheel.name in wheels:
            raise WheelCompatibilityError("wheel_project_ambiguous")
        wheels[wheel.name] = wheel
    if not wheels:
        raise WheelCompatibilityError("wheel_collection_empty")
    return tuple(wheels[name] for name in sorted(wheels))


def validate_wheel_interpreter(wheel: WheelInspection, target: NativePackTarget,
                               observation: InterpreterObservation, *, extras=()) -> tuple[str, ...]:
    """Admit actual interpreter facts and return active, marker-free requirements."""
    validate_interpreter_target(target, observation)
    validate_wheel_target(wheel, target)
    return active_wheel_requirements(wheel, observation, extras=extras)


def active_wheel_requirements(wheel: WheelInspection, observation: InterpreterObservation,
                              *, extras=()) -> tuple[str, ...]:
    """Inspect metadata for this interpreter; this does not admit native tags.

    Acquisition uses this before the separate native audit. Installers must use
    ``validate_wheel_interpreter`` so metadata inspection cannot grant admission.
    """
    if type(wheel) is not WheelInspection or type(observation) is not InterpreterObservation:
        raise WheelCompatibilityError("wheel_inspection_required")
    if wheel.requires_python is not None and not SpecifierSet(wheel.requires_python).contains(observation.python_full_version):
        raise WheelCompatibilityError("wheel_python_incompatible")
    if (type(extras) is not tuple or len(extras) > 64 or any(type(value) is not str
            or re.fullmatch(r"[a-z0-9]+(?:[-_.][a-z0-9]+)*", value) is None for value in extras)):
        raise WheelCompatibilityError("wheel_extras_invalid")
    environments = []
    for extra in ("", *extras):
        # Every default_environment key is overwritten explicitly. Packaging's
        # public evaluator may read its defaults, but none affects the decision.
        environments.append(dict(observation.marker_environment, extra=extra))
    active = []
    for value in wheel.requires_dist:
        requirement = Requirement(value)
        if requirement.marker is None or any(requirement.marker.evaluate(environment) for environment in environments):
            requirement.marker = None
            active.append(str(requirement))
    return tuple(active)


__all__ = ["ComputeBuildObservation", "WheelInspection", "WheelCompatibilityError", "inspect_wheel",
           "compatible_wheel_tags", "validate_wheel_target", "validate_wheel_collection", "validate_wheel_interpreter",
           "active_wheel_requirements"]
