"""Finite schemas for domain reads and confirmed parameter changes.

The adapters retain authority and data projection. Settings changes require
exact revisions and previews; no arbitrary method evaluation is exposed here.
"""

from __future__ import annotations

from copy import deepcopy
from screen_selector.cv.practice.catalog import GUIDE_IDS
from vision.cv_algorithms.layout_regions import layout_rules_definitions

EMPTY_INPUT = {"type": "object", "properties": {}, "additionalProperties": False}
_SCHEMAS = {
    kind: EMPTY_INPUT
    for kind in (
        "cv.explain_current_state",
        "cv.explain_method",
        "cv.explain_pipeline",
        "cv.explain_graph_validation",
        "capture.explain_state",
        "capture.summarize_timeline_selection",
    )
}
CONFIRMED_DOMAIN_TOOLS = frozenset({
    "cv.apply_param_patch", "cv.open_practice", "settings.set_non_secret_value",
    "settings.reset_value_to_default", "settings.patch_values",
})
NAVIGATION_DOMAIN_TOOLS = frozenset({"settings.open_page"})
_SCHEMAS["cv.open_practice"] = {
    "type": "object", "additionalProperties": False, "required": ["guide_id"],
    "properties": {"guide_id": {"type": "string", "enum": list(GUIDE_IDS)}},
}
_SCHEMAS["cv.apply_param_patch"] = {
    "type": "object",
    "$defs": layout_rules_definitions(),
    "additionalProperties": False,
    "required": ["patch"],
    "properties": {
        "mode": {"type": "string", "minLength": 1, "maxLength": 96},
        "expected_revision": {"type": "string", "pattern": "^[a-f0-9]{64}$"},
        "patch": {
            "type": "object",
            "minProperties": 1,
            "maxProperties": 32,
            "propertyNames": {"pattern": "^[A-Za-z][A-Za-z0-9_]{0,79}$"},
            "properties": {"rules": {"$ref": "#/$defs/layout_rules"}},
            "additionalProperties": {
                "type": ["number", "boolean", "string", "array"],
                "maxLength": 512,
                "maxItems": 32,
                "items": {"type": ["number", "boolean", "string"], "maxLength": 512},
            },
        },
    },
}
_SCHEMAS["llm.explain_role_selection"] = {
    "type": "object",
    "additionalProperties": False,
    "properties": {"role": {"type": "string", "minLength": 1, "maxLength": 64}},
}
_SCHEMAS["settings.search_pages"] = {
    "type": "object",
    "additionalProperties": False,
    "required": ["query"],
    "properties": {
        "query": {"type": "string", "minLength": 1, "maxLength": 200},
        "limit": {"type": "integer", "minimum": 1, "maximum": 25},
    },
}

_KEY = {"type": "string", "minLength": 1, "maxLength": 200}
_REVISION = {"type": "string", "pattern": "^[a-f0-9]{64}$"}
_JSON_VALUE = {
    "type": ["null", "boolean", "number", "string", "array", "object"],
    "maxLength": 65536, "maxItems": 1000, "maxProperties": 1000,
}
_SCHEMAS.update({
    "gui.explain_current_page": EMPTY_INPUT,
    "settings.explain_registry": EMPTY_INPUT,
    "settings.list_pages": EMPTY_INPUT,
    "i18n.explain_language_state": EMPTY_INPUT,
    "docs.explain_current_page": EMPTY_INPUT,
    "voice.explain_state": EMPTY_INPUT,
    "runtime_dependency.explain_status": {
        "type": "object", "additionalProperties": False,
        "properties": {"component_id": {"type": "string", "minLength": 1, "maxLength": 96}},
    },
    "docs.search": {
        "type": "object", "additionalProperties": False, "required": ["query"],
        "properties": {"query": {"type": "string", "minLength": 1, "maxLength": 200}},
    },
    "docs.summarize_page": {
        "type": "object", "additionalProperties": False, "required": ["doc_id"],
        "properties": {"doc_id": {"type": "string", "minLength": 1, "maxLength": 200}},
    },
    "settings.explain_key": {
        "type": "object", "additionalProperties": False, "required": ["key"],
        "properties": {"key": _KEY},
    },
    "settings.explain_issue": {
        "type": "object", "additionalProperties": False,
        "properties": {"key": _KEY, "owner": _KEY, "severity": {"type": "string", "maxLength": 32}},
    },
    "settings.list_values": {
        "type": "object", "additionalProperties": False,
        "properties": {
            "offset": {"type": "integer", "minimum": 0},
            "limit": {"type": "integer", "minimum": 1, "maximum": 100},
            "query": {"type": "string", "maxLength": 200},
            "owner": {"type": "string", "maxLength": 96},
        },
    },
    "settings.read_value": {
        "type": "object", "additionalProperties": False, "required": ["key"],
        "properties": {"key": _KEY},
    },
    "settings.open_page": {
        "type": "object", "additionalProperties": False,
        "anyOf": [{"required": ["page"]}, {"required": ["query"]}],
        "properties": {"page": {"type": ["string", "integer"], "maxLength": 200, "minimum": 0},
                       "query": {"type": "string", "minLength": 1, "maxLength": 256},
                       "component_id": {"type": "string", "maxLength": 96}},
    },
    "settings.set_non_secret_value": {
        "type": "object", "additionalProperties": False,
        "required": ["key", "value", "expected_revision"],
        "properties": {"key": _KEY, "value": _JSON_VALUE, "expected_revision": _REVISION},
    },
    "settings.reset_value_to_default": {
        "type": "object", "additionalProperties": False,
        "required": ["key", "expected_revision"],
        "properties": {"key": _KEY, "expected_revision": _REVISION},
    },
    "settings.patch_values": {
        "type": "object", "additionalProperties": False,
        "required": ["patch", "expected_revisions"],
        "properties": {
            "patch": {"type": "object", "minProperties": 1, "maxProperties": 32,
                      "propertyNames": _KEY, "additionalProperties": _JSON_VALUE},
            "expected_revisions": {"type": "object", "minProperties": 1, "maxProperties": 32,
                                   "propertyNames": _KEY, "additionalProperties": _REVISION},
        },
    },
})


def domain_input_schema(kind: str):
    return deepcopy(_SCHEMAS.get(kind))
