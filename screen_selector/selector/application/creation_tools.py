"""Canonical creation-tool semantics shared by the selector UI and runtime."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from enum import Enum

from screen_selector.shared.enums import InteractionMode


SHAPE_POINT = "point"
SHAPE_RECT = "rect"
SHAPE_ELLIPSE = "ellipse"
SHAPE_POLYGON = "polygon"
SHAPE_PATH = "path"
SHAPE_MAGNETIC_PATH = "magnetic_path"

REGION_SHAPES: tuple[str, ...] = (
    SHAPE_RECT,
    SHAPE_ELLIPSE,
    SHAPE_POLYGON,
    SHAPE_PATH,
    SHAPE_MAGNETIC_PATH,
)


class CreationIntent(str, Enum):
    ELEMENT = "element"
    SELECTION_AREA = "selection_area"
    DATASET_AREA = "dataset_area"
    ROI_DATASET_AREA = "roi_dataset_area"
    FEATURE_PIXEL = "feature_pixel"
    FEATURE_REGION = "feature_region"
    FEATURE_PATTERN = "feature_pattern"
    FEATURE_REGION_GRID = "feature_region_grid"
    FEATURE_TARGET = "feature_target"


@dataclass(frozen=True, slots=True)
class CreationIntentDescriptor:
    intent: CreationIntent
    purpose: str
    feature_kind: str
    allowed_shapes: tuple[str, ...]
    default_shape: str

    @property
    def is_feature(self) -> bool:
        return bool(self.feature_kind)


@dataclass(frozen=True, slots=True)
class CreationSpec:
    intent: CreationIntent
    shape: str

    def __post_init__(self) -> None:
        intent = (
            self.intent
            if isinstance(self.intent, CreationIntent)
            else CreationIntent(str(self.intent or "").strip())
        )
        shape = str(self.shape or "").strip()
        descriptor = CREATION_INTENT_BY_KEY[intent]
        if shape not in descriptor.allowed_shapes:
            raise ValueError(
                f"Shape {shape!r} is invalid for creation intent {intent.value!r}; "
                f"allowed={descriptor.allowed_shapes!r}"
            )
        object.__setattr__(self, "intent", intent)
        object.__setattr__(self, "shape", shape)

    @property
    def descriptor(self) -> CreationIntentDescriptor:
        return CREATION_INTENT_BY_KEY[self.intent]

    @property
    def purpose(self) -> str:
        return self.descriptor.purpose

    @property
    def feature_kind(self) -> str:
        return self.descriptor.feature_kind

    @property
    def mode(self) -> InteractionMode:
        return CREATION_MODE_BY_SPEC[(self.intent, self.shape)]


CREATION_INTENT_CATALOG: tuple[CreationIntentDescriptor, ...] = (
    CreationIntentDescriptor(
        CreationIntent.ELEMENT,
        purpose="element",
        feature_kind="",
        allowed_shapes=REGION_SHAPES,
        default_shape=SHAPE_RECT,
    ),
    CreationIntentDescriptor(
        CreationIntent.SELECTION_AREA,
        purpose="selection_area",
        feature_kind="",
        allowed_shapes=REGION_SHAPES,
        default_shape=SHAPE_RECT,
    ),
    CreationIntentDescriptor(
        CreationIntent.DATASET_AREA,
        purpose="dataset_direct",
        feature_kind="",
        allowed_shapes=REGION_SHAPES,
        default_shape=SHAPE_RECT,
    ),
    CreationIntentDescriptor(
        CreationIntent.ROI_DATASET_AREA,
        purpose="roi_result_to_dataset",
        feature_kind="",
        allowed_shapes=REGION_SHAPES,
        default_shape=SHAPE_RECT,
    ),
    CreationIntentDescriptor(
        CreationIntent.FEATURE_PIXEL,
        purpose="feature",
        feature_kind="pixel",
        allowed_shapes=(SHAPE_POINT,),
        default_shape=SHAPE_POINT,
    ),
    CreationIntentDescriptor(
        CreationIntent.FEATURE_REGION,
        purpose="feature",
        feature_kind="region",
        allowed_shapes=REGION_SHAPES,
        default_shape=SHAPE_RECT,
    ),
    CreationIntentDescriptor(
        CreationIntent.FEATURE_PATTERN,
        purpose="feature",
        feature_kind="pattern",
        allowed_shapes=(SHAPE_RECT,),
        default_shape=SHAPE_RECT,
    ),
    CreationIntentDescriptor(
        CreationIntent.FEATURE_REGION_GRID,
        purpose="feature",
        feature_kind="region_grid",
        allowed_shapes=(SHAPE_RECT,),
        default_shape=SHAPE_RECT,
    ),
    CreationIntentDescriptor(
        CreationIntent.FEATURE_TARGET,
        purpose="feature_target",
        feature_kind="target",
        allowed_shapes=(SHAPE_POINT,),
        default_shape=SHAPE_POINT,
    ),
)

CREATION_INTENT_BY_KEY = {
    descriptor.intent: descriptor for descriptor in CREATION_INTENT_CATALOG
}

CREATION_MODE_BY_SPEC: dict[tuple[CreationIntent, str], InteractionMode] = {
    (CreationIntent.ELEMENT, SHAPE_RECT): InteractionMode.CREATE,
    (CreationIntent.ELEMENT, SHAPE_ELLIPSE): InteractionMode.CREATE_ELLIPSE,
    (CreationIntent.ELEMENT, SHAPE_POLYGON): InteractionMode.CREATE_POLYGON,
    (CreationIntent.ELEMENT, SHAPE_PATH): InteractionMode.CREATE_LASSO,
    (
        CreationIntent.ELEMENT,
        SHAPE_MAGNETIC_PATH,
    ): InteractionMode.CREATE_MAGNETIC_LASSO,
    (
        CreationIntent.SELECTION_AREA,
        SHAPE_RECT,
    ): InteractionMode.CREATE_SELECTION_AREA,
    (
        CreationIntent.SELECTION_AREA,
        SHAPE_ELLIPSE,
    ): InteractionMode.CREATE_SELECTION_AREA_ELLIPSE,
    (
        CreationIntent.SELECTION_AREA,
        SHAPE_POLYGON,
    ): InteractionMode.CREATE_SELECTION_AREA_POLYGON,
    (
        CreationIntent.SELECTION_AREA,
        SHAPE_PATH,
    ): InteractionMode.CREATE_SELECTION_AREA_LASSO,
    (
        CreationIntent.SELECTION_AREA,
        SHAPE_MAGNETIC_PATH,
    ): InteractionMode.CREATE_SELECTION_AREA_MAGNETIC_LASSO,
    (CreationIntent.DATASET_AREA, SHAPE_RECT): InteractionMode.CREATE_DATASET_AREA,
    (
        CreationIntent.DATASET_AREA,
        SHAPE_ELLIPSE,
    ): InteractionMode.CREATE_DATASET_AREA_ELLIPSE,
    (
        CreationIntent.DATASET_AREA,
        SHAPE_POLYGON,
    ): InteractionMode.CREATE_DATASET_AREA_POLYGON,
    (
        CreationIntent.DATASET_AREA,
        SHAPE_PATH,
    ): InteractionMode.CREATE_DATASET_AREA_LASSO,
    (
        CreationIntent.DATASET_AREA,
        SHAPE_MAGNETIC_PATH,
    ): InteractionMode.CREATE_DATASET_AREA_MAGNETIC_LASSO,
    (
        CreationIntent.ROI_DATASET_AREA,
        SHAPE_RECT,
    ): InteractionMode.CREATE_ROI_DATASET_AREA,
    (
        CreationIntent.ROI_DATASET_AREA,
        SHAPE_ELLIPSE,
    ): InteractionMode.CREATE_ROI_DATASET_AREA_ELLIPSE,
    (
        CreationIntent.ROI_DATASET_AREA,
        SHAPE_POLYGON,
    ): InteractionMode.CREATE_ROI_DATASET_AREA_POLYGON,
    (
        CreationIntent.ROI_DATASET_AREA,
        SHAPE_PATH,
    ): InteractionMode.CREATE_ROI_DATASET_AREA_LASSO,
    (
        CreationIntent.ROI_DATASET_AREA,
        SHAPE_MAGNETIC_PATH,
    ): InteractionMode.CREATE_ROI_DATASET_AREA_MAGNETIC_LASSO,
    (CreationIntent.FEATURE_PIXEL, SHAPE_POINT): InteractionMode.PICK_PIXEL,
    (
        CreationIntent.FEATURE_REGION,
        SHAPE_RECT,
    ): InteractionMode.CREATE_FEATURE_REGION,
    (
        CreationIntent.FEATURE_REGION,
        SHAPE_ELLIPSE,
    ): InteractionMode.CREATE_FEATURE_ELLIPSE,
    (
        CreationIntent.FEATURE_REGION,
        SHAPE_POLYGON,
    ): InteractionMode.CREATE_FEATURE_POLYGON,
    (
        CreationIntent.FEATURE_REGION,
        SHAPE_PATH,
    ): InteractionMode.CREATE_FEATURE_LASSO,
    (
        CreationIntent.FEATURE_REGION,
        SHAPE_MAGNETIC_PATH,
    ): InteractionMode.CREATE_FEATURE_MAGNETIC_LASSO,
    (
        CreationIntent.FEATURE_PATTERN,
        SHAPE_RECT,
    ): InteractionMode.CAPTURE_PATTERN,
    (
        CreationIntent.FEATURE_REGION_GRID,
        SHAPE_RECT,
    ): InteractionMode.CREATE_REGION_GRID,
    (
        CreationIntent.FEATURE_TARGET,
        SHAPE_POINT,
    ): InteractionMode.SET_FEATURE_TARGET,
}

CREATION_SPEC_BY_MODE: dict[InteractionMode, CreationSpec] = {
    mode: CreationSpec(intent, shape)
    for (intent, shape), mode in CREATION_MODE_BY_SPEC.items()
}

ALL_CREATION_INTERACTION_MODES = frozenset(CREATION_SPEC_BY_MODE)
ELEMENT_CREATION_INTERACTION_MODES = frozenset(
    mode
    for mode, spec in CREATION_SPEC_BY_MODE.items()
    if spec.intent
    in {
        CreationIntent.ELEMENT,
        CreationIntent.SELECTION_AREA,
        CreationIntent.DATASET_AREA,
        CreationIntent.ROI_DATASET_AREA,
    }
)
LEARNING_HANDOFF_FORMAT = "screph.learning-canvas-handoff.v1"
LEARNING_HANDOFF_ROUTES = frozenset(
    {"dataset_direct", "roi_result_to_dataset"}
)
FEATURE_CREATION_INTERACTION_MODES = frozenset(
    mode for mode, spec in CREATION_SPEC_BY_MODE.items() if spec.feature_kind
)
FEATURE_KIND_BY_CREATION_MODE = {
    mode: spec.feature_kind
    for mode, spec in CREATION_SPEC_BY_MODE.items()
    if spec.feature_kind
}


def parse_creation_intent(value: object) -> CreationIntent:
    if isinstance(value, CreationIntent):
        return value
    return CreationIntent(str(getattr(value, "value", value) or "").strip())


def creation_intent_descriptor(value: object) -> CreationIntentDescriptor:
    return CREATION_INTENT_BY_KEY[parse_creation_intent(value)]


def normalize_creation_shape(intent: object, shape: object = "") -> str:
    descriptor = creation_intent_descriptor(intent)
    normalized_shape = str(shape or "").strip()
    if normalized_shape in descriptor.allowed_shapes:
        return normalized_shape
    return descriptor.default_shape


def creation_spec(intent: object, shape: object = "") -> CreationSpec:
    normalized_intent = parse_creation_intent(intent)
    return CreationSpec(
        normalized_intent,
        normalize_creation_shape(normalized_intent, shape),
    )


def _parse_interaction_mode(value: object) -> InteractionMode | None:
    if isinstance(value, InteractionMode):
        return value
    raw_value = str(getattr(value, "value", value) or "").strip()
    if not raw_value:
        return None
    try:
        return InteractionMode(raw_value)
    except ValueError:
        try:
            return InteractionMode[raw_value.upper()]
        except KeyError:
            return None


def creation_spec_for_mode(value: object) -> CreationSpec | None:
    mode = _parse_interaction_mode(value)
    return CREATION_SPEC_BY_MODE.get(mode) if mode is not None else None


def interaction_mode_for_creation(
    intent: object,
    shape: object = "",
) -> InteractionMode:
    return creation_spec(intent, shape).mode


def is_creation_interaction_mode(value: object) -> bool:
    return creation_spec_for_mode(value) is not None


def learning_handoff_for_creation_mode(value: object) -> str:
    """Return the downstream Learning route without changing geometry semantics."""

    spec = creation_spec_for_mode(value)
    if spec is None:
        return ""
    if spec.intent is CreationIntent.DATASET_AREA:
        return "dataset_direct"
    if spec.intent is CreationIntent.ROI_DATASET_AREA:
        return "roi_result_to_dataset"
    return ""


def learning_handoff_properties_for_creation_mode(value: object) -> dict[str, object]:
    route = learning_handoff_for_creation_mode(value)
    if not route:
        return {}
    return {
        "learning_handoff": {
            "format": LEARNING_HANDOFF_FORMAT,
            "route": route,
        }
    }


def learning_handoff_route_from_properties(properties: object) -> str:
    """Read one validated persisted handoff route from element properties."""

    if not isinstance(properties, Mapping):
        return ""
    handoff = properties.get("learning_handoff")
    if not isinstance(handoff, Mapping):
        return ""
    if str(handoff.get("format") or "").strip() != LEARNING_HANDOFF_FORMAT:
        return ""
    route = str(handoff.get("route") or "").strip()
    return route if route in LEARNING_HANDOFF_ROUTES else ""


def creation_modes_for(
    *,
    intents: tuple[object, ...] = (),
    shapes: tuple[str, ...] = (),
) -> frozenset[InteractionMode]:
    normalized_intents = {parse_creation_intent(intent) for intent in intents}
    normalized_shapes = {str(shape or "").strip() for shape in shapes}
    return frozenset(
        mode
        for mode, spec in CREATION_SPEC_BY_MODE.items()
        if (not normalized_intents or spec.intent in normalized_intents)
        and (not normalized_shapes or spec.shape in normalized_shapes)
    )


def validate_creation_catalog() -> None:
    expected_specs = {
        (descriptor.intent, shape)
        for descriptor in CREATION_INTENT_CATALOG
        for shape in descriptor.allowed_shapes
    }
    actual_specs = set(CREATION_MODE_BY_SPEC)
    if actual_specs != expected_specs:
        def sort_key(item: tuple[CreationIntent, str]) -> tuple[str, str]:
            return item[0].value, item[1]

        missing = sorted(expected_specs - actual_specs, key=sort_key)
        extra = sorted(actual_specs - expected_specs, key=sort_key)
        raise RuntimeError(
            "Creation tool catalog is inconsistent: "
            f"missing={missing!r}, extra={extra!r}"
        )
    if len(CREATION_SPEC_BY_MODE) != len(CREATION_MODE_BY_SPEC):
        raise RuntimeError("Creation tool catalog maps multiple specs to one mode")


validate_creation_catalog()


__all__ = [
    "ALL_CREATION_INTERACTION_MODES",
    "CREATION_INTENT_CATALOG",
    "CREATION_MODE_BY_SPEC",
    "CREATION_SPEC_BY_MODE",
    "ELEMENT_CREATION_INTERACTION_MODES",
    "FEATURE_CREATION_INTERACTION_MODES",
    "FEATURE_KIND_BY_CREATION_MODE",
    "LEARNING_HANDOFF_FORMAT",
    "LEARNING_HANDOFF_ROUTES",
    "REGION_SHAPES",
    "SHAPE_ELLIPSE",
    "SHAPE_MAGNETIC_PATH",
    "SHAPE_PATH",
    "SHAPE_POINT",
    "SHAPE_POLYGON",
    "SHAPE_RECT",
    "CreationIntent",
    "CreationIntentDescriptor",
    "CreationSpec",
    "creation_intent_descriptor",
    "creation_modes_for",
    "creation_spec",
    "creation_spec_for_mode",
    "interaction_mode_for_creation",
    "is_creation_interaction_mode",
    "learning_handoff_for_creation_mode",
    "learning_handoff_properties_for_creation_mode",
    "learning_handoff_route_from_properties",
    "normalize_creation_shape",
    "parse_creation_intent",
    "validate_creation_catalog",
]
