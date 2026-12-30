"""Closed, non-executable condition language for CV graph data.

Predicates consume typed payloads, never Python truthiness or expressions.
An absent input or an invalid comparison is an error, not a false decision.
"""
from __future__ import annotations

import math
import operator
from collections.abc import Mapping

import numpy as np

from ...programmable.value_paths import pointer_tokens, scalar_at_path
from ...methods.core.schema import Choice, ParamDef
from .data_operation_contracts import DATA_OPERATIONS, MASK_OPERATIONS, VALUE_TYPES, validate_data_operation_params


CONDITIONAL_KINDS = {
    "if_image": "image", "if_mask": "mask", "if_contours": "contours",
    "if_detections": "detections", "if_elements": "elements",
    "if_text": "text", "if_values": "values",
}
PREDICATE_KINDS = {
    "condition_mask": "mask", "condition_contours": "contours",
    "condition_detections": "detections", "condition_elements": "elements",
    "condition_text": "text", "condition_value": "values",
}
COMPARISONS = {"eq": operator.eq, "ne": operator.ne, "lt": operator.lt,
               "le": operator.le, "gt": operator.gt, "ge": operator.ge}
TEXT_OPERATORS = ("contains", "equals", "starts_with", "nonempty")
LOGIC_OPERATORS = ("and", "or", "xor", "not")


def control_defaults(node_type: str) -> dict | None:
    if node_type in DATA_OPERATIONS:
        return dict(DATA_OPERATIONS[node_type])
    if node_type == "condition_mask":
        return {"operator": "ge", "threshold": 1.0}
    if node_type in {"condition_contours", "condition_detections", "condition_elements"}:
        return {"operator": "ge", "threshold": 1}
    if node_type == "condition_text":
        return {"operator": "nonempty", "text": "", "ignore_case": True}
    if node_type == "condition_value":
        return {"path": "", "operator": "ge", "expected": 0.0}
    if node_type == "logic_boolean":
        return {"operator": "and"}
    if node_type == "const_bool":
        return {"value": False}
    if node_type in CONDITIONAL_KINDS:
        return {}
    return None


def control_parameters(node_type: str) -> tuple[ParamDef, ...]:
    """Describe the fields validated here, including graph-only operations."""
    defaults = control_defaults(node_type)
    if not defaults:
        return ()

    def field(name, kind, **metadata):
        return ParamDef(name, name, kind, defaults[name], **metadata)

    def choice(name, options):
        return field(name, "choice", choices=tuple(Choice(key, key) for key in options))

    if node_type == "const_bool":
        return (field("value", "bool"),)
    if node_type == "logic_boolean":
        return (choice("operator", LOGIC_OPERATORS),)
    if node_type == "place_roi_masks":
        return (field("mask_key", "str", help="Key of the mask output in the ROI definition."),)
    if node_type == "mask_combine":
        return (choice("operation", MASK_OPERATIONS),)
    if node_type == "image_blend":
        return (field("percent_b", "float", min_value=0, max_value=100, suffix="%"),)
    if node_type == "condition_text":
        return (choice("operator", TEXT_OPERATORS), field("text", "str"), field("ignore_case", "bool"))
    if node_type in {"extract_value", "condition_value"}:
        path = field("path", "str", help="JSON Pointer, e.g. /scores/0. Use an empty path for the root.")
        if node_type == "extract_value":
            return (path, choice("value_type", VALUE_TYPES))
        return (path, choice("operator", COMPARISONS),
                field("expected", "json", help="Use eq or ne for text, boolean or null. Ordering requires numbers."))
    threshold = (field("threshold", "float", min_value=0, max_value=100, suffix="%")
                 if node_type == "condition_mask" else field("threshold", "int", min_value=0, max_value=2**31 - 1))
    return (choice("operator", COMPARISONS), threshold)


def _number(value: object) -> bool:
    try:
        return type(value) in (int, float) and math.isfinite(value)
    except OverflowError:
        return False


def validate_control_params(node_type: str, params: Mapping) -> None:
    if node_type in DATA_OPERATIONS:
        validate_data_operation_params(node_type, params)
        return
    defaults = control_defaults(node_type)
    if defaults is None:
        return
    unknown = set(params) - set(defaults)
    if unknown:
        raise ValueError("Unknown control parameters: " + ", ".join(sorted(unknown)))
    values = {**defaults, **params}
    if node_type == "const_bool":
        if type(values["value"]) is not bool:
            raise ValueError("Boolean constant must be true or false.")
    elif node_type == "logic_boolean":
        if values["operator"] not in LOGIC_OPERATORS:
            raise ValueError("Choose AND, OR, XOR or NOT.")
    elif node_type == "condition_text":
        if values["operator"] not in TEXT_OPERATORS:
            raise ValueError("Unknown text comparison.")
        if not isinstance(values["text"], str) or len(values["text"]) > 4096:
            raise ValueError("Comparison text must contain at most 4096 characters.")
        if type(values["ignore_case"]) is not bool:
            raise ValueError("Ignore case must be true or false.")
        if values["operator"] != "nonempty" and not values["text"]:
            raise ValueError("Enter comparison text or choose the nonempty check.")
    elif node_type in PREDICATE_KINDS:
        if values["operator"] not in COMPARISONS:
            raise ValueError("Unknown comparison operator.")
        if node_type == "condition_value":
            pointer_tokens(values["path"])
            expected = values["expected"]
            if expected is not None and type(expected) not in (bool, int, float, str):
                raise ValueError("Compare a scalar number, text, boolean or null value.")
            if type(expected) in (int, float) and not _number(expected):
                raise ValueError("Comparison number must be finite.")
            if values["operator"] not in {"eq", "ne"} and not _number(expected):
                raise ValueError("Ordering comparisons require a number.")
        else:
            threshold = values["threshold"]
            if not _number(threshold) or threshold < 0:
                raise ValueError("Threshold must be a finite non-negative number.")
            if node_type == "condition_mask":
                if threshold > 100:
                    raise ValueError("Mask coverage is measured from 0 to 100 percent.")
            elif type(threshold) is not int or threshold > 2**31 - 1:
                raise ValueError("Object count must be an integer from 0 to 2147483647.")


def _compare(actual: object, expected: object, operation: str) -> bool:
    if operation in {"eq", "ne"}:
        same_type = type(actual) is type(expected) or (_number(actual) and _number(expected))
        equal = same_type and actual == expected
        return bool(equal if operation == "eq" else not equal)
    if not _number(actual) or not _number(expected):
        raise ValueError("Ordering comparisons require finite numbers on both sides.")
    return bool(COMPARISONS[operation](actual, expected))


def _count_items(value: object, kind: str) -> int:
    if isinstance(value, (list, tuple)):
        return len(value)
    if isinstance(value, dict):
        for key in (kind, "items"):
            if isinstance(value.get(key), (list, tuple)):
                return len(value[key])
    raise ValueError(f"{kind} count requires an item collection, not a summary or arbitrary mapping.")


def evaluate_predicate(node_type: str, params: Mapping, inputs: Mapping) -> tuple[bool, object]:
    """Return the decision and observed scalar for inspection/persistence."""
    validate_control_params(node_type, params)
    values = {**(control_defaults(node_type) or {}), **params}
    if node_type == "logic_boolean":
        a = inputs.get("a")
        b = inputs.get("b")
        operation = values["operator"]
        if type(a) is not bool or (operation != "not" and type(b) is not bool):
            raise ValueError("Logical inputs must contain boolean results.")
        result = {"and": lambda: a and b, "or": lambda: a or b,
                  "xor": lambda: a != b, "not": lambda: not a}[operation]()
        return bool(result), bool(result)
    kind = PREDICATE_KINDS[node_type]
    payload = inputs.get(kind)
    if payload is None:
        raise ValueError(f'Required "{kind}" result is absent.')
    if node_type == "condition_mask":
        if not isinstance(payload, np.ndarray) or payload.ndim != 2 or not payload.size:
            raise ValueError("Mask condition requires a nonempty two-dimensional mask.")
        if payload.dtype.kind not in "buif" or not np.isfinite(payload).all():
            raise ValueError("Mask condition requires finite numeric or boolean pixels.")
        actual = float(np.count_nonzero(payload > 0) * 100.0 / payload.size)
    elif node_type == "condition_text":
        if not isinstance(payload, str):
            raise ValueError("Text condition requires a text result.")
        operation = values["operator"]
        actual = payload
        if operation == "nonempty":
            return bool(actual.strip()), actual
        expected = values["text"]
        if values["ignore_case"]:
            actual, expected = actual.casefold(), expected.casefold()
        matched = {"contains": lambda: expected in actual,
                   "equals": lambda: actual == expected,
                   "starts_with": lambda: actual.startswith(expected)}[operation]()
        return bool(matched), payload
    elif node_type == "condition_value":
        actual = scalar_at_path(payload, values["path"])
    else:
        actual = _count_items(payload, kind)
    expected = values["expected"] if node_type == "condition_value" else values["threshold"]
    return _compare(actual, expected, values["operator"]), actual
