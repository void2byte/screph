"""Catalog.

The panel argument owns state, widgets and QObject lifetime.
"""

from __future__ import annotations

from dataclasses import dataclass

from screen_selector.selector.application.creation_tools import (
    ALL_CREATION_INTERACTION_MODES,
    SHAPE_ELLIPSE,
    SHAPE_MAGNETIC_PATH,
    SHAPE_PATH,
    SHAPE_POLYGON,
    SHAPE_RECT,
    creation_spec_for_mode,
)

# The universal tool comes first and is the default; the dedicated tools stay
# beside it on the panel and in the palette at the pointer.
EDIT_TOOL_MODES: tuple[str, ...] = (
    "universal", "select", "move", "resize", "relation", "navigate"
)

# The tool a Selector window starts with.
DEFAULT_TOOL_MODE = "universal"


CANVAS_TOOL_PALETTE_ROWS: tuple[tuple[str, ...], ...] = (
    EDIT_TOOL_MODES,
    ("create", "create_ellipse", "create_polygon", "create_lasso"),
)


CANVAS_TOOL_MODE_ICONS = {
    "select": "select_mode.svg",
    "universal": "universal_mode.svg",
    "move": "move_mode.svg",
    "resize": "resize_mode.svg",
    "relation": "hierarchy_mode.svg",
    "navigate": "hand",
    "create": "create_mode.svg",
    "create_ellipse": "ellipse_mode.svg",
    "create_polygon": "polygon_mode.svg",
    "create_lasso": "lasso_mode.svg",
    "create_magnetic_lasso": "lasso_mode.svg",
}


SHAPE_MODE_BY_SHAPE = {
    SHAPE_RECT: "create",
    SHAPE_ELLIPSE: "create_ellipse",
    SHAPE_POLYGON: "create_polygon",
    SHAPE_PATH: "create_lasso",
    SHAPE_MAGNETIC_PATH: "create_magnetic_lasso",
}


SHAPE_BY_SHAPE_MODE = {mode: shape for shape, mode in SHAPE_MODE_BY_SHAPE.items()}


DIRECT_REGION_SHAPES = (SHAPE_RECT, SHAPE_ELLIPSE, SHAPE_POLYGON, SHAPE_PATH)


LASSO_SHAPES = (SHAPE_PATH, SHAPE_MAGNETIC_PATH)


@dataclass(frozen=True)
class ToolModeDescriptor:
    mode: str
    shortcut: str
    panel_group: str
    purpose: str
    shape: str = ""
    feature_kind: str = ""


TOOL_MODE_CATALOG: tuple[ToolModeDescriptor, ...] = (
    ToolModeDescriptor("select", "S", "modes", "selection"),
    ToolModeDescriptor("universal", "", "modes", "universal"),
    ToolModeDescriptor("create", "", "modes", "element", "rect"),
    ToolModeDescriptor("create_ellipse", "E", "modes", "element", "ellipse"),
    ToolModeDescriptor("create_polygon", "P", "modes", "element", "polygon"),
    ToolModeDescriptor("create_lasso", "L", "modes", "element", "path"),
    ToolModeDescriptor(
        "create_magnetic_lasso",
        "",
        "modes",
        "element",
        "magnetic_path",
    ),
    ToolModeDescriptor(
        "create_selection_area", "", "modes", "selection_area", "rect"
    ),
    ToolModeDescriptor(
        "create_selection_area_ellipse",
        "",
        "modes",
        "selection_area",
        "ellipse",
    ),
    ToolModeDescriptor(
        "create_selection_area_polygon",
        "",
        "modes",
        "selection_area",
        "polygon",
    ),
    ToolModeDescriptor(
        "create_selection_area_lasso",
        "",
        "modes",
        "selection_area",
        "path",
    ),
    ToolModeDescriptor(
        "create_selection_area_magnetic_lasso",
        "",
        "modes",
        "selection_area",
        "magnetic_path",
    ),
    ToolModeDescriptor("create_dataset_area", "", "modes", "dataset_direct", "rect"),
    ToolModeDescriptor(
        "create_dataset_area_ellipse", "", "modes", "dataset_direct", "ellipse"
    ),
    ToolModeDescriptor(
        "create_dataset_area_polygon", "", "modes", "dataset_direct", "polygon"
    ),
    ToolModeDescriptor(
        "create_dataset_area_lasso", "", "modes", "dataset_direct", "path"
    ),
    ToolModeDescriptor(
        "create_dataset_area_magnetic_lasso",
        "",
        "modes",
        "dataset_direct",
        "magnetic_path",
    ),
    ToolModeDescriptor(
        "create_roi_dataset_area", "", "modes", "roi_result_to_dataset", "rect"
    ),
    ToolModeDescriptor(
        "create_roi_dataset_area_ellipse",
        "",
        "modes",
        "roi_result_to_dataset",
        "ellipse",
    ),
    ToolModeDescriptor(
        "create_roi_dataset_area_polygon",
        "",
        "modes",
        "roi_result_to_dataset",
        "polygon",
    ),
    ToolModeDescriptor(
        "create_roi_dataset_area_lasso",
        "",
        "modes",
        "roi_result_to_dataset",
        "path",
    ),
    ToolModeDescriptor(
        "create_roi_dataset_area_magnetic_lasso",
        "",
        "modes",
        "roi_result_to_dataset",
        "magnetic_path",
    ),
    ToolModeDescriptor("move", "M", "modes", "edit"),
    ToolModeDescriptor("resize", "R", "modes", "edit"),
    ToolModeDescriptor("relation", "H", "modes", "element_relation"),
    ToolModeDescriptor("navigate", "", "modes", "navigation"),
    ToolModeDescriptor("pick_pixel", "", "features", "feature", "point", "pixel"),
    ToolModeDescriptor(
        "create_feature_region",
        "",
        "features",
        "feature",
        "rect",
        "region",
    ),
    ToolModeDescriptor(
        "create_feature_ellipse",
        "",
        "features",
        "feature",
        "ellipse",
        "region",
    ),
    ToolModeDescriptor(
        "capture_pattern",
        "",
        "features",
        "feature",
        "rect",
        "pattern",
    ),
    ToolModeDescriptor(
        "set_feature_target",
        "",
        "features",
        "feature_target",
        "point",
        "target",
    ),
    ToolModeDescriptor(
        "create_region_grid",
        "",
        "features",
        "feature",
        "rect",
        "region_grid",
    ),
    ToolModeDescriptor(
        "create_feature_polygon",
        "",
        "features",
        "feature",
        "polygon",
        "region",
    ),
    ToolModeDescriptor(
        "create_feature_lasso",
        "",
        "features",
        "feature",
        "path",
        "region",
    ),
    ToolModeDescriptor(
        "create_feature_magnetic_lasso",
        "",
        "features",
        "feature",
        "magnetic_path",
        "region",
    ),
)


TOOL_MODE_BY_NAME = {descriptor.mode: descriptor for descriptor in TOOL_MODE_CATALOG}


def validate_tool_mode_catalog() -> None:
    if len(TOOL_MODE_BY_NAME) != len(TOOL_MODE_CATALOG):
        raise RuntimeError("Tool-mode catalog contains duplicate mode names")

    canonical_modes = {mode.value for mode in ALL_CREATION_INTERACTION_MODES}
    catalog_creation_modes = {
        descriptor.mode
        for descriptor in TOOL_MODE_CATALOG
        if creation_spec_for_mode(descriptor.mode) is not None
    }
    if catalog_creation_modes != canonical_modes:
        raise RuntimeError(
            "Tool-mode catalog is out of sync with creation semantics: "
            f"missing={sorted(canonical_modes - catalog_creation_modes)!r}, "
            f"extra={sorted(catalog_creation_modes - canonical_modes)!r}"
        )

    for descriptor in TOOL_MODE_CATALOG:
        spec = creation_spec_for_mode(descriptor.mode)
        if spec is None:
            continue
        actual = (descriptor.purpose, descriptor.shape, descriptor.feature_kind)
        expected = (spec.purpose, spec.shape, spec.feature_kind)
        if actual != expected:
            raise RuntimeError(
                f"Tool descriptor {descriptor.mode!r} contradicts CreationSpec: "
                f"actual={actual!r}, expected={expected!r}"
            )


validate_tool_mode_catalog()


def _catalog_grouped_by(field_name: str) -> dict[str, tuple[ToolModeDescriptor, ...]]:
    grouped: dict[str, list[ToolModeDescriptor]] = {}
    for descriptor in TOOL_MODE_CATALOG:
        value = str(getattr(descriptor, field_name, "") or "").strip()
        if not value:
            continue
        grouped.setdefault(value, []).append(descriptor)
    return {key: tuple(value) for key, value in grouped.items()}


def tool_modes_by_panel_group() -> dict[str, tuple[ToolModeDescriptor, ...]]:
    return _catalog_grouped_by("panel_group")


def tool_modes_by_purpose() -> dict[str, tuple[ToolModeDescriptor, ...]]:
    return _catalog_grouped_by("purpose")


def tool_modes_by_shape() -> dict[str, tuple[ToolModeDescriptor, ...]]:
    return _catalog_grouped_by("shape")


def tool_modes_by_feature_kind() -> dict[str, tuple[ToolModeDescriptor, ...]]:
    return _catalog_grouped_by("feature_kind")


def matching_tool_modes(
    *,
    panel_group: str = "",
    purpose: str = "",
    shape: str = "",
    feature_kind: str = "",
) -> tuple[ToolModeDescriptor, ...]:
    normalized_panel_group = str(panel_group or "").strip()
    normalized_purpose = str(purpose or "").strip()
    normalized_shape = str(shape or "").strip()
    normalized_feature_kind = str(feature_kind or "").strip()
    matches: list[ToolModeDescriptor] = []
    for descriptor in TOOL_MODE_CATALOG:
        if normalized_panel_group and descriptor.panel_group != normalized_panel_group:
            continue
        if normalized_purpose and descriptor.purpose != normalized_purpose:
            continue
        if normalized_shape and descriptor.shape != normalized_shape:
            continue
        if (
            normalized_feature_kind
            and descriptor.feature_kind != normalized_feature_kind
        ):
            continue
        matches.append(descriptor)
    return tuple(matches)


def find_tool_mode(
    *,
    purpose: str,
    shape: str = "",
    feature_kind: str = "",
) -> ToolModeDescriptor | None:
    return next(
        iter(
            matching_tool_modes(
                purpose=purpose,
                shape=shape,
                feature_kind=feature_kind,
            )
        ),
        None,
    )
