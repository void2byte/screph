"""Portable declarations and selected-interpreter facts for native packs.

Construction and document parsing perform no host discovery. A declaration is
not an interpreter observation, and neither type proves native qualification.
"""
from __future__ import annotations

from dataclasses import dataclass
import hashlib
import json
import re

TARGET_FORMAT = "screph.native-pack-target.v2"
OBSERVATION_FORMAT = "screph.interpreter-observation.v2"
PEP508_MARKER_KEYS = frozenset({
    "implementation_name", "implementation_version", "os_name", "platform_machine",
    "platform_python_implementation", "platform_release", "platform_system",
    "platform_version", "python_full_version", "python_version", "sys_platform",
})
_PYTHON_VERSION = re.compile(r"([1-9][0-9]*)\.(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)(?:(a|b|rc)(0|[1-9][0-9]*))?\Z")


class PackTargetError(ValueError):
    def __init__(self, code: str):
        self.code = code
        super().__init__(code)


def _pair(value, code, *, major_positive=True):
    if (type(value) is not tuple or len(value) != 2
            or any(type(part) is not int or not 0 <= part <= 999 for part in value)
            or (major_positive and value[0] == 0)):
        raise PackTargetError(code)
    return value


def _document_pair(value, code):
    if type(value) is not list:
        raise PackTargetError(code)
    return _pair(tuple(value), code)


def _text(value, code, *, empty=False):
    if type(value) is not str or (not value and not empty) or len(value) > 4096 or "\0" in value:
        raise PackTargetError(code)
    try:
        value.encode("utf-8", errors="strict")
    except UnicodeError as error:
        raise PackTargetError(code) from error


def _exact_document(document, fields, format_value):
    if (type(document) is not dict or set(document) != fields or type(document.get("format")) is not str
            or document["format"] != format_value):
        raise PackTargetError("pack_document_invalid")


def _canonical(document):
    return json.dumps(document, ensure_ascii=False, allow_nan=False, sort_keys=True,
                      separators=(",", ":")).encode("utf-8")


def _parse_bytes(value):
    if type(value) is not bytes or len(value) > 64 * 1024:
        raise PackTargetError("pack_document_invalid")

    def pairs(items):
        result = {}
        for key, item in items:
            if key in result:
                raise PackTargetError("pack_document_invalid")
            result[key] = item
        return result

    def invalid_constant(_value):
        raise PackTargetError("pack_document_invalid")

    try:
        document = json.loads(value.decode("utf-8"), object_pairs_hook=pairs,
                              parse_constant=invalid_constant)
        if _canonical(document) != value:
            raise PackTargetError("pack_document_noncanonical")
        return document
    except (UnicodeError, ValueError, TypeError, RecursionError) as error:
        if isinstance(error, PackTargetError):
            raise
        raise PackTargetError("pack_document_invalid") from error


@dataclass(frozen=True, slots=True)
class NativePackTarget:
    platform: str
    architecture: str
    python_implementation: str
    python_version: tuple[int, int]
    python_abi: str
    compute_kind: str
    cuda_version: tuple[int, int] | None
    glibc_minimum: tuple[int, int] | None

    def __post_init__(self):
        if type(self.platform) is not str or self.platform not in {"windows", "linux"}:
            raise PackTargetError("pack_platform_unsupported")
        if type(self.architecture) is not str or self.architecture != "x86_64":
            raise PackTargetError("pack_architecture_unsupported")
        if (type(self.python_implementation) is not str or self.python_implementation != "cpython"
                or _pair(self.python_version, "pack_python_unsupported") != (3, 12)
                or type(self.python_abi) is not str or self.python_abi != "cp312"):
            raise PackTargetError("pack_python_unsupported")
        if type(self.compute_kind) is not str or self.compute_kind not in {"cpu", "cuda"}:
            raise PackTargetError("pack_compute_unsupported")
        if self.compute_kind == "cpu":
            if self.cuda_version is not None:
                raise PackTargetError("pack_compute_invalid")
        else:
            _pair(self.cuda_version, "pack_compute_invalid")
        if self.platform == "windows":
            if self.glibc_minimum is not None:
                raise PackTargetError("pack_libc_invalid")
        elif _pair(self.glibc_minimum, "pack_libc_invalid")[0] != 2:
            raise PackTargetError("pack_libc_unsupported")

    def to_document(self):
        return dict(format=TARGET_FORMAT, platform=self.platform, architecture=self.architecture,
                    python_implementation=self.python_implementation, python_version=list(self.python_version),
                    python_abi=self.python_abi, compute_kind=self.compute_kind,
                    cuda_version=None if self.cuda_version is None else list(self.cuda_version),
                    glibc_minimum=None if self.glibc_minimum is None else list(self.glibc_minimum))

    @classmethod
    def from_document(cls, document):
        _exact_document(document, {"format", "platform", "architecture", "python_implementation", "python_version",
                                   "python_abi", "compute_kind", "cuda_version", "glibc_minimum"}, TARGET_FORMAT)
        return cls(document["platform"], document["architecture"], document["python_implementation"],
                   _document_pair(document["python_version"], "pack_python_unsupported"), document["python_abi"],
                   document["compute_kind"], None if document["cuda_version"] is None else
                   _document_pair(document["cuda_version"], "pack_compute_invalid"),
                   None if document["glibc_minimum"] is None else _document_pair(document["glibc_minimum"], "pack_libc_invalid"))

    def canonical_bytes(self):
        return _canonical(self.to_document())

    @property
    def sha256_key(self):
        return "sha256:" + hashlib.sha256(self.canonical_bytes()).hexdigest()

    @classmethod
    def from_bytes(cls, value):
        return cls.from_document(_parse_bytes(value))


@dataclass(frozen=True, slots=True)
class InterpreterObservation:
    marker_environment: tuple[tuple[str, str], ...]
    pointer_bits: int
    debug: bool
    gil_disabled: bool
    abiflags: str
    soabi: str
    cache_tag: str
    libc_name: str | None
    libc_version: tuple[int, int] | None

    def __post_init__(self):
        pairs = self.marker_environment
        if (type(pairs) is not tuple or len(pairs) != len(PEP508_MARKER_KEYS)
                or any(type(pair) is not tuple or len(pair) != 2 or type(pair[0]) is not str for pair in pairs)
                or {pair[0] for pair in pairs} != PEP508_MARKER_KEYS):
            raise PackTargetError("interpreter_markers_invalid")
        for _key, value in pairs:
            _text(value, "interpreter_markers_invalid", empty=True)
        object.__setattr__(self, "marker_environment", tuple(sorted(pairs)))
        environment = dict(pairs)
        version = _PYTHON_VERSION.fullmatch(environment["python_full_version"])
        if (version is None or any(int(part) > 999 for part in version.groups()[:3])
                or environment["python_version"] != ".".join(version.groups()[:2])
                or environment["implementation_name"] != "cpython"
                or environment["platform_python_implementation"] != "CPython"
                or environment["implementation_version"] != environment["python_full_version"]):
            raise PackTargetError("interpreter_markers_incoherent")
        expected = {"win32": ("nt", "Windows"), "linux": ("posix", "Linux")}.get(environment["sys_platform"])
        if expected is None or (environment["os_name"], environment["platform_system"]) != expected:
            raise PackTargetError("interpreter_platform_unsupported")
        if environment["platform_machine"] not in {"AMD64", "x86_64"}:
            raise PackTargetError("interpreter_architecture_unsupported")
        if type(self.pointer_bits) is not int or self.pointer_bits not in {32, 64}:
            raise PackTargetError("interpreter_bits_invalid")
        if type(self.debug) is not bool or type(self.gil_disabled) is not bool:
            raise PackTargetError("interpreter_abi_flags_invalid")
        for value in (self.abiflags, self.soabi, self.cache_tag):
            _text(value, "interpreter_abi_invalid", empty=True)
        if self.libc_name is None:
            if self.libc_version is not None:
                raise PackTargetError("interpreter_libc_invalid")
        elif type(self.libc_name) is not str or self.libc_name != "glibc":
            raise PackTargetError("interpreter_libc_unsupported")
        else:
            _pair(self.libc_version, "interpreter_libc_invalid")
        if self.platform == "windows" and self.libc_name is not None:
            raise PackTargetError("interpreter_libc_invalid")
        if len(_canonical(self.to_document())) > 64 * 1024:
            raise PackTargetError("interpreter_document_budget_exceeded")

    @property
    def platform(self):
        return "windows" if dict(self.marker_environment)["sys_platform"] == "win32" else "linux"

    @property
    def architecture(self):
        return "x86_64"

    @property
    def python_full_version(self):
        return dict(self.marker_environment)["python_full_version"]

    def to_document(self):
        return dict(format=OBSERVATION_FORMAT, marker_environment=dict(self.marker_environment), pointer_bits=self.pointer_bits,
                    debug=self.debug, gil_disabled=self.gil_disabled, abiflags=self.abiflags, soabi=self.soabi,
                    cache_tag=self.cache_tag, libc_name=self.libc_name,
                    libc_version=None if self.libc_version is None else list(self.libc_version))

    @classmethod
    def from_document(cls, document):
        _exact_document(document, {"format", "marker_environment", "pointer_bits", "debug", "gil_disabled", "abiflags",
                                   "soabi", "cache_tag", "libc_name", "libc_version"}, OBSERVATION_FORMAT)
        if type(document["marker_environment"]) is not dict:
            raise PackTargetError("interpreter_markers_invalid")
        return cls(tuple(document["marker_environment"].items()), document["pointer_bits"], document["debug"],
                   document["gil_disabled"], document["abiflags"], document["soabi"], document["cache_tag"],
                   document["libc_name"], None if document["libc_version"] is None else
                   _document_pair(document["libc_version"], "interpreter_libc_invalid"))

    def canonical_bytes(self):
        return _canonical(self.to_document())

    @classmethod
    def from_bytes(cls, value):
        return cls.from_document(_parse_bytes(value))


def validate_interpreter_target(target: NativePackTarget, observation: InterpreterObservation) -> None:
    if type(target) is not NativePackTarget or type(observation) is not InterpreterObservation:
        raise PackTargetError("interpreter_observation_required")
    if observation.platform != target.platform or observation.architecture != target.architecture:
        raise PackTargetError("interpreter_target_mismatch")
    if (not re.fullmatch(r"3\.12\.[0-9]+", observation.python_full_version)
            or observation.pointer_bits != 64 or observation.debug or observation.gil_disabled or observation.abiflags
            or observation.cache_tag != "cpython-312"):
        raise PackTargetError("interpreter_python_unsupported")
    expected_soabi = "cp312-win_amd64" if target.platform == "windows" else "cpython-312-x86_64-linux-gnu"
    if observation.soabi != expected_soabi:
        raise PackTargetError("interpreter_abi_unsupported")
    if target.platform == "linux" and (observation.libc_name != "glibc" or observation.libc_version is None
                                       or observation.libc_version[0] != 2
                                       or observation.libc_version < target.glibc_minimum):
        raise PackTargetError("interpreter_libc_unsupported")


__all__ = ["NativePackTarget", "InterpreterObservation", "PackTargetError", "PEP508_MARKER_KEYS", "validate_interpreter_target"]
