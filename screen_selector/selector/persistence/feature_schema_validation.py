from __future__ import annotations

import json
from functools import lru_cache
from pathlib import Path
from typing import Any, Dict, Iterable

from jsonschema import Draft202012Validator
from referencing import Registry, Resource


SUPPORTED_FEATURE_SCHEMAS = {
    "0.2.0": "screph-feature-0.2.0.schema.json",
}
_FEATURE_SCHEMA_RESOURCES = (
    "screph-feature-0.1.0.schema.json",
    "screph-feature-0.2.0.schema.json",
)


@lru_cache(maxsize=None)
def feature_schema_validator(schema_version: str = "0.2.0") -> Draft202012Validator:
    version = str(schema_version or "").strip()
    resource_name = SUPPORTED_FEATURE_SCHEMAS.get(version)
    if resource_name is None:
        raise ValueError(f"Unsupported feature schema_version: {version!r}.")
    schemas_dir = Path(__file__).resolve().parents[3] / "schemas"
    schema_path = schemas_dir / resource_name
    schema = json.loads(schema_path.read_text(encoding="utf-8"))
    registry = Registry()
    for schema_name in (
        *_FEATURE_SCHEMA_RESOURCES,
        "screph-project-0.2.0.schema.json",
        "screph-project-0.3.0.schema.json",
    ):
        referenced_schema = json.loads(
            (schemas_dir / schema_name).read_text(encoding="utf-8")
        )
        registry = registry.with_resource(
            str(referenced_schema["$id"]),
            Resource.from_contents(referenced_schema),
        )
    return Draft202012Validator(schema, registry=registry)


def validate_feature_payloads_schema(
    payload: Dict[str, Any],
    *,
    limit_per_feature: int = 10,
    feature_schema_version: str | None = None,
) -> list[Dict[str, Any]]:
    selected_version = str(feature_schema_version or "").strip()
    if not selected_version:
        selected_version = str(
            payload.get("feature_schema_version") or ""
        ).strip() or "0.2.0"
    schema_errors: list[Dict[str, Any]] = []
    for feature_index, feature in enumerate(list(payload.get("image_features") or [])):
        if not isinstance(feature, dict):
            schema_errors.append(
                {
                    "kind": "feature_schema",
                    "owner": f"image_features[{feature_index}]",
                    "path": f"image_features[{feature_index}]",
                    "error": "Feature payload must be an object",
                }
            )
            continue
        feature_id = str(feature.get("id") or feature_index)
        try:
            validation_errors = sorted(
                feature_schema_validator(selected_version).iter_errors(feature),
                key=lambda error: tuple(str(part) for part in error.path),
            )
        except Exception as exc:
            schema_errors.append(
                {
                    "kind": "feature_schema",
                    "owner": f"image_features[{feature_id}]",
                    "path": f"image_features[{feature_index}]",
                    "feature_id": feature_id,
                    "error": str(exc),
                }
            )
            continue

        for error in validation_errors[:limit_per_feature]:
            error_path = _schema_error_path(error.path)
            schema_errors.append(
                {
                    "kind": "feature_schema",
                    "owner": f"image_features[{feature_id}]",
                    "path": (
                        f"image_features[{feature_index}]"
                        + (f".{error_path}" if error_path else "")
                    ),
                    "feature_id": feature_id,
                    "error": str(error.message or error),
                }
            )
        omitted_count = len(validation_errors) - limit_per_feature
        if omitted_count > 0:
            schema_errors.append(
                {
                    "kind": "feature_schema",
                    "owner": f"image_features[{feature_id}]",
                    "path": f"image_features[{feature_index}]",
                    "feature_id": feature_id,
                    "error": f"{omitted_count} schema errors omitted",
                    "omitted_count": omitted_count,
                }
            )
    return schema_errors


def _schema_error_path(path: Iterable[Any]) -> str:
    parts = []
    for part in path:
        if isinstance(part, int):
            if parts:
                parts[-1] = f"{parts[-1]}[{part}]"
            else:
                parts.append(f"[{part}]")
        else:
            parts.append(str(part))
    return ".".join(parts)
