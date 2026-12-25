"""Industrial scalar evidence carried by the existing bounded CV values port.

The envelope is produced from algorithm rows, never diagnostic metrics. Domain
history is an evidence projection; consumers execute only their connected values.
"""
from __future__ import annotations

from copy import deepcopy
import math

from ..programmable.values import CVValuePayload

SCHEMA = "screph.cv.measurements.v1"
PRODUCER_CONTEXT_KEY = "_industrial_values_producer"
_UNITS = {"px", "px2", "mm", "mm2", "deg"}
_QUANTITIES = {"width", "height", "area", "perimeter", "radius", "diameter", "distance", "angle"}
_GEOMETRY_KEYS = {"bbox_px", "points_px", "center_px", "box_points_px", "world_bbox_mm",
                  "points_world_mm", "points_plane_mm", "center_mm", "box_points_mm"}


def _number(value):
    try:
        return type(value) in (int, float) and math.isfinite(value)
    except OverflowError:
        return False


def _fields(value, keys, label):
    if not isinstance(value, dict) or set(value) != set(keys):
        raise ValueError(f"Invalid {label} fields.")


def _text(value, *, empty=False):
    return isinstance(value, str) and len(value) <= 512 and (empty or bool(value))


def validate_measurement_envelope(payload):
    """Validate semantic shape after CVValuePayload has enforced safe bounds."""
    if not isinstance(payload, CVValuePayload):
        raise ValueError("A connected typed Industrial values payload is required.")
    data = payload.value
    _fields(data, {"schema", "producer", "source", "measurements", "decisions", "passed"}, "measurement envelope")
    if data["schema"] != SCHEMA:
        raise ValueError("Unsupported Industrial measurement values schema.")
    _fields(data["producer"], {"step_id", "step_type"}, "producer")
    if not _text(data["producer"]["step_id"], empty=True) or not _text(data["producer"]["step_type"]):
        raise ValueError("Invalid measurement producer identity.")
    source = data["source"]
    _fields(source, {"identity", "binding_status", "spatial"}, "source")
    identity = source["identity"]
    if not isinstance(identity, dict) or any(not _text(k) or not _text(v) for k, v in identity.items()):
        raise ValueError("Invalid measurement source identity.")
    if source["binding_status"] != ("bound" if identity else "unbound"):
        raise ValueError("Measurement source binding does not match its identity.")
    spatial = source["spatial"]
    if spatial is not None:
        from ..methods.core.spatial import CVSpatialState
        if not isinstance(spatial, dict):
            raise ValueError("Measurement spatial snapshot must be an object.")
        keys = {"base_to_current", "current_to_base", "base_shape", "current_shape",
                "spatial_generation", "content_generation"}
        _fields(spatial, keys | ({"pixel_mapping"} if "pixel_mapping" in spatial else set()), "spatial snapshot")
        for key in ("base_shape", "current_shape"):
            shape = spatial[key]
            if not isinstance(shape, list) or len(shape) not in {2, 3} or any(type(v) is not int or v <= 0 for v in shape):
                raise ValueError("Measurement spatial snapshot requires positive image dimensions.")
        for key in ("spatial_generation", "content_generation"):
            if type(spatial[key]) is not int or spatial[key] < 0:
                raise ValueError("Invalid measurement spatial generation.")
        if CVSpatialState.from_data(spatial).to_data() != spatial:
            raise ValueError("Measurement spatial snapshot must be canonical.")
    measurements, decisions = data["measurements"], data["decisions"]
    if not isinstance(measurements, list) or not isinstance(decisions, list) or len(measurements) > 10000 or len(decisions) > 10000:
        raise ValueError("Industrial values require bounded measurement and decision lists.")
    ids = {}
    for row in measurements:
        _fields(row, {"measurement_id", "kind", "object_ref", "coordinate_space", "quantities", "basis", "geometry"}, "measurement")
        if not _text(row["measurement_id"]) or row["measurement_id"] in ids or not _text(row["kind"]):
            raise ValueError("Measurement identities must be explicit and unique.")
        ids[row["measurement_id"]] = row
        _fields(row["object_ref"], {"input_port", "index"}, "object reference")
        if row["object_ref"]["input_port"] not in {"image", "contours"} or type(row["object_ref"]["index"]) is not int or row["object_ref"]["index"] < 0:
            raise ValueError("Invalid relative measurement object reference.")
        if row["coordinate_space"] not in {"current_px", "world_mm", "plane_mm"}:
            raise ValueError("Measurement coordinate space must be explicit.")
        quantities = row["quantities"]
        if not isinstance(quantities, dict) or not quantities or set(quantities) - _QUANTITIES:
            raise ValueError("Invalid measurement quantities.")
        for quantity, scalar in quantities.items():
            _fields(scalar, {"value", "unit"}, "quantity")
            allowed = {"px2", "mm2"} if quantity == "area" else {"deg"} if quantity == "angle" else {"px", "mm"}
            if not _number(scalar["value"]) or scalar["unit"] not in allowed:
                raise ValueError("Measurement quantity requires a finite number and exact dimensional unit.")
            if quantity != "angle" and scalar["value"] < 0:
                raise ValueError("Measurement lengths and areas cannot be negative.")
        basis = row["basis"]
        if not isinstance(basis, dict) or basis.get("kind") not in {"pixel_geometry", "pixel_distance", "mm_per_pixel", "world_transform", "exact_calibrated_plane"}:
            raise ValueError("Invalid measurement basis.")
        expected_space = {"world_transform": "world_mm", "exact_calibrated_plane": "plane_mm"}.get(basis["kind"], "current_px")
        if row["coordinate_space"] != expected_space:
            raise ValueError("Measurement coordinate space disagrees with its basis.")
        if any(scalar["unit"] in {"mm", "mm2"} for scalar in quantities.values()) and basis["kind"] not in {"mm_per_pixel", "world_transform", "exact_calibrated_plane"}:
            raise ValueError("Millimeter quantities require an explicit calibrated basis.")
        if basis["kind"] == "mm_per_pixel":
            _fields(basis, {"kind", "mm_per_pixel"}, "scale basis")
            if not _number(basis["mm_per_pixel"]) or basis["mm_per_pixel"] <= 0:
                raise ValueError("Measurement scale must be positive and finite.")
        elif basis["kind"] == "world_transform":
            _fields(basis, {"kind", "matrix"}, "world basis")
            matrix = basis["matrix"]
            if not isinstance(matrix, list) or len(matrix) != 3 or any(not isinstance(r, list) or len(r) != 3 or not all(_number(v) for v in r) for r in matrix):
                raise ValueError("Measurement world basis requires its finite 3x3 transform.")
        elif basis["kind"] == "exact_calibrated_plane":
            _fields(basis, {"kind", "plane_ref", "plane_frame", "object_height_mm", "raw_from_base"}, "plane basis")
            _fields(basis["plane_ref"], {"id", "revision", "digest"}, "exact plane reference")
            ref = basis["plane_ref"]
            if not _text(ref["id"]) or type(ref["revision"]) is not int or ref["revision"] < 1 or not isinstance(ref["digest"], str) or len(ref["digest"]) != 64 or any(c not in "0123456789abcdef" for c in ref["digest"]):
                raise ValueError("Invalid exact plane reference.")
            if not _text(basis["plane_frame"]) or not _number(basis["object_height_mm"]):
                raise ValueError("Invalid plane frame or object height.")
            from vision.calibration.mapping import PixelMapping
            if PixelMapping.from_data(basis["raw_from_base"]).to_data() != basis["raw_from_base"]:
                raise ValueError("Invalid raw-pixel origin mapping.")
        else:
            _fields(basis, {"kind"}, "pixel basis")
        if not isinstance(row["geometry"], dict) or set(row["geometry"]) - _GEOMETRY_KEYS:
            raise ValueError("Invalid measurement geometry evidence.")
    decision_ids = set()
    for row in decisions:
        _fields(row, {"decision_id", "kind", "measurement_id", "quantity", "unit", "value", "passed", "spec"}, "decision")
        if not _text(row["decision_id"]) or row["decision_id"] in decision_ids or type(row["passed"]) is not bool or not _number(row["value"]):
            raise ValueError("Invalid decision identity, value or outcome.")
        decision_ids.add(row["decision_id"])
        if row["kind"] == "nominal_tolerance":
            if row["measurement_id"] not in ids or row["quantity"] not in _QUANTITIES or row["unit"] not in _UNITS:
                raise ValueError("Tolerance decision must reference an envelope measurement.")
            measurement = ids[row["measurement_id"]]
            if measurement["quantities"].get(row["quantity"]) != {"value": row["value"], "unit": row["unit"]}:
                raise ValueError("Tolerance decision disagrees with its measurement.")
            _fields(row["spec"], {"nominal", "tolerance_minus", "tolerance_plus"}, "tolerance specification")
            spec = row["spec"]
            if not all(_number(v) for v in spec.values()) or spec["tolerance_minus"] < 0 or spec["tolerance_plus"] < 0:
                raise ValueError("Invalid tolerance specification.")
            expected = spec["nominal"] - spec["tolerance_minus"] <= row["value"] <= spec["nominal"] + spec["tolerance_plus"]
        elif row["kind"] == "reference_diff":
            if row["measurement_id"] != "" or row["quantity"] != "changed_area" or row["unit"] != "px2":
                raise ValueError("Reference difference decisions describe changed pixel area.")
            _fields(row["spec"], {"maximum", "reference_ref", "reference_hash", "diff_threshold"}, "reference decision specification")
            spec = row["spec"]
            if not _number(spec["maximum"]) or spec["maximum"] < 0 or not _text(spec["reference_ref"]) or not _text(spec["reference_hash"]) or type(spec["diff_threshold"]) is not int or not 0 <= spec["diff_threshold"] <= 255:
                raise ValueError("Invalid reference difference specification.")
            expected = row["value"] <= spec["maximum"]
        else:
            raise ValueError("Unsupported Industrial decision kind.")
        if row["passed"] != expected:
            raise ValueError("Decision outcome disagrees with its specification.")
    expected_passed = all(row["passed"] for row in decisions) if decisions else None
    if type(data["passed"]) is not type(expected_passed) or data["passed"] != expected_passed:
        raise ValueError("Aggregate Industrial decision outcome is invalid.")
    return deepcopy(data)


def _source_identity(state):
    from ..methods.core.spatial import normalize_source_identity
    data = dict(state.get("data") or {})
    identity = dict(normalize_source_identity(data))
    if not identity:
        source = dict(dict(data.get("industrial") or {}).get("source") or {})
        identity = {key: str(source[key]) for key in ("source_ref", "content_hash") if source.get(key)}
    return identity


def envelope_from_state(state, step_type):
    from ..methods.core.spatial import ensure_spatial_state
    data = dict(state.get("data") or {})
    producer = dict(data.get(PRODUCER_CONTEXT_KEY) or {"step_id": "", "step_type": step_type})
    identity = _source_identity(state)
    spatial = ensure_spatial_state(data, base_image=state.get("base_img"), current_image=state.get("img"))
    return {"schema": SCHEMA, "producer": producer,
            "source": {"identity": identity, "binding_status": "bound" if identity else "unbound",
                       "spatial": spatial.to_data() if spatial.base_shape and spatial.current_shape else None},
            "measurements": [], "decisions": [], "passed": None}


def connected_envelope(state):
    envelope = validate_measurement_envelope(state.get("values"))
    current_identity = _source_identity(state)
    if envelope["source"]["identity"] != current_identity:
        raise ValueError("Connected measurement values belong to another or unbound source.")
    return envelope


def _scope(envelope):
    return envelope["producer"]["step_id"] or envelope["producer"]["step_type"]


def measurement_result(state, rows, *, step_type, units, metrics, current_to_world=None):
    from ..methods.core.types import CVResult, CVResultStatus
    envelope = envelope_from_state(state, step_type)
    evidence_rows = []
    for ordinal, original in enumerate(rows):
        row = deepcopy(original)
        kind = row["kind"]
        index = int(row.get("contour_index", ordinal))
        row["measurement_id"] = f"{_scope(envelope)}:{kind}:{index}"
        quantities = {}
        for name in sorted(_QUANTITIES):
            unit = "deg" if name == "angle" else ("mm2" if units == "mm" else "px2") if name == "area" else units
            key = f"{name}_{unit}"
            legacy_key = f"{name}_{units}"
            if key in row or legacy_key in row:
                value = row.get(key, row.get(legacy_key))
                if name == "angle" and units == "mm" and "angle_world_deg" in row:
                    value = row["angle_world_deg"]
                quantities[name] = {"value": value, "unit": unit}
            elif name == kind and "value" in row:
                quantities[name] = {"value": row["value"], "unit": row["unit"]}
        basis_kind = row.get("measurement_basis", "pixel_geometry")
        if units == "px":
            basis_kind = "pixel_distance" if kind == "distance" else "pixel_geometry"
        basis = {"kind": basis_kind}
        if basis_kind == "mm_per_pixel":
            basis["mm_per_pixel"] = row["mm_per_pixel"]
        elif basis_kind == "world_transform":
            matrix = row.get("measurement_transform", current_to_world)
            if hasattr(matrix, "tolist"):
                matrix = matrix.tolist()
            basis["matrix"] = matrix
        elif basis_kind == "exact_calibrated_plane":
            basis.update({key: row[key] for key in ("plane_ref", "plane_frame", "object_height_mm", "raw_from_base")})
        envelope["measurements"].append({
            "measurement_id": row["measurement_id"], "kind": kind,
            "object_ref": {"input_port": "contours" if kind in {"contour", "circle", "rotated_rect"} else "image", "index": index},
            "coordinate_space": {"world_transform": "world_mm", "exact_calibrated_plane": "plane_mm"}.get(basis_kind, "current_px"),
            "quantities": quantities, "basis": basis,
            "geometry": {key: deepcopy(row[key]) for key in _GEOMETRY_KEYS
                         if key in row and not (basis_kind.startswith("pixel_") and key.endswith("_mm"))},
        })
        evidence_rows.append(row)
    payload = CVValuePayload(envelope)
    validate_measurement_envelope(payload)
    industrial = deepcopy(dict(dict(state.get("data") or {}).get("industrial") or {}))
    industrial["measurements"] = list(industrial.get("measurements") or []) + evidence_rows
    return CVResult(values=payload, data={"industrial": industrial}, metrics=metrics,
                    status=CVResultStatus.OK, preserve_derived_payloads=True)


def payload_with_decisions(envelope, decisions):
    updated = deepcopy(envelope)
    updated["decisions"] = list(updated["decisions"]) + decisions
    updated["passed"] = all(row["passed"] for row in updated["decisions"])
    payload = CVValuePayload(updated)
    validate_measurement_envelope(payload)
    return payload


def validate_encoded_output_values(outputs):
    if not isinstance(outputs, dict):
        raise ValueError("Industrial outputs must be an object.")
    for output in outputs.values():
        if isinstance(output, dict) and "values" in output:
            payload = CVValuePayload.from_data(output["values"])
            if isinstance(payload.value, dict) and payload.value.get("schema") == SCHEMA:
                validate_measurement_envelope(payload)


def measurement_table(payload):
    """Bounded inspection projection; scalars/units remain the owner's data."""
    envelope = validate_measurement_envelope(payload)
    latest = {(row["measurement_id"], row["quantity"]): row for row in envelope["decisions"]}
    rows = []
    total = 0
    for measurement in envelope["measurements"]:
        for quantity, scalar in measurement["quantities"].items():
            total += 1
            if len(rows) >= 200:
                continue
            decision = latest.get((measurement["measurement_id"], quantity))
            rows.append({"measurement_id": measurement["measurement_id"], "quantity": quantity,
                         "value": str(scalar["value"]), "unit": scalar["unit"],
                         "basis": measurement["basis"]["kind"],
                         "passed": str(decision["passed"]) if decision is not None else ""})
    for decision in envelope["decisions"]:
        if decision["kind"] == "reference_diff":
            total += 1
            if len(rows) < 200:
                rows.append({"measurement_id": decision["decision_id"], "quantity": decision["quantity"],
                             "value": str(decision["value"]), "unit": decision["unit"],
                             "basis": "reference_diff", "passed": str(decision["passed"])})
    return {"title": "Measurements", "columns": ["measurement_id", "quantity", "value", "unit", "basis", "passed"],
            "rows": rows, "total_rows": total}
