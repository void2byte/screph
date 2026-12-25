"""Data-only shared controls for a recipe's existing native steps."""

from __future__ import annotations

from dataclasses import dataclass
import math
import re
from typing import Any, Mapping

_KEY = re.compile(r"^[a-z][a-z0-9_.:-]*$")


@dataclass(frozen=True, slots=True)
class RecipeParameterBinding:
    step_id: str
    parameter: str

    def __post_init__(self) -> None:
        for value in (self.step_id, self.parameter):
            if not isinstance(value, str) or not _KEY.fullmatch(value):
                raise ValueError(
                    "Recipe parameter binding requires stable step/parameter IDs."
                )

    def to_dict(self) -> dict:
        return {"step_id": self.step_id, "parameter": self.parameter}

    @classmethod
    def from_dict(cls, data: Mapping) -> "RecipeParameterBinding":
        _fields(data, {"step_id", "parameter"})
        return cls(data["step_id"], data["parameter"])


@dataclass(frozen=True, slots=True)
class RecipeParameter:
    key: str
    label: str
    kind: str
    default: Any
    bindings: tuple[RecipeParameterBinding, ...]
    minimum: float | None = None
    maximum: float | None = None
    choices: tuple[Any, ...] = ()
    description: str = ""
    less_equal: str = ""

    def __post_init__(self) -> None:
        if not isinstance(self.key, str) or not _KEY.fullmatch(self.key):
            raise ValueError("Invalid recipe parameter ID.")
        if not isinstance(self.label, str) or not self.label.strip():
            raise ValueError("Recipe parameter requires a label.")
        if self.kind not in {"int", "float", "bool", "choice"}:
            raise ValueError("Unsupported recipe parameter kind.")
        if not self.bindings or len(self.bindings) > 32:
            raise ValueError("Recipe parameter requires 1–32 bindings.")
        if any(not isinstance(item, RecipeParameterBinding) for item in self.bindings):
            raise ValueError("Invalid recipe parameter bindings.")
        if not isinstance(self.description, str) or not isinstance(
            self.less_equal, str
        ):
            raise ValueError("Recipe parameter text must be a string.")
        for bound in (self.minimum, self.maximum):
            if bound is not None and (
                type(bound) not in (int, float)
                or (type(bound) is float and not math.isfinite(bound))
            ):
                raise ValueError("Recipe parameter bounds must be finite numbers.")
        if (
            self.minimum is not None
            and self.maximum is not None
            and self.minimum > self.maximum
        ):
            raise ValueError("Recipe parameter bounds are reversed.")
        if self.kind == "choice":
            if not self.choices or len(self.choices) > 32:
                raise ValueError("Recipe choice requires 1–32 values.")
            for value in self.choices:
                if type(value) not in (str, int, float, bool) or (
                    type(value) is float and not math.isfinite(value)
                ):
                    raise ValueError("Recipe choices must be finite scalar values.")
        self.validate(self.default)

    def validate(self, value: Any) -> Any:
        valid = (
            (self.kind == "int" and type(value) is int)
            or (self.kind == "float" and type(value) in (int, float))
            or (self.kind == "bool" and type(value) is bool)
            or (
                self.kind == "choice"
                and any(
                    type(value) is type(item) and value == item for item in self.choices
                )
            )
        )
        if not valid:
            raise ValueError(f"Invalid value for recipe parameter {self.key!r}.")
        if type(value) in (int, float):
            if type(value) is float and not math.isfinite(value):
                raise ValueError(f"Recipe parameter {self.key!r} must be finite.")
            if self.minimum is not None and value < self.minimum:
                raise ValueError(f"Recipe parameter {self.key!r} is below its minimum.")
            if self.maximum is not None and value > self.maximum:
                raise ValueError(f"Recipe parameter {self.key!r} exceeds its maximum.")
        return float(value) if self.kind == "float" else value

    def to_dict(self) -> dict:
        return {
            "key": self.key,
            "label": self.label,
            "kind": self.kind,
            "default": self.default,
            "bindings": [item.to_dict() for item in self.bindings],
            "minimum": self.minimum,
            "maximum": self.maximum,
            "choices": list(self.choices),
            "description": self.description,
            "less_equal": self.less_equal,
        }

    @classmethod
    def from_dict(cls, data: Mapping) -> "RecipeParameter":
        _fields(
            data,
            {
                "key",
                "label",
                "kind",
                "default",
                "bindings",
                "minimum",
                "maximum",
                "choices",
                "description",
                "less_equal",
            },
        )
        if not isinstance(data.get("bindings"), list) or not isinstance(
            data.get("choices", []), list
        ):
            raise ValueError("Recipe bindings and choices must be arrays.")
        return cls(
            key=data["key"],
            label=data["label"],
            kind=data["kind"],
            default=data["default"],
            bindings=tuple(
                RecipeParameterBinding.from_dict(item) for item in data["bindings"]
            ),
            minimum=data.get("minimum"),
            maximum=data.get("maximum"),
            choices=tuple(data.get("choices", [])),
            description=data.get("description", ""),
            less_equal=data.get("less_equal", ""),
        )


def validate_parameter_definitions(parameters: tuple[RecipeParameter, ...]) -> None:
    if len(parameters) > 32:
        raise ValueError("A recipe supports at most 32 shared parameters.")
    keys: set[str] = set()
    targets: set[tuple[str, str]] = set()
    for parameter in parameters:
        if not isinstance(parameter, RecipeParameter) or parameter.key in keys:
            raise ValueError("Recipe parameter IDs must be unique.")
        keys.add(parameter.key)
        for binding in parameter.bindings:
            target = (binding.step_id, binding.parameter)
            if target in targets:
                raise ValueError(
                    "Two recipe controls cannot write the same step parameter."
                )
            targets.add(target)
    for parameter in parameters:
        if parameter.less_equal and (
            parameter.less_equal not in keys or parameter.less_equal == parameter.key
        ):
            raise ValueError(
                "Recipe parameter comparison must reference another control."
            )
    parameter_values(parameters, {})


def parameter_values(
    parameters: tuple[RecipeParameter, ...], values: Mapping[str, Any] | None
) -> dict[str, Any]:
    if values is not None and not isinstance(values, Mapping):
        raise ValueError("Recipe parameters must be an object.")
    values = dict(values or {})
    unknown = set(values) - {item.key for item in parameters}
    if unknown:
        raise ValueError(f"Unknown recipe parameters: {sorted(unknown, key=str)!r}.")
    result = {
        item.key: item.validate(values.get(item.key, item.default))
        for item in parameters
    }
    for item in parameters:
        if item.less_equal:
            left, right = result[item.key], result[item.less_equal]
            if (
                type(left) not in (int, float)
                or type(right) not in (int, float)
                or left > right
            ):
                raise ValueError(f"{item.key} must not exceed {item.less_equal}.")
    return result


def _fields(data: Mapping, allowed: set[str]) -> None:
    if not isinstance(data, Mapping) or set(data) - allowed:
        raise ValueError("Unknown or invalid recipe parameter fields.")
