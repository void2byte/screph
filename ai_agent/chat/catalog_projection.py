"""Lossless reference projection of the Custom Agent's JSON tool catalog.

Validation and native transports continue using original per-tool schemas.
Catalog references are expanded before interpreting a schema's own JSON refs.
"""
from __future__ import annotations

from collections import Counter
import json


def _json(value):
    return json.dumps(value, ensure_ascii=False, allow_nan=False, sort_keys=True,
                      separators=(",", ":"))


def compact_tool_catalog(catalog):
    counts = Counter()
    values = {}
    collision = False

    def collect(value):
        nonlocal collision
        if isinstance(value, (dict, list, tuple)):
            if isinstance(value, dict) and set(value) == {"$catalog_ref"}:
                collision = True
            key = _json(value)
            if len(key) >= 32:
                counts[key] += 1
                values[key] = value
            for child in value.values() if isinstance(value, dict) else value:
                collect(child)
        elif isinstance(value, str) and len(value) >= 64:
            key = _json(value)
            counts[key] += 1
            values[key] = value

    collect(catalog)
    if collision:
        return catalog
    shared = [key for key, count in counts.items()
              if count > 1 and (len(key) - 24) * count - len(key) - 16 > 0]
    if not shared:
        return catalog
    identities = {key: f"s{index}" for index, key in enumerate(sorted(shared))}

    def project(value, *, own_key=None):
        if isinstance(value, (dict, list, tuple, str)):
            key = _json(value)
            if key in identities and key != own_key:
                return {"$catalog_ref": identities[key]}
        if isinstance(value, dict):
            return {name: project(child) for name, child in value.items()}
        if isinstance(value, (list, tuple)):
            return [project(child) for child in value]
        return value

    projection = {
        "catalog_format": "schema_fragments.v1",
        "reference_rule": "Expand each $catalog_ref from schema_fragments before interpreting its input_schema. Original JSON Schema $ref values are scoped to that expanded per-tool schema.",
        "schema_fragments": {identities[key]: project(values[key], own_key=key)
                             for key in shared},
        "tools": project(catalog),
    }
    return projection if len(_json(projection)) < len(_json(catalog)) else catalog
