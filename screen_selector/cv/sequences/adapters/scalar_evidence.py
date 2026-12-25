"""Schema-owned scalar observations for bounded Agent/result consumers."""

from __future__ import annotations

from collections.abc import Mapping
import json

from screen_selector.cv.temporal.output_schema import TemporalOutputSchema
from .output_presentation import sequence_output_contract_mismatches
from .output_values import temporal_payload_value, typed_temporal_output_value


def project_scalar_evidence(schema: TemporalOutputSchema | None, payload: object, *, empty: bool) -> dict:
    """Expose declared scalars only; never infer a unit or parse a preview."""
    if schema is None:
        return {"fields": [], "issue_codes": ["sequence_output_schema_unavailable"], "truncated": False}
    base = {"schema_version": schema.schema_version, "alignment": schema.alignment.value,
            "coordinate_space": schema.coordinate_space, "clock_domain": schema.clock_domain,
            "fields": [], "issue_codes": [], "truncated": False}
    if not isinstance(payload, Mapping):
        base["issue_codes"] = ["sequence_output_payload_not_mapping"]
        return base
    issues = list(sequence_output_contract_mismatches(schema, payload, observation_empty=empty))
    if issues:
        base["issue_codes"] = issues
        return base
    fields = base["fields"]
    for field in schema.fields:
        if len(fields) >= 24 or len(field.path) > 128 or len(field.unit) > 64 or len(field.role) > 64:
            base["truncated"] = True
            continue
        value, present = temporal_payload_value(payload, field.path)
        if not present or value is None:
            if field.required and not empty:
                issues.append("sequence_output_required_field_missing")
            continue
        try:
            value = typed_temporal_output_value(field, value)
        except (TypeError, ValueError):
            issues.append("sequence_output_value_type_mismatch")
            continue
        if isinstance(value, str) and len(value) > 160:
            # A clipped OCR/identity value must never masquerade as exact text.
            base["truncated"] = True
            continue
        row = {"path": field.path, "value": value,
               "value_kind": field.value_kind.value, "unit": field.unit, "role": field.role}
        if len(json.dumps({**base, "fields": [*fields, row]}, ensure_ascii=False,
                          separators=(",", ":"), allow_nan=False).encode()) > 7680:
            base["truncated"] = True
            continue
        fields.append(row)
    base["issue_codes"] = list(dict.fromkeys(issues))
    return base
