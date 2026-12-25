"""Source-free JSON contract owned by canonical Canvas region authoring."""

MAX_REGIONS = 100
REGION_INPUT_SCHEMA = {
    "type": "object", "additionalProperties": False,
    "required": ["name", "purpose", "shape"],
    "properties": {
        "name": {"type": "string", "minLength": 1, "maxLength": 160},
        "description": {"type": "string", "maxLength": 4000,
                        "description": "What the region is and what it is for (button, field, icon, ...)."},
        "class_label": {"type": "string", "minLength": 1, "maxLength": 80},
        "purpose": {"enum": ["element", "selection_area", "dataset_area"]},
        "shape": {"enum": ["rect", "ellipse", "polygon"]},
        "markup_type": {"type": "string", "minLength": 1, "maxLength": 80,
                        "description": "Structural kind from the active catalog; elements default to REGION, "
                                       "selection areas take the catalog's area type."},
        "box": {"type": "array", "minItems": 4, "maxItems": 4, "items": {"type": "number"},
                "description": "x, y, width, height in original source pixels; not contact-sheet coordinates."},
        "points": {"type": "array", "minItems": 3, "maxItems": 256,
                   "items": {"type": "array", "minItems": 2, "maxItems": 2, "items": {"type": "number"}}},
    },
    "oneOf": [
        {"properties": {"shape": {"enum": ["rect", "ellipse"]}}, "required": ["box"], "not": {"required": ["points"]}},
        {"properties": {"shape": {"const": "polygon"}}, "required": ["points"], "not": {"required": ["box"]}},
    ],
}
REGIONS_SCHEMA = {"type": "array", "minItems": 1, "maxItems": MAX_REGIONS, "items": REGION_INPUT_SCHEMA}
