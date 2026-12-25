"""Data-only Linux native audit report schema and policy admission.

The report binds static per-wheel build evidence, not runtime readiness or
signature trust. This module imports no builder, auditor, or payload code.
"""
from __future__ import annotations

from collections.abc import Mapping
import json
from pathlib import PureWindowsPath
import re

from runtime.dependencies.pack_wheels import MAX_COLLECTION_WHEELS, MAX_WHEEL_BYTES
from runtime.pack_target import NativePackTarget, PackTargetError


AUDIT_FORMAT = "screph-linux-wheel-audit-v1"
AUDITWHEEL_VERSION = "6.8.2"
AUDIT_LIMITATIONS = (
    "Static per-wheel analysis does not qualify installed cross-wheel closure.",
    "DT_NEEDED analysis does not qualify dlopen, Qt plugins, codecs, or runtime execution.",
    "Policy-allowed system libraries, distribution baseline, and CPU/CUDA readiness require native qualification.",
)
MAX_AUDIT_REPORT_BYTES = 5 * 1024 * 1024
MAX_DIAGNOSTIC_BYTES = 256 * 1024
MAX_REPORT_ITEMS = 100_000
_HASH = re.compile(r"[a-f0-9]{64}\Z")
_FILENAME = re.compile(r"[A-Za-z0-9_.+-]+\.whl\Z")
_POLICY_TAG = re.compile(r"manylinux_2_(0|[1-9][0-9]{0,2})_x86_64\Z")
_NATIVE_FIELDS = {
    "version", "wheel", "pure", "overall_tag", "sym_tag", "pyfpe", "ucs2",
    "unsupported_isa", "versioned_symbols", "external_libs", "policy_upgrades",
}


class NativeAuditReportError(ValueError):
    def __init__(self, code: str, detail: str = ""):
        self.code = code
        self.detail = detail
        super().__init__(code + (f": {detail}" if detail else ""))


def validate_audit_filename(value: object) -> str:
    if (type(value) is not str or len(value) > 255 or _FILENAME.fullmatch(value) is None
            or PureWindowsPath(value).is_reserved()):
        raise NativeAuditReportError("native_audit_inventory_invalid")
    return value


def _text(value: object, *, maximum: int = 1024) -> str:
    if (type(value) is not str or not value or len(value) > maximum
            or any(ord(char) < 32 for char in value)):
        raise NativeAuditReportError("auditwheel_report_invalid")
    try:
        value.encode("utf-8", errors="strict")
    except UnicodeError as error:
        raise NativeAuditReportError("auditwheel_report_invalid") from error
    return value


def _library_name(value: object) -> str:
    name = _text(value)
    if any(char in name for char in ("/", "\\", ":")) or name in {".", ".."}:
        raise NativeAuditReportError("auditwheel_report_invalid")
    return name


def _policy_floor(value: object) -> tuple[int, int]:
    if type(value) is not str:
        raise NativeAuditReportError("auditwheel_report_invalid")
    match = _POLICY_TAG.fullmatch(value)
    if match is None or int(match[1]) < 5:
        raise NativeAuditReportError("auditwheel_target_incompatible", f"policy={value[:128]}")
    return 2, int(match[1])


def _symbol_map(value: object) -> None:
    if type(value) is not dict or len(value) > MAX_REPORT_ITEMS:
        raise NativeAuditReportError("auditwheel_report_invalid")
    count = len(value)
    for library, symbols in value.items():
        _library_name(library)
        if type(symbols) is not list or len(symbols) > MAX_REPORT_ITEMS:
            raise NativeAuditReportError("auditwheel_report_invalid")
        count += len(symbols)
        if count > MAX_REPORT_ITEMS:
            raise NativeAuditReportError("auditwheel_report_invalid")
        for symbol in symbols:
            _text(symbol, maximum=256)
        if len(set(symbols)) != len(symbols):
            raise NativeAuditReportError("auditwheel_report_invalid")


def validate_auditwheel_report(report: object, *, filename: str, normalized: bool) -> None:
    """Validate the pinned public JSON schema before consuming any field."""
    if type(report) is not dict or type(report.get("version")) is not int:
        raise NativeAuditReportError("auditwheel_report_invalid")
    if report["version"] != 1:
        raise NativeAuditReportError("auditwheel_schema_unsupported")
    if report.get("wheel") != filename or type(report.get("wheel")) is not str:
        raise NativeAuditReportError("auditwheel_wheel_mismatch")
    if set(report) == {"version", "wheel", "error"}:
        _text(report["error"], maximum=MAX_DIAGNOSTIC_BYTES)
        raise NativeAuditReportError("auditwheel_failed", report["error"][:512])
    if report.get("pure") is True and set(report) == {"version", "wheel", "pure"}:
        return
    if set(report) != _NATIVE_FIELDS or report.get("pure") is not False:
        raise NativeAuditReportError("auditwheel_report_invalid")
    for field in ("pyfpe", "ucs2", "unsupported_isa"):
        if type(report[field]) is not bool:
            raise NativeAuditReportError("auditwheel_report_invalid")
    _text(report["overall_tag"], maximum=128)
    _text(report["sym_tag"], maximum=128)
    _symbol_map(report["versioned_symbols"])
    external = report["external_libs"]
    if type(external) is not dict or len(external) > MAX_REPORT_ITEMS:
        raise NativeAuditReportError("auditwheel_report_invalid")
    for library, location in external.items():
        _library_name(library)
        if normalized:
            if type(location) is not str or location not in {"resolved", "unresolved"}:
                raise NativeAuditReportError("auditwheel_report_invalid")
        elif location is not None:
            _text(location, maximum=4096)
    upgrades = report["policy_upgrades"]
    if type(upgrades) is not dict or len(upgrades) > 1000:
        raise NativeAuditReportError("auditwheel_report_invalid")
    for tag, constraints in upgrades.items():
        _policy_floor(tag)
        if (type(constraints) is not dict
                or not set(constraints) <= {"libs_to_eliminate", "blacklisted_symbols"}):
            raise NativeAuditReportError("auditwheel_report_invalid")
        if "libs_to_eliminate" in constraints:
            libraries = constraints["libs_to_eliminate"]
            if type(libraries) is not list or len(libraries) > MAX_REPORT_ITEMS:
                raise NativeAuditReportError("auditwheel_report_invalid")
            for library in libraries:
                _library_name(library)
            if len(set(libraries)) != len(libraries):
                raise NativeAuditReportError("auditwheel_report_invalid")
        if "blacklisted_symbols" in constraints:
            _symbol_map(constraints["blacklisted_symbols"])


def validate_audit_policy(report: dict, target: NativePackTarget) -> None:
    """Admit an already schema-validated report against its declared floor."""
    if report["pure"]:
        return
    filename = report["wheel"]
    if report["unsupported_isa"]:
        raise NativeAuditReportError("auditwheel_isa_unsupported", filename)
    if report["pyfpe"] or report["ucs2"]:
        raise NativeAuditReportError("auditwheel_python_abi_unsupported", filename)
    # Overall policy includes symbol, ISA, blacklist and external-reference
    # constraints. Symbols cover GLIBCXX/CXXABI/GCC/etc. as well as glibc;
    # substituting a handwritten GLIBC-only comparison would weaken that policy.
    try:
        overall = _policy_floor(report["overall_tag"])
        symbols = _policy_floor(report["sym_tag"])
    except NativeAuditReportError as error:
        libraries = ",".join(sorted(report["external_libs"])[:20]) or "none"
        raise NativeAuditReportError(error.code, f"{filename}; overall={report['overall_tag']}; external={libraries}") from error
    if overall < symbols:
        raise NativeAuditReportError("auditwheel_report_incoherent", filename)
    if overall > target.glibc_minimum or symbols > target.glibc_minimum:
        raise NativeAuditReportError("auditwheel_target_incompatible", f"{filename}; overall={report['overall_tag']}; symbols={report['sym_tag']}")
    target_policy = f"manylinux_2_{target.glibc_minimum[1]}_x86_64"
    constraints = report["policy_upgrades"].get(target_policy, {})
    if any(constraints.values()):
        raise NativeAuditReportError("auditwheel_target_constraints_unsatisfied", filename)
    # external_libs describes the highest-portability policy (2.5), not the
    # declared target. libexpat, for example, may be allowed by a later policy.
    # Its diagnostic inventory must not override the accepted overall policy.


def normalize_auditwheel_report(report: dict) -> dict:
    """Remove build-host locations from an already validated CLI report."""
    if report["pure"]:
        return {"version": 1, "wheel": report["wheel"], "pure": True}
    normalized = dict(report)
    normalized["versioned_symbols"] = {
        library: sorted(symbols) for library, symbols in sorted(report["versioned_symbols"].items())
    }
    normalized["external_libs"] = {
        library: "unresolved" if location is None else "resolved"
        for library, location in sorted(report["external_libs"].items())
    }
    normalized["policy_upgrades"] = {}
    for tag, constraints in sorted(report["policy_upgrades"].items()):
        item = {}
        if "libs_to_eliminate" in constraints:
            item["libs_to_eliminate"] = sorted(constraints["libs_to_eliminate"])
        if "blacklisted_symbols" in constraints:
            item["blacklisted_symbols"] = {
                library: sorted(symbols) for library, symbols in sorted(constraints["blacklisted_symbols"].items())
            }
        normalized["policy_upgrades"][tag] = item
    return normalized


def _require_linux_target(target: NativePackTarget) -> None:
    if type(target) is not NativePackTarget or target.platform != "linux":
        raise NativeAuditReportError("native_audit_linux_target_required")


def validate_audit_report(report: object, *, expected_target: NativePackTarget,
                          expected_wheels: Mapping[str, Mapping[str, object]]) -> None:
    """Validate saved evidence without importing or invoking auditwheel."""
    _require_linux_target(expected_target)
    if (not isinstance(expected_wheels, Mapping) or not expected_wheels
            or len(expected_wheels) > MAX_COLLECTION_WHEELS):
        raise NativeAuditReportError("native_audit_inventory_invalid")
    for filename, expected in expected_wheels.items():
        validate_audit_filename(filename)
        if (not isinstance(expected, Mapping) or set(expected) != {"size_bytes", "sha256"}
                or type(expected["size_bytes"]) is not int or not 0 < expected["size_bytes"] <= MAX_WHEEL_BYTES
                or type(expected["sha256"]) is not str or _HASH.fullmatch(expected["sha256"]) is None):
            raise NativeAuditReportError("native_audit_inventory_invalid")
    fields = {"format", "schema_version", "target", "target_key", "auditor", "wheels", "limitations"}
    if (type(report) is not dict or set(report) != fields or report["format"] != AUDIT_FORMAT
            or type(report["schema_version"]) is not int or report["schema_version"] != 1
            or type(report["auditor"]) is not dict
            or report["auditor"] != {"name": "auditwheel", "version": AUDITWHEEL_VERSION}
            or type(report["limitations"]) is not list or len(report["limitations"]) > 32):
        raise NativeAuditReportError("native_audit_report_invalid")
    # Explanations are bounded display data, not a compatibility decision.
    # The schema/tool-version and substantive policy gates remain independent.
    try:
        for limitation in report["limitations"]:
            _text(limitation, maximum=4096)
    except NativeAuditReportError as error:
        raise NativeAuditReportError("native_audit_report_invalid") from error
    try:
        declared = NativePackTarget.from_document(report["target"])
    except (PackTargetError, TypeError) as error:
        raise NativeAuditReportError("native_audit_report_invalid") from error
    if declared != expected_target or report["target_key"] != expected_target.sha256_key:
        raise NativeAuditReportError("native_audit_target_mismatch")
    rows = report["wheels"]
    if type(rows) is not list or len(rows) != len(expected_wheels):
        raise NativeAuditReportError("native_audit_inventory_mismatch")
    filenames = []
    for row in rows:
        if type(row) is not dict or set(row) != {"filename", "size_bytes", "sha256", "audit"}:
            raise NativeAuditReportError("native_audit_report_invalid")
        filename = validate_audit_filename(row["filename"])
        filenames.append(filename)
        expected = expected_wheels.get(filename)
        if (expected is None or type(row["size_bytes"]) is not int or type(row["sha256"]) is not str
                or {"size_bytes": row["size_bytes"], "sha256": row["sha256"]} != dict(expected)):
            raise NativeAuditReportError("native_audit_inventory_mismatch")
        validate_auditwheel_report(row["audit"], filename=filename, normalized=True)
        validate_audit_policy(row["audit"], expected_target)
    if filenames != sorted(expected_wheels):
        raise NativeAuditReportError("native_audit_inventory_mismatch")
    try:
        size = len(json.dumps(report, ensure_ascii=False, allow_nan=False).encode("utf-8"))
    except (TypeError, ValueError, UnicodeError, RecursionError) as error:
        raise NativeAuditReportError("native_audit_report_invalid") from error
    if size > MAX_AUDIT_REPORT_BYTES:
        raise NativeAuditReportError("native_audit_report_budget_exceeded")
