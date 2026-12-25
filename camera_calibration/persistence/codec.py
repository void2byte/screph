"""Strict bounded JSON codec; no pickle, dynamic types, or executable imports."""
from dataclasses import fields
import hashlib
import json

from camera_calibration.domain.profile import CalibrationProfile, PROFILE_SCHEMA, PROFILE_VERSION, canonical_bytes, profile_payload
from vision.calibration import CalibrationError, CalibrationResult, TargetSpec, ViewError

MAX_PROFILE_BYTES = 512_000


def _exact_fields(value, expected, label):
    if not isinstance(value, dict) or set(value) != set(expected):
        raise CalibrationError(f"Invalid {label} fields")
    return value


def _keys(contract):
    return {field.name for field in fields(contract)}


def profile_to_dict(profile: CalibrationProfile) -> dict:
    if not isinstance(profile, CalibrationProfile):
        raise CalibrationError("Expected CalibrationProfile")
    return {**profile_payload(profile), "digest": profile.digest}


def profile_from_dict(value: dict) -> CalibrationProfile:
    _exact_fields(value, ("schema", "version", "id", "revision", "name", "camera_label", "model", "image_size", "K", "D", "target", "report", "digest", "origin", "external_format", "external_version", "external_sha256"), "profile")
    if value["schema"] != PROFILE_SCHEMA or type(value["version"]) is not int or value["version"] != PROFILE_VERSION:
        raise CalibrationError("Unsupported calibration profile schema/version")
    payload = {key: val for key, val in value.items() if key != "digest"}
    if value["digest"] != hashlib.sha256(canonical_bytes(payload)).hexdigest():
        raise CalibrationError("Profile integrity digest mismatch")
    try:
        if value["origin"] == "external":
            profile_values = {key: val for key, val in value.items() if key not in ("schema", "version")}
            return CalibrationProfile(**profile_values)
        target = TargetSpec(**_exact_fields(value["target"], _keys(TargetSpec), "target"))
        report_values = dict(_exact_fields(value["report"], _keys(CalibrationResult), "report"))
        view_values = report_values["view_errors"]
        if not isinstance(view_values, list) or len(view_values) > 300:
            raise CalibrationError("Invalid view report")
        report_values["view_errors"] = tuple(ViewError(**_exact_fields(view, _keys(ViewError), "view error")) for view in view_values)
        for field in ("warnings", "training_ids", "validation_ids", "observation_digests"):
            if not isinstance(report_values[field], list):
                raise CalibrationError(f"Invalid report {field}")
        report = CalibrationResult(**report_values)
        profile_values = {key: val for key, val in value.items() if key not in ("schema", "version", "target", "report")}
        return CalibrationProfile(**profile_values, target=target, report=report)
    except (TypeError, KeyError, ValueError, OverflowError, RecursionError) as exc:
        if isinstance(exc, CalibrationError):
            raise
        raise CalibrationError("Malformed calibration profile") from exc


def encode_profile(profile: CalibrationProfile) -> bytes:
    encoded = canonical_bytes(profile_to_dict(profile))
    if len(encoded) > MAX_PROFILE_BYTES:
        raise CalibrationError("Profile exceeds size limit")
    return encoded


def _object_pairs(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise CalibrationError("Duplicate JSON profile field")
        result[key] = value
    return result


def _reject_constant(value):
    raise CalibrationError(f"Non-finite JSON constant {value}")


def decode_profile(encoded: bytes) -> CalibrationProfile:
    if not isinstance(encoded, bytes) or len(encoded) > MAX_PROFILE_BYTES:
        raise CalibrationError("Profile exceeds size limit")
    try:
        value = json.loads(encoded.decode("utf-8"), object_pairs_hook=_object_pairs, parse_constant=_reject_constant)
    except (UnicodeError, ValueError, RecursionError) as exc:
        raise CalibrationError("Invalid calibration JSON") from exc
    return profile_from_dict(value)
